"""Tier 1 longitudinal SDLC performance ledger, bounded scope census, and sanitization.

Implements ADR 0089's durable per-project operator-state ledger
(``<LITAI_STATE_DIR>/projects/<project_id>/perf-ledger.ndjson``), deterministic
project-scope census, read-only projections over ``evidence_timing``,
``ActionNodeReceiptBoundary``, and ADR 0059 ``worker_telemetry``, and strict
zero-leakage Tier 2 release-snapshot sanitization.

All telemetry is strictly diagnostic and fail-soft: it never mutates content
identities, locks, receipts, or release admission verdicts.
"""

from __future__ import annotations

import json
import os
import platform as _platform
import re
import stat
import subprocess
import sys
from collections import Counter, deque
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from literate_ai._cache_lock import exclusive_cache_lock
from literate_ai._filesystem import (
    file_identity_matches,
    path_is_link_or_reparse,
    require_safe_directory,
    stat_is_link_or_reparse,
)
from literate_ai.adapters.user_paths import UserPathError, resolve_user_paths
from literate_ai.contracts.identity import canonical_identity
from literate_ai.version import DISTRIBUTION_VERSION

PROJECT_SCOPE_SNAPSHOT_SCHEMA = "literate-ai/project-scope-snapshot@1"
SDLC_PERFORMANCE_RECORD_SCHEMA = "literate-ai/sdlc-performance-record@1"
SDLC_RELEASE_PERFORMANCE_SNAPSHOT_SCHEMA = (
    "literate-ai/sdlc-release-performance-snapshot@1"
)
SDLC_PERFORMANCE_DIFF_SCHEMA = "literate-ai/sdlc-performance-diff@1"
HTML_PERFORMANCE_LONGITUDINAL_SCHEMA = (
    "urn:literate-ai:schema:v2:html-performance-longitudinal"
)

ATTRIBUTION_BUCKETS: tuple[str, ...] = (
    "litai_control_plane",
    "application_execution",
    "infrastructure_transport",
    "unattributed",
)
OPERATION_CLASSES: tuple[str, ...] = (
    "validate",
    "verify",
    "lock",
    "plan",
    "generate",
    "build",
    "test",
    "rebuild",
    "release-check",
    "custom",
)
CACHE_REGIMES: tuple[str, ...] = ("cold", "warm", "mixed", "unknown")
EXECUTION_TOPOLOGIES: tuple[str, ...] = ("local", "remote-worker", "ci-hosted", "mixed")
TERMINAL_STATES: tuple[str, ...] = ("passed", "failed", "cancelled", "incomplete")

COVERAGE_WARNING_THRESHOLD = 0.10
MAX_LEDGER_RECORD_BYTES = 262_144
MAX_LEDGER_FILE_BYTES = 32 * 1024 * 1024
MAX_LEDGER_READ_RECORDS = 10_000
_MAX_SCOPE_FILES = 50_000
_MAX_SCOPE_FILE_BYTES = 4 * 1024 * 1024

_IGNORED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "_build",
        "build",
        "dist",
        "target",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        "venv",
        ".tox",
        ".nox",
        ".next",
        ".cache",
    }
)

_EXTENSION_TO_LANGUAGE: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hh": "cpp",
    ".hpp": "cpp",
    ".hxx": "cpp",
    ".cu": "cuda",
    ".cuh": "cuda",
    ".ex": "elixir",
    ".exs": "elixir",
    ".erl": "erlang",
    ".hrl": "erlang",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".zig": "zig",
    ".swift": "swift",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".ps1": "powershell",
    ".cmd": "batch",
    ".bat": "batch",
    ".mk": "make",
    ".cmake": "cmake",
    ".bzl": "starlark",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".sql": "sql",
}

_FILENAME_TO_LANGUAGE: dict[str, str] = {
    "makefile": "make",
    "gnumakefile": "make",
    "cmakelists.txt": "cmake",
    "dockerfile": "dockerfile",
    "build": "starlark",
    "build.bazel": "starlark",
    "workspace": "starlark",
    "workspace.bazel": "starlark",
}

_CONTROL_PLANE_PREFIXES = (
    "cli.",
    "cli_",
    "project.",
    "project_",
    "validate",
    "verify",
    "lock",
    "plan",
    "discover",
    "authority",
    "custody",
    "receipt",
    "html",
    "render",
    "telemetry",
    "scope_census",
    "perf",
    "schema",
    "catalog",
    "impact",
    "docs",
    "index",
    "graph",
    "status",
    "doctor",
    "startup",
    "import",
    "hash",
    "input_walk",
    "dag.schedule",
    "dag_schedule",
)

_APPLICATION_EXECUTION_PREFIXES = (
    "build",
    "compile",
    "link",
    "test",
    "lint",
    "format",
    "generate",
    "model",
    "coding_cli",
    "cargo",
    "rustc",
    "bazel",
    "cmake",
    "mix",
    "npm",
    "pip",
    "go.",
    "go_",
    "zig",
    "swift",
    "pytest",
    "unittest",
    "make",
    "sample",
    "wheel",
    "package",
    "run",
    "exec",
)

_INFRASTRUCTURE_TRANSPORT_PREFIXES = (
    "worker.",
    "worker_",
    "ssh.",
    "ssh_",
    "transport",
    "provision",
    "lease",
    "upload",
    "download",
    "stage_upload",
    "stage_download",
    "artifact_upload",
    "artifact_download",
    "cas_transfer",
    "http_cache",
    "shared_cache",
    "ci_setup",
    "ci_queue",
    "ci.",
    "runner_setup",
    "runner_queue",
    "network",
)

