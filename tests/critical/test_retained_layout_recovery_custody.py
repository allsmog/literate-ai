"""Real recovery leases and unchanged files; no recovery mutation is implemented."""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai._cache_lock import CacheLockError
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters import retained_layout_action as actions
from literate_ai.adapters import retained_layout_recovery_custody as recovery
from literate_ai.adapters.lifecycle_lock import (
    ProjectLifecycleLockError,
    _project_lifecycle_custody,
    project_lifecycle_lock_path,
)
from literate_ai.adapters.retained_layout_inventory import (
    observe_original_retained_namespace,
)
from literate_ai.adapters.retained_layout_recovery import (
    RetainedLayoutMetadataIntent,
    prepare_initial_layout_recovery_intent,
    read_layout_recovery_intent,
)
from literate_ai.adapters.retained_layout_recovery_plan import (
    plan_initial_layout_recovery,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits


@unittest.skipIf(os.name == "nt", "Recovery custody requires native POSIX leases")
class InitialLayoutRecoveryCustodyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root, self.store = self.base / "project", self.base / "store"
        self.root.mkdir()
        self.store.mkdir(mode=0o700)
        (self.root / "original").write_bytes(b"original")
        self.original = observe_original_retained_namespace(
            self.root, RetainedProjectLimits(100, 4096, 32768)
        )
        self.reviewed = "sha256:" + "a" * 64

    def prepare(self, custody):
        return prepare_initial_layout_recovery_intent(
            self.root,
            self.original,
            custody,
            recovery_root=self.store,
            reviewed_plan_identity=self.reviewed,
            metadata=(
                RetainedLayoutMetadataIntent("alpha.json", b"alpha"),
                RetainedLayoutMetadataIntent("new/deep/data", b"new"),
            ),
        )

    def action(self, custody, intent):
        return actions.acquire_initial_metadata_action(
            self.root,
            self.original,
            custody,
            intent,
            expected_intent_identity=intent.identity,
            expected_plan_identity=self.reviewed,
            acknowledge=True,
        )

    def fixture(self, state="staged"):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            intent = self.prepare(custody)
            path = intent.path / "intent.json"
            if state != "prepared":
                with self.action(custody, intent) as action:
                    path = action.path / "action.json"
                    if state == "published":
                        action.publish_all()
                    elif state == "partial":
                        with (
                            patch.object(
                                actions,
                                "publish_directory_between_owned_parents_exclusive",
                                side_effect=OSError("controlled before group"),
                            ),
                            self.assertRaises(OSError),
                        ):
                            action.publish_all()
        return intent, path

    def plan(self, intent):
        return plan_initial_layout_recovery(
            self.root, intent.path, expected_intent_identity=intent.identity
        )

    def acquire(self, intent, plan, **overrides):
        arguments = dict(
            plan=plan, expected_plan_identity=plan.identity, acknowledge=True
        )
        arguments.update(overrides)
        return recovery.acquire_initial_recovery_custody(
            self.root, intent.path, **arguments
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

    def assert_lease(self, path, *, busy):
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            if busy:
                with self.assertRaises(CacheLockError):
                    _acquire(descriptor, path, timeout_seconds=0)
            else:
                _acquire(descriptor, path, timeout_seconds=0)
                _release(descriptor)
        finally:
            os.close(descriptor)

    def test_staged_partial_published_and_prepared_hold_real_leases_without_writes(
        self,
    ):
        # Separate roots ensure each state has its own real primary creation.
        for state in ("staged", "partial", "published", "prepared"):
            with self.subTest(state=state):
                fixture = type(self)("runTest")
                fixture.setUp()
                try:
                    intent, record = fixture.fixture(state)
                    plan = fixture.plan(intent)
                    before = fixture.footprint()
                    with fixture.acquire(intent, plan) as owner:
                        owner.revalidate()
                        fixture.assert_lease(
                            project_lifecycle_lock_path(fixture.root), busy=True
                        )
                        fixture.assert_lease(record, busy=True)
                        with self.assertRaises(ProjectLifecycleLockError):
                            with _project_lifecycle_custody(
                                fixture.root, operation="rebuild"
                            ):
                                self.fail("Competing lifecycle acquired primary")
                        self.assertEqual(fixture.footprint(), before)
                    fixture.assert_lease(
                        project_lifecycle_lock_path(fixture.root), busy=False
                    )
                    fixture.assert_lease(record, busy=False)
                    self.assertEqual(fixture.footprint(), before)
                    with self.assertRaisesRegex(ValueError, "no longer live"):
                        owner.revalidate()
                finally:
                    fixture.doCleanups()

    def test_acknowledgement_and_hash_fail_before_any_lease(self):
        intent, _ = self.fixture()
        plan = self.plan(intent)
        before = self.footprint()
        with patch.object(
            recovery, "acquire_file_lock", side_effect=AssertionError("leased")
        ):
            for override in (
                {"acknowledge": False},
                {"acknowledge": 1},
                {"expected_plan_identity": "sha256:" + "b" * 64},
            ):
                with self.subTest(override=override), self.assertRaises(ValueError):
                    with self.acquire(intent, plan, **override):
                        self.fail("Unacknowledged scope yielded")
        self.assertEqual(self.footprint(), before)

    def test_stale_source_refuses_before_leases_and_preserves_edit(self):
        intent, _ = self.fixture()
        plan = self.plan(intent)
        (self.root / "original").write_bytes(b"operator edit")
        before = self.footprint()
        with (
            patch.object(
                recovery, "acquire_file_lock", side_effect=AssertionError("leased")
            ),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            with self.acquire(intent, plan):
                self.fail("Stale plan yielded")
        self.assertEqual(self.footprint(), before)

    def test_live_publisher_refuses_without_touching_diagnostic(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            intent = self.prepare(custody)
            with self.action(custody, intent):
                plan = self.plan(intent)
                before = self.footprint()
                with self.assertRaises(CacheLockError):
                    with self.acquire(intent, plan):
                        self.fail("Recovery acquired live publisher primary")
                self.assertEqual(self.footprint(), before)

    def test_record_contention_releases_primary_without_writes(self):
        intent, record = self.fixture()
        plan = self.plan(intent)
        descriptor = os.open(record, os.O_RDONLY)
        try:
            _acquire(descriptor, record, timeout_seconds=0)
            before = self.footprint()
            with self.assertRaises(CacheLockError):
                with self.acquire(intent, plan):
                    self.fail("Recovery acquired leased action record")
            self.assert_lease(project_lifecycle_lock_path(self.root), busy=False)
            self.assertEqual(self.footprint(), before)
        finally:
            _release(descriptor)
            os.close(descriptor)

    def test_identical_foreign_primary_replacement_is_preserved(self):
        intent, _ = self.fixture()
        plan = self.plan(intent)
        primary = project_lifecycle_lock_path(self.root)
        primary.rename(primary.with_name("preserved-primary"))
        primary.write_bytes(b"\0")
        before = self.footprint()
        with self.assertRaises(ValueError):
            with self.acquire(intent, plan):
                self.fail("Foreign replacement yielded")
        self.assertEqual(self.footprint(), before)

    def test_missing_primary_is_never_recreated(self):
        intent, _ = self.fixture()
        plan = self.plan(intent)
        primary = project_lifecycle_lock_path(self.root)
        primary.unlink()
        before = self.footprint()
        with (
            patch.object(
                recovery, "acquire_file_lock", side_effect=AssertionError("leased")
            ),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            with self.acquire(intent, plan):
                self.fail("Missing primary yielded custody")
        self.assertFalse(primary.exists())
        self.assertEqual(self.footprint(), before)

    def test_changed_source_inside_scope_refuses_and_releases_both_leases(self):
        intent, record = self.fixture()
        plan = self.plan(intent)
        with self.acquire(intent, plan) as owner:
            (self.root / "original").write_bytes(b"edit during recovery")
            with self.assertRaisesRegex(ValueError, "stale"):
                owner.revalidate()
        self.assert_lease(project_lifecycle_lock_path(self.root), busy=False)
        self.assert_lease(record, busy=False)
        self.assertEqual((self.root / "original").read_bytes(), b"edit during recovery")

    def test_owner_cannot_serialize_or_survive_fork(self):
        intent, _ = self.fixture()
        plan = self.plan(intent)
        with self.acquire(intent, plan) as owner:
            with self.assertRaises(TypeError):
                pickle.dumps(owner)
            with self.assertRaises(AttributeError):
                owner.root = self.store
            pid = os.fork()
            if pid == 0:
                try:
                    owner.revalidate()
                except ValueError:
                    os._exit(0)
                os._exit(24)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)
            owner.revalidate()

    def test_change_during_acquisition_refuses_and_releases_both_leases(self):
        intent, record = self.fixture()
        plan = self.plan(intent)
        acquire = recovery.acquire_file_lock

        def changed_after_lock(descriptor, path, **kwargs):
            acquire(descriptor, path, **kwargs)
            if path == record:
                (self.root / "original").write_bytes(b"edit during lock acquisition")

        with (
            patch.object(recovery, "acquire_file_lock", side_effect=changed_after_lock),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            with self.acquire(intent, plan):
                self.fail("Changed state yielded recovery custody")
        self.assert_lease(project_lifecycle_lock_path(self.root), busy=False)
        self.assert_lease(record, busy=False)
        self.assertEqual(
            (self.root / "original").read_bytes(), b"edit during lock acquisition"
        )

    def test_record_replacement_inside_scope_preserves_both_nodes(self):
        intent, record = self.fixture()
        plan = self.plan(intent)
        with self.acquire(intent, plan) as owner:
            content = record.read_bytes()
            saved = record.with_name("preserved-action.json")
            record.rename(saved)
            record.write_bytes(content)
            before = self.footprint()
            with self.assertRaisesRegex(ValueError, "lease node or bytes changed"):
                owner.revalidate()
            self.assertEqual(self.footprint(), before)
        self.assertEqual(saved.read_bytes(), content)
        self.assertEqual(record.read_bytes(), content)
        self.assert_lease(project_lifecycle_lock_path(self.root), busy=False)

    def test_foreign_staging_members_refuse_before_leases(self):
        intent, record = self.fixture()
        foreign = record.parent / "files" / "foreign"
        foreign.write_bytes(b"operator")
        plan = self.plan(intent)
        before = self.footprint()
        with (
            patch.object(
                recovery, "acquire_file_lock", side_effect=AssertionError("leased")
            ),
            self.assertRaisesRegex(ValueError, "blocked"),
        ):
            with self.acquire(intent, plan):
                self.fail("Foreign staging yielded custody")
        self.assertEqual(self.footprint(), before)

    def test_actual_crash_hint_is_preserved_and_never_adopted_as_owner(self):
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
with _project_lifecycle_custody(
 root,operation='onboard-adopt',_require_new_primary=True,
) as custody:
 intent=prepare_initial_layout_recovery_intent(root,original,custody,recovery_root=store,reviewed_plan_identity='sha256:'+'a'*64,metadata=(RetainedLayoutMetadataIntent('alpha.json',b'alpha'),))
 print(json.dumps({'path':str(intent.path),'identity':intent.identity}),flush=True)
 with actions.acquire_initial_metadata_action(
  root,original,custody,intent,expected_intent_identity=intent.identity,
  expected_plan_identity='sha256:'+'a'*64,acknowledge=True,
 ) as action:
  action.publish_all()
  os._exit(23)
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
        plan = self.plan(intent)
        self.assertTrue(
            all(row["state"] == "matching" for row in plan.to_dict()["runtime"])
        )
        before = self.footprint()
        diagnostic = project_lifecycle_lock_path(self.root).with_suffix(
            ".lock.owner.json"
        )
        descriptor = os.open(diagnostic, os.O_RDONLY)
        try:
            # A separate lease on the historical hint cannot grant recovery
            # authority, nor may recovery remove that independently leased node.
            _acquire(descriptor, diagnostic, timeout_seconds=0)
            with self.acquire(intent, plan) as owner:
                owner.revalidate()
                self.assertEqual(self.footprint(), before)
                self.assert_lease(diagnostic, busy=True)
        finally:
            _release(descriptor)
            os.close(descriptor)
        self.assertEqual(self.footprint(), before)
