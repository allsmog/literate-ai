#!/usr/bin/env python3
"""Generate and audit a project-local native verification skill and feature map."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

FEATURE_MAP_SCHEMA = "literate-ai/native-verify-feature-map@1"
REQUIRED_SECTIONS = ("Launch", "Doctor", "Drive", "Evidence", "Cleanup")
_IGNORED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        "_build",
        "build",
        "dist",
        "target",
        "litai",
        ".literate",
    }
)
_SOURCE_ROOT_CANDIDATES = ("src", "lib", "app", "pkg", "cmd", "packages")
_MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9_.-]+)\s*:(?!=)")


def _safe_child(root: Path, relative: Path) -> Path:
    if relative.is_absolute():
        raise ValueError(f"path must be repository-relative: {relative}")
    if any(part == ".." for part in relative.parts):
        raise ValueError(f"path cannot traverse parent directories: {relative}")
    target = root / relative
    # Walk ancestors to reject symlink escapes before creating or reading files.
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            resolved = current.resolve(strict=False)
            try:
                resolved.relative_to(root)
            except ValueError as exc:
                raise ValueError(
                    f"symbolic link escapes repository root: {relative.as_posix()}"
                ) from exc
    resolved_target = target.resolve(strict=False)
    try:
        resolved_target.relative_to(root)
    except ValueError as exc:
        raise ValueError(
            f"target escapes repository root: {relative.as_posix()}"
        ) from exc
    return target


def _detect_make_targets(makefile: Path) -> set[str]:
    targets: set[str] = set()
    try:
        for line in makefile.read_text(encoding="utf-8", errors="ignore").splitlines():
            match = _MAKE_TARGET_RE.match(line)
            if match is not None and not match.group(1).startswith("."):
                targets.add(match.group(1))
    except OSError:
        return set()
    return targets


def _detect_native_ecosystems(repo: Path) -> dict[str, object]:
    ecosystems: list[str] = []
    doctor_commands: list[str] = []
    launch_commands: list[str] = []
    drive_commands: list[str] = []

    makefile = repo / "Makefile"
    make_targets = _detect_make_targets(makefile) if makefile.is_file() else set()
    if make_targets:
        ecosystems.append("make")
        doctor_commands.append("make --version")
        for target in ("fast-check", "test", "check", "lint", "validate"):
            if target in make_targets:
                drive_commands.append(f"make {target}")
        for target in ("build", "run", "dev"):
            if target in make_targets:
                launch_commands.append(f"make {target}")

    if (repo / "pyproject.toml").is_file() or (repo / "setup.py").is_file():
        ecosystems.append("python")
        doctor_commands.append("python3 --version")
        if not any(
            "make test" in cmd or "make fast-check" in cmd for cmd in drive_commands
        ):
            if (repo / "tests").is_dir():
                drive_commands.append("python3 -m unittest discover -s tests")
            else:
                drive_commands.append("python3 -m compileall -q .")

    if (repo / "package.json").is_file():
        ecosystems.append("node")
        doctor_commands.append("node --version && npm --version")
        try:
            pkg = json.loads((repo / "package.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pkg = {}
        scripts = pkg.get("scripts", {}) if isinstance(pkg, dict) else {}
        if isinstance(scripts, dict):
            if "test" in scripts:
                drive_commands.append("npm test")
            if "build" in scripts:
                launch_commands.append("npm run build")

    if (repo / "Cargo.toml").is_file():
        ecosystems.append("rust")
        doctor_commands.append("cargo --version && rustc --version")
        drive_commands.append("cargo test")
        launch_commands.append("cargo build")

    if (repo / "go.mod").is_file():
        ecosystems.append("go")
        doctor_commands.append("go version")
        drive_commands.append("go test ./...")
        launch_commands.append("go build ./...")

    if (repo / "mix.exs").is_file():
        ecosystems.append("elixir")
        doctor_commands.append("elixir --version && mix --version")
        drive_commands.append("mix test")

    if not doctor_commands:
        doctor_commands.append("git status --short")
    if not launch_commands:
        launch_commands.append(
            "Inspect native build/run entrypoint before invoking host code"
        )
    if not drive_commands:
        drive_commands.append("Run the repository's native test command")

    return {
        "ecosystems": sorted(set(ecosystems)),
        "doctor_commands": list(dict.fromkeys(doctor_commands)),
        "launch_commands": list(dict.fromkeys(launch_commands)),
        "drive_commands": list(dict.fromkeys(drive_commands)),
    }


def _discover_source_units(repo: Path) -> list[str]:
    units: list[str] = []
    for root_name in _SOURCE_ROOT_CANDIDATES:
        candidate = repo / root_name
        if not candidate.is_dir() or candidate.is_symlink():
            continue
        children = [
            child
            for child in sorted(candidate.iterdir())
            if not child.name.startswith(".")
            and child.name not in _IGNORED_DIRS
            and not child.is_symlink()
        ]
        sub_dirs = [c for c in children if c.is_dir()]
        if sub_dirs:
            for sub in sub_dirs:
                units.append(sub.relative_to(repo).as_posix())
        else:
            units.append(candidate.relative_to(repo).as_posix())
    if not units:
        for child in sorted(repo.iterdir()):
            if (
                child.is_file()
                and not child.is_symlink()
                and child.suffix
                in {".py", ".js", ".ts", ".rs", ".go", ".c", ".cpp", ".ex"}
            ):
                units.append(child.relative_to(repo).as_posix())
    return sorted(set(units))


def _render_skill(
    project_name: str, detected: dict[str, object], feature_map_rel: str
) -> str:
    launch_lines = "\n".join(f"- `{cmd}`" for cmd in detected["launch_commands"])
    doctor_lines = "\n".join(f"- `{cmd}`" for cmd in detected["doctor_commands"])
    drive_lines = "\n".join(f"- `{cmd}`" for cmd in detected["drive_commands"])
    ecosystems = ", ".join(detected["ecosystems"]) or "native"
    return (
        "---\n"
        f"name: verify-{project_name}\n"
        "description: >\n"
        f"  Project-local native verification skill for {project_name} ({ecosystems})\n"
        "  generated without spec-led conversion. Keep honest with feature-map check.\n"
        "---\n\n"
        f"# Verify {project_name}\n\n"
        f"Feature map: `{feature_map_rel}`.\n\n"
        "## Launch\n\n"
        "Use native build/run entrypoints in place without moving repository "
        "source:\n\n"
        f"{launch_lines}\n\n"
        "## Doctor\n\n"
        "Run read-only host toolchain checks before driving tests "
        "(never auto-install):\n\n"
        f"{doctor_lines}\n\n"
        "## Drive\n\n"
        "Exercise native verification commands mapped to touched feature units:\n\n"
        f"{drive_lines}\n\n"
        "## Evidence\n\n"
        "- Capture exact command argv, exit status, and failing/passing test "
        "counts.\n"
        "- Bind verification claims to the current Git HEAD and touched paths.\n"
        "- Do not report unexecuted checks or prose-only self-certification as "
        "passing.\n\n"
        "## Cleanup\n\n"
        "- Remove only disposable temporary directories or background processes "
        "created during verification.\n"
        "- Leave tracked native source, manifests, and tests unmodified "
        "(`git status` clean).\n"
    )


def build_plan(
    repository: Path,
    *,
    skill_rel: Path = Path("litai/skills/agent/verify-project/SKILL.md"),
    feature_map_rel: Path = Path("litai/verification/feature-map.json"),
) -> dict[str, object]:
    repo = repository.resolve(strict=True)
    if not repo.is_dir():
        raise ValueError("repository must be an existing directory")
    _safe_child(repo, skill_rel)
    _safe_child(repo, feature_map_rel)

    detected = _detect_native_ecosystems(repo)
    units = _discover_source_units(repo)
    raw_name = re.sub(r"[^a-z0-9-]+", "-", repo.name.lower()).strip("-") or "project"
    feature_map = {
        "schema": FEATURE_MAP_SCHEMA,
        "project": raw_name,
        "ecosystems": detected["ecosystems"],
        "verification_skill": skill_rel.as_posix(),
        "doctor_commands": detected["doctor_commands"],
        "features": [
            {
                "id": re.sub(r"[^a-z0-9-]+", "-", unit.lower()).strip("-"),
                "path": unit,
                "verify_commands": detected["drive_commands"],
            }
            for unit in units
        ],
    }
    skill_content = _render_skill(raw_name, detected, feature_map_rel.as_posix())
    return {
        "schema": "literate-ai/native-verify-skill-plan@1",
        "skill_path": skill_rel.as_posix(),
        "feature_map_path": feature_map_rel.as_posix(),
        "ecosystems": detected["ecosystems"],
        "feature_count": len(feature_map["features"]),
        "feature_map": feature_map,
        "skill_content": skill_content,
    }


def generate_verify_skill(
    repository: Path,
    *,
    skill_rel: Path = Path("litai/skills/agent/verify-project/SKILL.md"),
    feature_map_rel: Path = Path("litai/verification/feature-map.json"),
) -> dict[str, object]:
    repo = repository.resolve(strict=True)
    plan = build_plan(repo, skill_rel=skill_rel, feature_map_rel=feature_map_rel)
    skill_target = _safe_child(repo, skill_rel)
    map_target = _safe_child(repo, feature_map_rel)
    skill_target.parent.mkdir(parents=True, exist_ok=True)
    map_target.parent.mkdir(parents=True, exist_ok=True)
    skill_target.write_text(str(plan["skill_content"]), encoding="utf-8")
    map_target.write_text(
        json.dumps(plan["feature_map"], indent=2) + "\n", encoding="utf-8"
    )
    return {
        "schema": "literate-ai/native-verify-skill-result@1",
        "written": [skill_rel.as_posix(), feature_map_rel.as_posix()],
        "ecosystems": plan["ecosystems"],
        "feature_count": plan["feature_count"],
    }


def check_verify_skill(
    repository: Path,
    *,
    skill_rel: Path = Path("litai/skills/agent/verify-project/SKILL.md"),
    feature_map_rel: Path = Path("litai/verification/feature-map.json"),
) -> dict[str, object]:
    repo = repository.resolve(strict=True)
    issues: list[str] = []
    skill_target = _safe_child(repo, skill_rel)
    map_target = _safe_child(repo, feature_map_rel)

    if not skill_target.is_file():
        issues.append(f"missing verification skill: {skill_rel.as_posix()}")
    else:
        text = skill_target.read_text(encoding="utf-8")
        for section in REQUIRED_SECTIONS:
            if f"## {section}" not in text:
                issues.append(
                    f"verification skill missing required section '## {section}'"
                )

    if not map_target.is_file():
        issues.append(f"missing feature map: {feature_map_rel.as_posix()}")
    else:
        try:
            payload = json.loads(map_target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            issues.append(f"invalid feature map JSON: {exc}")
            payload = None
        if isinstance(payload, dict):
            if payload.get("schema") != FEATURE_MAP_SCHEMA:
                issues.append("feature map schema mismatch")
            features = payload.get("features")
            if not isinstance(features, list):
                issues.append("feature map 'features' must be a list")
            else:
                mapped_paths: set[str] = set()
                for index, entry in enumerate(features):
                    if not isinstance(entry, dict):
                        issues.append(f"feature[{index}] must be an object")
                        continue
                    rel_path = entry.get("path")
                    cmds = entry.get("verify_commands")
                    if not isinstance(rel_path, str) or not rel_path:
                        issues.append(f"feature[{index}] missing path")
                        continue
                    mapped_paths.add(rel_path)
                    try:
                        resolved = _safe_child(repo, Path(rel_path))
                    except ValueError as exc:
                        issues.append(str(exc))
                        continue
                    if not resolved.exists():
                        issues.append(
                            f"stale feature-map path does not exist: {rel_path}"
                        )
                    if not isinstance(cmds, list) or not cmds:
                        issues.append(f"feature[{index}] has no verify_commands")

                live_units = set(_discover_source_units(repo))
                unmapped = sorted(live_units - mapped_paths)
                for unit in unmapped:
                    issues.append(f"unmapped native source unit: {unit}")
        elif payload is not None:
            issues.append("feature map root must be a JSON object")

    return {
        "schema": "literate-ai/native-verify-skill-check@1",
        "passed": not issues,
        "issues": issues,
        "skill_path": skill_rel.as_posix(),
        "feature_map_path": feature_map_rel.as_posix(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument(
        "--mode",
        choices=("plan", "generate", "check"),
        default="plan",
    )
    parser.add_argument(
        "--skill-path",
        type=Path,
        default=Path("litai/skills/agent/verify-project/SKILL.md"),
    )
    parser.add_argument(
        "--feature-map-path",
        type=Path,
        default=Path("litai/verification/feature-map.json"),
    )
    args = parser.parse_args(argv)

    try:
        if args.mode == "plan":
            result = build_plan(
                args.repository,
                skill_rel=args.skill_path,
                feature_map_rel=args.feature_map_path,
            )
            exit_code = 0
        elif args.mode == "generate":
            result = generate_verify_skill(
                args.repository,
                skill_rel=args.skill_path,
                feature_map_rel=args.feature_map_path,
            )
            exit_code = 0
        else:
            result = check_verify_skill(
                args.repository,
                skill_rel=args.skill_path,
                feature_map_rel=args.feature_map_path,
            )
            exit_code = 0 if result["passed"] else 1
    except ValueError as exc:
        print(f"generate-verify-skill refused: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
