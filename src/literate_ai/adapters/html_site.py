"""Standalone `_build/index.html` site publisher and fail-soft real-time mutation hooks.

Writes `<OBJ_DIR>/index.html`, `<OBJ_DIR>/site/app.{css,js}`, and atomic JSONP
shards under `<OBJ_DIR>/site/data/*.js` so any browser pointed directly at
`file://.../_build/index.html` functions as a real-time standalone web app.

Every mutation uses same-directory temporary files + atomic `os.replace`.
Real-time hooks (`notify_live_site_*`) are strictly fail-soft and incur near-zero
cost (<0.05ms stat check) when `<OBJ_DIR>/index.html` has not been initialized
or when `LITAI_LIVE_SITE=0`.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from literate_ai._cache_lock import exclusive_cache_lock
from literate_ai._filesystem import ensure_safe_directory, path_is_link_or_reparse
from literate_ai.adapters.html_site_app import APP_CSS, APP_JS, INDEX_HTML
from literate_ai.adapters.html_site_data import (
    SITE_SCHEMA_PREFIX,
    channel_digest,
    collect_authority_channel,
    collect_cache_channel,
    collect_modules_channel,
    collect_perf_channel,
    collect_runs_channel,
    jsonp_envelope,
    observe_site_provenance,
    resolve_project_and_obj_dir,
    utc_now,
)
from literate_ai.projects import ProjectContext

LIVE_SITE_ENV = "LITAI_LIVE_SITE"
_MAX_EVENTS = 500
_META_FILE = ".site-meta.json"
_EVENTS_FILE = ".events.json"
_WRITE_LOCK = ".write.lock"


def _atomic_write_bytes(target: Path, content: bytes) -> None:
    if path_is_link_or_reparse(target):
        raise ValueError(f"refusing to overwrite symlink/reparse target: {target}")
    ensure_safe_directory(target.parent)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _site_data_dir(site_root: Path) -> Path:
    return site_root / "site" / "data"


def _load_meta(data_dir: Path) -> dict[str, Any]:
    path = data_dir / _META_FILE
    if path_is_link_or_reparse(path) or not path.is_file():
        return {"seq": 0, "active_operations": 0, "channels": {}, "project_root": None}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            return loaded
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return {"seq": 0, "active_operations": 0, "channels": {}, "project_root": None}


def _save_meta(data_dir: Path, meta: dict[str, Any]) -> None:
    _atomic_write_bytes(
        data_dir / _META_FILE,
        (json.dumps(meta, indent=2, sort_keys=True) + "\n").encode("utf-8"),
    )


def _load_events(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / _EVENTS_FILE
    if path_is_link_or_reparse(path) or not path.is_file():
        return []
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            return [e for e in loaded if isinstance(e, dict)][-_MAX_EVENTS:]
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return []


def _save_events(data_dir: Path, events: list[dict[str, Any]]) -> dict[str, Any]:
    bounded = events[-_MAX_EVENTS:]
    _atomic_write_bytes(
        data_dir / _EVENTS_FILE,
        (json.dumps(bounded, sort_keys=True) + "\n").encode("utf-8"),
    )
    payload = {
        "schema": SITE_SCHEMA_PREFIX + "events@1",
        "generated_at": utc_now(),
        "events": bounded,
        "summary": {"count": len(bounded)},
    }
    _atomic_write_bytes(data_dir / "events.js", jsonp_envelope("events", payload))
    return payload


def _write_channel(
    data_dir: Path,
    meta: dict[str, Any],
    channel: str,
    payload: dict[str, Any],
) -> None:
    _atomic_write_bytes(data_dir / f"{channel}.js", jsonp_envelope(channel, payload))
    meta["seq"] = int(meta.get("seq", 0)) + 1
    channels = dict(meta.get("channels", {}))
    channels[channel] = {
        "seq": meta["seq"],
        "digest": channel_digest(payload),
        "updated_at": payload.get("generated_at") or utc_now(),
    }
    meta["channels"] = channels


def _write_state_manifest(
    data_dir: Path,
    meta: dict[str, Any],
    *,
    project_id: str,
    provenance: dict[str, Any],
) -> dict[str, Any]:
    state_payload: dict[str, Any] = {
        "schema": SITE_SCHEMA_PREFIX + "state@1",
        "project_id": project_id,
        "seq": int(meta.get("seq", 0)),
        "updated_at": utc_now(),
        "active_operations": max(0, int(meta.get("active_operations", 0))),
        "provenance": provenance,
        "channels": dict(meta.get("channels", {})),
    }
    _save_meta(data_dir, meta)
    _atomic_write_bytes(data_dir / "state.js", jsonp_envelope("state", state_payload))
    return state_payload


def _remember_cache(meta: dict[str, Any], cache: dict[str, Any]) -> None:
    meta["verification"] = cache["verification"]
    meta["test_pin_cache"] = {
        key: value for key, value in cache["test_pin_cache"].items() if key != "entries"
    }


def _remember_runs(meta: dict[str, Any], runs: dict[str, Any]) -> None:
    meta["recent_runs"] = [
        {
            key: run[key]
            for key in ("id", "run_id", "operation", "state", "state_counts")
        }
        for run in runs["runs"][:10]
    ]


def _write_shell(site_root: Path) -> None:
    ensure_safe_directory(site_root)
    ensure_safe_directory(site_root / "site")
    ensure_safe_directory(_site_data_dir(site_root))
    _atomic_write_bytes(site_root / "index.html", INDEX_HTML.encode("utf-8"))
    _atomic_write_bytes(site_root / "site" / "app.css", APP_CSS.encode("utf-8"))
    _atomic_write_bytes(site_root / "site" / "app.js", APP_JS.encode("utf-8"))


def render_site(
    project_path: Path,
    *,
    output_dir: Path | None = None,
    include_modules: bool = True,
    include_verification: bool = True,
    include_excerpts: bool = True,
) -> dict[str, Any]:
    """Render the complete standalone `_build/index.html` observability web app."""
    context, obj_dir = resolve_project_and_obj_dir(project_path)
    raw_output = Path(output_dir) if output_dir is not None else obj_dir
    if path_is_link_or_reparse(raw_output):
        raise ValueError(f"site output root cannot be a symlink: {raw_output}")
    site_root = ensure_safe_directory(Path(os.path.abspath(raw_output)))
    with exclusive_cache_lock(_site_data_dir(site_root) / _WRITE_LOCK):
        return _render_site(
            context,
            obj_dir,
            site_root,
            include_modules=include_modules,
            include_verification=include_verification,
            include_excerpts=include_excerpts,
        )


def _render_site(
    context: ProjectContext,
    obj_dir: Path,
    site_root: Path,
    *,
    include_modules: bool,
    include_verification: bool,
    include_excerpts: bool,
) -> dict[str, Any]:
    _write_shell(site_root)
    data_dir = _site_data_dir(site_root)
    meta = _load_meta(data_dir)
    meta["project_root"] = str(context.root.resolve())
    meta["project_id"] = context.definition.project_id
    meta["obj_dir"] = str(obj_dir)
    meta["include_excerpts"] = include_excerpts

    provenance = observe_site_provenance(context.root)
    meta["provenance"] = provenance

    authority = collect_authority_channel(context, include_excerpts=include_excerpts)
    _write_channel(data_dir, meta, "authority", authority)

    modules = (
        collect_modules_channel(context)
        if include_modules
        else {
            "schema": SITE_SCHEMA_PREFIX + "modules@1",
            "generated_at": utc_now(),
            "project_id": context.definition.project_id,
            "modules": [],
            "edges": [],
            "edges_truncated": False,
            "hotspots": [],
            "truncated": False,
            "summary": {
                "total_files": 0,
                "code_modules": 0,
                "test_modules": 0,
                "indexed_test_modules": 0,
                "import_edges": 0,
                "language_counts": {},
                "high_blast_hotspots": 0,
            },
        }
    )
    meta["hotspots"] = modules["hotspots"][:5]
    _write_channel(data_dir, meta, "modules", modules)

    cache = collect_cache_channel(
        context, obj_dir, include_verification=include_verification
    )
    _remember_cache(meta, cache)
    _write_channel(data_dir, meta, "cache", cache)

    runs = collect_runs_channel(context, obj_dir)
    _remember_runs(meta, runs)
    _write_channel(data_dir, meta, "runs", runs)

    perf = collect_perf_channel(
        context,
        obj_dir,
        modules_data=modules,
        cache_data=cache,
        runs_data=runs,
    )
    _write_channel(data_dir, meta, "perf", perf)

    events = _load_events(data_dir)
    events.append(
        {
            "timestamp": utc_now(),
            "kind": "site.render",
            "status": "ok",
            "channel": "all",
            "summary": (
                f"Rendered full site: {authority['summary']['node_count']} authority, "
                f"{authority['summary']['mixin_count']} mixins, "
                f"{modules['summary']['total_files']} modules, "
                f"{cache['summary']['cached_test_pins']} cached test pins, "
                f"{perf['summary']['bottleneck_count']} bottlenecks"
            ),
        }
    )
    events_payload = _save_events(data_dir, events)
    meta["seq"] = int(meta.get("seq", 0)) + 1
    meta["channels"]["events"] = {
        "seq": meta["seq"],
        "digest": channel_digest(events_payload),
        "updated_at": events_payload["generated_at"],
    }

    state_payload = _write_state_manifest(
        data_dir,
        meta,
        project_id=context.definition.project_id,
        provenance=provenance,
    )
    index_path = site_root / "index.html"
    return {
        "schema": SITE_SCHEMA_PREFIX + "render-result@1",
        "status": "rendered",
        "project_id": context.definition.project_id,
        "site_root": str(site_root),
        "index_path": str(index_path),
        "file_uri": index_path.as_uri(),
        "provenance": provenance,
        "seq": state_payload["seq"],
        "summary": {
            "authority": authority["summary"],
            "modules": modules["summary"],
            "cache": cache["summary"],
            "runs": runs["summary"],
            "perf": perf["summary"],
        },
    }


def _live_mode() -> str:
    raw = os.environ.get(LIVE_SITE_ENV, "auto").strip().lower()
    if raw in {"0", "false", "off", "no"}:
        return "off"
    if raw in {"1", "true", "on", "yes"}:
        return "always"
    return "auto"


def _live_site_root_if_active(obj_dir: Path) -> Path | None:
    mode = _live_mode()
    if mode == "off":
        return None
    root = Path(obj_dir)
    if (root / "index.html").is_file() and (root / "site" / "data").is_dir():
        return root
    return None


def notify_live_site_event(
    obj_dir: Path,
    *,
    kind: str,
    summary: str,
    status: str = "ok",
    channel: str = "events",
    active_delta: int = 0,
    refresh_perf: bool = False,
    refresh_cache: bool = False,
    refresh_runs: bool = False,
    refresh_authority: bool = False,
) -> bool:
    """Fail-soft real-time mutation update for an initialized `_build/index.html` site.

    Returns True when an active site was updated, False when skipped or failed soft.
    """
    try:
        site_root = _live_site_root_if_active(obj_dir)
        if site_root is None:
            return False
        data_dir = _site_data_dir(site_root)
        with exclusive_cache_lock(data_dir / _WRITE_LOCK, timeout_seconds=0.05):
            meta = _load_meta(data_dir)
            project_root_str = meta.get("project_root")
            project_id = str(meta.get("project_id") or "project")
            provenance = meta.get("provenance") or {"mode": "editable-dev"}

            context = None
            if project_root_str and (
                refresh_perf or refresh_cache or refresh_runs or refresh_authority
            ):
                try:
                    context, _ = resolve_project_and_obj_dir(Path(project_root_str))
                    project_id = context.definition.project_id
                except Exception:
                    context = None

            if context is not None:
                if refresh_authority:
                    _write_channel(
                        data_dir,
                        meta,
                        "authority",
                        collect_authority_channel(
                            context, include_excerpts=meta.get("include_excerpts", True)
                        ),
                    )
                if refresh_cache:
                    cache = collect_cache_channel(
                        context, site_root, include_verification=False
                    )
                    verification = meta.get("verification", cache["verification"])
                    cache["verification"] = verification
                    cache["summary"]["verification_ok"] = verification.get("ok")
                    cache["summary"]["verification_counts"] = verification.get(
                        "counts", {}
                    )
                    _remember_cache(meta, cache)
                    _write_channel(data_dir, meta, "cache", cache)
                if refresh_runs:
                    runs = collect_runs_channel(context, site_root)
                    _remember_runs(meta, runs)
                    _write_channel(data_dir, meta, "runs", runs)
                if refresh_perf or refresh_cache or refresh_runs:
                    perf = collect_perf_channel(
                        context,
                        site_root,
                        modules_data={"hotspots": meta.get("hotspots", [])},
                        cache_data={"test_pin_cache": meta.get("test_pin_cache", {})},
                        runs_data={"runs": meta.get("recent_runs", [])},
                    )
                    _write_channel(data_dir, meta, "perf", perf)

            events = _load_events(data_dir)
            events.append(
                {
                    "timestamp": utc_now(),
                    "kind": kind,
                    "status": status,
                    "channel": channel,
                    "summary": summary[:400],
                }
            )
            events_payload = _save_events(data_dir, events)
            meta["seq"] = int(meta.get("seq", 0)) + 1
            meta["channels"]["events"] = {
                "seq": meta["seq"],
                "digest": channel_digest(events_payload),
                "updated_at": events_payload["generated_at"],
            }
            meta["active_operations"] = max(
                0, int(meta.get("active_operations", 0)) + active_delta
            )
            _write_state_manifest(
                data_dir, meta, project_id=project_id, provenance=provenance
            )
            return True
    except Exception:
        return False


def notify_live_site_perf(obj_dir: Path, span: Any) -> bool:
    """Called fail-soft after a PerformanceSpan is recorded."""
    stage = getattr(span, "stage", "perf")
    dur = getattr(span, "duration_ms", 0)
    ok = getattr(span, "ok", True)
    return notify_live_site_event(
        obj_dir,
        kind="perf.span",
        summary=f"{stage} completed in {dur}ms",
        status="ok" if ok else "failed",
        channel="perf",
        refresh_perf=True,
    )


def notify_live_site_run(
    obj_dir: Path, run_id: str, record: Mapping[str, object]
) -> bool:
    """Called fail-soft after an evidence-ledger record is appended."""
    state = str(record.get("state", "updated"))
    op = str(record.get("operation", "run"))
    node_id = str(record.get("node_id", ""))
    return notify_live_site_event(
        obj_dir,
        kind="run.step",
        summary=f"[{run_id}] {op} {node_id}: {state}".strip(),
        status=state,
        channel="runs",
        refresh_runs=True,
    )


def notify_live_site_cache(pin_cache_path: Path) -> bool:
    """Called fail-soft when TestPinCache.save() commits updated test pins."""
    try:
        # pin_cache_path is typically <OBJ_DIR>/cache/test-pins.json
        obj_dir = Path(pin_cache_path).resolve().parent.parent
        return notify_live_site_event(
            obj_dir,
            kind="cache.test-pins",
            summary=f"Updated TestPinCache ({Path(pin_cache_path).name})",
            status="ok",
            channel="cache",
            refresh_cache=True,
        )
    except Exception:
        return False