_SAFE_STAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SAFE_VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}$")
_PLATFORM_CELL_RE = re.compile(r"^[a-z0-9-]+/[a-z0-9_-]+$")
_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")

# Zero-leakage Tier 2 sanitization patterns (ADR 0089 Section 2.2)
_FORBIDDEN_SANITIZATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "absolute_posix_path",
        re.compile(
            r"(?:^|[\s'\"=:(])/(?:Users|home|var|tmp|etc|opt|private|root|usr|mnt|Volumes|srv|proc)/"
        ),
    ),
    (
        "windows_absolute_path",
        re.compile(r"(?:^|[\s'\"=:(])[A-Za-z]:[\\/]|\\\\[A-Za-z0-9._-]+\\"),
    ),
    (
        "email_or_user_at_host",
        re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    ),
    (
        "user_at_local_host",
        re.compile(r"\b[a-z_][a-z0-9._-]{0,31}@[a-z0-9][a-z0-9.-]*\b"),
    ),
    (
        "ipv4_address",
        re.compile(
            r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"
        ),
    ),
    (
        "hostname_fqdn",
        re.compile(
            r"\b[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.(?:local|internal|corp|lan|home|arpa|com|net|org|io|dev|edu|gov)\b"
        ),
    ),
    (
        "url_scheme",
        re.compile(r"\b(?:https?|ssh|ftp|file)://", re.IGNORECASE),
    ),
    (
        "secret_token",
        re.compile(
            r"(?:ghp_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|sk-[A-Za-z0-9]{10,}|"
            r"nvapi-[A-Za-z0-9_-]{10,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|"
            r"-----BEGIN [A-Z ]+PRIVATE KEY-----|Bearer\s+[A-Za-z0-9._-]{8,}|"
            r"\b(?:password|secret|api_key|apikey|access_token)\s*[:=]\s*\S+)",
            re.IGNORECASE,
        ),
    ),
)

_SCOPE_CENSUS_CACHE: dict[tuple[str, str], dict[str, Any]] = {}


