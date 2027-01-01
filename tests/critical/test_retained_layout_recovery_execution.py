"""Actual metadata recovery effects, native crash/resume and retained refusals."""

from __future__ import annotations

import json
import os
import pickle
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai._cache_lock import CacheLockError
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters import retained_layout_recovery_execution as execution
from literate_ai.adapters.lifecycle_lock import project_lifecycle_lock_path
from literate_ai.adapters.retained_layout_recovery import read_layout_recovery_intent
from literate_ai.contracts.identity import ContentIdentity
from tests.critical import test_retained_layout_recovery_resume_plan as cases


@unittest.skipIf(os.name == "nt", "Native POSIX recovery execution")
class InitialMetadataRecoveryExecutionTests(unittest.TestCase):
    def fixture(self, state="published", direction="rollback"):
        self.case = cases.JournalRecoveryPlanningTests("runTest")
        self.case.fixture(state, direction)
        self.addCleanup(self.case.doCleanups)
        self.f = self.case.f

    def acquire(self, plan=None, **overrides):
        plan = self.case.observe() if plan is None else plan
        arguments = dict(
            plan=plan, expected_plan_identity=plan.identity, acknowledge=True
        )
        arguments.update(overrides)
        return execution.acquire_initial_metadata_recovery(
            self.f.root, self.case.intent.path, self.case.journal.path, **arguments
        )

    def test_real_rollback_preserves_original_source_records_and_canonical_primary(
        self,
    ):
        self.fixture()
        original = self.f.root / "original"
        primary = project_lifecycle_lock_path(self.f.root)
        before = {
            path: (path.read_bytes(), path.stat().st_ino)
            for path in (original, primary, self.case.record, self.case.journal.path)
        }
        with self.acquire() as owner:
            document = owner.recover_all().to_dict()
            self.assertEqual(document["blocked_reasons"], [])
            self.assertTrue(document["source"]["original_unchanged"])
            self.assertEqual(
                [row["state"] for row in document["steps"]], ["staged", "staged"]
            )
            self.assertFalse(document["mutation_authorized"])
        self.assertFalse((self.f.root / "alpha.json").exists())
        self.assertFalse((self.f.root / "new").exists())
        for path, expected in before.items():
            self.assertEqual((path.read_bytes(), path.stat().st_ino), expected)
        with self.assertRaisesRegex(ValueError, "no longer live"):
            owner.recover_all()

    def test_real_finish_and_fresh_noop_resume_preserve_both_published_nodes(self):
        self.fixture("staged", "finish")
        with self.acquire() as owner:
            document = owner.recover_all().to_dict()
            self.assertEqual(
                [row["state"] for row in document["steps"]], ["published", "published"]
            )
        before = self.f.footprint()
        with self.acquire() as owner:
            owner.recover_all()
        self.assertEqual(self.f.footprint(), before)
        self.assertEqual((self.f.root / "alpha.json").read_bytes(), b"alpha")
        self.assertEqual((self.f.root / "new/deep/data").read_bytes(), b"new")

    def test_missing_acknowledgement_wrong_hash_and_stale_source_refuse_before_effects(
        self,
    ):
        self.fixture()
        plan = self.case.observe()
        before = self.f.footprint()
        for override in (
            {"acknowledge": False},
            {"acknowledge": 1},
            {"expected_plan_identity": "sha256:" + "b" * 64},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                with self.acquire(plan, **override):
                    self.fail("Unacknowledged execution yielded")
        self.assertEqual(self.f.footprint(), before)
        (self.f.root / "original").write_bytes(b"operator edit")
        before = self.f.footprint()
        with self.assertRaises(ValueError):
            with self.acquire(plan):
                self.fail("Stale plan yielded")
        self.assertEqual(self.f.footprint(), before)

    def test_each_of_three_live_leases_refuses_and_releases_prior_leases(self):
        self.fixture()
        paths = (
            project_lifecycle_lock_path(self.f.root),
            self.case.record,
            self.case.journal.path,
        )
        for path in paths:
            with self.subTest(path=path):
                descriptor = os.open(path, os.O_RDONLY)
                try:
                    _acquire(descriptor, path, timeout_seconds=0)
                    before = self.f.footprint()
                    with self.assertRaises(CacheLockError):
                        with self.acquire():
                            self.fail("Contended execution yielded")
                    for free in paths:
                        self.f.assert_lease(free, busy=free == path)
                    self.assertEqual(self.f.footprint(), before)
                finally:
                    _release(descriptor)
                    os.close(descriptor)

    def test_partial_rollback_refusal_then_fresh_acknowledged_resume(self):
        self.fixture()
        with self.acquire() as owner:
            with (
                patch.object(
                    execution,
                    "publish_directory_between_owned_parents_exclusive",
                    side_effect=OSError("before group"),
                ),
                self.assertRaisesRegex(OSError, "before group"),
            ):
                owner.recover_all()
            partial = owner.inspect().to_dict()
            self.assertEqual(
                [row["state"] for row in partial["steps"]], ["staged", "published"]
            )
        with self.acquire() as owner:
            document = owner.recover_all().to_dict()
        self.assertEqual(
            [row["state"] for row in document["steps"]], ["staged", "staged"]
        )

    def test_failure_after_native_rename_retains_effect_and_supports_noop_resume(self):
        self.fixture()
        publish = execution.publish_directory_between_owned_parents_exclusive

        def after_effect(*args, **kwargs):
            publish(*args, **kwargs)
            raise OSError("after native group")

        with self.acquire() as owner:
            with (
                patch.object(
                    execution,
                    "publish_directory_between_owned_parents_exclusive",
                    side_effect=after_effect,
                ),
                self.assertRaisesRegex(OSError, "after native group"),
            ):
                owner.recover_all()
            self.assertEqual(
                [row["state"] for row in owner.inspect().to_dict()["steps"]],
                ["staged", "staged"],
            )
        before = self.f.footprint()
        with self.acquire() as owner:
            owner.recover_all()
        self.assertEqual(self.f.footprint(), before)

    def test_foreign_stage_race_is_preserved_and_reported_unresolved(self):
        self.fixture()
        publish = execution.publish_file_between_owned_parents_exclusive

        def foreign(source, destination, **kwargs):
            destination.write_bytes(b"foreign stage")
            return publish(source, destination, **kwargs)

        with self.acquire() as owner:
            with (
                patch.object(
                    execution,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=foreign,
                ),
                self.assertRaises(FileExistsError),
            ):
                owner.recover_all()
            self.assertIn(
                "publication-state-unresolved",
                owner.inspect().to_dict()["blocked_reasons"],
            )
        self.assertEqual((self.f.root / "alpha.json").read_bytes(), b"alpha")
        self.assertEqual(
            (self.case.record.parent / "files/f000000").read_bytes(), b"foreign stage"
        )

    def test_source_edit_after_effect_is_preserved_and_refuses_closing_acceptance(self):
        self.fixture()
        publish = execution.publish_file_between_owned_parents_exclusive

        def edit(*args, **kwargs):
            result = publish(*args, **kwargs)
            (self.f.root / "original").write_bytes(b"concurrent original edit")
            return result

        with self.acquire() as owner:
            with (
                patch.object(
                    execution,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=edit,
                ),
                self.assertRaisesRegex(ValueError, "unexpected node or source"),
            ):
                owner.recover_all()
            self.assertIn(
                "original-source-changed-or-unobserved",
                owner.inspect().to_dict()["blocked_reasons"],
            )
        self.assertEqual(
            (self.f.root / "original").read_bytes(), b"concurrent original edit"
        )

    def test_restored_metadata_mode_does_not_stale_next_effect(self):
        self.fixture()
        publish = execution.publish_directory_between_owned_parents_exclusive
        staged = self.case.record.parent / "files/f000000"

        def touch_previous(*args, **kwargs):
            result = publish(*args, **kwargs)
            mode = staged.stat().st_mode & 0o777
            staged.chmod(mode ^ 0o100)
            staged.chmod(mode)
            return result

        with self.acquire() as owner:
            with (
                patch.object(
                    execution,
                    "publish_directory_between_owned_parents_exclusive",
                    side_effect=touch_previous,
                ),
            ):
                owner.recover_all()
            # The bytes, native identity and final mode remain the same.
            self.assertEqual(owner.inspect().to_dict()["blocked_reasons"], [])
        self.assertEqual(staged.read_bytes(), b"alpha")

    def test_owner_cannot_be_serialized_or_used_in_fork(self):
        self.fixture()
        with self.acquire() as owner:
            with self.assertRaises(TypeError):
                pickle.dumps(owner)
            pid = os.fork()
            if pid == 0:
                try:
                    owner.recover_all()
                except ValueError:
                    os._exit(0)
                os._exit(24)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)
            owner.revalidate()

    def test_crashed_producer_diagnostic_is_preserved_even_when_independently_leased(
        self,
    ):
        self.case = cases.JournalRecoveryPlanningTests("runTest")
        self.f = cases.fixtures.InitialLayoutRecoveryCustodyTests("runTest")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.case.f = self.f
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters import retained_layout_action as actions
from literate_ai.adapters.lifecycle_lock import _project_lifecycle_custody
from literate_ai.adapters.retained_layout_inventory import (
 observe_original_retained_namespace,
)
from literate_ai.adapters.retained_layout_recovery import (
 RetainedLayoutMetadataIntent,prepare_initial_layout_recovery_intent,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits
root,store=map(Path,sys.argv[1:])
original=observe_original_retained_namespace(root,RetainedProjectLimits(100,4096,32768))
identity='sha256:'+'a'*64
with _project_lifecycle_custody(
 root,operation='onboard-adopt',_require_new_primary=True,
) as custody:
 intent=prepare_initial_layout_recovery_intent(root,original,custody,
  recovery_root=store,reviewed_plan_identity=identity,
  metadata=(RetainedLayoutMetadataIntent('alpha.json',b'alpha'),))
 print(json.dumps({'path':str(intent.path),'identity':intent.identity}),flush=True)
 with actions.acquire_initial_metadata_action(root,original,custody,intent,
  expected_intent_identity=intent.identity,expected_plan_identity=identity,
  acknowledge=True) as action:
  action.publish_all()
  os._exit(23)
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.f.root), str(self.f.store)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 23, result.stderr)
        marker = json.loads(result.stdout)
        self.case.intent = read_layout_recovery_intent(
            Path(marker["path"]),
            project_root=self.f.root,
            expected_identity=marker["identity"],
        )
        self.case.record = (
            self.case.intent.path.parent
            / ("action-" + ContentIdentity.parse_uri(self.case.intent.identity).digest)
            / "action.json"
        )
        initial = self.f.plan(self.case.intent)
        with self.f.acquire(self.case.intent, initial) as custody:
            self.case.journal = cases.prepare_initial_recovery_journal(
                custody, expected_plan_identity=initial.identity
            )
        primary = project_lifecycle_lock_path(self.f.root)
        hint = primary.with_name(primary.name + ".owner.json")
        before = (hint.read_bytes(), hint.stat().st_ino, primary.stat().st_ino)
        descriptor = os.open(hint, os.O_RDONLY)
        try:
            _acquire(descriptor, hint, timeout_seconds=0)
            with self.acquire() as owner:
                result = owner.recover_all().to_dict()
                self.f.assert_lease(hint, busy=True)
            self.assertEqual(result["blocked_reasons"], [])
            self.assertEqual(result["steps"][0]["state"], "staged")
            self.assertEqual(
                (hint.read_bytes(), hint.stat().st_ino, primary.stat().st_ino), before
            )
        finally:
            _release(descriptor)
            os.close(descriptor)

    def test_actual_child_crash_releases_three_leases_and_resumes_from_current_nodes(
        self,
    ):
        self.fixture()
        script = """
import os,sys
from pathlib import Path
from literate_ai.adapters import retained_layout_recovery_execution as execution
from literate_ai.adapters.retained_layout_recovery_resume_plan import (
 plan_initial_journal_recovery,
)
root,intent,journal=map(Path,sys.argv[1:4]);iid,jid=sys.argv[4:6]
phase=sys.argv[6]
plan=plan_initial_journal_recovery(root,intent,journal,
 expected_intent_identity=iid,expected_journal_identity=jid)
publish=execution.publish_directory_between_owned_parents_exclusive
def crash(*args,**kwargs):
 if phase=='before-group':
  os._exit(23)
 publish(*args,**kwargs)
 os._exit(23)
execution.publish_directory_between_owned_parents_exclusive=crash
with execution.acquire_initial_metadata_recovery(root,intent,journal,
 plan=plan,expected_plan_identity=plan.identity,acknowledge=True) as owner:
 owner.recover_all()
"""
        self.run_crash_case(script, "after-group")
        self.fixture()
        self.run_crash_case(script, "before-group")

    def run_crash_case(self, script, phase):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(self.f.root),
                str(self.case.intent.path),
                str(self.case.journal.path),
                self.case.intent.identity,
                self.case.journal.identity,
                phase,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 23, result.stderr)
        before = self.f.footprint()
        before_states = [row["state"] for row in self.case.observe().to_dict()["steps"]]
        self.assertEqual(
            before_states,
            ["staged", "published" if phase == "before-group" else "staged"],
        )
        with self.acquire() as owner:
            document = owner.recover_all().to_dict()
        self.assertEqual(document["blocked_reasons"], [])
        self.assertEqual(
            [row["state"] for row in document["steps"]], ["staged", "staged"]
        )
        if phase == "after-group":
            self.assertEqual(self.f.footprint(), before)
