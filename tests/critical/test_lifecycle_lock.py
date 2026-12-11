"""Regression coverage for the project-scoped lifecycle mutation lock.

Issue #318: two concurrent Standard rebuilds (or a rebuild racing
``--update-receipt``) can each pass planning and then race the same
project's shared checkpoint/finalized-receipt publication state, so one
later fails an internal predecessor-contract check after already paying for
expensive model-backed generation. `project_lifecycle_lock` gives every
project-scoped mutating lifecycle operation one advisory lock so a second
concurrent mutation is rejected -- with a typed diagnostic naming the
current holder -- before it starts. These tests use a
`threading.Barrier` to force a deterministic interleaving (the holder is
guaranteed to be inside the lock when the contender attempts to acquire it)
instead of a flaky sleep-based race.
"""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from literate_ai.adapters import lifecycle_lock as locks
from literate_ai.adapters.lifecycle_lock import (
    ProjectLifecycleLockError,
    project_lifecycle_lock,
    project_lifecycle_lock_path,
)


def _hold_and_die(root: str) -> None:
    """Module-level so ``multiprocessing``'s ``spawn`` context can pickle it.

    Acquires the lock and never releases it: simulates a hard crash while
    the lock is held, then exits the process immediately.
    """

    cm = project_lifecycle_lock(Path(root), operation="rebuild")
    cm.__enter__()
    os._exit(1)


