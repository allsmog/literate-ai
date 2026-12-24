"""``litai perf``: report timing spans and longitudinal SDLC performance (ADR 0089)."""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any

from literate_ai.cache_directories import CacheDirectoryError, resolve_cache_directories
from literate_ai.perf import (
    PerformanceSpan,
    performance_log_directories,
    read_performance_spans,
    read_performance_spans_from_directory,
)
from literate_ai.perf_analysis import (
    build_performance_trend,
    build_release_snapshot,
    compare_performance,
    explain_performance_diff,
)
from literate_ai.perf_ledger import (
    ATTRIBUTION_BUCKETS,
    SDLC_PERFORMANCE_RECORD_SCHEMA,
    SDLC_RELEASE_PERFORMANCE_SNAPSHOT_SCHEMA,
    PerfLedgerError,
    perf_snapshots_directory,
    read_perf_ledger_records,
    read_perf_release_snapshots,
    verify_snapshot_sanitization,
)
from literate_ai.projects import ProjectError, discover_project

from .errors import CliFailure

PERF_SUMMARY_SCHEMA = "literate-ai/perf-summary@1"
PERF_CHART_SCHEMA = "literate-ai/perf-chart@1"
PERF_TREND_SCHEMA = "literate-ai/perf-trend@1"


def _group_value(span: PerformanceSpan, group_by: str) -> str:
    value = getattr(span, group_by)
    return "(none)" if value is None else str(value)


def _filtered_spans(
    spans: list[PerformanceSpan], *, stage: str | None, run_id: str | None
) -> list[PerformanceSpan]:
    filtered = spans
    if stage is not None:
        filtered = [item for item in filtered if item.stage == stage]
    if run_id is not None:
        filtered = [item for item in filtered if item.run_id == run_id]
    return filtered


def _summarize(spans: list[PerformanceSpan], group_by: str) -> list[dict[str, object]]:
    buckets: dict[str, list[PerformanceSpan]] = {}
    for span in spans:
        buckets.setdefault(_group_value(span, group_by), []).append(span)
    groups: list[dict[str, object]] = []
    for key in sorted(buckets):
        members = buckets[key]
        durations = [item.duration_ms for item in members]
        failed = sum(1 for item in members if not item.ok)
        groups.append(
            {
                "group": key,
                "count": len(members),
                "failed": failed,
                "total_ms": sum(durations),
                "mean_ms": round(statistics.fmean(durations)) if durations else 0,
                "min_ms": min(durations) if durations else 0,
                "max_ms": max(durations) if durations else 0,
            }
        )
    groups.sort(key=lambda item: item["total_ms"], reverse=True)
    return groups


def _resolve_build_root(project: str) -> Path:
    project_root = Path(project).resolve(strict=True)
    try:
        directories = resolve_cache_directories(project_root)
    except CacheDirectoryError as exc:
        raise CliFailure("perf.build_root_unavailable", str(exc)) from exc
    return directories.obj_dir


def _resolve_project_identity(project: str) -> tuple[Path, str]:
    try:
        project_root = Path(project).resolve(strict=True)
    except OSError as exc:
        raise CliFailure("perf.project_unavailable", str(exc)) from exc
    try:
        loaded = discover_project(project_root)
    except ProjectError as exc:
        raise CliFailure("perf.project_invalid", str(exc)) from exc
    if loaded is None:
        raise CliFailure(
            "perf.project_not_found",
            f"no Literate AI project found at {project_root}",
        )
    return loaded.root, loaded.definition.project_id


def _resolve_spans(args: argparse.Namespace) -> tuple[Path, list[PerformanceSpan]]:
    """Read spans from ``--dir`` when given, else the project's build root."""

    directory = getattr(args, "dir", None)
    if directory is not None:
        try:
            perf_directory = Path(directory).resolve(strict=True)
        except OSError as exc:
            raise CliFailure(
                "perf.directory_unavailable", f"{directory} is not a directory"
            ) from exc
        return perf_directory, read_performance_spans_from_directory(perf_directory)
    build_root = _resolve_build_root(args.project)
    return build_root, read_performance_spans(build_root)


