"""Prepared intent continuation through real recovery scopes and native effects."""

from __future__ import annotations

import json
import os
import pickle
import subprocess
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from literate_ai._cache_lock import CacheLockError
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters import retained_layout_action as actions
from literate_ai.adapters import retained_layout_prepared_continuation as continuation
from literate_ai.adapters.retained_layout_recovery import (
    RetainedLayoutMetadataIntent,
    prepare_initial_layout_recovery_intent,
)
from literate_ai.adapters.retained_layout_recovery_custody import (
    acquire_initial_recovery_custody,
)
from literate_ai.adapters.retained_layout_recovery_execution import (
    acquire_initial_metadata_recovery,
)
from literate_ai.adapters.retained_layout_recovery_journal import (
    prepare_initial_recovery_journal,
)
from literate_ai.adapters.retained_layout_recovery_plan import (
    plan_initial_layout_recovery,
)
from literate_ai.adapters.retained_layout_recovery_resume_plan import (
    plan_initial_journal_recovery,
)
from literate_ai.adapters.retained_layout_runtime_recovery_history import (
    plan_runtime_recovery_successor,
)
from tests.critical import test_retained_layout_runtime_recovery_handoff as fixtures


@unittest.skipIf(os.name == "nt", "Native POSIX prepared metadata continuation")
class PreparedMetadataContinuationTests(unittest.TestCase):
    def fixture(self, direction="finish"):
        self.base = fixtures.RecoveredRuntimeHandoffTests("runTest")
        self.base.fixture()
        self.addCleanup(self.base.doCleanups)
        self.case = self.base.case
        self.publication = self.base.base.publication
        self.layout_id = "sha256:" + "a" * 64
        with self.base.acquire() as runtime:
            runtime.recover_all()
            custody = runtime.handoff()
            self.intent = prepare_initial_layout_recovery_intent(
                self.case.root,
                self.case.original,
                custody,
                recovery_root=self.case.store,
                reviewed_plan_identity=self.layout_id,
                metadata=(
                    RetainedLayoutMetadataIntent("alpha.json", b"alpha"),
                    RetainedLayoutMetadataIntent("new/deep/data", b"new"),
                ),
            )
            self.previous, self.observation = runtime.saved, runtime.observation
        self.runtime_plan = plan_runtime_recovery_successor(
            self.case.root,
            self.publication.path,
            self.previous.path,
            expected_publication_identity=self.publication.identity,
            expected_recovery_identity=self.previous.identity,
            expected_observation_identity=self.observation.identity,
        )
        self.plan = self.make_plan(direction)

    def make_plan(self, direction="finish"):
        return continuation.plan_prepared_metadata_continuation(
            self.case.root,
            self.publication.path,
            self.intent.path,
            runtime_plan=self.runtime_plan,
            expected_intent_identity=self.intent.identity,
            expected_layout_plan_identity=self.layout_id,
            direction=direction,
        )

    def acquire(self, **overrides):
        arguments = dict(
            runtime_plan=self.runtime_plan,
            plan=self.plan,
            expected_plan_identity=self.plan.identity,
            acknowledge=True,
        )
        arguments.update(overrides)
        return continuation.acquire_prepared_metadata_continuation(
            self.case.root, self.publication.path, self.intent.path, **arguments
        )

    def footprint(self):
        return {
            str(p.relative_to(self.case.root)): (
                continuation._file_stamp(p.lstat()),
                p.read_bytes() if p.is_file() else None,
            )
            for p in (self.case.root, *self.case.root.rglob("*"))
        }

    def recover_action(self, direction="finish"):
        plan = plan_initial_layout_recovery(
            self.case.root,
            self.intent.path,
            expected_intent_identity=self.intent.identity,
            direction=direction,
        )
        self.assertEqual(plan.to_dict()["blocked_reasons"], [])
        with acquire_initial_recovery_custody(
            self.case.root,
            self.intent.path,
            plan=plan,
            expected_plan_identity=plan.identity,
            acknowledge=True,
        ) as bare:
            journal = prepare_initial_recovery_journal(
                bare, expected_plan_identity=plan.identity
            )
        observed = plan_initial_journal_recovery(
            self.case.root,
            self.intent.path,
            journal.path,
            expected_intent_identity=self.intent.identity,
            expected_journal_identity=journal.identity,
        )
        with acquire_initial_metadata_recovery(
            self.case.root,
            self.intent.path,
            journal.path,
            plan=observed,
            expected_plan_identity=observed.identity,
            acknowledge=True,
        ) as owner:
            owner.recover_all()

    def test_finish_reuses_intent_and_existing_publisher_under_recovered_custody(self):
        self.fixture()
        before = self.intent.canonical_bytes
        primary_node = self.case.primary.stat().st_ino
        with patch("fcntl.flock", side_effect=AssertionError("planning lease")):
            self.assertEqual(self.make_plan(), self.plan)
        with self.acquire() as owner:
            result = owner.apply()
            self.assertEqual(result["metadata_state"], "published")
            self.assertFalse(result["mutation_authorized"])
            with self.assertRaisesRegex(ValueError, "creation is unproven"):
                owner.runtime._state.custody.require_primary_creation(self.case.root)
            with self.assertRaises(ValueError):
                owner.apply()
        self.assertEqual(self.intent.canonical_bytes, before)
        self.assertEqual((self.case.root / "alpha.json").read_bytes(), b"alpha")
        self.assertEqual((self.case.root / "new/deep/data").read_bytes(), b"new")
        self.assertEqual(self.case.source.read_bytes(), b"original source")
        self.assertEqual(self.case.primary.stat().st_ino, primary_node)
        self.assertFalse(self.case.hint.exists())

    def test_no_action_rollback_leaves_every_project_node_unchanged(self):
        self.fixture("rollback")
        before = self.footprint()
        with self.acquire() as owner:
            self.assertIsNone(owner.metadata)
            result = owner.apply()
            self.assertEqual(result["metadata_state"], "absent")
            self.assertFalse(owner.runtime._state.started)
            self.case.assert_busy(self.case.primary)
        self.assertEqual(self.footprint(), before)
        self.assertFalse(continuation._action_path(self.intent).exists())
        self.assertTrue(self.intent.path.is_dir())

    def test_missing_ack_wrong_identity_and_wrong_layout_create_no_attempt(self):
        self.fixture()
        before = set(self.case.store.iterdir())
        for arguments in (
            {"acknowledge": False},
            {"expected_plan_identity": "sha256:" + "f" * 64},
        ):
            with self.assertRaises(ValueError):
                with self.acquire(**arguments):
                    self.fail("Invalid acknowledgement acquired continuation")
        with self.assertRaisesRegex(ValueError, "layout acknowledgement"):
            continuation.plan_prepared_metadata_continuation(
                self.case.root,
                self.publication.path,
                self.intent.path,
                runtime_plan=self.runtime_plan,
                expected_intent_identity=self.intent.identity,
                expected_layout_plan_identity="sha256:" + "f" * 64,
            )
        self.assertEqual(set(self.case.store.iterdir()), before)

    def test_stale_source_refuses_before_allocating_attempt_or_action(self):
        self.fixture()
        self.case.source.write_bytes(b"changed")
        before = set(self.case.store.iterdir())
        with self.assertRaisesRegex(ValueError, "stale"):
            with self.acquire():
                self.fail("Stale source acquired continuation")
        self.assertEqual(set(self.case.store.iterdir()), before)
        self.assertEqual(self.case.source.read_bytes(), b"changed")

    def test_existing_foreign_action_is_blocked_and_never_overwritten(self):
        self.fixture()
        action = continuation._action_path(self.intent)
        action.mkdir(mode=0o700)
        (action / "foreign").write_bytes(b"foreign")
        current = self.make_plan()
        self.assertIn(
            "metadata-action-already-present", current.to_dict()["blocked_reasons"]
        )
        before = set(self.case.store.iterdir())
        with self.assertRaises(ValueError):
            with self.acquire(plan=current, expected_plan_identity=current.identity):
                self.fail("Existing action acquired continuation")
        self.assertEqual((action / "foreign").read_bytes(), b"foreign")
        self.assertEqual(set(self.case.store.iterdir()), before)

    def test_action_race_after_intent_lease_refuses_before_runtime_project_effects(
        self,
    ):
        self.fixture()
        pin = continuation._pin
        action = continuation._action_path(self.intent)

        def collide(*args, **kwargs):
            result = pin(*args, **kwargs)
            action.mkdir(mode=0o700)
            (action / "foreign").write_bytes(b"foreign")
            return result

        before = self.footprint()
        with (
            patch.object(continuation, "_pin", side_effect=collide),
            self.assertRaises(FileExistsError),
        ):
            with self.acquire():
                self.fail("Raced action acquired continuation")
        self.assertEqual(self.footprint(), before)
        self.assertEqual((action / "foreign").read_bytes(), b"foreign")

    def test_intent_record_contention_preserves_project_and_old_intent(self):
        self.fixture()
        path = self.intent.path / "intent.json"
        before = self.footprint()
        descriptor = os.open(path, os.O_RDONLY)
        try:
            _acquire(descriptor, path, timeout_seconds=0)
            with self.assertRaises(CacheLockError):
                with self.acquire():
                    self.fail("Contended intent acquired continuation")
        finally:
            _release(descriptor)
            os.close(descriptor)
        self.assertEqual(self.footprint(), before)
        self.assertEqual(path.read_bytes(), self.intent.canonical_bytes)

    def test_failure_after_private_action_publication_keeps_recoverable_action(self):
        self.fixture()
        acquire = continuation.acquire_initial_metadata_action

        @contextmanager
        def fail(*args, **kwargs):
            with acquire(*args, **kwargs):
                raise OSError("after action publication")
                yield

        with (
            patch.object(
                continuation, "acquire_initial_metadata_action", side_effect=fail
            ),
            self.assertRaisesRegex(OSError, "after action publication"),
        ):
            with self.acquire():
                self.fail("Interrupted preparation yielded continuation")
        self.assertFalse((self.case.root / "alpha.json").exists())
        self.assertTrue(continuation._action_path(self.intent).is_dir())
        self.recover_action()
        self.assertEqual((self.case.root / "alpha.json").read_bytes(), b"alpha")

    def test_foreign_directory_race_keeps_partial_metadata_and_foreign_input(self):
        self.fixture()
        publish = actions.publish_directory_between_owned_parents_exclusive

        def collide(source, target, **kwargs):
            target.mkdir()
            (target / "foreign").write_bytes(b"foreign")
            return publish(source, target, **kwargs)

        with self.acquire() as owner:
            with (
                patch.object(
                    actions,
                    "publish_directory_between_owned_parents_exclusive",
                    side_effect=collide,
                ),
                self.assertRaises(FileExistsError),
            ):
                owner.apply()
        self.assertEqual((self.case.root / "alpha.json").read_bytes(), b"alpha")
        self.assertEqual((self.case.root / "new/foreign").read_bytes(), b"foreign")
        self.assertEqual(self.case.source.read_bytes(), b"original source")

    def test_scope_expiry_fork_and_serialization_do_not_restore_a_continuation(self):
        self.fixture("rollback")
        with self.acquire() as owner:
            with self.assertRaises(TypeError):
                pickle.dumps(owner)
            pid = os.fork()
            if pid == 0:
                try:
                    owner.apply()
                except ValueError:
                    os._exit(0)
                os._exit(24)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)
            owner.apply()
        with self.assertRaisesRegex(ValueError, "no longer live"):
            owner.apply()

    def test_real_crashes_after_action_preparation_or_first_metadata_effect_resume(
        self,
    ):
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters import retained_layout_prepared_continuation as continuation
from literate_ai.adapters import retained_layout_action as actions
from literate_ai.adapters.retained_layout_runtime_recovery_history import (
 plan_runtime_recovery_successor,
)
root,pub,parent,intent=map(Path,sys.argv[1:5])
pub_id,parent_id,obs_id,intent_id,layout_id,kind=sys.argv[5:11]
runtime=plan_runtime_recovery_successor(root,pub,parent,
 expected_publication_identity=pub_id,expected_recovery_identity=parent_id,
 expected_observation_identity=obs_id)
