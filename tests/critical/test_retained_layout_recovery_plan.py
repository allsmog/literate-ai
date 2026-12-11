"""Real recovery observations; no mutation owner or public apply is exercised."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import retained_layout_action as actions
from literate_ai.adapters import retained_layout_recovery_plan as plans
from literate_ai.adapters.lifecycle_lock import _project_lifecycle_custody
from literate_ai.adapters.retained_layout_inventory import (
    observe_original_retained_namespace,
)
from literate_ai.adapters.retained_layout_recovery import (
    RetainedLayoutMetadataIntent,
    prepare_initial_layout_recovery_intent,
    read_layout_recovery_intent,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from literate_ai.contracts.retained_project import RetainedProjectLimits


@unittest.skipIf(
    os.name == "nt", "POSIX recovery planning; native Windows remains required"
)
class InitialLayoutRecoveryPlanningTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root, self.store = self.base / "project", self.base / "store"
        self.root.mkdir()
        self.store.mkdir(mode=0o700)
        self.source = self.root / "original.bin"
        self.source.write_bytes(b"original\0")
        (self.root / "shared").mkdir(mode=0o751)
        self.original = observe_original_retained_namespace(
            self.root, RetainedProjectLimits(100, 4096, 32768)
        )
        self.plan_identity = "sha256:" + "a" * 64
        self.metadata = (
            RetainedLayoutMetadataIntent("alpha.json", b"alpha"),
            RetainedLayoutMetadataIntent("new/deep/data", b"new"),
        )

    def prepare(self, custody):
        return prepare_initial_layout_recovery_intent(
            self.root,
            self.original,
            custody,
            recovery_root=self.store,
            reviewed_plan_identity=self.plan_identity,
            metadata=self.metadata,
        )

    def acquire(self, custody, intent):
        return actions.acquire_initial_metadata_action(
            self.root,
            self.original,
            custody,
            intent,
            expected_intent_identity=intent.identity,
            expected_plan_identity=self.plan_identity,
            acknowledge=True,
        )

    def fixture(self, state="staged"):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            intent = self.prepare(custody)
            with self.acquire(custody, intent) as owner:
                action_path = owner.path
                if state == "published":
                    owner.publish_all()
                elif state == "partial":
                    with (
                        patch.object(
                            actions,
                            "publish_directory_between_owned_parents_exclusive",
                            side_effect=OSError("controlled before group"),
                        ),
                        self.assertRaises(OSError),
                    ):
                        owner.publish_all()
        return intent, action_path

    def observe(self, intent, **kwargs):
        return plans.plan_initial_layout_recovery(
            self.root, intent.path, expected_intent_identity=intent.identity, **kwargs
        )

    def footprint(self):
        result = {}
        for root in (self.root, self.store):
            for path in [root, *root.rglob("*")]:
                node = path.lstat()
                result[str(path.relative_to(self.base))] = (
                    (
                        node.st_dev,
                        node.st_ino,
                        node.st_mode,
                        node.st_size,
                        node.st_mtime_ns,
                        node.st_ctime_ns,
                        node.st_nlink,
                    ),
                    hashlib.sha256(path.read_bytes()).hexdigest()
                    if stat.S_ISREG(node.st_mode)
                    else None,
                )
        return result

    def assert_read_only(self, intent, **kwargs):
        before = self.footprint()
        plan = self.observe(intent, **kwargs)
        self.assertEqual(self.footprint(), before)
        document = plan.to_dict()
        self.assertFalse(document["mutation_authorized"])
        self.assertFalse(document["apply_implemented"])
        self.assertFalse(document["live_custody_checked"])
        self.assertEqual(plan.identity, canonical_identity(document).uri)
        self.assertEqual(plan.canonical_bytes, canonical_json_bytes(document))
        return document

    def test_staged_file_and_directory_group_bind_source_without_mutation(self):
        intent, _ = self.fixture()
        document = self.assert_read_only(intent)
        self.assertEqual(
            [row["state"] for row in document["steps"]], ["staged", "staged"]
        )
        self.assertTrue(document["source"]["original_unchanged"])
        self.assertEqual(document["blocked_reasons"], [])

    def test_partial_native_publication_is_observed_at_both_locations(self):
        intent, _ = self.fixture("partial")
        document = self.assert_read_only(intent)
        self.assertEqual(
            [row["state"] for row in document["steps"]], ["published", "staged"]
        )
        self.assertEqual(
            [row["proposed_operation"] for row in document["steps"]],
            ["return-to-stage", "retain-stage"],
        )
        self.assertTrue(document["source"]["original_unchanged"])

    def test_published_groups_retain_exact_node_observations(self):
        intent, _ = self.fixture("published")
        document = self.assert_read_only(intent)
        self.assertTrue(all(row["state"] == "published" for row in document["steps"]))
        group = document["steps"][1]["target"]
        self.assertEqual(set(group["files"]), {"new/deep/data"})
        self.assertEqual(set(group["directories"]), {"new", "new/deep"})
        self.assertTrue(document["source"]["original_unchanged"])

    def test_finish_direction_has_a_distinct_review_identity(self):
        intent, _ = self.fixture()
        rollback, finish = (
            self.observe(intent),
            self.observe(intent, direction="finish"),
        )
        self.assertNotEqual(rollback.identity, finish.identity)
        self.assertTrue(
            all(
                row["proposed_operation"] == "publish-exclusive"
                for row in finish.to_dict()["steps"]
            )
        )

    def test_read_only_planning_never_takes_an_advisory_mutation_lease(self):
        import fcntl

        intent, _ = self.fixture()
        original = fcntl.flock
        calls = []

        def observe(descriptor, operation):
            calls.append(operation)
            return original(descriptor, operation)

        with patch.object(fcntl, "flock", side_effect=observe):
            self.assert_read_only(intent)
        self.assertEqual(
            calls, [], "Read-only inspection must not transiently own mutation leases"
        )

    def test_foreign_destination_is_reported_and_preserved(self):
        intent, _ = self.fixture()
        (self.root / "alpha.json").write_bytes(b"foreign")
        document = self.assert_read_only(intent)
        self.assertEqual(document["steps"][0]["state"], "conflict")
        self.assertIn("publication-state-unresolved", document["blocked_reasons"])
        self.assertFalse(document["source"]["original_unchanged"])
        self.assertEqual((self.root / "alpha.json").read_bytes(), b"foreign")

    def test_foreign_staging_member_is_reported_without_cleanup(self):
        intent, action = self.fixture()
        (action / "files/foreign").write_bytes(b"keep")
        document = self.assert_read_only(intent)
        self.assertEqual(set(document["uninspected_foreign_staging"]), {"foreign"})
        self.assertIn("foreign-staging-members", document["blocked_reasons"])

    def test_missing_both_locations_reports_unresolved_state(self):
        intent, action = self.fixture()
        (action / "files/f000000").unlink()
        document = self.assert_read_only(intent)
        self.assertEqual(document["steps"][0]["state"], "missing")
        self.assertIn("publication-state-unresolved", document["blocked_reasons"])
        self.assertEqual((intent.path / "files/f000000").read_bytes(), b"alpha")

    def test_actual_live_leases_cannot_become_recovery_authority(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            intent = self.prepare(custody)
            with self.acquire(custody, intent):
                document = self.assert_read_only(intent)
                self.assertFalse(document["action"]["live_custody_checked"])
                self.assertTrue(
                    all(not row["live_custody_checked"] for row in document["runtime"])
                )

    def test_action_metadata_cannot_redirect_immutable_intent_destinations(self):
        intent, action = self.fixture()
        record = json.loads((action / "action.json").read_bytes())
        record["metadata"][0]["path"] = "original.bin"
        (action / "action.json").write_bytes(canonical_json_bytes(record))
        before = self.footprint()
        with self.assertRaisesRegex(ValueError, "immutable intent"):
            self.observe(intent)
        self.assertEqual(self.footprint(), before)

    def test_source_change_during_observation_refuses_without_framework_effects(self):
        intent, action = self.fixture()
        original = plans._current_source
        count = 0

        def alter(*args, **kwargs):
            nonlocal count
            result = original(*args, **kwargs)
            count += 1
            if count == 1:
                self.source.write_bytes(b"changed original")
            return result

        with (
            patch.object(plans, "_current_source", side_effect=alter),
            self.assertRaisesRegex(ValueError, "changed during observation"),
        ):
            self.observe(intent)
        self.assertEqual(self.source.read_bytes(), b"changed original")
        self.assertTrue((action / "files/f000000").is_file())
        self.assertFalse((self.root / "alpha.json").exists())

    def test_prepared_intent_without_action_is_observed_without_creating_one(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            intent = self.prepare(custody)
        document = self.assert_read_only(intent)
        self.assertEqual(document["action"], {"state": "absent"})
        self.assertEqual(document["steps"], [])
        self.assertTrue(document["source"]["original_unchanged"])
        self.assertEqual(list(self.store.glob("action-*")), [])

    def test_future_empty_directory_inside_runtime_storage_is_not_hidden(self):
        intent, _ = self.fixture()
        primary = intent.to_dict()["runtime"][0]["path"]
        foreign = (self.root / primary).parent / "future-empty"
        foreign.mkdir()
        document = self.assert_read_only(intent)
        self.assertFalse(document["source"]["original_unchanged"])
        self.assertIn(
            foreign.relative_to(self.root).as_posix(),
            document["source"]["unexpected_directories"],
        )

    def test_empty_original_namespace_preserves_original_directory_geometry(self):
        self.source.unlink()
        self.original = observe_original_retained_namespace(
            self.root, RetainedProjectLimits(100, 4096, 32768)
        )
        self.assertIsNone(self.original.namespace.manifest)
        intent, _ = self.fixture("published")
        document = self.assert_read_only(intent)
        self.assertTrue(document["source"]["original_unchanged"])
        self.assertEqual((self.root / "shared").stat().st_mode & 0o777, 0o751)

    def test_runtime_and_metadata_allowance_does_not_admit_original_growth(self):
        (self.root / "shared").rmdir()
        self.source.write_bytes(b"x")
        self.original = observe_original_retained_namespace(
            self.root, RetainedProjectLimits(1, 1, 1)
        )
        intent, _ = self.fixture()
        (self.root / "future-original").write_bytes(b"xx")
        document = self.assert_read_only(intent)
        self.assertFalse(document["source"]["original_bounds_satisfied"])
        self.assertFalse(document["source"]["original_unchanged"])
        self.assertIn(
            "future-original", document["source"]["unexpected_original_paths"]
        )

    def test_escaping_foreign_destination_link_is_unobserved_and_preserved(self):
        intent, _ = self.fixture()
        outside = self.base / "outside"
        outside.write_bytes(b"keep outside")
        (self.root / "alpha.json").symlink_to(outside)
        document = self.assert_read_only(intent)
        self.assertEqual(document["steps"][0]["state"], "conflict")
        self.assertIsNone(document["source"]["original_unchanged"])
        self.assertIn(
            "original-source-changed-or-unobserved", document["blocked_reasons"]
        )
        self.assertEqual(outside.read_bytes(), b"keep outside")

    def test_identical_foreign_replacement_is_not_owned_by_content_hash(self):
        intent, _ = self.fixture("published")
        (self.root / "alpha.json").rename(self.root / "retained-old-alpha")
        (self.root / "alpha.json").write_bytes(b"alpha")
        document = self.assert_read_only(intent)
        self.assertEqual(document["steps"][0]["state"], "conflict")
        self.assertEqual(document["steps"][0]["target"]["state"], "different")
        self.assertEqual((self.root / "alpha.json").read_bytes(), b"alpha")
        self.assertEqual((self.root / "retained-old-alpha").read_bytes(), b"alpha")

    def test_identical_foreign_stage_cannot_replace_a_recorded_clone(self):
        intent, action = self.fixture()
        stage = action / "files/f000000"
        stage.rename(action / "files/retained-old-stage")
        stage.write_bytes(b"alpha")
        document = self.assert_read_only(intent)
        self.assertEqual(document["steps"][0]["state"], "conflict")
        self.assertEqual(document["steps"][0]["stage"]["state"], "different")
        self.assertEqual(stage.read_bytes(), b"alpha")
        self.assertTrue((action / "files/retained-old-stage").is_file())

    def test_actual_abrupt_child_exit_is_inspected_without_claiming_live_ownership(
        self,
    ):
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters import retained_layout_action as actions
from literate_ai.adapters import retained_layout_recovery as recovery
from literate_ai.adapters import retained_layout_inventory as inventory
from literate_ai.adapters.lifecycle_lock import _project_lifecycle_custody as lock
from literate_ai.contracts.retained_project import RetainedProjectLimits
root,store=map(Path,sys.argv[1:])
original=inventory.observe_original_retained_namespace(
 root,RetainedProjectLimits(100,4096,32768),
)
identity='sha256:'+'a'*64
publish=actions.publish_directory_between_owned_parents_exclusive
def interrupt(*args,**kwargs):
 publish(*args,**kwargs)
 os._exit(23)
with lock(root,operation='onboard-adopt',_require_new_primary=True) as custody:
 intent=recovery.prepare_initial_layout_recovery_intent(
  root,original,custody,recovery_root=store,reviewed_plan_identity=identity,
  metadata=(recovery.RetainedLayoutMetadataIntent('alpha.json',b'alpha'),
   recovery.RetainedLayoutMetadataIntent('new/deep/data',b'new')),
 )
 print(json.dumps({'path':str(intent.path),'identity':intent.identity}),flush=True)
 with actions.acquire_initial_metadata_action(
  root,original,custody,intent,expected_intent_identity=intent.identity,
  expected_plan_identity=identity,acknowledge=True,
 ) as owner:
  actions.publish_directory_between_owned_parents_exclusive=interrupt
  owner.publish_all()
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.root), str(self.store)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 23, result.stderr)
        marker = json.loads(result.stdout)
        intent = read_layout_recovery_intent(
            Path(marker["path"]),
            project_root=self.root,
            expected_identity=marker["identity"],
        )
        document = self.assert_read_only(intent)
        self.assertEqual(
            [step["state"] for step in document["steps"]], ["published", "published"]
        )
        self.assertTrue(all(row["state"] == "matching" for row in document["runtime"]))
        self.assertTrue(document["source"]["original_unchanged"])
        self.assertFalse(document["live_custody_checked"])
