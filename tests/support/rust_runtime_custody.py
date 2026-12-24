"""Hosts whose Rust runtime directory exceeds the default custody allowance.

Native test preparation pins every file in ``rustc --print target-libdir`` and
allows 512 MiB in total by default. Some distributions (FreeBSD's ``rust``
package) also ship compiler metadata there and exceed it.
"""

import shutil
import subprocess
from functools import cache
from pathlib import Path

from literate_ai.contracts.retained_cargo_native_custody import (
    RetainedCargoNativeCustodyPolicy,
    RetainedCargoOutputBudget,
)

_DEFAULT_RUNTIME_BYTES = 512 * 1024**2


@cache
def rust_runtime_exceeds_default() -> bool:
    rustc = shutil.which("rustc")
    if rustc is None:
        return False
    libdir = subprocess.run(
        (rustc, "--print", "target-libdir"),
        capture_output=True,
        check=True,
        text=True,
        timeout=60,
    ).stdout.strip()
    root = Path(libdir).resolve(strict=True)
    sizes = {}
    for member in root.iterdir():
        if not member.is_file():
            continue
        resolved = member.resolve(strict=True)
        boundary = Path(resolved.anchor) if member.is_symlink() else root
        # PinnedInputClosure budgets each resolved path and boundary once.
        sizes[resolved, boundary] = resolved.stat().st_size
    return sum(sizes.values()) > _DEFAULT_RUNTIME_BYTES


def oversized_runtime_custody() -> RetainedCargoNativeCustodyPolicy | None:
    """Opt into streaming custody only where the default cannot hold the SDK."""

    if not rust_runtime_exceeds_default():
        return None
    return RetainedCargoNativeCustodyPolicy(
        executables=RetainedCargoOutputBudget(64 * 1024**2, 256 * 1024**2),
        runtime=RetainedCargoOutputBudget(256 * 1024**2, 1024**3),
        build_outputs=RetainedCargoOutputBudget(16 * 1024**2, 256 * 1024**2),
    )
