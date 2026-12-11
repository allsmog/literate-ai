#!/usr/bin/env python3
"""Fast (<2m) local pre-push gate: ruff lint, fast contract checks, and impact tests."""

from __future__ import annotations

import argparse
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

_BASELINE_CONTRACT_MODULES = (
    "tests.smoke.test_schema_catalog",
    "tests.smoke.test_agent_skill_catalog",
    "tests.critical.test_wire_contract_versions",
)
_IMPORT_RE_TEMPLATE = r"\b{module}\b"
_TARGET_BUDGET_SECONDS = 120.0


@dataclass(frozen=True, slots=True)
class StepResult:
    name: str
    passed: bool
    duration_seconds: float
    command: tuple[str, ...]
    detail: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "passed": self.passed,
            "duration_seconds": round(self.duration_seconds, 3),
            "command": list(self.command),
            "detail": self.detail,
        }


def _git_lines(repository: Path, *args: str) -> tuple[str, ...]:
    completed = subprocess.run(
        ("git", "-C", str(repository), *args),
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if completed.returncode != 0:
        return ()
    return tuple(line.strip() for line in completed.stdout.splitlines() if line.strip())


def discover_touched_paths(
    repository: Path, *, base_ref: str = "origin/main"
) -> tuple[str, ...]:
    """Return repository-relative POSIX paths touched in the working tree or branch."""

    status = subprocess.run(
        ("git", "-C", str(repository), "status", "--porcelain=v1", "-z"),
        check=False,
        capture_output=True,
        timeout=30,
    )
    touched: list[str] = []
    if status.returncode == 0 and status.stdout:
        entries = status.stdout.split(b"\0")
        index = 0
        while index < len(entries):
            raw = entries[index]
            index += 1
            if len(raw) < 4:
                continue
            code = raw[:2].decode("utf-8", errors="replace")
            path = raw[3:].decode("utf-8", errors="replace")
            if path:
                touched.append(path)
            if "R" in code or "C" in code:
                index += 1
    if touched:
        return tuple(sorted(set(touched)))

    merge_base = _git_lines(repository, "merge-base", "HEAD", base_ref)
    if merge_base:
        diff = _git_lines(repository, "diff", "--name-only", f"{merge_base[0]}...HEAD")
        if diff:
            return tuple(sorted(set(diff)))
    head_diff = _git_lines(repository, "diff", "--name-only", "HEAD~1..HEAD")
    return tuple(sorted(set(head_diff)))


def _test_module_name(repository: Path, test_path: Path) -> str:
    rel = test_path.relative_to(repository).with_suffix("")
    return ".".join(rel.parts)


def _existing_test_modules(repository: Path, modules: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    for mod in modules:
        path = repository.joinpath(*mod.split(".")).with_suffix(".py")
        if path.is_file():
            found.append(mod)
    return found


def select_impact_test_modules(
    repository: Path,
    touched_paths: tuple[str, ...],
    *,
    max_modules: int = 25,
) -> tuple[str, ...]:
    """Select targeted unit/smoke/critical test modules for *touched_paths*."""

    selected: list[str] = []
    seen: set[str] = set()

    def add(module_name: str) -> None:
        if module_name not in seen:
            seen.add(module_name)
            selected.append(module_name)

    tests_root = repository / "tests"
    candidate_test_files: list[Path] = []
    if tests_root.is_dir():
        for bucket in ("smoke", "critical"):
            bucket_dir = tests_root / bucket
            if bucket_dir.is_dir():
                candidate_test_files.extend(sorted(bucket_dir.glob("test_*.py")))
        candidate_test_files.extend(sorted(tests_root.glob("test_*.py")))

    test_contents: dict[Path, str] = {}
    for test_file in candidate_test_files:
        try:
            test_contents[test_file] = test_file.read_text(
                encoding="utf-8", errors="ignore"
            )
        except OSError:
            test_contents[test_file] = ""

    module_patterns: list[re.Pattern[str]] = []
    stem_tokens: set[str] = set()
    script_names: set[str] = set()

    for rel in touched_paths:
        path = repository / rel
        if (
            rel.startswith("tests/")
            and Path(rel).name.startswith("test_")
            and rel.endswith(".py")
        ):
            if path.is_file():
                add(_test_module_name(repository, path))
            continue

        if rel.startswith("src/") and rel.endswith(".py"):
            parts = Path(rel).with_suffix("").parts[1:]
            if parts:
                if parts[-1] == "__init__" and len(parts) >= 2:
                    parts = parts[:-1]
                dotted = ".".join(parts)
                module_patterns.append(
                    re.compile(_IMPORT_RE_TEMPLATE.format(module=re.escape(dotted)))
                )
                stem = parts[-1]
                if stem != "__init__" and len(stem) >= 4:
                    stem_tokens.add(stem)
        elif rel.startswith("scripts/") and rel.endswith(".py"):
            stem = Path(rel).stem
            if len(stem) >= 4:
                stem_tokens.add(stem)
                script_names.add(rel)
        elif rel == "SKILL.md" or (
            rel.startswith("skills/") and rel.endswith("SKILL.md")
        ):
            for mod in _existing_test_modules(
                repository,
                (
                    "tests.smoke.test_agent_skill_catalog",
                    "tests.smoke.test_agent_entrypoints",
                ),
            ):
                add(mod)
        elif rel.startswith("workflows/"):
            for mod in _existing_test_modules(
                repository, ("tests.smoke.test_models_workflows",)
            ):
                add(mod)
        elif rel.startswith("schemas/"):
            for mod in _existing_test_modules(repository, _BASELINE_CONTRACT_MODULES):
                add(mod)

    for test_file, text in test_contents.items():
        mod_name = _test_module_name(repository, test_file)
        if mod_name in seen:
            continue
        file_stem = test_file.stem
        if any(token in file_stem for token in stem_tokens):
            add(mod_name)
            continue
        if any(script in text for script in script_names):
            add(mod_name)
            continue
        if any(pattern.search(text) for pattern in module_patterns):
            add(mod_name)

    return tuple(selected[:max_modules])


def _resolve_ruff(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    for base in (Path(sys.executable).parent, Path(sys.executable).resolve().parent):
        sibling = base / "ruff"
        if sibling.is_file():
            return str(sibling)
        sibling_exe = sibling.with_suffix(".exe")
        if sibling_exe.is_file():
            return str(sibling_exe)
    return shutil.which("ruff")


def _run_subprocess(
    name: str,
    argv: tuple[str, ...],
    *,
    cwd: Path,
    env: dict[str, str],
) -> StepResult:
    started = time.monotonic()
    completed = subprocess.run(
        argv,
        cwd=str(cwd),
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    elapsed = time.monotonic() - started
    output = (completed.stdout + "\n" + completed.stderr).strip()
    detail = output[-2000:] if len(output) > 2000 else output
    return StepResult(
        name=name,
        passed=completed.returncode == 0,
        duration_seconds=elapsed,
        command=argv,
        detail=detail,
    )


def run_fast_check(
    repository: Path,
    *,
    ruff_binary: str | None = None,
    base_ref: str = "origin/main",
    explicit_paths: tuple[str, ...] | None = None,
    max_impact_tests: int = 25,
) -> dict[str, object]:
    """Execute the fast local pre-push gate and return a structured summary."""

    repo = repository.resolve(strict=True)
    total_start = time.monotonic()
    touched = (
        tuple(sorted(set(explicit_paths)))
        if explicit_paths is not None
        else discover_touched_paths(repo, base_ref=base_ref)
    )
    env = dict(os.environ)
    src_dir = repo / "src"
    python_paths = [str(src_dir), str(repo)] if src_dir.is_dir() else [str(repo)]
    env["PYTHONPATH"] = os.pathsep.join(python_paths)

    steps: list[StepResult] = []
    touched_py = tuple(
        rel for rel in touched if rel.endswith(".py") and (repo / rel).is_file()
    )

    # 1. Instant Python syntax compilation on touched files.
    compile_start = time.monotonic()
    compile_errors: list[str] = []
    for rel in touched_py:
        try:
            py_compile.compile(str(repo / rel), doraise=True)
        except py_compile.PyCompileError as exc:
            compile_errors.append(f"{rel}: {exc.msg}")
    steps.append(
        StepResult(
            name="py-compile-touched",
            passed=not compile_errors,
            duration_seconds=time.monotonic() - compile_start,
            command=("py_compile", *touched_py),
            detail="\n".join(compile_errors)
            if compile_errors
            else f"compiled {len(touched_py)} touched Python file(s)",
        )
    )

    # 2. Ruff lint check.
    ruff = _resolve_ruff(ruff_binary)
    lint_targets: list[str] = []
    if explicit_paths is not None:
        lint_targets.extend(touched_py)
    else:
        for default_dir in ("src", "tests", "scripts"):
            if (repo / default_dir).exists():
                lint_targets.append(default_dir)
        for rel in touched_py:
            if not rel.startswith(("src/", "tests/", "scripts/")):
                lint_targets.append(rel)
    if lint_targets:
        if ruff is None:
            steps.append(
                StepResult(
                    name="ruff-check",
                    passed=False,
                    duration_seconds=0.0,
                    command=("ruff", "check", *lint_targets),
                    detail=(
                        "ruff executable not found; run make dev-install or pass --ruff"
                    ),
                )
            )
        else:
            steps.append(
                _run_subprocess(
                    "ruff-check",
                    (ruff, "check", *lint_targets),
                    cwd=repo,
                    env=env,
                )
            )

    # 3. Fast static policy checks when present in repository.
    host_policy = repo / "scripts" / "check_host_path_policy.py"
    if host_policy.is_file():
        steps.append(
            _run_subprocess(
                "host-path-policy",
                (sys.executable, str(host_policy), str(repo)),
                cwd=repo,
                env=env,
            )
        )
    roadmap_check = repo / "scripts" / "check_roadmap_dependencies.py"
    if roadmap_check.is_file() and (repo / "literate.project.json").is_file():
        steps.append(
            _run_subprocess(
                "roadmap-dependencies",
                (sys.executable, str(roadmap_check), str(repo)),
                cwd=repo,
                env=env,
            )
        )

    # 4. Fast baseline contract checks + impact-selected unit tests.
    baseline_mods = _existing_test_modules(repo, _BASELINE_CONTRACT_MODULES)
    impact_mods = select_impact_test_modules(
        repo, touched, max_modules=max_impact_tests
    )
    combined_mods = tuple(dict.fromkeys([*baseline_mods, *impact_mods]))
    if combined_mods:
        steps.append(
            _run_subprocess(
                "contract-and-impact-tests",
                (sys.executable, "-m", "unittest", *combined_mods),
                cwd=repo,
                env=env,
            )
        )

    total_seconds = time.monotonic() - total_start
    passed = all(step.passed for step in steps)
    return {
        "schema": "literate-ai/fast-check-report@1",
        "passed": passed,
        "within_budget": total_seconds <= _TARGET_BUDGET_SECONDS,
        "budget_seconds": _TARGET_BUDGET_SECONDS,
        "total_duration_seconds": round(total_seconds, 3),
        "touched_paths": list(touched),
        "baseline_contract_modules": baseline_mods,
        "impact_test_modules": list(impact_mods),
        "steps": [step.to_dict() for step in steps],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument("--ruff", default=None)
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--paths", nargs="*", default=None)
    parser.add_argument("--max-impact-tests", type=int, default=25)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--json", action="store_true", dest="emit_json")
    args = parser.parse_args(argv)

    report = run_fast_check(
        args.repository,
        ruff_binary=args.ruff,
        base_ref=args.base_ref,
        explicit_paths=tuple(args.paths) if args.paths is not None else None,
        max_impact_tests=args.max_impact_tests,
    )
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.emit_json:
        print(json.dumps(report, indent=2))
    else:
        for step in report["steps"]:
            status = "PASS" if step["passed"] else "FAIL"
            print(f"[{status}] {step['name']} ({step['duration_seconds']:.2f}s)")
            if not step["passed"] and step["detail"]:
                print(step["detail"], file=sys.stderr)
        print(
            f"fast-check: {'PASSED' if report['passed'] else 'FAILED'} in "
            f"{report['total_duration_seconds']:.2f}s "
            f"(budget <= {report['budget_seconds']:.0f}s; "
            f"{len(report['impact_test_modules'])} impact module(s))"
        )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
