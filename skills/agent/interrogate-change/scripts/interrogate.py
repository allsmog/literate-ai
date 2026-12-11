#!/usr/bin/env python3
"""Execute candidate adversarial review reproducers and prune unproven findings."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

REPORT_SCHEMA = "literate-ai/interrogation-report@1"
_MAX_EXCERPT = 1500
_DEFAULT_TIMEOUT_SECONDS = 60.0


def _sanitize_excerpt(text: str) -> str:
    cleaned = text.strip()
    if len(cleaned) > _MAX_EXCERPT:
        return cleaned[: _MAX_EXCERPT - 3].rstrip() + "..."
    return cleaned


def _resolve_cwd(repository: Path, relative_cwd: str | None) -> Path:
    if not relative_cwd:
        return repository
    candidate = (repository / relative_cwd).resolve(strict=False)
    try:
        candidate.relative_to(repository)
    except ValueError as exc:
        raise ValueError(
            f"reproducer working directory escapes repository root: {relative_cwd!r}"
        ) from exc
    if not candidate.is_dir():
        raise ValueError(
            f"reproducer working directory does not exist: {relative_cwd!r}"
        )
    return candidate


def _diff_scope(repository: Path, diff_base: str | None) -> list[str]:
    if not diff_base:
        return []
    completed = subprocess.run(
        ("git", "-C", str(repository), "diff", "--name-only", f"{diff_base}...HEAD"),
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if completed.returncode != 0:
        return []
    return sorted(
        line.strip() for line in completed.stdout.splitlines() if line.strip()
    )


def interrogate_findings(
    repository: Path,
    candidate_findings: list[dict[str, object]],
    *,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    diff_base: str | None = None,
) -> dict[str, object]:
    """Run every candidate finding's reproducer and retain only proven defects."""

    repo = repository.resolve(strict=True)
    if not repo.is_dir():
        raise ValueError("repository must be an existing directory")
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")

    surviving: list[dict[str, object]] = []
    dropped: list[dict[str, object]] = []

    for index, raw in enumerate(candidate_findings):
        if not isinstance(raw, dict):
            raise ValueError(f"finding[{index}] must be a JSON object")
        finding_id = str(raw.get("id") or f"finding-{index + 1}")
        title = str(raw.get("title") or "").strip()
        severity = str(raw.get("severity") or "medium").strip().lower()
        claim = str(raw.get("claim") or "").strip()
        command = raw.get("command")
        relative_cwd = raw.get("cwd")
        match_output = raw.get("match_output")

        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(part, str) and part.strip() for part in command)
        ):
            dropped.append(
                {
                    "id": finding_id,
                    "title": title,
                    "severity": severity,
                    "claim": claim,
                    "status": "dropped",
                    "drop_reason": "missing_command",
                }
            )
            continue

        if relative_cwd is not None and not isinstance(relative_cwd, str):
            raise ValueError(f"finding[{index}].cwd must be a relative path string")
        cwd = _resolve_cwd(repo, relative_cwd)

        if match_output is not None and not isinstance(match_output, str):
            raise ValueError(f"finding[{index}].match_output must be a regex string")

        started = time.monotonic()
        try:
            completed = subprocess.run(
                tuple(command),
                cwd=str(cwd),
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            elapsed = time.monotonic() - started
            dropped.append(
                {
                    "id": finding_id,
                    "title": title,
                    "severity": severity,
                    "claim": claim,
                    "command": list(command),
                    "status": "dropped",
                    "drop_reason": "repro_timed_out",
                    "duration_seconds": round(elapsed, 3),
                }
            )
            continue
        except OSError as exc:
            elapsed = time.monotonic() - started
            dropped.append(
                {
                    "id": finding_id,
                    "title": title,
                    "severity": severity,
                    "claim": claim,
                    "command": list(command),
                    "status": "dropped",
                    "drop_reason": f"command_unavailable: {exc.strerror or exc}",
                    "duration_seconds": round(elapsed, 3),
                }
            )
            continue

        elapsed = time.monotonic() - started
        combined = (completed.stdout + "\n" + completed.stderr).strip()
        pattern_ok = True
        if match_output is not None:
            pattern_ok = re.search(match_output, combined) is not None

        if completed.returncode != 0 and pattern_ok:
            surviving.append(
                {
                    "id": finding_id,
                    "title": title,
                    "severity": severity,
                    "claim": claim,
                    "command": list(command),
                    "status": "proven",
                    "exit_code": completed.returncode,
                    "duration_seconds": round(elapsed, 3),
                    "output_excerpt": _sanitize_excerpt(combined),
                }
            )
        else:
            drop_reason = (
                "repro_passed" if completed.returncode == 0 else "output_mismatch"
            )
            dropped.append(
                {
                    "id": finding_id,
                    "title": title,
                    "severity": severity,
                    "claim": claim,
                    "command": list(command),
                    "status": "dropped",
                    "drop_reason": drop_reason,
                    "exit_code": completed.returncode,
                    "duration_seconds": round(elapsed, 3),
                    "output_excerpt": _sanitize_excerpt(combined),
                }
            )

    return {
        "schema": REPORT_SCHEMA,
        "diff_scope": _diff_scope(repo, diff_base),
        "total_candidates": len(candidate_findings),
        "proven_count": len(surviving),
        "dropped_count": len(dropped),
        "surviving_findings": surviving,
        "dropped_findings": dropped,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument("--findings", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--diff-base", default=None)
    parser.add_argument("--timeout", type=float, default=_DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument(
        "--fail-on-proven",
        action="store_true",
        help="exit 1 when one or more findings are proven by executable reproducers",
    )
    args = parser.parse_args(argv)

    raw = json.loads(args.findings.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("findings"), list):
        candidates = raw["findings"]
    elif isinstance(raw, list):
        candidates = raw
    else:
        print(
            "findings file must be a JSON array or {'findings': [...]}", file=sys.stderr
        )
        return 2

    try:
        report = interrogate_findings(
            args.repository,
            candidates,
            timeout_seconds=args.timeout,
            diff_base=args.diff_base,
        )
    except ValueError as exc:
        print(f"interrogate-change refused: {exc}", file=sys.stderr)
        return 2

    rendered = json.dumps(report, indent=2) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    if args.fail_on_proven and report["proven_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
