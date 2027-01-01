"""Bounded non-TCB GitHub CLI (``gh``) execution and strict JSON parsing.

Shared by GitHub observation, release, task, issue-work, README, and shadow
adapters. Never imported by TCB lifecycle modules.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, BinaryIO, Literal

from literate_ai.adapters import _bounded_process
from literate_ai.adapters._bounded_process import (
    BoundedProcessError,
    BoundedProcessResult,
)

GitHubCliErrorCode = Literal[
    "unavailable",
    "timeout",
    "invalid",
    "http_error",
    "not_found",
    "rate_limited",
]

_DEFAULT_TIMEOUT_SECONDS = 60.0
_DEFAULT_STDOUT_LIMIT_BYTES = 1024 * 1024
_DEFAULT_STDERR_LIMIT_BYTES = 64 * 1024
_STDERR_EXCERPT_LIMIT_CHARS = 512

_HTTP_429_RE = re.compile(r"\bHTTP\s+429\b", re.IGNORECASE)
_RATE_LIMIT_RE = re.compile(
    r"\b(?:api\s+|secondary\s+)?rate\s+limit\b",
    re.IGNORECASE,
)
_HTTP_404_RE = re.compile(r"\bHTTP\s+404\b", re.IGNORECASE)
_HTTP_ERROR_RE = re.compile(r"\bHTTP\s+[45]\d\d\b", re.IGNORECASE)


class GitHubCliError(RuntimeError):
    """Fail-closed error raised when a bounded ``gh`` invocation fails."""

    def __init__(
        self,
        code: GitHubCliErrorCode,
        message: str,
        *,
        returncode: int | None = None,
        stderr_excerpt: str = "",
    ) -> None:
        self.code: GitHubCliErrorCode = code
        self.message = message
        self.returncode = returncode
        self.stderr_excerpt = stderr_excerpt
        super().__init__(message)


def github_cli_environment(
    extra: Mapping[str, str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a non-interactive environment for ``gh`` with all ``GIT_*`` scrubbed."""

    source = os.environ if environ is None else environ
    env = {
        key: value
        for key, value in source.items()
        if not key.upper().startswith("GIT_")
    }
    env["GH_PROMPT_DISABLED"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "Never"
    if extra:
        env.update(extra)
    return env


def _resolve_gh_command(
    args: Sequence[str],
    environment: Mapping[str, str],
) -> list[str]:
    subargs = list(args[1:]) if args and args[0] == "gh" else list(args)
    executable = "gh"
    if os.name == "nt":
        resolved = shutil.which("gh", path=environment.get("PATH"))
        if resolved and resolved.lower().endswith((".cmd", ".bat")):
            executable = resolved
    return [executable, *subargs]


def _classify_gh_failure(stderr: bytes) -> tuple[GitHubCliErrorCode, str]:
    decoded = stderr.decode("utf-8", errors="replace").strip()
    excerpt = decoded[:_STDERR_EXCERPT_LIMIT_CHARS]
    if _HTTP_429_RE.search(decoded) or _RATE_LIMIT_RE.search(decoded):
        return "rate_limited", excerpt
    if _HTTP_404_RE.search(decoded):
        return "not_found", excerpt
    if _HTTP_ERROR_RE.search(decoded):
        return "http_error", excerpt
    return "unavailable", excerpt


def parse_github_json(raw: bytes | str) -> object:
    """Decode strict UTF-8 and parse unambiguous JSON rejecting duplicate keys."""

    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise GitHubCliError(
                "invalid",
                "GitHub CLI response is not valid UTF-8",
            ) from exc
    else:
        text = raw

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate provider field: {key!r}")
            result[key] = value
        return result

    try:
        return json.loads(text, object_pairs_hook=unique_object)
    except ValueError as exc:
        raise GitHubCliError(
            "invalid",
            "GitHub CLI did not return unambiguous JSON",
        ) from exc


def run_gh(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    stdout_limit_bytes: int = _DEFAULT_STDOUT_LIMIT_BYTES,
    stderr_limit_bytes: int = _DEFAULT_STDERR_LIMIT_BYTES,
    input_bytes: bytes | None = None,
    extra_env: Mapping[str, str] | None = None,
    environ: Mapping[str, str] | None = None,
    error_prefix: str = "github_cli",
    check: bool = True,
    execute: Callable[..., BoundedProcessResult] | None = None,
    stdout_sink: BinaryIO | None = None,
) -> BoundedProcessResult:
    """Execute ``gh`` under bounded streams, tree-kill, and scrubbed environment."""

    env = github_cli_environment(extra_env, environ=environ)
    command = _resolve_gh_command(args, env)
    runner = execute if execute is not None else _bounded_process.run_bounded_process
    kwargs: dict[str, Any] = {
        "cwd": cwd,
        "environment": env,
        "timeout_seconds": timeout_seconds,
        "stdout_limit_bytes": stdout_limit_bytes,
        "stderr_limit_bytes": stderr_limit_bytes,
        "error_prefix": error_prefix,
        "terminate_descendants": True,
        "trace": False,
    }
    if input_bytes is not None:
        kwargs["input_bytes"] = input_bytes
    if stdout_sink is not None:
        kwargs["stdout_sink"] = stdout_sink
    try:
        result = runner(command, **kwargs)
    except BoundedProcessError as exc:
        if exc.kind == "output_limit":
            raise GitHubCliError(
                "invalid",
                "GitHub CLI output exceeded bounded byte limit",
            ) from exc
        if exc.kind in {"timeout", "no_progress_timeout"}:
            raise GitHubCliError(
                "timeout",
                "GitHub CLI command timed out before completion",
            ) from exc
        raise GitHubCliError(
            "unavailable",
            "GitHub CLI command could not complete safely",
        ) from exc
    except OSError as exc:
        raise GitHubCliError(
            "unavailable",
            "GitHub CLI (gh) is unavailable or could not start",
        ) from exc
    if check and result.returncode != 0:
        code, excerpt = _classify_gh_failure(result.stderr)
        raise GitHubCliError(
            code,
            f"GitHub CLI failed with exit status {result.returncode}",
            returncode=result.returncode,
            stderr_excerpt=excerpt,
        )
    return result


def run_gh_json(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    stdout_limit_bytes: int = _DEFAULT_STDOUT_LIMIT_BYTES,
    stderr_limit_bytes: int = _DEFAULT_STDERR_LIMIT_BYTES,
    input_bytes: bytes | None = None,
    extra_env: Mapping[str, str] | None = None,
    environ: Mapping[str, str] | None = None,
    error_prefix: str = "github_cli",
    allow_404: bool = False,
    allow_empty: bool = False,
    execute: Callable[..., BoundedProcessResult] | None = None,
) -> object:
    """Execute ``gh`` and parse strict, duplicate-key-free UTF-8 JSON output."""

    try:
        result = run_gh(
            args,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            stdout_limit_bytes=stdout_limit_bytes,
            stderr_limit_bytes=stderr_limit_bytes,
            input_bytes=input_bytes,
            extra_env=extra_env,
            environ=environ,
            error_prefix=error_prefix,
            check=True,
            execute=execute,
        )
    except GitHubCliError as exc:
        if allow_404 and exc.code == "not_found":
            return None
        raise
    if allow_empty and not result.stdout.strip():
        return {}
    return parse_github_json(result.stdout)


__all__ = [
    "GitHubCliError",
    "GitHubCliErrorCode",
    "github_cli_environment",
    "parse_github_json",
    "run_gh",
    "run_gh_json",
]
