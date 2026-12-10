"""Owned, private root for bounded mock Rust harness protocol fixtures.

The Rust harness refuses any real ancestor ``.cargo/config(.toml)`` of its
workspace (ambient Cargo configuration). The policy ``TMPDIR`` may live under an
operator home that legitimately holds such a file, so mock protocol fixtures
must not inherit ``TMPDIR``. They are created in a private 0700 directory under
the system temporary root (or an explicit override) instead. The guard is never
weakened: a parent whose ancestor chain holds Cargo configuration is refused
loudly here, before any fixture is written, and never silently skipped.
Large real native outputs are out of scope and stay on ``TMPDIR``.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Explicit override for the PARENT of mock Rust fixture roots.
RUST_FIXTURE_ROOT_ENVIRONMENT = "LITAI_TEST_RUST_FIXTURE_PARENT"
_CARGO_CONFIGURATION_NAMES = ("config", "config.toml")


class AmbientCargoConfigurationError(RuntimeError):
    """The chosen fixture parent would expose ambient Cargo configuration."""


def default_rust_fixture_parent() -> Path:
    """System temporary root, independent of a TMPDIR placed under $HOME."""
    if os.name == "posix":
        return Path("/tmp")
    return Path(tempfile.gettempdir())


def cargo_configuration_ancestors(path: Path) -> tuple[Path, ...]:
    """Every existing Cargo configuration Cargo would find from ``path`` up."""
    return tuple(
        candidate
        for directory in (path, *path.parents)
        for name in _CARGO_CONFIGURATION_NAMES
        if os.path.lexists(candidate := directory / ".cargo" / name)
    )


def _require_no_ambient_configuration(path: Path, *, origin: str) -> None:
    found = cargo_configuration_ancestors(path)
    if found:
        raise AmbientCargoConfigurationError(
            "mock Rust fixture root "
            + str(path)
            + " ("
            + origin
            + ") has ambient Cargo configuration in its ancestor chain: "
            + ", ".join(str(item) for item in found)
            + "; set "
            + RUST_FIXTURE_ROOT_ENVIRONMENT
            + " to a private directory outside any tree with .cargo/config"
            + " or .cargo/config.toml. The harness guard is not weakened."
        )


def owned_rust_fixture_root(
    case,
    *,
    prefix: str,
    environment: dict[str, str] | None = None,
) -> Path:
    """Create a private fixture root and register its cleanup on ``case``."""
    values = os.environ if environment is None else environment
    override = values.get(RUST_FIXTURE_ROOT_ENVIRONMENT)
    if override:
        origin = RUST_FIXTURE_ROOT_ENVIRONMENT
        parent = Path(override)
        if not parent.is_absolute():
            raise AmbientCargoConfigurationError(
                RUST_FIXTURE_ROOT_ENVIRONMENT + " must be an absolute path"
            )
    else:
        origin = "system temporary root"
        parent = default_rust_fixture_parent()
    parent = parent.resolve(strict=True)
    if not parent.is_dir():
        raise AmbientCargoConfigurationError(
            "mock Rust fixture parent is not a directory: " + str(parent)
        )
    _require_no_ambient_configuration(parent, origin=origin)
    temporary = tempfile.TemporaryDirectory(prefix=prefix, dir=parent)
    case.addCleanup(temporary.cleanup)
    root = Path(temporary.name).resolve(strict=True)
    private = os.name != "posix" or not (root.stat().st_mode & 0o077)
    if root.parent != parent or not private:
        raise AmbientCargoConfigurationError(
            "mock Rust fixture root is not a private child of " + str(parent)
        )
    # Re-check the actual root: a configuration may appear between the checks.
    _require_no_ambient_configuration(root, origin=origin)
    return root