class PerfLedgerError(ValueError):
    """Typed error for longitudinal performance telemetry contracts."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class PerfSanitizationError(PerfLedgerError):
    """Raised when a Tier 2 snapshot violates zero-leakage sanitization rules."""


def host_platform_cell() -> str:
    """Return the canonical closed-vocabulary ``os/arch`` cell for this host."""

    if os.name == "nt":
        os_name = "windows"
    elif sys.platform == "darwin":
        os_name = "darwin"
    elif sys.platform.startswith("linux"):
        os_name = "linux"
    elif sys.platform.startswith("freebsd"):
        os_name = "freebsd"
    else:
        os_name = (
            re.sub(r"[^a-z0-9-]+", "-", sys.platform.lower()).strip("-") or "posix"
        )

    raw_arch = _platform.machine().lower()
    if raw_arch in {"amd64", "x86_64", "x64"}:
        arch = "x86_64"
    elif raw_arch in {"arm64", "aarch64"}:
        arch = "arm64"
    else:
        arch = re.sub(r"[^a-z0-9_-]+", "-", raw_arch).strip("-") or "unknown"
    return f"{os_name}/{arch}"


def classify_stage_bucket(stage: str, explicit_bucket: str | None = None) -> str:
    """Assign a stage to exactly one of the four mutually exclusive buckets."""

    if explicit_bucket is not None:
        if explicit_bucket in ATTRIBUTION_BUCKETS:
            return explicit_bucket
        return "unattributed"
    normalized = str(stage or "").strip().lower()
    if not normalized:
        return "unattributed"
    if normalized.startswith(_INFRASTRUCTURE_TRANSPORT_PREFIXES):
        return "infrastructure_transport"
    if normalized.startswith(_CONTROL_PLANE_PREFIXES):
        return "litai_control_plane"
    if normalized.startswith(_APPLICATION_EXECUTION_PREFIXES):
        return "application_execution"
    return "unattributed"


def sanitize_stage_id(stage: str) -> str:
    """Normalize a stage name to a safe non-leaking stage_id token."""

    cleaned = re.sub(r"[^A-Za-z0-9._:/-]+", "_", str(stage or "").strip())
    cleaned = cleaned.strip("_:/-.")
    if not cleaned or not _SAFE_STAGE_RE.fullmatch(cleaned):
        return "stage"
    return cleaned[:128]


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_git_revision(project_root: Path) -> tuple[str | None, bool, str | None]:
    """Read (commit_sha, dirty, tree_sha) best-effort without failing."""

    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD", "HEAD^{tree}"],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if head.returncode != 0:
            return None, False, None
        lines = [line.strip() for line in head.stdout.splitlines() if line.strip()]
        commit_sha = lines[0] if lines and _COMMIT_SHA_RE.fullmatch(lines[0]) else None
        tree_sha = (
            lines[1] if len(lines) > 1 and _COMMIT_SHA_RE.fullmatch(lines[1]) else None
        )
        status = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        dirty = status.returncode != 0 or bool(status.stdout.strip())
        return commit_sha, dirty, tree_sha
    except (OSError, subprocess.SubprocessError):
        return None, False, None


def _language_for_path(path: Path) -> str | None:
    lower_name = path.name.lower()
    if lower_name in _FILENAME_TO_LANGUAGE:
        return _FILENAME_TO_LANGUAGE[lower_name]
    suffix = path.suffix.lower()
    return _EXTENSION_TO_LANGUAGE.get(suffix)


def _count_file_lines(path: Path) -> int:
    try:
        st = path.lstat()
        if (
            stat_is_link_or_reparse(st)
            or not stat.S_ISREG(st.st_mode)
            or st.st_size > _MAX_SCOPE_FILE_BYTES
        ):
            return 0
        raw = path.read_bytes()
        if b"\x00" in raw[:4096]:
            return 0
        if not raw:
            return 0
        return raw.count(b"\n") + (0 if raw.endswith(b"\n") else 1)
    except OSError:
        return 0


def _scan_project_files(
    project_root: Path,
    *,
    excluded_roots: tuple[Path, ...] = (),
) -> tuple[dict[str, dict[str, int]], int, int, int, int, int]:
    """Bounded deterministic walk returning LOC by language and authority counts."""

    root = project_root.resolve()
    excluded = tuple(path.resolve() for path in excluded_roots)
    loc_by_language: dict[str, dict[str, int]] = {}
    total_source_files = 0
    total_loc = 0
    component_count = 0
    authority_doc_count = 0
    authority_doc_bytes = 0
    seen_files = 0

    for current, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            if dirname in _IGNORED_DIRS:
                continue
            candidate = current_path / dirname
            if path_is_link_or_reparse(candidate):
                continue
            try:
                resolved_candidate = candidate.resolve()
            except OSError:
                continue
            if any(
                resolved_candidate == ex or resolved_candidate.is_relative_to(ex)
                for ex in excluded
            ):
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            seen_files += 1
            if seen_files > _MAX_SCOPE_FILES:
                break
            file_path = current_path / filename
            try:
                st = file_path.lstat()
            except OSError:
                continue
            if stat_is_link_or_reparse(st) or not stat.S_ISREG(st.st_mode):
                continue

            if filename == "component.md":
                component_count += 1
            if filename.endswith(".md") or filename in {
                "literate.project.json",
                "literate.release.json",
            }:
                authority_doc_count += 1
                authority_doc_bytes += int(st.st_size)

            language = _language_for_path(file_path)
            if language is None:
                continue
            lines = _count_file_lines(file_path)
            bucket = loc_by_language.setdefault(language, {"files": 0, "lines": 0})
            bucket["files"] += 1
            bucket["lines"] += lines
            total_source_files += 1
            total_loc += lines
        if seen_files > _MAX_SCOPE_FILES:
            break

    sorted_loc = {key: loc_by_language[key] for key in sorted(loc_by_language)}
    return (
        sorted_loc,
        total_source_files,
        total_loc,
        component_count,
        authority_doc_count,
        authority_doc_bytes,
    )


def build_project_scope_snapshot(
    *,
    loc_by_language: Mapping[str, Mapping[str, int]],
    component_count: int,
    authority_doc_count: int,
    authority_doc_bytes: int,
    action_dag_nodes: int | None = None,
    action_dag_edges: int | None = None,
    selected_flavors: Sequence[str] = (),
    target_platform_matrix: Sequence[str] = (),
    test_modules_declared: int | None = None,
    test_modules_executed: int | None = None,
    test_cases_executed: int | None = None,
    cache_regime: str = "unknown",
    cache_hits: int | None = None,
    cache_misses: int | None = None,
) -> dict[str, Any]:
    """Construct a canonical ``literate-ai/project-scope-snapshot@1`` payload."""

    if cache_regime not in CACHE_REGIMES:
        raise PerfLedgerError(
            "perf.invalid_cache_regime", f"unsupported cache_regime {cache_regime!r}"
        )
    normalized_loc: dict[str, dict[str, int]] = {}
    total_files = 0
    total_lines = 0
    for language in sorted(loc_by_language):
        entry = loc_by_language[language]
        if isinstance(entry, int):
            lines = max(0, int(entry))
            files = 1 if lines > 0 else 0
        else:
            files = max(0, int(entry["files"]))
            lines = max(0, int(entry["lines"]))
        normalized_loc[str(language)] = {"files": files, "lines": lines}
        total_files += files
        total_lines += lines

    flavors = sorted({str(item) for item in selected_flavors if str(item)})
    matrix = sorted({str(item) for item in target_platform_matrix if str(item)})
    if not matrix:
        matrix = [host_platform_cell()]

    hit_ratio: float | None = None
    if cache_hits is not None and cache_misses is not None:
        total_lookups = int(cache_hits) + int(cache_misses)
        if total_lookups > 0:
            hit_ratio = round(int(cache_hits) / total_lookups, 6)

    payload_without_digest: dict[str, Any] = {
        "schema": PROJECT_SCOPE_SNAPSHOT_SCHEMA,
        "loc_by_language": normalized_loc,
        "total_source_files": total_files,
        "total_loc": total_lines,
        "component_count": max(0, int(component_count)),
        "authority_doc_count": max(0, int(authority_doc_count)),
        "authority_doc_bytes": max(0, int(authority_doc_bytes)),
        "action_dag_nodes": (
            None if action_dag_nodes is None else max(0, int(action_dag_nodes))
        ),
        "action_dag_edges": (
            None if action_dag_edges is None else max(0, int(action_dag_edges))
        ),
        "selected_flavors": flavors,
        "flavor_count": len(flavors),
        "target_platform_matrix": matrix,
        "target_matrix_cells": len(matrix),
        "test_modules_declared": (
            None
            if test_modules_declared is None
            else max(0, int(test_modules_declared))
        ),
        "test_modules_executed": (
            None
            if test_modules_executed is None
            else max(0, int(test_modules_executed))
        ),
        "test_cases_executed": (
            None if test_cases_executed is None else max(0, int(test_cases_executed))
        ),
        "cache_regime": cache_regime,
        "cache_hits": None if cache_hits is None else max(0, int(cache_hits)),
        "cache_misses": None if cache_misses is None else max(0, int(cache_misses)),
        "cache_hit_ratio": hit_ratio,
    }
    digest_basis = {
        key: value
        for key, value in payload_without_digest.items()
        if key != "cache_hit_ratio"
    }
    scope_digest = canonical_identity(digest_basis).uri
    return {**payload_without_digest, "scope_digest": scope_digest}


def collect_project_scope_snapshot(
    project_root: Path,
    *,
    build_root: Path | None = None,
    action_dag_nodes: int | None = None,
    action_dag_edges: int | None = None,
    selected_flavors: Sequence[str] | None = None,
    target_platform_matrix: Sequence[str] | None = None,
    test_modules_declared: int | None = None,
    test_modules_executed: int | None = None,
    test_cases_executed: int | None = None,
    cache_regime: str = "unknown",
    cache_hits: int | None = None,
    cache_misses: int | None = None,
) -> dict[str, Any]:
    """Collect a bounded, deterministic ``project-scope-snapshot@1`` for a project."""

    resolved = Path(project_root).resolve()
    commit_sha, dirty, tree_sha = _safe_git_revision(resolved)
    cache_key = (str(resolved), tree_sha) if (not dirty and tree_sha) else None

    if cache_key is not None and cache_key in _SCOPE_CENSUS_CACHE:
        base = _SCOPE_CENSUS_CACHE[cache_key]
    else:
        excluded: list[Path] = []
        if build_root is not None:
            excluded.append(Path(build_root))
        (
            loc_by_language,
            _files,
            _loc,
            component_count,
            authority_doc_count,
            authority_doc_bytes,
        ) = _scan_project_files(resolved, excluded_roots=tuple(excluded))
        discovered_flavors: list[str] = []
        try:
            from literate_ai.projects import discover_project

            loaded = discover_project(resolved)
            if loaded is not None:
                discovered_flavors = sorted(
                    {
                        str(item)
                        for item in getattr(
                            loaded.definition, "default_flavor_selectors", ()
                        )
                        if str(item)
                    }
                )
        except Exception:
            discovered_flavors = []
        base = {
            "loc_by_language": loc_by_language,
            "component_count": component_count,
            "authority_doc_count": authority_doc_count,
            "authority_doc_bytes": authority_doc_bytes,
            "selected_flavors": discovered_flavors,
        }
        if cache_key is not None:
            if len(_SCOPE_CENSUS_CACHE) >= 64:
                _SCOPE_CENSUS_CACHE.clear()
            _SCOPE_CENSUS_CACHE[cache_key] = base

    flavors = (
        tuple(selected_flavors)
        if selected_flavors is not None
        else tuple(base["selected_flavors"])
    )
    matrix = (
        tuple(target_platform_matrix)
        if target_platform_matrix is not None
        else (host_platform_cell(),)
    )
    return build_project_scope_snapshot(
        loc_by_language=base["loc_by_language"],
        component_count=int(base["component_count"]),
        authority_doc_count=int(base["authority_doc_count"]),
        authority_doc_bytes=int(base["authority_doc_bytes"]),
        action_dag_nodes=action_dag_nodes,
        action_dag_edges=action_dag_edges,
        selected_flavors=flavors,
        target_platform_matrix=matrix,
        test_modules_declared=test_modules_declared,
        test_modules_executed=test_modules_executed,
        test_cases_executed=test_cases_executed,
        cache_regime=cache_regime,
        cache_hits=cache_hits,
        cache_misses=cache_misses,
    )


def project_dag_timing_summary(boundaries: Sequence[Any]) -> dict[str, Any]:
    """Read-only projection over completed ``ActionNodeReceiptBoundary`` records.

    Never mutates any boundary object, field, or identity digest.
    """

    cache_hits = 0
    cache_misses = 0
    stage_totals: dict[tuple[str, str], dict[str, int]] = {}
    events: list[tuple[int, int, tuple[str, str]]] = []
    for boundary in boundaries:
        action = str(getattr(boundary, "kind", "custom"))
        cache_source = str(getattr(boundary, "cache_source", "executed"))
        started_ns = int(getattr(boundary, "started_at_ns", 0))
        finished_ns = int(getattr(boundary, "finished_at_ns", started_ns))
        is_hit = cache_source != "executed"
        if is_hit:
            cache_hits += 1
        else:
            cache_misses += 1
        stage_id = sanitize_stage_id(f"dag.{action}")
        bucket = "litai_control_plane" if is_hit else classify_stage_bucket(action)
        key = (stage_id, bucket)
        row = stage_totals.setdefault(
            key, {"wall_ns": 0, "count": 0, "cache_hits": 0, "cache_misses": 0}
        )
        if finished_ns > started_ns:
            events.extend(((started_ns, 1, key), (finished_ns, -1, key)))
        row["count"] += 1
        if is_hit:
            row["cache_hits"] += 1
        else:
            row["cache_misses"] += 1

    active: Counter[tuple[str, str]] = Counter()
    previous_ns = 0
    for timestamp_ns, change, key in sorted(events):
        # Count simultaneous work in the same stage once. Where different
        # stages overlap, leave the interval unassigned to either stage.
        if len(active) == 1:
            stage_totals[next(iter(active))]["wall_ns"] += timestamp_ns - previous_ns
        active[key] += change
        if not active[key]:
            del active[key]
        previous_ns = timestamp_ns

    if cache_hits > 0 and cache_misses == 0:
        regime = "warm"
    elif cache_misses > 0 and cache_hits == 0:
        regime = "cold"
    elif cache_hits > 0 and cache_misses > 0:
        regime = "mixed"
    else:
        regime = "unknown"

    stages = [
        {
            "stage_id": stage_id,
            "bucket": bucket,
            "wall_ms": round(stats["wall_ns"] / 1_000_000),
            "envelope_ms": None,
            "count": stats["count"],
            "cache_hits": stats["cache_hits"],
            "cache_misses": stats["cache_misses"],
        }
        for (stage_id, bucket), stats in sorted(stage_totals.items())
    ]
    return {
        "action_dag_nodes": len(boundaries),
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "cache_regime": regime,
        "stages": stages,
    }


def project_evidence_timing_summary(
    timing_summary: Mapping[str, Any],
) -> dict[str, Any]:
    """Extract read-only timing & defect fields from ``evidence_timing`` output."""

    def _to_ms(value: object) -> int | None:
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and value >= 0
        ):
            return round(float(value) * 1000)
        return None

    defect_codes = (
        item.get("code", "timing_defect") if isinstance(item, Mapping) else item
        for item in timing_summary.get("issues") or ()
    )
    issues = [
        re.sub(r"[^a-z0-9._:-]+", "_", str(item).lower()).strip("_") or "timing_defect"
        for item in defect_codes
        if str(item).strip()
    ]
    return {
        "elapsed_ms": _to_ms(timing_summary.get("elapsed_seconds")),
        "critical_path_ms": _to_ms(timing_summary.get("critical_path_seconds")),
        "runner_envelope_ms": _to_ms(timing_summary.get("runner_seconds")),
        "timing_issues": issues,
    }


def project_worker_telemetry_summary(observation: Any) -> dict[str, Any] | None:
    """Project an optional ADR 0059 worker telemetry observation into a rollup.

    Absent or unsupported counters remain ``None`` with an explicit ``reason``
    rather than fabricated zeros.
    """

    if observation is None:
        return None
    raw = observation.to_dict() if hasattr(observation, "to_dict") else observation
    if not isinstance(raw, Mapping):
        return None
    if raw.get("schema") == "literate-ai/worker-telemetry-observation@1":
        metrics = {
            item["name"]: item
            for item in raw.get("metrics", ())
            if isinstance(item, Mapping) and isinstance(item.get("name"), str)
        }
        disk_read = metrics.get("disk-read-bytes", {})
        disk_written = metrics.get("disk-written-bytes", {})
        disk_scopes = {item.get("scope") for item in (disk_read, disk_written) if item}
        scope = {
            "process-subtree": "process-tree",
            "worker-host": "host-shared",
        }.get(disk_scopes.pop() if len(disk_scopes) == 1 else None, "unavailable")

        # ADR 0059 provides total CPU time and current memory. Neither is a
        # user/system CPU split or peak RSS, so those fields stay absent.
        raw = {
            "scope": scope,
            "status": "partial"
            if scope != "unavailable"
            and any(
                item.get("status") == "measured" for item in (disk_read, disk_written)
            )
            else "unavailable",
            "reason": "worker_observation_has_limited_counters",
            "io_read_bytes": disk_read.get("value")
            if scope != "unavailable" and disk_read.get("status") == "measured"
            else None,
            "io_write_bytes": disk_written.get("value")
            if scope != "unavailable" and disk_written.get("status") == "measured"
            else None,
        }
    scope = str(raw.get("scope", "unavailable"))
    if scope not in {"process-tree", "host-shared", "cgroup", "unavailable"}:
        scope = "unavailable"
    status = str(raw.get("status", "unavailable"))
    if status not in {"observed", "partial", "unavailable"}:
        status = "unavailable"

    def _opt_nonneg_int(key: str) -> int | None:
        value = raw.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
        return None

    raw_reason = raw.get("reason")
    reason: str | None = None
    if isinstance(raw_reason, str) and raw_reason.strip():
        reason = sanitize_stage_id(raw_reason)

    return {
        "scope": scope,
        "status": status,
        "cpu_user_ms": _opt_nonneg_int("cpu_user_ms"),
        "cpu_system_ms": _opt_nonneg_int("cpu_system_ms"),
        "max_rss_bytes": _opt_nonneg_int("max_rss_bytes"),
        "io_read_bytes": _opt_nonneg_int("io_read_bytes"),
        "io_write_bytes": _opt_nonneg_int("io_write_bytes"),
        "reason": reason,
    }


def _reconcile_mutually_exclusive_buckets(
    elapsed_ms: int,
    raw_buckets: Mapping[str, int],
) -> dict[str, int]:
    """Ensure the four attribution buckets are non-negative and sum to elapsed_ms."""

    total = max(0, int(elapsed_ms))
    if total == 0:
        return {bucket: 0 for bucket in ATTRIBUTION_BUCKETS}

    explicit_attributed = {
        bucket: max(0, int(raw_buckets.get(bucket, 0)))
        for bucket in ATTRIBUTION_BUCKETS
        if bucket != "unattributed"
    }
    explicit_unattributed = max(0, int(raw_buckets.get("unattributed", 0)))
    attributed_sum = sum(explicit_attributed.values())

    if attributed_sum + explicit_unattributed <= total:
        residual = total - attributed_sum
        return {
            **explicit_attributed,
            "unattributed": residual,
        }

    # Overlapping parallel stage durations exceeded union wall time: scale
    # proportionally while preserving exact integer sum == elapsed_ms.
    denom = attributed_sum + explicit_unattributed
    scaled: dict[str, int] = {}
    remainders: list[tuple[float, str]] = []
    all_raw = {**explicit_attributed, "unattributed": explicit_unattributed}
    running = 0
    for bucket in ATTRIBUTION_BUCKETS:
        exact = (all_raw[bucket] * total) / denom
        floored = int(exact)
        scaled[bucket] = floored
        running += floored
        remainders.append((exact - floored, bucket))
    for _frac, bucket in sorted(remainders, key=lambda item: (-item[0], item[1]))[
        : total - running
    ]:
        scaled[bucket] += 1
    return scaled


def build_sdlc_performance_record(
    *,
    project_id: str,
    run_id: str,
    operation_class: str,
    scope: Mapping[str, Any],
    elapsed_ms: int,
    stages: Sequence[Mapping[str, Any]] = (),
    recorded_at: str | None = None,
    litai_version: str = DISTRIBUTION_VERSION,
    git_commit: str | None = None,
    git_dirty: bool = False,
    release_version: str | None = None,
    platform_cell: str | None = None,
    execution_topology: str = "local",
    terminal_state: str = "passed",
    critical_path_ms: int | None = None,
    runner_envelope_ms: int | None = None,
    timing_issues: Sequence[str] = (),
    worker_summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a schema-conformant ``literate-ai/sdlc-performance-record@1`` dict."""

    if not _SAFE_ID_RE.fullmatch(project_id):
        raise PerfLedgerError(
            "perf.invalid_project_id", f"invalid project_id {project_id!r}"
        )
    if not _SAFE_ID_RE.fullmatch(run_id):
        raise PerfLedgerError("perf.invalid_run_id", f"invalid run_id {run_id!r}")
    if operation_class not in OPERATION_CLASSES:
        raise PerfLedgerError(
            "perf.invalid_operation_class",
            f"unsupported operation_class {operation_class!r}",
        )
    if execution_topology not in EXECUTION_TOPOLOGIES:
        raise PerfLedgerError(
            "perf.invalid_topology",
            f"unsupported execution_topology {execution_topology!r}",
        )
    if terminal_state not in TERMINAL_STATES:
        raise PerfLedgerError(
            "perf.invalid_terminal_state",
            f"unsupported terminal_state {terminal_state!r}",
        )
    resolved_cell = platform_cell or host_platform_cell()
    if not _PLATFORM_CELL_RE.fullmatch(resolved_cell):
        raise PerfLedgerError(
            "perf.invalid_platform_cell", f"invalid platform_cell {resolved_cell!r}"
        )
    if git_commit is not None and not _COMMIT_SHA_RE.fullmatch(git_commit):
        git_commit = None

    normalized_stages: list[dict[str, Any]] = []
    raw_buckets = {bucket: 0 for bucket in ATTRIBUTION_BUCKETS}
    for item in stages[:512]:
        stage_id = sanitize_stage_id(str(item.get("stage_id", "stage")))
        explicit_bucket = item.get("bucket")
        bucket = classify_stage_bucket(
            stage_id,
            None if explicit_bucket is None else str(explicit_bucket),
        )
        wall_ms = max(0, int(item.get("wall_ms", 0)))
        envelope_raw = item.get("envelope_ms")
        envelope_ms = None if envelope_raw is None else max(0, int(envelope_raw))
        count = max(1, int(item.get("count", 1)))
        hits_raw = item.get("cache_hits")
        misses_raw = item.get("cache_misses")
        normalized_stages.append(
            {
                "stage_id": stage_id,
                "bucket": bucket,
                "wall_ms": wall_ms,
                "envelope_ms": envelope_ms,
                "count": count,
                "cache_hits": None if hits_raw is None else max(0, int(hits_raw)),
                "cache_misses": None if misses_raw is None else max(0, int(misses_raw)),
            }
        )
        raw_buckets[bucket] += wall_ms

    elapsed = max(0, int(elapsed_ms))
    attribution_ms = _reconcile_mutually_exclusive_buckets(elapsed, raw_buckets)
    unattributed_ratio = (
        0.0 if elapsed == 0 else round(attribution_ms["unattributed"] / elapsed, 6)
    )
    coverage_warning = unattributed_ratio > COVERAGE_WARNING_THRESHOLD

    clean_issues = [
        re.sub(r"[^a-z0-9._:-]+", "_", str(code).lower()).strip("_") or "timing_defect"
        for code in timing_issues[:128]
        if str(code).strip()
    ]

    return {
        "schema": SDLC_PERFORMANCE_RECORD_SCHEMA,
        "project_id": project_id,
        "run_id": run_id,
        "recorded_at": recorded_at or _utc_now(),
        "litai_version": litai_version,
        "git_commit": git_commit,
        "git_dirty": bool(git_dirty),
        "release_version": (
            release_version
            if release_version and _SAFE_VERSION_RE.fullmatch(release_version)
            else None
        ),
        "operation_class": operation_class,
        "platform_cell": resolved_cell,
        "execution_topology": execution_topology,
        "terminal_state": terminal_state,
        "scope": dict(scope),
        "elapsed_ms": elapsed,
        "critical_path_ms": (
            None if critical_path_ms is None else max(0, int(critical_path_ms))
        ),
        "runner_envelope_ms": (
            None if runner_envelope_ms is None else max(0, int(runner_envelope_ms))
        ),
        "attribution_ms": attribution_ms,
        "unattributed_ratio": unattributed_ratio,
        "coverage_warning": coverage_warning,
        "timing_issues": clean_issues,
        "stages": normalized_stages,
        "worker_summary": (
            None
            if worker_summary is None
            else project_worker_telemetry_summary(worker_summary)
        ),
    }


