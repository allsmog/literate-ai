"""Pure, deterministic longitudinal SDLC performance analysis engine (ADR 0089).

Side-effect-free functions operating on validated ``sdlc-performance-record@1``
and ``sdlc-release-performance-snapshot@1`` inputs:

- Scope-normalized per-unit metrics (``ms/KLOC``, ``ms/component``,
  ``ms/dag_node``, ``ms/test_case``, ``ms/matrix_cell``).
- Fail-closed comparability gates across ``operation_class``, ``platform_cell``,
  ``execution_topology``, ``cache_regime`` (with explicit ``--allow-mixed-cache``
  override), ``timing_issues``, ``terminal_state``, and ``unattributed_ratio``.
- Mutually exclusive four-bucket attribution and regression classification.
- Release snapshot aggregation with strict Tier 2 zero-leakage sanitization.
- Ordered trend series and actionable stage-level ``explain`` diagnosis.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from literate_ai.perf_ledger import (
    ATTRIBUTION_BUCKETS,
    COVERAGE_WARNING_THRESHOLD,
    SDLC_PERFORMANCE_DIFF_SCHEMA,
    SDLC_PERFORMANCE_RECORD_SCHEMA,
    SDLC_RELEASE_PERFORMANCE_SNAPSHOT_SCHEMA,
    PerfLedgerError,
    validate_perf_contract,
    verify_snapshot_sanitization,
)
from literate_ai.version import DISTRIBUTION_VERSION

DEFAULT_MAX_UNATTRIBUTED_RATIO = 0.25
DEFAULT_SCOPE_TOLERANCE_PCT = 15.0
DEFAULT_REGRESSION_THRESHOLD_PCT = 10.0
DEFAULT_NOISE_FLOOR_MS = 10.0


def _percentile(sorted_values: Sequence[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = (len(sorted_values) - 1) * fraction
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return float(sorted_values[lower])
    weight = position - lower
    return float(sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight)


def _duration_stats(values: Sequence[int]) -> dict[str, Any]:
    ordered = sorted(max(0, int(v)) for v in values)
    if not ordered:
        return {"median_ms": 0.0, "p90_ms": 0.0, "min_ms": 0, "max_ms": 0}
    return {
        "median_ms": round(float(statistics.median(ordered)), 3),
        "p90_ms": round(_percentile(ordered, 0.90), 3),
        "min_ms": ordered[0],
        "max_ms": ordered[-1],
    }


def _safe_ratio(numerator: float, denominator: float | int | None) -> float | None:
    if denominator is None or denominator <= 0:
        return None
    return round(float(numerator) / float(denominator), 6)


def _pct_delta(baseline: float, candidate: float) -> float | None:
    if baseline <= 0:
        return None
    return round(((candidate - baseline) / baseline) * 100.0, 3)


def compute_unit_metrics(
    elapsed_ms: float, scope: Mapping[str, Any]
) -> dict[str, float | None]:
    """Compute deterministic per-unit scope-normalized latencies."""

    total_loc = scope.get("total_loc")
    kloc = (
        (float(total_loc) / 1000.0)
        if isinstance(total_loc, (int, float)) and total_loc > 0
        else None
    )
    return {
        "ms_per_kloc": _safe_ratio(elapsed_ms, kloc),
        "ms_per_component": _safe_ratio(elapsed_ms, scope.get("component_count")),
        "ms_per_dag_node": _safe_ratio(elapsed_ms, scope.get("action_dag_nodes")),
        "ms_per_test_case": _safe_ratio(elapsed_ms, scope.get("test_cases_executed")),
        "ms_per_matrix_cell": _safe_ratio(elapsed_ms, scope.get("target_matrix_cells")),
    }


def build_release_snapshot(
    records: Sequence[Mapping[str, Any]],
    *,
    project_id: str,
    release_version: str,
    git_commit: str | None = None,
    litai_version: str = DISTRIBUTION_VERSION,
    generated_at: str | None = None,
    operation_class: str | None = None,
    platform_cell: str | None = None,
    cache_regime: str | None = None,
) -> dict[str, Any]:
    """Aggregate comparable passed Tier 1 records into a sanitized Tier 2 snapshot.

    Fails closed if no comparable passed defect-free records exist or if any
    sanitization invariant fails.
    """

    eligible: list[Mapping[str, Any]] = []
    for record in records:
        if record.get("schema") != SDLC_PERFORMANCE_RECORD_SCHEMA:
            continue
        if record.get("project_id") != project_id:
            continue
        if record.get("terminal_state") != "passed":
            continue
        if record.get("timing_issues"):
            continue
        if int(record.get("elapsed_ms", 0)) <= 0:
            continue
        if operation_class and record.get("operation_class") != operation_class:
            continue
        if platform_cell and record.get("platform_cell") != platform_cell:
            continue
        if cache_regime and record.get("scope", {}).get("cache_regime") != cache_regime:
            continue
        validate_perf_contract(record, "sdlc_performance_record")
        eligible.append(record)

    if not eligible:
        raise PerfLedgerError(
            "perf.no_comparable_runs",
            f"no passed defect-free records found for project {project_id!r} "
            f"and release {release_version!r}",
        )

    grouped: dict[tuple[str, str, str, str], list[Mapping[str, Any]]] = {}
    for record in eligible:
        key = (
            str(record["operation_class"]),
            str(record["platform_cell"]),
            str(record["scope"]["cache_regime"]),
            str(record["execution_topology"]),
        )
        grouped.setdefault(key, []).append(record)

    cells: list[dict[str, Any]] = []
    for key in sorted(grouped):
        op_class, cell_name, regime, topology = key
        members = grouped[key]
        elapsed_values = [int(item["elapsed_ms"]) for item in members]
        elapsed_stats = _duration_stats(elapsed_values)
        bucket_stats = {
            bucket: _duration_stats(
                [int(item["attribution_ms"][bucket]) for item in members]
            )
            for bucket in ATTRIBUTION_BUCKETS
        }
        max_unattr = max(float(item["unattributed_ratio"]) for item in members)
        stage_samples: dict[tuple[str, str], list[int]] = {}
        for item in members:
            for stage in item.get("stages", ()):
                stage_samples.setdefault(
                    (str(stage["stage_id"]), str(stage["bucket"])), []
                ).append(int(stage["wall_ms"]))
        top_stages = [
            {
                "stage_id": stage_id,
                "bucket": bucket,
                "median_ms": round(float(statistics.median(samples)), 3),
                "p90_ms": round(_percentile(sorted(samples), 0.90), 3),
                "sample_count": len(samples),
            }
            for (stage_id, bucket), samples in stage_samples.items()
        ]
        top_stages.sort(key=lambda row: (-float(row["median_ms"]), row["stage_id"]))
        representative_scope = members[-1]["scope"]
        cells.append(
            {
                "operation_class": op_class,
                "platform_cell": cell_name,
                "cache_regime": regime,
                "execution_topology": topology,
                "sample_count": len(members),
                "elapsed_ms": elapsed_stats,
                "attribution_ms": bucket_stats,
                "unattributed_ratio_max": round(max_unattr, 6),
                "coverage_warning": max_unattr > COVERAGE_WARNING_THRESHOLD,
                "top_stages": top_stages[:64],
                "unit_metrics": compute_unit_metrics(
                    float(elapsed_stats["median_ms"]), representative_scope
                ),
            }
        )

    latest = max(eligible, key=lambda item: str(item.get("recorded_at", "")))
    resolved_commit = git_commit if git_commit is not None else latest.get("git_commit")
    snapshot = {
        "schema": SDLC_RELEASE_PERFORMANCE_SNAPSHOT_SCHEMA,
        "project_id": project_id,
        "release_version": release_version,
        "git_commit": resolved_commit,
        "litai_version": litai_version,
        "generated_at": generated_at
        or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sample_count": len(eligible),
        "scope": dict(latest["scope"]),
        "cells": cells,
        "sanitization_verified": True,
    }
    verify_snapshot_sanitization(snapshot)
    return snapshot


def _extract_comparable_view(
    item: Mapping[str, Any],
    *,
    role: str,
    operation_class: str | None,
    platform_cell: str | None,
    cache_regime: str | None,
) -> dict[str, Any]:
    """Normalize a single record or selected snapshot cell into a comparison view."""

    schema = item.get("schema")
    if schema == SDLC_PERFORMANCE_RECORD_SCHEMA:
        validate_perf_contract(item, "sdlc_performance_record")
        stages = {
            (str(s["stage_id"]), str(s["bucket"])): float(s["wall_ms"])
            for s in item.get("stages", ())
        }
        return {
            "project_id": str(item["project_id"]),
            "operation_class": str(item["operation_class"]),
            "platform_cell": str(item["platform_cell"]),
            "execution_topology": str(item["execution_topology"]),
            "cache_regime": str(item["scope"]["cache_regime"]),
            "terminal_state": str(item["terminal_state"]),
            "timing_issues": list(item.get("timing_issues", ())),
            "elapsed_ms": float(item["elapsed_ms"]),
            "attribution_ms": {
                bucket: float(item["attribution_ms"][bucket])
                for bucket in ATTRIBUTION_BUCKETS
            },
            "unattributed_ratio": float(item["unattributed_ratio"]),
            "coverage_warning": bool(item["coverage_warning"]),
            "scope": dict(item["scope"]),
            "stages": stages,
        }

    if schema == SDLC_RELEASE_PERFORMANCE_SNAPSHOT_SCHEMA:
        verify_snapshot_sanitization(item)
        candidates = list(item["cells"])
        if operation_class:
            candidates = [
                c for c in candidates if c["operation_class"] == operation_class
            ]
        if platform_cell:
            candidates = [c for c in candidates if c["platform_cell"] == platform_cell]
        if cache_regime:
            candidates = [c for c in candidates if c["cache_regime"] == cache_regime]
        if not candidates:
            raise PerfLedgerError(
                "perf.snapshot_cell_not_found",
                f"{role} release snapshot has no cell matching requested filters",
            )
        if len(candidates) > 1:
            raise PerfLedgerError(
                "perf.snapshot_cell_ambiguous",
                f"{role} release snapshot has {len(candidates)} cells; specify "
                "--operation/--platform/--cache-regime to select one exact cell",
            )
        cell = candidates[0]
        stages = {
            (str(s["stage_id"]), str(s["bucket"])): float(s["median_ms"])
            for s in cell.get("top_stages", ())
        }
        scope = dict(item["scope"])
        scope["cache_regime"] = str(cell["cache_regime"])
        return {
            "project_id": str(item["project_id"]),
            "operation_class": str(cell["operation_class"]),
            "platform_cell": str(cell["platform_cell"]),
            "execution_topology": str(cell["execution_topology"]),
            "cache_regime": str(cell["cache_regime"]),
            "terminal_state": "passed",
            "timing_issues": [],
            "elapsed_ms": float(cell["elapsed_ms"]["median_ms"]),
            "attribution_ms": {
                bucket: float(cell["attribution_ms"][bucket]["median_ms"])
                for bucket in ATTRIBUTION_BUCKETS
            },
            "unattributed_ratio": float(cell["unattributed_ratio_max"]),
            "coverage_warning": bool(cell["coverage_warning"]),
            "scope": scope,
            "stages": stages,
        }

    raise PerfLedgerError(
        "perf.unsupported_input_schema",
        f"{role} input must be {SDLC_PERFORMANCE_RECORD_SCHEMA} or "
        f"{SDLC_RELEASE_PERFORMANCE_SNAPSHOT_SCHEMA}, got {schema!r}",
    )


def _compute_scope_deltas(
    base_scope: Mapping[str, Any], cand_scope: Mapping[str, Any]
) -> dict[str, Any]:
    def _opt_delta(key: str) -> int | None:
        a, b = base_scope.get(key), cand_scope.get(key)
        if isinstance(a, int) and isinstance(b, int):
            return b - a
        return None

    def _opt_ratio(key: str) -> float | None:
        a, b = base_scope.get(key), cand_scope.get(key)
        if isinstance(a, int) and isinstance(b, int) and a > 0 and b >= 0:
            return round(b / a, 6)
        return None

    loc_ratio = _opt_ratio("total_loc")
    comp_ratio = _opt_ratio("component_count")
    dag_ratio = _opt_ratio("action_dag_nodes")
    test_ratio = _opt_ratio("test_cases_executed")
    matrix_ratio = _opt_ratio("target_matrix_cells")

    primary_ratios = [
        r
        for r in (loc_ratio, comp_ratio, dag_ratio, test_ratio)
        if r is not None and r > 0
    ]
    if not primary_ratios and matrix_ratio is not None and matrix_ratio > 0:
        primary_ratios = [matrix_ratio]

    composite: float | None = None
    if primary_ratios:
        # Geometric mean: exact k when every active axis scales by factor k.
        log_mean = sum(math.log(r) for r in primary_ratios) / len(primary_ratios)
        composite = round(math.exp(log_mean), 6)

    return {
        "total_loc_delta": int(cand_scope["total_loc"]) - int(base_scope["total_loc"]),
        "total_loc_ratio": loc_ratio,
        "component_delta": int(cand_scope["component_count"])
        - int(base_scope["component_count"]),
        "component_ratio": comp_ratio,
        "dag_nodes_delta": _opt_delta("action_dag_nodes"),
        "dag_nodes_ratio": dag_ratio,
        "flavor_delta": int(cand_scope["flavor_count"])
        - int(base_scope["flavor_count"]),
        "matrix_cells_delta": int(cand_scope["target_matrix_cells"])
        - int(base_scope["target_matrix_cells"]),
        "test_cases_delta": _opt_delta("test_cases_executed"),
        "test_cases_ratio": test_ratio,
        "composite_scope_factor": composite,
    }


def _opt_diff(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return round(b - a, 6)


def compare_performance(
    baseline: Mapping[str, Any],
    candidate: Mapping[str, Any],
    *,
    baseline_ref: str,
    candidate_ref: str,
    operation_class: str | None = None,
    platform_cell: str | None = None,
    cache_regime: str | None = None,
    allow_mixed_cache: bool = False,
    include_failed: bool = False,
    max_unattributed_ratio: float = DEFAULT_MAX_UNATTRIBUTED_RATIO,
    scope_tolerance_pct: float = DEFAULT_SCOPE_TOLERANCE_PCT,
    regression_threshold_pct: float = DEFAULT_REGRESSION_THRESHOLD_PCT,
    noise_floor_ms: float = DEFAULT_NOISE_FLOOR_MS,
) -> dict[str, Any]:
    """Compare baseline vs. candidate and emit ``sdlc-performance-diff@1``."""

    base = _extract_comparable_view(
        baseline,
        role="baseline",
        operation_class=operation_class,
        platform_cell=platform_cell,
        cache_regime=cache_regime,
    )
    cand = _extract_comparable_view(
        candidate,
        role="candidate",
        operation_class=operation_class,
        platform_cell=platform_cell,
        cache_regime=cache_regime,
    )

    refusal_reasons: list[str] = []
    limitations: list[str] = []

    if base["project_id"] != cand["project_id"]:
        refusal_reasons.append("project_id_mismatch")
    if base["operation_class"] != cand["operation_class"]:
        refusal_reasons.append("operation_class_mismatch")
    if base["platform_cell"] != cand["platform_cell"]:
        refusal_reasons.append("platform_cell_mismatch")
    if base["execution_topology"] != cand["execution_topology"]:
        refusal_reasons.append("execution_topology_mismatch")

    if base["cache_regime"] != cand["cache_regime"]:
        if allow_mixed_cache:
            limitations.append(
                f"mixed_cache_regime: baseline={base['cache_regime']} vs "
                f"candidate={cand['cache_regime']} (explicitly overridden)"
            )
        else:
            refusal_reasons.append("cache_regime_mismatch")

    if base["timing_issues"]:
        refusal_reasons.append("baseline_timing_issues")
    if cand["timing_issues"]:
        refusal_reasons.append("candidate_timing_issues")
    if base["elapsed_ms"] <= 0 or cand["elapsed_ms"] <= 0:
        refusal_reasons.append("non_positive_elapsed_ms")

    if base["terminal_state"] != "passed":
        if include_failed:
            limitations.append(
                f"baseline_terminal_state={base['terminal_state']} "
                "(diagnostic override)"
            )
        else:
            refusal_reasons.append("baseline_not_passed")
    if cand["terminal_state"] != "passed":
        if include_failed:
            limitations.append(
                f"candidate_terminal_state={cand['terminal_state']} "
                "(diagnostic override)"
            )
        else:
            refusal_reasons.append("candidate_not_passed")

    if (
        base["unattributed_ratio"] > max_unattributed_ratio
        or cand["unattributed_ratio"] > max_unattributed_ratio
    ):
        refusal_reasons.append("unattributed_ratio_exceeds_ceiling")
    if base["coverage_warning"] or cand["coverage_warning"]:
        limitations.append(
            "coverage_warning: unattributed wall time exceeded 10% in a run; "
            "gaps are reported honestly and never guessed"
        )

    scope_deltas = _compute_scope_deltas(base["scope"], cand["scope"])
    if scope_deltas["composite_scope_factor"] is None:
        refusal_reasons.append("missing_scope_denominators")

    raw_buckets = {
        bucket: {
            "baseline_ms": round(base["attribution_ms"][bucket], 3),
            "candidate_ms": round(cand["attribution_ms"][bucket], 3),
            "delta_ms": round(
                cand["attribution_ms"][bucket] - base["attribution_ms"][bucket], 3
            ),
            "delta_pct": _pct_delta(
                base["attribution_ms"][bucket], cand["attribution_ms"][bucket]
            ),
        }
        for bucket in ATTRIBUTION_BUCKETS
    }
    raw_deltas = {
        "baseline_elapsed_ms": round(base["elapsed_ms"], 3),
        "candidate_elapsed_ms": round(cand["elapsed_ms"], 3),
        "elapsed_ms_delta": round(cand["elapsed_ms"] - base["elapsed_ms"], 3),
        "elapsed_pct_delta": _pct_delta(base["elapsed_ms"], cand["elapsed_ms"]),
        "buckets": raw_buckets,
    }

    base_units = compute_unit_metrics(base["elapsed_ms"], base["scope"])
    cand_units = compute_unit_metrics(cand["elapsed_ms"], cand["scope"])
    scope_factor = scope_deltas["composite_scope_factor"]

    expected_elapsed: float | None = None
    residual_ms: float | None = None
    residual_pct: float | None = None
    bucket_residual: dict[str, float | None] = {b: None for b in ATTRIBUTION_BUCKETS}

    if scope_factor is not None and base["elapsed_ms"] > 0:
        expected_elapsed = round(base["elapsed_ms"] * scope_factor, 3)
        residual_ms = round(cand["elapsed_ms"] - expected_elapsed, 3)
        residual_pct = _pct_delta(expected_elapsed, cand["elapsed_ms"])
        bucket_residual = {
            bucket: round(
                cand["attribution_ms"][bucket]
                - (base["attribution_ms"][bucket] * scope_factor),
                3,
            )
            for bucket in ATTRIBUTION_BUCKETS
        }

    normalized_deltas = {
        "ms_per_kloc_delta": _opt_diff(
            base_units["ms_per_kloc"], cand_units["ms_per_kloc"]
        ),
        "ms_per_component_delta": _opt_diff(
            base_units["ms_per_component"], cand_units["ms_per_component"]
        ),
        "ms_per_dag_node_delta": _opt_diff(
            base_units["ms_per_dag_node"], cand_units["ms_per_dag_node"]
        ),
        "ms_per_test_case_delta": _opt_diff(
            base_units["ms_per_test_case"], cand_units["ms_per_test_case"]
        ),
        "ms_per_matrix_cell_delta": _opt_diff(
            base_units["ms_per_matrix_cell"], cand_units["ms_per_matrix_cell"]
        ),
        "expected_elapsed_ms": expected_elapsed,
        "residual_ms": residual_ms,
        "residual_pct": residual_pct,
        "bucket_residual_ms": bucket_residual,
    }

    # Stage-level contributor ranking
    all_stage_keys = sorted(set(base["stages"]) | set(cand["stages"]))
    contributors: list[dict[str, Any]] = []
    for stage_id, bucket in all_stage_keys:
        b_ms = base["stages"].get((stage_id, bucket), 0.0)
        c_ms = cand["stages"].get((stage_id, bucket), 0.0)
        d_ms = round(c_ms - b_ms, 3)
        contributors.append(
            {
                "stage_id": stage_id,
                "bucket": bucket,
                "baseline_ms": round(b_ms, 3),
                "candidate_ms": round(c_ms, 3),
                "delta_ms": d_ms,
                "delta_pct": _pct_delta(b_ms, c_ms),
            }
        )
    contributors.sort(key=lambda row: (-float(row["delta_ms"]), row["stage_id"]))

    comparable = len(refusal_reasons) == 0
    verdict = _classify_verdict(
        comparable=comparable,
        scope_factor=scope_factor,
        raw_elapsed_delta=cand["elapsed_ms"] - base["elapsed_ms"],
        residual_ms=residual_ms,
        residual_pct=residual_pct,
        bucket_residual=bucket_residual,
        scope_tolerance_pct=scope_tolerance_pct,
        regression_threshold_pct=regression_threshold_pct,
        noise_floor_ms=noise_floor_ms,
    )

    limitations.append(
        "Linear per-unit scope normalization is an approximation; inspect raw_deltas "
        "and scope_deltas alongside the normalized verdict."
    )

    diff = {
        "schema": SDLC_PERFORMANCE_DIFF_SCHEMA,
        "project_id": base["project_id"],
        "baseline_ref": baseline_ref,
        "candidate_ref": candidate_ref,
        "operation_class": (
            base["operation_class"]
            if base["operation_class"] == cand["operation_class"]
            else None
        ),
        "platform_cell": (
            base["platform_cell"]
            if base["platform_cell"] == cand["platform_cell"]
            else None
        ),
        "comparable": comparable,
        "refusal_reasons": refusal_reasons,
        "raw_deltas": raw_deltas,
        "scope_deltas": scope_deltas,
        "normalized_deltas": normalized_deltas,
        "verdict": verdict,
        "top_contributors": contributors[:64],
        "limitations": limitations,
    }
    validate_perf_contract(diff, "sdlc_performance_diff")
    return diff


def _classify_verdict(
    *,
    comparable: bool,
    scope_factor: float | None,
    raw_elapsed_delta: float,
    residual_ms: float | None,
    residual_pct: float | None,
    bucket_residual: Mapping[str, float | None],
    scope_tolerance_pct: float,
    regression_threshold_pct: float,
    noise_floor_ms: float,
) -> str:
    if (
        not comparable
        or residual_ms is None
        or residual_pct is None
        or scope_factor is None
    ):
        return "not_comparable"

    if residual_pct <= -regression_threshold_pct and abs(residual_ms) >= noise_floor_ms:
        return "improved"

    if residual_ms < noise_floor_ms or residual_pct <= scope_tolerance_pct:
        if scope_factor >= 1.10 and raw_elapsed_delta >= noise_floor_ms:
            return "scope_proportional"
        return "stable"

    # Positive regression beyond scope tolerance: attribute to dominant bucket(s).
    threshold = max(noise_floor_ms, 0.25 * residual_ms)
    dominant = [
        bucket
        for bucket in ATTRIBUTION_BUCKETS
        if (bucket_residual.get(bucket) or 0.0) >= threshold
    ]
    if not dominant:
        best = max(
            ATTRIBUTION_BUCKETS, key=lambda b: float(bucket_residual.get(b) or 0.0)
        )
        dominant = [best]

    if len(dominant) == 1:
        return f"regressed_{dominant[0]}"
    return "regressed_mixed"


def build_performance_trend(
    records: Sequence[Mapping[str, Any]],
    snapshots: Sequence[Mapping[str, Any]] = (),
    *,
    operation_class: str | None = None,
    platform_cell: str | None = None,
    window: int | None = None,
    by_release: bool = False,
) -> list[dict[str, Any]]:
    """Build an ordered build-to-build or release-to-release trend series."""

    points: list[dict[str, Any]] = []
    if by_release:
        for snap in sorted(
            snapshots, key=lambda item: str(item.get("generated_at", ""))
        ):
            for cell in snap.get("cells", ()):
                if operation_class and cell["operation_class"] != operation_class:
                    continue
                if platform_cell and cell["platform_cell"] != platform_cell:
                    continue
                points.append(
                    {
                        "label": str(snap["release_version"]),
                        "recorded_at": str(snap["generated_at"]),
                        "release_version": str(snap["release_version"]),
                        "git_commit": snap.get("git_commit"),
                        "operation_class": str(cell["operation_class"]),
                        "platform_cell": str(cell["platform_cell"]),
                        "cache_regime": str(cell["cache_regime"]),
                        "elapsed_ms": float(cell["elapsed_ms"]["median_ms"]),
                        "attribution_ms": {
                            b: float(cell["attribution_ms"][b]["median_ms"])
                            for b in ATTRIBUTION_BUCKETS
                        },
                        "coverage_warning": bool(cell["coverage_warning"]),
                        "total_loc": int(snap["scope"]["total_loc"]),
                        "component_count": int(snap["scope"]["component_count"]),
                        "scope_digest": str(snap["scope"]["scope_digest"]),
                        "unit_metrics": dict(cell["unit_metrics"]),
                    }
                )
    else:
        filtered = [
            rec
            for rec in records
            if (not operation_class or rec.get("operation_class") == operation_class)
            and (not platform_cell or rec.get("platform_cell") == platform_cell)
        ]
        filtered.sort(
            key=lambda item: (
                str(item.get("recorded_at", "")),
                str(item.get("run_id", "")),
            )
        )
        for rec in filtered:
            elapsed = float(rec["elapsed_ms"])
            points.append(
                {
                    "label": str(rec.get("release_version") or rec["run_id"]),
                    "run_id": str(rec["run_id"]),
                    "recorded_at": str(rec["recorded_at"]),
                    "release_version": rec.get("release_version"),
                    "git_commit": rec.get("git_commit"),
                    "operation_class": str(rec["operation_class"]),
                    "platform_cell": str(rec["platform_cell"]),
                    "cache_regime": str(rec["scope"]["cache_regime"]),
                    "terminal_state": str(rec["terminal_state"]),
                    "elapsed_ms": elapsed,
                    "attribution_ms": {
                        b: float(rec["attribution_ms"][b]) for b in ATTRIBUTION_BUCKETS
                    },
                    "coverage_warning": bool(rec["coverage_warning"]),
                    "total_loc": int(rec["scope"]["total_loc"]),
                    "component_count": int(rec["scope"]["component_count"]),
                    "scope_digest": str(rec["scope"]["scope_digest"]),
                    "unit_metrics": compute_unit_metrics(elapsed, rec["scope"]),
                }
            )

    if window is not None and window > 0 and len(points) > window:
        return points[-window:]
    return points


def explain_performance_diff(diff: Mapping[str, Any]) -> dict[str, Any]:
    """Produce an actionable operator diagnosis from a ``sdlc-performance-diff@1``."""

    verdict = str(diff["verdict"])
    scope_deltas = diff["scope_deltas"]
    ruled_out_scope_factors: list[str] = []
    if scope_deltas.get("total_loc_delta") == 0:
        ruled_out_scope_factors.append("total_loc unchanged")
    if scope_deltas.get("component_delta") == 0:
        ruled_out_scope_factors.append("component_count unchanged")
    if scope_deltas.get("dag_nodes_delta") == 0:
        ruled_out_scope_factors.append("action_dag_nodes unchanged")
    if scope_deltas.get("test_cases_delta") == 0:
        ruled_out_scope_factors.append("test_cases_executed unchanged")
    if scope_deltas.get("flavor_delta") == 0:
        ruled_out_scope_factors.append("flavor_count unchanged")
    if scope_deltas.get("matrix_cells_delta") == 0:
        ruled_out_scope_factors.append("target_matrix_cells unchanged")

    primary_bucket: str | None = None
    if verdict.startswith("regressed_") and verdict not in {
        "regressed_mixed",
    }:
        primary_bucket = verdict.removeprefix("regressed_")

    contributors = list(diff.get("top_contributors", ()))
    if primary_bucket is not None:
        focused = [c for c in contributors if c["bucket"] == primary_bucket]
        others = [c for c in contributors if c["bucket"] != primary_bucket]
        ranked_stages = sorted(
            focused, key=lambda r: (-float(r["delta_ms"]), r["stage_id"])
        ) + sorted(others, key=lambda r: (-float(r["delta_ms"]), r["stage_id"]))
    else:
        ranked_stages = contributors

    if not diff["comparable"]:
        summary = "Runs are not comparable: " + ", ".join(
            diff.get("refusal_reasons", ())
        )
    elif verdict == "scope_proportional":
        summary = (
            f"Wall time scaled proportionally with project scope "
            f"(composite factor {scope_deltas.get('composite_scope_factor')}x; "
            f"residual {diff['normalized_deltas'].get('residual_ms')} ms)."
        )
    elif verdict == "improved":
        summary = (
            f"Normalized performance improved by "
            f"{abs(float(diff['normalized_deltas'].get('residual_ms') or 0.0)):.1f} ms "
            f"({diff['normalized_deltas'].get('residual_pct')}%)."
        )
    elif verdict == "stable":
        summary = "Performance is stable within scope-proportional tolerance."
    else:
        top_stage = ranked_stages[0]["stage_id"] if ranked_stages else "none"
        summary = (
            f"Classified as {verdict}: excess residual "
            f"{diff['normalized_deltas'].get('residual_ms')} ms "
            f"({diff['normalized_deltas'].get('residual_pct')}%); "
            f"top stage driver is {top_stage!r}."
        )

    return {
        "schema": "literate-ai/perf-explanation@1",
        "verdict": verdict,
        "comparable": bool(diff["comparable"]),
        "primary_bucket": primary_bucket,
        "summary": summary,
        "ranked_stages": ranked_stages[:16],
        "ruled_out_scope_factors": ruled_out_scope_factors,
        "limitations": list(diff.get("limitations", ())),
        "diff": dict(diff),
    }


__all__ = [
    "DEFAULT_MAX_UNATTRIBUTED_RATIO",
    "DEFAULT_NOISE_FLOOR_MS",
    "DEFAULT_REGRESSION_THRESHOLD_PCT",
    "DEFAULT_SCOPE_TOLERANCE_PCT",
    "build_performance_trend",
    "build_release_snapshot",
    "compare_performance",
    "compute_unit_metrics",
    "explain_performance_diff",
]
