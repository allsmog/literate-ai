"""Bounded cooperative publication of a staged, singly owned metadata file.

The caller owns live reservations, durable pre-effect records and authorization.
This primitive never replaces a destination, deletes either path on failure or
grants admission. A failure after rename requires inspection by that caller.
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

from .exclusive_directory import _native_rename, directory_node
from .retained_project_inputs import _directory_access, _root


def file_observation_stamp(metadata: os.stat_result) -> tuple[int, ...]:
    """Physical custody only; content must be checked with its expected hash.

    The two legacy time slots are reserved zeros. Filesystem timestamps are
    neither reliable change detectors nor part of content identity.
    """

    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        0 if stat.S_ISDIR(metadata.st_mode) else metadata.st_size,
        0,
        0,
        metadata.st_nlink,
        metadata.st_uid,
        metadata.st_gid,
    )


@dataclass(frozen=True, slots=True)
class ExclusiveFilePublication:
    source: Path
    destination: Path
    identity: str
    before: tuple[int, ...]
    after: tuple[int, ...]


def _names(parent, name, *, absent):
    key = unicodedata.normalize("NFC", name.casefold())
    found = False
    with os.scandir(parent) as entries:
        for count, entry in enumerate(entries):
            if count >= 16384:
                raise ValueError("File publication parent exceeds its entry bound")
            if unicodedata.normalize("NFC", entry.name.casefold()) != key:
                continue
            if entry.name != name:
                raise ValueError("File publication has a portable path alias")
            found = True
    if found and absent:
        raise FileExistsError(errno.EEXIST, "File publication destination exists")
    if not found and not absent:
        raise ValueError("File publication member disappeared")


def _verify_file(parent, name, descriptor, expected, identity, maximum_bytes):
    before = file_observation_stamp(os.fstat(descriptor))
    named = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if (
        before != expected
        or file_observation_stamp(named) != expected
        or not stat.S_ISREG(named.st_mode)
        or named.st_nlink != 1
        or not 0 <= named.st_size <= maximum_bytes
    ):
        raise ValueError("File publication source identity changed")
    digest, size = hashlib.sha256(), 0
    while True:
        data = os.pread(descriptor, min(65536, maximum_bytes + 1 - size), size)
        if not data:
            break
        size += len(data)
        if size > maximum_bytes:
            raise ValueError("File publication exceeds its byte bound")
        digest.update(data)
    if (
        size != expected[3]
        or "sha256:" + digest.hexdigest() != identity
        or file_observation_stamp(os.fstat(descriptor)) != before
        or file_observation_stamp(os.stat(name, dir_fd=parent, follow_symlinks=False))
        != expected
    ):
        raise ValueError("File publication bytes or custody changed")


def publish_file_between_owned_parents_exclusive(
    source: Path,
    destination: Path,
    *,
    expected_source: tuple[int, ...],
    expected_source_parent: tuple[int, int, int],
    expected_destination_parent: tuple[int, int, int],
    expected_identity: str,
    maximum_bytes: int,
) -> ExclusiveFilePublication:
    """Move exact staged bytes with no overwrite, copy fallback or cleanup.

    Directory creation, source ownership, grants and recovery are the owning
    transaction's responsibility. Native Windows file custody remains unqualified.
    """

    if os.name == "nt":
        raise ValueError("Descriptor-pinned file publication requires POSIX")
    source, destination = Path(source), Path(destination)
    if (
        not source.is_absolute()
        or not destination.is_absolute()
        or source == destination
    ):
        raise ValueError("File publication coordinates are invalid")
    if type(maximum_bytes) is not int or not 0 < maximum_bytes < 2**63:
        raise ValueError("File publication requires a finite positive byte bound")
    if (
        not isinstance(expected_source, tuple)
        or len(expected_source) != 9
        or any(type(value) is not int for value in expected_source)
        or not stat.S_ISREG(expected_source[2])
        or expected_source[6] != 1
        or not 0 <= expected_source[3] <= maximum_bytes
    ):
        raise ValueError("File publication requires one bounded regular file")
    ContentIdentity.parse_uri(expected_identity)
    for path in (source, destination):
        canonical_relative_posix_path(path.name, label="file publication member")
        _root(path.parent)
    if (
        source.parent == destination.parent
        and source.name.casefold() == destination.name.casefold()
    ):
        raise ValueError("File publication coordinates alias")

    with ExitStack() as stack:
        source_access = stack.enter_context(_directory_access(source.parent))
        destination_access = stack.enter_context(_directory_access(destination.parent))
        if source_access is None or destination_access is None:
            raise ValueError("File publication requires directory descriptors")
        source_parent = source_access.directory(())[0]
        destination_parent = destination_access.directory(())[0]

        def parents_current():
            source_access.directory(())
            destination_access.directory(())
            for path, descriptor, expected in (
                (source.parent, source_parent, expected_source_parent),
                (destination.parent, destination_parent, expected_destination_parent),
            ):
                opened = os.fstat(descriptor)
                if (
                    opened.st_dev,
                    opened.st_ino,
                    opened.st_mode,
                ) != expected or directory_node(path) != expected:
                    raise ValueError("File publication parent changed")

        def source_gone():
            try:
                os.stat(source.name, dir_fd=source_parent, follow_symlinks=False)
            except FileNotFoundError:
                return
            raise ValueError("File publication source was concurrently recreated")

        parents_current()
        if os.fstat(source_parent).st_dev != os.fstat(destination_parent).st_dev:
            raise OSError(errno.EXDEV, "File publication requires one filesystem")
        _names(source_parent, source.name, absent=False)
        _names(destination_parent, destination.name, absent=True)
        descriptor = os.open(
            source.name,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=source_parent,
        )
        stack.callback(os.close, descriptor)
        os.set_inheritable(descriptor, False)
        _verify_file(
            source_parent,
            source.name,
            descriptor,
            expected_source,
            expected_identity,
            maximum_bytes,
        )
        os.fsync(descriptor)
        parents_current()
        _verify_file(
            source_parent,
            source.name,
            descriptor,
            expected_source,
            expected_identity,
            maximum_bytes,
        )
        _native_rename(
            source_parent,
            os.fsencode(source.name),
            os.fsencode(destination.name),
            destination_parent,
        )
        parents_current()
        after = file_observation_stamp(os.fstat(descriptor))
        # The same held descriptor retains custody and exact bytes across rename.
        if after != expected_source:
            raise ValueError("File publication changed the staged file")
        _names(destination_parent, destination.name, absent=False)
        source_gone()
        os.fsync(source_parent)
        if destination_parent != source_parent:
            os.fsync(destination_parent)
        parents_current()
        source_gone()
        _names(destination_parent, destination.name, absent=False)
        _verify_file(
            destination_parent,
            destination.name,
            descriptor,
            after,
            expected_identity,
            maximum_bytes,
        )
        parents_current()
        if (
            file_observation_stamp(os.fstat(descriptor)) != after
            or file_observation_stamp(
                os.stat(
                    destination.name, dir_fd=destination_parent, follow_symlinks=False
                )
            )
            != after
        ):
            raise ValueError("File publication changed before completion")
        return ExclusiveFilePublication(
            source, destination, expected_identity, expected_source, after
        )