def _safe_project_state_directory(
    project_id: str,
    *,
    project_root: Path | None = None,
    build_root: Path | None = None,
) -> Path:
    """Resolve ``<LITAI_STATE_DIR>/projects/<project_id>`` with strict custody."""

    user_paths = resolve_user_paths()
    configured_state = Path(user_paths.state_root)
    if path_is_link_or_reparse(configured_state):
        raise OSError("performance state root cannot be redirected")
    state = configured_state.parent.resolve() / configured_state.name
    relative_project = Path(user_paths.project_state_directory(project_id)).relative_to(
        configured_state
    )
    directory = state / relative_project
    resolved_directory = directory.resolve()
    if project_root is not None and resolved_directory.is_relative_to(
        Path(project_root).resolve()
    ):
        raise OSError("performance ledger state overlaps the project root")
    if build_root is not None and resolved_directory.is_relative_to(
        Path(build_root).resolve()
    ):
        raise OSError("performance ledger state overlaps the object root")
    return directory


def perf_ledger_path(
    project_id: str,
    *,
    project_root: Path | None = None,
    build_root: Path | None = None,
) -> Path:
    """Return the Tier 1 ledger path after custody validation."""

    return (
        _safe_project_state_directory(
            project_id, project_root=project_root, build_root=build_root
        )
        / "perf-ledger.ndjson"
    )