plan=continuation.plan_prepared_metadata_continuation(root,pub,intent,
 runtime_plan=runtime,expected_intent_identity=intent_id,
 expected_layout_plan_identity=layout_id)
with continuation.acquire_prepared_metadata_continuation(root,pub,intent,
 runtime_plan=runtime,plan=plan,expected_plan_identity=plan.identity,
 acknowledge=True) as owner:
 print(json.dumps({'action_path':str(owner.metadata.path)}),flush=True)
 if kind=='prepared':os._exit(23)
 publish=actions.publish_file_between_owned_parents_exclusive
 def crash(*args,**kwargs):
  publish(*args,**kwargs)
  os._exit(23)
 actions.publish_file_between_owned_parents_exclusive=crash
 owner.apply()
"""
        for kind in ("prepared", "metadata"):
            with self.subTest(kind=kind):
                self.fixture()
                primary_node = self.case.primary.stat().st_ino
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        script,
                        str(self.case.root),
                        str(self.publication.path),
                        str(self.previous.path),
                        str(self.intent.path),
                        self.publication.identity,
                        self.previous.identity,
                        self.observation.identity,
                        self.intent.identity,
                        self.layout_id,
                        kind,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 23, result.stderr)
                self.assertTrue(Path(json.loads(result.stdout)["action_path"]).is_dir())
                self.recover_action()
                self.assertEqual((self.case.root / "alpha.json").read_bytes(), b"alpha")
                self.assertEqual(
                    (self.case.root / "new/deep/data").read_bytes(), b"new"
                )
                self.assertEqual(self.case.source.read_bytes(), b"original source")
                self.assertEqual(self.case.primary.stat().st_ino, primary_node)
