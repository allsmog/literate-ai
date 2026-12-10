"""Native source-entry moves under caller-owned reservations and recovery.

Unlike metadata-file publication, retained files may have complete hardlink
groups. Symlinks are moved as raw links, never followed. A directory's root node
is pinned here; its caller must verify the complete subtree and alias graph
before/after each effect and retain durable recovery intent before calling.
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import unicodedata
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.paths import canonical_relative_posix_path

from .exclusive_directory import _native_rename
from .exclusive_file import file_observation_stamp
from .retained_project_inputs import _directory_access, _root

_MAXIMUM_SOURCE_BYTES = 2 * 1024**3
_MAXIMUM_PARENT_ENTRIES = 128000


@dataclass(frozen=True, slots=True)
class ExclusiveSourceEntryMove:
    source: Path
    destination: Path
    before: tuple[int, ...]
    after: tuple[int, ...]


def _names(parent, name, *, absent):
    alias = unicodedata.normalize("NFC", name.casefold())
    found = False
    with os.scandir(parent) as entries:
        for count, entry in enumerate(entries):
            if count >= _MAXIMUM_PARENT_ENTRIES:
                raise ValueError("Source entry parent exceeds its bound")
            if unicodedata.normalize("NFC", entry.name.casefold()) == alias:
                if entry.name != name:
                    raise ValueError("Source entry has a portable alias")
                found = True
    if found and absent:
        raise FileExistsError(errno.EEXIST, "Source entry destination exists")
    if not found and not absent:
        raise ValueError("Source entry disappeared")


def _parent(descriptor, expected):
    node = os.fstat(descriptor)
    if (node.st_dev, node.st_ino, node.st_mode) != expected:
        raise ValueError("Source entry parent changed")


def _verify(parent, name, descriptor, expected, identity, maximum):
    named = file_observation_stamp(os.stat(name, dir_fd=parent, follow_symlinks=False))
    if named != expected:
        raise ValueError("Source entry node changed")
    if descriptor is not None and file_observation_stamp(os.fstat(descriptor)) != named:
        raise ValueError("Source entry descriptor changed")
    if stat.S_ISREG(named[2]):
        if not 0 <= named[3] <= maximum:
            raise ValueError("Source entry exceeds its byte bound")
        digest, size = hashlib.sha256(), 0
        os.lseek(descriptor, 0, os.SEEK_SET)
        while True:
            chunk = os.read(descriptor, min(65536, maximum + 1 - size))
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
            if size > maximum:
                raise ValueError("Source entry exceeds its byte bound")
        if size != named[3] or "sha256:" + digest.hexdigest() != identity:
            raise ValueError("Source entry bytes changed")
    elif stat.S_ISLNK(named[2]):
        raw = os.readlink(os.fsencode(name), dir_fd=parent)
        if (
            len(raw) != named[3]
            or len(raw) > min(maximum, 4096)
            or "sha256:" + hashlib.sha256(raw).hexdigest() != identity
        ):
            raise ValueError("Source entry link text changed")
    elif not stat.S_ISDIR(named[2]):
        raise ValueError("Unsupported source entry node")
    if (
        file_observation_stamp(os.stat(name, dir_fd=parent, follow_symlinks=False))
        != named
    ):
        raise ValueError("Source entry changed during observation")
    if descriptor is not None and file_observation_stamp(os.fstat(descriptor)) != named:
        raise ValueError("Source entry descriptor changed during observation")


def move_source_entry_exclusive(
    source: Path,
    destination: Path,
    *,
    expected_source: tuple[int, ...],
    expected_source_parent: tuple[int, int, int],
    expected_destination_parent: tuple[int, int, int],
    expected_identity: str | None = None,
    maximum_bytes: int = _MAXIMUM_SOURCE_BYTES,
) -> ExclusiveSourceEntryMove:
    """Move one exact source node without replacement, copy or cleanup fallback.

    No complete-tree custody, authorization or recovery capability is minted by
    this result. Any late failure preserves both current pathnames for the owner.
    """

    if os.name == "nt":
        raise OSError(errno.ENOTSUP, "Native source entry move requires POSIX")
    source, destination = Path(source), Path(destination)
    if (
        not source.is_absolute()
        or not destination.is_absolute()
        or ".." in source.parts
        or ".." in destination.parts
        or source == destination
        or source.is_relative_to(destination)
        or destination.is_relative_to(source)
    ):
        raise ValueError("Source entry coordinates overlap or are not direct")
    for path in (source, destination):
        canonical_relative_posix_path(path.name, label="source entry name")
    if (
        not isinstance(expected_source, tuple)
        or len(expected_source) != 9
        or any(type(item) is not int or item < 0 for item in expected_source)
        or type(maximum_bytes) is not int
        or not 0 <= maximum_bytes <= _MAXIMUM_SOURCE_BYTES
    ):
        raise ValueError("Exact bounded source entry observation required")
    directory = stat.S_ISDIR(expected_source[2])
    if directory:
        if expected_identity is not None:
            raise ValueError("A directory node is not a file-byte identity")
    elif stat.S_ISREG(expected_source[2]) or stat.S_ISLNK(expected_source[2]):
        if not isinstance(expected_identity, str) or expected_source[6] < 1:
            raise ValueError("Exact source entry byte identity required")
        ContentIdentity.parse_uri(expected_identity)
    else:
        raise ValueError("Unsupported source entry node")
    source_parent, destination_parent = _root(source.parent), _root(destination.parent)
    with ExitStack() as stack:
        before_access = stack.enter_context(_directory_access(source_parent))
        after_access = stack.enter_context(_directory_access(destination_parent))
        before_parent, after_parent = (
            before_access.directory(())[0],
            after_access.directory(())[0],
        )
        _parent(before_parent, expected_source_parent)
        _parent(after_parent, expected_destination_parent)
        if (
            os.fstat(before_parent).st_dev != expected_source[0]
            or os.fstat(after_parent).st_dev != expected_source[0]
        ):
            raise OSError(errno.EXDEV, "Source entry move requires one filesystem")
        _names(before_parent, source.name, absent=False)
        _names(after_parent, destination.name, absent=True)
        descriptor = None
        if not stat.S_ISLNK(expected_source[2]):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            if directory:
                flags |= os.O_DIRECTORY
            descriptor = os.open(source.name, flags, dir_fd=before_parent)
            stack.callback(os.close, descriptor)
        _verify(
            before_parent,
            source.name,
            descriptor,
            expected_source,
            expected_identity,
            maximum_bytes,
        )
        before_access.directory(())
        after_access.directory(())
        _native_rename(
            before_parent,
            os.fsencode(source.name),
            os.fsencode(destination.name),
            after_parent,
        )
        os.fsync(before_parent)
        os.fsync(after_parent)
        _parent(before_parent, expected_source_parent)
        _parent(after_parent, expected_destination_parent)
        before_access.directory(())
        after_access.directory(())
        after = file_observation_stamp(
            os.stat(destination.name, dir_fd=after_parent, follow_symlinks=False)
        )
        if after != expected_source:
            raise ValueError("Moved source entry custody differs")
        _verify(
            after_parent,
            destination.name,
            descriptor,
            after,
            expected_identity,
            maximum_bytes,
        )
        _names(before_parent, source.name, absent=True)
        _names(after_parent, destination.name, absent=False)
        _verify(
            after_parent,
            destination.name,
            descriptor,
            after,
            expected_identity,
            maximum_bytes,
        )
        before_access.require_current()
        after_access.require_current()
        return ExclusiveSourceEntryMove(source, destination, expected_source, after)