def perf_snapshots_directory(
    project_id: str,
    *,
    project_root: Path | None = None,
    build_root: Path | None = None,
) -> Path:
    """Return the Tier 2 release snapshots directory after custody validation."""

    return (
        _safe_project_state_directory(
            project_id, project_root=project_root, build_root=build_root
        )
        / "perf-snapshots"
    )


def _rotate_ledger_if_oversized(
    ledger_path: Path, max_file_bytes: int, incoming_bytes: int
) -> None:
    try:
        st = ledger_path.lstat()
    except FileNotFoundError:
        return
    if stat_is_link_or_reparse(st) or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise OSError("performance ledger leaf is not a regular file")
    if st.st_size == 0 or st.st_size + incoming_bytes <= max_file_bytes:
        return
    archived = ledger_path.with_name("perf-ledger.1.ndjson")
    if archived.exists() or archived.is_symlink():
        arch_st = archived.lstat()
        if (
            stat_is_link_or_reparse(arch_st)
            or not stat.S_ISREG(arch_st.st_mode)
            or arch_st.st_nlink != 1
        ):
            raise OSError("archived performance ledger is not a regular file")
    os.replace(ledger_path, archived)


def append_perf_ledger_record(
    record: Mapping[str, Any],
    *,
    project_root: Path | None = None,
    build_root: Path | None = None,
    max_file_bytes: int = MAX_LEDGER_FILE_BYTES,
) -> bool:
    """Append one ``sdlc-performance-record@1`` line to Tier 1 state (fail-soft).

    Returns ``True`` when written, ``False`` on any custody, permission, or I/O
    refusal without raising to fail the observed command.
    """

    try:
        project_id = str(record.get("project_id", ""))
        if not _SAFE_ID_RE.fullmatch(project_id):
            return False
        if record.get("schema") != SDLC_PERFORMANCE_RECORD_SCHEMA:
            return False
        serialized = (
            json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        if len(serialized) > MAX_LEDGER_RECORD_BYTES:
            return False
        ledger_path = perf_ledger_path(
            project_id, project_root=project_root, build_root=build_root
        )
        with exclusive_cache_lock(ledger_path.with_suffix(".lock"), timeout_seconds=1):
            _rotate_ledger_if_oversized(
                ledger_path, min(max_file_bytes, MAX_LEDGER_FILE_BYTES), len(serialized)
            )
            flags = (
                os.O_WRONLY
                | os.O_APPEND
                | os.O_CREAT
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_NONBLOCK", 0)
                | getattr(os, "O_BINARY", 0)
            )
            descriptor = os.open(ledger_path, flags, 0o600)
            with os.fdopen(descriptor, "ab") as handle:
                observed = os.fstat(handle.fileno())
                current = ledger_path.lstat()
                require_safe_directory(ledger_path.parent)
                if (
                    stat_is_link_or_reparse(current)
                    or not stat.S_ISREG(observed.st_mode)
                    or observed.st_nlink != 1
                    or not file_identity_matches(
                        ledger_path, current, handle.fileno(), observed
                    )
                ):
                    return False
                handle.write(serialized)
        return True
    except (OSError, UserPathError, RuntimeError, ValueError, TypeError):
        return False


def _read_ndjson_file(path: Path, limit: int) -> list[dict[str, Any]]:
    if not path.exists() or path.is_symlink():
        return []
    try:
        st = path.lstat()
        if stat_is_link_or_reparse(st) or not stat.S_ISREG(st.st_mode):
            return []
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0)
        )
        with os.fdopen(os.open(path, flags), "rb") as handle:
            observed = os.fstat(handle.fileno())
            require_safe_directory(path.parent)
            if (
                not stat.S_ISREG(observed.st_mode)
                or observed.st_nlink != 1
                or not file_identity_matches(path, st, handle.fileno(), observed)
            ):
                return []
            offset = max(0, observed.st_size - MAX_LEDGER_FILE_BYTES)
            handle.seek(offset)
            content = handle.read(MAX_LEDGER_FILE_BYTES)
        if offset:
            content = content.partition(b"\n")[2]
    except OSError:
        return []
    records: deque[dict[str, Any]] = deque(maxlen=limit)
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except (UnicodeDecodeError, json.JSONDecodeError):
            # Resilient to truncated/corrupt trailing lines (ADR 0089 Section 2.1).
            continue
        if (
            isinstance(parsed, dict)
            and parsed.get("schema") == SDLC_PERFORMANCE_RECORD_SCHEMA
        ):
            records.append(parsed)
    return list(records)


