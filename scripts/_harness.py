"""Shared stdlib-only harness utilities for scripts/ runners."""

from __future__ import annotations

import json
import os
import platform
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

SUPPORTED_OS_PLATFORMS: tuple[str, ...] = ("freebsd", "linux", "macos", "windows")

COLOR_FORCING_ENVIRONMENT_VARIABLES: tuple[str, ...] = (
    "FORCE_COLOR",
    "PYTHON_COLORS",
    "CLICOLOR_FORCE",
)

INTERPRETER_RESOLUTION_ENVIRONMENT_VARIABLES: tuple[str, ...] = (
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONPYCACHEPREFIX",
    "VIRTUAL_ENV",
    "__PYVENV_LAUNCHER__",
)

FIXTURE_GIT_CONFIG_FLAGS: tuple[str, ...] = (
    "-c",
    "protocol.file.allow=always",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "maintenance.auto=false",
    "-c",
    "gc.auto=0",
    "-c",
    "core.autocrlf=false",
)


def replace_with_windows_retry(
    temporary: Path,
    destination: Path,
    *,
    platform_name: str | None = None,
) -> None:
    """Atomically replace ``destination`` with retry on Windows lock races."""
    if (os.name if platform_name is None else platform_name) != "nt":
        temporary.replace(destination)
        return
    # On Windows, MoveFileExW transiently fails with ERROR_ACCESS_DENIED (5)
    # or ERROR_SHARING_VIOLATION (32) during overlapping atomic replaces.
    deadline = time.monotonic() + 2.0
    delay = 0.005
    while True:
        try:
            temporary.replace(destination)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.05)


def canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    """Serialize ``value`` as canonical sorted-key compact UTF-8 JSON with LF."""
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")


def write_canonical_json(path: Path, value: Mapping[str, Any]) -> None:
    """Write ``value`` as canonical sorted-key compact UTF-8 JSON to ``path``."""
    path.write_bytes(canonical_json_bytes(value))


def atomic_write_json(
    destination: Path,
    payload: Mapping[str, Any],
    *,
    canonical: bool = False,
    fsync: bool = False,
    indent: int | None = 2,
    ensure_ascii: bool = True,
) -> None:
    """Write JSON atomically via sibling temp file + Windows-safe atomic replace."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", dir=destination.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            if canonical:
                json.dump(
                    payload,
                    stream,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                )
            else:
                json.dump(
                    payload,
                    stream,
                    ensure_ascii=ensure_ascii,
                    indent=indent,
                    sort_keys=True,
                )
            stream.write("\n")
            if fsync:
                stream.flush()
                os.fsync(stream.fileno())
        replace_with_windows_retry(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def sanitized_subprocess_environment(
    base: Mapping[str, str] | None = None,
    *,
    strip_python_vars: bool = True,
    no_color: bool = True,
) -> dict[str, str]:
    """Return a child environment stripped of Python startup and color overrides."""
    source = os.environ if base is None else base
    sanitized = {
        key: value
        for key, value in source.items()
        if (name := key.upper() if os.name == "nt" else key)
        not in COLOR_FORCING_ENVIRONMENT_VARIABLES
        and name not in INTERPRETER_RESOLUTION_ENVIRONMENT_VARIABLES
        and (not strip_python_vars or not name.startswith("PYTHON"))
    }
    if no_color:
        sanitized["NO_COLOR"] = "1"
    return sanitized


def normalize_host_platform(
    platform_name: str | None = None,
    *,
    default: str | None = None,
) -> str:
    """Normalize ``sys.platform`` or ``platform.system()`` to canonical OS flavor."""
    raw = (
        platform.system() if platform_name is None else platform_name
    ).strip().lower()
    if raw in {"win32", "windows"}:
        return "windows"
    if raw in {"darwin", "macos"}:
        return "macos"
    if raw.startswith("freebsd"):
        return "freebsd"
    if raw.startswith("linux"):
        return "linux"
    if default is not None:
        return default
    raise ValueError(f"unsupported host OS platform: {platform_name!r}")


def selected_os_platforms(
    selectors: tuple[str, ...],
    *,
    host_system: str | None = None,
) -> frozenset[str]:
    """Resolve explicit OS flavor selectors, defaulting to the normalized host OS."""
    selected: set[str] = set()
    for raw in selectors:
        selector = raw.removeprefix("+")
        if selector in {
            "os.*",
            "flavor://samples/os-*",
            "flavor://literate-ai/os-*",
        }:
            return frozenset(SUPPORTED_OS_PLATFORMS)
        for name in SUPPORTED_OS_PLATFORMS:
            if selector in {
                f"os-{name}",
                f"flavor://samples/os-{name}",
                f"flavor://literate-ai/os-{name}",
            }:
                selected.add(name)
    if selected:
        return frozenset(selected)
    try:
        host = normalize_host_platform(host_system)
    except ValueError as error:
        raise ValueError("sample fanout controller host OS is unsupported") from error
    return frozenset({host})


def fixture_git_argv(*args: str) -> tuple[str, ...]:
    """Build a fixture-safe Git command with local transport and no hooks/gc."""
    return ("git", *FIXTURE_GIT_CONFIG_FLAGS, *args)


def init_fixture_git_repository(
    directory: Path,
    *,
    run_git: Callable[..., Any],
    user_name: str,
    user_email: str,
    branch: str = "main",
) -> None:
    """Initialize a fixture Git repository with deterministic identity and branch."""
    run_git("init", "-b", branch, cwd=directory)
    run_git("config", "user.name", user_name, cwd=directory)
    run_git("config", "user.email", user_email, cwd=directory)
