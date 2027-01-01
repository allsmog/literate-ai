"""Fresh acknowledged resume of real interrupted source-recovery attempts."""

import os
import pickle
import subprocess
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from literate_ai._cache_lock import CacheLockError
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters import retained_layout_source_recovery_execution as actions
from literate_ai.adapters import retained_layout_source_recovery_journal as journals
from literate_ai.adapters import retained_layout_source_recovery_resume_plan as plans
from literate_ai.adapters.retained_layout_source_recovery_observation import (
    observe_source_recovery,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.critical import test_retained_layout_source_recovery_execution as fixtures


@unittest.skipIf(os.name == "nt", "Source recovery resume requires POSIX")
class SourceRecoveryResumeTests(unittest.TestCase):
    def fixture(self, direction="rollback"):
        helper = fixtures.SourceRecoveryExecutionTests()
        self.addCleanup(helper.doCleanups)
        case, reservation, initial = helper.fixture(direction)
        return helper, case, reservation, initial

    def interrupted(self, direction="rollback"):
        helper, case, reservation, initial = self.fixture(direction)
        native = actions.move_source_entry_exclusive
        with helper.acquire(case, initial) as owner:
            journal = owner.journal

            def stop(*args, **kwargs):
                native(*args, **kwargs)
                raise RuntimeError("controlled post-effect interruption")

            with patch.object(actions, "move_source_entry_exclusive", stop):
                with self.assertRaises(RuntimeError):
                    owner.execute_all()
        return case, reservation, journal

    def acquire(self, case, plan, **overrides):
        options = {
            "plan": plan,
            "expected_plan_identity": plan.identity,
            "acknowledge": True,
        }
        options.update(overrides)
        return actions.acquire_source_recovery_resume_execution(case.root, **options)

    def test_finish_and_rollback_resume_exact_remaining_steps_without_rewriting_journal(
        self,
    ):
        for direction in ("finish", "rollback"):
            with self.subTest(direction=direction):
                case, _, journal = self.interrupted(direction)
                raw = journal.path.read_bytes()
                inode = journal.path.stat().st_ino
                plan = plans.plan_source_recovery_resume(case.root, journal)
                document = plan.to_dict()
                self.assertEqual(document["progress"], 1)
                self.assertEqual(
                    document["remaining_steps"],
                    journal.to_dict()["reviewed_plan"]["steps"][1:],
                )
                with self.acquire(case, plan) as owner:
                    self.assertIsInstance(owner, actions.ResumedSourceRecoveryExecution)
                    result = owner.execute_all().to_dict()
                    self.assertTrue(result["complete"])
                    self.assertFalse(result["qualified"])
                    self.assertFalse(result["live_custody_checked"])
                    with self.assertRaises(ValueError):
                        owner.execute_all()
                self.assertEqual(journal.path.read_bytes(), raw)
                self.assertEqual(journal.path.stat().st_ino, inode)

    def test_fresh_producer_and_resumer_process_crashes_are_resumed_by_a_third_owner(
        self,
    ):
        helper, case, reservation, initial = self.fixture()
        script = """
import os,sys
from pathlib import Path
from unittest.mock import patch
from literate_ai.adapters import retained_layout_source_reservation as records
from literate_ai.adapters import retained_layout_source_recovery_plan as first
from literate_ai.adapters import retained_layout_source_recovery_journal as journals
from literate_ai.adapters import retained_layout_source_recovery_resume_plan as resumes
from literate_ai.adapters import retained_layout_source_recovery_execution as actions
root,path,identity,mode,journal_path,journal_identity=sys.argv[1:]
root=Path(root)
if mode=='first':
 stored=records.read_source_placement_reservation(
  root,Path(path),expected_identity=identity)
 plan=first.plan_initial_source_recovery(root,stored,direction='rollback')
 factory=actions.acquire_initial_source_recovery_execution
else:
 journal=journals.read_source_recovery_journal(
  Path(journal_path),project_root=root,reservation_path=Path(path),
  expected_reservation_identity=identity,expected_identity=journal_identity)
 plan=resumes.plan_source_recovery_resume(root,journal)
 factory=actions.acquire_source_recovery_resume_execution
native=actions.move_source_entry_exclusive
def crash(*args,**kwargs):
 native(*args,**kwargs)
 os._exit(23)
with factory(root,plan=plan,expected_plan_identity=plan.identity,
 acknowledge=True) as owner:
 print(str(os.getpid())+' '+owner.journal.identity,flush=True)
 with patch.object(actions,'move_source_entry_exclusive',crash):
  owner.execute_all()
 raise AssertionError('crash callback missed')
"""
        path = journals._journal_path(reservation)
        args = [
            sys.executable,
            "-c",
            script,
            str(case.root),
            str(reservation.path),
            reservation.identity,
        ]
        first = subprocess.run(
            [*args, "first", "-", "-"], capture_output=True, text=True, timeout=90
        )
        self.assertEqual(first.returncode, 23, first.stderr)
        producer, identity = first.stdout.strip().split()
        journal = journals.read_source_recovery_journal(
            path,
            project_root=case.root,
            reservation_path=reservation.path,
            expected_reservation_identity=reservation.identity,
            expected_identity=identity,
        )
        raw = path.read_bytes()
        self.assertEqual(
            observe_source_recovery(case.root, journal).to_dict()["progress"], 1
        )
        second = subprocess.run(
            [*args, "resume", str(path), identity],
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(second.returncode, 23, second.stderr)
        resumer, same_identity = second.stdout.strip().split()
        self.assertNotEqual(producer, resumer)
        self.assertEqual(same_identity, identity)
        self.assertEqual(
            observe_source_recovery(case.root, journal).to_dict()["progress"], 2
        )
        plan = plans.plan_source_recovery_resume(case.root, journal)
        with self.acquire(case, plan) as owner:
            self.assertTrue(owner.execute_all().to_dict()["complete"])
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual((case.root / "src/data").read_bytes(), b"original bytes\0")

    def test_stale_rehashed_direction_progress_steps_and_authority_refuse(self):
        case, _, journal = self.interrupted()
        plan = plans.plan_source_recovery_resume(case.root, journal)
        before = case.project_snapshot()
        for field, value in (
            ("direction", "finish"),
            ("progress", 0),
            ("remaining_steps", []),
            ("qualified", True),
            ("execution_authorized", True),
            ("future", True),
        ):
            document = plan.to_dict()
            document[field] = value
            forged = replace(
                plan,
                identity=canonical_identity(document).uri,
                canonical_bytes=canonical_json_bytes(document),
            )
            with self.subTest(field=field), self.assertRaises(ValueError):
                with self.acquire(case, forged):
                    self.fail("Forged resume plan yielded")
        self.assertEqual(case.project_snapshot(), before)
        with self.acquire(case, plan) as owner:
            owner.execute_all()
        with self.assertRaises(ValueError):
            with self.acquire(case, plan):
                self.fail("Stale resume plan yielded")

    def test_each_of_six_contended_leases_refuses_without_source_or_journal_writes(
        self,
    ):
        case, _, journal = self.interrupted()
        plan = plans.plan_source_recovery_resume(case.root, journal)
        with self.acquire(case, plan) as owner:
            paths = [
                access.root / name
                for access, _, name, _, _ in (*owner.custody._pins, owner._pin)
            ]
            self.assertEqual(len(paths), 6)
            for path in paths:
                case.lease(path, busy=True)
        before = case.project_snapshot()
        raw = journal.path.read_bytes()
        for path in paths:
            with self.subTest(path=path.name):
                descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    _acquire(descriptor, path, timeout_seconds=0)
                    with self.assertRaises(CacheLockError):
                        with self.acquire(case, plan):
                            self.fail("Contended resume owner yielded")
                finally:
                    _release(descriptor)
                    os.close(descriptor)
                for released in paths:
                    case.lease(released, busy=False)
        self.assertEqual(case.project_snapshot(), before)
        self.assertEqual(journal.path.read_bytes(), raw)

    def test_acknowledgement_scope_fork_and_serialization_cannot_recreate_an_owner(
        self,
    ):
        case, _, journal = self.interrupted()
        plan = plans.plan_source_recovery_resume(case.root, journal)
        for options in (
            {"acknowledge": False},
            {"expected_plan_identity": "sha256:" + "f" * 64},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                with self.acquire(case, plan, **options):
                    self.fail("Unacknowledged resume owner yielded")
        with self.acquire(case, plan) as owner:
            with self.assertRaises(TypeError):
                pickle.dumps(owner)
            with self.assertRaises(AttributeError):
                owner.journal = None
            child = os.fork()
            if child == 0:
                try:
                    owner.execute_all()
                except ValueError:
                    os._exit(23)
                os._exit(99)
            _, status = os.waitpid(child, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 23)
            owner.observe()
        with self.assertRaises(ValueError):
            owner.observe()

    def test_changed_source_or_same_byte_journal_replacement_refuses_before_effects(
        self,
    ):
        for change in ("source", "journal"):
            with self.subTest(change=change):
                case, _, journal = self.interrupted()
                plan = plans.plan_source_recovery_resume(case.root, journal)
                with self.acquire(case, plan) as owner:
                    if change == "source":
                        source = case.root / "src/data"
                        if not source.exists():
                            source = case.root / "new/retained/src/data"
                        source.write_bytes(b"foreign changed source")
                    else:
                        raw = journal.path.read_bytes()
                        replacement = case.base / "replacement"
                        replacement.write_bytes(raw)
                        replacement.chmod(0o600)
                        os.replace(replacement, journal.path)
                    with patch.object(actions, "move_source_entry_exclusive") as move:
                        with self.assertRaises(ValueError):
                            owner.execute_all()
                        move.assert_not_called()
                    if change == "source":
                        self.assertEqual(source.read_bytes(), b"foreign changed source")
                    else:
                        self.assertEqual(journal.path.read_bytes(), raw)

    def test_completed_journal_has_no_remaining_steps_and_no_qualification(self):
        case, _, journal = self.interrupted()
        plan = plans.plan_source_recovery_resume(case.root, journal)
        with self.acquire(case, plan) as owner:
            owner.execute_all()
        completed = plans.plan_source_recovery_resume(case.root, journal)
        self.assertEqual(completed.to_dict()["remaining_steps"], [])
        before = case.project_snapshot()
        raw = journal.path.read_bytes()
        with self.acquire(case, completed) as owner:
            result = owner.execute_all().to_dict()
            self.assertTrue(result["complete"])
            self.assertFalse(result["qualified"])
        self.assertEqual(case.project_snapshot(), before)
        self.assertEqual(journal.path.read_bytes(), raw)

    def test_closing_change_and_record_bound_refuse_without_implicit_repair(self):
        case, _, journal = self.interrupted()
        with patch.object(plans, "_RECORD_BYTES", 1):
            with self.assertRaises(ValueError):
                plans.plan_source_recovery_resume(case.root, journal)
        observe = plans.observe_source_recovery
        count = 0

        def edit(*args, **kwargs):
            nonlocal count
            result = observe(*args, **kwargs)
            count += 1
            if count == 1:
                (case.root / "future").write_bytes(b"late future input")
            return result

        with patch.object(plans, "observe_source_recovery", edit):
            with self.assertRaises(ValueError):
                plans.plan_source_recovery_resume(case.root, journal)
        self.assertEqual((case.root / "future").read_bytes(), b"late future input")
