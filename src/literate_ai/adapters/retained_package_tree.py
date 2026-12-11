"""Exact package-tree custody after bounded directory-archive verification."""

from __future__ import annotations

import os
import stat
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from literate_ai._filesystem import require_safe_directory, stat_is_link_or_reparse
from literate_ai.adapters.directory_artifacts import DirectoryExportFile
from literate_ai.adapters.exclusive_directory import directory_node
from literate_ai.adapters.retained_bundle_delivery import _metadata, _opening_metadata
from literate_ai.contracts.paths import canonical_relative_posix_paths


def _signature(node):
    return (
        node.st_dev,
        node.st_ino,
        node.st_mode,
        node.st_size,
        node.st_mtime_ns,
        node.st_ctime_ns,
        node.st_nlink,
    )


def _open_anchored_directory(root: Path, stack: ExitStack) -> int:
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(root.anchor, directory_flags)
    stack.callback(os.close, parent)
    for part in root.parts[1:]:
        parent = os.open(part, directory_flags, dir_fd=parent)
        stack.callback(os.close, parent)
    return parent


def _verify_file_bytes(
    path: Path,
    before: os.stat_result,
    expected_content: bytes,
    *,
    dir_fd: int | None = None,
) -> None:
    expected_size = len(expected_content)
    if before.st_size != expected_size:
        raise ValueError("retained.package.bytes-changed")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    descriptor = (
        os.open(path.name, flags, dir_fd=dir_fd)
        if dir_fd is not None
        else os.open(path, flags)
    )
    try:
        opened = os.fstat(descriptor)
        if _opening_metadata(opened) != _opening_metadata(before):
            raise ValueError("retained.package.file-changed")
        chunks = []
        remaining = expected_size
        while remaining:
            chunk = os.read(descriptor, min(64 * 1024, remaining))
            if not chunk:
                raise ValueError("retained.package.bytes-changed")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise ValueError("retained.package.bytes-changed")
        if _metadata(os.fstat(descriptor)) != _metadata(opened):
            raise ValueError("retained.package.file-changed")
    finally:
        os.close(descriptor)
    if b"".join(chunks) != expected_content:
        raise ValueError("retained.package.bytes-changed")
    if _signature(path.lstat()) != _signature(before):
        raise ValueError("retained.package.file-changed")


@dataclass(frozen=True, slots=True)
class RetainedPackageTree:
    root: Path
    files: tuple[DirectoryExportFile, ...]
    directories: tuple[tuple[str, tuple[int, int, int]], ...]
    nodes: tuple[tuple[str, tuple[int, ...]], ...]

    @classmethod
    def capture(cls, root: Path, files: tuple[DirectoryExportFile, ...]):
        directories, nodes = cls._observe(root, files)
        return cls(root, files, directories, nodes)

    @staticmethod
    def _observe(root, files):
        root = Path(root).absolute()
        if ".." in root.parts:
            raise ValueError("retained.package.file-unsafe")
        require_safe_directory(root)
        wanted_directories = {"."}
        expected = {item.path: item for item in files}
        if len(expected) != len(files) or not files:
            raise ValueError("retained.package.files-invalid")
        for item in files:
            wanted_directories.update(str(p) for p in PurePosixPath(item.path).parents)
        actual_directories, actual_files = set(), set()
        nodes, directories = [], []
        root_node = directory_node(root)

        def scan_directory(current: Path, relative_dir: str, dir_fd: int | None):
            if relative_dir not in wanted_directories:
                raise ValueError("retained.package.unbound-directory")
            actual_directories.add(relative_dir)
            current_node = directory_node(current)
            if dir_fd is not None:
                opened_dir = os.fstat(dir_fd)
                if (opened_dir.st_dev, opened_dir.st_ino) != current_node[:2]:
                    raise ValueError("retained.package.file-unsafe")
            directories.append((relative_dir, current_node))
            subdirs: list[tuple[Path, str, str]] = []
            with os.scandir(current) as entries:
                for entry in entries:
                    path = current / entry.name
                    relative = (
                        entry.name
                        if relative_dir == "."
                        else f"{relative_dir}/{entry.name}"
                    )
                    # DirEntry.stat omits device/inode/link counts on Windows.
                    before = path.lstat()
                    if stat_is_link_or_reparse(before):
                        raise ValueError("retained.package.file-unsafe")
                    if stat.S_ISDIR(before.st_mode):
                        if relative not in wanted_directories:
                            raise ValueError("retained.package.unbound-directory")
                        subdirs.append((path, relative, entry.name))
                        continue
                    if relative not in expected or relative in actual_files:
                        raise ValueError("retained.package.unbound-file")
                    actual_files.add(relative)
                    item = expected[relative]
                    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                        raise ValueError("retained.package.file-unsafe")
                    # Windows has no POSIX executable mode. Capture its physical mode
                    # and retain intended modes in the immutable archive records.
                    if os.name != "nt" and stat.S_IMODE(before.st_mode) != item.mode:
                        raise ValueError("retained.package.mode-changed")
                    _verify_file_bytes(path, before, item.content, dir_fd=dir_fd)
                    nodes.append((relative, _signature(before)))
            for child_path, child_relative, child_name in subdirs:
                if dir_fd is not None:
                    child_fd = os.open(
                        child_name,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                        dir_fd=dir_fd,
                    )
                    try:
                        scan_directory(child_path, child_relative, child_fd)
                    finally:
                        os.close(child_fd)
                else:
                    scan_directory(child_path, child_relative, None)
            if directory_node(current) != current_node:
                raise ValueError("retained.package.file-changed")

        if os.name == "posix":
            with ExitStack() as stack:
                root_fd = _open_anchored_directory(root, stack)
                scan_directory(root, ".", root_fd)
        else:
            scan_directory(root, ".", None)
        require_safe_directory(root)
        if directory_node(root) != root_node:
            raise ValueError("retained.package.file-changed")
        if actual_files != set(expected) or actual_directories != wanted_directories:
            raise ValueError("retained.package.tree-incomplete")
        return tuple(sorted(directories)), tuple(sorted(nodes))

    def require_unchanged(self):
        directories, nodes = self._observe(self.root, self.files)
        if directories != self.directories or nodes != self.nodes:
            raise ValueError("retained.package.custody-changed")

    def relocated(self, root: Path):
        result = replace(self, root=root)
        result.require_unchanged()
        return result


def write_staged_package(root: Path, files: tuple[DirectoryExportFile, ...]):
    """Populate an owned empty private stage; never merge into a preexisting tree."""
    if (
        not isinstance(files, tuple)
        or not files
        or any(not isinstance(item, DirectoryExportFile) for item in files)
    ):
        raise ValueError("retained.package.files-invalid")
    canonical_relative_posix_paths((item.path for item in files), label="package files")
    owned = directory_node(root)
    if any(root.iterdir()):
        raise ValueError("retained.package.stage-not-empty")
    verified_parents = {root: owned}
    for item in files:
        path = root / item.path
        parent = path.parent
        # Only canonical archive paths reach here, through read_directory_export.
        if parent not in verified_parents:
            parent.mkdir(parents=True, exist_ok=True)
            require_safe_directory(parent)
            verified_parents[parent] = directory_node(parent)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        descriptor = os.open(path, flags, item.mode)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(item.content)
            stream.flush()
            if os.name != "nt":
                os.fchmod(stream.fileno(), item.mode)
            os.fsync(stream.fileno())
    if any(directory_node(parent) != node for parent, node in verified_parents.items()):
        raise ValueError("retained.package.stage-changed")
    return RetainedPackageTree.capture(root, files)
