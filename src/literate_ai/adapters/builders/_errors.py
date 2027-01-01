"""Leaf build error type shared across builder and dependency adapters."""

from __future__ import annotations

from .._bounded_process import BoundedProcessError, BoundedProcessErrorKind

_CODE_SUFFIX_KINDS: tuple[tuple[str, BoundedProcessErrorKind], ...] = (
    ("_no_progress_timeout", "no_progress_timeout"),
    ("_launch_failed", "launch_failed"),
    ("_output_stream", "output_stream"),
    ("_output_limit", "output_limit"),
    ("_output_read", "output_read"),
    ("_input_write", "input_write"),
    ("_timeout", "timeout"),
)


class BuildError(BoundedProcessError):
    """Error raised when a guarded build or toolchain inspection fails."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        kind: BoundedProcessErrorKind | str | None = None,
    ) -> None:
        if kind is None:
            resolved_kind: str = "build_failed"
            for suffix, candidate in _CODE_SUFFIX_KINDS:
                if code.endswith(suffix):
                    resolved_kind = candidate
                    break
        else:
            resolved_kind = kind
        super().__init__(resolved_kind, code, message)  # type: ignore[arg-type]


__all__ = ["BuildError"]
