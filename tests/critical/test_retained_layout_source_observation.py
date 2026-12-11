"""Actual mixed-location source moves and fail-closed namespace observations."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import exclusive_source_entry
from literate_ai.adapters import retained_layout_source_observation as observation
from literate_ai.adapters.retained_layout_source_observation import (
    observe_source_placement,
)
from tests.critical import test_retained_layout_source_reservation as fixtures


@unittest.skipIf(os.name == "nt", "Source placement requires POSIX topology")
class SourcePlacementObservationTests(unittest.TestCase):
    def fixture(self, implementation):
        case = fixtures.SourcePlacementReservationTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        intent, plan = case.fixture(implementation)
        return case, intent, plan

    def test_actual_moves_preserve_original_files_links_and_empty_directories(self):
        for implementation in (".", "retained", "new/retained"):
            with self.subTest(implementation=implementation):
                case, intent, plan = self.fixture(implementation)
                before = case.project_snapshot()
                with case.acquire(intent, plan) as owner:
                    initial = owner.observe().to_dict()
                    self.assertEqual(initial["moved_count"], 0)
                    result = owner.place_all().to_dict()
                    self.assertTrue(result["complete"])
                    self.assertFalse(result["qualified"])
                    self.assertFalse(result["live_custody_checked"])
                    self.assertEqual(
                        observe_source_placement(case.root, owner.stored).to_dict(),
                        result,
                    )
                    with self.assertRaisesRegex(ValueError, "already started"):
                        owner.place_all()
                prefix = "" if implementation == "." else implementation + "/"
                source = case.root / (prefix + "src/data")
                peer = case.root / (prefix + "src/peer")
                self.assertEqual(source.read_bytes(), b"original bytes\0")
                self.assertEqual(source.stat().st_ino, before["src/data"][0][1])
                self.assertEqual(source.stat().st_ino, peer.stat().st_ino)
                self.assertEqual(source.stat().st_mode, before["src/data"][0][2])
                self.assertTrue((case.root / (prefix + "src/empty")).is_dir())
                self.assertEqual(os.readlink(case.root / (prefix + "alias")), "src")

    def test_observer_accepts_every_actual_forward_prefix_including_dangling_links(
        self,
    ):
        case, intent, plan = self.fixture("new/retained")
        native = exclusive_source_entry.move_source_entry_exclusive
        observations = []
        with case.acquire(intent, plan) as owner:

            def move(*args, **kwargs):
                result = native(*args, **kwargs)
                observations.append(owner.observe().to_dict())
                return result

            with patch.object(
                exclusive_source_entry, "move_source_entry_exclusive", move
            ):
                result = owner.place_all().to_dict()
            self.assertTrue(result["complete"])
            self.assertTrue(observations)
            self.assertEqual(
                [item["moved_count"] for item in observations],
                list(range(len(plan.to_dict()["geometry"]["moves"]) + 1)),
            )

    def test_future_project_entry_refuses_without_moving_any_original(self):
        case, intent, plan = self.fixture("new/retained")
        with case.acquire(intent, plan) as owner:
            (case.root / "future-input").write_bytes(b"keep foreign input")
            with self.assertRaises(ValueError):
                owner.observe()
            with self.assertRaises(ValueError):
                owner.place_all()
            self.assertEqual(case.source.read_bytes(), b"original bytes\0")
            self.assertEqual(
                (case.root / "future-input").read_bytes(), b"keep foreign input"
            )

    def test_post_move_source_mutation_refuses_and_preserves_changed_bytes(self):
        case, intent, plan = self.fixture("new/retained")
        with case.acquire(intent, plan) as owner:
            owner.place_all()
            moved = case.root / "new/retained/src/data"
            moved.write_bytes(b"foreign changed bytes")
            with self.assertRaises(ValueError):
                owner.observe()
            self.assertEqual(moved.read_bytes(), b"foreign changed bytes")

    def test_project_edit_during_private_forest_scan_refuses_at_global_closing(self):
        case, intent, plan = self.fixture("new/retained")
        scan = observation._scan_exact
        with case.acquire(intent, plan) as owner:

            def edit(root, *args, **kwargs):
                result = scan(root, *args, **kwargs)
                if root == owner.stored.path / "forest":
                    case.source.write_bytes(b"late cross-namespace edit")
                return result

            with patch.object(observation, "_scan_exact", edit):
                with self.assertRaises(ValueError):
                    owner.observe()
            self.assertEqual(case.source.read_bytes(), b"late cross-namespace edit")

    def test_closed_owner_cannot_resume_from_a_passive_complete_observation(self):
        case, intent, plan = self.fixture("new/retained")
        with case.acquire(intent, plan) as owner:
            owner.place_all()
        self.assertTrue(
            observe_source_placement(case.root, owner.stored).to_dict()["complete"]
        )
        with self.assertRaises(ValueError):
            owner.observe()
        with self.assertRaises(ValueError):
            owner.place_all()

    def test_moved_descendant_timestamp_only_change_preserves_observation(self):
        case, intent, plan = self.fixture("new/retained")
        with case.acquire(intent, plan) as owner:
            owner.place_all()
            moved = case.root / "new/retained/src/data"
            before = moved.stat()
            moved.chmod(before.st_mode)
            owner.observe()
            self.assertEqual(moved.read_bytes(), b"original bytes\0")

    def test_late_foreign_member_preserves_completed_move_and_refuses_continuation(
        self,
    ):
        case, intent, plan = self.fixture("new/retained")
        native = exclusive_source_entry.move_source_entry_exclusive
        with case.acquire(intent, plan) as owner:

            def move(*args, **kwargs):
                result = native(*args, **kwargs)
                (case.root / "foreign").write_bytes(b"late input")
                return result

            with patch.object(
                exclusive_source_entry, "move_source_entry_exclusive", move
            ):
                with self.assertRaises(ValueError):
                    owner.place_all()
            self.assertTrue((case.root / "new/retained").is_dir())
            self.assertEqual(case.source.read_bytes(), b"original bytes\0")
            self.assertEqual((case.root / "foreign").read_bytes(), b"late input")
            with self.assertRaisesRegex(ValueError, "already started"):
                owner.place_all()

    def test_child_exit_after_source_move_retains_passive_prefix_without_owner(
        self,
    ):
        case, intent, plan = self.fixture("new/retained")
        script = """
