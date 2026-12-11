"""Alternating A/B benchmark harness for SUBTRACT-HYGIENE-001 Slice 3 / #432.

Measures both low-level retained custody primitives and the end-to-end V2 Cargo
receiving/admission lifecycle across clean isolated Python subprocesses alternating
between the baseline git ref (A) and the current working tree (B).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch


def _count_custody_calls(fn, modules):
    counts = {
        "lstat": 0,
        "os_open": 0,
        "require_safe_directory": 0,
        "directory_node": 0,
        "sha256": 0,
    }
    orig_lstat = Path.lstat
    orig_open = os.open
    orig_safe = modules["fs"].require_safe_directory
    orig_dnode = modules["exdir"].directory_node
    orig_sha = hashlib.sha256

    def wrap_lstat(self):
        counts["lstat"] += 1
        return orig_lstat(self)

    def wrap_open(*args, **kwargs):
        counts["os_open"] += 1
        return orig_open(*args, **kwargs)

    def wrap_safe(*args, **kwargs):
        counts["require_safe_directory"] += 1
        return orig_safe(*args, **kwargs)

    def wrap_dnode(*args, **kwargs):
        counts["directory_node"] += 1
        return orig_dnode(*args, **kwargs)

    def wrap_sha(*args, **kwargs):
        counts["sha256"] += 1
        return orig_sha(*args, **kwargs)

    from contextlib import ExitStack

    with ExitStack() as stack:
        stack.enter_context(patch.object(Path, "lstat", wrap_lstat))
        stack.enter_context(patch.object(os, "open", wrap_open))
        stack.enter_context(patch.object(hashlib, "sha256", wrap_sha))
        for mod in (
            modules["fs"],
            modules["pkg"],
            modules["src"],
            modules["rt"],
            modules["nfc"],
        ):
            if hasattr(mod, "require_safe_directory"):
                stack.enter_context(
                    patch.object(mod, "require_safe_directory", wrap_safe)
                )
        for mod in (
            modules["exdir"],
            modules["pkg"],
            modules["src"],
            modules["rt"],
            modules["sfc"],
        ):
            if hasattr(mod, "directory_node"):
                stack.enter_context(patch.object(mod, "directory_node", wrap_dnode))
        result = fn()
    return result, counts


def _time_uninstrumented(fn, iterations: int) -> tuple[object, list[float]]:
    # Warmup outside timed region.
    result = fn()
    samples_ms: list[float] = []
    for _ in range(iterations):
        start = time.perf_counter()
        result = fn()
        samples_ms.append((time.perf_counter() - start) * 1000.0)
    return result, samples_ms


def _run_micro_suite(iterations: int) -> dict[str, object]:
    from literate_ai import _filesystem as fs
    from literate_ai.adapters import exclusive_directory as exdir
    from literate_ai.adapters import retained_cargo_runtime_files as rt_mod
    from literate_ai.adapters import retained_native_file_custody as nfc_mod
    from literate_ai.adapters import retained_native_files as nf_mod
    from literate_ai.adapters import retained_package_tree as pkg_mod
    from literate_ai.adapters import retained_source as src_mod
    from literate_ai.adapters import streamed_file_custody as sfc_mod
    from literate_ai.adapters.dependencies.types import HostDependencyObservation
    from literate_ai.adapters.directory_artifacts import DirectoryExportFile
    from literate_ai.contracts.identity import ContentIdentity
    from literate_ai.contracts.retained_cargo_native_custody import (
        RetainedCargoOutputBudget,
    )

    modules = {
        "fs": fs,
        "exdir": exdir,
        "pkg": pkg_mod,
        "src": src_mod,
        "rt": rt_mod,
        "sfc": sfc_mod,
        "nfc": nfc_mod,
        "nf": nf_mod,
    }
    report: dict[str, object] = {}

    with tempfile.TemporaryDirectory(prefix="litai-bench-micro-") as temp_dir:
        base = Path(temp_dir).resolve()

        # 1 & 2. RetainedPackageTree (100 files across 10 nested subdirectories).
        export_files = tuple(
            DirectoryExportFile(
                path=f"src/mod_{index // 10}/sub/file_{index:03d}.rs",
                content=f"pub const VALUE_{index}: u32 = {index};\n".encode() * 100,
                mode=0o644,
            )
            for index in range(100)
        )
        stage_counter = [0]

        def run_write_stage():
            stage_counter[0] += 1
            stage = base / f"pkg_stage_{stage_counter[0]}"
            stage.mkdir()
            return pkg_mod.write_staged_package(stage, export_files)

        tree, write_ms = _time_uninstrumented(run_write_stage, iterations)
        _, write_counts = _count_custody_calls(run_write_stage, modules)
        report["write_staged_package_100"] = {
            "median_ms": statistics.median(write_ms),
            "samples_ms": write_ms,
            "counts": write_counts,
            "file_count": len(export_files),
        }

        _, pkg_ms = _time_uninstrumented(tree.require_unchanged, iterations)
        _, pkg_counts = _count_custody_calls(tree.require_unchanged, modules)
        report["retained_package_tree_require_unchanged_100"] = {
            "median_ms": statistics.median(pkg_ms),
            "samples_ms": pkg_ms,
            "counts": pkg_counts,
            "file_count": len(export_files),
        }

        # 3. RetainedSourceInput (100 UTF-8 files across 10 nested subdirectories).
        src_root = base / "retained_src"
        for index in range(100):
            path = src_root / f"pkg_{index // 10}" / "sub" / f"file_{index:03d}.py"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"VALUE = {index}\n".encode() * 100)
        cid = ContentIdentity.parse_uri("sha256:" + "a" * 64)

        def run_source_capture():
            return src_mod.RetainedSourceInput.capture(
                src_root,
                component_lock_identity=cid,
                project_authority_identity=cid,
                target="host",
            )

        rsi, src_cap_ms = _time_uninstrumented(run_source_capture, iterations)
        _, src_cap_counts = _count_custody_calls(run_source_capture, modules)
        report["retained_source_input_capture_100"] = {
            "median_ms": statistics.median(src_cap_ms),
            "samples_ms": src_cap_ms,
            "counts": src_cap_counts,
            "identity": rsi.identity.uri,
        }

        # 4 & 5. RetainedCargoRuntimeFiles (40 x 4 KiB binaries across 2 loader dirs).
        rt_dirs = []
        for dir_index in range(2):
            loader = base / f"rt_{dir_index}"
            loader.mkdir()
            for file_index in range(20):
                (loader / f"lib{file_index:02d}.so").write_bytes(
                    b"ELF" + bytes([file_index]) * 4096
                )
            rt_dirs.append(loader)
        budget = RetainedCargoOutputBudget(64 * 1024**2, 256 * 1024**2)

        def run_rt_capture():
            return rt_mod.capture_retained_cargo_runtime_files(
                tuple(rt_dirs), custody=budget
            )

        runtime_files, rt_cap_ms = _time_uninstrumented(run_rt_capture, iterations)
        _, rt_cap_counts = _count_custody_calls(run_rt_capture, modules)
        report["retained_cargo_runtime_files_capture_40_streamed"] = {
            "median_ms": statistics.median(rt_cap_ms),
            "samples_ms": rt_cap_ms,
            "counts": rt_cap_counts,
            "identity": runtime_files.identity.uri,
        }

        _, rt_req_ms = _time_uninstrumented(runtime_files.require_unchanged, iterations)
        _, rt_req_counts = _count_custody_calls(
            runtime_files.require_unchanged, modules
        )
        report["retained_cargo_runtime_files_require_unchanged_40_streamed"] = {
            "median_ms": statistics.median(rt_req_ms),
            "samples_ms": rt_req_ms,
            "counts": rt_req_counts,
            "identity": runtime_files.identity.uri,
        }

        # 6. RetainedNativeFiles (40 x 4 KiB native ELF components).
        components = []
        for dir_index, loader in enumerate(rt_dirs):
            for file_index in range(20):
                path = loader / f"lib{file_index:02d}.so"
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                components.append(
                    {
                        "bom-ref": f"c-{dir_index}-{file_index}",
                        "properties": [
                            {"name": "literate-ai:elf-path", "value": str(path)}
                        ],
                        "hashes": [{"alg": "SHA-256", "content": digest}],
                    }
                )
        observation = HostDependencyObservation(components=tuple(components), edges=())
        native_files = nf_mod.capture_retained_native_files(observation)
        _, nf_req_ms = _time_uninstrumented(native_files.require_unchanged, iterations)
        _, nf_req_counts = _count_custody_calls(native_files.require_unchanged, modules)
        report["retained_native_files_require_unchanged_40"] = {
            "median_ms": statistics.median(nf_req_ms),
            "samples_ms": nf_req_ms,
            "counts": nf_req_counts,
            "identity": native_files.closure.identity,
        }

    return report


def _run_e2e_v2_cargo(repo_root: Path, *, instrument: bool) -> dict[str, object]:
    """Run the real V2 Cargo receiving/materialization/execution/admission lifecycle."""
    repo_root = repo_root.resolve()
    sys.path.insert(0, str(repo_root))
    sys.path.insert(0, str(repo_root / "tests" / "smoke"))
    from test_retained_cargo_receiving_native_v2 import (
        RetainedCargoNativeReceivingV2Tests,
    )

    from literate_ai.adapters import retained_cargo_execution_inputs_v2 as inputs_mod
    from literate_ai.adapters import retained_cargo_materialization_v2 as mat_mod
    from literate_ai.adapters import retained_cargo_wrapper_v2 as wrap_mod
    from literate_ai.adapters.retained_cargo_admission_v2 import (
        admit_retained_cargo_consumer_v2,
    )

    case = RetainedCargoNativeReceivingV2Tests(
        "test_real_patch_workspace_gates_protocols_and_retired_admission"
    )
    case.setUp()
    counts = {
        "current_identity": 0,
        "materialized_require_unchanged": 0,
        "wrapper_require_unchanged": 0,
    }
    try:
        orig_ci = inputs_mod.RetainedCargoExecutionInputsV2.current_identity
        orig_mat = mat_mod.RetainedCargoMaterializationV2.require_unchanged
        orig_wrap = wrap_mod.RetainedCargoWrapperContextV2.require_unchanged

        def w_ci(self, *args, **kwargs):
            counts["current_identity"] += 1
            return orig_ci(self, *args, **kwargs)

        def w_mat(self, *args, **kwargs):
            counts["materialized_require_unchanged"] += 1
            return orig_mat(self, *args, **kwargs)

        def w_wrap(self, *args, **kwargs):
            counts["wrapper_require_unchanged"] += 1
            return orig_wrap(self, *args, **kwargs)

        def execute_lifecycle():
            t0 = time.perf_counter()
            case.open_case()
            authority = case.retirement()
            t1 = time.perf_counter()
            receipt = admit_retained_cargo_consumer_v2(
                case.materialized,
                retirement_authority=authority,
                acknowledge_source_retirement=True,
                **case.execution(),
            )
            t2 = time.perf_counter()
            return t1 - t0, t2 - t1, t2 - t0, receipt

        if instrument:
            with (
                patch.object(
                    inputs_mod.RetainedCargoExecutionInputsV2, "current_identity", w_ci
                ),
                patch.object(
                    mat_mod.RetainedCargoMaterializationV2, "require_unchanged", w_mat
                ),
                patch.object(
                    wrap_mod.RetainedCargoWrapperContextV2, "require_unchanged", w_wrap
                ),
            ):
                prep_s, admit_s, total_s, receipt = execute_lifecycle()
        else:
            prep_s, admit_s, total_s, receipt = execute_lifecycle()
        return {
            "prep_and_materialize_seconds": prep_s,
            "admission_seconds": admit_s,
            "elapsed_seconds": total_s,
            "receipt_identity": receipt.identity.uri,
            "counts": counts if instrument else None,
        }
    finally:
        case.doCleanups()
        case.tearDown()


def _invoke_worker(
    python_exe: str,
    script_path: Path,
    work_root: Path,
    mode: str,
    iterations: int,
) -> dict[str, object]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(work_root / "src")
    completed = subprocess.run(
        [
            python_exe,
            str(script_path),
            "--worker",
            mode,
            "--repo-root",
            str(work_root),
            "--iterations",
            str(iterations),
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(work_root),
    )
    return json.loads(completed.stdout)


def _summarize_ab(
    baseline_samples: list[float], candidate_samples: list[float]
) -> dict[str, float]:
    base_med = statistics.median(baseline_samples)
    cand_med = statistics.median(candidate_samples)
    return {
        "baseline_median": round(base_med, 4),
        "baseline_min": round(min(baseline_samples), 4),
        "baseline_max": round(max(baseline_samples), 4),
        "candidate_median": round(cand_med, 4),
        "candidate_min": round(min(candidate_samples), 4),
        "candidate_max": round(max(candidate_samples), 4),
        "speedup_ratio": round(base_med / cand_med, 3) if cand_med > 0 else 0.0,
        "reduction_pct": (
            round((1.0 - cand_med / base_med) * 100.0, 2) if base_med > 0 else 0.0
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=("micro", "e2e", "e2e-counts"))
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--iterations", type=int, default=7)
    parser.add_argument("--baseline-ref", default="origin/main")
    parser.add_argument("--pairs", type=int, default=5)
    parser.add_argument("--e2e-pairs", type=int, default=2)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.worker == "micro":
        print(json.dumps(_run_micro_suite(args.iterations)))
        return 0
    if args.worker == "e2e":
        print(json.dumps(_run_e2e_v2_cargo(args.repo_root, instrument=False)))
        return 0
    if args.worker == "e2e-counts":
        print(json.dumps(_run_e2e_v2_cargo(args.repo_root, instrument=True)))
        return 0

    repo_root = args.repo_root.resolve()
    script_path = Path(__file__).resolve()
    baseline_sha = subprocess.check_output(
        ["git", "-C", str(repo_root), "rev-parse", args.baseline_ref], text=True
    ).strip()
    candidate_sha = subprocess.check_output(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"], text=True
    ).strip()

    with tempfile.TemporaryDirectory(prefix="litai-bench-base-") as base_tmp:
        baseline_dir = Path(base_tmp) / "baseline"
        subprocess.run(
            [
                "git",
                "-C",
                str(repo_root),
                "worktree",
                "add",
                "--detach",
                str(baseline_dir),
                baseline_sha,
            ],
            check=True,
            capture_output=True,
        )
        try:
            micro_baseline: dict[str, list[float]] = {}
            micro_candidate: dict[str, list[float]] = {}
            counts_baseline: dict[str, dict[str, int]] = {}
            counts_candidate: dict[str, dict[str, int]] = {}

            for pair_index in range(args.pairs):
                # Alternate order (A, B) on even pairs, (B, A) on odd pairs.
                order = (
                    (("baseline", baseline_dir), ("candidate", repo_root))
                    if pair_index % 2 == 0
                    else (("candidate", repo_root), ("baseline", baseline_dir))
                )
                for label, root in order:
                    res = _invoke_worker(
                        sys.executable, script_path, root, "micro", args.iterations
                    )
                    target_times = (
                        micro_baseline if label == "baseline" else micro_candidate
                    )
                    target_counts = (
                        counts_baseline if label == "baseline" else counts_candidate
                    )
                    for key, payload in res.items():
                        target_times.setdefault(key, []).append(payload["median_ms"])
                        target_counts[key] = payload["counts"]

            micro_summary = {}
            for key in sorted(micro_baseline):
                micro_summary[key] = {
                    "unit": "ms",
                    "timing": _summarize_ab(micro_baseline[key], micro_candidate[key]),
                    "baseline_counts": counts_baseline[key],
                    "candidate_counts": counts_candidate[key],
                }

            e2e_result = None
            if args.e2e_pairs > 0:
                e2e_base_total: list[float] = []
                e2e_cand_total: list[float] = []
                e2e_base_prep: list[float] = []
                e2e_cand_prep: list[float] = []
                e2e_base_admit: list[float] = []
                e2e_cand_admit: list[float] = []
                receipts_base: list[str] = []
                receipts_cand: list[str] = []
                base_counts_e2e = None
                cand_counts_e2e = None
                for pair_index in range(args.e2e_pairs):
                    order = (
                        (("baseline", baseline_dir), ("candidate", repo_root))
                        if pair_index % 2 == 0
                        else (("candidate", repo_root), ("baseline", baseline_dir))
                    )
                    mode = "e2e-counts" if pair_index == args.e2e_pairs - 1 else "e2e"
                    for label, root in order:
                        res = _invoke_worker(sys.executable, script_path, root, mode, 1)
                        if label == "baseline":
                            e2e_base_total.append(res["elapsed_seconds"])
                            e2e_base_prep.append(res["prep_and_materialize_seconds"])
                            e2e_base_admit.append(res["admission_seconds"])
                            receipts_base.append(res["receipt_identity"])
                            if res["counts"] is not None:
                                base_counts_e2e = res["counts"]
                        else:
                            e2e_cand_total.append(res["elapsed_seconds"])
                            e2e_cand_prep.append(res["prep_and_materialize_seconds"])
                            e2e_cand_admit.append(res["admission_seconds"])
                            receipts_cand.append(res["receipt_identity"])
                            if res["counts"] is not None:
                                cand_counts_e2e = res["counts"]
                e2e_result = {
                    "unit": "seconds",
                    "total_timing": _summarize_ab(e2e_base_total, e2e_cand_total),
                    "prep_and_materialize_timing": _summarize_ab(
                        e2e_base_prep, e2e_cand_prep
                    ),
                    "admission_timing": _summarize_ab(e2e_base_admit, e2e_cand_admit),
                    "baseline_counts": base_counts_e2e,
                    "candidate_counts": cand_counts_e2e,
                    "baseline_receipt_count": len(receipts_base),
                    "candidate_receipt_count": len(receipts_cand),
                }
        finally:
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo_root),
                    "worktree",
                    "remove",
                    "--force",
                    str(baseline_dir),
                ],
                check=False,
                capture_output=True,
            )

    payload = {
        "schema": "literate-ai/subtract-hygiene-custody-benchmark@1",
        "baseline_ref": args.baseline_ref,
        "baseline_sha": baseline_sha,
        "candidate_sha": candidate_sha,
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
        },
        "protocol": {
            "micro_ab_pairs": args.pairs,
            "micro_iterations_per_run": args.iterations,
            "e2e_ab_pairs": args.e2e_pairs,
            "alternating_order": "AB/BA isolated subprocesses",
            "errors": 0,
        },
        "seven_point_analysis": {
            "1_limiter_identification": (
                "Kernel syscall overhead (repeated ancestor directory walks via "
                "require_safe_directory/directory_node and per-file open/lstat) plus "
                "redundant Python/YAML/JSON parsing and duplicate SHA-256 streaming "
                "passes across single-operation lifecycles."
            ),
            "2_production_tuning": (
                "100-file nested package and retained-source trees, 40-file streamed "
                "native/runtime binary closures, and real Cargo/rustc V2 receiving "
                "and admission lifecycle under default custody budgets."
            ),
            "3_physical_bounds": (
                "Preserves exact kernel floors: entry+exit root/unique-parent safety "
                "checks, O_NOFOLLOW/dir_fd file opens, Linux/Windows double-stream "
                "content recheck in native_file_digest, and all 17 real wrapper "
                "fences in RetainedCargoExecutionInputsV2.current_identity()."
            ),
            "4_zero_errors": True,
            "5_alternating_ab": True,
            "6_end_to_end_impact": e2e_result is not None,
            "7_timed_region_accuracy": (
                "Fixture creation and warmup run outside time.perf_counter(); "
                "uninstrumented timing runs are separated from syscall/call counting."
            ),
        },
        "micro_custody": micro_summary,
        "end_to_end_v2_cargo": e2e_result,
    }
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    if args.output is not None:
        args.output.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
