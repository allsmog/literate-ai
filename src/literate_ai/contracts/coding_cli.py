"""Canonical coding-CLI provider names.

This leaf contract module intentionally has zero outward imports so contracts,
adapters, source-to-specification, and structural enforcers can share one
authoritative tuple without introducing circular dependencies.
"""

from __future__ import annotations

CODING_CLI_NAMES: tuple[str, ...] = (
    "codex",
    "claude",
    "cursor-agent",
    "opencode",
    "pi",
)

CODING_CLI_NAME_SET: frozenset[str] = frozenset(CODING_CLI_NAMES)

__all__ = (
    "CODING_CLI_NAMES",
    "CODING_CLI_NAME_SET",
)
