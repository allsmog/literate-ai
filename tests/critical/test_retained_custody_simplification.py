"""Positive efficiency and fail-closed custody tests for Slice 3 / #432."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai import _filesystem as filesystem
from literate_ai.adapters import exclusive_directory
from literate_ai.adapters import retained_cargo_runtime_files as runtime_files_module
from literate_ai.adapters import retained_native_file_custody as native_custody_module
from literate_ai.adapters import retained_native_files as native_files_module
from literate_ai.adapters import retained_package_tree as package_tree_module
from literate_ai.adapters import retained_source as retained_source_module
from literate_ai.adapters import streamed_file_custody as streamed_custody_module
from literate_ai.adapters.dependencies.types import HostDependencyObservation
from literate_ai.adapters.directory_artifacts import DirectoryExportFile
from literate_ai.adapters.retained_cargo_runtime_files import (
    capture_retained_cargo_runtime_files,
)
from literate_ai.adapters.retained_native_file_custody import (
    NativeFileClosure,
    NativeFileDigest,
    native_file_digest,
)
from literate_ai.adapters.retained_native_files import capture_retained_native_files
from literate_ai.adapters.retained_package_tree import (
    RetainedPackageTree,
    write_staged_package,
)
from literate_ai.adapters.retained_source import RetainedSourceInput
from literate_ai.adapters.streamed_file_custody import StreamedFileCustody
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.retained_cargo_native_custody import (
    RetainedCargoOutputBudget,
)
from literate_ai.projects import PinnedInputClosureError


def _sample_identity() -> ContentIdentity:
    return ContentIdentity.parse_uri("sha256:" + "a" * 64)


class RetainedPackageTreeCustodyTests(unittest.TestCase):
    def _make_files(self, count: int = 30) -> tuple[DirectoryExportFile, ...]:
        return tuple(
            DirectoryExportFile(
                path=f"src/mod_{index // 5}/sub/file_{index:02d}.rs",
                content=f"pub const VALUE_{index}: usize = {index};\n".encode(),
                mode=0o644,
            )
            for index in range(count)
        )

    def test_require_unchanged_avoids_per_file_ancestor_rewalk_and_rehash(self):
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary).resolve() / "stage"
            stage.mkdir()
            tree = write_staged_package(stage, self._make_files(30))

            safe_dir_calls = 0
            sha256_calls = 0
            orig_safe = package_tree_module.require_safe_directory
            orig_sha = hashlib.sha256

            def count_safe(*args, **kwargs):
                nonlocal safe_dir_calls
                safe_dir_calls += 1
                return orig_safe(*args, **kwargs)

            def count_sha(*args, **kwargs):
                nonlocal sha256_calls
                sha256_calls += 1
                return orig_sha(*args, **kwargs)

            with (
                patch.object(
                    package_tree_module,
                    "require_safe_directory",
                    side_effect=count_safe,
                ),
                patch.object(hashlib, "sha256", side_effect=count_sha),
            ):
                tree.require_unchanged()

            # Entry and exit checks on root, not 2*N per-file ancestor rewalks.
            self.assertEqual(safe_dir_calls, 2)
            self.assertEqual(sha256_calls, 0)

    def test_fail_closed_negative_controls_and_no_cross_operation_caching(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            stage = base / "parent" / "stage"
            stage.mkdir(parents=True)
            files = self._make_files(6)
            tree = write_staged_package(stage, files)
            tree.require_unchanged()

            target = stage / files[0].path
            original = target.read_bytes()

            # 1. Changed content refuses (post-process drift; no caching of prior pass).
            target.write_bytes(b"X" * len(original))
            with self.assertRaises(ValueError):
                tree.require_unchanged()

            # 2. Restored original content still refuses (inode/ctime/mtime drift).
            target.write_bytes(original)
            with self.assertRaises(ValueError):
                tree.require_unchanged()

        # 3. Mode drift refuses.
        if os.name != "nt":
            with tempfile.TemporaryDirectory() as temporary:
                stage = Path(temporary).resolve() / "stage"
                stage.mkdir()
                files = self._make_files(2)
                tree = write_staged_package(stage, files)
                tree.require_unchanged()
                os.chmod(stage / files[0].path, 0o755)
                with self.assertRaises(ValueError):
                    tree.require_unchanged()

        # 4. Unexpected extra file refuses.
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary).resolve() / "stage"
            stage.mkdir()
            tree = write_staged_package(stage, self._make_files(2))
            (stage / "src/mod_0/sub/foreign.rs").write_bytes(b"// foreign\n")
            with self.assertRaises(ValueError):
                tree.require_unchanged()

        # 5. Missing file refuses.
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary).resolve() / "stage"
            stage.mkdir()
            files = self._make_files(2)
            tree = write_staged_package(stage, files)
            (stage / files[1].path).unlink()
            with self.assertRaises((ValueError, FileNotFoundError)):
                tree.require_unchanged()

        # 6. Symlink replacement refuses.
        if os.name != "nt":
            with tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary).resolve()
                outside = base / "outside.rs"
                outside.write_bytes(b"pub const X: usize = 0;\n")
                stage = base / "stage"
                stage.mkdir()
                files = self._make_files(2)
                tree = write_staged_package(stage, files)
                victim = stage / files[0].path
                victim.unlink()
                victim.symlink_to(outside)
                with self.assertRaises(ValueError):
                    tree.require_unchanged()

        # 7. Subdirectory/namespace swap with identical contents refuses.
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            stage = base / "stage"
            stage.mkdir()
            files = self._make_files(2)
            tree = write_staged_package(stage, files)
            sub = stage / "src/mod_0/sub"
            backup = base / "sub_backup"
            shutil.copytree(sub, backup)
            shutil.rmtree(sub)
            backup.rename(sub)
            with self.assertRaises(ValueError):
                tree.require_unchanged()

        # 8. Relocated tree verifies destination and matches fresh capture.
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            stage = base / "stage"
            stage.mkdir()
            files = self._make_files(2)
            tree = write_staged_package(stage, files)
            dest = base / "published"
            stage.rename(dest)
            relocated = tree.relocated(dest)
            relocated.require_unchanged()
            fresh = RetainedPackageTree.capture(dest, files)
            self.assertEqual(fresh.directories, relocated.directories)
            self.assertEqual(fresh.nodes, relocated.nodes)

    def test_descriptor_exhaustion_refuses_and_closes_all_opened_fds(self):
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary).resolve() / "stage"
            stage.mkdir()
            tree = write_staged_package(stage, self._make_files(10))

            opened: set[int] = set()
            orig_open = os.open
            orig_close = os.close
            dir_fd_calls = 0

            def failing_open(*args, **kwargs):
                nonlocal dir_fd_calls
                if (
                    kwargs.get("dir_fd") is not None
                    and isinstance(args[0], str)
                    and args[0].endswith(".rs")
                ):
                    dir_fd_calls += 1
                    if dir_fd_calls == 3:
                        raise OSError(errno.EMFILE, "Too many open files")
                fd = orig_open(*args, **kwargs)
                opened.add(fd)
                return fd

            def tracked_close(fd):
                opened.discard(fd)
                return orig_close(fd)

            with (
                patch.object(os, "open", side_effect=failing_open),
                patch.object(os, "close", side_effect=tracked_close),
            ):
                with self.assertRaises(OSError) as raised:
                    tree.require_unchanged()

            self.assertEqual(raised.exception.errno, errno.EMFILE)
            self.assertEqual(opened, set())


class RetainedSourceInputCustodyTests(unittest.TestCase):
    def _populate(self, root: Path, count: int = 30) -> list[Path]:
        created = []
        for index in range(count):
            path = root / f"pkg_{index // 5}" / "nested" / f"mod_{index:02d}.py"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"VALUE = {index}\n".encode())
            created.append(path)
        return created

    def test_capture_reads_tree_once_with_entry_and_exit_root_safety(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "source"
            self._populate(root, 30)

            safe_dir_calls = 0
            orig_safe = retained_source_module.require_safe_directory

            def count_safe(*args, **kwargs):
                nonlocal safe_dir_calls
                safe_dir_calls += 1
                return orig_safe(*args, **kwargs)

            with patch.object(
                retained_source_module, "require_safe_directory", side_effect=count_safe
            ):
                captured = RetainedSourceInput.capture(
                    root,
                    component_lock_identity=_sample_identity(),
                    project_authority_identity=_sample_identity(),
                    target="host",
                )

            # Single-pass capture: entry + exit root safety (no double _read).
            self.assertEqual(safe_dir_calls, 2)
            self.assertEqual(len(captured.files), 30)
            captured.require_unchanged()

    def test_fail_closed_controls_and_descriptor_exhaustion(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            root = base / "source"
            paths = self._populate(root, 4)
            captured = RetainedSourceInput.capture(
                root,
                component_lock_identity=_sample_identity(),
                project_authority_identity=_sample_identity(),
                target="host",
            )
            captured.require_unchanged()

            # 1. Post-process content drift refuses (no caching of prior pass).
            paths[0].write_bytes(b"VALUE = 999\n")
            with self.assertRaises(ValueError):
                captured.require_unchanged()

        # 2. Extra foreign file refuses.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "source"
            self._populate(root, 2)
            captured = RetainedSourceInput.capture(
                root,
                component_lock_identity=_sample_identity(),
                project_authority_identity=_sample_identity(),
                target="host",
            )
            (root / "pkg_0/nested/extra.py").write_bytes(b"EXTRA = 1\n")
            with self.assertRaises(ValueError):
                captured.require_unchanged()

        # 3. Missing file refuses.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "source"
            paths = self._populate(root, 2)
            captured = RetainedSourceInput.capture(
                root,
                component_lock_identity=_sample_identity(),
                project_authority_identity=_sample_identity(),
                target="host",
            )
            paths[1].unlink()
            with self.assertRaises(ValueError):
                captured.require_unchanged()

        # 4. Symlink replacement refuses.
        if os.name != "nt":
            with tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary).resolve()
                outside = base / "outside.py"
                outside.write_bytes(b"VALUE = 0\n")
                root = base / "source"
                paths = self._populate(root, 2)
                captured = RetainedSourceInput.capture(
                    root,
                    component_lock_identity=_sample_identity(),
                    project_authority_identity=_sample_identity(),
                    target="host",
                )
                paths[0].unlink()
                paths[0].symlink_to(outside)
                with self.assertRaises(ValueError):
                    captured.require_unchanged()

        # 5. Mid-read directory swap with identical files refuses.
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            root = base / "source"
            self._populate(root, 2)
            captured = RetainedSourceInput.capture(
                root,
                component_lock_identity=_sample_identity(),
                project_authority_identity=_sample_identity(),
                target="host",
            )
            nested = root / "pkg_0/nested"
            swapped = False
            orig_open = os.open

            def swap_mid_read(*args, **kwargs):
                nonlocal swapped
                fd = orig_open(*args, **kwargs)
                if not swapped and isinstance(args[0], str) and args[0] == "mod_00.py":
                    swapped = True
                    clone = base / "clone"
                    shutil.copytree(nested, clone)
                    shutil.rmtree(nested)
                    clone.rename(nested)
                return fd

            if os.name == "posix":
                with patch.object(os, "open", side_effect=swap_mid_read):
                    with self.assertRaises(ValueError):
                        captured.require_unchanged()
                self.assertTrue(swapped)

        # 6. Descriptor exhaustion refuses and closes every opened descriptor.
        if os.name == "posix":
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve() / "source"
                self._populate(root, 6)
                captured = RetainedSourceInput.capture(
                    root,
                    component_lock_identity=_sample_identity(),
                    project_authority_identity=_sample_identity(),
                    target="host",
                )
                opened: set[int] = set()
                orig_open = os.open
                orig_close = os.close
                calls = 0

                def fail_emfile(*args, **kwargs):
                    nonlocal calls
                    if (
                        kwargs.get("dir_fd") is not None
                        and isinstance(args[0], str)
                        and args[0].endswith(".py")
                    ):
                        calls += 1
                        if calls == 3:
                            raise OSError(errno.EMFILE, "Too many open files")
                    fd = orig_open(*args, **kwargs)
                    opened.add(fd)
                    return fd

                def track_close(fd):
                    opened.discard(fd)
                    return orig_close(fd)

                with (
                    patch.object(os, "open", side_effect=fail_emfile),
                    patch.object(os, "close", side_effect=track_close),
                ):
                    with self.assertRaises(OSError) as raised:
                        captured.require_unchanged()

                self.assertEqual(raised.exception.errno, errno.EMFILE)
                # Every opened FD (including C-closed os.fdopen FDs) must be closed.
                for fd in tuple(opened):
                    with self.assertRaises(OSError) as stat_error:
                        os.fstat(fd)
                    self.assertEqual(stat_error.exception.errno, errno.EBADF)


class StreamedAndNativeCustodyTests(unittest.TestCase):
    def test_native_file_closure_deduplicates_parent_safety_checks_and_keeps_recheck(
        self,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            dir_a = root / "a"
            dir_b = root / "b"
            dir_a.mkdir()
            dir_b.mkdir()
            entries = []
            for directory in (dir_a, dir_b):
                for index in range(10):
                    path = directory / f"lib{index}.so"
                    path.write_bytes(b"ELF" + bytes([index]) * 64)
                    digest, size = native_file_digest(path, 16 * 1024**2)
                    entries.append(
                        NativeFileDigest(
                            path, (f"{directory.name}/lib{index}.so",), digest, size
                        )
                    )
            closure = NativeFileClosure(tuple(entries))

            safe_dir_calls = 0
            orig_safe = native_custody_module.require_safe_directory

            def count_safe(*args, **kwargs):
                nonlocal safe_dir_calls
                safe_dir_calls += 1
                return orig_safe(*args, **kwargs)

            with patch.object(
                native_custody_module, "require_safe_directory", side_effect=count_safe
            ):
                closure.require_unchanged()

            # 2 unique parents x (entry + exit) = 4, NOT 2 * 20 = 40.
            self.assertEqual(safe_dir_calls, 4)

            # Mutating one file refuses immediately (post-process drift).
            target = dir_a / "lib0.so"
            target.write_bytes(b"MUT" + bytes([0]) * 64)
            with self.assertRaises(ValueError):
                closure.require_unchanged()

    def test_streamed_file_custody_deduplicates_ancestors_and_refuses_ancestor_swap(
        self,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            parent = base / "parent"
            child = parent / "child"
            child.mkdir(parents=True)
            budget = RetainedCargoOutputBudget(16 * 1024**2, 64 * 1024**2)
            custody = StreamedFileCustody(maximum_files=64, budget=budget)
            for index in range(12):
                path = child / f"obj_{index}.bin"
                path.write_bytes(f"payload-{index}".encode() * 16)
                custody.pin(path, boundary=parent, label=f"obj_{index}.bin")

            dir_node_calls = 0
            orig_dnode = streamed_custody_module.directory_node

            def count_dnode(*args, **kwargs):
                nonlocal dir_node_calls
                dir_node_calls += 1
                return orig_dnode(*args, **kwargs)

            with patch.object(
                streamed_custody_module, "directory_node", side_effect=count_dnode
            ):
                custody.require_unchanged()

            unique_ancestors = len(tuple((child / "obj_0.bin").parents))
            # Entry + exit over unique ancestor set (2 * depth), not 2 * 12 * depth.
            self.assertEqual(dir_node_calls, 2 * unique_ancestors)

            # Mode drift refuses.
            if os.name != "nt":
                os.chmod(child / "obj_0.bin", 0o755)
                with self.assertRaises(ValueError):
                    custody.require_unchanged()
                os.chmod(child / "obj_0.bin", 0o644)

            # Parent/namespace replacement with identical contents still refuses!
            clone = base / "parent_clone"
            shutil.copytree(parent, clone)
            shutil.rmtree(parent)
            clone.rename(parent)
            with self.assertRaises(ValueError):
                custody.require_unchanged()

    def test_runtime_files_runs_closure_once_and_preserves_error_precedence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            for index in range(6):
                (root / f"lib{index}.so").write_bytes(b"ELF" + bytes([index]) * 128)
            budget = RetainedCargoOutputBudget(16 * 1024**2, 64 * 1024**2)
            streamed = capture_retained_cargo_runtime_files((root,), custody=budget)

            closure_calls = 0
            orig_require = streamed.closure.require_unchanged

            def count_closure():
                nonlocal closure_calls
                closure_calls += 1
                return orig_require()

            with patch.object(
                streamed.closure, "require_unchanged", side_effect=count_closure
            ):
                streamed.require_unchanged()
            self.assertEqual(closure_calls, 1)

            # Extra foreign file refuses.
            (root / "foreign.so").write_bytes(b"bad")
            with self.assertRaises(ValueError):
                streamed.require_unchanged()

            # Legacy PinnedInputClosure path preserves PinnedInputClosureError.
            (root / "foreign.so").unlink()
            pinned = capture_retained_cargo_runtime_files((root,))
            (root / "lib0.so").write_bytes(b"CHANGED" + bytes([0]) * 124)
            with self.assertRaises(PinnedInputClosureError):
                pinned.require_unchanged()

    def test_retained_native_files_runs_closure_once_and_refuses_mutation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            components = []
            for index in range(8):
                path = root / f"dep{index}.so"
                payload = b"ELF" + bytes([index]) * 128
                path.write_bytes(payload)
                components.append(
                    {
                        "bom-ref": f"dep-{index}",
                        "properties": [
                            {"name": "literate-ai:elf-path", "value": str(path)}
                        ],
                        "hashes": [
                            {
                                "alg": "SHA-256",
                                "content": hashlib.sha256(payload).hexdigest(),
                            }
                        ],
                    }
                )
            observation = HostDependencyObservation(
                components=tuple(components), edges=()
            )
            captured = capture_retained_native_files(observation)

            closure_calls = 0
            orig_require = NativeFileClosure.require_unchanged

            def count_closure(self_closure):
                nonlocal closure_calls
                closure_calls += 1
                return orig_require(self_closure)

            with patch.object(
                NativeFileClosure,
                "require_unchanged",
                autospec=True,
                side_effect=count_closure,
            ):
                captured.require_unchanged()
            self.assertEqual(closure_calls, 1)

            # Direct content rewrite refuses (post-process drift).
            (root / "dep0.so").write_bytes(b"BAD" + bytes([0]) * 128)
            with self.assertRaises(ValueError):
                captured.require_unchanged()

            # Mode drift refuses on RetainedNativeFiles.
            if os.name != "nt":
                (root / "dep0.so").write_bytes(b"ELF" + bytes([0]) * 128)
                fresh_mode = capture_retained_native_files(observation)
                fresh_mode.require_unchanged()
                os.chmod(root / "dep0.so", 0o755)
                with self.assertRaises(ValueError):
                    fresh_mode.require_unchanged()
                os.chmod(root / "dep0.so", 0o644)

            # Descriptor exhaustion during native closure refuses without leaking FDs.
            if os.name == "posix":
                fresh = capture_retained_native_files(observation)
                opened: set[int] = set()
                orig_open = os.open
                orig_close = os.close
                calls = 0

                def fail_emfile(*args, **kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == 3:
                        raise OSError(errno.EMFILE, "Too many open files")
                    fd = orig_open(*args, **kwargs)
                    opened.add(fd)
                    return fd

                def track_close(fd):
                    opened.discard(fd)
                    return orig_close(fd)

                with (
                    patch.object(os, "open", side_effect=fail_emfile),
                    patch.object(os, "close", side_effect=track_close),
                ):
                    with self.assertRaises((OSError, ValueError)):
                        fresh.require_unchanged()
                self.assertEqual(opened, set())

            # Ensure shared helpers remain intact.
            self.assertTrue(callable(filesystem.require_safe_directory))
            self.assertTrue(callable(exclusive_directory.directory_node))
            self.assertTrue(callable(runtime_files_module._directory_state))
            self.assertTrue(callable(native_files_module.capture_retained_native_files))


if __name__ == "__main__":
    unittest.main()
