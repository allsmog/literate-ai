"""Recovered live source custody, passive read-back and retained failed handoffs."""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai._cache_lock import CacheLockError
from literate_ai._filesystem import decode_stat_stamp, stat_identity_value
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters import retained_layout_runtime_recovery_handoff as handoffs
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
from literate_ai.adapters.retained_layout_runtime_handoff import (
    StoredRuntimeObservation,
)
from literate_ai.adapters.retained_layout_runtime_recovery_history import (
    inspect_runtime_recovery_history,
    plan_runtime_recovery_successor,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.critical import test_retained_layout_runtime_recovery as cases
from tests.support.wide_stat_identifiers import wide_stat_identifiers


@unittest.skipIf(os.name == "nt", "Native POSIX recovered-source runtime handoff")
class RecoveredRuntimeHandoffTests(unittest.TestCase):
    def fixture(self, successor=False, existing=0):
        self.base = cases.RuntimeRecoveryTests("runTest")
        self.base.fixture(existing)
        self.addCleanup(self.base.doCleanups)
        self.case = self.base.case
        self.plan = self.base.plan
        if successor:
            with self.base.acquire() as first:
                first.recover_all()
                previous = first.saved
            self.plan = plan_runtime_recovery_successor(
                self.case.root,
                self.base.publication.path,
                previous.path,
                expected_publication_identity=self.base.publication.identity,
                expected_recovery_identity=previous.identity,
            )

    def acquire(self):
        return self.base.acquire(
            plan=self.plan, expected_plan_identity=self.plan.identity
        )

    def read(self, saved, observed):
        return handoffs.read_recovered_runtime_origin(
            saved.path,
            project_root=self.case.root,
            publication_path=self.base.publication.path,
            expected_publication_identity=self.base.publication.identity,
            expected_recovery_identity=saved.identity,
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

    def test_first_and_successor_handoffs_prove_source_without_claiming_new_primary(
        self,
    ):
        for successor, existing in ((False, 0), (False, 2), (True, 0), (True, 2)):
            with self.subTest(successor=successor, existing=existing):
                self.fixture(successor, existing)
                primary_node = self.case.primary.stat().st_ino
                with self.acquire() as owner:
                    owner.recover_all()
                    custody = owner.handoff()
                    with self.assertRaisesRegex(ValueError, "creation is unproven"):
                        custody.require_primary_creation(self.case.root)
                    proof = observe_original_namespace_under_lifecycle_lock(
                        self.case.root, self.case.original, custody
                    )
                    self.assertEqual(
                        proof.source_content_identity,
                        self.case.original.namespace.content_identity,
                    )
                    with self.assertRaisesRegex(ValueError, "provenance differs"):
                        custody.require_initial_source_provenance(
                            self.case.root, "sha256:" + "f" * 64
                        )
                    origin, saved, observed = (
                        owner.origin,
                        owner.saved,
                        owner.observation,
                    )
                    self.assertEqual(self.read(saved, observed), origin)
                    self.case.assert_busy(self.case.primary)
                    self.case.assert_busy(self.case.hint)
                    with self.assertRaises(ValueError):
                        owner.handoff()
                self.assertFalse(self.case.hint.exists())
                self.assertEqual(self.case.primary.stat().st_ino, primary_node)
                with patch("fcntl.flock", side_effect=AssertionError("passive lease")):
                    self.assertEqual(self.read(saved, observed), origin)
                self.assertTrue(
                    all(
                        row.role == "framework"
                        for row in self.namespace(origin).members
                        if row.path.endswith("lifecycle.lock")
                    )
                )
                with self.assertRaisesRegex(ValueError, "no longer live"):
                    custody.snapshot(self.case.root)

    def test_recovered_custody_composes_with_real_metadata_intent_and_action(self):
        self.fixture(True)
        plan_id = "sha256:" + "a" * 64
        with self.acquire() as owner:
            owner.recover_all()
            custody = owner.handoff()
            origin, saved, observed = owner.origin, owner.saved, owner.observation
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
            ) as action:
                action.publish_all()
        self.assertEqual((self.case.root / "framework.json").read_bytes(), b"owned")
        self.assertEqual(self.read(saved, observed), origin)
        self.namespace(origin, ("framework.json",))
        self.assertEqual(self.case.source.read_bytes(), b"original source")

    def test_wide_stat_ids_survive_runtime_handoff_and_hint_retirement(self):
        with wide_stat_identifiers():
            self.fixture()
            with self.acquire() as owner:
                owner.recover_all()
                owner.handoff()
                origin, saved, observation = (
                    owner.origin,
                    owner.saved,
                    owner.observation,
                )
                self.assertIsInstance(origin.to_dict()["root_node"][0], str)
            self.assertFalse(self.case.hint.exists())
            self.assertEqual(self.read(saved, observation), origin)

    def test_existing_ordinary_owner_and_passive_origin_cannot_recover_source_authority(
        self,
    ):
        self.fixture()
        with self.acquire() as owner:
            owner.recover_all()
            owner.handoff()
            saved, observed = owner.saved, owner.observation
        origin = self.read(saved, observed)
        with _project_lifecycle_custody(
            self.case.root, operation="rebuild"
        ) as ordinary:
            with self.assertRaisesRegex(ValueError, "creation is unproven"):
                observe_original_namespace_under_lifecycle_lock(
                    self.case.root, self.case.original, ordinary
                )
        with self.assertRaises(TypeError):
            prepare_initial_layout_recovery_intent(
                self.case.root,
                self.case.original,
                origin,
                recovery_root=self.case.store,
                reviewed_plan_identity="sha256:" + "a" * 64,
                metadata=(RetainedLayoutMetadataIntent("framework.json", b"owned"),),
            )

    def test_inspection_and_external_native_effects_do_not_mint_live_completion(self):
        self.fixture()
        from literate_ai.adapters import retained_layout_runtime_recovery as recovery

        with self.acquire() as owner:
            initial = owner.inspect()
            for side, target, digest in (
                (
                    initial["old_diagnostic"]["target"],
                    owner.saved.path / "archive",
                    self.base.publication.to_dict()["metadata"][1]["sha256"],
                ),
                (
                    initial["fresh_diagnostic"]["stage"],
                    self.case.hint,
                    hashlib.sha256(
                        owner.saved.to_dict()["diagnostic_content"].encode()
                    ).hexdigest(),
                ),
            ):
                recovery.publish_file_between_owned_parents_exclusive(
                    Path(side["path"]),
                    target,
                    expected_source=decode_stat_stamp(side["physical"]),
                    expected_source_parent=decode_stat_stamp(side["parent"][:3]),
                    expected_destination_parent=tuple(
                        recovery._file_stamp(target.parent.lstat())[:3]
                    ),
                    expected_identity="sha256:" + digest,
                    maximum_bytes=side["physical"][3],
                )
            self.assertEqual(owner.inspect()["fresh_diagnostic"]["state"], "published")
            with self.assertRaisesRegex(ValueError, "completed live recovery"):
                owner.handoff()
        self.assertTrue(self.case.hint.is_file())

    def test_failed_observation_keeps_fresh_hint_and_its_outer_os_lease(self):
        self.fixture()
        with self.acquire() as owner:
            owner.recover_all()
            with (
                patch.object(
                    handoffs,
                    "_persist_observation",
                    side_effect=OSError("observation refused"),
                ),
                self.assertRaises(OSError),
            ):
                owner.handoff()
            self.case.assert_busy(self.case.hint)
            with self.assertRaises(ValueError):
                _ = owner.origin
        self.assertTrue(self.case.hint.is_file())

    def test_failure_after_durable_observation_preserves_readable_data_without_owner(
        self,
    ):
        self.fixture(True)
        persist = handoffs._persist_observation
        results = []

        def fail(*args, **kwargs):
            stored = persist(*args, **kwargs)
            results.append(stored)
            raise OSError("after observation")

        with self.acquire() as owner:
            owner.recover_all()
            saved = owner.saved
            with (
                patch.object(handoffs, "_persist_observation", side_effect=fail),
                self.assertRaises(OSError),
            ):
                owner.handoff()
            self.case.assert_busy(self.case.hint)
            self.read(saved, results[0])
        self.assertTrue(self.case.hint.is_file())
        self.read(saved, results[0])

    def test_source_edit_after_observation_refuses_live_handoff_and_keeps_edit(self):
        self.fixture()
        persist = handoffs._persist_observation

        def edit(*args, **kwargs):
            result = persist(*args, **kwargs)
            self.case.source.write_bytes(b"changed")
            return result

        with self.acquire() as owner:
            owner.recover_all()
            with (
                patch.object(handoffs, "_persist_observation", side_effect=edit),
                self.assertRaisesRegex(ValueError, "unresolved"),
            ):
                owner.handoff()
            self.case.assert_busy(self.case.hint)
        self.assertEqual(self.case.source.read_bytes(), b"changed")
        self.assertTrue(self.case.hint.is_file())

    def test_observation_sync_or_parent_binding_failure_keeps_project_nodes(self):
        for kind in ("sync", "parent"):
            with self.subTest(kind=kind):
                self.fixture()
                with self.acquire() as owner:
                    owner.recover_all()
                    sync = os.fsync
                    parent = self.case.store.stat()

                    def refuse(descriptor, parent=parent, sync=sync):
                        node = os.fstat(descriptor)
                        if (node.st_dev, node.st_ino) == (parent.st_dev, parent.st_ino):
                            raise OSError("observation sync refused")
                        return sync(descriptor)

                    guard = (
                        patch.object(handoffs.os, "fsync", side_effect=refuse)
                        if kind == "sync"
                        else patch.object(
                            handoffs,
                            "_parent_descriptor",
                            side_effect=OSError("parent binding refused"),
                        )
                    )
                    with guard, self.assertRaises(OSError):
                        owner.handoff()
                    self.case.assert_busy(self.case.hint)
                self.assertTrue(self.case.hint.is_file())

    def test_foreign_or_replaced_observations_and_recovery_record_drift_refuse(self):
        self.fixture()
        with self.acquire() as owner:
            owner.recover_all()
            path = handoffs._observation_path(owner.saved)
            path.write_bytes(b"foreign")
            with self.assertRaises(FileExistsError):
                owner.handoff()
            self.assertEqual(path.read_bytes(), b"foreign")
            self.case.assert_busy(self.case.hint)
        for kind in ("observation-inode", "record-bytes", "forged-origin"):
            with self.subTest(kind=kind):
                self.fixture()
                with self.acquire() as owner:
                    owner.recover_all()
                    owner.handoff()
                    saved, observed = owner.saved, owner.observation
                expected = observed
                if kind == "observation-inode":
                    observed.path.rename(observed.path.with_suffix(".preserved"))
                    observed.path.write_bytes(observed.canonical_bytes)
                    observed.path.chmod(0o600)
                elif kind == "record-bytes":
                    path = saved.path / "recovery.json"
                    node = path.stat()
                    path.write_bytes(path.read_bytes().replace(b"false", b"true ", 1))
                    os.utime(path, ns=(node.st_atime_ns, node.st_mtime_ns))
                else:
                    document = observed.to_dict()
                    frame = document["origin"]["runtime"][1]["physical"]
                    frame[1] = stat_identity_value(int(frame[1]) + 1)
                    raw = canonical_json_bytes(document)
                    observed.path.write_bytes(raw)
                    expected = StoredRuntimeObservation(
                        observed.path, canonical_identity(document).uri, raw
                    )
                with self.assertRaises(ValueError):
                    self.read(saved, expected)

    def test_custody_expires_and_cannot_be_serialized_or_used_in_a_fork(self):
        self.fixture(True)
        with self.acquire() as owner:
            owner.recover_all()
            custody = owner.handoff()
            with self.assertRaises(TypeError):
                pickle.dumps(custody)
            pid = os.fork()
            if pid == 0:
                try:
                    custody.require_initial_source_provenance(
                        self.case.root, self.case.original.namespace.identity
                    )
                except ValueError:
                    os._exit(0)
                os._exit(24)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)
            custody.snapshot(self.case.root)
        with self.assertRaises(ValueError):
            custody.require_initial_source_provenance(
                self.case.root, self.case.original.namespace.identity
            )

    def test_readback_after_normal_and_crashed_process_handoff(self):
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters.retained_layout_runtime_action import (
 acquire_initial_runtime_publication,
)
from literate_ai.adapters.retained_layout_runtime_recovery import (
 acquire_initial_runtime_recovery,
)
from literate_ai.adapters.retained_layout_runtime_recovery_plan import (
 plan_initial_runtime_recovery,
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
 saved=publication.saved
plan=plan_initial_runtime_recovery(root,saved.path,expected_publication_identity=saved.identity)
with acquire_initial_runtime_recovery(root,saved.path,plan=plan,
 expected_plan_identity=plan.identity,acknowledge=True) as owner:
 owner.recover_all()
 owner.handoff()
 print(json.dumps({'publication_path':str(saved.path),'publication':saved.identity,
  'path':str(owner.saved.path),'identity':owner.saved.identity,
  'observation':owner.observation.identity}),flush=True)
 if sys.argv[3]=='23':os._exit(23)
"""
        for exit_code in (0, 23):
            with self.subTest(exit_code=exit_code):
                self.fixture()
                # The subprocess owns a separate pristine tree.
                root, store = self.case.base / "child", self.case.base / "child-store"
                root.mkdir()
                store.mkdir(mode=0o700)
                (root / "original").write_bytes(b"original source")
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        script,
                        str(root),
                        str(store),
                        str(exit_code),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, exit_code, result.stderr)
                marker = json.loads(result.stdout)
                with patch(
                    "fcntl.flock", side_effect=AssertionError("read-back lease")
                ):
                    origin = handoffs.read_recovered_runtime_origin(
                        Path(marker["path"]),
                        project_root=root,
                        publication_path=Path(marker["publication_path"]),
                        expected_publication_identity=marker["publication"],
                        expected_recovery_identity=marker["identity"],
                        expected_observation_identity=marker["observation"],
                    )
                self.assertEqual(
                    len(origin.current_paths(root)), 1 if exit_code == 0 else 2
                )


@unittest.skipIf(os.name == "nt", "Native POSIX acknowledged cleanup continuation")
class RecoveredCleanupContinuationTests(unittest.TestCase):
    def fixture(self, keep_hint=False):
        self.base = RecoveredRuntimeHandoffTests("runTest")
        self.base.fixture()
        self.addCleanup(self.base.doCleanups)
        self.case = self.base.case
        self.publication = self.base.base.publication
        with self.base.acquire() as owner:
            owner.recover_all()
            self.saved = owner.saved
            if keep_hint:
                persist = handoffs._persist_observation
                results = []

                def stop(*args, **kwargs):
                    results.append(persist(*args, **kwargs))
                    raise OSError("after durable handoff evidence")

                with (
                    patch.object(handoffs, "_persist_observation", side_effect=stop),
                    self.assertRaises(OSError),
                ):
                    owner.handoff()
                self.observation = results[0]
            else:
                owner.handoff()
                self.observation = owner.observation

    def plan(self, saved=None, observation=None, acknowledge=True):
        saved = self.saved if saved is None else saved
        observation = self.observation if observation is None else observation
        return plan_runtime_recovery_successor(
            self.case.root,
            self.publication.path,
            saved.path,
            expected_publication_identity=self.publication.identity,
            expected_recovery_identity=saved.identity,
            expected_observation_identity=observation.identity if acknowledge else None,
        )

    def acquire(self, plan):
        return self.base.base.acquire(plan=plan, expected_plan_identity=plan.identity)

    def test_absence_needs_acknowledgement_and_explicit_observation_continues(self):
        self.fixture()
        self.assertFalse(self.case.hint.exists())
        blocked = self.plan(acknowledge=False)
        self.assertTrue(blocked.to_dict()["blocked_reasons"])
        before = set(self.case.store.iterdir())
        with self.assertRaises(ValueError):
            with self.acquire(blocked):
                self.fail("Unproven absence acquired recovery")
        self.assertEqual(set(self.case.store.iterdir()), before)
        with patch("fcntl.flock", side_effect=AssertionError("planning lease")):
            plan = self.plan()
        self.assertEqual(plan.to_dict()["blocked_reasons"], [])
        self.assertEqual(len(plan.to_dict()["recovered_observations"]), 1)
        primary_node = self.case.primary.stat().st_ino
        with self.acquire(plan) as owner:
            owner.recover_all()
            custody = owner.handoff()
            observe_original_namespace_under_lifecycle_lock(
                self.case.root, self.case.original, custody
            )
            with self.assertRaises(ValueError):
                custody.require_primary_creation(self.case.root)
        self.assertEqual(self.case.primary.stat().st_ino, primary_node)
        self.assertFalse(self.case.hint.exists())

    def test_eight_clean_handoffs_keep_distinct_retired_file_generations(self):
        self.fixture()
        saved, observed = self.saved, self.observation
        for generation in range(1, 9):
            plan = self.plan(saved, observed)
            self.assertEqual(len(plan.to_dict()["recovered_observations"]), generation)
            with self.acquire(plan) as owner:
                owner.recover_all()
                custody = owner.handoff()
                observe_original_namespace_under_lifecycle_lock(
                    self.case.root, self.case.original, custody
                )
                saved, observed, origin = owner.saved, owner.observation, owner.origin
                artifacts = owner.inspect()["artifacts"]
                self.assertEqual(len(artifacts), generation + 3)
                self.assertEqual(len({row["key"] for row in artifacts}), len(artifacts))
            self.assertFalse(self.case.hint.exists())
            self.assertEqual(self.base.read(saved, observed), origin)
        self.assertTrue((self.saved.path / "archive").is_file())

    def test_acknowledged_observation_has_a_real_exclusive_lease_before_allocation(
        self,
    ):
        self.fixture()
        plan = self.plan()
        descriptor = os.open(self.observation.path, os.O_RDONLY)
        before = set(self.case.store.iterdir())
        try:
            _acquire(descriptor, self.observation.path, timeout_seconds=0)
            with self.assertRaises(CacheLockError):
                with self.acquire(plan):
                    self.fail("Contended recovered observation acquired recovery")
        finally:
            _release(descriptor)
            os.close(descriptor)
        self.assertEqual(set(self.case.store.iterdir()), before)
        with self.acquire(plan) as owner:
            self.assertEqual(owner.inspect()["blocked_reasons"], [])

    def test_a_later_captured_archive_cannot_disappear_under_earlier_cleanup_evidence(
        self,
    ):
        self.fixture(keep_hint=True)
        self.assertTrue(self.case.hint.exists())
        with self.acquire(self.plan()) as owner:
            owner.recover_all()
            owner.handoff()
            saved, observed = owner.saved, owner.observation
        archive = saved.path / "archive"
        self.assertTrue(archive.is_file())
        archive.unlink()
        plan = self.plan(saved, observed)
        self.assertIn(
            "unresolved-runtime-history-node", plan.to_dict()["blocked_reasons"]
        )
        with self.assertRaises(ValueError):
            with self.acquire(plan):
                self.fail("Missing captured archive acquired recovery")

    def test_inherited_retirement_prefix_cannot_be_removed_with_a_new_content_hash(
        self,
    ):
        self.fixture()
        with self.acquire(self.plan()) as second:
            second.recover_all()
            second_saved = second.saved
        plan = self.plan(second_saved, acknowledge=False)
        with self.acquire(plan) as third:
            saved = third.saved
        document = saved.to_dict()
        document["reviewed_plan"]["recovered_observations"] = []
        document["reviewed_plan_identity"] = canonical_identity(
            document["reviewed_plan"]
        ).uri
        (saved.path / "recovery.json").write_bytes(canonical_json_bytes(document))
        with self.assertRaisesRegex(ValueError, "observation history prefix"):
            inspect_runtime_recovery_history(
                self.case.root,
                self.publication.path,
                saved.path,
                expected_publication_identity=self.publication.identity,
                expected_recovery_identity=canonical_identity(document).uri,
            )

    def test_replaced_acknowledged_observation_refuses_without_private_allocation(self):
        self.fixture()
        plan = self.plan()
        self.observation.path.rename(self.observation.path.with_suffix(".preserved"))
        self.observation.path.write_bytes(self.observation.canonical_bytes)
        self.observation.path.chmod(0o600)
        before = set(self.case.store.iterdir())
        with self.assertRaises(ValueError):
            with self.acquire(plan):
                self.fail("Replaced observation acquired recovery")
        self.assertEqual(set(self.case.store.iterdir()), before)

    def test_valid_cleanup_evidence_does_not_hide_changed_original_source(self):
        self.fixture()
        self.case.source.write_bytes(b"changed")
        self.base.read(self.saved, self.observation)
        plan = self.plan()
        self.assertIn("original-source-changed", plan.to_dict()["blocked_reasons"])
        before = set(self.case.store.iterdir())
        with self.assertRaises(ValueError):
            with self.acquire(plan):
                self.fail("Changed original source acquired recovery")
        self.assertEqual(set(self.case.store.iterdir()), before)

    def test_real_continuation_exit_and_crash_states_recover_with_inherited_evidence(
        self,
    ):
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters.retained_layout_runtime_recovery import (
 acquire_initial_runtime_recovery,
)
from literate_ai.adapters.retained_layout_runtime_recovery_history import (
 plan_runtime_recovery_successor,
)
root,pub,parent=map(Path,sys.argv[1:4]);pub_id,parent_id,obs_id,kind=sys.argv[4:8]
plan=plan_runtime_recovery_successor(root,pub,parent,
 expected_publication_identity=pub_id,expected_recovery_identity=parent_id,
 expected_observation_identity=obs_id)
with acquire_initial_runtime_recovery(root,pub,plan=plan,
 expected_plan_identity=plan.identity,acknowledge=True) as owner:
 owner.recover_all()
 observed=None
 if kind!='published':
  owner.handoff()
  observed=owner.observation.identity
 print(json.dumps({'path':str(owner.saved.path),'identity':owner.saved.identity,
  'observation':observed}),flush=True)
 if kind!='normal':os._exit(23)
"""
        for kind in ("normal", "published", "handed-off"):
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
                        str(self.saved.path),
                        self.publication.identity,
                        self.saved.identity,
                        self.observation.identity,
                        kind,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(
                    result.returncode, 0 if kind == "normal" else 23, result.stderr
                )
                marker = json.loads(result.stdout)
                plan = plan_runtime_recovery_successor(
                    self.case.root,
                    self.publication.path,
                    Path(marker["path"]),
                    expected_publication_identity=self.publication.identity,
                    expected_recovery_identity=marker["identity"],
                    expected_observation_identity=marker["observation"],
                )
                self.assertEqual(plan.to_dict()["blocked_reasons"], [])
                with self.acquire(plan) as owner:
                    owner.recover_all()
                    custody = owner.handoff()
                    observe_original_namespace_under_lifecycle_lock(
                        self.case.root, self.case.original, custody
                    )
                    self.assertEqual(
                        json.loads(self.case.hint.read_bytes())["pid"], os.getpid()
                    )
                self.assertEqual(self.case.primary.stat().st_ino, primary_node)
                self.assertFalse(self.case.hint.exists())
