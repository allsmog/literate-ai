"""Typed, bounded data-channel collectors for the standalone `_build/index.html` site.

Each collector reads existing canonical owners (authority graph, tracked skill
mixins, code/module import graph, TestPinCache, component locks, verification
gates, evidence-ledger runs, performance spans, and release timing artifacts)
and projects them into deterministic JSON-serializable channel payloads.

All collectors are strictly read-only and fail-soft on missing optional local
state (such as an absent pin cache or empty evidence directory), reporting
explicit availability statuses rather than crashing site generation.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from literate_ai._filesystem import UnsafeFilesystemPathError
from literate_ai.adapters.html_source_excerpts import (
    MAXIMUM_SOURCE_BYTES,
    _read_bound_source,
)
from literate_ai.adapters.project_lock_health import observe_project_locks
from literate_ai.adapters.project_verification import observe_project_verification
from literate_ai.cache_directories import resolve_cache_directories
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.skill_mixins import SkillMixinsFile
from literate_ai.evidence_ledger import evidence_root
from literate_ai.perf import read_performance_spans
from literate_ai.project_authority_graph import project_authority_graph
from literate_ai.projects import ProjectContext, discover_project
from literate_ai.test_impact import (
    DEFAULT_PIN_CACHE_RELPATH,
    DependencyChainImpactAnalyzer,
    TestPinCache,
    _discover_test_modules,
)
from literate_ai.version import DISTRIBUTION_VERSION, SCHEMA_CATALOG_RELEASES

SITE_SCHEMA_PREFIX = "urn:literate-ai:schema:v1:html-site-"
_MAX_EXCERPT_BYTES = 8192
_MAX_TOTAL_EXCERPT_BYTES = 1024 * 1024
_MAX_MODULES = 2500
_MAX_RUNS = 40
_MAX_SPANS = 2000
_MAX_ARTIFACTS = 300

_LANGUAGE_BY_SUFFIX: dict[str, str] = {
    ".py": "python",
    ".rs": "rust",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ex": "elixir",
    ".exs": "elixir",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".swift": "swift",
    ".zig": "zig",
    ".go": "go",
    ".sh": "shell",
    ".md": "markdown",
    ".json": "json",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
}

_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "_build",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "target",
        "dist",
        ".tox",
        ".litai-locks",
        ".litai-cache-locks",
        ".literate-impact",
    }
)


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def channel_digest(payload: dict[str, Any]) -> str:
    raw = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def resolve_project_and_obj_dir(
    project_path: Path,
    obj_dir_override: Path | None = None,
) -> tuple[ProjectContext, Path]:
    loaded = discover_project(Path(project_path))
    if loaded is None:
        raise ValueError(f"no Literate AI project found at {project_path}")
    if obj_dir_override is not None:
        obj_dir = Path(obj_dir_override).resolve()
    else:
        obj_dir = resolve_cache_directories(loaded.root).obj_dir
    return loaded, obj_dir


def observe_site_provenance(project_root: Path) -> dict[str, Any]:
    """Report honest provenance for both installed wheels and editable checkouts."""
    from literate_ai.adapters.html_framework import observe_html_framework
    from literate_ai.contracts.html_observability import HtmlRenderRefusal

    observed = observe_html_framework()
    if not isinstance(observed, HtmlRenderRefusal):
        mode = "installed-wheel"
        framework_identity = observed.framework_distribution_identity.uri
        schema_release = observed.schema_catalog_release
    else:
        mode = "editable-dev"
        framework_identity = f"editable:{DISTRIBUTION_VERSION}"
        schema_release = SCHEMA_CATALOG_RELEASES.get("v2", "unknown")

    git_info = _observe_git_state(project_root)
    return {
        "mode": mode,
        "distribution_version": DISTRIBUTION_VERSION,
        "framework_identity": framework_identity,
        "schema_catalog_release": schema_release,
        "git": git_info,
    }


def _observe_git_state(project_root: Path) -> dict[str, Any]:
    def _run_git(*args: str) -> str | None:
        try:
            proc = subprocess.run(
                ["git", "-C", str(project_root), *args],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0:
                return proc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
        return None

    branch = _run_git("rev-parse", "--abbrev-ref", "HEAD")
    commit = _run_git("rev-parse", "--short", "HEAD")
    status_porcelain = _run_git("status", "--porcelain")
    dirty_count = (
        len([line for line in status_porcelain.splitlines() if line.strip()])
        if status_porcelain is not None
        else None
    )
    return {
        "branch": branch,
        "commit": commit,
        "dirty": bool(dirty_count) if dirty_count is not None else None,
        "dirty_count": dirty_count,
    }


def _read_bounded_excerpt(
    root: Path, rel_path: str, identity: str
) -> dict[str, Any] | None:
    try:
        expected = ContentIdentity.parse_uri(identity)
        raw = _read_bound_source(root, rel_path, expected, MAXIMUM_SOURCE_BYTES)
        return {
            "path": rel_path,
            "bytes": len(raw),
            "sha256": expected.uri,
            "truncated": len(raw) > _MAX_EXCERPT_BYTES,
            "text": raw[:_MAX_EXCERPT_BYTES].decode("utf-8", errors="replace"),
        }
    except (OSError, ValueError, UnsafeFilesystemPathError):
        return None


def collect_authority_channel(
    context: ProjectContext,
    *,
    include_excerpts: bool = True,
) -> dict[str, Any]:
    """Collect the full authority graph, tracked skill mixins (1.5.3), and previews."""
    root = context.root.resolve(strict=True)
    graph = project_authority_graph(root)
    graph_dict = graph.to_dict()

    # Load full tracked skill mixins manifest (ADR 0090 / 1.5.3).
    mixins_manifest: list[dict[str, Any]] = []
    mixins_error: str | None = None
    try:
        loaded_mixins = SkillMixinsFile.load(context.framework_root)
        for rec in loaded_mixins.mixins:
            mixins_manifest.append(rec.to_dict())
    except Exception as exc:
        mixins_error = str(exc)

    # Collect bounded source previews for nodes that have a project-relative path.
    excerpts: dict[str, dict[str, Any]] = {}
    if include_excerpts:
        budget = _MAX_TOTAL_EXCERPT_BYTES
        for node in graph_dict.get("nodes", ()):
            if budget <= 0:
                break
            properties = node["properties"]
            path, identity = properties.get("path"), properties.get("identity")
            if not isinstance(path, str) or not isinstance(identity, str):
                continue
            preview = _read_bounded_excerpt(root, path, identity)
            if preview is not None:
                budget -= len(preview["text"].encode("utf-8", errors="ignore"))
                excerpts[node["id"]] = preview

    kind_counts = dict(
        sorted(Counter(node["kind"] for node in graph_dict.get("nodes", ())).items())
    )
    edge_kind_counts = dict(
        sorted(Counter(edge["kind"] for edge in graph_dict.get("edges", ())).items())
    )

    payload: dict[str, Any] = {
        "schema": SITE_SCHEMA_PREFIX + "authority@1",
        "generated_at": utc_now(),
        "project_id": context.definition.project_id,
        "graph_identity": graph_dict.get("identity"),
        "nodes": graph_dict.get("nodes", []),
        "edges": graph_dict.get("edges", []),
        "mixins": mixins_manifest,
        "mixins_error": mixins_error,
        "excerpts": excerpts,
        "summary": {
            "node_count": len(graph_dict.get("nodes", ())),
            "edge_count": len(graph_dict.get("edges", ())),
            "mixin_count": len(mixins_manifest),
            "override_count": sum(len(m.get("overrides", ())) for m in mixins_manifest),
            "kind_counts": kind_counts,
            "edge_kind_counts": edge_kind_counts,
        },
    }
    return payload


def _compute_test_blast_counts(
    forward_graph: dict[str, set[str]],
    test_mod_names: set[str],
) -> dict[str, int]:
    """Count distinct tests reaching each imported module, including cycles.

    Collapse strongly connected modules before propagating test bitsets. The
    graph traversal and propagation visit each reachable edge a constant
    number of times, with an integer union proportional to the bitset width.
    """
    reverse: dict[str, list[str]] = defaultdict(list)
    finished: list[str] = []
    visited: set[str] = set()
    for test in test_mod_names:
        if test in visited:
            continue
        visited.add(test)
        stack = [(test, iter(forward_graph.get(test, ())))]
        while stack:
            caller, targets = stack[-1]
            target = next(targets, None)
            if target is None:
                finished.append(caller)
                stack.pop()
                continue
            reverse[target].append(caller)
            if target not in visited:
                visited.add(target)
                stack.append((target, iter(forward_graph.get(target, ()))))

    group_by_module: dict[str, int] = {}
    groups: list[list[str]] = []
    for module in reversed(finished):
        if module in group_by_module:
            continue
        group = [module]
        group_id = len(groups)
        groups.append(group)
        group_by_module[module] = group_id
        for member in group:
            for caller in reverse.get(member, ()):
                if caller not in group_by_module:
                    group_by_module[caller] = group_id
                    group.append(caller)

    masks = [0] * len(groups)
    for idx, test in enumerate(test_mod_names):
        masks[group_by_module[test]] |= 1 << idx
    for group_id, group in enumerate(groups):
        for caller in group:
            for target in forward_graph.get(caller, ()):
                target_id = group_by_module[target]
                if target_id != group_id:
                    masks[target_id] |= masks[group_id]

    counts = [mask.bit_count() for mask in masks]
    return {module: counts[group_id] for module, group_id in group_by_module.items()}


def collect_modules_channel(
    context: ProjectContext,
    *,
    include_python_imports: bool = True,
) -> dict[str, Any]:
    """Collect multi-language source modules, directory tree, and blast-radius data."""
    root = context.root.resolve(strict=True)
    modules: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    language_counts: Counter[str] = Counter()
    hotspots: list[dict[str, Any]] = []
    test_module_count = 0

    python_meta: dict[str, dict[str, Any]] = {}
    if include_python_imports and (
        (root / "src").is_dir() or (root / "tests").is_dir()
    ):
        try:
            analyzer = DependencyChainImpactAnalyzer(root)
            analyzer._ensure_indexed()
            test_mod_names = {
                analyzer._relpath_to_module.get(entry, entry)
                for entry in analyzer._test_modules
            }
            test_module_count = len(test_mod_names)
            blast_counts = _compute_test_blast_counts(analyzer._forward, test_mod_names)
            for rel, mod_name in sorted(analyzer._relpath_to_module.items()):
                fwd = sorted(analyzer._forward.get(mod_name, ()))
                rev = sorted(analyzer._reverse.get(mod_name, ()))
                is_test = mod_name in test_mod_names or rel in analyzer._test_modules
                transitive_tests = 0 if is_test else blast_counts.get(mod_name, 0)
                blast_ratio = (
                    round(transitive_tests / test_module_count, 4)
                    if test_module_count > 0 and not is_test
                    else 0.0
                )
                python_meta[rel] = {
                    "module": mod_name,
                    "is_test": is_test,
                    "imports_count": len(fwd),
                    "imported_by_count": len(rev),
                    "imports": fwd[:50],
                    "imported_by": rev[:50],
                    "test_blast_count": transitive_tests,
                    "test_blast_ratio": blast_ratio,
                    "lazy_exports": len(analyzer._lazy_exports.get(mod_name, ())),
                }
                for target in fwd:
                    target_path = analyzer._module_to_path.get(target)
                    if target_path is not None:
                        try:
                            target_rel = target_path.relative_to(root).as_posix()
                        except ValueError:
                            continue
                        edges.append(
                            {
                                "source": f"module:{rel}",
                                "target": f"module:{target_rel}",
                                "kind": "test-covers" if is_test else "module-import",
                            }
                        )
        except Exception:
            python_meta = {}

    # Walk repository source/test/script/catalog trees safely within _MAX_MODULES.
    scanned_roots = (
        "src",
        "tests",
        "scripts",
        "components",
        "flavors",
        "skills",
        "samples",
        "litai",
    )
    seen_paths: set[str] = set()
    truncated = False

    def _walk(base: Path) -> None:
        nonlocal truncated
        if truncated or not base.is_dir():
            return
        try:
            entries = sorted(base.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            if truncated:
                return
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if entry.name in _SKIP_DIRS:
                    continue
                _walk(entry)
                continue
            if not entry.is_file():
                continue
            suffix = entry.suffix.lower()
            lang = _LANGUAGE_BY_SUFFIX.get(suffix)
            if lang is None:
                continue
            try:
                rel = entry.relative_to(root).as_posix()
                size = entry.stat().st_size
            except (OSError, ValueError):
                continue
            if rel in seen_paths:
                continue
            if len(modules) >= _MAX_MODULES:
                truncated = True
                return
            seen_paths.add(rel)
            language_counts[lang] += 1
            py = python_meta.get(rel)
            is_test = bool(
                py["is_test"] if py else (rel.startswith("tests/") or "/tests/" in rel)
            )
            record: dict[str, Any] = {
                "id": f"module:{rel}",
                "path": rel,
                "name": entry.name,
                "directory": str(Path(rel).parent.as_posix()),
                "language": lang,
                "bytes": size,
                "kind": "test" if is_test else "module",
                "module": py["module"] if py else None,
                "imports_count": py["imports_count"] if py else 0,
                "imported_by_count": py["imported_by_count"] if py else 0,
                "test_blast_count": py["test_blast_count"] if py else 0,
                "test_blast_ratio": py["test_blast_ratio"] if py else 0.0,
                "lazy_exports": py["lazy_exports"] if py else 0,
            }
            modules.append(record)

    for sub in scanned_roots:
        _walk(root / sub)

    hotspots = sorted(
        (m for m in modules if m["test_blast_count"] > 0),
        key=lambda m: (-m["test_blast_count"], -m["imported_by_count"], m["path"]),
    )[:25]

    import_edges = [e for e in edges if e["kind"] == "module-import"]
    test_edges = [e for e in edges if e["kind"] == "test-covers"]
    bounded_edges = import_edges[:5000] + test_edges[:3000]
    edges_truncated = len(import_edges) > 5000 or len(test_edges) > 3000

    return {
        "schema": SITE_SCHEMA_PREFIX + "modules@1",
        "generated_at": utc_now(),
        "project_id": context.definition.project_id,
        "modules": modules,
        "edges": bounded_edges,
        "edges_truncated": edges_truncated,
        "hotspots": hotspots,
        "truncated": truncated,
        "summary": {
            "total_files": len(modules),
            "code_modules": sum(1 for m in modules if m["kind"] == "module"),
            "test_modules": sum(1 for m in modules if m["kind"] == "test"),
            "indexed_test_modules": test_module_count,
            "import_edges": len(edges),
            "language_counts": dict(sorted(language_counts.items())),
            "high_blast_hotspots": sum(
                1 for m in hotspots if m["test_blast_ratio"] >= 0.25
            ),
        },
    }


def collect_cache_channel(
    context: ProjectContext,
    obj_dir: Path,
    *,
    include_verification: bool = True,
) -> dict[str, Any]:
    """Collect TestPinCache, component locks, verification gates, and `_build` files."""
    root = context.root.resolve(strict=True)

    # 1. TestPinCache (check both obj_dir/cache/test-pins.json and default _build path).
    pin_candidates = [
        obj_dir / "cache" / "test-pins.json",
        root / DEFAULT_PIN_CACHE_RELPATH,
    ]
    pin_path = next((p for p in pin_candidates if p.is_file()), pin_candidates[0])
    pin_entries: list[dict[str, Any]] = []
    pin_corrupt = False
    pin_present = pin_path.is_file()
    if pin_present:
        cache = TestPinCache.load(pin_path)
        pin_corrupt = cache.corrupt
        for test_mod, entry in sorted(cache.entries.items()):
            pin_entries.append(
                {
                    "id": f"cache:test-pin:{test_mod}",
                    "test_module": test_mod,
                    "pin_digest": entry.pin_digest,
                    "passed_at": entry.recorded_at,
                    "duration_s": entry.duration_s,
                    "status": entry.status or "passed",
                }
            )

    # Compare cached test modules against discovered test modules for coverage.
    total_tests = 0
    if (root / "tests").is_dir():
        try:
            total_tests = len(_discover_test_modules(root))
        except Exception:
            total_tests = 0

    # 2. Component lock health.
    locks_data: dict[str, Any] = {"available": False, "components": []}
    try:
        locks_report = observe_project_locks(root).to_dict()
        locks_data = {"available": True, **locks_report}
    except Exception as exc:
        locks_data = {"available": False, "error": str(exc), "components": []}

    # 3. Verification gates (authority, locks, source-intelligence, receipt).
    verification_data: dict[str, Any] = {"available": False, "gates": []}
    if include_verification:
        try:
            ver_doc, _ = observe_project_verification(
                root, gates=("authority", "locks", "source-intelligence", "receipt")
            )
            verification_data = {"available": True, **ver_doc}
        except Exception as exc:
            verification_data = {"available": False, "error": str(exc), "gates": []}

    # 4. Build artifacts inventory under obj_dir (pruning site/ and python-envs/).
    artifacts: list[dict[str, Any]] = []
    _artifact_skip_dirs = _SKIP_DIRS | {"site", "python-envs", "tmp", "worktrees"}
    _artifact_suffixes = {
        ".whl",
        ".gz",
        ".zip",
        ".json",
        ".html",
        ".xml",
        ".ndjson",
        ".jsonl",
    }

    def _walk_artifacts(base: Path) -> None:
        if len(artifacts) >= _MAX_ARTIFACTS or not base.is_dir():
            return
        try:
            entries = sorted(base.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            if len(artifacts) >= _MAX_ARTIFACTS:
                return
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if entry.name in _artifact_skip_dirs:
                    continue
                _walk_artifacts(entry)
                continue
            if not entry.is_file():
                continue
            try:
                rel = entry.relative_to(obj_dir).as_posix()
            except ValueError:
                continue
            if rel == "index.html":
                continue
            if entry.suffix.lower() not in _artifact_suffixes:
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            artifacts.append(
                {
                    "path": rel,
                    "bytes": st.st_size,
                    "modified_at": datetime.fromtimestamp(st.st_mtime, tz=UTC).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    ),
                    "kind": _classify_artifact(rel),
                }
            )

    if obj_dir.is_dir():
        _walk_artifacts(obj_dir)

    cached_count = len(pin_entries)
    coverage_ratio = round(cached_count / total_tests, 4) if total_tests > 0 else 0.0

    return {
        "schema": SITE_SCHEMA_PREFIX + "cache@1",
        "generated_at": utc_now(),
        "project_id": context.definition.project_id,
        "test_pin_cache": {
            "path": _portable_display_path(pin_path, root),
            "present": pin_present,
            "corrupt": pin_corrupt,
            "cached_count": cached_count,
            "total_test_modules": total_tests,
            "coverage_ratio": coverage_ratio,
            "entries": pin_entries,
        },
        "locks": locks_data,
        "verification": verification_data,
        "artifacts": artifacts,
        "summary": {
            "cached_test_pins": cached_count,
            "total_test_modules": total_tests,
            "pin_coverage_ratio": coverage_ratio,
            "pin_corrupt": pin_corrupt,
            "verification_ok": verification_data.get("ok"),
            "verification_counts": verification_data.get("counts", {}),
            "artifact_count": len(artifacts),
        },
    }


def _classify_artifact(rel: str) -> str:
    if rel.endswith(".whl"):
        return "wheel"
    if rel.startswith("release/") or rel.startswith("qualified-release/"):
        return "release-artifact"
    if rel.startswith("evidence/"):
        return "evidence"
    if rel.startswith("cache/"):
        return "cache"
    if rel.endswith(".html"):
        return "html"
    return "build-artifact"


def _portable_display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.name


def collect_runs_channel(
    context: ProjectContext,
    obj_dir: Path,
) -> dict[str, Any]:
    """Collect active and historical evidence-ledger runs and release manifests."""
    root = context.root.resolve(strict=True)
    runs: list[dict[str, Any]] = []
    ev_roots: list[Path] = [obj_dir / "evidence"]
    try:
        configured_ev = evidence_root(root)
        if configured_ev not in ev_roots:
            ev_roots.append(configured_ev)
    except Exception:
        pass

    seen_run_ids: set[str] = set()
    for ev_dir in ev_roots:
        if not ev_dir.is_dir():
            continue
        try:
            run_dirs = sorted(
                (p for p in ev_dir.iterdir() if p.is_dir() and not p.is_symlink()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            continue
        for run_dir in run_dirs:
            if len(runs) >= _MAX_RUNS:
                break
            parsed = _read_evidence_run_dir(run_dir)
            if parsed is None:
                continue
            run_id = str(parsed.get("run_id") or run_dir.name)
            if run_id in seen_run_ids:
                continue
            seen_run_ids.add(run_id)
            runs.append(parsed)

    # Also summarize release plans & prepared records under obj_dir/release/.
    release_records: list[dict[str, Any]] = []
    rel_dir = obj_dir / "release"
    if rel_dir.is_dir():
        for path in sorted(rel_dir.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                body = raw.get("result") if isinstance(raw.get("result"), dict) else raw
                if not isinstance(body, dict):
                    continue
                release_records.append(
                    {
                        "file": path.name,
                        "schema": body.get("schema"),
                        "version": body.get("next_version") or body.get("version"),
                        "tag": body.get("tag"),
                        "source_branch": body.get("source_branch"),
                        "source_revision": body.get("source_revision"),
                        "release_class": body.get("release_class"),
                    }
                )
            except (OSError, json.JSONDecodeError, ValueError):
                continue

    active_runs = [r for r in runs if r.get("state") == "running"]
    failed_runs = [r for r in runs if r.get("state") == "failed"]
    passed_runs = [r for r in runs if r.get("state") == "passed"]

    return {
        "schema": SITE_SCHEMA_PREFIX + "runs@1",
        "generated_at": utc_now(),
        "project_id": context.definition.project_id,
        "runs": runs,
        "release_records": release_records,
        "summary": {
            "total_runs": len(runs),
            "running_runs": len(active_runs),
            "passed_runs": len(passed_runs),
            "failed_runs": len(failed_runs),
            "release_record_count": len(release_records),
        },
    }


def _read_evidence_run_dir(run_dir: Path) -> dict[str, Any] | None:
    index_path = run_dir / "index.json"
    events_path = run_dir / "ledger.ndjson"
    if not events_path.is_file():
        events_path = run_dir / "events.ndjson"
    try:
        index_current = index_path.is_file() and (
            not events_path.is_file()
            or index_path.stat().st_mtime_ns >= events_path.stat().st_mtime_ns
        )
    except OSError:
        index_current = False
    if index_current:
        try:
            doc = json.loads(index_path.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                nodes = doc.get("nodes", [])
                if isinstance(nodes, dict):
                    nodes = list(nodes.values())
                states = Counter(
                    str(n.get("state", "unknown")) for n in nodes if isinstance(n, dict)
                )
                overall = str(doc.get("state") or _derive_run_state(states))
                return {
                    "id": f"run:{doc.get('run_id', run_dir.name)}",
                    "run_id": doc.get("run_id", run_dir.name),
                    "operation": doc.get("operation", "unknown"),
                    "state": overall,
                    "started_at": doc.get("started_at"),
                    "ended_at": doc.get("ended_at"),
                    "node_count": len(nodes),
                    "state_counts": dict(states),
                    "nodes": nodes[:200],
                }
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    # Fallback: read append-only ledger.ndjson for live in-progress runs.
    if not events_path.is_file():
        return None
    latest_by_node: dict[str, dict[str, Any]] = {}
    run_record: dict[str, Any] = {}
    run_id = run_dir.name
    try:
        for line in events_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            if rec.get("run_id"):
                run_id = str(rec["run_id"])
            node_id = rec.get("node_id")
            if node_id:
                latest_by_node[str(node_id)] = rec
            elif rec.get("state"):
                run_record.update(rec)
    except OSError:
        return None
    if not latest_by_node and not run_record:
        return None
    nodes_list = list(latest_by_node.values())
    states = Counter(str(n.get("state", "unknown")) for n in nodes_list)
    return {
        "id": f"run:{run_id}",
        "run_id": run_id,
        "operation": run_record.get("operation", "unknown"),
        "state": run_record.get("state") or _derive_run_state(states),
        "started_at": min(
            (str(n["started_at"]) for n in nodes_list if n.get("started_at")),
            default=None,
        ),
        "ended_at": None
        if states.get("running") or states.get("pending")
        else max(
            (str(n["ended_at"]) for n in nodes_list if n.get("ended_at")),
            default=None,
        ),
        "node_count": len(nodes_list),
        "state_counts": dict(states),
        "nodes": nodes_list[:200],
    }


def _derive_run_state(states: Counter[str]) -> str:
    if states.get("running"):
        return "running"
    if states.get("failed"):
        return "failed"
    if states.get("pending"):
        return "pending"
    if states.get("passed"):
        return "passed"
    return "skipped"


def _percentile(sorted_values: list[int], pct: float) -> int:
    if not sorted_values:
        return 0
    idx = min(
        len(sorted_values) - 1, max(0, int(round((len(sorted_values) - 1) * pct)))
    )
    return sorted_values[idx]


def _classify_perf_bucket(stage: str) -> str:
    low = stage.lower()
    if any(k in low for k in ("worker", "ci", "github", "ssh", "remote", "release")):
        return "release-ci-infra"
    if any(
        k in low
        for k in ("test", "pytest", "build", "compile", "cargo", "wheel", "generate")
    ):
        return "toolchain-build-test"
    return "litai-control-plane"


def collect_perf_channel(
    context: ProjectContext,
    obj_dir: Path,
    *,
    modules_data: dict[str, Any] | None = None,
    cache_data: dict[str, Any] | None = None,
    runs_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Collect performance spans, stage breakdowns, and bottleneck findings."""
    spans = read_performance_spans(obj_dir)
    total_spans = len(spans)
    if len(spans) > _MAX_SPANS:
        spans = spans[-_MAX_SPANS:]

    span_rows = [s.to_dict() for s in spans]
    by_stage: dict[str, list[int]] = defaultdict(list)
    fail_by_stage: Counter[str] = Counter()
    bucket_totals: Counter[str] = Counter()
    bucket_counts: Counter[str] = Counter()

    for row in span_rows:
        stage = str(row.get("stage", "unknown"))
        dur = int(row.get("duration_ms", 0) or 0)
        by_stage[stage].append(dur)
        if not row.get("ok", True):
            fail_by_stage[stage] += 1
        bucket = _classify_perf_bucket(stage)
        bucket_totals[bucket] += dur
        bucket_counts[bucket] += 1

    stage_stats: list[dict[str, Any]] = []
    for stage, durations in by_stage.items():
        s_sorted = sorted(durations)
        stage_stats.append(
            {
                "stage": stage,
                "bucket": _classify_perf_bucket(stage),
                "count": len(s_sorted),
                "fail_count": fail_by_stage.get(stage, 0),
                "total_ms": sum(s_sorted),
                "avg_ms": round(sum(s_sorted) / len(s_sorted), 1),
                "p50_ms": _percentile(s_sorted, 0.50),
                "p95_ms": _percentile(s_sorted, 0.95),
                "max_ms": s_sorted[-1],
            }
        )
    stage_stats.sort(key=lambda r: (-r["total_ms"], -r["max_ms"], r["stage"]))

    # Continuous release-build & SDLC bottleneck assessment from observed signals.
    bottlenecks: list[dict[str, Any]] = []

    if modules_data:
        for hot in modules_data.get("hotspots", [])[:5]:
            ratio = float(hot.get("test_blast_ratio", 0.0))
            if ratio >= 0.25:
                pct = round(ratio * 100, 1)
                bottlenecks.append(
                    {
                        "id": f"bottleneck:blast:{hot['path']}",
                        "severity": "high" if ratio >= 0.50 else "medium",
                        "category": "test-impact-fanout",
                        "title": f"High test-invalidation fanout: {hot['path']}",
                        "metric": f"{hot['test_blast_count']} tests ({pct}%)",
                        "target_id": hot["id"],
                        "recommendation": (
                            "Convert eager barrel imports to PEP 562 lazy "
                            "__getattr__ or narrow module coupling so small "
                            "edits preserve TestPinCache hits."
                        ),
                    }
                )

    if cache_data:
        pin = cache_data.get("test_pin_cache", {})
        total_tests = int(pin.get("total_test_modules", 0) or 0)
        cov = float(pin.get("coverage_ratio", 0.0) or 0.0)
        if pin.get("corrupt"):
            bottlenecks.append(
                {
                    "id": "bottleneck:cache:corrupt",
                    "severity": "high",
                    "category": "test-pin-cache",
                    "title": (
                        "TestPinCache is corrupt — test runs fall back to full suite"
                    ),
                    "metric": "corrupt=true",
                    "target_id": None,
                    "recommendation": (
                        "Rebuild _build/cache/test-pins.json on a clean test pass."
                    ),
                }
            )
        elif total_tests >= 50 and cov < 0.5:
            cached_cnt = pin.get("cached_count", 0)
            bottlenecks.append(
                {
                    "id": "bottleneck:cache:cold",
                    "severity": "medium",
                    "category": "test-pin-cache",
                    "title": "TestPinCache is cold or sparsely populated",
                    "metric": f"{cached_cnt}/{total_tests} ({round(cov * 100, 1)}%)",
                    "target_id": None,
                    "recommendation": (
                        "Warm TestPinCache during normal test runs so unaffected "
                        "modules skip re-execution."
                    ),
                }
            )

    for st in stage_stats[:5]:
        if st["max_ms"] >= 10_000 or st["total_ms"] >= 30_000:
            max_s = round(st["max_ms"] / 1000, 1)
            tot_s = round(st["total_ms"] / 1000, 1)
            bottlenecks.append(
                {
                    "id": f"bottleneck:stage:{st['stage']}",
                    "severity": "high" if st["max_ms"] >= 60_000 else "medium",
                    "category": st["bucket"],
                    "title": f"Slow stage: {st['stage']}",
                    "metric": f"max {max_s}s · total {tot_s}s ({st['count']}x)",
                    "target_id": None,
                    "recommendation": (
                        "Profile critical path, parallelize/shard long tasks, "
                        "or cache immutable inputs."
                    ),
                }
            )

    if runs_data:
        for run in runs_data.get("runs", [])[:10]:
            if run.get("state") == "failed":
                op_name = run.get("operation", "unknown")
                failed_cnt = run.get("state_counts", {}).get("failed", 0)
                bottlenecks.append(
                    {
                        "id": f"bottleneck:run:{run['run_id']}",
                        "severity": "high",
                        "category": "release-ci-infra",
                        "title": f"Failed run: {op_name} ({run['run_id']})",
                        "metric": f"{failed_cnt} failed node(s)",
                        "target_id": run["id"],
                        "recommendation": (
                            "Inspect reduced failure nodes in Build & Test Cache "
                            "before re-running expensive gates."
                        ),
                    }
                )

    return {
        "schema": SITE_SCHEMA_PREFIX + "perf@1",
        "generated_at": utc_now(),
        "project_id": context.definition.project_id,
        "spans": span_rows[-500:],
        "total_spans": total_spans,
        "truncated": total_spans > len(span_rows),
        "stage_stats": stage_stats,
        "attribution": {
            bucket: {
                "total_ms": bucket_totals[bucket],
                "count": bucket_counts[bucket],
            }
            for bucket in (
                "litai-control-plane",
                "toolchain-build-test",
                "release-ci-infra",
            )
        },
        "bottlenecks": bottlenecks,
        "summary": {
            "span_count": total_spans,
            "stage_count": len(stage_stats),
            "total_duration_ms": sum(bucket_totals.values()),
            "bottleneck_count": len(bottlenecks),
            "slowest_stage": stage_stats[0]["stage"] if stage_stats else None,
            "slowest_stage_max_ms": stage_stats[0]["max_ms"] if stage_stats else 0,
        },
    }


def jsonp_envelope(channel: str, payload: dict[str, Any]) -> bytes:
    """Serialize one channel as a zero-CORS file:// JSONP-style script payload."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    for ch, repl in (
        ("&", "\\u0026"),
        ("<", "\\u003c"),
        (">", "\\u003e"),
        ("\u2028", "\\u2028"),
        ("\u2029", "\\u2029"),
    ):
        raw = raw.replace(ch, repl)
    return (f"window.__LITAI_SITE_PUSH__({json.dumps(channel)},{raw});\n").encode()