def read_perf_ledger_records(
    project_id: str,
    *,
    project_root: Path | None = None,
    build_root: Path | None = None,
    limit: int = MAX_LEDGER_READ_RECORDS,
) -> list[dict[str, Any]]:
    """Read bounded Tier 1 records for ``project_id`` across rotation boundaries."""
    limit = min(limit, MAX_LEDGER_READ_RECORDS)
    if limit <= 0:
        return []

    try:
        ledger_path = perf_ledger_path(
            project_id, project_root=project_root, build_root=build_root
        )
    except (OSError, UserPathError, RuntimeError):
        return []
    archived = ledger_path.with_name("perf-ledger.1.ndjson")
    combined = _read_ndjson_file(archived, limit) + _read_ndjson_file(
        ledger_path, limit
    )
    if len(combined) > limit:
        return combined[-limit:]
    return combined


def read_perf_release_snapshots(
    project_id: str,
    *,
    project_root: Path | None = None,
    build_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Read validated Tier 2 release snapshots stored for ``project_id``."""

    try:
        directory = perf_snapshots_directory(
            project_id, project_root=project_root, build_root=build_root
        )
    except (OSError, UserPathError, RuntimeError):
        return []
    if not directory.is_dir() or path_is_link_or_reparse(directory):
        return []
    snapshots: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            st = path.lstat()
            if stat_is_link_or_reparse(st) or not stat.S_ISREG(st.st_mode):
                continue
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if (
            isinstance(parsed, dict)
            and parsed.get("schema") == SDLC_RELEASE_PERFORMANCE_SNAPSHOT_SCHEMA
        ):
            snapshots.append(parsed)
    return snapshots


@lru_cache(maxsize=8)
def _schema_validator(definition_key: str) -> Any:
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012

    from literate_ai.schema_catalog import schema_path

    raw = json.loads(
        schema_path(
            "sdlc-performance-ledger.schema.json", catalog_version="v2"
        ).read_text(encoding="utf-8")
    )
    resource = Resource.from_contents(raw, default_specification=DRAFT202012)
    registry = Registry().with_resource(raw["$id"], resource)
    for sub in raw.get("$defs", {}).values():
        if isinstance(sub, dict) and "$id" in sub:
            registry = registry.with_resource(
                sub["$id"],
                Resource.from_contents(sub, default_specification=DRAFT202012),
            )
    return Draft202012Validator(raw["$defs"][definition_key], registry=registry)


def validate_perf_contract(document: Mapping[str, Any], definition_key: str) -> None:
    """Validate one ADR 0089 payload against its strict v2 JSON Schema."""

    from jsonschema import ValidationError

    try:
        _schema_validator(definition_key).validate(dict(document))
    except ValidationError as exc:
        raise PerfLedgerError(
            "perf.schema_validation_failed",
            f"invalid {definition_key}: {exc.message}",
        ) from exc


def verify_snapshot_sanitization(snapshot: Mapping[str, Any]) -> None:
    """Fail closed if a Tier 2 snapshot leaks hostnames, paths, users, or secrets."""

    if snapshot.get("sanitization_verified") is not True:
        raise PerfSanitizationError(
            "perf.sanitization_unverified",
            "Tier 2 snapshot must declare sanitization_verified: true",
        )
    validate_perf_contract(snapshot, "sdlc_release_performance_snapshot")

    def _walk(value: Any, path: str) -> None:
        if isinstance(value, str):
            # Allow exact schema identifiers without false positives.
            if (
                value == SDLC_RELEASE_PERFORMANCE_SNAPSHOT_SCHEMA
                or value == PROJECT_SCOPE_SNAPSHOT_SCHEMA
            ):
                return
            for reason, pattern in _FORBIDDEN_SANITIZATION_PATTERNS:
                if pattern.search(value):
                    raise PerfSanitizationError(
                        "perf.sanitization_failed",
                        f"Tier 2 snapshot failed zero-leakage check "
                        f"({reason}) at {path}",
                    )
            return
        if isinstance(value, Mapping):
            for key, item in value.items():
                _walk(str(key), f"{path}.{key}")
                _walk(item, f"{path}.{key}")
        elif isinstance(value, (list, tuple)):
            for idx, item in enumerate(value):
                _walk(item, f"{path}[{idx}]")

    _walk(snapshot, "$")


__all__ = [
    "ATTRIBUTION_BUCKETS",
    "CACHE_REGIMES",
    "COVERAGE_WARNING_THRESHOLD",
    "EXECUTION_TOPOLOGIES",
    "HTML_PERFORMANCE_LONGITUDINAL_SCHEMA",
    "MAX_LEDGER_FILE_BYTES",
    "MAX_LEDGER_READ_RECORDS",
    "MAX_LEDGER_RECORD_BYTES",
    "OPERATION_CLASSES",
    "PROJECT_SCOPE_SNAPSHOT_SCHEMA",
    "PerfLedgerError",
    "PerfSanitizationError",
    "SDLC_PERFORMANCE_DIFF_SCHEMA",
    "SDLC_PERFORMANCE_RECORD_SCHEMA",
    "SDLC_RELEASE_PERFORMANCE_SNAPSHOT_SCHEMA",
    "TERMINAL_STATES",
    "append_perf_ledger_record",
    "build_project_scope_snapshot",
    "build_sdlc_performance_record",
    "classify_stage_bucket",
    "collect_project_scope_snapshot",
    "host_platform_cell",
    "perf_ledger_path",
    "perf_snapshots_directory",
    "project_dag_timing_summary",
    "project_evidence_timing_summary",
    "project_worker_telemetry_summary",
    "read_perf_ledger_records",
    "read_perf_release_snapshots",
    "sanitize_stage_id",
    "validate_perf_contract",
    "verify_snapshot_sanitization",
]
