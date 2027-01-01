"""Isolated command execution, test-weakening checks, and patch application."""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import platform
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

import literate_ai.adapters.shadow.git_transport as _gt
from literate_ai._filesystem import path_is_link_or_reparse
from literate_ai.adapters.builders._errors import BuildError
from literate_ai.adapters.builders._process import run_bounded_process
from literate_ai.security.isolation.contracts import (
    ContainmentControl,
    ContainmentStage,
    IsolationDecision,
    IsolationLevel,
    IsolationObservation,
    IsolationPolicy,
    IsolationRequest,
    StageIsolationRule,
)
from literate_ai.security.isolation.evaluation import evaluate_isolation_policy

from .errors import ShadowError
from .git_transport import _canonical_sha256, _validate_sha256

_MAX_MANIFEST_BYTES = 64 * 1024


_MAX_PATCH_BYTES = 512 * 1024


_MAX_PATCH_OPERATIONS = 64


_MAX_DECLARED_OUTPUT_BYTES = 16 * 1024 * 1024


_MAX_OUTPUT_PREVIEW_BYTES = 4096


_MAX_PROCESS_STDOUT_BYTES = 2 * 1024 * 1024


_MAX_PROCESS_STDERR_BYTES = 256 * 1024


_MAX_REPLAYS = 5


_DEFAULT_TIMEOUT_SECONDS = 30.0


_MAX_TIMEOUT_SECONDS = 300.0


_SUPPORTED_STAGES = frozenset(
    {"build", "test", "execute", "accept", "package", "retained-harness"}
)


_SUPPORTED_KINDS = frozenset(
    {"build", "test", "execute", "accept", "package", "lint", "docs"}
)


_SAFE_ENV_KEYS = frozenset(
    {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TZ",
    }
)


_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)


_TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:tests?/|test_[^/]+|[^/]+_test\.[^/]+|[^/]+\.(?:test|spec)\.[^/]+|"
    r"conftest\.py|oracle[^/]*\.[^/]+)",
    re.IGNORECASE,
)


_UNITTEST_RAN_RE = re.compile(r"Ran\s+(\d+)\s+tests?\s+in\s+")


_UNITTEST_SKIP_RE = re.compile(r"skipped=(\d+)")


_UNITTEST_FAIL_RE = re.compile(r"failures=(\d+)")


_UNITTEST_ERR_RE = re.compile(r"errors=(\d+)")


_UNITTEST_EXPECTED_FAIL_RE = re.compile(r"expected failures=(\d+)")


_UNITTEST_UNEXPECTED_SUCCESS_RE = re.compile(r"unexpected successes=(\d+)")


_PYTEST_BANNER_RE = re.compile(r"={3,}\s+(.+?)\s+={3,}")


_PYTEST_SUMMARY_RE = re.compile(
    r"(\d+)\s+(passed|failed|skipped|error|errors|deselected|xfailed|xpassed)\b"
)


_PYTEST_NO_TESTS_RE = re.compile(r"\bno tests ran\b|\bcollected 0 items\b")


_WEAKENING_RE = re.compile(
    r"(?:\b(?:skipTest|unittest\.skip(?:If|Unless)?|expectedFailure|"
    r"pytest\.skip|pytest\.xfail|pytest\.mark\.(?:skip|skipif|xfail))\b|"
    r"from\s+unittest\s+import\s+[^\n]*\b(?:skip(?:If|Unless)?|expectedFailure)\b|"
    r"from\s+pytest\s+import\s+[^\n]*\b(?:skip|xfail|mark)\b|"
    r"@\s*(?:skip(?:If|Unless)?|expectedFailure|mark\.(?:skip|skipif|xfail))\b)"
)


_PORTABLE_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")


def _safe_repo_relpath(
    value: object, code: str = "shadow.path_invalid", *, allow_root: bool = False
) -> str:
    sh = _gt
    rel = sh._operation_path(value, allow_root=allow_root)
    if rel == ".":
        return rel
    for segment in rel.split("/"):
        if segment.lower() == ".git":
            raise ShadowError(code, "Repository path cannot target .git administration")
        if any(ord(ch) < 32 or ch in '<>:"|?*' for ch in segment):
            raise ShadowError(code, f"Unsafe path character in {rel!r}")
        if segment.endswith((" ", ".")):
            raise ShadowError(code, f"Unsafe trailing character in path {rel!r}")
        stem = segment.split(".", 1)[0].lower()
        if stem in _WINDOWS_RESERVED_NAMES:
            raise ShadowError(code, f"Reserved Windows path segment in {rel!r}")
    return rel


def _portable_path_key(rel: str) -> str:
    return unicodedata.normalize("NFC", rel).casefold()


def _assert_no_link_ancestors(root: Path, rel: str, code: str) -> Path:
    current = root
    for segment in rel.split("/"):
        current = current / segment
        if path_is_link_or_reparse(current):
            raise ShadowError(code, f"Symlink or reparse point refused at {rel!r}")
    return current


def _resolve_tool(name: str) -> str | None:
    if name in {"python", "python3"}:
        return sys.executable
    return shutil.which(name)


def _expand_argv(argv: list[str]) -> list[str]:
    expanded = []
    for token in argv:
        if token == "{python}":
            expanded.append(sys.executable)
        else:
            expanded.append(token)
    return expanded


def _target_platform_tokens() -> tuple[str, str]:
    raw_os = platform.system().lower()
    os_name = {"darwin": "macos", "windows": "windows", "linux": "linux"}.get(
        raw_os, re.sub(r"[^a-z0-9._-]", "-", raw_os) or "unknown"
    )
    raw_arch = platform.machine().lower()
    arch = {
        "x86_64": "x86_64",
        "amd64": "x86_64",
        "arm64": "arm64",
        "aarch64": "arm64",
    }.get(raw_arch, re.sub(r"[^a-z0-9._-]", "-", raw_arch) or "unknown")
    return os_name, arch


