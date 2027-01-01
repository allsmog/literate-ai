"""Actual private source reservations and leases; originals never move here."""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai._cache_lock import CacheLockError
from literate_ai._filesystem import decode_stat_stamp, stat_identity_value
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters import retained_layout_source_reservation as reservations
from literate_ai.adapters.exclusive_file import file_observation_stamp
from literate_ai.adapters.lifecycle_lock import (
    _project_lifecycle_custody,
    project_lifecycle_lock_path,
)
from literate_ai.adapters.retained_layout import (
    RETAINED_LAYOUT_PATH,
    RetainedLayoutDeclaration,
)
from literate_ai.adapters.retained_layout_action import acquire_initial_metadata_action
from literate_ai.adapters.retained_layout_inventory import (
    observe_original_retained_namespace,
)
from literate_ai.adapters.retained_layout_metadata import render_initial_layout_metadata
from literate_ai.adapters.retained_layout_recovery import (
    prepare_initial_layout_recovery_intent,
)
from literate_ai.adapters.retained_layout_source_plan import (
    plan_initial_source_placement,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from literate_ai.contracts.retained_project import RetainedProjectLimits
from tests.critical.test_retained_layout_metadata import inputs


@unittest.skipIf(
    os.name == "nt", "Source reservation requires POSIX leases and topology"
)
class SourcePlacementReservationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root, self.store = self.base / "project", self.base / "store"
        self.root.mkdir()
        self.store.mkdir(mode=0o700)
        (self.root / "docs").mkdir(mode=0o751)
        (self.root / ".literate").mkdir(mode=0o750)
        (self.root / "src").mkdir(mode=0o751)
        (self.root / "src/empty").mkdir(mode=0o711)
        (self.root / "docs/local.md").write_bytes(b"local documentation\n")
        (self.root / ".literate/operator.bin").write_bytes(b"operator data\0")
        self.source = self.root / "src/data"
        self.source.write_bytes(b"original bytes\0")
        self.source.chmod(0o751)
        os.link(self.source, self.root / "src/peer")
        (self.root / "alias").symlink_to("src")

    def fixture(self, implementation="retained"):
        values = inputs(implementation, "components/custom")
        metadata = render_initial_layout_metadata(**values)
        original = observe_original_retained_namespace(
            self.root, RetainedProjectLimits(100, 4096, 32768)
        )
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as owner:
            intent = prepare_initial_layout_recovery_intent(
                self.root,
                original,
                owner,
                recovery_root=self.store,
                reviewed_plan_identity="sha256:" + "a" * 64,
                metadata=metadata,
            )
            with acquire_initial_metadata_action(
                self.root,
                original,
                owner,
                intent,
                expected_intent_identity=intent.identity,
                expected_plan_identity="sha256:" + "a" * 64,
                acknowledge=True,
            ) as action:
                action.publish_all()
        declaration = RetainedLayoutDeclaration.from_dict(
            json.loads(
                next(
                    row.content for row in metadata if row.path == RETAINED_LAYOUT_PATH
                )
            )
        )
        plan = plan_initial_source_placement(
            self.root,
            intent.path,
            expected_intent_identity=intent.identity,
            expected_layout_identity=declaration.identity,
        )
        return intent, plan

    def acquire(self, intent, plan, **overrides):
        options = {
            "plan": plan,
            "expected_plan_identity": plan.identity,
            "acknowledge": True,
        }
        options.update(overrides)
        return reservations.acquire_source_placement_reservation(
            self.root, intent.path, **options
        )

    def project_snapshot(self):
        result = {}
        for p in (self.root, *self.root.rglob("*")):
            node = p.lstat()
            raw = (
                p.read_bytes()
                if stat.S_ISREG(node.st_mode)
                else os.fsencode(os.readlink(p))
                if stat.S_ISLNK(node.st_mode)
                else b""
            )
            result[p.relative_to(self.root).as_posix()] = (
                file_observation_stamp(node),
                hashlib.sha256(raw).hexdigest(),
            )
        return result

    def lease(self, path, *, busy):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            if busy:
                with self.assertRaises(CacheLockError):
                    _acquire(fd, path, timeout_seconds=0)
            else:
                _acquire(fd, path, timeout_seconds=0)
                _release(fd)
        finally:
            os.close(fd)

    def test_actual_root_reservation_preserves_every_project_node_and_holds_all_leases(
        self,
    ):
        intent, plan = self.fixture(".")
        before = self.project_snapshot()
        with self.acquire(intent, plan) as owner:
            owner.revalidate()
            stored = owner.stored
            self.assertIsNone(stored.to_dict()["forest"])
            self.assertEqual(
                {p.name for p in stored.path.iterdir()}, {"plan.json", "source.json"}
            )
            paths = [
                project_lifecycle_lock_path(self.root),
                intent.path / "intent.json",
                Path(owner.custody._pins[2][0].root) / "action.json",
                stored.path / "plan.json",
                stored.path / "source.json",
            ]
            for p in paths:
                self.lease(p, busy=True)
            with self.assertRaisesRegex(ValueError, "stale"):
                owner.custody.revalidate()
            self.assertEqual(before, self.project_snapshot())
        for p in paths:
            self.lease(p, busy=False)
        self.assertEqual(before, self.project_snapshot())
        self.assertEqual(
            reservations.read_source_placement_reservation(
                self.root, stored.path, expected_identity=stored.identity
            ),
            stored,
        )
        self.assertFalse(hasattr(stored, "revalidate"))

    def test_plain_and_nested_forests_stage_exact_geometry_modes_and_ownership(self):
        intent, plan = self.fixture("new/retained")
        before = self.project_snapshot()
        with self.acquire(intent, plan) as owner:
            data = owner.stored.to_dict()
            forest = data["forest"]
            self.assertEqual(forest["target"], "new")
            nodes = {row["path"]: row["physical"] for row in forest["directories"]}
            self.assertEqual(
                set(nodes), {".", "retained", "retained/docs", "retained/.literate"}
            )
            self.assertEqual(stat.S_IMODE(nodes["retained/docs"][2]), 0o751)
            self.assertEqual(stat.S_IMODE(nodes["retained/.literate"][2]), 0o750)
            for clone in plan.to_dict()["geometry"]["directory_clones"]:
                relative = clone["target"][len("new/") :]
                self.assertEqual(nodes[relative][7:9], [clone["uid"], clone["gid"]])
            self.assertFalse((self.root / "new").exists())
            self.assertEqual(before, self.project_snapshot())
            owner.revalidate()

    def test_clone_modes_include_special_directory_permission_bits(self):
        (self.root / "docs").chmod(0o2751)
        intent, plan = self.fixture("components/custom/implementation")
        with self.acquire(intent, plan) as owner:
            forest = owner.stored.path / "forest"
            self.assertEqual(stat.S_IMODE((forest / "docs").stat().st_mode), 0o2751)
            self.assertEqual(
                (forest / "docs").stat().st_gid, (self.root / "docs").stat().st_gid
            )

    def test_source_and_plan_files_and_directory_are_synced_before_native_publication(
        self,
    ):
        intent, plan = self.fixture()
        native = reservations.publish_directory_exclusive
        sync = os.fsync
        synced = set()

        def record_sync(fd):
            synced.add(os.fstat(fd).st_ino)
            sync(fd)

        def inspect(stage, target, **kwargs):
            d = json.loads((stage / "source.json").read_bytes())
            self.assertFalse(target.exists())
            self.assertIn((stage / "plan.json").stat().st_ino, synced)
            self.assertIn((stage / "source.json").stat().st_ino, synced)
            self.assertIn(stage.stat().st_ino, synced)
            self.assertTrue(
                all(
                    decode_stat_stamp(row["physical"])[1] in synced
                    for row in d["forest"]["directories"]
                )
            )
            native(stage, target, **kwargs)

        with (
            patch.object(reservations.os, "fsync", side_effect=record_sync),
            patch.object(
                reservations, "publish_directory_exclusive", side_effect=inspect
            ),
        ):
            with self.acquire(intent, plan) as owner:
                owner.revalidate()

    def test_missing_acknowledgement_and_wrong_hash_allocate_nothing(self):
        intent, plan = self.fixture()
        before = set(self.store.iterdir())
        world = self.project_snapshot()
        for changes in (
            {"acknowledge": False},
            {"acknowledge": 1},
            {"expected_plan_identity": "sha256:" + "b" * 64},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                with self.acquire(intent, plan, **changes):
                    self.fail("Invalid acknowledgement yielded")
        self.assertEqual(set(self.store.iterdir()), before)
        self.assertEqual(self.project_snapshot(), world)

    def test_real_primary_intent_and_action_contention_refuse_before_staging(self):
        intent, plan = self.fixture()
        d = plan.to_dict()
        action = (
            intent.path.parent
            / ("action-" + d["intent_identity"].removeprefix("sha256:"))
            / "action.json"
        )
        for path in (
            project_lifecycle_lock_path(self.root),
            intent.path / "intent.json",
            action,
        ):
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                _acquire(fd, path, timeout_seconds=0)
                before = set(self.store.iterdir())
                with self.subTest(path=path), self.assertRaises(CacheLockError):
                    with self.acquire(intent, plan):
                        self.fail("Contended scope yielded")
                self.assertEqual(set(self.store.iterdir()), before)
            finally:
                _release(fd)
                os.close(fd)
        self.lease(project_lifecycle_lock_path(self.root), busy=False)

    def test_stale_source_allocates_no_private_stage(self):
        intent, plan = self.fixture()
        self.source.write_bytes(b"concurrent source edit")
        before = set(self.store.iterdir())
        with self.assertRaisesRegex(ValueError, "stale"):
            with self.acquire(intent, plan):
                self.fail("Stale source yielded")
        self.assertEqual(set(self.store.iterdir()), before)
        self.assertEqual(self.source.read_bytes(), b"concurrent source edit")

    def test_foreign_reservation_and_native_collision_preserve_all_nodes(self):
        intent, plan = self.fixture()
        native = reservations.publish_directory_exclusive

        def collide(stage, target, **kwargs):
            target.mkdir(mode=0o700)
            (target / "foreign").write_bytes(b"foreign reservation")
            native(stage, target, **kwargs)

        before = self.project_snapshot()
        with (
            patch.object(
                reservations, "publish_directory_exclusive", side_effect=collide
            ),
            self.assertRaises(FileExistsError),
        ):
            with self.acquire(intent, plan):
                self.fail("Foreign reservation yielded")
        destination = Path(plan.to_dict()["reservation_path"])
        self.assertEqual((destination / "foreign").read_bytes(), b"foreign reservation")
        self.assertTrue(list(self.store.glob("source-prepare-*")))
        self.assertEqual(before, self.project_snapshot())
        with self.assertRaises(ValueError):
            with self.acquire(intent, plan):
                self.fail("Old plan adopted foreign reservation")

    def test_source_edit_after_staging_preserves_private_stage_and_original_edit(self):
        intent, plan = self.fixture()
        prepare = reservations._prepare_forest

        def edit(*args):
            result = prepare(*args)
            self.source.write_bytes(b"foreign edited source")
            return result

        with (
            patch.object(reservations, "_prepare_forest", side_effect=edit),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            with self.acquire(intent, plan):
                self.fail("Changed source yielded")
        self.assertTrue(list(self.store.glob("source-prepare-*")))
        self.assertFalse(Path(plan.to_dict()["reservation_path"]).exists())
        self.assertEqual(self.source.read_bytes(), b"foreign edited source")

    def test_changed_forest_and_unknown_children_are_preserved_and_refused(self):
        intent, plan = self.fixture()
        with self.acquire(intent, plan) as owner:
            foreign = owner.stored.path / "forest/docs/foreign"
            foreign.write_bytes(b"foreign stage data")
            with self.assertRaises(ValueError):
                owner.revalidate()
            self.assertEqual(foreign.read_bytes(), b"foreign stage data")
        self.assertTrue(foreign.exists())

    def test_scope_fork_and_serialization_cannot_restore_ownership(self):
        intent, plan = self.fixture()
        with self.acquire(intent, plan) as owner:
            with self.assertRaises(TypeError):
                pickle.dumps(owner)
            with self.assertRaises(AttributeError):
                owner.root = self.store
            with self.assertRaises(TypeError):
                pickle.dumps(owner.custody)
            child = os.fork()
            if child == 0:
                try:
                    owner.revalidate()
                except ValueError:
                    os._exit(23)
                os._exit(99)
            _, status = os.waitpid(child, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 23)
            owner.revalidate()
        with self.assertRaises(ValueError):
            owner.revalidate()

    def test_same_byte_plan_replacement_refuses_historical_read(self):
        intent, plan = self.fixture()
        with self.acquire(intent, plan) as owner:
            stored = owner.stored
        file = stored.path / "plan.json"
        raw = file.read_bytes()
        backup = self.base / "replacement"
        backup.write_bytes(raw)
        backup.chmod(0o600)
        os.replace(backup, file)
        with self.assertRaises(ValueError):
            reservations.read_source_placement_reservation(
                self.root, stored.path, expected_identity=stored.identity
            )
        self.assertEqual(file.read_bytes(), raw)

    def test_same_byte_source_record_replacement_refuses_historical_read(self):
        intent, plan = self.fixture()
        with self.acquire(intent, plan) as owner:
            stored = owner.stored
        file = stored.path / "source.json"
        raw = file.read_bytes()
        replacement = self.base / "replacement"
        replacement.write_bytes(raw)
        replacement.chmod(0o600)
        os.replace(replacement, file)
        with self.assertRaises(ValueError):
            reservations.read_source_placement_reservation(
                self.root, stored.path, expected_identity=stored.identity
            )
        self.assertEqual(file.read_bytes(), raw)

    def test_sync_failure_after_publication_retains_record_and_every_project_node(self):
        intent, plan = self.fixture()
        destination = Path(plan.to_dict()["reservation_path"])
        before = self.project_snapshot()
        sync = os.fsync

        def fail_parent(fd):
            if destination.exists() and os.fstat(fd).st_ino == self.store.stat().st_ino:
                raise OSError("controlled source reservation parent sync failure")
            sync(fd)

        with (
            patch.object(reservations.os, "fsync", side_effect=fail_parent),
            self.assertRaises(OSError),
        ):
            with self.acquire(intent, plan):
                self.fail("Failed parent sync yielded ownership")
        self.assertTrue((destination / "source.json").is_file())
        self.assertTrue((destination / "plan.json").is_file())
        self.assertTrue((destination / "forest").is_dir())
        self.assertEqual(before, self.project_snapshot())
        self.lease(project_lifecycle_lock_path(self.root), busy=False)

    def test_forged_metadata_frame_is_not_accepted_as_current_provenance(self):
        intent, plan = self.fixture()
        with self.acquire(intent, plan) as owner:
            stored = owner.stored
        d = stored.to_dict()
        entry = next(
            row
            for row in d["extra_project_nodes"]
            if row["path"] == "literate.project.json"
        )
        frame = entry["physical"]
        frame[1] = stat_identity_value(int(frame[1]) + 1)
        (stored.path / "source.json").write_bytes(canonical_json_bytes(d))
        with self.assertRaisesRegex(ValueError, "metadata file frame"):
            reservations.read_source_placement_reservation(
                self.root, stored.path, expected_identity=canonical_identity(d).uri
            )

    def test_historical_record_does_not_admit_later_source_changes(self):
        intent, plan = self.fixture()
        with self.acquire(intent, plan) as owner:
            stored = owner.stored
        self.source.write_bytes(b"later operator edit")
        self.assertEqual(
            reservations.read_source_placement_reservation(
                self.root, stored.path, expected_identity=stored.identity
            ),
            stored,
        )
        self.assertFalse(hasattr(stored, "revalidate"))
        with self.assertRaises(ValueError):
            with self.acquire(intent, plan):
                self.fail("Historical record restored owner")

    def test_actual_child_exit_after_native_publication_retains_record_and_project(
        self,
    ):
        intent, plan = self.fixture()
        before = self.project_snapshot()
        script = """
import json,os,sys
from pathlib import Path
from unittest.mock import patch
from literate_ai.adapters import retained_layout_source_reservation as r
from literate_ai.adapters import retained_layout_source_plan as plans
from literate_ai.contracts.identity import canonical_identity
root,intent,identity,layout=sys.argv[1:]
p=plans.plan_initial_source_placement(
 Path(root),Path(intent),expected_intent_identity=identity,expected_layout_identity=layout)
native=r.publish_directory_exclusive
def crash(stage,target,**kwargs):
 native(stage,target,**kwargs)
 print(canonical_identity(json.loads((target/'source.json').read_bytes())).uri,flush=True)
 os._exit(23)
with patch.object(r,'publish_directory_exclusive',side_effect=crash):
 with r.acquire_source_placement_reservation(
  Path(root),Path(intent),plan=p,expected_plan_identity=p.identity,acknowledge=True):
  raise AssertionError('crash callback missed')
"""
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(self.root),
                str(intent.path),
                intent.identity,
                plan.to_dict()["layout_identity"],
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(completed.returncode, 23, completed.stderr)
        stored = reservations.read_source_placement_reservation(
            self.root,
            Path(plan.to_dict()["reservation_path"]),
            expected_identity=completed.stdout.strip(),
        )
        self.assertEqual(stored.plan, plan)
        self.assertEqual(before, self.project_snapshot())
        self.lease(project_lifecycle_lock_path(self.root), busy=False)
        current = plan_initial_source_placement(
            self.root,
            intent.path,
            expected_intent_identity=intent.identity,
            expected_layout_identity=plan.to_dict()["layout_identity"],
        )
        self.assertIn(
            "source-placement-reservation-exists", current.to_dict()["blocked_reasons"]
        )

    def test_intent_timestamp_only_change_does_not_stale_source_plan(self):
        intent, plan = self.fixture()
        path = intent.path / "intent.json"
        node = path.stat()
        os.utime(path, ns=(node.st_atime_ns, node.st_mtime_ns + 1000000000))
        with self.acquire(intent, plan) as owner:
            owner.observe()


if __name__ == "__main__":
    unittest.main()
