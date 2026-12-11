"""Deterministic directory-before-file fsync ordering and error propagation tests."""

from __future__ import annotations

import errno
import json
import os
import stat
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from literate_ai import _filesystem
from literate_ai.adapters import orchestration_initialization as initialization
from literate_ai.adapters import repository_locks as lock_storage
from literate_ai.adapters import repository_refresh_application as application
from literate_ai.adapters.repository_lock_planning import prepare_repository_lock
from literate_ai.adapters.repository_orchestration import OrchestrationInventoryError
from tests.support import fixtures_test_orchestration_planning as planning_fixtures
from tests.support import fixtures_test_refresh_file_custody as refresh_fixtures
from tests.support.fixtures_test_repository_orchestration import git, snapshot
from tests.support.symlinks import skip_unless_symlinks_followable


@contextmanager
def _trace_filesystem_ops(*, fail_fsync=None):
    """Record real open/fsync/link/rename/replace/unlink/rmdir operations."""

    events: list[tuple[object, ...]] = []
    fd_paths: dict[int, Path] = {}
    real_open = os.open
    real_fsync = os.fsync
    real_close = os.close
    real_link = os.link
    real_rename = os.rename
    real_replace = os.replace
    real_unlink = os.unlink
    real_rmdir = os.rmdir

    def _norm(value) -> Path:
        return Path(os.path.abspath(os.fsdecode(value)))

    def traced_open(path, flags, mode=0o777, *, dir_fd=None):
        fd = (
            real_open(path, flags, mode)
            if dir_fd is None
            else real_open(path, flags, mode, dir_fd=dir_fd)
        )
        if dir_fd is None:
            fd_paths[fd] = _norm(path)
        return fd

    def traced_fsync(fd):
        metadata = os.fstat(fd)
        kind = "dir" if stat.S_ISDIR(metadata.st_mode) else "file"
        path = fd_paths.get(fd)
        events.append(("fsync", kind, path))
        if fail_fsync is not None:
            error = fail_fsync(kind, path, events)
            if error is not None:
                raise error
        return real_fsync(fd)

    def traced_close(fd):
        fd_paths.pop(fd, None)
        return real_close(fd)

    def traced_link(src, dst, **kwargs):
        result = real_link(src, dst, **kwargs)
        events.append(("link", _norm(src), _norm(dst)))
        return result

    def traced_rename(src, dst, **kwargs):
        result = real_rename(src, dst, **kwargs)
        events.append(("rename", _norm(src), _norm(dst)))
        return result

    def traced_replace(src, dst, **kwargs):
        result = real_replace(src, dst, **kwargs)
        events.append(("replace", _norm(src), _norm(dst)))
        return result

    def traced_unlink(path, **kwargs):
        result = real_unlink(path, **kwargs)
        if not kwargs.get("dir_fd"):
            events.append(("unlink", _norm(path)))
        return result

    def traced_rmdir(path, **kwargs):
        result = real_rmdir(path, **kwargs)
        if not kwargs.get("dir_fd"):
            events.append(("rmdir", _norm(path)))
        return result

    with ExitStack() as stack:
        stack.enter_context(patch.object(os, "open", side_effect=traced_open))
        stack.enter_context(patch.object(os, "fsync", side_effect=traced_fsync))
        stack.enter_context(patch.object(os, "close", side_effect=traced_close))
        stack.enter_context(patch.object(os, "link", side_effect=traced_link))
        stack.enter_context(patch.object(os, "rename", side_effect=traced_rename))
        stack.enter_context(patch.object(os, "replace", side_effect=traced_replace))
        stack.enter_context(patch.object(os, "unlink", side_effect=traced_unlink))
        stack.enter_context(patch.object(os, "rmdir", side_effect=traced_rmdir))
        yield events


class FilesystemSyncHelperTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "POSIX directory and read-only file fsync")
    def test_sync_directories_before_files_orders_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            nested = root / "nested"
            nested.mkdir()
            first = root / "first.txt"
            second = nested / "second.txt"
            first.write_bytes(b"first\n")
            second.write_bytes(b"second\n")

            with _trace_filesystem_ops() as events:
                _filesystem.sync_directories_before_files(
                    (nested, root, nested),
                    (first, second, first),
                )

            fsyncs = [event for event in events if event[0] == "fsync"]
            self.assertEqual(
                fsyncs,
                [
                    ("fsync", "dir", nested),
                    ("fsync", "dir", root),
                    ("fsync", "file", first),
                    ("fsync", "file", second),
                ],
            )

    @unittest.skipIf(os.name == "nt", "POSIX O_NOFOLLOW and type checks")
    def test_sync_helpers_refuse_symlinks_and_wrong_node_types(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            regular = root / "file.txt"
            regular.write_bytes(b"data\n")
            skip_unless_symlinks_followable(self, root)
            file_link = root / "file.link"
            dir_link = root / "dir.link"
            file_link.symlink_to(regular)
            dir_link.symlink_to(root)

            with self.assertRaises(OSError):
                _filesystem.fsync_regular_file(file_link)
            with self.assertRaises(OSError):
                _filesystem.fsync_directory(dir_link)
            with self.assertRaises((OSError, _filesystem.UnsafeFilesystemPathError)):
                _filesystem.fsync_directory(regular)
            with self.assertRaises(_filesystem.UnsafeFilesystemPathError):
                _filesystem.fsync_regular_file(root)

    @unittest.skipIf(os.name == "nt", "POSIX fsync error propagation")
    def test_sync_helpers_propagate_oserror_honestly(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            regular = root / "file.txt"
            regular.write_bytes(b"data\n")

            def fail_all(_kind, _path, _events):
                return OSError(errno.EIO, "simulated sync I/O error")

            with _trace_filesystem_ops(fail_fsync=fail_all):
                with self.assertRaises(OSError) as caught:
                    _filesystem.sync_directories_before_files((root,), (regular,))
            self.assertEqual(caught.exception.errno, errno.EIO)

    def test_windows_sync_helpers_are_safe_noops(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            regular = root / "file.txt"
            regular.write_bytes(b"data\n")
            with (
                patch.object(_filesystem.os, "name", "nt"),
                patch.object(
                    _filesystem.os,
                    "open",
                    side_effect=AssertionError("Windows must not open dir/ro fsync fd"),
                ),
            ):
                _filesystem.fsync_directory(root)
                _filesystem.fsync_regular_file(regular)
                _filesystem.sync_directories_before_files((root,), (regular,))


@unittest.skipIf(os.name == "nt", "POSIX directory-before-file fsync ordering")
class OrchestrationInitializationFsyncTests(unittest.TestCase):
    def setUp(self):
        fixture = planning_fixtures.OrchestrationPlanningTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.root, self.declaration = fixture.root, fixture.declaration
        (self.root / "README.md").write_bytes(b"Existing project README\n")

    def plan(self):
        return initialization.plan_orchestration_initialization(
            self.root,
            self.declaration,
            project_id="super",
            version="1.0.0",
        )

    def initialize(self, plan):
        return initialization.initialize_orchestration(
            self.root,
            self.declaration,
            project_id="super",
            version="1.0.0",
            expected_plan_identity=plan["plan_identity"],
            acknowledged=True,
        )

    def test_initialization_flushes_directories_before_files_across_publish_and_cleanup(
        self,
    ):
        plan = self.plan()
        stage = self.root / ".literate" / ".orchestration-stage"
        manifest = self.root / "literate.project.json"

        with _trace_filesystem_ops() as events:
            result = self.initialize(plan)

        self.assertEqual(result["state"], "initialized")
        self.assertEqual(result["cleanup_retained"], [])

        # Every published link must flush staging and target dirs before target file.
        link_indices = [
            index for index, event in enumerate(events) if event[0] == "link"
        ]
        self.assertGreater(len(link_indices), 0)
        for index in link_indices:
            _, src, dst = events[index]
            post_link = events[index + 1 :]
            src_dir_pos = post_link.index(("fsync", "dir", src.parent))
            dst_dir_pos = post_link.index(("fsync", "dir", dst.parent))
            file_pos = post_link.index(("fsync", "file", dst))
            self.assertLess(src_dir_pos, file_pos)
            self.assertLess(dst_dir_pos, file_pos)

        # Stage cleanup must fsync stage before rmdir, then flush .literate and root
        # before flushing the published manifest and root files.
        stage_rmdir = events.index(("rmdir", stage))
        stage_unlink = max(
            index
            for index, event in enumerate(events)
            if event[0] == "unlink" and event[1].is_relative_to(stage)
        )
        self.assertLess(stage_unlink, stage_rmdir)
        between_unlink_and_rmdir = events[stage_unlink + 1 : stage_rmdir]
        self.assertIn(("fsync", "dir", stage), between_unlink_and_rmdir)

        after_rmdir = events[stage_rmdir + 1 :]
        literate_dir_pos = after_rmdir.index(("fsync", "dir", self.root / ".literate"))
        root_dir_pos = after_rmdir.index(("fsync", "dir", self.root))
        manifest_file_pos = after_rmdir.index(("fsync", "file", manifest))
        self.assertLess(literate_dir_pos, manifest_file_pos)
        self.assertLess(root_dir_pos, manifest_file_pos)

        # No pathname mutations remain after the final published-file fsync.
        last_file_fsync = max(
            index
            for index, event in enumerate(after_rmdir)
            if event[0] == "fsync" and event[1] == "file"
        )
        trailing_mutations = [
            event
            for event in after_rmdir[last_file_fsync + 1 :]
            if event[0] in {"link", "rename", "replace", "unlink", "rmdir"}
        ]
        self.assertEqual(trailing_mutations, [])

    def test_initialization_publish_sync_failure_rolls_back_cleanly(self):
        before = snapshot(self.root)
        plan = self.plan()
        manifest = self.root / "literate.project.json"
        failed = False

        def fail_manifest_publish_sync(kind, path, events):
            nonlocal failed
            if (
                not failed
                and kind == "file"
                and path == manifest
                and any(event[0] == "link" and event[2] == manifest for event in events)
            ):
                failed = True
                return OSError(errno.EIO, "publish sync failed")
            return None

        with _trace_filesystem_ops(fail_fsync=fail_manifest_publish_sync):
            with self.assertRaises(OrchestrationInventoryError) as caught:
                self.initialize(plan)

        self.assertTrue(failed)
        self.assertEqual(caught.exception.code, "orchestration.initialization_failed")
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse((self.root / ".literate").exists())

    def test_initialization_stage_cleanup_sync_failure_propagates_honestly(self):
        plan = self.plan()
        stage = self.root / ".literate" / ".orchestration-stage"
        failed = False

        def fail_stage_cleanup_sync(kind, path, events):
            nonlocal failed
            if (
                not failed
                and kind == "dir"
                and path == stage
                and any(
                    event[0] == "unlink" and event[1].is_relative_to(stage)
                    for event in events
                )
            ):
                failed = True
                return OSError(errno.EIO, "stage directory sync failed")
            return None

        with _trace_filesystem_ops(fail_fsync=fail_stage_cleanup_sync):
            with self.assertRaises(OSError) as caught:
                self.initialize(plan)

        self.assertTrue(failed)
        self.assertEqual(caught.exception.errno, errno.EIO)

    def test_initialization_post_cleanup_manifest_sync_failure_propagates_honestly(
        self,
    ):
        plan = self.plan()
        stage = self.root / ".literate" / ".orchestration-stage"
        manifest = self.root / "literate.project.json"
        failed = False

        def fail_final_manifest_sync(kind, path, events):
            nonlocal failed
            if (
                not failed
                and kind == "file"
                and path == manifest
                and ("rmdir", stage) in events
            ):
                failed = True
                return OSError(errno.EIO, "post-cleanup manifest sync failed")
            return None

        with _trace_filesystem_ops(fail_fsync=fail_final_manifest_sync):
            with self.assertRaises(OSError) as caught:
                self.initialize(plan)

        self.assertTrue(failed)
        self.assertEqual(caught.exception.errno, errno.EIO)


@unittest.skipIf(os.name == "nt", "POSIX directory-before-file fsync ordering")
class RepositoryRefreshFsyncTests(unittest.TestCase):
    def setUp(self):
        harness = refresh_fixtures.RefreshFileCustodyTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        self.harness = harness
        self.source = harness.fixture
        self.child = self.source.child

    def publish_child_commit(self, content: bytes = b"prospective\n") -> str:
        (self.child / "source.txt").write_bytes(content)
        git(self.child, "add", "source.txt")
        git(self.child, "commit", "-q", "-m", "prospective tree")
        target = git(self.child, "rev-parse", "HEAD").decode().strip()
        git(
            self.child,
            "push",
            self.source.remote.as_uri(),
            "HEAD:refs/heads/main",
        )
        git(self.child, "checkout", "-q", self.source.pin)
        return target

    def prepared(self, target: str):
        return self.source.prepare(self.source.inputs(target))

    def stage(self, owned):
        files = owned.prepare_filesystem_changes()
        objects = files.prepare_objects()
        return objects.stage(metadata=True)

    def test_refresh_flushes_dirs_before_files_on_rename_publish_discard_and_cleanup(
        self,
    ):
        target = self.publish_child_commit()
        prepared = self.prepared(target)
        manifest = self.source.root / "literate.project.json"

        with _trace_filesystem_ops() as events:
            with self.harness.acquire(prepared) as owned:
                with self.stage(owned) as stage:
                    stage_dir = stage.path
                    result = application.apply_repository_refresh(stage)
                    self.assertEqual(result.state, "committed")
                    self.assertEqual(result.cleanup_retained, ())

        # Every rename into live custody (.litai-refresh-*) must flush parent dir
        # before flushing the moved regular file.
        custody_renames = [
            index
            for index, event in enumerate(events)
            if event[0] == "rename" and event[2].name.startswith(".litai-refresh-")
        ]
        self.assertGreater(len(custody_renames), 0)
        for index in custody_renames:
            _, _src, custody = events[index]
            post_rename = events[index + 1 :]
            dir_pos = post_rename.index(("fsync", "dir", custody.parent))
            file_pos = post_rename.index(("fsync", "file", custody))
            self.assertLess(dir_pos, file_pos)

            # When that custody node is later discarded, its parent dir must be flushed.
            discard_pos = post_rename.index(("unlink", custody))
            post_discard = post_rename[discard_pos + 1 :]
            self.assertIn(("fsync", "dir", custody.parent), post_discard)

        # Published manifest link + temp unlink must flush root before manifest file.
        manifest_link = max(
            index
            for index, event in enumerate(events)
            if event[0] == "link" and event[2] == manifest
        )
        temp_source = events[manifest_link][1]
        temp_unlink = events.index(("unlink", temp_source), manifest_link + 1)
        post_publish = events[temp_unlink + 1 :]
        root_dir_pos = post_publish.index(("fsync", "dir", manifest.parent))
        manifest_file_pos = post_publish.index(("fsync", "file", manifest))
        self.assertLess(root_dir_pos, manifest_file_pos)

        # Terminal journal replacement must flush stage dir before application.json.
        journal_path = stage_dir / "application.json"
        journal_replace = max(
            index
            for index, event in enumerate(events)
            if event[0] == "replace" and event[2] == journal_path
        )
        post_replace = events[journal_replace + 1 :]
        stage_dir_pos = post_replace.index(("fsync", "dir", stage_dir))
        journal_file_pos = post_replace.index(("fsync", "file", journal_path))
        self.assertLess(stage_dir_pos, journal_file_pos)

        # Deferred cleanup must flush stage dir before rmdir and parent after rmdir.
        stage_rmdir = events.index(("rmdir", stage_dir))
        last_stage_unlink = max(
            index
            for index, event in enumerate(events[:stage_rmdir])
            if event[0] == "unlink" and event[1].is_relative_to(stage_dir)
        )
        self.assertIn(
            ("fsync", "dir", stage_dir), events[last_stage_unlink + 1 : stage_rmdir]
        )
        self.assertIn(("fsync", "dir", stage_dir.parent), events[stage_rmdir + 1 :])

    def test_root_pin_only_refresh_flushes_rename_publish_and_discard_in_order(self):
        # Advance child HEAD in place (root-pin-only journey from issue #461).
        (self.child / "source.txt").write_bytes(b"root-pin-only child authority\n")
        git(self.child, "add", "source.txt")
        git(self.child, "commit", "-q", "-m", "advance child authority")
        target = git(self.child, "rev-parse", "HEAD").decode().strip()
        git(
            self.child,
            "push",
            self.source.remote.as_uri(),
            "HEAD:refs/heads/main",
        )
        prepared = self.prepared(target)
        manifest = self.source.root / "literate.project.json"

        with _trace_filesystem_ops() as events:
            with self.harness.acquire(prepared) as owned:
                with self.stage(owned) as stage:
                    stage_dir = stage.path
                    result = application.apply_repository_refresh(stage)
                    self.assertEqual(result.state, "committed")
                    self.assertFalse(result.source_writes)
                    self.assertEqual(result.cleanup_retained, ())

        custody_renames = [
            index
            for index, event in enumerate(events)
            if event[0] == "rename" and event[2].name.startswith(".litai-refresh-")
        ]
        self.assertGreater(len(custody_renames), 0)
        for index in custody_renames:
            _, _src, custody = events[index]
            post_rename = events[index + 1 :]
            self.assertLess(
                post_rename.index(("fsync", "dir", custody.parent)),
                post_rename.index(("fsync", "file", custody)),
            )
            discard_pos = post_rename.index(("unlink", custody))
            self.assertIn(
                ("fsync", "dir", custody.parent), post_rename[discard_pos + 1 :]
            )

        manifest_link = max(
            index
            for index, event in enumerate(events)
            if event[0] == "link" and event[2] == manifest
        )
        temp_unlink = events.index(
            ("unlink", events[manifest_link][1]), manifest_link + 1
        )
        post_publish = events[temp_unlink + 1 :]
        self.assertLess(
            post_publish.index(("fsync", "dir", manifest.parent)),
            post_publish.index(("fsync", "file", manifest)),
        )
        stage_rmdir = events.index(("rmdir", stage_dir))
        self.assertIn(("fsync", "dir", stage_dir.parent), events[stage_rmdir + 1 :])

    def test_refresh_publish_sync_failure_rolls_back_without_false_commit(self):
        target = self.publish_child_commit()
        prepared = self.prepared(target)
        original_manifest = (self.source.root / "literate.project.json").read_bytes()
        original_source = (self.child / "source.txt").read_bytes()
        manifest = self.source.root / "literate.project.json"
        failed = False

        def fail_manifest_publish_sync(kind, path, events):
            nonlocal failed
            if (
                not failed
                and kind == "file"
                and path == manifest
                and any(event[0] == "link" and event[2] == manifest for event in events)
            ):
                failed = True
                return OSError(errno.EIO, "refresh manifest sync failed")
            return None

        with _trace_filesystem_ops(fail_fsync=fail_manifest_publish_sync):
            with self.harness.acquire(prepared) as owned:
                with self.assertRaises(OSError) as caught:
                    with self.stage(owned) as stage:
                        application.apply_repository_refresh(stage)

        self.assertTrue(failed)
        self.assertEqual(caught.exception.errno, errno.EIO)
        self.assertEqual(
            (self.source.root / "literate.project.json").read_bytes(),
            original_manifest,
        )
        self.assertEqual((self.child / "source.txt").read_bytes(), original_source)

    def test_refresh_persistent_sync_failure_retains_recovery_staging(self):
        target = self.publish_child_commit()
        prepared = self.prepared(target)
        manifest = self.source.root / "literate.project.json"
        stage_path = None
        tripped = False

        def fail_persistently(kind, path, events):
            nonlocal tripped
            if tripped:
                return OSError(errno.EIO, "persistent disk sync error")
            if (
                kind == "file"
                and path == manifest
                and any(event[0] == "link" and event[2] == manifest for event in events)
            ):
                tripped = True
                return OSError(errno.EIO, "persistent disk sync error")
            return None

        with self.assertRaises(
            (OrchestrationInventoryError, BaseExceptionGroup)
        ) as caught:
            with self.harness.acquire(prepared) as owned:
                with self.stage(owned) as stage:
                    stage_path = stage.path
                    with _trace_filesystem_ops(fail_fsync=fail_persistently):
                        application.apply_repository_refresh(stage)

        self.assertTrue(tripped)
        errors = (
            list(caught.exception.exceptions)
            if isinstance(caught.exception, BaseExceptionGroup)
            else [caught.exception]
        )
        codes = [
            error.code
            for error in errors
            if isinstance(error, OrchestrationInventoryError)
        ]
        self.assertIn("orchestration.refresh_application_rollback_incomplete", codes)
        self.assertIsNotNone(stage_path)
        self.assertTrue(stage_path.is_dir())
        journal = json.loads((stage_path / "application.json").read_bytes())
        self.assertEqual(journal["state"], "applying")

    def test_external_ctime_drift_on_renamed_live_node_still_refuses_discard(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            path = root / "source"
            path.write_bytes(b"reviewed before\n")
            live = object.__new__(application._LiveRefreshApplication)
            live._targets = {}
            live._undos = []
            live._retained_custody = []
            before = application._state(path)

            def bump_ctime_externally(owned):
                # chmod advances ctime while preserving bytes, size, and mtime.
                current_mode = stat.S_IMODE(owned.path.lstat().st_mode)
                os.chmod(owned.path, current_mode ^ 0o004)

            live.transition(
                path,
                before,
                application._State("file", b"prospective\n", 0o644),
                "child:source",
            )
            with (
                patch.object(application, "_before_discard", bump_ctime_externally),
                self.assertRaises(OrchestrationInventoryError) as caught,
            ):
                live.discard_replaced_custody()

            self.assertIn(
                "renamed live node changed before discard", str(caught.exception)
            )
            retained = [
                item
                for item in root.iterdir()
                if item.name.startswith(".litai-refresh-")
            ]
            self.assertEqual(len(retained), 1)

    def test_repository_lock_store_flushes_directory_before_file_and_propagates_errors(
        self,
    ):
        prepared = prepare_repository_lock(self.source.root)
        store = lock_storage.RepositoryLockStore(self.source.root)
        if store.path.exists():
            store.path.unlink()

        with _trace_filesystem_ops() as events:
            updated = store.update(prepared)

        self.assertTrue(updated)
        last_unlink = max(
            index
            for index, event in enumerate(events)
            if event[0] == "unlink" and event[1].parent == store.directory
        )
        post_cleanup = events[last_unlink + 1 :]
        dir_pos = post_cleanup.index(("fsync", "dir", store.directory))
        file_pos = post_cleanup.index(("fsync", "file", store.path))
        self.assertLess(dir_pos, file_pos)

        # Verify post-cleanup sync failure propagates honestly.
        store.path.unlink()
        failed = False

        def fail_final_lock_sync(kind, path, events):
            nonlocal failed
            if (
                not failed
                and kind == "file"
                and path == store.path
                and any(
                    event[0] == "unlink" and event[1] == store.writer_path
                    for event in events
                )
            ):
                failed = True
                return OSError(errno.EIO, "lock post-cleanup sync failed")
            return None

        with _trace_filesystem_ops(fail_fsync=fail_final_lock_sync):
            with self.assertRaises(OSError) as caught:
                store.update(prepared)

        self.assertTrue(failed)
        self.assertEqual(caught.exception.errno, errno.EIO)


if __name__ == "__main__":
    unittest.main()
