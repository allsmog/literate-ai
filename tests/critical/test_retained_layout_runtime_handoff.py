"""Native runtime custody handoff, durable passive data and preserved failures."""

from __future__ import annotations

import json
import os
import pickle
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai._filesystem import stat_identity_value
from literate_ai.adapters import retained_layout_runtime_handoff as handoffs
from literate_ai.adapters.exclusive_directory import (
    directory_node,
    publish_directory_between_owned_parents_exclusive,
)
from literate_ai.adapters.lifecycle_lock import _project_lifecycle_custody
from literate_ai.adapters.retained_layout import ResolvedRetainedLayout
from literate_ai.adapters.retained_layout_action import acquire_initial_metadata_action
from literate_ai.adapters.retained_layout_inventory import (
    observe_original_namespace_under_lifecycle_lock,
    observe_retained_root_namespace,
)
from literate_ai.adapters.retained_layout_recovery import (
    RetainedLayoutMetadataIntent,
    prepare_initial_layout_recovery_intent,
)
from literate_ai.adapters.retained_layout_runtime_origin import refresh_runtime_origin
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.critical import test_retained_layout_runtime_action as cases


@unittest.skipIf(os.name == "nt", "Native POSIX runtime descriptor handoff")
class RuntimeHandoffTests(unittest.TestCase):
    def fixture(self, existing=0):
        self.case = cases.InitialRuntimePublicationTests("runTest")
        self.case.fixture(existing)
        self.addCleanup(self.case.doCleanups)

    def read_origin(self, saved, observed):
        return handoffs.read_initial_runtime_origin(
            saved.path,
            project_root=self.case.root,
            expected_publication_identity=saved.identity,
            expected_observation_identity=observed.identity,
        )

    def namespace(self, origin, owned=()):
        root = self.case.root
        layout = ResolvedRetainedLayout(
            "components/wrapper",
            root / "components/wrapper",
            ".",
            root,
            frozenset(owned),
            "sha256:" + "c" * 64,
        )
        return observe_retained_root_namespace(
            root, layout, self.case.original.namespace.limits, runtime_origin=origin
        )

    def test_group_and_file_handoffs_retain_primary_and_retire_only_current_hint(self):
        for existing in (0, 2):
            with self.subTest(existing=existing):
                self.fixture(existing)
                with self.case.acquire() as publication:
                    publication.publish_all()
                    custody = publication.handoff()
                    custody.require_primary_creation(self.case.root)
                    observed = observe_original_namespace_under_lifecycle_lock(
                        self.case.root, self.case.original, custody
                    )
                    self.assertEqual(
                        observed.source_content_identity,
                        self.case.original.namespace.content_identity,
                    )
                    origin, observation, saved = (
                        publication.origin,
                        publication.observation,
                        publication.saved,
                    )
                    self.assertEqual(self.read_origin(saved, observation), origin)
                    self.case.assert_busy(self.case.primary)
                    self.case.assert_busy(self.case.hint)
                    with self.assertRaises(ValueError):
                        publication.handoff()
                    primary_node = self.case.primary.stat().st_ino
                self.assertFalse(self.case.hint.exists())
                self.assertEqual(self.case.primary.stat().st_ino, primary_node)
                self.assertEqual(self.read_origin(saved, observation), origin)
                self.assertEqual(
                    [
                        row.role
                        for row in self.namespace(origin).members
                        if row.path.endswith("lifecycle.lock")
                    ],
                    ["framework"],
                )
                with self.assertRaisesRegex(ValueError, "no longer live"):
                    custody.snapshot(self.case.root)

    def test_handoff_composes_with_existing_metadata_intent_and_action_owners(self):
        self.fixture()
        plan_id = "sha256:" + "a" * 64
        with self.case.acquire() as publication:
            publication.publish_all()
            custody = publication.handoff()
            origin, observation, saved = (
                publication.origin,
                publication.observation,
                publication.saved,
            )
            intent = prepare_initial_layout_recovery_intent(
                self.case.root,
                self.case.original,
                custody,
                recovery_root=self.case.store,
                reviewed_plan_identity=plan_id,
                metadata=(RetainedLayoutMetadataIntent("framework.json", b"owned"),),
            )
            with acquire_initial_metadata_action(
                self.case.root,
                self.case.original,
                custody,
                intent,
                expected_intent_identity=intent.identity,
                expected_plan_identity=plan_id,
                acknowledge=True,
            ) as metadata:
                metadata.publish_all()
            custody.snapshot(self.case.root)
        self.assertFalse(self.case.hint.exists())
        current = self.read_origin(saved, observation)
        namespace = self.namespace(current, {"framework.json"})
        roles = {row.path: row.role for row in namespace.members}
        self.assertEqual(roles["original"], "retained")
        self.assertEqual(roles["framework.json"], "framework")
        self.assertEqual(current, origin)

    def test_inspection_or_unrecorded_external_rename_cannot_mint_lifecycle_custody(
        self,
    ):
        self.fixture()
        with self.case.acquire() as publication:
            publication.inspect()
            with self.assertRaisesRegex(ValueError, "completed new live publication"):
                publication.handoff()
            record = publication.saved.to_dict()
            group = record["groups"][0]
            source = publication.saved.path / "files" / group["payload"]
            target = self.case.root / group["path"]
            publish_directory_between_owned_parents_exclusive(
                source,
                target,
                expected_source=directory_node(source),
                expected_source_parent=directory_node(source.parent),
                expected_destination_parent=directory_node(target.parent),
            )
            self.assertTrue(
                all(
                    row["state"] == "published"
                    for row in publication.inspect()["steps"]
                )
            )
            with self.assertRaisesRegex(ValueError, "completed new live publication"):
                publication.handoff()
        self.assertTrue(self.case.hint.exists())

    def test_failed_observation_publication_preserves_hint_and_outer_diagnostic_lease(
        self,
    ):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            with (
                patch.object(
                    handoffs,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=OSError("observation publish refused"),
                ),
                self.assertRaisesRegex(OSError, "observation publish refused"),
            ):
                publication.handoff()
            self.case.assert_busy(self.case.primary)
            self.case.assert_busy(self.case.hint)
            publication.inspect()
        self.assertTrue(self.case.hint.exists())
        self.assertFalse(handoffs._observation_path(publication.saved).exists())

    def test_failure_after_observation_rename_preserves_both_file_and_runtime_nodes(
        self,
    ):
        self.fixture()
        publish = handoffs.publish_file_between_owned_parents_exclusive

        def after_effect(*args, **kwargs):
            publish(*args, **kwargs)
            raise OSError("after observation rename")

        with self.case.acquire() as publication:
            publication.publish_all()
            with (
                patch.object(
                    handoffs,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=after_effect,
                ),
                self.assertRaisesRegex(OSError, "after observation rename"),
            ):
                publication.handoff()
            self.case.assert_busy(self.case.hint)
        path = handoffs._observation_path(publication.saved)
        self.assertTrue(path.is_file())
        self.assertTrue(self.case.hint.is_file())
        data = json.loads(path.read_bytes())
        origin = handoffs.read_initial_runtime_origin(
            publication.saved.path,
            project_root=self.case.root,
            expected_publication_identity=publication.saved.identity,
            expected_observation_identity=canonical_identity(data).uri,
        )
        self.assertEqual(len(origin.current_paths(self.case.root)), 2)

    def test_foreign_observation_is_never_replaced_or_used_as_handoff_permission(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            foreign = handoffs._observation_path(publication.saved)
            foreign.write_bytes(b"foreign observation")
            with self.assertRaises(FileExistsError):
                publication.handoff()
            self.case.assert_busy(self.case.hint)
        self.assertEqual(foreign.read_bytes(), b"foreign observation")
        self.assertTrue(self.case.hint.exists())

    def test_source_edit_during_observation_refuses_handoff_and_preserves_edit(self):
        self.fixture()
        persist = handoffs._persist_observation

        def edit(*args, **kwargs):
            result = persist(*args, **kwargs)
            self.case.source.write_bytes(b"operator edit")
            return result

        with self.case.acquire() as publication:
            publication.publish_all()
            with (
                patch.object(handoffs, "_persist_observation", side_effect=edit),
                self.assertRaisesRegex(ValueError, "source changed"),
            ):
                publication.handoff()
            self.case.assert_busy(self.case.hint)
        self.assertEqual(self.case.source.read_bytes(), b"operator edit")
        self.assertTrue(self.case.hint.exists())

    def test_observation_sync_refusal_keeps_hint_and_blocks_lifecycle_return(self):
        self.fixture()
        sync = os.fsync
        store_node = self.case.store.stat()

        def refuse_store(descriptor):
            node = os.fstat(descriptor)
            if (node.st_dev, node.st_ino) == (store_node.st_dev, store_node.st_ino):
                raise OSError("observation store sync refused")
            return sync(descriptor)

        with self.case.acquire() as publication:
            publication.publish_all()
            with (
                patch.object(handoffs.os, "fsync", side_effect=refuse_store),
                self.assertRaisesRegex(OSError, "observation store sync refused"),
            ):
                publication.handoff()
            self.case.assert_busy(self.case.hint)
            with self.assertRaises(ValueError):
                _ = publication.origin
        self.assertTrue(self.case.hint.is_file())
        self.assertFalse(handoffs._observation_path(publication.saved).exists())

    def test_parent_binding_failure_preserves_original_diagnostic_lease(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            with (
                patch.object(
                    handoffs,
                    "_parent_descriptor",
                    side_effect=OSError("parent refused"),
                ),
                self.assertRaisesRegex(OSError, "parent refused"),
            ):
                publication.handoff()
            self.case.assert_busy(self.case.hint)
        self.assertTrue(self.case.hint.exists())

    def test_partial_native_publication_cannot_return_initial_lifecycle_custody(self):
        self.fixture(2)
        publish = cases.actions.publish_file_between_owned_parents_exclusive

        def stop_hint(source, target, **kwargs):
            if target == self.case.hint:
                raise OSError("before hint")
            return publish(source, target, **kwargs)

        with self.case.acquire() as publication:
            with (
                patch.object(
                    cases.actions,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=stop_hint,
                ),
                self.assertRaisesRegex(OSError, "before hint"),
            ):
                publication.publish_all()
            with self.assertRaisesRegex(ValueError, "completed new live publication"):
                publication.handoff()
        self.assertTrue(self.case.primary.exists())
        self.assertFalse(self.case.hint.exists())

    def test_handed_off_custody_cannot_serialize_or_survive_fork_and_scope_exit(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            custody = publication.handoff()
            with self.assertRaises(TypeError):
                pickle.dumps(custody)
            pid = os.fork()
            if pid == 0:
                try:
                    custody.snapshot(self.case.root)
                except ValueError:
                    os._exit(0)
                os._exit(24)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)
            custody.snapshot(self.case.root)
        with self.assertRaises(ValueError):
            custody.snapshot(self.case.root)

    def test_readback_is_lease_free_data_and_refresh_requires_current_live_owner(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            publication.handoff()
            saved, observed = publication.saved, publication.observation
        with patch("fcntl.flock", side_effect=AssertionError("read-back lease")):
            origin = self.read_origin(saved, observed)
        with self.assertRaises(TypeError):
            prepare_initial_layout_recovery_intent(
                self.case.root,
                self.case.original,
                origin,
                recovery_root=self.case.store,
                reviewed_plan_identity="sha256:" + "a" * 64,
                metadata=(RetainedLayoutMetadataIntent("framework.json", b"owned"),),
            )
        with _project_lifecycle_custody(self.case.root, operation="rebuild") as custody:
            current = refresh_runtime_origin(origin, custody)
            self.namespace(current)

    def test_identical_foreign_observation_inode_refuses_without_removal(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            publication.handoff()
            saved, observed = publication.saved, publication.observation
        content = observed.path.read_bytes()
        preserved = observed.path.with_suffix(".preserved")
        observed.path.rename(preserved)
        observed.path.write_bytes(content)
        observed.path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "physical binding differs"):
            self.read_origin(saved, observed)
        self.assertEqual(observed.path.read_bytes(), content)
        self.assertEqual(preserved.read_bytes(), content)

    def test_durable_readback_after_normal_or_crashed_process(self):
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters.retained_layout_runtime_action import (
 acquire_initial_runtime_publication,
)
from literate_ai.adapters.retained_layout_inventory import (
 observe_original_retained_namespace,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits
root,store=map(Path,sys.argv[1:3])
original=observe_original_retained_namespace(root,RetainedProjectLimits(100,4096,32768))
with acquire_initial_runtime_publication(root,original,recovery_root=store,
 expected_original_identity=original.namespace.identity,
 expected_plan_identity='sha256:'+'a'*64,acknowledge=True) as publication:
 publication.publish_all()
 publication.handoff()
 print(json.dumps({'path':str(publication.saved.path),
  'publication':publication.saved.identity,'observation':publication.observation.identity}),
  flush=True)
 if sys.argv[3]=='23':
  os._exit(23)
"""
        for exit_code in (0, 23):
            with self.subTest(exit_code=exit_code):
                self.fixture()
                self.run_readback_process(script, exit_code)

    def run_readback_process(self, script, exit_code):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(self.case.root),
                str(self.case.store),
                str(exit_code),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, exit_code, result.stderr)
        marker = json.loads(result.stdout)
        self.assertEqual(self.case.hint.exists(), exit_code == 23)
        origin = handoffs.read_initial_runtime_origin(
            Path(marker["path"]),
            project_root=self.case.root,
            expected_publication_identity=marker["publication"],
            expected_observation_identity=marker["observation"],
        )
        self.namespace(origin)
        if exit_code == 23:
            with _project_lifecycle_custody(
                self.case.root, operation="rebuild"
            ) as custody:
                with self.assertRaisesRegex(ValueError, "diagnostic is not owned"):
                    refresh_runtime_origin(origin, custody)
            self.assertTrue(self.case.hint.exists())

    def test_changed_persisted_origin_frame_refuses_even_with_recomputed_hash(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            publication.handoff()
            saved, observed = publication.saved, publication.observation
        data = observed.to_dict()
        frame = data["origin"]["runtime"][0]["physical"]
        frame[1] = stat_identity_value(int(frame[1]) + 1)
        observed.path.write_bytes(canonical_json_bytes(data))
        with self.assertRaises(ValueError):
            handoffs.read_initial_runtime_origin(
                saved.path,
                project_root=self.case.root,
                expected_publication_identity=saved.identity,
                expected_observation_identity=canonical_identity(data).uri,
            )
