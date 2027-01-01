"""Hardened leaf Git subprocess and environment helpers (F-03).

Modeled on ``cli/shadow.py``'s process-tree and environment isolation.
Depends only on stdlib plus the bounded process runner; never imports
``contracts``, ``projects``, ``cli``, or ecosystem builders.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, BinaryIO

from literate_ai.adapters._bounded_process import (
    BoundedProcessError,
    BoundedProcessResult,
)
from literate_ai.adapters.builders import _process
from literate_ai.adapters.builders._errors import BuildError

GIT_SCOPE_OVERRIDE_VARS: frozenset[str] = frozenset(
    {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    }
)

_TRANSPORT_PASSTHROUGH_VARS: tuple[str, ...] = (
    "GIT_ASKPASS",
    "GIT_SSH",
    "GIT_SSH_COMMAND",
    "GIT_SSH_VARIANT",
)

_DEFAULT_TIMEOUT_SECONDS = 30.0
_DEFAULT_STDOUT_LIMIT_BYTES = 2 * 1024 * 1024
_DEFAULT_STDERR_LIMIT_BYTES = 64 * 1024


def ambient_git_scope_overrides(
    environ: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Return sorted ambient env var names that redirect Git repository scope."""

    source = os.environ if environ is None else environ
    return tuple(
        sorted(key for key in source if key.upper() in GIT_SCOPE_OVERRIDE_VARS)
    )


def sanitized_git_environment(
    *,
    allow_transport: bool = False,
    allow_user_config: bool = False,
    allow_lazy_fetch: bool = False,
    allowed_protocols: str | None = None,
    read_only: bool = True,
    extra: Mapping[str, str] | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a Git environment with all ambient ``GIT_*`` variables scrubbed.

    - Scrubs every ``GIT_*`` key case-insensitively (e.g. ``git_dir`` on Windows).
    - Always disables interactive prompts and replace objects, and disables
      lazy fetches unless ``allow_lazy_fetch=True`` with ``allow_transport=True``.
    - Disables system/global config unless ``allow_user_config=True``.
    - Disables all transport protocols unless ``allow_transport=True``.
    - Disables optional index locks when ``read_only=True``.
    """

    source = os.environ if environ is None else environ
    environment = {
        key: value
        for key, value in source.items()
        if not key.upper().startswith("GIT_")
    }
    source_upper = {key.upper(): value for key, value in source.items()}

    if allow_transport:
        for name in _TRANSPORT_PASSTHROUGH_VARS:
            if name in source_upper:
                environment[name] = source_upper[name]
        if allowed_protocols is not None:
            environment["GIT_ALLOW_PROTOCOL"] = allowed_protocols
    else:
        environment["GIT_ALLOW_PROTOCOL"] = ""

    if allow_user_config:
        if "GIT_CONFIG_GLOBAL" in source_upper:
            environment["GIT_CONFIG_GLOBAL"] = source_upper["GIT_CONFIG_GLOBAL"]
    else:
        environment["GIT_CONFIG_NOSYSTEM"] = "1"
        environment["GIT_CONFIG_SYSTEM"] = os.devnull
        environment["GIT_CONFIG_GLOBAL"] = os.devnull
        environment["GIT_ATTR_NOSYSTEM"] = "1"

    if read_only:
        environment["GIT_OPTIONAL_LOCKS"] = "0"

    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GCM_INTERACTIVE"] = "Never"
    environment["GIT_NO_REPLACE_OBJECTS"] = "1"
    if not (allow_transport and allow_lazy_fetch):
        environment["GIT_NO_LAZY_FETCH"] = "1"

    if extra:
        environment.update(extra)
    return environment


def run_git(
    root: Path | None,
    *arguments: str,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    stdout_limit_bytes: int = _DEFAULT_STDOUT_LIMIT_BYTES,
    stderr_limit_bytes: int = _DEFAULT_STDERR_LIMIT_BYTES,
    allow_transport: bool = False,
    allow_user_config: bool = False,
    allow_lazy_fetch: bool = False,
    allowed_protocols: str | None = None,
    read_only: bool = True,
    disable_hooks: bool = True,
    disable_attributes: bool = False,
    literal_pathspecs: bool = False,
    extra_config: Sequence[str] = (),
    extra_env: Mapping[str, str] | None = None,
    environ: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    error_prefix: str = "git",
    input_bytes: bytes | None = None,
    input_limit_bytes: int = 64 * 1024,
    inactivity_timeout_seconds: float | None = None,
    poll_interval_seconds: float = 0.25,
    interrupt_guard: Callable[[], None] | None = None,
    stdout_sink: BinaryIO | None = None,
    trace: bool = False,
    execute: Callable[..., BoundedProcessResult] | None = None,
) -> BoundedProcessResult:
    """Run ``git`` under bounded streams, tree-kill, and a hardened environment."""

    command: list[str] = ["git", "--no-pager"]
    if read_only:
        command.append("--no-optional-locks")
    if literal_pathspecs:
        command.append("--literal-pathspecs")
    if os.name == "nt":
        command.extend(("-c", "core.longpaths=true"))
    command.extend(("-c", "core.fsmonitor=false"))
    if disable_hooks:
        command.extend(("-c", f"core.hooksPath={os.devnull}"))
    if disable_attributes:
        command.extend(("-c", f"core.attributesFile={os.devnull}"))
    command.extend(("-c", "maintenance.auto=false", "-c", "gc.auto=0"))
    for entry in extra_config:
        command.extend(("-c", entry))
    if root is not None:
        command.extend(("-C", str(root)))
    command.extend(arguments)

    environment = sanitized_git_environment(
        allow_transport=allow_transport,
        allow_user_config=allow_user_config,
        allow_lazy_fetch=allow_lazy_fetch,
        allowed_protocols=allowed_protocols,
        read_only=read_only,
        extra=extra_env,
        environ=environ,
    )
    runner = execute if execute is not None else _process.run_bounded_process
    kwargs: dict[str, Any] = {
        "cwd": cwd,
        "environment": environment,
        "timeout_seconds": timeout_seconds,
        "stdout_limit_bytes": max(1, stdout_limit_bytes),
        "stderr_limit_bytes": max(1, stderr_limit_bytes),
        "error_prefix": error_prefix,
        "poll_interval_seconds": poll_interval_seconds,
        "terminate_descendants": True,
        "trace": trace,
    }
    if input_bytes is not None:
        kwargs["input_bytes"] = input_bytes
        kwargs["input_limit_bytes"] = input_limit_bytes
    if inactivity_timeout_seconds is not None:
        kwargs["inactivity_timeout_seconds"] = inactivity_timeout_seconds
    if interrupt_guard is not None:
        kwargs["interrupt_guard"] = interrupt_guard
    if stdout_sink is not None:
        kwargs["stdout_sink"] = stdout_sink
    return runner(command, **kwargs)


__all__ = [
    "BoundedProcessError",
    "BoundedProcessResult",
    "BuildError",
    "GIT_SCOPE_OVERRIDE_VARS",
    "ambient_git_scope_overrides",
    "run_git",
    "sanitized_git_environment",
]