def _render_table(groups: list[dict[str, object]], group_by: str) -> str:
    if not groups:
        return "No recorded performance spans found.\n"
    headers = (group_by, "count", "failed", "total_ms", "mean_ms", "min_ms", "max_ms")
    rows = [
        (
            str(item["group"]),
            str(item["count"]),
            str(item["failed"]),
            str(item["total_ms"]),
            str(item["mean_ms"]),
            str(item["min_ms"]),
            str(item["max_ms"]),
        )
        for item in groups
    ]
    widths = [
        max(len(headers[index]), *(len(row[index]) for row in rows))
        for index in range(len(headers))
    ]
    lines = [
        "  ".join(
            header.ljust(width) for header, width in zip(headers, widths, strict=True)
        ),
        "  ".join("-" * width for width in widths),
    ]
    lines.extend(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        for row in rows
    )
    return "\n".join(lines) + "\n"


def _handle_show(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    source, spans = _resolve_spans(args)
    spans = _filtered_spans(spans, stage=args.stage, run_id=args.run_id)
    groups = _summarize(spans, args.group_by)
    return {
        "schema": PERF_SUMMARY_SCHEMA,
        "build_root": str(source),
        "log_directories": [
            str(path)
            for path in (
                (source,)
                if getattr(args, "dir", None) is not None
                else performance_log_directories(source)
            )
        ],
        "group_by": args.group_by,
        "span_count": len(spans),
        "groups": groups,
        "table": _render_table(groups, args.group_by),
    }, 0


def _svg_bar_chart(groups: list[dict[str, object]], group_by: str) -> str:
    """A minimal, dependency-free horizontal bar chart of total_ms per group."""

    bar_height = 28
    label_width = 260
    chart_width = 640
    margin = 16
    height = margin * 2 + bar_height * max(len(groups), 1)
    width = margin * 2 + label_width + chart_width
    maximum = max((item["total_ms"] for item in groups), default=1) or 1
    bars = []
    for index, item in enumerate(groups):
        y = margin + index * bar_height
        bar_len = round((item["total_ms"] / maximum) * chart_width)
        label = f"{item['group']} ({item['total_ms']} ms, n={item['count']})"
        bars.append(
            f'<text x="{margin}" y="{y + bar_height * 0.65:.1f}" '
            f'font-family="monospace" font-size="12">{_xml_escape(label)}</text>'
        )
        bars.append(
            f'<rect x="{margin + label_width}" y="{y + 4}" '
            f'width="{max(bar_len, 1)}" height="{bar_height - 8}" fill="#2f6fed" />'
        )
    body = "\n".join(bars)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">\n'
        f'<rect width="{width}" height="{height}" fill="#ffffff" />\n'
        f"{body}\n"
        "</svg>\n"
    )


