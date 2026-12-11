"""Actual source transitions observed as data, not production recovery apply."""

import hashlib
import os
import stat
import unittest
from unittest.mock import patch

from literate_ai.adapters import (
    retained_layout_source_recovery_observation as recovery_observation,
)
from literate_ai.adapters.exclusive_file import file_observation_stamp
from literate_ai.adapters.exclusive_source_entry import move_source_entry_exclusive
from literate_ai.adapters.retained_layout_source_recovery_custody import (
    acquire_initial_source_recovery_custody,
)
from literate_ai.adapters.retained_layout_source_recovery_journal import (
    prepare_source_recovery_journal,
)
from literate_ai.adapters.retained_layout_source_recovery_observation import (
    observe_source_recovery,
)
from literate_ai.adapters.retained_layout_source_recovery_plan import (
    plan_initial_source_recovery,
)
from tests.critical import test_retained_layout_source_reservation as fixtures


@unittest.skipIf(os.name == "nt", "Source recovery observation requires POSIX topology")
class SourceRecoveryObservationTests(unittest.TestCase):
    def fixture(
        self, *, direction="rollback", implementation="new/retained", direct_alias=False
    ):
        case = fixtures.SourcePlacementReservationTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        if direct_alias:
            os.link(case.source, case.root / "top-peer")
        intent, source_plan = case.fixture(implementation)
        with case.acquire(intent, source_plan) as owner:
            if direction == "rollback":
                owner.place_all()
            reservation = owner.stored
        plan = plan_initial_source_recovery(case.root, reservation, direction=direction)
        with acquire_initial_source_recovery_custody(
            case.root, plan=plan, expected_plan_identity=plan.identity, acknowledge=True
        ) as custody:
            journal = prepare_source_recovery_journal(
                custody, expected_plan_identity=plan.identity
            )
        return case, reservation, journal

    def step(self, case, reservation, row):
        roots = {"project": case.root, "reservation": reservation.path}
        source, target = (
            roots[row["source_scope"]] / row["source"],
            roots[row["target_scope"]] / row["target"],
        )
        node = file_observation_stamp(source.lstat())
        identity = None
        if not stat.S_ISDIR(node[2]):
            raw = (
                os.fsencode(os.readlink(source))
                if stat.S_ISLNK(node[2])
                else source.read_bytes()
            )
            identity = "sha256:" + hashlib.sha256(raw).hexdigest()
        move_source_entry_exclusive(
            source,
            target,
            expected_source=node,
            expected_source_parent=file_observation_stamp(source.parent.lstat())[:3],
            expected_destination_parent=file_observation_stamp(target.parent.lstat())[
                :3
            ],
            expected_identity=identity,
        )

    def test_every_actual_finish_and_rollback_prefix_has_exact_journal_progress(self):
        for direction in ("finish", "rollback"):
            for implementation in (".", "retained", "new/retained"):
                with self.subTest(direction=direction, implementation=implementation):
                    case, reservation, journal = self.fixture(
                        direction=direction, implementation=implementation
                    )
                    steps = journal.to_dict()["reviewed_plan"]["steps"]
                    initial = observe_source_recovery(case.root, journal).to_dict()
                    self.assertEqual(initial["progress"], 0)
                    self.assertFalse(initial["qualified"])
                    for index, row in enumerate(steps):
                        self.step(case, reservation, row)
                        observed = observe_source_recovery(case.root, journal).to_dict()
                        self.assertEqual(observed["progress"], index + 1)
                        self.assertFalse(observed["qualified"])
                        self.assertFalse(observed["live_custody_checked"])
                    final = observe_source_recovery(case.root, journal).to_dict()
                    self.assertTrue(final["complete"])
                    prefix = (
                        ""
                        if implementation == "." or direction == "rollback"
                        else implementation + "/"
                    )
                    self.assertEqual(
                        (case.root / (prefix + "src/data")).read_bytes(),
                        b"original bytes\0",
                    )
                    self.assertEqual(os.readlink(case.root / (prefix + "alias")), "src")

    def test_direct_hardlink_moves_revalidate_every_alias_after_each_step(self):
        for direction in ("finish", "rollback"):
            with self.subTest(direction=direction):
                case, reservation, journal = self.fixture(
                    direction=direction, direct_alias=True
                )
                for row in journal.to_dict()["reviewed_plan"]["steps"]:
                    self.step(case, reservation, row)
                    observe_source_recovery(case.root, journal)
                prefix = "" if direction == "rollback" else "new/retained/"
                self.assertEqual(
                    (case.root / (prefix + "src/data")).stat().st_ino,
                    (case.root / (prefix + "top-peer")).stat().st_ino,
                )

    def test_moved_link_timestamp_only_change_preserves_observation(self):
        case, _, journal = self.fixture()
        alias = case.root / "new/retained/alias"
        before = alias.lstat()
        os.utime(
            alias, ns=(before.st_atime_ns, before.st_mtime_ns), follow_symlinks=False
        )
        observe_source_recovery(case.root, journal)
        self.assertEqual(os.readlink(alias), "src")

    def test_unknown_future_input_refuses_and_remains_untouched(self):
        case, _, journal = self.fixture()
        future = case.root / "future"
        future.write_bytes(b"foreign input")
        with self.assertRaises(ValueError):
            observe_source_recovery(case.root, journal)
        self.assertEqual(future.read_bytes(), b"foreign input")

    def test_out_of_order_actual_move_is_not_accepted_as_a_recovery_prefix(self):
        case, reservation, journal = self.fixture()
        steps = journal.to_dict()["reviewed_plan"]["steps"]
        self.assertGreater(len(steps), 2)
        self.step(case, reservation, steps[1])
        with self.assertRaises(ValueError):
            observe_source_recovery(case.root, journal)
        self.assertTrue(
            (case.root / steps[1]["target"]).exists()
            or (case.root / steps[1]["target"]).is_symlink()
        )

    def test_returned_descendant_unchanged_mode_preserves_observation(self):
        case, reservation, journal = self.fixture()
        for row in journal.to_dict()["reviewed_plan"]["steps"]:
            self.step(case, reservation, row)
        source = case.root / "src/data"
        before = source.stat()
        source.chmod(before.st_mode)
        observe_source_recovery(case.root, journal)
        self.assertEqual(source.read_bytes(), b"original bytes\0")

    def test_project_edit_during_private_forest_scan_refuses_at_global_closing(self):
        case, reservation, journal = self.fixture(direction="finish")
        scan = recovery_observation._scan_exact

        def edit(root, *args, **kwargs):
            result = scan(root, *args, **kwargs)
            if root == reservation.path / "forest":
                case.source.write_bytes(b"late cross-namespace edit")
            return result

        with patch.object(recovery_observation, "_scan_exact", edit):
            with self.assertRaises(ValueError):
                observe_source_recovery(case.root, journal)
        self.assertEqual(case.source.read_bytes(), b"late cross-namespace edit")