@unittest.skipIf(
    os.name == "nt", "POSIX custody foundation remains unqualified on Windows"
)
class LifecycleRuntimeCustodyTests(unittest.TestCase):
    def test_runtime_recovery_data_has_exact_nodes_and_bytes_but_no_live_custody(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with locks._project_lifecycle_custody(
                root, operation="onboard-adopt", _require_new_primary=True
            ) as custody:
                observed = custody.recovery_observations(root)
                self.assertEqual(len(observed), 2)
                for item in observed:
                    path = root / item.relative_path
                    actual = path.stat()
                    self.assertEqual(len(item.physical), 9)
                    self.assertEqual(item.physical[:2], (actual.st_dev, actual.st_ino))
                    self.assertEqual(
                        item.sha256, hashlib.sha256(path.read_bytes()).hexdigest()
                    )
                saved = json.loads(json.dumps([item.to_dict() for item in observed]))
            self.assertEqual(len(saved), 2)
            with self.assertRaisesRegex(ValueError, "no longer live"):
                custody.recovery_observations(root)

    def test_canonical_snapshot_expires_and_cannot_be_serialized(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with locks._project_lifecycle_custody(
                root, operation="relocate"
            ) as custody:
                observed = custody.snapshot(root)
                lock = project_lifecycle_lock_path(root)
                self.assertEqual(
                    {x.relative_path for x in observed},
                    {
                        lock.relative_to(root).as_posix(),
                        locks._owner_path(lock).relative_to(root).as_posix(),
                    },
                )
                with self.assertRaises(TypeError):
                    pickle.dumps(custody)
                with tempfile.TemporaryDirectory() as other:
                    with self.assertRaisesRegex(ValueError, "project changed"):
                        custody.snapshot(Path(other).resolve())
                (root / "future-original").write_bytes(b"source")
                self.assertEqual(custody.snapshot(root), observed)
                self.assertNotIn("future-original", {x.relative_path for x in observed})
            with self.assertRaisesRegex(ValueError, "no longer live"):
                custody.snapshot(root)
            with project_lifecycle_lock(root, operation="rebuild") as public_value:
                self.assertIsNone(public_value)

    def test_changed_primary_bytes_refuse_and_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with locks._project_lifecycle_custody(
                root, operation="relocate"
            ) as custody:
                lock = project_lifecycle_lock_path(root)
                lock.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "lock changed"):
                    custody.snapshot(root)
            self.assertEqual(lock.read_bytes(), b"changed")

    def test_replaced_primary_refuses_and_preserves_foreign_node(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with locks._project_lifecycle_custody(
                root, operation="relocate"
            ) as custody:
                lock = project_lifecycle_lock_path(root)
                lock.rename(lock.with_suffix(".old"))
                lock.write_bytes(b"\0")
                with self.assertRaisesRegex(ValueError, "lock changed"):
                    custody.snapshot(root)
            self.assertEqual(lock.read_bytes(), b"\0")

    def test_rearranged_ancestor_refuses_even_when_leaf_directory_is_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with locks._project_lifecycle_custody(
                root, operation="relocate"
            ) as custody:
                lock = project_lifecycle_lock_path(root)
                original_leaf = lock.parent.stat().st_ino
                ancestor = lock.parent.parent
                moved = ancestor.with_name("old-locks")
                ancestor.rename(moved)
                ancestor.mkdir()
                (moved / lock.parent.name).rename(lock.parent)
                self.assertEqual(lock.parent.stat().st_ino, original_leaf)
                with self.assertRaisesRegex(ValueError, "ancestry changed"):
                    custody.snapshot(root)
            self.assertTrue(lock.is_file())

    def test_foreign_or_changed_diagnostic_cannot_be_observed_as_owned(self):
        for preexisting in (False, True):
            with (
                self.subTest(preexisting=preexisting),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory).resolve()
                lock = project_lifecycle_lock_path(root)
                owner = locks._owner_path(lock)
                if preexisting:
                    owner.parent.mkdir(parents=True)
                    owner.write_bytes(b"foreign")
                with locks._project_lifecycle_custody(
                    root, operation="relocate"
                ) as custody:
                    if not preexisting:
                        custody.snapshot(root)
                        owner.write_bytes(b"foreign")
                    with self.assertRaisesRegex(ValueError, "diagnostic is not owned"):
                        custody.snapshot(root)
                self.assertEqual(owner.read_bytes(), b"foreign")

    @unittest.skipUnless(hasattr(os, "fork"), "requires actual POSIX fork")
    def test_forked_process_cannot_reuse_parent_custody(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with locks._project_lifecycle_custody(
                root, operation="relocate"
            ) as custody:
                pid = os.fork()
                if pid == 0:
                    try:
                        custody.snapshot(root)
                    except ValueError:
                        os._exit(0)
                    except BaseException:
                        os._exit(2)
                    os._exit(1)
                _, status = os.waitpid(pid, 0)
                self.assertEqual(os.waitstatus_to_exitcode(status), 0)
                self.assertEqual(len(custody.snapshot(root)), 2)


class ProjectLifecycleLockConcurrencyTests(unittest.TestCase):
    def test_second_concurrent_mutation_fails_closed_with_owner_diagnostic(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project_root = Path(directory)
            holder_barrier = threading.Barrier(2)
            release_event = threading.Event()
            holder_error: list[BaseException] = []
            contender_error: list[BaseException | None] = [None]

            def hold() -> None:
                try:
                    with project_lifecycle_lock(project_root, operation="rebuild"):
                        # Signal the contender only once the OS-level lock and
                        # owner diagnostics are published, then block until the
                        # contender has made (and failed) its own attempt.
                        holder_barrier.wait(timeout=5)
                        release_event.wait(timeout=5)
                except BaseException as exc:  # noqa: BLE001 - captured for assertion
                    holder_error.append(exc)

            holder_thread = threading.Thread(target=hold)
            holder_thread.start()
            holder_barrier.wait(timeout=5)
            try:
                try:
                    with project_lifecycle_lock(
                        project_root, operation="update-receipt"
                    ):
                        pass
                except ProjectLifecycleLockError as exc:
                    contender_error[0] = exc
            finally:
                release_event.set()
                holder_thread.join(timeout=5)

            self.assertEqual(holder_error, [])
            self.assertIsNotNone(contender_error[0])
            exc = contender_error[0]
            assert exc is not None
            self.assertEqual(exc.code, "lifecycle.project_locked")
            self.assertIn("rebuild", exc.message)
            self.assertIn(str(os.getpid()), exc.message)

    def test_crashed_holder_process_does_not_leave_a_permanent_stale_lock(
        self,
    ) -> None:
        """A holder that dies without releasing must not wedge the project.

        `project_lifecycle_lock` is built on the same OS-level
        `fcntl.flock`/`msvcrt.locking` primitive already used for immutable
        local-cache publication (`literate_ai._cache_lock`): the operating
        system releases that advisory lock the instant the holding process
        exits for any reason, crash included, with no PID-file or heartbeat
        bookkeeping required.
        """

        with tempfile.TemporaryDirectory() as directory:
            project_root = Path(directory)
            lock_path = project_lifecycle_lock_path(project_root)
            self.assertTrue(
                str(lock_path).startswith(str(project_root.resolve(strict=True)))
            )

            import multiprocessing

            process = multiprocessing.get_context("spawn").Process(
                target=_hold_and_die, args=(str(project_root),)
            )
            process.start()
            process.join(timeout=15)
            self.assertFalse(process.is_alive())

            with project_lifecycle_lock(project_root, operation="rebuild"):
                pass


class ProjectLifecycleDiagnosticCustodyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.lock = project_lifecycle_lock_path(self.root)
        self.owner = self.lock.with_name(self.lock.name + ".owner.json")
        self.owner.parent.mkdir(parents=True)

    def test_current_owned_diagnostics_report_and_clean_up(self):
        with project_lifecycle_lock(self.root, operation="rebuild"):
            current = locks._read_holder(self.lock)
            self.assertIsNotNone(current)
            self.assertEqual(current.operation, "rebuild")
            self.assertEqual(current.pid, os.getpid())
        self.assertFalse(self.owner.exists())

    def test_preexisting_regular_diagnostic_is_preserved_and_not_current(self):
        data = (
            json.dumps(
                {
                    "protocol": "literate-ai/lifecycle-owner@1",
                    "operation": "foreign",
                    "pid": os.getpid(),
                    "hostname": "fixture",
                    "started_at": 1,
                }
            ).encode()
            + b" "
        )
        self.owner.write_bytes(data)
        with project_lifecycle_lock(self.root, operation="rebuild"):
            self.assertEqual(self.owner.read_bytes(), data)
            self.assertIsNone(locks._read_holder(self.lock))
            with self.assertRaises(ProjectLifecycleLockError):
                with project_lifecycle_lock(self.root, operation="contender"):
                    self.fail("same-project exclusion was lost")
        self.assertEqual(self.owner.read_bytes(), data)

    @unittest.skipIf(os.name == "nt", "requires POSIX symlink creation")
    def test_preexisting_owner_symlink_never_changes_target_or_link(self):
        original = self.root / "original-source"
        data = b"original retained bytes\n"
        original.write_bytes(data)
        self.owner.symlink_to(original)
        with project_lifecycle_lock(self.root, operation="rebuild"):
            self.assertEqual(original.read_bytes(), data)
            self.assertTrue(self.owner.is_symlink())
            self.assertIsNone(locks._read_holder(self.lock))
        self.assertEqual(original.read_bytes(), data)
        self.assertTrue(self.owner.is_symlink())

    def test_preexisting_hardlink_never_changes_target_or_link(self):
        original = self.root / "original-source"
        data = b"original retained bytes\n"
        original.write_bytes(data)
        os.link(original, self.owner)
        with project_lifecycle_lock(self.root, operation="rebuild"):
            self.assertEqual(original.read_bytes(), data)
            self.assertEqual(self.owner.read_bytes(), data)
        self.assertEqual(self.owner.read_bytes(), data)
        self.assertEqual(original.stat().st_nlink, 2)

    def test_preexisting_directory_is_preserved(self):
        self.owner.mkdir()
        original = self.owner / "original-source"
        original.write_bytes(b"original")
        with project_lifecycle_lock(self.root, operation="rebuild"):
            self.assertIsNone(locks._read_holder(self.lock))
        self.assertEqual(original.read_bytes(), b"original")

    def test_changed_diagnostic_bytes_are_preserved_or_kernel_refuses_write(self):
        data = b"foreign concurrent bytes\n"
        changed = False
        with project_lifecycle_lock(self.root, operation="rebuild"):
            try:
                self.owner.write_bytes(data)
                changed = True
            except PermissionError:
                self.assertEqual(os.name, "nt")
            if changed:
                self.assertIsNone(locks._read_holder(self.lock))
        if changed:
            self.assertEqual(self.owner.read_bytes(), data)
        else:
            self.assertFalse(self.owner.exists())

    def test_replaced_diagnostic_is_preserved_or_kernel_refuses_rename(self):
        saved = self.owner.with_name("retained-owner.json")
        replaced = False
        with project_lifecycle_lock(self.root, operation="rebuild"):
            try:
                self.owner.rename(saved)
                replaced = True
            except PermissionError:
                self.assertEqual(os.name, "nt")
            if replaced:
                self.owner.write_bytes(b"foreign replacement")
        if replaced:
            self.assertEqual(self.owner.read_bytes(), b"foreign replacement")
            self.assertTrue(saved.is_file())
        else:
            self.assertFalse(self.owner.exists())
            self.assertFalse(saved.exists())

    def test_new_hardlink_is_preserved_or_kernel_refuses_link(self):
        alias = self.root / "foreign-alias"
        linked = False
        with project_lifecycle_lock(self.root, operation="rebuild"):
            try:
                os.link(self.owner, alias)
                linked = True
            except PermissionError:
                self.assertEqual(os.name, "nt")
        if linked:
            self.assertTrue(self.owner.is_file())
            self.assertTrue(alias.is_file())
            self.assertEqual(self.owner.stat().st_nlink, 2)
        else:
            self.assertFalse(self.owner.exists())
            self.assertFalse(alias.exists())

    @unittest.skipIf(os.name == "nt", "requires POSIX directory symlinks")
    def test_redirected_diagnostic_parent_preserves_foreign_namespace(self):
        foreign = self.root / "foreign-parent"
        foreign.mkdir()
        (foreign / self.owner.name).write_bytes(b"foreign bytes")
        retained = self.owner.parent.with_name(self.owner.parent.name + "-retained")
        with project_lifecycle_lock(self.root, operation="rebuild"):
            self.owner.parent.rename(retained)
            self.owner.parent.symlink_to(foreign, target_is_directory=True)
        self.assertEqual((foreign / self.owner.name).read_bytes(), b"foreign bytes")
        self.assertTrue(self.owner.parent.is_symlink())
        self.assertTrue((retained / self.owner.name).is_file())

    def test_callback_failure_releases_kernel_and_owned_diagnostics(self):
        def refuse():
            raise RuntimeError("callback failure")

        with self.assertRaisesRegex(RuntimeError, "callback failure"):
            with project_lifecycle_lock(
                self.root, operation="rebuild", on_locked=refuse
            ):
                self.fail("failed callback entered the body")
        self.assertFalse(self.owner.exists())
        with project_lifecycle_lock(self.root, operation="retry"):
            self.assertEqual(locks._read_holder(self.lock).operation, "retry")

    def test_body_failure_releases_kernel_and_owned_diagnostics(self):
        with self.assertRaisesRegex(RuntimeError, "body failure"):
            with project_lifecycle_lock(self.root, operation="rebuild"):
                raise RuntimeError("body failure")
        self.assertFalse(self.owner.exists())
        with project_lifecycle_lock(self.root, operation="retry"):
            self.assertEqual(locks._read_holder(self.lock).operation, "retry")

    def test_independent_projects_can_hold_locks_together(self):
        other = self.root / "other-project"
        other.mkdir()
        with project_lifecycle_lock(self.root, operation="first"):
            with project_lifecycle_lock(other, operation="second"):
                self.assertEqual(locks._read_holder(self.lock).operation, "first")
                self.assertEqual(
                    locks._read_holder(project_lifecycle_lock_path(other)).operation,
                    "second",
                )

    def test_oversized_or_inactive_diagnostics_are_not_read_as_current(self):
        self.owner.write_bytes(b"x" * (16 * 1024 + 2))
        self.assertIsNone(locks._read_holder(self.lock))
        with project_lifecycle_lock(self.root, operation="rebuild"):
            self.assertEqual(self.owner.stat().st_size, 16 * 1024 + 2)
        self.assertEqual(self.owner.stat().st_size, 16 * 1024 + 2)

    def test_nonobject_diagnostic_json_is_not_current(self):
        for value in ([], None, 17, "foreign"):
            with self.subTest(value=value):
                data = json.dumps(value).encode() + b" "
                self.owner.write_bytes(data)
                self.assertIsNone(locks._read_holder(self.lock))
                with project_lifecycle_lock(self.root, operation="rebuild"):
                    with self.assertRaises(ProjectLifecycleLockError):
                        with project_lifecycle_lock(self.root, operation="contender"):
                            self.fail("same-project exclusion was lost")
                self.assertEqual(self.owner.read_bytes(), data)

    def test_owner_descriptor_is_not_inherited_by_a_real_child(self):
        original = locks._OwnedDiagnostic.publish
        observed = []
        code = (
            "import os,sys\ntry:os.fstat(int(sys.argv[1]))\n"
            "except OSError:raise SystemExit(0)\nraise SystemExit(3)"
        )

        def publish(owner, content):
            original(owner, content)
            self.assertGreaterEqual(owner.descriptor, 0)
            observed.append(owner.descriptor)
            child = subprocess.run(
                [sys.executable, "-I", "-S", "-c", code, str(owner.descriptor)],
                close_fds=False,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(child.returncode, 0, child.stderr)

        with mock.patch.object(locks._OwnedDiagnostic, "publish", publish):
            with project_lifecycle_lock(self.root, operation="rebuild"):
                self.assertTrue(observed)
        self.assertFalse(self.owner.exists())


if __name__ == "__main__":
    unittest.main()
