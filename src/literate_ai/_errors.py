"""Shared coded exception base class for structured CLI and domain errors."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class CodedError(RuntimeError):
    """RuntimeError carrying a stable dotted code, message, and optional details."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = dict(details) if details is not None else None


__all__ = ("CodedError",)
