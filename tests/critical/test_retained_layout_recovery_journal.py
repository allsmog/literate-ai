"""Real durable journal publication, preserved failures and data-only read-back."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai._filesystem import encode_stat_stamp
from literate_ai.adapters import retained_layout_recovery_journal as journals
from literate_ai.adapters.lifecycle_lock import project_lifecycle_lock_path
from literate_ai.adapters.retained_layout_action import acquire_initial_metadata_action
from literate_ai.adapters.retained_layout_inventory import (
    observe_original_namespace_under_lifecycle_lock,
)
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
from literate_ai.adapters.retained_layout_recovery_plan import (
    plan_initial_layout_recovery,
)
from literate_ai.adapters.retained_layout_recovery_resume_plan import (
    plan_initial_journal_recovery,
)
from literate_ai.adapters.retained_layout_runtime_recovery_history import (
    plan_runtime_recovery_successor,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.critical import test_retained_layout_recovery_custody as fixtures
from tests.critical import (
    test_retained_layout_runtime_recovery_handoff as runtime_fixtures,
)


@unittest.skipIf(os.name == "nt", "Native POSIX recovery journal publication")
class InitialRecoveryJournalTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.InitialLayoutRecoveryCustodyTests("runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.intent, self.record = self.fixture.fixture()
        self.plan = self.fixture.plan(self.intent)

    def read(self, stored, **overrides):
        arguments = dict(
            project_root=self.fixture.root,
            intent_path=self.intent.path,
            expected_intent_identity=self.intent.identity,
            expected_identity=stored.identity,
        )
        arguments.update(overrides)
        return journals.read_initial_recovery_journal(stored.path, **arguments)

    def prepare(self, owner):
        return journals.prepare_initial_recovery_journal(
            owner, expected_plan_identity=self.plan.identity
        )

    def legacy(self, stored, *, schema=journals._SCHEMA):
        document = stored.to_dict()
        intent_path = Path(document["intent_path"])
        path = journals._journal_path(intent_path, document["intent_identity"])
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            descriptor = os.open(
                path.name,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=parent,
            )
            try:
                os.fchmod(descriptor, 0o600)
                document["schema"] = schema
                document["record_node"] = encode_stat_stamp(
                    journals._file_stamp(os.fstat(descriptor))[:3]
                )
                raw = canonical_json_bytes(document)
                journals._fill_file(descriptor, parent, path.name, raw, 0o600)
            finally:
                os.close(descriptor)
            os.fsync(parent)
        finally:
            os.close(parent)
        return journals.StoredInitialRecoveryJournal(
            path, canonical_identity(document).uri, raw
        )

    def execute(self, intent, journal, *, root=None):
        root = self.fixture.root if root is None else root
        plan = plan_initial_journal_recovery(
            root,
            intent.path,
            journal.path,
            expected_intent_identity=intent.identity,
            expected_journal_identity=journal.identity,
        )
        with acquire_initial_metadata_recovery(
            root,
            intent.path,
            journal.path,
            plan=plan,
            expected_plan_identity=plan.identity,
            acknowledge=True,
        ) as owner:
            return owner.recover_all()

    def test_version_one_history_remains_readable_beside_a_plan_bound_journal(self):
        with self.fixture.acquire(self.intent, self.plan) as owner:
            current = self.prepare(owner)
        legacy = self.legacy(current)
        self.assertNotEqual(current.path, legacy.path)
        with patch("fcntl.flock", side_effect=AssertionError("historical read lease")):
            self.assertEqual(self.read(legacy), legacy)
            self.assertEqual(self.read(current), current)
        self.assertEqual(current.to_dict()["schema"], journals._PLAN_SCHEMA)

    def test_direction_specific_plans_coexist_and_explicit_finish_executes(self):
        with self.fixture.acquire(self.intent, self.plan) as owner:
            rollback = self.prepare(owner)
        finish_plan = plan_initial_layout_recovery(
            self.fixture.root,
            self.intent.path,
            expected_intent_identity=self.intent.identity,
            direction="finish",
        )
        with self.fixture.acquire(self.intent, finish_plan) as owner:
            finish = journals.prepare_initial_recovery_journal(
                owner, expected_plan_identity=finish_plan.identity
            )
        self.assertNotEqual(rollback.path, finish.path)
        self.assertEqual(self.read(rollback), rollback)
        result = self.execute(self.intent, finish).to_dict()
        self.assertEqual(
            [row["state"] for row in result["steps"]], ["published", "published"]
        )
        self.assertEqual((self.fixture.root / "alpha.json").read_bytes(), b"alpha")
        self.assertEqual(self.read(rollback), rollback)

    def test_new_observation_of_same_direction_has_own_journal_and_rolls_back(self):
        with self.fixture.acquire(self.intent, self.plan) as owner:
            initial = self.prepare(owner)
        finish_plan = plan_initial_layout_recovery(
            self.fixture.root,
            self.intent.path,
            expected_intent_identity=self.intent.identity,
            direction="finish",
        )
        with self.fixture.acquire(self.intent, finish_plan) as owner:
            finish = journals.prepare_initial_recovery_journal(
                owner, expected_plan_identity=finish_plan.identity
            )
        self.execute(self.intent, finish)
        current = self.fixture.plan(self.intent)
        self.assertNotEqual(current.identity, self.plan.identity)
        with self.fixture.acquire(self.intent, current) as owner:
            rollback = journals.prepare_initial_recovery_journal(
                owner, expected_plan_identity=current.identity
            )
        self.assertNotEqual(rollback.path, initial.path)
        result = self.execute(self.intent, rollback).to_dict()
        self.assertEqual(
            [row["state"] for row in result["steps"]], ["staged", "staged"]
        )
        self.assertFalse((self.fixture.root / "alpha.json").exists())
        self.assertEqual(self.read(initial), initial)
        self.assertEqual(self.read(finish), finish)

    def test_version_two_data_at_a_legacy_filename_refuses_without_deletion(self):
        with self.fixture.acquire(self.intent, self.plan) as owner:
            current = self.prepare(owner)
        wrong_path = self.legacy(current, schema=journals._PLAN_SCHEMA)
        before = wrong_path.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "canonical plan-bound"):
            self.read(wrong_path)
        self.assertEqual(wrong_path.path.read_bytes(), before)

    def test_prepared_no_action_journals_survive_fresh_action_and_new_rollback_journal(
        self,
    ):
        base = runtime_fixtures.RecoveredRuntimeHandoffTests("runTest")
        base.fixture()
        self.addCleanup(base.doCleanups)
        case = base.case
        layout_id = "sha256:" + "a" * 64
        with base.acquire() as runtime:
            runtime.recover_all()
            custody = runtime.handoff()
            intent = prepare_initial_layout_recovery_intent(
                case.root,
                case.original,
                custody,
                recovery_root=case.store,
                reviewed_plan_identity=layout_id,
                metadata=(RetainedLayoutMetadataIntent("framework.json", b"owned"),),
            )
            saved, observed = runtime.saved, runtime.observation
        initial = plan_initial_layout_recovery(
            case.root, intent.path, expected_intent_identity=intent.identity
        )
        with acquire_initial_recovery_custody(
            case.root,
            intent.path,
            plan=initial,
            expected_plan_identity=initial.identity,
            acknowledge=True,
        ) as bare:
            no_action = journals.prepare_initial_recovery_journal(
                bare, expected_plan_identity=initial.identity
            )
        legacy = self.legacy(no_action)
        old_bytes = {row.path: row.path.read_bytes() for row in (legacy, no_action)}
        plan = plan_runtime_recovery_successor(
            case.root,
            base.base.publication.path,
            saved.path,
            expected_publication_identity=base.base.publication.identity,
            expected_recovery_identity=saved.identity,
            expected_observation_identity=observed.identity,
        )
        with base.base.acquire(
            plan=plan, expected_plan_identity=plan.identity
        ) as runtime:
            runtime.recover_all()
            custody = runtime.handoff()
            observe_original_namespace_under_lifecycle_lock(
                case.root, case.original, custody
            )
            with acquire_initial_metadata_action(
                case.root,
                case.original,
                custody,
                intent,
                expected_intent_identity=intent.identity,
                expected_plan_identity=layout_id,
                acknowledge=True,
            ) as action:
                action.publish_all()
        primary = project_lifecycle_lock_path(case.root)
        primary_node = primary.stat().st_ino
        with self.assertRaisesRegex(ValueError, "action state changed"):
            plan_initial_journal_recovery(
                case.root,
                intent.path,
                no_action.path,
                expected_intent_identity=intent.identity,
                expected_journal_identity=no_action.identity,
            )
        current = plan_initial_layout_recovery(
            case.root, intent.path, expected_intent_identity=intent.identity
        )
        with acquire_initial_recovery_custody(
            case.root,
            intent.path,
            plan=current,
            expected_plan_identity=current.identity,
            acknowledge=True,
        ) as bare:
            rollback = journals.prepare_initial_recovery_journal(
                bare, expected_plan_identity=current.identity
            )
        self.assertNotIn(rollback.path, old_bytes)
        result = self.execute(intent, rollback, root=case.root).to_dict()
        self.assertEqual(result["blocked_reasons"], [])
        self.assertFalse((case.root / "framework.json").exists())
        self.assertEqual((case.root / "original").read_bytes(), b"original source")
        self.assertEqual(primary.stat().st_ino, primary_node)
        for path, content in old_bytes.items():
            self.assertEqual(path.read_bytes(), content)

    def test_real_publication_binds_exact_plan_and_preserves_project_and_archives(self):
        before = self.fixture.footprint()
        with self.fixture.acquire(self.intent, self.plan) as owner:
            stored = self.prepare(owner)
            owner.revalidate()
            document = stored.to_dict()
            self.assertEqual(document["reviewed_recovery_plan"], self.plan.to_dict())
            self.assertEqual(
                document["reviewed_recovery_plan_identity"], self.plan.identity
            )
            self.assertFalse(document["mutation_authorized"])
            self.assertEqual(stored.identity, canonical_identity(document).uri)
            self.assertEqual(stored.canonical_bytes, canonical_json_bytes(document))
            self.assertEqual(self.read(stored), stored)
        after = self.fixture.footprint()
        added = set(after) - set(before)
        self.assertEqual(added, {str(stored.path.relative_to(self.fixture.base))})
        # The containing private store's directory times change on publication.
        for name in before:
            if name != "store":
                self.assertEqual(after[name], before[name], name)
        self.assertFalse(list(self.fixture.store.glob(".recovery-stage-*")))
        self.assertEqual(self.read(stored), stored)

    def test_existing_journal_is_never_replaced_or_new_stage_allocated(self):
        with self.fixture.acquire(self.intent, self.plan) as owner:
            stored = self.prepare(owner)
            before = self.fixture.footprint()
            with self.assertRaisesRegex(FileExistsError, "explicit resume"):
                self.prepare(owner)
            self.assertEqual(self.fixture.footprint(), before)
            self.assertEqual(self.read(stored), stored)

    def test_saved_or_expired_custody_and_wrong_acknowledgement_create_nothing(self):
        before = self.fixture.footprint()
        with self.assertRaises(TypeError):
            self.prepare(self.plan)
        with self.fixture.acquire(self.intent, self.plan) as owner:
            with self.assertRaisesRegex(ValueError, "acknowledgement"):
                journals.prepare_initial_recovery_journal(
                    owner, expected_plan_identity="sha256:" + "b" * 64
                )
        with self.assertRaisesRegex(ValueError, "no longer live"):
            self.prepare(owner)
        self.assertEqual(self.fixture.footprint(), before)

    def test_failed_exclusive_publication_retains_stage_and_foreign_destination(self):
        publish = journals.publish_file_between_owned_parents_exclusive

        def foreign_destination(source, destination, **kwargs):
            destination.write_bytes(b"foreign")
            return publish(source, destination, **kwargs)

        with self.fixture.acquire(self.intent, self.plan) as owner:
            with (
                patch.object(
                    journals,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=foreign_destination,
                ),
                self.assertRaises(FileExistsError),
            ):
                self.prepare(owner)
            owner.revalidate()
        path = journals._journal_path(
            self.intent.path, self.intent.identity, self.plan.identity
        )
        self.assertEqual(path.read_bytes(), b"foreign")
        stages = list(self.fixture.store.glob(".recovery-stage-*"))
        self.assertEqual(len(stages), 1)
        self.assertEqual(
            json.loads(stages[0].read_bytes())["reviewed_recovery_plan"],
            self.plan.to_dict(),
        )

    def test_source_change_after_staging_refuses_before_publication(self):
        fill = journals._fill_file

        def edit_after_fill(*args, **kwargs):
            result = fill(*args, **kwargs)
            (self.fixture.root / "original").write_bytes(b"operator edit")
            return result

        with self.fixture.acquire(self.intent, self.plan) as owner:
            with (
                patch.object(journals, "_fill_file", side_effect=edit_after_fill),
                self.assertRaisesRegex(ValueError, "stale"),
            ):
                self.prepare(owner)
        self.assertFalse(
            journals._journal_path(
                self.intent.path, self.intent.identity, self.plan.identity
            ).exists()
        )
        self.assertEqual(len(list(self.fixture.store.glob(".recovery-stage-*"))), 1)
        self.assertEqual(
            (self.fixture.root / "original").read_bytes(), b"operator edit"
        )

    def test_directory_sync_failure_preserves_unpublished_record_and_source(self):
        sync = os.fsync

        def refuse_directory(descriptor):
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                raise OSError("controlled directory sync refusal")
            sync(descriptor)

        before = self.fixture.footprint()
        with self.fixture.acquire(self.intent, self.plan) as owner:
            with (
                patch.object(journals.os, "fsync", side_effect=refuse_directory),
                self.assertRaisesRegex(OSError, "directory sync refusal"),
            ):
                self.prepare(owner)
            owner.revalidate()
        self.assertFalse(
            journals._journal_path(
                self.intent.path, self.intent.identity, self.plan.identity
            ).exists()
        )
        stages = list(self.fixture.store.glob(".recovery-stage-*"))
        self.assertEqual(len(stages), 1)
        self.assertEqual(
            json.loads(stages[0].read_bytes())["reviewed_recovery_plan"],
            self.plan.to_dict(),
        )
        after = self.fixture.footprint()
        for name in before:
            if name != "store":
                self.assertEqual(after[name], before[name], name)

    def test_copied_identical_record_refuses_its_foreign_inode(self):
        with self.fixture.acquire(self.intent, self.plan) as owner:
            stored = self.prepare(owner)
        content = stored.path.read_bytes()
        stored.path.rename(stored.path.with_suffix(".preserved"))
        stored.path.write_bytes(content)
        stored.path.chmod(0o600)
        before = self.fixture.footprint()
        with self.assertRaisesRegex(ValueError, "physical bindings"):
            self.read(stored)
        self.assertEqual(self.fixture.footprint(), before)

    def test_historical_readback_is_lease_free_and_not_current_source_acceptance(self):
        with self.fixture.acquire(self.intent, self.plan) as owner:
            stored = self.prepare(owner)
        (self.fixture.root / "original").write_bytes(b"later edit")
        before = self.fixture.footprint()
        with patch("fcntl.flock", side_effect=AssertionError("read acquired lease")):
            self.assertEqual(self.read(stored), stored)
        self.assertEqual(self.fixture.footprint(), before)

    def test_actual_child_crash_after_native_publication_keeps_readable_journal(self):
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters import retained_layout_recovery_custody as custody
from literate_ai.adapters import retained_layout_recovery_journal as journals
from literate_ai.adapters.retained_layout_recovery_plan import (
 plan_initial_layout_recovery,
)
root,intent_path=map(Path,sys.argv[1:3]);identity=sys.argv[3]
plan=plan_initial_layout_recovery(
 root,intent_path,expected_intent_identity=identity,
)
publish=journals.publish_file_between_owned_parents_exclusive
def crash(*args,**kwargs):
 print(json.dumps({'identity':kwargs['expected_identity']}),flush=True)
 publish(*args,**kwargs)
 os._exit(23)
journals.publish_file_between_owned_parents_exclusive=crash
with custody.acquire_initial_recovery_custody(
 root,intent_path,plan=plan,expected_plan_identity=plan.identity,acknowledge=True,
) as owner:
 journals.prepare_initial_recovery_journal(owner,expected_plan_identity=plan.identity)
"""
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(self.fixture.root),
                str(self.intent.path),
                self.intent.identity,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 23, result.stderr)
        path = journals._journal_path(
            self.intent.path, self.intent.identity, self.plan.identity
        )
        stored = journals.read_initial_recovery_journal(
            path,
            project_root=self.fixture.root,
            intent_path=self.intent.path,
            expected_intent_identity=self.intent.identity,
            expected_identity=json.loads(result.stdout)["identity"],
        )
        self.assertEqual(
            stored.to_dict()["reviewed_recovery_plan"], self.plan.to_dict()
        )
        with self.fixture.acquire(self.intent, self.plan) as owner:
            with self.assertRaises(FileExistsError):
                self.prepare(owner)
        self.assertEqual(self.read(stored), stored)
