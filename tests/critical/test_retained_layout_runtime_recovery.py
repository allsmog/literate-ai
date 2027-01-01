"""Real recovery leases, pre-effect records, native moves and retained crashes."""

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
from literate_ai.adapters import retained_layout_runtime_action as actions
from literate_ai.adapters import retained_layout_runtime_recovery as recovery
from literate_ai.adapters.lifecycle_lock import _read_holder
from literate_ai.adapters.retained_layout_runtime_recovery_plan import (
    plan_initial_runtime_recovery,
)
from tests.critical import test_retained_layout_runtime_action as cases


@unittest.skipIf(os.name == "nt", "Native POSIX runtime recovery effects")
class RuntimeRecoveryTests(unittest.TestCase):
    def fixture(self, existing=0, state="published"):
        self.case = cases.InitialRuntimePublicationTests("runTest")
        self.case.fixture(existing)
        self.addCleanup(self.case.doCleanups)
        self.observation = None
        with self.case.acquire() as publication:
            self.publication = publication.saved
            if state == "partial":
                publish = actions.publish_file_between_owned_parents_exclusive

                def interrupt(*args, **kwargs):
                    publish(*args, **kwargs)
                    raise OSError("producer interrupted")

                with (
                    patch.object(
                        actions,
                        "publish_file_between_owned_parents_exclusive",
                        side_effect=interrupt,
                    ),
                    self.assertRaises(OSError),
                ):
                    publication.publish_all()
            elif state != "staged":
                publication.publish_all()
                if state == "cleaned":
                    publication.handoff()
                    self.observation = publication.observation
        self.plan = plan_initial_runtime_recovery(
            self.case.root,
            self.publication.path,
            expected_publication_identity=self.publication.identity,
            expected_observation_identity=None
            if self.observation is None
            else self.observation.identity,
        )

    def acquire(self, **overrides):
        arguments = dict(
            plan=self.plan, expected_plan_identity=self.plan.identity, acknowledge=True
        )
        arguments.update(overrides)
        return recovery.acquire_initial_runtime_recovery(
            self.case.root, self.publication.path, **arguments
        )

    def inspect(self, saved):
        return recovery.inspect_initial_runtime_recovery(
            saved.path,
            project_root=self.case.root,
            publication_path=self.publication.path,
            expected_publication_identity=self.publication.identity,
            expected_identity=saved.identity,
        )

    def test_real_recovery_for_stages_partial_publication_and_normal_cleanup(self):
        for existing, state in (
            (0, "staged"),
            (1, "staged"),
            (2, "staged"),
            (2, "partial"),
            (0, "published"),
            (2, "published"),
            (0, "cleaned"),
        ):
            with self.subTest(existing=existing, state=state):
                self.fixture(existing, state)
                before = (
                    self.case.primary.stat().st_ino
                    if self.case.primary.exists()
                    else None
                )
                old = self.case.hint.read_bytes() if self.case.hint.exists() else None
                with self.acquire() as owner:
                    saved = owner.saved
                    self.assertEqual(owner.inspect()["blocked_reasons"], [])
                    self.case.assert_busy(saved.path / "recovery.json")
                    self.case.assert_busy(saved.path / "fresh")
                    result = owner.recover_all()
                    self.assertEqual(result["blocked_reasons"], [])
                    self.assertEqual(result["primary"]["state"], "published")
                    self.assertEqual(result["fresh_diagnostic"]["state"], "published")
                    self.assertTrue(result["source"]["original_unchanged"])
                    holder = _read_holder(self.case.primary)
                    self.assertEqual(holder.pid, os.getpid())
                    self.assertEqual(holder.operation, "initial-layout-recovery")
                    self.case.assert_busy(self.case.primary)
                    self.case.assert_busy(self.case.hint)
                    self.assertEqual(
                        self.case.hint.read_bytes(),
                        saved.to_dict()["diagnostic_content"].encode(),
                    )
                    if old is not None:
                        self.assertEqual((saved.path / "archive").read_bytes(), old)
                    if before is not None:
                        self.assertEqual(self.case.primary.stat().st_ino, before)
                    with self.assertRaisesRegex(ValueError, "already started"):
                        owner.recover_all()
                with patch(
                    "fcntl.flock", side_effect=AssertionError("historical lease")
                ):
                    current = self.inspect(saved)
                self.assertEqual(current["blocked_reasons"], [])
                self.assertEqual(self.case.primary.read_bytes(), b"\0")
                self.assertEqual(self.case.source.read_bytes(), b"original source")
                self.assertIsNone(_read_holder(self.case.primary))
                self.assertTrue(self.case.hint.is_file())

    def test_recovery_of_actual_crashed_producer_publishes_this_process_diagnostic(
        self,
    ):
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters import retained_layout_runtime_action as actions
from literate_ai.adapters.retained_layout_inventory import (
 observe_original_retained_namespace,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits
root,store=map(Path,sys.argv[1:3]);kind=sys.argv[3]
original=observe_original_retained_namespace(root,RetainedProjectLimits(100,4096,32768))
name=('publish_file_between_owned_parents_exclusive' if kind=='file'
 else 'publish_directory_between_owned_parents_exclusive')
publish=getattr(actions,name)
def crash(*args,**kwargs):
 publish(*args,**kwargs)
 os._exit(23)
setattr(actions,name,crash)
with actions.acquire_initial_runtime_publication(root,original,recovery_root=store,
 expected_original_identity=original.namespace.identity,
 expected_plan_identity='sha256:'+'a'*64,acknowledge=True) as owner:
 print(json.dumps({'path':str(owner.saved.path),'identity':owner.saved.identity,
  'pid':os.getpid()}),flush=True)
 owner.publish_all()
"""
        for existing, kind in ((2, "file"), (0, "group")):
            with self.subTest(kind=kind):
                self.case = cases.InitialRuntimePublicationTests("runTest")
                self.case.fixture(existing)
                self.addCleanup(self.case.doCleanups)
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        script,
                        str(self.case.root),
                        str(self.case.store),
                        kind,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 23, result.stderr)
                marker = json.loads(result.stdout)
                self.assertNotEqual(marker["pid"], os.getpid())
                self.publication = actions.read_initial_runtime_publication(
                    Path(marker["path"]),
                    project_root=self.case.root,
                    expected_identity=marker["identity"],
                )
                self.plan = plan_initial_runtime_recovery(
                    self.case.root,
                    self.publication.path,
                    expected_publication_identity=self.publication.identity,
                )
                original_primary = self.case.primary.stat().st_ino
                with self.acquire() as owner:
                    observed = owner.recover_all()
                    self.assertEqual(observed["blocked_reasons"], [])
                    self.assertEqual(_read_holder(self.case.primary).pid, os.getpid())
                    self.assertEqual(self.case.primary.stat().st_ino, original_primary)
                    old_entry = self.publication.to_dict()["metadata"][1]
                    retained = (
                        owner.saved.path / "archive"
                        if kind == "group"
                        else self.publication.path / "files" / old_entry["payload"]
                    )
                    self.assertEqual(
                        json.loads(retained.read_bytes())["pid"], marker["pid"]
                    )
                self.assertIsNone(_read_holder(self.case.primary))

    def test_preparation_has_no_project_effect_and_all_leases_are_real(self):
        self.fixture(2, "partial")
        before = {
            p.relative_to(self.case.root): p.lstat().st_ino
            for p in self.case.root.rglob("*")
        }
        with self.acquire() as owner:
            saved = owner.saved
            self.assertEqual(owner.inspect()["primary"]["state"], "published")
            self.case.assert_busy(self.case.primary)
            for frame in saved.to_dict()["runtime_before"]:
                if frame["state"] != "absent":
                    self.case.assert_busy(Path(frame["path"]))
            self.case.assert_busy(self.publication.path / "runtime.json")
            current = {
                p.relative_to(self.case.root): p.lstat().st_ino
                for p in self.case.root.rglob("*")
            }
            self.assertEqual(current, before)
        self.assertTrue((saved.path / "fresh").is_file())
        self.assertFalse(self.case.hint.exists())

    def test_acknowledgement_and_stale_source_refuse_before_private_allocation(self):
        self.fixture()
        before = set(self.case.store.iterdir())
        for arguments in (
            {"acknowledge": False},
            {"expected_plan_identity": "sha256:" + "f" * 64},
        ):
            with self.assertRaises(ValueError):
                with self.acquire(**arguments):
                    self.fail("Invalid acknowledgement acquired recovery")
        self.case.source.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "stale"):
            with self.acquire():
                self.fail("Stale plan acquired recovery")
        self.assertEqual(set(self.case.store.iterdir()), before)

    def test_existing_primary_record_old_hint_and_observation_contention_refuse(self):
        for target in ("primary", "record", "old-hint", "observation"):
            with self.subTest(target=target):
                self.fixture(0, "cleaned" if target == "observation" else "published")
                path = {
                    "primary": self.case.primary,
                    "record": self.publication.path / "runtime.json",
                    "old-hint": self.case.hint,
                    "observation": None
                    if self.observation is None
                    else self.observation.path,
                }[target]
                descriptor = os.open(path, os.O_RDONLY)
                before = set(self.case.store.iterdir())
                try:
                    _acquire(descriptor, path, timeout_seconds=0)
                    with self.assertRaises(CacheLockError):
                        with self.acquire():
                            self.fail("Contended lease acquired recovery")
                finally:
                    _release(descriptor)
                    os.close(descriptor)
                self.assertEqual(set(self.case.store.iterdir()), before)
                with self.acquire() as owner:
                    self.assertEqual(owner.inspect()["blocked_reasons"], [])

    def test_source_edit_after_preparation_preserves_all_project_nodes(self):
        self.fixture()
        old = self.case.hint.read_bytes()
        with self.acquire() as owner:
            self.case.source.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "unresolved"):
                owner.recover_all()
            self.assertTrue((owner.saved.path / "fresh").is_file())
        self.assertEqual(self.case.hint.read_bytes(), old)

    def test_foreign_hint_race_after_archive_preserves_foreign_archive_and_stage(self):
        self.fixture()
        old = self.case.hint.read_bytes()
        publish = recovery.publish_file_between_owned_parents_exclusive

        def collide(source, target, **kwargs):
            if source.name == "fresh":
                target.write_bytes(b"foreign race")
            return publish(source, target, **kwargs)

        with self.acquire() as owner:
            saved = owner.saved
            with (
                patch.object(
                    recovery,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=collide,
                ),
                self.assertRaises(FileExistsError),
            ):
                owner.recover_all()
        self.assertEqual(self.case.hint.read_bytes(), b"foreign race")
        self.assertEqual((saved.path / "archive").read_bytes(), old)
        self.assertTrue((saved.path / "fresh").is_file())
        self.assertIn("unresolved-runtime-node", self.inspect(saved)["blocked_reasons"])

    def test_foreign_archive_race_never_replaces_destination(self):
        self.fixture()
        old = self.case.hint.read_bytes()
        publish = recovery.publish_file_between_owned_parents_exclusive

        def collide(source, target, **kwargs):
            if target.name == "archive":
                target.write_bytes(b"foreign archive")
            return publish(source, target, **kwargs)

        with self.acquire() as owner:
            saved = owner.saved
            with (
                patch.object(
                    recovery,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=collide,
                ),
                self.assertRaises(FileExistsError),
            ):
                owner.recover_all()
        self.assertEqual(self.case.hint.read_bytes(), old)
        self.assertEqual((saved.path / "archive").read_bytes(), b"foreign archive")

    def test_closing_check_accepts_primary_timestamp_only_change(self):
        self.fixture()
        publish = recovery.publish_file_between_owned_parents_exclusive

        def touch_primary(source, target, **kwargs):
            result = publish(source, target, **kwargs)
            if target.name == "archive":
                node = self.case.primary.stat()
                os.utime(self.case.primary, ns=(node.st_atime_ns, node.st_mtime_ns))
            return result

        with self.acquire() as owner:
            saved = owner.saved
            with (
                patch.object(
                    recovery,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=touch_primary,
                ),
            ):
                owner.recover_all()
        self.assertTrue(self.case.hint.exists())
        self.assertTrue((saved.path / "archive").exists())
        self.assertFalse((saved.path / "fresh").exists())

    def test_store_sync_failure_yields_no_executor_and_keeps_prepared_evidence(self):
        self.fixture()
        sync = os.fsync
        store = self.case.store.stat()
        before = self.case.hint.read_bytes()

        def refuse(descriptor):
            node = os.fstat(descriptor)
            if (node.st_dev, node.st_ino) == (store.st_dev, store.st_ino):
                raise OSError("recovery store sync refused")
            return sync(descriptor)

        with (
            patch.object(recovery.os, "fsync", side_effect=refuse),
            self.assertRaisesRegex(OSError, "store sync refused"),
        ):
            with self.acquire():
                self.fail("Unsynchronized recovery yielded executor")
        self.assertEqual(self.case.hint.read_bytes(), before)
        journals = list(self.case.store.glob("runtime-recover-*/recovery.json"))
        self.assertEqual(len(journals), 1)
        self.assertTrue(journals[0].with_name("fresh").is_file())

    def test_private_foreign_siblings_and_replaced_record_refuse(self):
        self.fixture()
        with self.acquire() as owner:
            saved = owner.saved
            (saved.path / "foreign").write_bytes(b"foreign")
            with self.assertRaisesRegex(ValueError, "unresolved"):
                owner.recover_all()
        with self.assertRaises(ValueError):
            recovery.read_initial_runtime_recovery(
                saved.path,
                project_root=self.case.root,
                publication_path=self.publication.path,
                expected_publication_identity=self.publication.identity,
                expected_identity="sha256:" + "f" * 64,
            )
        path = saved.path / "recovery.json"
        path.rename(saved.path / "retained-record")
        path.write_bytes(saved.canonical_bytes)
        path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "physical binding"):
            self.inspect(saved)
        self.assertEqual((saved.path / "foreign").read_bytes(), b"foreign")

    def test_live_scope_expires_and_cannot_be_forked_serialized_or_rebound(self):
        self.fixture()
        with self.acquire() as owner:
            with self.assertRaises(TypeError):
                pickle.dumps(owner)
            with self.assertRaises(AttributeError):
                owner.pid = 0
            pid = os.fork()
            if pid == 0:
                try:
                    owner.recover_all()
                except ValueError:
                    os._exit(0)
                os._exit(24)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)
            owner.inspect()
        with self.assertRaisesRegex(ValueError, "no longer live"):
            owner.recover_all()

    def test_real_crashes_after_group_archive_and_fresh_publication_are_inspectable(
        self,
    ):
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters import retained_layout_runtime_action as actions
from literate_ai.adapters import retained_layout_runtime_recovery as recovery
from literate_ai.adapters.retained_layout_runtime_recovery_plan import (
 plan_initial_runtime_recovery,
)
from literate_ai.adapters.retained_layout_inventory import (
 observe_original_retained_namespace,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits
root,store=map(Path,sys.argv[1:3]);kind=sys.argv[3]
original=observe_original_retained_namespace(root,RetainedProjectLimits(100,4096,32768))
with actions.acquire_initial_runtime_publication(root,original,recovery_root=store,
 expected_original_identity=original.namespace.identity,
 expected_plan_identity='sha256:'+'a'*64,acknowledge=True) as publication:
 saved=publication.saved
 if kind!='group':publication.publish_all()
plan=plan_initial_runtime_recovery(root,saved.path,expected_publication_identity=saved.identity)
with recovery.acquire_initial_runtime_recovery(root,saved.path,plan=plan,
 expected_plan_identity=plan.identity,acknowledge=True) as owner:
 print(json.dumps({'publication_path':str(saved.path),'publication':saved.identity,
  'path':str(owner.saved.path),'identity':owner.saved.identity}),flush=True)
 name=('publish_directory_between_owned_parents_exclusive' if kind=='group'
  else 'publish_file_between_owned_parents_exclusive')
 publish=getattr(recovery,name)
 def crash(source,target,**kwargs):
  result=publish(source,target,**kwargs)
  if (kind=='group' or (kind=='archive' and target.name=='archive')
   or (kind=='fresh' and source.name=='fresh')):
   os._exit(23)
  return result
 setattr(recovery,name,crash)
 owner.recover_all()
"""
        for kind in ("group", "archive", "fresh"):
            with self.subTest(kind=kind):
                self.case = cases.InitialRuntimePublicationTests("runTest")
                self.case.fixture()
                self.addCleanup(self.case.doCleanups)
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        script,
                        str(self.case.root),
                        str(self.case.store),
                        kind,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 23, result.stderr)
                marker = json.loads(result.stdout)
                with patch(
                    "fcntl.flock", side_effect=AssertionError("historical lease")
                ):
                    current = recovery.inspect_initial_runtime_recovery(
                        Path(marker["path"]),
                        project_root=self.case.root,
                        publication_path=Path(marker["publication_path"]),
                        expected_publication_identity=marker["publication"],
                        expected_identity=marker["identity"],
                    )
                self.assertEqual(current["blocked_reasons"], [])
                self.assertEqual(current["primary"]["state"], "published")
                self.assertEqual(
                    current["old_diagnostic"]["state"],
                    "published" if kind == "group" else "archived",
                )
                self.assertEqual(
                    current["fresh_diagnostic"]["state"],
                    "published" if kind == "fresh" else "staged",
                )
                self.assertIsNone(_read_holder(self.case.primary))
                self.assertEqual(self.case.source.read_bytes(), b"original source")
