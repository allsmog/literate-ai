"""Native explicit recovery of empty, truncated and complete unpublished stages."""

import os
import pickle
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from literate_ai._cache_lock import CacheLockError
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters import retained_layout_source_capacity as capacities
from literate_ai.adapters import retained_layout_source_recovery_direction as directions
from literate_ai.adapters import retained_layout_source_recovery_stage as recovery
from literate_ai.adapters import retained_layout_source_recovery_stage_plan as plans
from literate_ai.adapters.retained_layout_source_recovery_direction_plan import (
    plan_source_recovery_direction,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.critical import test_retained_layout_source_recovery_direction as fixtures


@unittest.skipIf(os.name == "nt", "Source direction stage recovery requires POSIX")
class SourceDirectionStageRecoveryTests(unittest.TestCase):
    def original(self, layout="new/retained"):
        helper = fixtures.SourceRecoveryDirectionTests()
        self.addCleanup(helper.doCleanups)
        return helper, *helper.fixture("rollback", layout)

    def fixture(self, layout="new/retained", prefix_kind="short"):
        helper, case, reservation, journal = self.original(layout)
        direction = plan_source_recovery_direction(
            case.root, journal, direction="finish"
        )
        expected = None

        def fail(descriptor, parent, name, content, mode):
            nonlocal expected
            expected = content
            size = {"empty": 0, "short": 13, "full": len(content)}[prefix_kind]
            view = memoryview(content)[:size]
            while view:
                count = os.write(descriptor, view)
                if count <= 0:
                    raise OSError("Native fixture prefix made no progress")
                view = view[count:]
            raise RuntimeError("controlled partial direction stage")

        with (
            patch.object(directions, "_fill_file", fail),
            self.assertRaises(RuntimeError),
        ):
            with helper.acquire(case, direction):
                self.fail("Failed stage yielded execution")
        path = directions.source_recovery_direction_stage_path(journal)
        self.assertTrue(expected.startswith(path.read_bytes()))
        return case, reservation, journal, path, expected

    def acquire(self, case, plan, **overrides):
        options = dict(
            plan=plan, expected_plan_identity=plan.identity, acknowledge=True
        )
        options.update(overrides)
        return recovery.acquire_staged_source_recovery_direction_execution(
            case.root, **options
        )

    def plan(self, case, journal):
        return plans.plan_source_direction_stage_recovery(
            case.root, journal, direction="finish"
        )

    def test_root_plain_nested_empty_partial_complete_stages_preserve_the_same_inode(
        self,
    ):
        for layout in (".", "retained", "new/retained"):
            for kind in ("empty", "short", "full"):
                with self.subTest(layout=layout, prefix=kind):
                    case, reservation, journal, path, expected = self.fixture(
                        layout, kind
                    )
                    old_bytes = journal.path.read_bytes()
                    inode, before = path.stat().st_ino, case.project_snapshot()
                    prefix = path.read_bytes()
                    plan = self.plan(case, journal)
                    self.assertEqual(case.project_snapshot(), before)
                    self.assertEqual(path.read_bytes(), prefix)
                    self.assertLessEqual(
                        len(plan.canonical_bytes),
                        capacities.require_source_recovery_capacity(reservation)[
                            "stage_recovery_plan_bytes"
                        ],
                    )
                    document = plan.to_dict()
                    self.assertEqual(
                        document["append_bytes"], len(expected) - len(prefix)
                    )
                    self.assertFalse(document["execution_authorized"])
                    self.assertFalse(document["qualified"])
                    with self.acquire(case, plan) as owner:
                        self.assertFalse(path.exists())
                        self.assertEqual(owner.journal.path.stat().st_ino, inode)
                        self.assertEqual(owner.journal.path.read_bytes(), expected)
                        self.assertEqual(case.project_snapshot(), before)
                        self.assertEqual(owner.observe().to_dict()["progress"], 0)
                        case.lease(owner.journal.path, busy=True)
                        self.assertTrue(owner.execute_all().to_dict()["complete"])
                        self.assertFalse(owner.observe().to_dict()["qualified"])
                    case.lease(owner.journal.path, busy=False)
                    self.assertEqual(journal.path.read_bytes(), old_bytes)
                    prefix = "" if layout == "." else layout + "/"
                    source = case.root / (prefix + "src/data")
                    self.assertEqual(source.read_bytes(), b"original bytes\0")
                    self.assertEqual(
                        source.stat().st_ino,
                        (case.root / (prefix + "src/peer")).stat().st_ino,
                    )
                    self.assertEqual(source.stat().st_mode & 0o777, 0o751)
                    self.assertEqual(os.readlink(case.root / (prefix + "alias")), "src")

    def test_foreign_bytes_modes_links_and_symlinks_are_preserved(self):
        for change in ("bytes", "mode", "hardlink", "symlink"):
            with self.subTest(change=change):
                case, _, journal, path, _ = self.fixture()
                if change == "bytes":
                    path.write_bytes(b"foreign staged content")
                elif change == "mode":
                    path.chmod(0o644)
                elif change == "hardlink":
                    os.link(path, path.with_name("external-alias"))
                else:
                    target = path.with_name("foreign")
                    target.write_bytes(b"preserve target")
                    path.unlink()
                    path.symlink_to(target)
                before = case.project_snapshot()
                with self.assertRaises(ValueError):
                    self.plan(case, journal)
                self.assertEqual(case.project_snapshot(), before)
                if change == "bytes":
                    self.assertEqual(path.read_bytes(), b"foreign staged content")
                elif change == "symlink":
                    self.assertEqual(path.readlink().read_bytes(), b"preserve target")

    def test_missing_acknowledgement_rehashed_fields_and_stale_prefix_refuse(self):
        case, _, journal, path, expected = self.fixture()
        plan = self.plan(case, journal)
        before, raw = case.project_snapshot(), path.read_bytes()
        for overrides in (
            {"acknowledge": False},
            {"expected_plan_identity": "sha256:" + "f" * 64},
        ):
            with self.assertRaises(ValueError), self.acquire(case, plan, **overrides):
                self.fail("Unacknowledged stage recovered")
        for field, value in (
            ("append_bytes", 0),
            ("prefix_bytes", 0),
            ("stage_physical", [0] * 9),
            ("journal_identity", "sha256:" + "f" * 64),
            ("execution_authorized", True),
            ("qualified", True),
            ("future", True),
        ):
            document = plan.to_dict()
            document[field] = value
            forged = replace(
                plan,
                identity=canonical_identity(document).uri,
                canonical_bytes=canonical_json_bytes(document),
            )
            with (
                self.subTest(field=field),
                self.assertRaises(ValueError),
                self.acquire(case, forged),
            ):
                self.fail("Rehashed stage plan recovered")
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(case.project_snapshot(), before)
        with path.open("ab") as handle:
            handle.write(expected[len(raw) : len(raw) + 5])
        with self.assertRaises(ValueError), self.acquire(case, plan):
            self.fail("Stale prefix silently recovered")
        fresh = self.plan(case, journal)
        self.assertNotEqual(fresh.identity, plan.identity)
        with self.acquire(case, fresh) as owner:
            owner.observe()

    def test_native_append_failure_retains_prefix_and_requires_a_fresh_plan(self):
        case, _, journal, path, expected = self.fixture()
        plan = self.plan(case, journal)
        before, raw = case.project_snapshot(), path.read_bytes()
        native = os.write

        def fail(descriptor, content):
            native(descriptor, content[:5])
            raise OSError("controlled partial append")

        with (
            patch.object(recovery.os, "write", fail),
            self.assertRaises(OSError),
            self.acquire(case, plan),
        ):
            self.fail("Failed append yielded execution")
        self.assertEqual(path.read_bytes(), expected[: len(raw) + 5])
        self.assertEqual(case.project_snapshot(), before)
        with self.assertRaises(ValueError), self.acquire(case, plan):
            self.fail("Stale failed-append plan recovered")
        with self.acquire(case, self.plan(case, journal)) as owner:
            self.assertEqual(owner.journal.path.read_bytes(), expected)
            owner.execute_all()

    def test_same_byte_stage_replacement_after_append_refuses_before_publication(self):
        case, _, journal, path, expected = self.fixture()
        plan = self.plan(case, journal)
        native = recovery._append_staged_direction

        def swap(*args, **kwargs):
            result = native(*args, **kwargs)
            other = path.with_name("replacement")
            other.write_bytes(expected)
            other.chmod(0o600)
            other.replace(path)
            return result

        before = case.project_snapshot()
        with (
            patch.object(recovery, "_append_staged_direction", swap),
            self.assertRaises(ValueError),
            self.acquire(case, plan),
        ):
            self.fail("Replaced append adopted")
        self.assertTrue(path.exists())
        self.assertEqual(path.read_bytes(), expected)
        self.assertEqual(case.project_snapshot(), before)

    def test_stage_lease_contention_budget_and_closing_changes_refuse(self):
        case, _, journal, path, _ = self.fixture()
        plan = self.plan(case, journal)
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            _acquire(descriptor, path, timeout_seconds=0)
            with self.assertRaises(CacheLockError), self.acquire(case, plan):
                self.fail("Contended stage acquired")
        finally:
            _release(descriptor)
            os.close(descriptor)
        before, raw = case.project_snapshot(), path.read_bytes()
        with (
            patch.object(capacities, "_RECORD_BYTES", 1),
            patch.object(recovery.os, "write") as write,
        ):
            with self.assertRaises(ValueError), self.acquire(case, plan):
                self.fail("Exhausted budget acquired")
            write.assert_not_called()
        self.assertEqual(case.project_snapshot(), before)
        self.assertEqual(path.read_bytes(), raw)
        native = plans.require_current_source_recovery_direction_plan

        def change(*args, **kwargs):
            native(*args, **kwargs)
            with path.open("ab") as handle:
                handle.write(b"foreign")

        with (
            patch.object(
                plans, "require_current_source_recovery_direction_plan", change
            ),
            self.assertRaises(ValueError),
        ):
            self.plan(case, journal)
        self.assertTrue(path.read_bytes().endswith(b"foreign"))

    def test_fresh_producer_and_recovery_process_crashes_resume_from_current_prefix(
        self,
    ):
        _, case, reservation, journal = self.original()
        script = """
import os,sys
from pathlib import Path
from unittest.mock import patch
from literate_ai.adapters import retained_layout_source_recovery_direction as d
from literate_ai.adapters import retained_layout_source_recovery_stage as r
from literate_ai.adapters import retained_layout_source_recovery_stage_plan as p
from literate_ai.adapters.retained_layout_source_recovery_direction_plan import (
 plan_source_recovery_direction)
from literate_ai.adapters.retained_layout_source_recovery_journal import (
 read_source_recovery_journal)
root,source,source_id,path,identity,mode=sys.argv[1:]
root=Path(root)
journal=read_source_recovery_journal(Path(path),project_root=root,
 reservation_path=Path(source),expected_reservation_identity=source_id,
 expected_identity=identity)
print(os.getpid(),flush=True)
if mode=='produce':
 plan=plan_source_recovery_direction(root,journal,direction='finish')
 def crash(fd,parent,name,content,mode):
  os.write(fd,content[:13])
  os._exit(23)
 with patch.object(d,'_fill_file',crash):
  with d.acquire_source_recovery_direction_execution(root,plan=plan,
   expected_plan_identity=plan.identity,acknowledge=True):
   raise AssertionError('producer crash missed')
else:
 plan=p.plan_source_direction_stage_recovery(root,journal,direction='finish')
 native=os.write
 def crash(fd,content):
  native(fd,content[:5])
  os._exit(24)
 with patch.object(r.os,'write',crash):
  with r.acquire_staged_source_recovery_direction_execution(root,plan=plan,
   expected_plan_identity=plan.identity,acknowledge=True):
   raise AssertionError('recovery crash missed')
"""
        args = [
            sys.executable,
            "-c",
            script,
            str(case.root),
            str(reservation.path),
            reservation.identity,
            str(journal.path),
            journal.identity,
        ]
        before = case.project_snapshot()
        first = subprocess.run(
            [*args, "produce"], capture_output=True, text=True, timeout=180
        )
        self.assertEqual(first.returncode, 23, first.stderr)
        path = directions.source_recovery_direction_stage_path(journal)
        self.assertEqual(path.stat().st_size, 13)
        second = subprocess.run(
            [*args, "recover"], capture_output=True, text=True, timeout=180
        )
        self.assertEqual(second.returncode, 24, second.stderr)
        self.assertNotEqual(first.stdout.strip(), second.stdout.strip())
        self.assertEqual(path.stat().st_size, 18)
        self.assertEqual(case.project_snapshot(), before)
        with self.acquire(case, self.plan(case, journal)) as owner:
            self.assertEqual(case.project_snapshot(), before)
            self.assertTrue(owner.execute_all().to_dict()["complete"])
            with self.assertRaises(TypeError):
                pickle.dumps(owner)
        with self.assertRaises(ValueError):
            owner.observe()

    def test_late_source_or_destination_change_preserves_stage_and_foreign_data(
        self,
    ):
        for change in ("source", "destination"):
            with self.subTest(change=change):
                case, _, journal, path, expected = self.fixture()
                plan = self.plan(case, journal)
                old = journal.path.read_bytes()
                if change == "source":
                    native = recovery._append_staged_direction

                    def mutate(*args, _native=native, _root=case.root, **kwargs):
                        result = _native(*args, **kwargs)
                        (_root / "foreign").write_bytes(b"preserve source change")
                        return result

                    context = patch.object(recovery, "_append_staged_direction", mutate)
                else:
                    native = recovery.publish_file_between_owned_parents_exclusive

                    def mutate(source, destination, _native=native, **kwargs):
                        destination.write_bytes(b"preserve destination change")
                        return _native(source, destination, **kwargs)

                    context = patch.object(
                        recovery, "publish_file_between_owned_parents_exclusive", mutate
                    )
                with (
                    context,
                    self.assertRaises((ValueError, OSError)),
                    self.acquire(case, plan),
                ):
                    self.fail("Concurrent change yielded execution")
                self.assertEqual(path.read_bytes(), expected)
                self.assertEqual(journal.path.read_bytes(), old)
                if change == "source":
                    self.assertEqual(
                        (case.root / "foreign").read_bytes(), b"preserve source change"
                    )
                else:
                    self.assertEqual(
                        Path(plan.to_dict()["journal_path"]).read_bytes(),
                        b"preserve destination change",
                    )
