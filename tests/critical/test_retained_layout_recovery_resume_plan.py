"""Native journaled transitions, without a public recovery execution owner."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import stat
import unittest
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from literate_ai._filesystem import decode_stat_stamp, stat_identity_value
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters.exclusive_directory import (
    publish_directory_between_owned_parents_exclusive,
)
from literate_ai.adapters.exclusive_file import (
    publish_file_between_owned_parents_exclusive,
)
from literate_ai.adapters.lifecycle_lock import project_lifecycle_lock_path
from literate_ai.adapters.retained_layout_recovery import RetainedLayoutMetadataIntent
from literate_ai.adapters.retained_layout_recovery_journal import (
    _journal_path,
    prepare_initial_recovery_journal,
)
from literate_ai.adapters.retained_layout_recovery_plan import (
    plan_initial_layout_recovery,
)
from literate_ai.adapters.retained_layout_recovery_resume_plan import (
    plan_initial_journal_recovery,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.critical import test_retained_layout_recovery_custody as fixtures


@unittest.skipIf(os.name == "nt", "Native POSIX journaled recovery observations")
class JournalRecoveryPlanningTests(unittest.TestCase):
    def fixture(self, state="published", direction="rollback", *, shared=False):
        self.f = fixtures.InitialLayoutRecoveryCustodyTests("runTest")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        if shared:
            (self.f.root / "shared").mkdir(mode=0o751)
            self.f.original = fixtures.observe_original_retained_namespace(
                self.f.root, self.f.original.namespace.limits
            )
            prepare = self.f.prepare

            def shared_prepare(custody):
                with patch.object(
                    fixtures,
                    "RetainedLayoutMetadataIntent",
                    side_effect=lambda path, content: RetainedLayoutMetadataIntent(
                        "shared/alpha.json" if path == "alpha.json" else path, content
                    ),
                ):
                    return prepare(custody)

            self.f.prepare = shared_prepare
        self.intent, self.record = self.f.fixture(state)
        self.initial = plan_initial_layout_recovery(
            self.f.root,
            self.intent.path,
            expected_intent_identity=self.intent.identity,
            direction=direction,
        )
        with self.f.acquire(self.intent, self.initial) as custody:
            self.journal = prepare_initial_recovery_journal(
                custody, expected_plan_identity=self.initial.identity
            )

    def observe(self):
        return plan_initial_journal_recovery(
            self.f.root,
            self.intent.path,
            self.journal.path,
            expected_intent_identity=self.intent.identity,
            expected_journal_identity=self.journal.identity,
        )

    @contextmanager
    def native_test_leases(self):
        # Test-only direct native moves simulate an interrupted future executor.
        # Hold the actual existing primary, action and journal in that order.
        with ExitStack() as stack:
            for path in (
                project_lifecycle_lock_path(self.f.root),
                self.record,
                self.journal.path,
            ):
                descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                stack.callback(os.close, descriptor)
                _acquire(descriptor, path, timeout_seconds=0)
                stack.callback(_release, descriptor)
            yield

    def move(self, name):
        document = self.observe().to_dict()
        self.assertEqual(document["blocked_reasons"], [])
        step = next(row for row in document["steps"] if row["path"] == name)
        rollback = step["proposed_operation"] == "return-to-stage"
        self.assertIn(
            step["proposed_operation"], {"return-to-stage", "publish-exclusive"}
        )
        record = json.loads(self.record.read_bytes())
        entry = next(
            row
            for row in [*record["groups"], *record["metadata"]]
            if row["path"] == name
        )
        staged = self.record.parent / "files" / entry["payload"]
        target = self.f.root / name
        source, destination = (target, staged) if rollback else (staged, target)
        present = step["target" if rollback else "stage"]
        absent = step["stage" if rollback else "target"]
        arguments = dict(
            expected_source_parent=decode_stat_stamp(present["parent"][:3]),
            expected_destination_parent=decode_stat_stamp(absent["parent"][:3]),
        )
        if step["kind"] == "directory-group":
            publish_directory_between_owned_parents_exclusive(
                source,
                destination,
                expected_source=decode_stat_stamp(present["physical"][:3]),
                **arguments,
            )
        else:
            publish_file_between_owned_parents_exclusive(
                source,
                destination,
                expected_source=decode_stat_stamp(present["physical"]),
                expected_identity="sha256:"
                + hashlib.sha256(source.read_bytes()).hexdigest(),
                maximum_bytes=4096,
                **arguments,
            )

    def test_native_file_then_group_rollback_has_a_valid_resume_frame(self):
        self.fixture()
        before = self.f.footprint()
        with self.native_test_leases():
            self.move("alpha.json")
            partial = self.observe().to_dict()
            self.assertEqual(
                [row["state"] for row in partial["steps"]], ["staged", "published"]
            )
            self.move("new")
        after = self.f.footprint()
        plan = self.observe()
        document = plan.to_dict()
        self.assertEqual(document["blocked_reasons"], [])
        self.assertTrue(document["source"]["original_unchanged"])
        self.assertEqual(
            [row["state"] for row in document["steps"]], ["staged", "staged"]
        )
        self.assertEqual(self.f.footprint(), after)
        self.assertNotEqual(before, after)
        self.assertEqual(plan.identity, canonical_identity(document).uri)
        # The older planner also recognizes matching bytes and native custody.
        ordinary = self.f.plan(self.intent).to_dict()
        self.assertNotIn("publication-state-unresolved", ordinary["blocked_reasons"])

    def test_native_file_and_group_finish_are_observed_without_mutation(self):
        self.fixture("staged", "finish")
        with self.native_test_leases():
            self.move("alpha.json")
            self.move("new")
        before = self.f.footprint()
        plan = self.observe().to_dict()
        self.assertEqual(plan["blocked_reasons"], [])
        self.assertEqual(
            [row["proposed_operation"] for row in plan["steps"]],
            ["retain-published", "retain-published"],
        )
        self.assertEqual(self.f.footprint(), before)

    def test_restored_stage_mode_preserves_current_observation(self):
        self.fixture("staged")
        record = json.loads(self.record.read_bytes())
        entry = next(row for row in record["metadata"] if row["path"] == "alpha.json")
        path = self.record.parent / "files" / entry["payload"]
        mode = stat.S_IMODE(path.stat().st_mode)
        path.chmod(mode ^ 0o100)
        path.chmod(mode)
        before = self.f.footprint()
        self.assertNotIn(
            "publication-state-unresolved", self.observe().to_dict()["blocked_reasons"]
        )
        self.assertEqual(self.f.footprint(), before)

    def test_identical_foreign_returned_file_is_not_owned_by_its_digest(self):
        self.fixture()
        with self.native_test_leases():
            self.move("alpha.json")
        entry = next(
            row
            for row in json.loads(self.record.read_bytes())["metadata"]
            if row["path"] == "alpha.json"
        )
        path = self.record.parent / "files" / entry["payload"]
        content = path.read_bytes()
        path.rename(path.with_suffix(".preserved"))
        path.write_bytes(content)
        path.chmod(entry["mode"])
        before = self.f.footprint()
        document = self.observe().to_dict()
        self.assertIn("publication-state-unresolved", document["blocked_reasons"])
        self.assertIn("foreign-staging-members", document["blocked_reasons"])
        self.assertEqual(self.f.footprint(), before)

    def test_rollback_shared_original_parent_retains_geometry_and_unknown_inputs(self):
        self.fixture(shared=True)
        with self.native_test_leases():
            self.move("shared/alpha.json")
        document = self.observe().to_dict()
        self.assertEqual(document["blocked_reasons"], [])
        self.assertTrue(document["source"]["original_unchanged"])
        self.assertEqual(stat.S_IMODE((self.f.root / "shared").stat().st_mode), 0o751)
        (self.f.root / "shared/future-empty").mkdir()
        before = self.f.footprint()
        document = self.observe().to_dict()
        self.assertIn(
            "original-source-changed-or-unobserved", document["blocked_reasons"]
        )
        self.assertEqual(self.f.footprint(), before)

    def test_actual_advisory_leases_are_never_probed_by_observation(self):
        self.fixture()
        before = self.f.footprint()
        with self.native_test_leases():
            with patch("fcntl.flock", side_effect=AssertionError("lease probe")):
                document = self.observe().to_dict()
            self.assertFalse(document["live_custody_checked"])
            self.assertFalse(document["mutation_authorized"])
        self.assertEqual(self.f.footprint(), before)

    def test_restored_original_parent_membership_preserves_observation(self):
        self.fixture("staged", shared=True)
        temporary = self.f.root / "shared/transient"
        temporary.mkdir()
        temporary.rmdir()
        before = self.f.footprint()
        document = self.observe().to_dict()
        self.assertNotIn(
            "original-source-changed-or-unobserved", document["blocked_reasons"]
        )
        self.assertEqual(self.f.footprint(), before)

    def test_forged_saved_file_frame_refuses_even_with_recomputed_content_ids(self):
        self.fixture("staged")
        document = copy.deepcopy(self.journal.to_dict())
        saved = document["reviewed_recovery_plan"]
        frame = saved["steps"][0]["stage"]["physical"]
        frame[1] = stat_identity_value(int(frame[1]) + 1)
        document["reviewed_recovery_plan_identity"] = canonical_identity(saved).uri
        self.journal.path.write_bytes(canonical_json_bytes(document))
        forged_path = _journal_path(
            self.intent.path,
            self.intent.identity,
            document["reviewed_recovery_plan_identity"],
        )
        self.journal.path.rename(forged_path)
        before = self.f.footprint()
        with self.assertRaisesRegex(ValueError, "differs from immutable action"):
            plan_initial_journal_recovery(
                self.f.root,
                self.intent.path,
                forged_path,
                expected_intent_identity=self.intent.identity,
                expected_journal_identity=canonical_identity(document).uri,
            )
        self.assertEqual(self.f.footprint(), before)
