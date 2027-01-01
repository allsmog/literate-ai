"""Unit tests for stdlib atomic file-replacement primitives in `_filesystem`."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from literate_ai import _filesystem
from literate_ai._filesystem import (
    UnsafeFilesystemPathError,
    atomic_write_bytes,
    replace_file_atomically,
)


class _WindowsPermissionError(PermissionError):
    def __init__(self, winerror: int | None, message: str = "Access is denied") -> None:
        super().__init__(13, message)
        self.winerror = winerror


class AtomicFilesystemIoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_replace_file_atomically_retries_windows_permission_errors(self) -> None:
        source = self.root / ".candidate.tmp"
        target = self.root / "target.json"
        source.write_bytes(b'{"v":2}\n')
        target.write_bytes(b'{"v":1}\n')
        attempts = 0
        real_replace = os.replace

        def flaky_replace(src: Path, dst: Path) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise _WindowsPermissionError(5)
            if attempts == 2:
                raise _WindowsPermissionError(32, "Sharing violation")
            if attempts == 3:
                raise _WindowsPermissionError(None)
            real_replace(src, dst)

        with (
            mock.patch.object(os, "replace", side_effect=flaky_replace),
            mock.patch.object(_filesystem.time, "sleep") as sleep_mock,
        ):
            replace_file_atomically(source, target, _platform_name="nt")

        self.assertEqual(attempts, 4)
        self.assertEqual(sleep_mock.call_count, 3)
        self.assertEqual(target.read_bytes(), b'{"v":2}\n')
        self.assertFalse(source.exists())

    def test_replace_file_atomically_does_not_retry_unrelated_winerror(self) -> None:
        source = self.root / ".candidate.tmp"
        target = self.root / "target.json"
        source.write_bytes(b"new")

        with (
            mock.patch.object(
                os,
                "replace",
                side_effect=_WindowsPermissionError(19, "Write protected"),
            ),
            mock.patch.object(_filesystem.time, "sleep") as sleep_mock,
            self.assertRaises(PermissionError),
        ):
            replace_file_atomically(source, target, _platform_name="nt")

        sleep_mock.assert_not_called()

    def test_atomic_write_bytes_cleans_up_temp_file_on_keyboard_interrupt(self) -> None:
        target = self.root / "state.json"
        target.write_bytes(b"original")

        with (
            mock.patch.object(
                _filesystem,
                "replace_file_atomically",
                side_effect=KeyboardInterrupt("simulated interrupt"),
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            atomic_write_bytes(target, b"updated", prefix=".interrupted-")

        self.assertEqual(target.read_bytes(), b"original")
        remaining = [entry.name for entry in self.root.iterdir()]
        self.assertEqual(remaining, ["state.json"])

    def test_atomic_write_bytes_refuses_symlink_target_by_default(self) -> None:
        victim = self.root / "victim.txt"
        victim.write_bytes(b"untouched")
        link = self.root / "link.txt"
        try:
            link.symlink_to(victim)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable on this platform")

        with self.assertRaises(UnsafeFilesystemPathError):
            atomic_write_bytes(link, b"overwritten")

        self.assertEqual(victim.read_bytes(), b"untouched")
        self.assertTrue(link.is_symlink())

    @unittest.skipIf(os.name == "nt", "POSIX permission bits only")
    def test_atomic_write_bytes_applies_mode_and_preserves_existing_mode(self) -> None:
        target = self.root / "secret.json"
        atomic_write_bytes(target, b"first", mode=0o600)
        self.assertEqual(stat.S_IMODE(target.lstat().st_mode), 0o600)

        atomic_write_bytes(target, b"second", preserve_mode=True)
        self.assertEqual(stat.S_IMODE(target.lstat().st_mode), 0o600)
        self.assertEqual(target.read_bytes(), b"second")

        fresh = self.root / "fresh.json"
        atomic_write_bytes(fresh, b"default-mode", preserve_mode=True)
        self.assertEqual(stat.S_IMODE(fresh.lstat().st_mode), 0o644)

    def test_atomic_write_bytes_exclusive_creates_once_and_refuses_overwrite(
        self,
    ) -> None:
        target = self.root / "immutable.json"
        atomic_write_bytes(target, b"first", exclusive=True, fsync_parent=True)
        self.assertEqual(target.read_bytes(), b"first")

        with self.assertRaises(FileExistsError):
            atomic_write_bytes(target, b"second", exclusive=True)

        self.assertEqual(target.read_bytes(), b"first")
        self.assertEqual(
            [entry.name for entry in self.root.iterdir()], ["immutable.json"]
        )


if __name__ == "__main__":
    unittest.main()