def _xml_escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _handle_chart(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    source, spans = _resolve_spans(args)
    spans = _filtered_spans(spans, stage=args.stage, run_id=args.run_id)
    groups = _summarize(spans, args.group_by)
    svg = _svg_bar_chart(groups, args.group_by)
    destination = Path(args.output)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(svg, encoding="utf-8")
    except OSError as exc:
        raise CliFailure("perf.chart_write_failed", str(exc)) from exc
    return {
        "schema": PERF_CHART_SCHEMA,
        "build_root": str(source),
        "group_by": args.group_by,
        "span_count": len(spans),
        "output": str(destination),
    }, 0


def _resolve_perf_ref(
    ref: str,
    *,
    project_id: str,
    operation_class: str | None,
    platform_cell: str | None,
    cache_regime: str | None,
) -> dict[str, Any]:
    """Resolve a REF to a performance record or release snapshot.

    Resolution order:
    1. Existing JSON file path on disk.
    2. Exact ``run_id`` in Tier 1 ``perf-ledger.ndjson``.
    3. Exact ``release_version`` in Tier 2 ``perf-snapshots``.
    4. Latest matching Tier 1 record by ``release_version`` or ``git_commit`` prefix.
    """

    candidate_path = Path(ref)
    if candidate_path.is_file():
        try:
            loaded = json.loads(candidate_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CliFailure(
                "perf.ref_unreadable", f"could not read JSON from {ref}: {exc}"
            ) from exc
        if not isinstance(loaded, dict) or loaded.get("schema") not in {
            SDLC_PERFORMANCE_RECORD_SCHEMA,
            SDLC_RELEASE_PERFORMANCE_SNAPSHOT_SCHEMA,
        }:
            raise CliFailure(
                "perf.ref_invalid_schema",
                f"{ref} is neither an sdlc-performance-record@1 nor a release snapshot",
            )
        return loaded

    records = read_perf_ledger_records(project_id)
    for rec in reversed(records):
        if rec.get("run_id") == ref:
            return rec

    snapshots = read_perf_release_snapshots(project_id)
    for snap in reversed(snapshots):
        if snap.get("release_version") == ref:
            return snap

    def _matches_filters(item: dict[str, Any]) -> bool:
        if operation_class and item.get("operation_class") != operation_class:
            return False
        if platform_cell and item.get("platform_cell") != platform_cell:
            return False
        if cache_regime and item.get("scope", {}).get("cache_regime") != cache_regime:
            return False
        return True

    matching_records = [
        rec
        for rec in records
        if _matches_filters(rec)
        and (
            rec.get("release_version") == ref
            or (
                isinstance(rec.get("git_commit"), str)
                and rec["git_commit"].startswith(ref)
            )
        )
    ]
    if matching_records:
        matching_records.sort(
            key=lambda item: (str(item.get("recorded_at", "")), str(item["run_id"]))
        )
        return matching_records[-1]

    raise CliFailure(
        "perf.ref_not_found",
        f"no performance record, release snapshot, or JSON file matched {ref!r}",
    )


def _handle_diff(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    _, project_id = _resolve_project_identity(args.project)
    baseline = _resolve_perf_ref(
        args.baseline,
        project_id=project_id,
        operation_class=args.operation,
        platform_cell=args.platform,
        cache_regime=args.cache_regime,
    )
    candidate = _resolve_perf_ref(
        args.candidate,
        project_id=project_id,
        operation_class=args.operation,
        platform_cell=args.platform,
        cache_regime=args.cache_regime,
    )
    try:
        diff = compare_performance(
            baseline,
            candidate,
            baseline_ref=args.baseline,
            candidate_ref=args.candidate,
            operation_class=args.operation,
            platform_cell=args.platform,
            cache_regime=args.cache_regime,
            allow_mixed_cache=bool(args.allow_mixed_cache),
            include_failed=bool(args.include_failed),
        )
    except PerfLedgerError as exc:
        raise CliFailure(exc.code, exc.message) from exc
    return diff, 0


def _handle_explain(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    diff, _ = _handle_diff(args)
    explanation = explain_performance_diff(diff)
    return explanation, 0


def _handle_trend(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    _, project_id = _resolve_project_identity(args.project)
    records = read_perf_ledger_records(project_id)
    snapshots = read_perf_release_snapshots(project_id)
    points = build_performance_trend(
        records,
        snapshots,
        operation_class=args.operation,
        platform_cell=args.platform,
        window=args.window,
        by_release=bool(args.by_release),
    )
    return {
        "schema": PERF_TREND_SCHEMA,
        "project_id": project_id,
        "by_release": bool(args.by_release),
        "operation_class": args.operation,
        "platform_cell": args.platform,
        "point_count": len(points),
        "points": points,
    }, 0


def _handle_snapshot(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    _, project_id = _resolve_project_identity(args.project)
    records = read_perf_ledger_records(project_id)
    try:
        snapshot = build_release_snapshot(
            records,
            project_id=project_id,
            release_version=args.release,
            git_commit=args.commit,
            operation_class=args.operation,
            platform_cell=args.platform,
            cache_regime=args.cache_regime,
        )
        verify_snapshot_sanitization(snapshot)
    except PerfLedgerError as exc:
        raise CliFailure(exc.code, exc.message) from exc

    if args.output:
        destination = Path(args.output)
    else:
        snap_dir = perf_snapshots_directory(project_id)
        safe_rel = "".join(
            ch if ch.isalnum() or ch in "._-+" else "_" for ch in args.release
        )
        destination = snap_dir / f"{safe_rel}.json"
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        raise CliFailure("perf.snapshot_write_failed", str(exc)) from exc
    return {
        "schema": snapshot["schema"],
        "output": str(destination),
        "snapshot": snapshot,
    }, 0


def perf_from_args(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    if args.perf_command == "show":
        return _handle_show(args)
    if args.perf_command == "chart":
        return _handle_chart(args)
    if args.perf_command == "diff":
        return _handle_diff(args)
    if args.perf_command == "trend":
        return _handle_trend(args)
    if args.perf_command == "explain":
        return _handle_explain(args)
    if args.perf_command == "snapshot":
        return _handle_snapshot(args)
    raise CliFailure(
        "perf.command_unknown", f"unknown perf command {args.perf_command!r}"
    )


def _render_show(result: dict[str, Any]) -> str:
    return str(result["table"])


def _render_chart(result: dict[str, Any]) -> str:
    return (
        f"Wrote {result['span_count']} span(s) grouped by {result['group_by']} to "
        f"{result['output']}\n"
    )


def _render_diff(result: dict[str, Any]) -> str:
    lines = [
        f"Performance diff: {result['baseline_ref']} -> {result['candidate_ref']}",
        f"Verdict: {result['verdict']} (comparable={result['comparable']})",
    ]
    if result.get("refusal_reasons"):
        lines.append("Refusal reasons: " + ", ".join(result["refusal_reasons"]))
    raw = result["raw_deltas"]
    norm = result["normalized_deltas"]
    scope = result["scope_deltas"]
    lines.append(
        f"Wall time: {raw['baseline_elapsed_ms']} ms -> "
        f"{raw['candidate_elapsed_ms']} ms "
        f"(delta {raw['elapsed_ms_delta']:+.1f} ms)"
    )
    lines.append(
        f"Scope factor: {scope.get('composite_scope_factor')}x "
        f"(expected {norm.get('expected_elapsed_ms')} ms, "
        f"residual {norm.get('residual_ms')} ms / {norm.get('residual_pct')}%)"
    )
    lines.append("Bucket residuals:")
    for bucket in ATTRIBUTION_BUCKETS:
        lines.append(
            f"  - {bucket}: raw {raw['buckets'][bucket]['delta_ms']:+.1f} ms, "
            f"residual {norm['bucket_residual_ms'].get(bucket)} ms"
        )
    if result.get("limitations"):
        lines.append("Limitations:")
        for item in result["limitations"]:
            lines.append(f"  - {item}")
    return "\n".join(lines) + "\n"


def _render_explain(result: dict[str, Any]) -> str:
    lines = [result["summary"]]
    if result.get("ruled_out_scope_factors"):
        lines.append(
            "Ruled-out scope factors: " + ", ".join(result["ruled_out_scope_factors"])
        )
    stages = result.get("ranked_stages", [])
    if stages:
        lines.append("Top stage contributors:")
        for stage in stages[:8]:
            lines.append(
                f"  - {stage['stage_id']} [{stage['bucket']}]: "
                f"{stage['baseline_ms']} -> {stage['candidate_ms']} ms "
                f"({stage['delta_ms']:+.1f} ms)"
            )
    return "\n".join(lines) + "\n"


def _render_trend(result: dict[str, Any]) -> str:
    points = result.get("points", [])
    if not points:
        return "No longitudinal performance records found.\n"
    lines = [
        "label  operation_class  platform_cell  cache  elapsed_ms  ms/KLOC  warning"
    ]
    for point in points:
        ms_kloc = point.get("unit_metrics", {}).get("ms_per_kloc")
        lines.append(
            f"{point['label']}  {point['operation_class']}  {point['platform_cell']}  "
            f"{point['cache_regime']}  {point['elapsed_ms']:.1f}  "
            f"{'-' if ms_kloc is None else f'{ms_kloc:.1f}'}  "
            f"{'WARN' if point['coverage_warning'] else 'ok'}"
        )
    return "\n".join(lines) + "\n"


def _render_snapshot(result: dict[str, Any]) -> str:
    snap = result["snapshot"]
    return (
        f"Wrote sanitized release performance snapshot for {snap['release_version']} "
        f"({snap['sample_count']} run(s), {len(snap['cells'])} cell(s)) to "
        f"{result['output']}\n"
    )


PERF_HUMAN_RENDERERS = {
    "perf.show": _render_show,
    "perf.chart": _render_chart,
    "perf.diff": _render_diff,
    "perf.trend": _render_trend,
    "perf.explain": _render_explain,
    "perf.snapshot": _render_snapshot,
}

__all__ = ["perf_from_args", "PERF_HUMAN_RENDERERS"]
