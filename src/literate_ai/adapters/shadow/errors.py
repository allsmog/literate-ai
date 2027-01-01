"""Errors raised by the shadow transport, isolation, and lifecycle adapters."""

from __future__ import annotations


class ShadowError(RuntimeError):
    """Structured shadow adapter failure translated to CliFailure at the CLI edge."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


__all__ = ["ShadowError"]