import os,sys
from pathlib import Path
from unittest.mock import patch
from literate_ai.adapters import exclusive_source_entry as native
from literate_ai.adapters import retained_layout_source_plan as plans
from literate_ai.adapters import retained_layout_source_reservation as reservations
root,intent,identity,layout=sys.argv[1:]
root=Path(root)
plan=plans.plan_initial_source_placement(root,Path(intent),expected_intent_identity=identity,expected_layout_identity=layout)
move=native.move_source_entry_exclusive
with reservations.acquire_source_placement_reservation(
 root,Path(intent),plan=plan,expected_plan_identity=plan.identity,
 acknowledge=True) as owner:
 def crash(source,target,**kwargs):
  result=move(source,target,**kwargs)
  if Path(source).is_relative_to(root):
   print(owner.stored.identity,flush=True)
   os._exit(23)
  return result
 with patch.object(native,'move_source_entry_exclusive',crash):
  owner.place_all()
 raise AssertionError('crash callback missed')
"""
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(case.root),
                str(intent.path),
                intent.identity,
                plan.to_dict()["layout_identity"],
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(completed.returncode, 23, completed.stderr)
        stored = fixtures.reservations.read_source_placement_reservation(
            case.root,
            Path(plan.to_dict()["reservation_path"]),
            expected_identity=completed.stdout.strip(),
        )
        observed = observe_source_placement(case.root, stored).to_dict()
        self.assertEqual(observed["moved_count"], 1)
        self.assertFalse(observed["complete"])
        self.assertFalse(observed["qualified"])
        self.assertFalse(hasattr(stored, "place_all"))
        case.lease(fixtures.project_lifecycle_lock_path(case.root), busy=False)
