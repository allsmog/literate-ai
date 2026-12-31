"""Small, portable filesystem-node safety predicates."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path

_WINDOWS_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_NATIVE_OR_WASM_SUFFIXES = (
    ".a",
    ".dll",
    ".dylib",
    ".exe",
    ".lib",
    ".node",
    ".o",
    ".obj",
    ".so",
    ".wasm",
)
_NATIVE_OR_WASM_MAGICS = (
    b"\x00asm",
    b"\x7fELF",
    b"MZ",
    b"!<arch>\n",
    b"\xce\xfa\xed\xfe",
    b"\xcf\xfa\xed\xfe",
    b"\xfe\xed\xfa\xce",
    b"\xfe\xed\xfa\xcf",
    b"\xbe\xba\xfe\xca",
    b"\xbf\xba\xfe\xca",
    b"\xca\xfe\xba\xbe",
    b"\xca\xfe\xba\xbf",
)


class UnsafeFilesystemPathError(RuntimeError):
    """A directory path would traverse a link, reparse point, or non-directory."""


def stat_identity_value(value: int) -> int | str:
    """Keep legacy signed64 IDs; encode wider native IDs without losing bits."""
    if type(value) is not int or not -(1 << 127) <= value < (1 << 128):
        raise ValueError("filesystem identity is outside supported native width")
    return value if -(1 << 63) <= value < (1 << 63) else str(value)


def is_stat_identity_value(value: object) -> bool:
    """Accept exactly one canonical representation for each native ID."""
    if type(value) is int:
        return -(1 << 63) <= value < (1 << 63)
    if type(value) is not str or not 1 <= len(value) <= 40:
        return False
    try:
        number = int(value)
        return stat_identity_value(number) == value
    except ValueError:
        return False


def encode_stat_stamp(stamp: tuple[int, ...] | list[int]) -> list[int | str]:
    """Encode the leading device and inode fields of a filesystem stamp."""
    return [stat_identity_value(stamp[0]), stat_identity_value(stamp[1]), *stamp[2:]]


def decode_stat_stamp(stamp: object) -> tuple[int, ...]:
    """Recover native IDs from a canonical filesystem stamp."""
    if (
        not isinstance(stamp, (list, tuple))
        or len(stamp) < 2
        or not is_stat_identity_value(stamp[0])
        or not is_stat_identity_value(stamp[1])
        or any(type(value) is not int for value in stamp[2:])
    ):
        raise ValueError("invalid filesystem identity stamp")
    return (int(stamp[0]), int(stamp[1]), *stamp[2:])


def cross_api_ctime_ns(metadata: os.stat_result) -> int:
    """Return a ctime that pathname stat and descriptor fstat report alike.

    Windows CPython 3.12 pathname stat reports creation time in ``st_ctime``
    while fstat reports metadata-change time, so stamps mixing the two APIs
    never agree there. Both report creation time in ``st_birthtime_ns``; 3.11
    lacks that field but reports creation time in ``st_ctime`` from both APIs.
    """

    if os.name != "nt":
        return metadata.st_ctime_ns
    return getattr(metadata, "st_birthtime_ns", metadata.st_ctime_ns)


def cross_api_mode(metadata: os.stat_result) -> int:
    """Return an ``st_mode`` that pathname stat and descriptor fstat report alike.

    Windows CPython pathname stat adds execute bits to a non-directory whose name
    ends in an executable extension (``.exe``, ``.bat``, ``.cmd``, ``.com``);
    descriptor fstat has no name and never reports them. Execute status there is
    a property of the name, so callers that need it read it from pathname stat.
    """

    if os.name != "nt" or stat.S_ISDIR(metadata.st_mode):
        return metadata.st_mode
    return metadata.st_mode & ~0o111


def stat_is_link_or_reparse(metadata: os.stat_result) -> bool:
    """Return whether lstat metadata names a symlink or Windows reparse point."""

    attributes = getattr(metadata, "st_file_attributes", 0)
    return stat.S_ISLNK(metadata.st_mode) or bool(attributes & _WINDOWS_REPARSE_POINT)


def path_is_link_or_reparse(path: Path) -> bool:
    """Inspect one path without following its final component."""

    try:
        metadata = Path(path).lstat()
    except FileNotFoundError:
        return False
    return stat_is_link_or_reparse(metadata)


def name_or_magic_is_native_or_wasm(name: str, magic: bytes) -> bool:
    """Recognize portable native-object and WebAssembly payload indicators."""

    folded_name = Path(name).name.casefold()
    return (
        folded_name.endswith(_NATIVE_OR_WASM_SUFFIXES)
        or ".so." in folded_name
        or magic.startswith(_NATIVE_OR_WASM_MAGICS)
    )


def ensure_safe_directory(path: Path, *, mode: int = 0o700) -> Path:
    """Create an absolute directory path without following existing link-like nodes.

    POSIX traversal is descriptor-relative and uses ``O_NOFOLLOW`` for every existing
    component.  Windows has no equivalent operation in Python's portable ``os`` API,
    so it validates every component before and after one-at-a-time creation and rejects
    junctions and other reparse points.
    """

    directory = Path(path)
    if not directory.is_absolute():
        raise UnsafeFilesystemPathError("safe directory path must be absolute")
    if os.name == "nt":
        _ensure_safe_directory_windows(directory, mode=mode)
    else:
        _ensure_safe_directory_posix(directory, mode=mode)
    return directory


def require_safe_directory(path: Path, *, allow_missing: bool = False) -> Path:
    """Validate directory ancestors without writes; optionally allow missing suffixes.

    Missing suffixes are useful for read-only stores that must report absent data.
    Existing ancestors still cannot be links, reparse points or regular files.
    """

    directory = Path(path)
    if not directory.is_absolute():
        raise UnsafeFilesystemPathError("safe directory path must be absolute")
    if any(part == ".." for part in directory.parts):
        raise UnsafeFilesystemPathError("safe directory path must not traverse parents")
    if os.name == "nt":
        _ensure_safe_directory_windows(
            directory, mode=0o700, create=False, allow_missing=allow_missing
        )
    else:
        _ensure_safe_directory_posix(
            directory, mode=0o700, create=False, allow_missing=allow_missing
        )
    return directory


def _ensure_safe_directory_posix(
    directory: Path, *, mode: int, create: bool = True, allow_missing: bool = False
) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(directory.anchor, flags | nofollow)
    try:
        for part in directory.parts[1:]:
            if part in {"", ".", ".."} or "/" in part:
                raise UnsafeFilesystemPathError(
                    f"unsafe directory path component: {part!r}"
                )
            try:
                child = os.open(part, flags | nofollow, dir_fd=descriptor)
            except FileNotFoundError:
                if not create:
                    if allow_missing:
                        return
                    raise UnsafeFilesystemPathError(
                        f"safe directory is unavailable: {directory}"
                    ) from None
                try:
                    os.mkdir(part, mode=mode, dir_fd=descriptor)
                except FileExistsError:
                    # A concurrent creator won. Opening it below still proves that it
                    # is a directory and not a link.
                    pass
                try:
                    child = os.open(part, flags | nofollow, dir_fd=descriptor)
                except OSError as exc:
                    raise UnsafeFilesystemPathError(
                        f"directory component became unsafe: {part}"
                    ) from exc
            except OSError as exc:
                raise UnsafeFilesystemPathError(
                    f"directory component is unsafe: {part}"
                ) from exc
            metadata = os.fstat(child)
            if not stat.S_ISDIR(metadata.st_mode):
                os.close(child)
                raise UnsafeFilesystemPathError(
                    f"directory component is not a directory: {part}"
                )
            os.close(descriptor)
            descriptor = child
    finally:
        with suppress(OSError):
            os.close(descriptor)


def _ensure_safe_directory_windows(
    directory: Path, *, mode: int, create: bool = True, allow_missing: bool = False
) -> None:
    current = Path(directory.anchor)
    for part in directory.parts[1:]:
        if part in {"", ".", ".."} or "/" in part or "\\" in part:
            raise UnsafeFilesystemPathError(
                f"unsafe directory path component: {part!r}"
            )
        current /= part
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            if not create:
                if allow_missing:
                    return
                raise UnsafeFilesystemPathError(
                    f"safe directory is unavailable: {directory}"
                ) from None
            try:
                current.mkdir(mode=mode, parents=False, exist_ok=False)
            except FileExistsError:
                pass
            try:
                metadata = current.lstat()
            except OSError as exc:
                raise UnsafeFilesystemPathError(
                    f"directory component is unavailable: {current}"
                ) from exc
        except OSError as exc:
            raise UnsafeFilesystemPathError(
                f"directory component is unavailable: {current}"
            ) from exc
        if stat_is_link_or_reparse(metadata) or not stat.S_ISDIR(metadata.st_mode):
            raise UnsafeFilesystemPathError(f"directory component is unsafe: {current}")


def fsync_directory(path: Path) -> None:
    """Flush directory entry metadata on POSIX; no-op on Windows."""

    if os.name == "nt":
        return
    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    descriptor = os.open(path, flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISDIR(metadata.st_mode):
            raise UnsafeFilesystemPathError(
                f"directory sync target is not a directory: {path}"
            )
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def fsync_regular_file(path: Path) -> None:
    """Flush regular-file inode metadata on POSIX without following links."""

    if os.name == "nt":
        return
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    descriptor = os.open(path, flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise UnsafeFilesystemPathError(
                f"file sync target is not a regular file: {path}"
            )
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def sync_directories_before_files(
    directories: Iterable[Path],
    files: Iterable[Path] = (),
) -> None:
    """Flush directory descriptors before regular-file descriptors on POSIX.

    Soft-updates filesystems such as FreeBSD UFS can defer inode ctime updates
    until dependent directory entry mutations flush. Flushing affected
    directories before regular files settles metadata synchronously.
    """

    if os.name == "nt":
        return
    seen_directories: set[Path] = set()
    for directory in directories:
        resolved = Path(directory)
        if resolved in seen_directories:
            continue
        seen_directories.add(resolved)
        fsync_directory(resolved)
    seen_files: set[Path] = set()
    for file_path in files:
        resolved = Path(file_path)
        if resolved in seen_files:
            continue
        seen_files.add(resolved)
        fsync_regular_file(resolved)


__all__ = [
    "UnsafeFilesystemPathError",
    "cross_api_ctime_ns",
    "cross_api_mode",
    "decode_stat_stamp",
    "encode_stat_stamp",
    "ensure_safe_directory",
    "fsync_directory",
    "fsync_regular_file",
    "is_stat_identity_value",
    "name_or_magic_is_native_or_wasm",
    "path_is_link_or_reparse",
    "require_safe_directory",
    "stat_identity_value",
    "stat_is_link_or_reparse",
    "sync_directories_before_files",
]
