"""Builder-scoped bounded subprocess façade delegating to ``_bounded_process``."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import BinaryIO

from literate_ai.diagnostics import trace_subprocess

from .. import _bounded_process
from .._bounded_process import (
    BoundedProcessError,
    BoundedProcessErrorKind,
    BoundedProcessResult,
    bounded_process_cleanup_wait_seconds,
    remote_cleanup_wait_seconds,
)
from .._processes import create_process_tree_ownership
from ._errors import BuildError


def _make_build_error(
    kind: BoundedProcessErrorKind, code: str, message: str
) -> BuildError:
    return BuildError(code, message, kind=kind)


def run_bounded_process(
    command: Sequence[str],
    *,
    cwd: Path | None,
    environment: Mapping[str, str],
    timeout_seconds: float,
    stdout_limit_bytes: int,
    stderr_limit_bytes: int,
    error_prefix: str,
    inactivity_timeout_seconds: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    process_factory: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    poll_interval_seconds: float = 0.25,
    trace: bool = True,
    input_bytes: bytes | None = None,
    input_limit_bytes: int = 64 * 1024,
    interrupt_guard: Callable[[], None] | None = None,
    terminate_descendants: bool = False,
    stdout_sink: BinaryIO | None = None,
    stderr_tail_bytes: int | None = None,
) -> BoundedProcessResult:
    """Delegate bounded subprocess execution while wrapping errors as ``BuildError``."""

    return _bounded_process.run_bounded_process(
        command,
        cwd=cwd,
        environment=environment,
        timeout_seconds=timeout_seconds,
        stdout_limit_bytes=stdout_limit_bytes,
        stderr_limit_bytes=stderr_limit_bytes,
        error_prefix=error_prefix,
        inactivity_timeout_seconds=inactivity_timeout_seconds,
        clock=clock,
        process_factory=process_factory,
        poll_interval_seconds=poll_interval_seconds,
        trace=trace,
        input_bytes=input_bytes,
        input_limit_bytes=input_limit_bytes,
        interrupt_guard=interrupt_guard,
        terminate_descendants=terminate_descendants,
        stdout_sink=stdout_sink,
        stderr_tail_bytes=stderr_tail_bytes,
        error_factory=_make_build_error,
        ownership_factory=create_process_tree_ownership,
        trace_fn=trace_subprocess,
    )


__all__ = [
    "BoundedProcessError",
    "BoundedProcessResult",
    "bounded_process_cleanup_wait_seconds",
    "remote_cleanup_wait_seconds",
    "run_bounded_process",
]
