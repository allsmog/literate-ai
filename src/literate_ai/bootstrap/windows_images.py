"""Bounded PE machine observations, without loading or executing an image."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path


def pe_architecture(
    read: Callable[[int, int], bytes], *, context: str = "Windows image"
) -> str:
    """Read only DOS/COFF headers; callers own file custody and execution policy."""
    dos = read(0, 64)
    if len(dos) != 64 or dos[:2] != b"MZ":
        raise ValueError(f"{context} has no complete PE DOS header")
    offset = int.from_bytes(dos[60:64], "little")
    if offset < 64:
        raise ValueError(f"{context} has an invalid PE header offset")
    header = read(offset, 24)
    if len(header) != 24 or header[:4] != b"PE\0\0":
        raise ValueError(f"{context} has no complete PE COFF header")
    machine = int.from_bytes(header[4:6], "little")
    # ARM64EC/ARM64X are deliberately distinct from a pure ARM64 image.
    # https://learn.microsoft.com/windows/win32/debug/pe-format#machine-types
    try:
        return {
            0x014C: "x86",
            0x8664: "x86_64",
            0xAA64: "arm64",
            0xA641: "arm64ec",
            0xA64E: "arm64x",
        }[machine]
    except KeyError as exc:
        raise ValueError(f"{context} has an unsupported PE machine type") from exc


# Windows demand-paged/hydrated images (such as Azure ephemeral OS disks) can
# clear FILE_ATTRIBUTE_RECALL_ON_OPEN (0x00040000) or
# FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS (0x00400000) when a cold file is first
# opened or read without changing the underlying inode, size, timestamps, or
# structural attributes (including FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400).
_WINDOWS_VOLATILE_RECALL_ATTRIBUTES = 0x00040000 | 0x00400000


def _stable_file_attributes(value: os.stat_result) -> int:
    attributes = getattr(value, "st_file_attributes", 0)
    if os.name == "nt":
        return attributes & ~_WINDOWS_VOLATILE_RECALL_ATTRIBUTES
    return attributes


def _identity(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
        _stable_file_attributes(value),
    )


def _opening_identity(value: os.stat_result) -> tuple[int, ...]:
    if os.name != "nt":
        return _identity(value)
    # Windows path and descriptor queries synthesize executable mode bits and
    # report ctime differently. Compare their common file identity at opening;
    # retain the complete identity within each view for the later drift checks.
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode & ~0o111,
        value.st_size,
        value.st_mtime_ns,
        getattr(value, "st_birthtime_ns", 0),
        _stable_file_attributes(value),
    )


def observe_pe_architecture(path: Path) -> str:
    """Inspect one stable regular image through one descriptor, reading 88 bytes.

    This proves the machine field of this file, not loader closure, ABI, or the
    architecture of arbitrary subprocesses a launcher might later execute.
    """
    before = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode) or (
        getattr(before, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    ):
        raise ValueError("Windows image is not a regular non-reparse file")
    flags = os.O_RDONLY
    for name in ("O_CLOEXEC", "O_NOFOLLOW", "O_NONBLOCK", "O_BINARY"):
        flags |= getattr(os, name, 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        before_id = _opening_identity(before)
        opened_id = _opening_identity(opened)
        if before_id != opened_id:
            fields = (
                (
                    "st_dev",
                    "st_ino",
                    "st_mode",
                    "st_size",
                    "st_mtime_ns",
                    "st_birthtime_ns",
                    "st_file_attributes",
                )
                if os.name == "nt"
                else (
                    "st_dev",
                    "st_ino",
                    "st_mode",
                    "st_size",
                    "st_mtime_ns",
                    "st_ctime_ns",
                    "st_file_attributes",
                )
            )
            diffs = ",".join(
                f"{name}:{left}!={right}"
                for name, left, right in zip(fields, before_id, opened_id, strict=True)
                if left != right
            )
            raise ValueError(f"Windows image changed while opening ({diffs})")

        def read(offset: int, limit: int) -> bytes:
            os.lseek(descriptor, offset, os.SEEK_SET)
            chunks = []
            while limit:
                chunk = os.read(descriptor, limit)
                if not chunk:
                    break
                chunks.append(chunk)
                limit -= len(chunk)
            return b"".join(chunks)

        architecture = pe_architecture(read)
        if _identity(opened) != _identity(os.fstat(descriptor)) or _identity(
            before
        ) != _identity(path.stat(follow_symlinks=False)):
            raise ValueError("Windows image changed while reading")
        return architecture
    finally:
        os.close(descriptor)
