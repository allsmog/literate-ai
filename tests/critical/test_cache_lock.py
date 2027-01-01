"""Regression coverage for `exclusive_cache_lock`'s swap detection on POSIX."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from literate_ai import _portable_lock as portable_locks
from literate_ai._cache_lock import CacheLockError, exclusive_cache_lock


class ExclusiveCacheLockPosixTests(unittest.TestCase):
    """Confirms the POSIX guard still catches a hard-link swap directly."""

    @unittest.skipIf(os.name == "nt", "hard links exercised via POSIX semantics")
    def test_hard_link_replacement_is_detected_as_unsafe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory).resolve() / "lock"
            other_path = Path(directory) / "other"
            lock_path.write_bytes(b"")
            other_path.write_bytes(b"")

            original_open = os.open

            def swap_after_open(path, flags, mode=0o777, *args, **kwargs):
                descriptor = original_open(path, flags, mode, *args, **kwargs)
                if Path(path) == lock_path:
                    lock_path.unlink()
                    os.link(other_path, lock_path)
                return descriptor

            with patch.object(os, "open", side_effect=swap_after_open):
                with self.assertRaises(CacheLockError):
                    with exclusive_cache_lock(lock_path):
                        self.fail("must not publish once the lock path is swapped")

    def test_live_creation_callback_distinguishes_new_and_reused_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "lock"
            observed = []
            for _ in range(2):
                with exclusive_cache_lock(
                    path,
                    _on_locked_creation=lambda _fd, created: observed.append(created),
                ):
                    if os.name != "nt":
                        self.assertEqual(path.read_bytes(), b"\0")
                self.assertEqual(path.read_bytes(), b"\0")
            self.assertEqual(observed, [True, False])

    def test_foreign_creation_winning_the_exclusive_open_is_not_attributed_to_us(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "lock"
            original = portable_locks._open_lock_with_retry
            observed = []
            raced = False

            def create_foreign(selected, flags, **kwargs):
                nonlocal raced
                if selected == path and flags & os.O_EXCL and not raced:
                    raced = True
                    path.write_bytes(b"\0")
                return original(selected, flags, **kwargs)

            with patch.object(
                portable_locks, "_open_lock_with_retry", side_effect=create_foreign
            ):
                with exclusive_cache_lock(
                    path,
                    _on_locked_creation=lambda _fd, created: observed.append(created),
                ):
                    pass
            self.assertEqual(observed, [False])
            self.assertEqual(path.read_bytes(), b"\0")

    def test_new_only_acquisition_preserves_existing_empty_foreign_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "lock"
            path.write_bytes(b"")
            before = path.stat()
            with (
                self.assertRaises(CacheLockError),
                exclusive_cache_lock(path, _require_new=True),
            ):
                self.fail("New-only acquisition cannot initialize an existing file")
            self.assertEqual(path.read_bytes(), b"")
            self.assertEqual(
                (path.stat().st_dev, path.stat().st_ino), (before.st_dev, before.st_ino)
            )

    def test_deletion_between_existing_open_attempts_requires_a_fresh_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "lock"
            path.write_bytes(b"\0")
            original = portable_locks._open_lock_with_retry
            observed = []
            removed = False

            def remove_foreign(selected, flags, **kwargs):
                nonlocal removed
                if selected == path and not flags & os.O_CREAT and not removed:
                    removed = True
                    path.unlink()
                return original(selected, flags, **kwargs)

            with patch.object(
                portable_locks, "_open_lock_with_retry", side_effect=remove_foreign
            ):
                with exclusive_cache_lock(
                    path,
                    _on_locked_creation=lambda _fd, created: observed.append(created),
                ):
                    pass
            self.assertEqual(observed, [True])
            self.assertEqual(path.read_bytes(), b"\0")


class CacheLockByteOffsetTests(unittest.TestCase):
    """Windows adapter shape controls; actual Windows qualification is separate."""

    def test_windows_adapter_locks_and_releases_the_selected_byte(self):
        with tempfile.TemporaryFile() as stream:
            stream.write(b"json ")
            stream.flush()
            descriptor = stream.fileno()
            calls = []

            def locking(fd, mode, count):
                calls.append((fd, mode, count, os.lseek(fd, 0, os.SEEK_CUR)))

            native = SimpleNamespace(LK_NBLCK=1, LK_UNLCK=2, locking=locking)
            selected_os = SimpleNamespace(
                name="nt", lseek=os.lseek, SEEK_SET=os.SEEK_SET
            )
            with patch.dict(sys.modules, {"msvcrt": native}):
                portable_locks.acquire_file_lock(
                    descriptor,
                    Path("fixture"),
                    timeout_seconds=0,
                    offset=4,
                    os_module=selected_os,
                )
                portable_locks.release_file_lock(
                    descriptor, offset=4, os_module=selected_os
                )
            self.assertEqual(calls, [(descriptor, 1, 1, 4), (descriptor, 2, 1, 4)])

    def test_windows_default_offset_stays_at_byte_zero(self):
        with tempfile.TemporaryFile() as stream:
            stream.write(b"json ")
            stream.flush()
            descriptor = stream.fileno()
            calls = []

            def locking(fd, mode, count):
                calls.append((mode, count, os.lseek(fd, 0, os.SEEK_CUR)))

            native = SimpleNamespace(LK_NBLCK=1, LK_UNLCK=2, locking=locking)
            selected_os = SimpleNamespace(
                name="nt", lseek=os.lseek, SEEK_SET=os.SEEK_SET
            )
            with patch.dict(sys.modules, {"msvcrt": native}):
                portable_locks.acquire_file_lock(
                    descriptor,
                    Path("fixture"),
                    timeout_seconds=0,
                    os_module=selected_os,
                )
                portable_locks.release_file_lock(descriptor, os_module=selected_os)
            self.assertEqual(calls, [(1, 1, 0), (2, 1, 0)])

    def test_invalid_byte_offsets_refuse_before_native_locking(self):
        for offset in (-1, True, 2**63, 1.5):
            with self.subTest(offset=offset):
                with self.assertRaises(ValueError):
                    portable_locks.acquire_file_lock(
                        -1, Path("fixture"), timeout_seconds=0, offset=offset
                    )
                with self.assertRaises(ValueError):
                    portable_locks.release_file_lock(-1, offset=offset)


if __name__ == "__main__":
    unittest.main()