def _probe_bwrap(tool: str) -> bool:
    binds: list[str] = []
    for root in ("/usr", "/lib", "/lib64", "/bin"):
        if Path(root).exists():
            binds.extend(["--ro-bind", root, root])
    true_bin = shutil.which("true") or "/bin/true"
    try:
        res = run_bounded_process(
            [
                tool,
                "--die-with-parent",
                "--new-session",
                "--unshare-all",
                *binds,
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--",
                true_bin,
            ],
            cwd=None,
            environment={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            timeout_seconds=2.0,
            stdout_limit_bytes=1024,
            stderr_limit_bytes=1024,
            error_prefix="shadow.bwrap_probe",
            terminate_descendants=True,
            trace=False,
        )
        return res.returncode == 0
    except BuildError:
        return False


def _containment_stage_for(shadow_stage: str) -> ContainmentStage:
    if shadow_stage == "build":
        return ContainmentStage.BUILD
    if shadow_stage == "test":
        return ContainmentStage.GENERATED_TEST
    return ContainmentStage.APPLICATION_EXECUTION


def _evaluate_containment(
    operation_id: str,
    subject_identity: str,
    requested_level_name: str,
    shadow_stage: str,
) -> tuple[IsolationDecision, dict[str, object]]:
    level = IsolationLevel(requested_level_name)
    stage = _containment_stage_for(shadow_stage)
    target_os, target_arch = _target_platform_tokens()
    base_controls = (
        ContainmentControl.MINIMAL_ENVIRONMENT,
        ContainmentControl.NO_CREDENTIALS,
        ContainmentControl.OUTPUT_LIMIT,
        ContainmentControl.PROCESS_TREE_TERMINATION,
        ContainmentControl.RESOURCE_LIMITS,
        ContainmentControl.SEPARATE_OUTPUTS,
        ContainmentControl.WALL_TIME_LIMIT,
    )
    policy = IsolationPolicy(
        policy_id="shadow-lifecycle-containment",
        rules=(
            StageIsolationRule(
                stage=ContainmentStage.APPLICATION_EXECUTION,
                minimum_level=IsolationLevel.PROCESS_LIMITED,
                required_controls=base_controls,
            ),
            StageIsolationRule(
                stage=ContainmentStage.BUILD,
                minimum_level=IsolationLevel.PROCESS_LIMITED,
                required_controls=base_controls,
            ),
            StageIsolationRule(
                stage=ContainmentStage.GENERATED_TEST,
                minimum_level=IsolationLevel.PROCESS_LIMITED,
                required_controls=base_controls,
            ),
        ),
        allow_host_yolo=False,
    )
    request = IsolationRequest(
        operation_id=re.sub(r"[^a-z0-9._-]", "-", operation_id.lower())[:64] or "op",
        stage=stage,
        subject_identity=subject_identity,
        target_os=target_os,
        target_architecture=target_arch,
        requested_level=level,
        required_controls=(
            (
                ContainmentControl.NETWORK_DENIED,
                ContainmentControl.NO_DEVICES,
                ContainmentControl.READ_ONLY_INPUTS,
            )
            if level in {IsolationLevel.OS_SANDBOXED, IsolationLevel.VM_ISOLATED}
            else ()
        ),
    )
    observation: IsolationObservation | None = None
    backend_tool: str | None = None
    if level is IsolationLevel.PROCESS_LIMITED:
        observation = IsolationObservation(
            request_identity=request.identity,
            policy_identity=policy.identity,
            backend_id="bounded-process-tree",
            backend_version="1",
            backend_identity=_canonical_sha256({"backend": "bounded-process-tree@1"}),
            execution_identity=_canonical_sha256(
                {
                    "operation": operation_id,
                    "subject": subject_identity,
                    "level": level.value,
                }
            ),
            target_os=target_os,
            target_architecture=target_arch,
            achieved_level=IsolationLevel.PROCESS_LIMITED,
            enforced_controls=base_controls,
            complete=True,
        )
    elif level is IsolationLevel.OS_SANDBOXED:
        candidate_tool = shutil.which("bwrap") if target_os == "linux" else None
        if candidate_tool is not None and _probe_bwrap(candidate_tool):
            backend_tool = candidate_tool
        if backend_tool is not None:
            enforced = tuple(
                sorted(
                    {
                        *base_controls,
                        ContainmentControl.NETWORK_DENIED,
                        ContainmentControl.NO_DEVICES,
                        ContainmentControl.READ_ONLY_INPUTS,
                    },
                    key=lambda item: item.value,
                )
            )
            observation = IsolationObservation(
                request_identity=request.identity,
                policy_identity=policy.identity,
                backend_id="os-sandbox-bwrap",
                backend_version="1",
                backend_identity=_canonical_sha256({"backend_tool": backend_tool}),
                execution_identity=_canonical_sha256(
                    {
                        "operation": operation_id,
                        "subject": subject_identity,
                        "level": level.value,
                    }
                ),
                target_os=target_os,
                target_architecture=target_arch,
                achieved_level=IsolationLevel.OS_SANDBOXED,
                enforced_controls=enforced,
                complete=True,
            )
    decision = evaluate_isolation_policy(request, policy, observation)
    return decision, {
        "requested_level": level.value,
        "status": decision.status.value,
        "reason_code": decision.reason_code,
        "achieved_level": (
            None if decision.achieved_level is None else decision.achieved_level.value
        ),
        "backend_tool": backend_tool,
        "decision_identity": decision.identity,
    }


def _normalize_path_mapping(
    raw_mapping: object, code: str = "shadow.export_mapping_invalid"
) -> dict[str, str]:
    if not raw_mapping:
        return {}
    if not isinstance(raw_mapping, dict):
        raise ShadowError(code, "path_mapping must be a JSON object")
    normalized: dict[str, str] = {}
    keys_folded: set[str] = set()
    targets_folded: set[str] = set()
    for raw_shadow, raw_upstream in raw_mapping.items():
        shadow_key = _safe_repo_relpath(raw_shadow, code)
        upstream_val = _safe_repo_relpath(raw_upstream, code)
        folded_key = _portable_path_key(shadow_key)
        folded_target = _portable_path_key(upstream_val)
        if folded_key in keys_folded:
            raise ShadowError(
                code, f"Ambiguous or colliding shadow path_mapping key {shadow_key!r}"
            )
        if folded_target in targets_folded:
            raise ShadowError(
                code,
                f"Ambiguous or colliding inverse path_mapping target {upstream_val!r}",
            )
        keys_folded.add(folded_key)
        targets_folded.add(folded_target)
        normalized[shadow_key] = upstream_val
    return normalized


def _materialize_commit_tree(
    repository: Path,
    commit: str,
    destination: Path,
    *,
    path_mapping: dict[str, str] | None = None,
) -> tuple[list[dict[str, object]], str]:
    sh = _gt
    entries, inventory_identity = sh._pr_source_entries(repository, commit)
    normalized_mapping = _normalize_path_mapping(
        path_mapping or {}, "shadow.stage_invalid"
    )
    upstream_to_shadow = {up: sh_p for sh_p, up in normalized_mapping.items()}
    destination.mkdir(mode=0o700, exist_ok=True)
    deadline = time.monotonic() + sh._MAX_STAGE_SECONDS
    projected_entries: list[dict[str, object]] = []
    seen_projected: set[str] = set()
    for entry in entries:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ShadowError(
                "shadow.stage_timeout", "Source materialization timed out"
            )
        upstream_rel = str(entry["path"])
        projected_rel = upstream_to_shadow.get(upstream_rel, upstream_rel)
        folded = _portable_path_key(projected_rel)
        if folded in seen_projected:
            raise ShadowError(
                "shadow.stage_invalid",
                f"Projected shadow path collision at {projected_rel!r}",
            )
        seen_projected.add(folded)
        target = destination / projected_rel
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        blob = sh._pr_source_blob(
            repository,
            str(entry["object"]),
            int(entry["bytes"]),
            timeout=max(1, min(30, int(remaining))),
        )
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(target, flags, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            if os.name != "nt":
                os.fchmod(
                    stream.fileno(),
                    0o700 if entry["mode"] == "100755" else 0o600,
                )
            stream.write(blob)
            stream.flush()
        projected_entry = dict(entry)
        projected_entry["path"] = projected_rel
        projected_entries.append(projected_entry)
    sh._verify_pr_source_files(destination, projected_entries)
    return projected_entries, inventory_identity


def _snapshot_tree_digests(root: Path) -> dict[str, tuple[int, str, int]]:
    sh = _gt
    digests: dict[str, tuple[int, str, int]] = {}
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        cur_path = Path(current)
        if path_is_link_or_reparse(cur_path):
            raise ShadowError(
                "shadow.stage_invalid", "Unsafe symlink in isolated source tree"
            )
        for dname in dirnames:
            dir_path = cur_path / dname
            if path_is_link_or_reparse(dir_path) or not dir_path.is_dir():
                raise ShadowError(
                    "shadow.stage_invalid",
                    "Unsafe directory symlink in isolated source tree",
                )
            rel_dir = dir_path.relative_to(root).as_posix()
            mode = 0 if os.name == "nt" else (dir_path.lstat().st_mode & 0o777)
            digests[f"dir:{rel_dir}"] = (0, "dir", mode)
        for name in filenames:
            file_path = cur_path / name
            if path_is_link_or_reparse(file_path) or not file_path.is_file():
                raise ShadowError(
                    "shadow.stage_invalid", "Unsafe file in isolated source tree"
                )
            rel = file_path.relative_to(root).as_posix()
            raw = sh._bounded_file(file_path, sh._MAX_STAGE_FILE_BYTES)
            mode = 0 if os.name == "nt" else (file_path.lstat().st_mode & 0o777)
            digests[f"file:{rel}"] = (len(raw), hashlib.sha256(raw).hexdigest(), mode)
    return digests


def _copy_isolated_source_tree(source: Path, dest: Path) -> None:
    dest.mkdir(mode=0o700)
    for current, dirnames, filenames in os.walk(source, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        filenames.sort()
        cur_path = Path(current)
        rel_dir = cur_path.relative_to(source)
        target_dir = dest if rel_dir == Path(".") else (dest / rel_dir)
        target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name in filenames:
            src_file = cur_path / name
            if path_is_link_or_reparse(src_file) or not src_file.is_file():
                raise ShadowError(
                    "shadow.stage_invalid", "Unsafe source file refused during copy"
                )
            dst_file = target_dir / name
            raw = src_file.read_bytes()
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(dst_file, flags, 0o600)
            with os.fdopen(fd, "wb") as handle:
                if os.name != "nt":
                    mode = src_file.stat().st_mode
                    os.fchmod(handle.fileno(), 0o700 if (mode & 0o111) else 0o600)
                handle.write(raw)
                handle.flush()


def _build_minimal_environment(
    source_root: Path,
    output_dir: Path,
    home_dir: Path,
    tmp_dir: Path,
    test_report_path: Path,
) -> dict[str, str]:
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        if key.upper() in _SAFE_ENV_KEYS:
            env[key] = value
    env["HOME"] = str(home_dir)
    env["USERPROFILE"] = str(home_dir)
    env["TMPDIR"] = str(tmp_dir)
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["LITAI_SHADOW_SOURCE_DIR"] = str(source_root)
    env["LITAI_SHADOW_OUTPUT_DIR"] = str(output_dir)
    env["LITAI_SHADOW_TEST_REPORT"] = str(test_report_path)
    return env


def _parse_test_inventory(
    test_report_path: Path, stdout_text: str, stderr_text: str
) -> dict[str, object] | None:
    sh = _gt
    if test_report_path.is_file() and not path_is_link_or_reparse(test_report_path):
        try:
            raw = sh._bounded_file(test_report_path, 256 * 1024)
            data = json.loads(raw)
        except (ShadowError, UnicodeError, json.JSONDecodeError):
            return {"source": "report", "valid": False, "reason": "malformed-report"}
        if isinstance(data, dict) and all(
            isinstance(data.get(field), int) and not isinstance(data.get(field), bool)
            for field in ("discovered", "executed", "passed", "failed", "skipped")
        ):
            discovered = int(data["discovered"])
            executed = int(data["executed"])
            passed = int(data["passed"])
            failed = int(data["failed"])
            skipped = int(data["skipped"])
            if (
                min(discovered, executed, passed, failed, skipped) < 0
                or executed > discovered
                or passed + failed + skipped != executed
            ):
                return {
                    "source": "report",
                    "valid": False,
                    "reason": "inconsistent-counts",
                }
            return {
                "source": "report",
                "valid": True,
                "discovered": discovered,
                "executed": executed,
                "passed": passed,
                "failed": failed,
                "skipped": skipped,
                "cases": (
                    list(data["cases"])
                    if isinstance(data.get("cases"), list)
                    and all(isinstance(item, str) for item in data["cases"])
                    else []
                ),
            }
        return {"source": "report", "valid": False, "reason": "schema-invalid"}
    combined = stdout_text + "\n" + stderr_text
    match = _UNITTEST_RAN_RE.search(combined)
    if match:
        executed = int(match.group(1))
        skipped = int(m.group(1)) if (m := _UNITTEST_SKIP_RE.search(combined)) else 0
        failed = int(m.group(1)) if (m := _UNITTEST_FAIL_RE.search(combined)) else 0
        errors = int(m.group(1)) if (m := _UNITTEST_ERR_RE.search(combined)) else 0
        expected_failures = (
            int(m.group(1)) if (m := _UNITTEST_EXPECTED_FAIL_RE.search(combined)) else 0
        )
        unexpected_successes = (
            int(m.group(1))
            if (m := _UNITTEST_UNEXPECTED_SUCCESS_RE.search(combined))
            else 0
        )
        total_skipped = skipped + expected_failures
        total_failed = failed + errors + unexpected_successes
        passed = max(0, executed - total_skipped - total_failed)
        return {
            "source": "unittest-output",
            "valid": True,
            "discovered": executed,
            "executed": executed,
            "passed": passed,
            "failed": total_failed,
            "skipped": total_skipped,
            "cases": [],
        }
    pytest_counts: dict[str, int] = {}
    saw_no_tests = False
    for banner_match in _PYTEST_BANNER_RE.finditer(combined):
        banner = banner_match.group(1)
        if _PYTEST_NO_TESTS_RE.search(banner):
            saw_no_tests = True
        found = _PYTEST_SUMMARY_RE.findall(banner)
        if found:
            pytest_counts = {}
            for count_str, label in found:
                if label in {"failed", "error", "errors", "xpassed"}:
                    key = "failed"
                elif label in {"skipped", "xfailed"}:
                    key = "skipped"
                else:
                    key = label
                pytest_counts[key] = pytest_counts.get(key, 0) + int(count_str)
    if pytest_counts:
        passed = pytest_counts.get("passed", 0)
        failed = pytest_counts.get("failed", 0)
        skipped = pytest_counts.get("skipped", 0)
        deselected = pytest_counts.get("deselected", 0)
        executed = passed + failed + skipped
        return {
            "source": "pytest-output",
            "valid": True,
            "discovered": executed + deselected,
            "executed": executed,
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
            "cases": [],
        }
    if saw_no_tests or _PYTEST_NO_TESTS_RE.search(combined):
        return {
            "source": "pytest-output",
            "valid": True,
            "discovered": 0,
            "executed": 0,
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "cases": [],
        }
    return None


def _run_isolated_command(
    source_root: Path,
    entries: list[dict[str, object]],
    *,
    argv: list[str],
    cwd_rel: str,
    outputs: list[str],
    timeout_seconds: float,
    require_inventory: bool,
    allow_skips: bool,
    check_source_immutability: bool = True,
    isolation_backend_tool: str | None = None,
) -> dict[str, object]:
    sh = _gt
    with tempfile.TemporaryDirectory(prefix="litai-shadow-run-") as run_tmp:
        run_root = Path(run_tmp).resolve()
        isolated_source = run_root / "source"
        _copy_isolated_source_tree(source_root, isolated_source)
        pre_snapshot: dict[str, tuple[int, str]] | None = None
        if check_source_immutability and not entries:
            pre_snapshot = _snapshot_tree_digests(isolated_source)
        output_dir = run_root / "outputs"
        home_dir = run_root / "home"
        tmp_dir = run_root / "tmp"
        for directory in (output_dir, home_dir, tmp_dir):
            directory.mkdir(mode=0o700)
        test_report_path = output_dir / ".litai-test-report.json"
        env = _build_minimal_environment(
            isolated_source, output_dir, home_dir, tmp_dir, test_report_path
        )
        cwd_path = isolated_source if cwd_rel == "." else (isolated_source / cwd_rel)
        if path_is_link_or_reparse(cwd_path) or not cwd_path.is_dir():
            return {
                "status": "projection_defect",
                "exit_code": None,
                "duration_seconds": 0.0,
                "reason": "working-directory-missing",
                "stdout_sha256": None,
                "stderr_sha256": None,
                "stdout_preview": "",
                "stderr_preview": "",
                "inventory": None,
                "outputs": {},
                "admitted": False,
            }
        expanded = _expand_argv(argv)
        launch_argv = expanded
        if isolation_backend_tool is not None:
            runtime_binds: list[str] = []
            seen_binds: set[str] = set()
            base_ro_roots = ("/usr", "/lib", "/lib64", "/bin", "/etc/ld.so.cache")
            for root in base_ro_roots:
                if Path(root).exists() and root not in seen_binds:
                    seen_binds.add(root)
                    runtime_binds.extend(["--ro-bind", root, root])
            home_env = os.environ.get("HOME")
            user_home = Path(home_env).resolve() if home_env else None
            unsafe_prefix_strs = {
                "/",
                "/home",
                "/root",
                "/Users",
                "/tmp",
                "/var",
                "/etc",
            }
            for py_candidate in (
                Path(sys.executable),
                Path(sys.executable).resolve(),
            ):
                py_prefix = py_candidate.parent.parent
                if any(
                    py_prefix == Path(r) or py_prefix.is_relative_to(Path(r))
                    for r in base_ro_roots
                ):
                    continue
                if py_prefix.as_posix() in unsafe_prefix_strs or (
                    user_home is not None
                    and (py_prefix == user_home or user_home.is_relative_to(py_prefix))
                ):
                    # Avoid exposing / or $HOME; bind only the interpreter directory.
                    py_prefix = py_candidate.parent
                if (
                    py_prefix.as_posix() in unsafe_prefix_strs
                    or (
                        user_home is not None
                        and (
                            py_prefix == user_home
                            or user_home.is_relative_to(py_prefix)
                        )
                    )
                    or run_root.is_relative_to(py_prefix)
                ):
                    continue
                prefix_str = str(py_prefix)
                if py_prefix.is_dir() and prefix_str not in seen_binds:
                    seen_binds.add(prefix_str)
                    runtime_binds.extend(["--ro-bind", prefix_str, prefix_str])
            launch_argv = [
                isolation_backend_tool,
                "--die-with-parent",
                "--new-session",
                "--unshare-all",
                *runtime_binds,
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--ro-bind",
                str(isolated_source),
                str(isolated_source),
                "--bind",
                str(output_dir),
                str(output_dir),
                "--bind",
                str(home_dir),
                str(home_dir),
                "--bind",
                str(tmp_dir),
                str(tmp_dir),
                "--chdir",
                str(cwd_path),
                "--",
                *expanded,
            ]
        started = time.monotonic()
        try:
            result = run_bounded_process(
                launch_argv,
                cwd=cwd_path,
                environment=env,
                timeout_seconds=timeout_seconds,
                stdout_limit_bytes=_MAX_PROCESS_STDOUT_BYTES,
                stderr_limit_bytes=_MAX_PROCESS_STDERR_BYTES,
                error_prefix="shadow.attempt",
                terminate_descendants=True,
                trace=False,
            )
        except BuildError as exc:
            duration = round(time.monotonic() - started, 4)
            if exc.code == "shadow.attempt_timeout":
                return {
                    "status": "timeout",
                    "exit_code": None,
                    "duration_seconds": duration,
                    "reason": "wall-time-budget-exceeded",
                    "stdout_sha256": None,
                    "stderr_sha256": None,
                    "stdout_preview": "",
                    "stderr_preview": "",
                    "inventory": None,
                    "outputs": {},
                    "admitted": False,
                }
            if exc.code in {
                "shadow.attempt_launch_failed",
                "shadow.attempt_output_limit",
                "shadow.attempt_output_stream",
            }:
                return {
                    "status": "environment_failure",
                    "exit_code": None,
                    "duration_seconds": duration,
                    "reason": exc.code,
                    "stdout_sha256": None,
                    "stderr_sha256": None,
                    "stdout_preview": "",
                    "stderr_preview": "",
                    "inventory": None,
                    "outputs": {},
                    "admitted": False,
                }
            return {
                "status": "failed",
                "exit_code": None,
                "duration_seconds": duration,
                "reason": exc.code,
                "stdout_sha256": None,
                "stderr_sha256": None,
                "stdout_preview": "",
                "stderr_preview": "",
                "inventory": None,
                "outputs": {},
                "admitted": False,
            }
        duration = round(time.monotonic() - started, 4)
        if check_source_immutability:
            mutated = False
            if entries:
                try:
                    sh._verify_pr_source_files(isolated_source, entries)
                except ShadowError:
                    mutated = True
            elif pre_snapshot is not None:
                try:
                    if _snapshot_tree_digests(isolated_source) != pre_snapshot:
                        mutated = True
                except ShadowError:
                    mutated = True
            if mutated:
                return {
                    "status": "projection_defect",
                    "exit_code": result.returncode,
                    "duration_seconds": duration,
                    "reason": "source-tree-mutated-during-execution",
                    "stdout_sha256": "sha256:"
                    + hashlib.sha256(result.stdout).hexdigest(),
                    "stderr_sha256": "sha256:"
                    + hashlib.sha256(result.stderr).hexdigest(),
                    "stdout_preview": result.stdout[:_MAX_OUTPUT_PREVIEW_BYTES].decode(
                        "utf-8", errors="replace"
                    ),
                    "stderr_preview": result.stderr[:_MAX_OUTPUT_PREVIEW_BYTES].decode(
                        "utf-8", errors="replace"
                    ),
                    "inventory": None,
                    "outputs": {},
                    "admitted": False,
                }
        stdout_text = result.stdout.decode("utf-8", errors="replace")
        stderr_text = result.stderr.decode("utf-8", errors="replace")
        stdout_sha = "sha256:" + hashlib.sha256(result.stdout).hexdigest()
        stderr_sha = "sha256:" + hashlib.sha256(result.stderr).hexdigest()
        observed_outputs: dict[str, dict[str, object]] = {}
        missing_outputs: list[str] = []
        resolved_output_root = output_dir.resolve(strict=True)
        for rel in outputs:
            try:
                candidate = _assert_no_link_ancestors(
                    output_dir, rel, "shadow.output_unsafe"
                )
            except ShadowError:
                observed_outputs[rel] = {"present": False, "unsafe": True}
                missing_outputs.append(rel)
                continue
            if candidate.is_file() and not path_is_link_or_reparse(candidate):
                resolved_candidate = candidate.resolve(strict=True)
                try:
                    resolved_candidate.relative_to(resolved_output_root)
                    raw = sh._bounded_file(
                        resolved_candidate, _MAX_DECLARED_OUTPUT_BYTES
                    )
                except (ValueError, ShadowError):
                    observed_outputs[rel] = {"present": False, "unsafe": True}
                    missing_outputs.append(rel)
                    continue
                observed_outputs[rel] = {
                    "present": True,
                    "bytes": len(raw),
                    "sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                }
            else:
                observed_outputs[rel] = {"present": False}
                missing_outputs.append(rel)
        inventory = _parse_test_inventory(test_report_path, stdout_text, stderr_text)
        status = "passed"
        reason = "ok"
        admitted = True
        if result.returncode != 0:
            if (
                require_inventory
                and result.returncode == 5
                and inventory is not None
                and inventory.get("valid")
                and int(inventory["executed"]) == 0
                and int(inventory["failed"]) == 0
            ):
                status = "incomplete_green"
                reason = "empty-test-inventory"
                admitted = False
            else:
                status = "failed"
                reason = f"nonzero-exit:{result.returncode}"
                admitted = False
        else:
            if missing_outputs:
                status = "incomplete_green"
                reason = "declared-outputs-missing:" + ",".join(missing_outputs)
                admitted = False
            elif require_inventory:
                if inventory is None or not inventory.get("valid"):
                    status = "incomplete_green"
                    reason = "missing-or-invalid-test-inventory"
                    admitted = False
                elif (
                    int(inventory["discovered"]) <= 0 or int(inventory["executed"]) <= 0
                ):
                    status = "incomplete_green"
                    reason = "empty-test-inventory"
                    admitted = False
                elif int(inventory["executed"]) < int(inventory["discovered"]):
                    status = "incomplete_green"
                    reason = "partial-test-execution"
                    admitted = False
                elif int(inventory["failed"]) > 0:
                    status = "incomplete_green"
                    reason = "reported-failures-with-zero-exit"
                    admitted = False
                elif int(inventory["skipped"]) > 0 and not allow_skips:
                    status = "incomplete_green"
                    reason = "unexplained-skips"
                    admitted = False
                elif int(inventory["passed"]) <= 0:
                    status = "incomplete_green"
                    reason = "zero-passing-tests"
                    admitted = False
        return {
            "status": status,
            "exit_code": result.returncode,
            "duration_seconds": duration,
            "reason": reason,
            "stdout_sha256": stdout_sha,
            "stderr_sha256": stderr_sha,
            "stdout_preview": stdout_text[:_MAX_OUTPUT_PREVIEW_BYTES],
            "stderr_preview": stderr_text[:_MAX_OUTPUT_PREVIEW_BYTES],
            "inventory": inventory,
            "outputs": observed_outputs,
            "admitted": admitted,
        }


def _replay_signature(run: dict[str, object]) -> object:
    inv = run.get("inventory")
    inv_sig = (
        (
            inv.get("valid"),
            inv.get("discovered"),
            inv.get("executed"),
            inv.get("passed"),
            inv.get("failed"),
            inv.get("skipped"),
        )
        if isinstance(inv, dict)
        else None
    )
    outputs = run.get("outputs")
    out_sig = (
        tuple(
            (key, val.get("present"), val.get("sha256"))
            for key, val in sorted(outputs.items())
            if isinstance(val, dict)
        )
        if isinstance(outputs, dict)
        else ()
    )
    return (run["status"], run["exit_code"], run["reason"], inv_sig, out_sig)


def _evaluate_operation_on_tree(
    source_root: Path,
    entries: list[dict[str, object]],
    op: dict[str, object],
    *,
    replays: int,
    base_tree: tuple[Path, list[dict[str, object]]] | None = None,
    check_source_immutability: bool = True,
) -> dict[str, object]:
    if op["gaps"]:
        return {
            "operation_id": op["id"],
            "kind": op["kind"],
            "shadow_stage": op["shadow_stage"],
            "admitted": False,
            "verdict": "gap",
            "causal_class": "unsupported_operation",
            "reproducible": True,
            "uncertain": False,
            "repair_eligible": False,
            "gaps": op["gaps"],
            "replays": [],
            "oracle_run": None,
            "base_run": None,
        }
    if op["missing_tools"]:
        return {
            "operation_id": op["id"],
            "kind": op["kind"],
            "shadow_stage": op["shadow_stage"],
            "admitted": False,
            "verdict": "failed",
            "causal_class": "environment_failure",
            "reproducible": True,
            "uncertain": False,
            "repair_eligible": False,
            "missing_tools": op["missing_tools"],
            "gaps": [],
            "replays": [],
            "oracle_run": None,
            "base_run": None,
        }
    cwd_rel = str(op["cwd"]["path"])
    backend_tool = (
        op.get("containment", {}).get("backend_tool")
        if isinstance(op.get("containment"), dict)
        else None
    )
    replay_runs = []
    for _ in range(replays):
        replay_runs.append(
            _run_isolated_command(
                source_root,
                entries,
                argv=list(op["argv"]),
                cwd_rel=cwd_rel,
                outputs=list(op["outputs"]),
                timeout_seconds=float(op["timeout_seconds"]),
                require_inventory=bool(op["require_test_inventory"]),
                allow_skips=bool(op["allow_skips"]),
                check_source_immutability=check_source_immutability,
                isolation_backend_tool=backend_tool,
            )
        )
    oracle_run = None
    if op.get("oracle_argv"):
        oracle_run = _run_isolated_command(
            source_root,
            entries,
            argv=list(op["oracle_argv"]),
            cwd_rel=cwd_rel,
            outputs=[],
            timeout_seconds=float(op["timeout_seconds"]),
            require_inventory=False,
            allow_skips=True,
            check_source_immutability=check_source_immutability,
            isolation_backend_tool=backend_tool,
        )
    base_run = None
    if base_tree is not None:
        base_root, base_entries = base_tree
        base_run = _run_isolated_command(
            base_root,
            base_entries,
            argv=list(op["argv"]),
            cwd_rel=cwd_rel,
            outputs=list(op["outputs"]),
            timeout_seconds=float(op["timeout_seconds"]),
            require_inventory=bool(op["require_test_inventory"]),
            allow_skips=bool(op["allow_skips"]),
            check_source_immutability=check_source_immutability,
            isolation_backend_tool=backend_tool,
        )

    signatures = {_replay_signature(run) for run in replay_runs}
    if len(signatures) > 1:
        return {
            "operation_id": op["id"],
            "kind": op["kind"],
            "shadow_stage": op["shadow_stage"],
            "admitted": False,
            "verdict": "uncertain",
            "causal_class": "nondeterminism",
            "reproducible": False,
            "uncertain": True,
            "repair_eligible": False,
            "gaps": [],
            "replays": replay_runs,
            "oracle_run": oracle_run,
            "base_run": base_run,
        }

    first = replay_runs[0]
    status = first["status"]
    if status == "passed":
        if oracle_run is not None and not oracle_run["admitted"]:
            oracle_status = str(oracle_run["status"])
            if oracle_status in {"timeout", "environment_failure", "projection_defect"}:
                return {
                    "operation_id": op["id"],
                    "kind": op["kind"],
                    "shadow_stage": op["shadow_stage"],
                    "admitted": False,
                    "verdict": oracle_status,
                    "causal_class": oracle_status,
                    "reproducible": True,
                    "uncertain": False,
                    "repair_eligible": False,
                    "reason": f"oracle-{oracle_status}",
                    "gaps": [],
                    "replays": replay_runs,
                    "oracle_run": oracle_run,
                    "base_run": base_run,
                }
            return {
                "operation_id": op["id"],
                "kind": op["kind"],
                "shadow_stage": op["shadow_stage"],
                "admitted": False,
                "verdict": "incomplete_green",
                "causal_class": "incomplete_green",
                "reproducible": True,
                "uncertain": False,
                "repair_eligible": True,
                "reason": "independent-acceptance-oracle-failed",
                "gaps": [],
                "replays": replay_runs,
                "oracle_run": oracle_run,
                "base_run": base_run,
            }
        return {
            "operation_id": op["id"],
            "kind": op["kind"],
            "shadow_stage": op["shadow_stage"],
            "admitted": True,
            "verdict": "passed",
            "causal_class": None,
            "reproducible": True,
            "uncertain": False,
            "repair_eligible": False,
            "gaps": [],
            "replays": replay_runs,
            "oracle_run": oracle_run,
            "base_run": base_run,
        }
    if status in {"timeout", "environment_failure", "projection_defect"}:
        return {
            "operation_id": op["id"],
            "kind": op["kind"],
            "shadow_stage": op["shadow_stage"],
            "admitted": False,
            "verdict": status,
            "causal_class": status,
            "reproducible": True,
            "uncertain": False,
            "repair_eligible": False,
            "gaps": [],
            "replays": replay_runs,
            "oracle_run": oracle_run,
            "base_run": base_run,
        }
    if status == "incomplete_green":
        return {
            "operation_id": op["id"],
            "kind": op["kind"],
            "shadow_stage": op["shadow_stage"],
            "admitted": False,
            "verdict": "incomplete_green",
            "causal_class": "incomplete_green",
            "reproducible": True,
            "uncertain": False,
            "repair_eligible": True,
            "reason": first["reason"],
            "gaps": [],
            "replays": replay_runs,
            "oracle_run": oracle_run,
            "base_run": base_run,
        }
    # Deterministic nonzero failure: distinguish test_defect vs code_defect.
    if oracle_run is not None and oracle_run["admitted"] and op["kind"] == "test":
        causal_class = "test_defect"
    else:
        causal_class = "code_defect"
    if base_run is None or base_run["status"] in {
        "timeout",
        "environment_failure",
        "projection_defect",
    }:
        regression = None
    else:
        regression = bool(base_run["admitted"])
    return {
        "operation_id": op["id"],
        "kind": op["kind"],
        "shadow_stage": op["shadow_stage"],
        "admitted": False,
        "verdict": "failed",
        "causal_class": causal_class,
        "regression": regression,
        "pre_existing": None if regression is None else (not regression),
        "reproducible": True,
        "uncertain": False,
        "repair_eligible": True,
        "gaps": [],
        "replays": replay_runs,
        "oracle_run": oracle_run,
        "base_run": base_run,
    }


def _load_repair_patch(patch_arg: str) -> tuple[dict[str, object], bytes]:
    sh = _gt
    patch_input = Path(patch_arg).expanduser()
    if path_is_link_or_reparse(patch_input) or not patch_input.is_file():
        raise ShadowError("shadow.repair_invalid", "Repair patch must be a real file")
    patch_path = patch_input.parent.resolve(strict=True) / patch_input.name
    raw = sh._bounded_file(patch_path, _MAX_PATCH_BYTES)
    try:
        patch = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ShadowError(
            "shadow.repair_invalid", "Repair patch is not valid JSON"
        ) from exc
    if (
        not isinstance(patch, dict)
        or patch.get("schema") != "literate-ai/shadow-repair-patch@1"
        or not isinstance(patch.get("rationale"), str)
        or not 1 <= len(patch["rationale"].strip()) <= 2048
        or not isinstance(patch.get("operations"), list)
        or not 1 <= len(patch["operations"]) <= _MAX_PATCH_OPERATIONS
    ):
        raise ShadowError("shadow.repair_invalid", "Repair patch structure is invalid")
    justification = patch.get("modifies_tests_justification")
    if justification is not None and (
        not isinstance(justification, str) or len(justification) > 2048
    ):
        raise ShadowError(
            "shadow.repair_invalid",
            "modifies_tests_justification must be a bounded string or null",
        )
    path_mapping = patch.get("path_mapping", {})
    if not isinstance(path_mapping, dict) or len(path_mapping) > 256:
        raise ShadowError("shadow.repair_invalid", "Repair path_mapping is invalid")
    seen_map_keys: set[str] = set()
    for src, dst in path_mapping.items():
        s_rel = _safe_repo_relpath(src, "shadow.repair_invalid")
        _safe_repo_relpath(dst, "shadow.repair_invalid")
        s_key = _portable_path_key(s_rel)
        if s_key in seen_map_keys:
            raise ShadowError(
                "shadow.repair_invalid",
                "Repair path_mapping has case-colliding source keys",
            )
        seen_map_keys.add(s_key)
    seen_paths: set[str] = set()
    normalized_ops = []
    for item in patch["operations"]:
        if not isinstance(item, dict):
            raise ShadowError(
                "shadow.repair_invalid", "Repair patch operation must be an object"
            )
        action = item.get("action")
        if action not in {"replace", "create", "delete"}:
            raise ShadowError(
                "shadow.repair_invalid",
                "Repair patch action must be replace/create/delete",
            )
        rel = _safe_repo_relpath(item.get("path"), "shadow.repair_invalid")
        portable_key = _portable_path_key(rel)
        if portable_key in seen_paths:
            raise ShadowError(
                "shadow.repair_invalid", "Repair patch repeats or collides target path"
            )
        seen_paths.add(portable_key)
        base_sha = item.get("expected_base_sha256")
        if action in {"replace", "delete"}:
            _validate_sha256(base_sha, "shadow.repair_invalid", "expected_base_sha256")
        elif base_sha is not None:
            raise ShadowError(
                "shadow.repair_invalid",
                "create action cannot specify expected_base_sha256",
            )
        content = item.get("content")
        if action in {"replace", "create"}:
            if (
                not isinstance(content, str)
                or len(content.encode("utf-8")) > _MAX_PATCH_BYTES
            ):
                raise ShadowError(
                    "shadow.repair_invalid",
                    "Repair patch content is missing or unbounded",
                )
        elif content is not None:
            raise ShadowError(
                "shadow.repair_invalid", "delete action cannot specify content"
            )
        executable = item.get("executable", False)
        if not isinstance(executable, bool):
            raise ShadowError(
                "shadow.repair_invalid", "Repair patch executable flag must be boolean"
            )
        normalized_ops.append(
            {
                "action": action,
                "path": rel,
                "expected_base_sha256": base_sha,
                "content": content,
                "executable": executable,
            }
        )
    return {
        "schema": "literate-ai/shadow-repair-patch@1",
        "rationale": patch["rationale"].strip(),
        "modifies_tests_justification": (
            justification.strip()
            if isinstance(justification, str) and justification.strip()
            else None
        ),
        "path_mapping": path_mapping,
        "operations": normalized_ops,
    }, raw


def _count_real_assertions(rel: str, text: str) -> int:
    if rel.lower().endswith(".py"):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return 0
        count = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.Assert):
                if isinstance(node.test, ast.Constant) and bool(node.test.value):
                    continue
                count += 1
            elif isinstance(node, ast.Call):
                func = node.func
                name = (
                    func.attr
                    if isinstance(func, ast.Attribute)
                    else (func.id if isinstance(func, ast.Name) else "")
                )
                if name.startswith("assert"):
                    if (
                        name == "assertTrue"
                        and len(node.args) >= 1
                        and isinstance(node.args[0], ast.Constant)
                        and bool(node.args[0].value)
                    ):
                        continue
                    if (
                        name == "assertFalse"
                        and len(node.args) >= 1
                        and isinstance(node.args[0], ast.Constant)
                        and not bool(node.args[0].value)
                    ):
                        continue
                    if (
                        name in {"assertEqual", "assertIs"}
                        and len(node.args) >= 2
                        and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[1], ast.Constant)
                        and node.args[0].value == node.args[1].value
                    ):
                        continue
                    count += 1
        return count
    return len(re.findall(r"\bassert\w*\b", text))


def _count_test_methods(rel: str, text: str) -> int:
    if not rel.lower().endswith(".py"):
        return 0
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return 0
    return sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    )


def _check_test_weakening(
    finding: dict[str, object],
    patch: dict[str, object],
    source_root: Path | None = None,
    *,
    path_mapping: dict[str, str] | None = None,
) -> None:
    normalized_mapping = _normalize_path_mapping(
        path_mapping or {}, "shadow.repair_invalid"
    )
    for item in patch["operations"]:
        rel = str(item["path"])
        upstream_rel = normalized_mapping.get(rel, rel)
        if not (_TEST_FILE_RE.search(rel) or _TEST_FILE_RE.search(upstream_rel)):
            continue
        justification = patch.get("modifies_tests_justification")
        if not justification:
            raise ShadowError(
                "shadow.repair_test_weakening_refused",
                "Modifying tests requires independent modifies_tests_justification",
            )
        if item["action"] == "delete":
            raise ShadowError(
                "shadow.repair_test_weakening_refused",
                "Deleting a test file cannot resolve a shadow finding",
            )
        new_text = str(item["content"])
        if _WEAKENING_RE.search(new_text):
            raise ShadowError(
                "shadow.repair_test_weakening_refused",
                "Adding test skips or xfails cannot resolve a shadow finding",
            )
        if source_root is not None and item["action"] == "replace":
            old_path = _assert_no_link_ancestors(
                source_root, rel, "shadow.repair_base_mismatch"
            )
            if old_path.is_file():
                old_text = old_path.read_text(encoding="utf-8", errors="replace")
                lang_path = rel if rel.lower().endswith(".py") else upstream_rel
                old_asserts = _count_real_assertions(lang_path, old_text)
                new_asserts = _count_real_assertions(lang_path, new_text)
                if old_asserts > 0 and new_asserts == 0:
                    raise ShadowError(
                        "shadow.repair_test_weakening_refused",
                        "Removing all non-trivial assertions from a test cannot "
                        "resolve a finding",
                    )
                old_methods = _count_test_methods(lang_path, old_text)
                new_methods = _count_test_methods(lang_path, new_text)
                if old_methods > 0 and new_methods < old_methods:
                    raise ShadowError(
                        "shadow.repair_test_weakening_refused",
                        "Deleting existing test cases cannot resolve a shadow finding",
                    )


def _apply_patch_to_tree(
    source_root: Path, patch: dict[str, object]
) -> tuple[list[dict[str, object]], str]:
    resolved_root = source_root.resolve(strict=True)
    diff_chunks: list[str] = []
    file_records: list[dict[str, object]] = []
    for item in patch["operations"]:
        rel = _safe_repo_relpath(item["path"], "shadow.repair_invalid")
        target = _assert_no_link_ancestors(
            source_root, rel, "shadow.repair_base_mismatch"
        )
        action = str(item["action"])
        if action in {"replace", "delete"}:
            if not target.is_file() or path_is_link_or_reparse(target):
                raise ShadowError(
                    "shadow.repair_base_mismatch",
                    f"Patch target {rel!r} is missing in failing commit",
                )
            try:
                target.resolve(strict=True).relative_to(resolved_root)
            except ValueError as exc:
                raise ShadowError(
                    "shadow.repair_base_mismatch",
                    f"Patch target {rel!r} escapes source tree",
                ) from exc
            old_bytes = target.read_bytes()
            old_sha = "sha256:" + hashlib.sha256(old_bytes).hexdigest()
            if old_sha != item["expected_base_sha256"]:
                raise ShadowError(
                    "shadow.repair_base_mismatch",
                    f"Patch expected_base_sha256 does not match {rel!r}",
                )
            old_text = old_bytes.decode("utf-8", errors="replace")
            if action == "delete":
                target.unlink()
                diff_chunks.extend(
                    difflib.unified_diff(
                        old_text.splitlines(keepends=True),
                        [],
                        fromfile=f"a/{rel}",
                        tofile="/dev/null",
                    )
                )
                file_records.append(
                    {
                        "action": "delete",
                        "path": rel,
                        "old_sha256": old_sha,
                        "new_sha256": None,
                    }
                )
            else:
                new_bytes = str(item["content"]).encode("utf-8")
                target.write_bytes(new_bytes)
                if os.name != "nt":
                    target.chmod(0o700 if item["executable"] else 0o600)
                new_sha = "sha256:" + hashlib.sha256(new_bytes).hexdigest()
                diff_chunks.extend(
                    difflib.unified_diff(
                        old_text.splitlines(keepends=True),
                        str(item["content"]).splitlines(keepends=True),
                        fromfile=f"a/{rel}",
                        tofile=f"b/{rel}",
                    )
                )
                file_records.append(
                    {
                        "action": "replace",
                        "path": rel,
                        "old_sha256": old_sha,
                        "new_sha256": new_sha,
                    }
                )
        else:
            if target.exists() or path_is_link_or_reparse(target):
                raise ShadowError(
                    "shadow.repair_base_mismatch",
                    f"Patch create target {rel!r} already exists",
                )
            # Walk and create missing parent directories safely one segment at a time
            # while verifying containment under resolved_root BEFORE mkdir.
            cur_dir = resolved_root
            for part in rel.split("/")[:-1]:
                cur_dir = cur_dir / part
                if path_is_link_or_reparse(cur_dir):
                    raise ShadowError(
                        "shadow.repair_base_mismatch",
                        f"Symlink or reparse point refused at {rel!r}",
                    )
                try:
                    cur_dir.relative_to(resolved_root)
                except ValueError as exc:
                    raise ShadowError(
                        "shadow.repair_base_mismatch",
                        f"Patch create target {rel!r} escapes source tree",
                    ) from exc
                if not cur_dir.exists():
                    cur_dir.mkdir(mode=0o700)
                elif not cur_dir.is_dir():
                    raise ShadowError(
                        "shadow.repair_base_mismatch",
                        f"Patch create parent {rel!r} is not a directory",
                    )
            try:
                target.parent.resolve(strict=True).relative_to(resolved_root)
            except ValueError as exc:
                raise ShadowError(
                    "shadow.repair_base_mismatch",
                    f"Patch create target {rel!r} escapes source tree",
                ) from exc
            new_bytes = str(item["content"]).encode("utf-8")
            target.write_bytes(new_bytes)
            if os.name != "nt":
                target.chmod(0o700 if item["executable"] else 0o600)
            new_sha = "sha256:" + hashlib.sha256(new_bytes).hexdigest()
            diff_chunks.extend(
                difflib.unified_diff(
                    [],
                    str(item["content"]).splitlines(keepends=True),
                    fromfile="/dev/null",
                    tofile=f"b/{rel}",
                )
            )
            file_records.append(
                {
                    "action": "create",
                    "path": rel,
                    "old_sha256": None,
                    "new_sha256": new_sha,
                }
            )
    return file_records, "".join(diff_chunks)


def _inverse_map_manifest_for_upstream(
    manifest: dict[str, object], path_mapping: dict[str, str]
) -> dict[str, object]:
    normalized = _normalize_path_mapping(path_mapping, "shadow.export_mapping_invalid")
    if not normalized:
        return manifest
    mapped_ops: list[dict[str, object]] = []
    for raw_op in manifest["operations"]:
        if not isinstance(raw_op, dict):
            mapped_ops.append(raw_op)
            continue
        op = dict(raw_op)
        for field in ("source_inputs", "dependency_inputs"):
            if isinstance(op.get(field), list):
                op[field] = [normalized.get(str(p), p) for p in op[field]]
        if isinstance(op.get("argv"), list):
            op["argv"] = [normalized.get(str(tok), tok) for tok in op["argv"]]
        if isinstance(op.get("oracle_argv"), list):
            op["oracle_argv"] = [
                normalized.get(str(tok), tok) for tok in op["oracle_argv"]
            ]
        mapped_ops.append(op)
    updated = dict(manifest)
    updated["path_mapping"] = {}
    updated["operations"] = mapped_ops
    return updated


def _inverse_map_operations(
    patch_operations: list[dict[str, object]], path_mapping: dict[str, str]
) -> list[dict[str, object]]:
    normalized_mapping = _normalize_path_mapping(
        path_mapping, "shadow.export_mapping_invalid"
    )
    mapping_targets_folded = {
        _portable_path_key(val) for val in normalized_mapping.values()
    }

    mapped_ops: list[dict[str, object]] = []
    seen_upstream: set[str] = set()
    seen_casefold: set[str] = set()
    for item in patch_operations:
        shadow_path = _safe_repo_relpath(item["path"], "shadow.export_mapping_invalid")
        if shadow_path in normalized_mapping:
            upstream_path = normalized_mapping[shadow_path]
        else:
            upstream_path = shadow_path
            if _portable_path_key(upstream_path) in mapping_targets_folded:
                raise ShadowError(
                    "shadow.export_mapping_invalid",
                    f"Unmapped path {shadow_path!r} collides with mapped target",
                )
        folded = _portable_path_key(upstream_path)
        if upstream_path in seen_upstream or folded in seen_casefold:
            raise ShadowError(
                "shadow.export_mapping_invalid",
                f"Ambiguous or colliding inverse mapping for {upstream_path!r}",
            )
        seen_upstream.add(upstream_path)
        seen_casefold.add(folded)
        mapped = dict(item)
        mapped["shadow_path"] = shadow_path
        mapped["upstream_path"] = upstream_path
        mapped_ops.append(mapped)
    return mapped_ops
