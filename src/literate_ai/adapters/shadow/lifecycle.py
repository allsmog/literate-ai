"""Shadow lifecycle orchestration: qualify, repair, export, and reconcile."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import literate_ai.adapters.shadow.git_transport as _gt
from literate_ai._filesystem import (
    path_is_link_or_reparse,
)
from literate_ai.security.isolation.contracts import (
    IsolationDecisionStatus,
    IsolationLevel,
)

from .errors import ShadowError
from .git_transport import (
    _MAX_PATCH_BYTES,
    _canonical_sha256,
    _list_verified_records,
    _publish_record,
    _read_verified_record,
    _with_identity,
    read_lifecycle_summary,
)
from .isolation import (
    _DEFAULT_TIMEOUT_SECONDS,
    _MAX_MANIFEST_BYTES,
    _MAX_REPLAYS,
    _MAX_TIMEOUT_SECONDS,
    _PORTABLE_ID_RE,
    _SUPPORTED_KINDS,
    _SUPPORTED_STAGES,
    _apply_patch_to_tree,
    _assert_no_link_ancestors,
    _check_test_weakening,
    _evaluate_containment,
    _evaluate_operation_on_tree,
    _inverse_map_manifest_for_upstream,
    _inverse_map_operations,
    _load_repair_patch,
    _materialize_commit_tree,
    _normalize_path_mapping,
    _resolve_tool,
    _safe_repo_relpath,
)

_URL_CREDENTIALS_RE = re.compile(r"://[^/@\s]+@")


def _validate_upstream_link(value: object) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 512
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
        or not value.startswith(("https://", "http://"))
        or _URL_CREDENTIALS_RE.search(value)
    ):
        raise ShadowError(
            "shadow.reconcile_invalid",
            "upstream_link must be a bounded credential-free http(s) URL",
        )
    return value.strip()


def _validate_upstream_ref(value: object) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 256
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise ShadowError(
            "shadow.reconcile_invalid",
            "upstream_ref must be a bounded control-character-free string",
        )
    return value.strip()


def _unbundle_refs(repo: Path, bundle: Path) -> dict[str, str]:
    sh = _gt
    output = sh._git(
        repo, "bundle", "unbundle", str(bundle), timeout=90, max_output=256 * 1024
    )
    refs: dict[str, str] = {}
    for line in output.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            refs[parts[1]] = parts[0]
    return refs


def _git_init_args(commit_hash: str) -> list[str]:
    if len(commit_hash) == 64:
        return ["-c", "init.templateDir=", "init", "--object-format=sha256"]
    return ["-c", "init.templateDir=", "init"]


def _all_shadow_bundle_paths(shadow: Path) -> list[Path]:
    sh = _gt
    objects = shadow / ".literate-shadow" / "objects"
    journal_path = shadow / ".literate-shadow" / "journal.jsonl"
    bundles: list[Path] = []
    seen: set[str] = set()
    if journal_path.is_file() and not path_is_link_or_reparse(journal_path):
        raw = sh._bounded_file(journal_path, 1024 * 1024).decode(
            "utf-8", errors="replace"
        )
        for line in reversed(raw.splitlines()):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            identity = event.get("source_bundle_identity")
            if isinstance(identity, str) and identity.startswith("sha256:"):
                name = f"sha256-{identity[7:]}.bundle"
                if name not in seen:
                    seen.add(name)
                    candidate = objects / name
                    if candidate.is_file() and not path_is_link_or_reparse(candidate):
                        bundles.append(candidate)
    return bundles


def _resolve_target_from_shadow(
    shadow_state: dict[str, object],
    *,
    branch: str | None,
    pr_plan: str | None,
    scratch: Path,
    base_branch: str | None = None,
    pin_commit: str | None = None,
) -> dict[str, object]:
    sh = _gt
    shadow = Path(str(shadow_state["shadow"]))
    if bool(branch) == bool(pr_plan):
        raise ShadowError(
            "shadow.target_invalid",
            "Specify exactly one of --branch or --pr-plan",
        )
    if pr_plan is not None:
        if base_branch is not None:
            raise ShadowError(
                "shadow.target_invalid",
                "--base-branch cannot be combined with --pr-plan",
            )
        lane_status = sh.status_shadow_pr(
            SimpleNamespace(shadow=str(shadow), plan_identity=pr_plan)
        )
        lane = Path(str(lane_status["lane"]))
        pr = lane_status["pull_request"]
        head_commit = str(pr["head_commit"])
        if pin_commit is not None and pin_commit != head_commit:
            raise ShadowError(
                "shadow.plan_stale",
                "Pinned PR commit disagrees with captured PR lane head",
            )
        base_ref = str(pr["base_ref"])
        base_branch_name = base_ref.removeprefix("refs/heads/")
        return {
            "kind": "pull_request",
            "pr_plan_identity": pr_plan,
            "branch": base_branch_name,
            "base_commit": str(pr["base_commit"]),
            "head_commit": head_commit,
            "repository": lane / "remote.git",
            "shadow_commit": str(shadow_state["shadow_commit"]),
            "source_bundle_identity": str(shadow_state["source_bundle_identity"]),
            "snapshot_current": bool(
                lane_status.get("shadow_snapshot_current")
                and lane_status.get("shadow_upstream_current") is not False
            ),
        }
    assert branch is not None
    ref = f"refs/heads/{branch}"
    selected = {
        str(item["ref"]): str(item["commit"]) for item in shadow_state["branches"]
    }
    if ref not in selected:
        raise ShadowError(
            "shadow.branch_unselected",
            f"Branch {branch!r} is not tracked in this shadow repository",
        )
    commit = selected[ref]
    base_ref = f"refs/heads/{base_branch}" if base_branch is not None else None
    base_commit: str | None = None
    if base_ref is not None:
        if base_ref not in selected:
            raise ShadowError(
                "shadow.branch_unselected",
                f"Base branch {base_branch!r} is not tracked in this shadow repository",
            )
        base_commit = selected[base_ref]
    bundle_digest = str(shadow_state["source_bundle_identity"])
    bundle = (
        shadow / ".literate-shadow" / "objects" / f"sha256-{bundle_digest[7:]}.bundle"
    )
    repo = scratch / "bundle.git"
    repo.mkdir(mode=0o700)
    sh._git(repo, *_git_init_args(commit), "--bare", "-q", str(repo))
    sh._git(repo, "bundle", "verify", str(bundle), timeout=90)
    bundle_refs = _unbundle_refs(repo, bundle)
    if bundle_refs.get(ref) != commit:
        raise ShadowError(
            "shadow.custody_invalid",
            "Shadow bundle branch commit disagrees with registry",
        )
    sh._git(repo, "update-ref", ref, commit)
    observed = sh._git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
    if observed != commit:
        raise ShadowError(
            "shadow.custody_invalid",
            "Shadow bundle branch commit disagrees with registry",
        )
    if base_ref is not None and base_commit is not None:
        if bundle_refs.get(base_ref) != base_commit:
            raise ShadowError(
                "shadow.custody_invalid",
                "Shadow bundle base branch commit disagrees with registry",
            )
        sh._git(repo, "update-ref", base_ref, base_commit)
        observed_base = sh._git(repo, "rev-parse", "--verify", f"{base_ref}^{{commit}}")
        if observed_base != base_commit:
            raise ShadowError(
                "shadow.custody_invalid",
                "Shadow bundle base branch commit disagrees with registry",
            )
    effective_head = commit
    if pin_commit is not None and pin_commit != commit:
        found = (
            sh._bounded_git(
                repo,
                "cat-file",
                "-e",
                f"{pin_commit}^{{commit}}",
                timeout=10,
                stdout_limit=1024,
                failure_code="shadow.custody_invalid",
                failure_message="Pinned commit check failed",
            ).returncode
            == 0
        )
        if not found:
            for hist_bundle in _all_shadow_bundle_paths(shadow):
                if hist_bundle == bundle:
                    continue
                _unbundle_refs(repo, hist_bundle)
                if (
                    sh._bounded_git(
                        repo,
                        "cat-file",
                        "-e",
                        f"{pin_commit}^{{commit}}",
                        timeout=10,
                        stdout_limit=1024,
                        failure_code="shadow.custody_invalid",
                        failure_message="Pinned commit check failed",
                    ).returncode
                    == 0
                ):
                    found = True
                    break
        if not found:
            raise ShadowError(
                "shadow.record_missing",
                "Pinned failing commit is not available in shadow custody bundles",
            )
        effective_head = pin_commit
    return {
        "kind": "branch",
        "pr_plan_identity": None,
        "branch": branch,
        "base_commit": base_commit,
        "head_commit": effective_head,
        "branch_tip_commit": commit,
        "repository": repo,
        "shadow_commit": str(shadow_state["shadow_commit"]),
        "source_bundle_identity": bundle_digest,
        "snapshot_current": bool(
            shadow_state.get("local_refs_current")
            and shadow_state.get("remote_refs_current") is not False
        ),
    }


def _load_operation_manifest(manifest_arg: str) -> tuple[dict[str, object], bytes]:
    sh = _gt
    manifest_input = Path(manifest_arg).expanduser()
    if path_is_link_or_reparse(manifest_input) or not manifest_input.is_file():
        raise ShadowError(
            "shadow.operation_invalid",
            "Operation manifest must be a real file",
        )
    manifest_path = manifest_input.parent.resolve(strict=True) / manifest_input.name
    manifest_bytes = sh._bounded_file(manifest_path, _MAX_MANIFEST_BYTES)
    try:
        manifest = json.loads(manifest_bytes)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ShadowError(
            "shadow.operation_invalid", "Operation manifest is not valid JSON"
        ) from exc
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != "literate-ai/shadow-operation-manifest@1"
        or not isinstance(manifest.get("operations"), list)
        or not 1 <= len(manifest["operations"]) <= sh._MAX_OPERATIONS
    ):
        raise ShadowError(
            "shadow.operation_invalid", "Operation manifest structure is invalid"
        )
    path_mapping = manifest.get("path_mapping", {})
    if not isinstance(path_mapping, dict) or len(path_mapping) > 256:
        raise ShadowError(
            "shadow.operation_invalid", "Operation manifest path_mapping is invalid"
        )
    for src, dst in path_mapping.items():
        _safe_repo_relpath(src, "shadow.operation_invalid")
        _safe_repo_relpath(dst, "shadow.operation_invalid")
    return manifest, manifest_bytes


def _plan_operations_for_commit(
    repository: Path,
    commit: str,
    manifest: dict[str, object],
    *,
    requested_isolation: str,
    default_timeout: float,
    apply_path_mapping: bool = True,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    sh = _gt
    path_mapping = (
        _normalize_path_mapping(
            manifest.get("path_mapping") or {}, "shadow.operation_invalid"
        )
        if apply_path_mapping
        else {}
    )
    planned: list[dict[str, object]] = []
    explicit_gaps: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    total_inputs = 0
    for operation in manifest["operations"]:
        if not isinstance(operation, dict):
            raise ShadowError("shadow.operation_invalid", "Operation must be an object")
        required_keys = {
            "id",
            "kind",
            "argv",
            "cwd",
            "source_inputs",
            "dependency_inputs",
            "tool_requirements",
            "outputs",
            "acceptance_oracle",
            "shadow_stage",
        }
        if not required_keys.issubset(operation):
            raise ShadowError(
                "shadow.operation_invalid",
                "Operation is missing required declaration fields",
            )
        op_id = operation["id"]
        if (
            not isinstance(op_id, str)
            or not _PORTABLE_ID_RE.fullmatch(op_id)
            or op_id in seen_ids
        ):
            raise ShadowError(
                "shadow.operation_invalid", "Operation id is invalid or repeated"
            )
        seen_ids.add(op_id)
        kind = operation["kind"]
        argv = operation["argv"]
        if (
            kind not in _SUPPORTED_KINDS
            or not isinstance(argv, list)
            or not 1 <= len(argv) <= 64
            or any(
                not isinstance(item, str)
                or not item
                or len(item) > 512
                or any(ord(char) < 32 for char in item)
                for item in argv
            )
            or argv[0].startswith("-")
        ):
            raise ShadowError(
                "shadow.operation_invalid", "Operation command or kind is invalid"
            )
        cwd = sh._operation_path(operation["cwd"], allow_root=True)
        cwd_input = (
            {
                "path": ".",
                "state": "bound",
                "mode": "040000",
                "object": sh._git(repository, "rev-parse", f"{commit}^{{tree}}"),
            }
            if cwd == "."
            else sh._operation_input(repository, commit, cwd)
        )
        inputs: dict[str, list[dict[str, str]]] = {}
        for field in ("source_inputs", "dependency_inputs"):
            values = operation[field]
            if not isinstance(values, list) or len(values) > 128:
                raise ShadowError(
                    "shadow.operation_invalid", "Operation inputs are unbounded"
                )
            total_inputs += len(values)
            if total_inputs > sh._MAX_OPERATION_INPUTS:
                raise ShadowError(
                    "shadow.operation_invalid", "Operation input total is unbounded"
                )
            paths = [sh._operation_path(value) for value in values]
            if len(set(paths)) != len(paths):
                raise ShadowError(
                    "shadow.operation_invalid", "Operation input is repeated"
                )
            inputs[field] = [
                {
                    **sh._operation_input(
                        repository, commit, path_mapping.get(path, path)
                    ),
                    "path": path,
                    **(
                        {"upstream_path": path_mapping[path]}
                        if path in path_mapping
                        else {}
                    ),
                }
                for path in paths
            ]
        tools = operation["tool_requirements"]
        outputs = operation["outputs"]
        if (
            not isinstance(tools, list)
            or len(tools) > 64
            or any(
                not isinstance(value, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}", value)
                for value in tools
            )
            or len(set(tools)) != len(tools)
        ):
            raise ShadowError(
                "shadow.operation_invalid", "Operation tool_requirements is invalid"
            )
        if not isinstance(outputs, list) or len(outputs) > 64:
            raise ShadowError(
                "shadow.operation_invalid", "Operation outputs is invalid"
            )
        output_paths = [
            _safe_repo_relpath(value, "shadow.operation_invalid") for value in outputs
        ]
        if len(set(output_paths)) != len(output_paths):
            raise ShadowError(
                "shadow.operation_invalid", "Operation output is repeated"
            )
        oracle = operation["acceptance_oracle"]
        stage = operation["shadow_stage"]
        if (
            not isinstance(oracle, str)
            or len(oracle) > 512
            or any(ord(char) < 32 for char in oracle)
            or not isinstance(stage, str)
            or not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", stage)
        ):
            raise ShadowError(
                "shadow.operation_invalid", "Operation mapping is invalid"
            )
        oracle_argv = operation.get("oracle_argv")
        if oracle_argv is not None:
            if (
                not isinstance(oracle_argv, list)
                or not 1 <= len(oracle_argv) <= 64
                or any(
                    not isinstance(item, str)
                    or not item
                    or len(item) > 512
                    or any(ord(char) < 32 for char in item)
                    for item in oracle_argv
                )
                or oracle_argv[0].startswith("-")
            ):
                raise ShadowError(
                    "shadow.operation_invalid", "Operation oracle_argv is invalid"
                )
        op_timeout = operation.get("timeout_seconds", default_timeout)
        if (
            isinstance(op_timeout, bool)
            or not isinstance(op_timeout, (int, float))
            or not 0.1 <= float(op_timeout) <= _MAX_TIMEOUT_SECONDS
        ):
            raise ShadowError(
                "shadow.operation_invalid",
                "Operation timeout_seconds is outside finite bounds",
            )
        require_inventory = operation.get(
            "require_test_inventory", kind in {"test", "accept"}
        )
        allow_skips = operation.get("allow_skips", False)
        if not isinstance(require_inventory, bool) or not isinstance(allow_skips, bool):
            raise ShadowError(
                "shadow.operation_invalid",
                "Operation test-inventory policy flags must be booleans",
            )
        op_gaps: list[dict[str, str]] = []
        if stage not in _SUPPORTED_STAGES:
            op_gaps.append(
                {
                    "operation_id": op_id,
                    "gap_code": "shadow-stage-unsupported",
                    "reason": (
                        f"Shadow stage {stage!r} is not supported on this target"
                    ),
                    "next_action": (
                        "Map to a supported stage or keep as an explicit upstream gap"
                    ),
                }
            )
        if cwd_input["state"] != "bound" or cwd_input.get("mode") != "040000":
            op_gaps.append(
                {
                    "operation_id": op_id,
                    "gap_code": "working-directory-unbound",
                    "reason": (
                        f"Working directory {cwd!r} does not exist in target commit"
                    ),
                    "next_action": "Bind an existing directory in the upstream tree",
                }
            )
        if not inputs["source_inputs"]:
            op_gaps.append(
                {
                    "operation_id": op_id,
                    "gap_code": "source-inputs-unbound",
                    "reason": "Operation declares no source inputs",
                    "next_action": "Declare explicit source_inputs for custody binding",
                }
            )
        if any(item["state"] != "bound" for group in inputs.values() for item in group):
            op_gaps.append(
                {
                    "operation_id": op_id,
                    "gap_code": "input-missing-or-unsafe",
                    "reason": (
                        "One or more declared inputs are absent or unsafe in target "
                        "commit"
                    ),
                    "next_action": (
                        "Correct declared inputs to match tracked regular blobs/trees"
                    ),
                }
            )
        if not oracle:
            op_gaps.append(
                {
                    "operation_id": op_id,
                    "gap_code": "acceptance-oracle-unbound",
                    "reason": "Operation declares no independent acceptance oracle",
                    "next_action": (
                        "Declare an observable acceptance_oracle for this stage"
                    ),
                }
            )
        if not tools:
            op_gaps.append(
                {
                    "operation_id": op_id,
                    "gap_code": "tool-requirements-unbound",
                    "reason": "Operation declares no tool_requirements",
                    "next_action": "Declare explicit required host tools",
                }
            )
        missing_tools = [tool for tool in tools if _resolve_tool(tool) is None]
        subject_id = _canonical_sha256(
            {"commit": commit, "operation": op_id, "argv": argv, "inputs": inputs}
        )
        decision, containment_summary = _evaluate_containment(
            op_id, subject_id, requested_isolation, stage
        )
        if decision.status is not IsolationDecisionStatus.REPORTED_SUFFICIENT:
            op_gaps.append(
                {
                    "operation_id": op_id,
                    "gap_code": "containment-unavailable",
                    "reason": (
                        f"Required isolation level {requested_isolation!r} "
                        f"unavailable ({decision.reason_code})"
                    ),
                    "next_action": (
                        "Run on a worker with the required isolation backend or "
                        "lower requested isolation policy"
                    ),
                }
            )
        explicit_gaps.extend(op_gaps)
        executable = not op_gaps
        planned.append(
            {
                "id": op_id,
                "kind": kind,
                "shadow_stage": stage,
                "argv": argv,
                "cwd": cwd_input,
                "inputs": inputs,
                "tool_requirements": tools,
                "missing_tools": missing_tools,
                "outputs": output_paths,
                "acceptance_oracle": oracle,
                "oracle_argv": oracle_argv,
                "timeout_seconds": float(op_timeout),
                "require_test_inventory": require_inventory,
                "allow_skips": allow_skips,
                "containment": containment_summary,
                "supported": stage in _SUPPORTED_STAGES,
                "executable": executable,
                "gaps": op_gaps,
            }
        )
    return planned, explicit_gaps


def plan_shadow_qualify(args: Any) -> dict[str, object]:
    """Read-only plan mapping upstream operations to shadow stages and gaps."""
    sh = _gt
    shadow_state = sh.status_shadow(args)
    manifest, manifest_bytes = _load_operation_manifest(args.manifest)
    raw_replays = getattr(args, "replays", None)
    replays = 2 if raw_replays is None else int(raw_replays)
    if not 1 <= replays <= _MAX_REPLAYS:
        raise ShadowError(
            "shadow.qualify_invalid",
            f"--replays must be between 1 and {_MAX_REPLAYS}",
        )
    raw_timeout = getattr(args, "timeout_seconds", None)
    default_timeout = (
        _DEFAULT_TIMEOUT_SECONDS if raw_timeout is None else float(raw_timeout)
    )
    if not 0.1 <= default_timeout <= _MAX_TIMEOUT_SECONDS:
        raise ShadowError(
            "shadow.qualify_invalid",
            f"--timeout-seconds must be between 0.1 and {_MAX_TIMEOUT_SECONDS}",
        )
    requested_isolation = str(
        getattr(args, "require_isolation", IsolationLevel.PROCESS_LIMITED.value)
        or IsolationLevel.PROCESS_LIMITED.value
    )
    if requested_isolation not in {
        IsolationLevel.PROCESS_LIMITED.value,
        IsolationLevel.OS_SANDBOXED.value,
    }:
        raise ShadowError(
            "shadow.qualify_invalid",
            "Unsupported isolation level; choose process-limited or os-sandboxed",
        )
    with tempfile.TemporaryDirectory(prefix="litai-shadow-qplan-") as temporary:
        target = _resolve_target_from_shadow(
            shadow_state,
            branch=getattr(args, "branch", None),
            pr_plan=getattr(args, "pr_plan", None),
            scratch=Path(temporary).resolve(),
            base_branch=getattr(args, "base_branch", None),
        )
        planned_ops, explicit_gaps = _plan_operations_for_commit(
            Path(target["repository"]),
            str(target["head_commit"]),
            manifest,
            requested_isolation=requested_isolation,
            default_timeout=default_timeout,
        )
    body: dict[str, object] = {
        "schema": "literate-ai/shadow-qualify-plan@1",
        "shadow": shadow_state["shadow"],
        "shadow_commit": target["shadow_commit"],
        "source_bundle_identity": target["source_bundle_identity"],
        "target_kind": target["kind"],
        "branch": target["branch"],
        "pr_plan_identity": target["pr_plan_identity"],
        "base_commit": target["base_commit"],
        "head_commit": target["head_commit"],
        "snapshot_current": bool(target["snapshot_current"]),
        "manifest_identity": "sha256:" + hashlib.sha256(manifest_bytes).hexdigest(),
        "path_mapping": manifest.get("path_mapping", {}),
        "replays": replays,
        "timeout_seconds": default_timeout,
        "requested_isolation": requested_isolation,
        "operations": planned_ops,
        "explicit_gaps": explicit_gaps,
        "complete_coverage": not explicit_gaps,
        "qualification": "unqualified",
        "effect": "read-only; no upstream source was materialized or executed",
    }
    return sh._plan_identity(body)


def apply_shadow_qualify(args: Any) -> dict[str, object]:
    """Execute mapped upstream operations in isolated shadow attempts."""
    sh = _gt
    if not args.acknowledge:
        raise ShadowError(
            "shadow.acknowledgement_required",
            "Shadow qualification execution requires --acknowledge",
        )
    plan = plan_shadow_qualify(args)
    if args.expect_plan != plan["plan_identity"]:
        raise ShadowError(
            "shadow.plan_stale",
            "Shadow qualification plan changed before execution",
        )
    shadow = Path(str(plan["shadow"]))
    shadow_state = sh.status_shadow(args)
    replays = int(plan["replays"])

    with tempfile.TemporaryDirectory(prefix="litai-shadow-attempt-") as temporary:
        scratch = Path(temporary).resolve()
        target = _resolve_target_from_shadow(
            shadow_state,
            branch=getattr(args, "branch", None),
            pr_plan=getattr(args, "pr_plan", None),
            scratch=scratch,
            base_branch=getattr(args, "base_branch", None),
        )
        if (
            target["shadow_commit"] != plan["shadow_commit"]
            or target["head_commit"] != plan["head_commit"]
            or target["base_commit"] != plan["base_commit"]
        ):
            raise ShadowError(
                "shadow.plan_stale",
                "Shadow snapshot changed between qualification plan and apply",
            )
        repo = Path(target["repository"])
        qual_mapping = dict(plan.get("path_mapping") or {})
        head_root = scratch / "head-source"
        head_entries, head_inventory = _materialize_commit_tree(
            repo,
            str(target["head_commit"]),
            head_root,
            path_mapping=qual_mapping,
        )
        base_tree = None
        if target["base_commit"] is not None:
            base_root = scratch / "base-source"
            base_entries, _ = _materialize_commit_tree(
                repo,
                str(target["base_commit"]),
                base_root,
                path_mapping=qual_mapping,
            )
            base_tree = (base_root, base_entries)

        results = []
        for op in plan["operations"]:
            results.append(
                _evaluate_operation_on_tree(
                    head_root,
                    head_entries,
                    op,
                    replays=replays,
                    base_tree=base_tree,
                    check_source_immutability=True,
                )
            )

    has_gaps = bool(plan["explicit_gaps"])
    has_uncertain = any(item["uncertain"] for item in results)
    has_failures = any(
        not item["admitted"] and item["verdict"] not in {"gap", "uncertain"}
        for item in results
    )
    if has_uncertain:
        aggregate = "uncertain"
    elif has_failures:
        aggregate = "failed"
    elif has_gaps:
        aggregate = "partial_supported_only"
    elif not bool(plan["snapshot_current"]):
        aggregate = "admitted_stale_snapshot"
    else:
        aggregate = "admitted_green"

    attempt_body: dict[str, object] = {
        "schema": "literate-ai/shadow-qualify-attempt@1",
        "plan_identity": plan["plan_identity"],
        "shadow_commit": plan["shadow_commit"],
        "source_bundle_identity": plan["source_bundle_identity"],
        "target_kind": plan["target_kind"],
        "branch": plan["branch"],
        "pr_plan_identity": plan["pr_plan_identity"],
        "base_commit": plan["base_commit"],
        "head_commit": plan["head_commit"],
        "snapshot_current": bool(plan["snapshot_current"]),
        "head_inventory_identity": head_inventory,
        "manifest_identity": plan["manifest_identity"],
        "path_mapping": plan["path_mapping"],
        "requested_isolation": plan["requested_isolation"],
        "replays": replays,
        "explicit_gaps": plan["explicit_gaps"],
        "operations": results,
        "verdict": aggregate,
        "complete_upstream_qualification": (
            aggregate == "admitted_green" and bool(plan["snapshot_current"])
        ),
        "live_admission_restorable_from_json": False,
    }
    attempt = _with_identity(attempt_body, "attempt_identity")
    _publish_record(
        shadow,
        "attempts",
        str(attempt["attempt_identity"]),
        "attempt.json",
        attempt,
    )

    recorded_findings: list[dict[str, object]] = []
    for item in results:
        if item["admitted"]:
            continue
        finding_body: dict[str, object] = {
            "schema": "literate-ai/shadow-finding@1",
            "attempt_identity": attempt["attempt_identity"],
            "plan_identity": plan["plan_identity"],
            "shadow_commit": plan["shadow_commit"],
            "target_kind": plan["target_kind"],
            "branch": plan["branch"],
            "pr_plan_identity": plan["pr_plan_identity"],
            "base_commit": plan["base_commit"],
            "head_commit": plan["head_commit"],
            "operation_id": item["operation_id"],
            "kind": item["kind"],
            "shadow_stage": item["shadow_stage"],
            "causal_class": item["causal_class"],
            "reproducible": item["reproducible"],
            "uncertain": item["uncertain"],
            "repair_eligible": item["repair_eligible"],
            "regression": item.get("regression"),
            "pre_existing": item.get("pre_existing"),
            "counterexample": {
                "verdict": item["verdict"],
                "replays": item["replays"],
                "oracle_run": item["oracle_run"],
                "base_run": item["base_run"],
                "gaps": item["gaps"],
            },
        }
        finding = _with_identity(finding_body, "finding_identity")
        _publish_record(
            shadow,
            "findings",
            str(finding["finding_identity"]),
            "finding.json",
            finding,
        )
        recorded_findings.append(
            {
                "finding_identity": finding["finding_identity"],
                "operation_id": finding["operation_id"],
                "causal_class": finding["causal_class"],
                "reproducible": finding["reproducible"],
                "uncertain": finding["uncertain"],
                "repair_eligible": finding["repair_eligible"],
            }
        )

    attempt["findings"] = recorded_findings
    return attempt


def _existing_reconciliations_for_finding(
    shadow: Path, finding_identity: str
) -> list[dict[str, object]]:
    records = _list_verified_records(
        shadow,
        "reconciliations",
        "reconciliation.json",
        "literate-ai/shadow-reconciliation@1",
        "reconciliation_identity",
    )
    return [
        record
        for record in records
        if record.get("finding_identity") == finding_identity
    ]


def _has_blocking_gap(explicit_gaps: list[dict[str, object]]) -> bool:
    return any(
        gap.get("gap_code") != "shadow-stage-unsupported" for gap in explicit_gaps
    )


def plan_shadow_repair(args: Any) -> dict[str, object]:
    """Plan a targeted shadow repair bound to a proven, repair-eligible finding."""
    sh = _gt
    shadow_state = sh.status_shadow(args)
    shadow = Path(str(shadow_state["shadow"]))
    finding = _read_verified_record(
        shadow,
        "findings",
        args.finding,
        "finding.json",
        "literate-ai/shadow-finding@1",
        "finding_identity",
    )
    if not finding.get("repair_eligible"):
        raise ShadowError(
            "shadow.repair_ineligible",
            f"Finding with causal class {finding.get('causal_class')!r} is not "
            "eligible for automatic repair",
        )
    attempt = _read_verified_record(
        shadow,
        "attempts",
        str(finding["attempt_identity"]),
        "attempt.json",
        "literate-ai/shadow-qualify-attempt@1",
        "attempt_identity",
    )
    prior_reconciliations = _existing_reconciliations_for_finding(
        shadow, str(finding["finding_identity"])
    )
    allow_after_rejection = bool(getattr(args, "allow_after_rejection", False))
    for record in prior_reconciliations:
        disposition = record.get("disposition")
        if disposition in {"accepted", "superseded_by_upstream"}:
            raise ShadowError(
                "shadow.repair_already_reconciled",
                "Finding has already been reconciled as resolved upstream",
            )
        if (
            disposition in {"rejected", "rejected_contested_green"}
            and not allow_after_rejection
        ):
            raise ShadowError(
                "shadow.repair_duplicate_refused",
                "Finding has a retained upstream rejection; pass "
                "--allow-after-rejection only for a new evidence-backed revision",
            )
    patch, patch_bytes = _load_repair_patch(args.patch)
    manifest, manifest_bytes = _load_operation_manifest(args.manifest)
    manifest_id = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    if manifest_id != attempt.get("manifest_identity"):
        raise ShadowError(
            "shadow.manifest_mismatch",
            "Repair manifest must match the finding attempt manifest",
        )
    requested_isolation = str(
        getattr(args, "require_isolation", IsolationLevel.PROCESS_LIMITED.value)
        or IsolationLevel.PROCESS_LIMITED.value
    )
    if requested_isolation not in {
        IsolationLevel.PROCESS_LIMITED.value,
        IsolationLevel.OS_SANDBOXED.value,
    }:
        raise ShadowError(
            "shadow.repair_invalid",
            "Unsupported isolation level; choose process-limited or os-sandboxed",
        )
    with tempfile.TemporaryDirectory(prefix="litai-shadow-rplan-") as temporary:
        scratch = Path(temporary).resolve()
        target = _resolve_target_from_shadow(
            shadow_state,
            branch=(
                str(finding["branch"]) if finding["target_kind"] == "branch" else None
            ),
            pr_plan=(
                str(finding["pr_plan_identity"])
                if finding["target_kind"] == "pull_request"
                else None
            ),
            scratch=scratch,
            pin_commit=str(finding["head_commit"]),
        )
        lane_source = scratch / "plan-source"
        manifest_mapping = _normalize_path_mapping(
            manifest.get("path_mapping") or {}, "shadow.export_mapping_invalid"
        )
        patch_mapping = _normalize_path_mapping(
            patch.get("path_mapping") or {}, "shadow.export_mapping_invalid"
        )
        if manifest_mapping and patch_mapping and manifest_mapping != patch_mapping:
            raise ShadowError(
                "shadow.export_mapping_invalid",
                "Patch path_mapping disagrees with manifest path_mapping",
            )
        repair_mapping = manifest_mapping or patch_mapping
        _materialize_commit_tree(
            Path(target["repository"]),
            str(finding["head_commit"]),
            lane_source,
            path_mapping=repair_mapping,
        )
        _check_test_weakening(
            finding,
            patch,
            source_root=lane_source,
            path_mapping=repair_mapping,
        )
    body: dict[str, object] = {
        "schema": "literate-ai/shadow-repair-plan@1",
        "shadow": shadow_state["shadow"],
        "shadow_commit": shadow_state["shadow_commit"],
        "finding_identity": finding["finding_identity"],
        "attempt_identity": finding["attempt_identity"],
        "target_kind": finding["target_kind"],
        "branch": finding["branch"],
        "pr_plan_identity": finding["pr_plan_identity"],
        "base_commit": finding["base_commit"],
        "head_commit": finding["head_commit"],
        "operation_id": finding["operation_id"],
        "causal_class": finding["causal_class"],
        "patch_identity": "sha256:" + hashlib.sha256(patch_bytes).hexdigest(),
        "manifest_identity": manifest_id,
        "requested_isolation": requested_isolation,
        "rationale": patch["rationale"],
        "touched_paths": [item["path"] for item in patch["operations"]],
        "path_mapping": repair_mapping,
        "effect": "read-only; no shadow repair lane was modified or executed",
    }
    return sh._plan_identity(body)


def apply_shadow_repair(args: Any) -> dict[str, object]:
    """Apply and verify a targeted repair inside an isolated shadow lane."""
    sh = _gt
    if not args.acknowledge:
        raise ShadowError(
            "shadow.acknowledgement_required",
            "Shadow repair execution requires --acknowledge",
        )
    plan = plan_shadow_repair(args)
    if args.expect_plan != plan["plan_identity"]:
        raise ShadowError(
            "shadow.plan_stale", "Shadow repair plan changed before apply"
        )
    shadow = Path(str(plan["shadow"]))
    shadow_state = sh.status_shadow(args)
    finding = _read_verified_record(
        shadow,
        "findings",
        args.finding,
        "finding.json",
        "literate-ai/shadow-finding@1",
        "finding_identity",
    )
    patch, patch_bytes = _load_repair_patch(args.patch)
    manifest, manifest_bytes = _load_operation_manifest(args.manifest)
    if (
        "sha256:" + hashlib.sha256(patch_bytes).hexdigest() != plan["patch_identity"]
        or "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
        != plan["manifest_identity"]
    ):
        raise ShadowError(
            "shadow.plan_stale",
            "Repair patch or manifest changed between plan and apply",
        )
    raw_replays = getattr(args, "replays", None)
    replays = 2 if raw_replays is None else int(raw_replays)
    if not 1 <= replays <= _MAX_REPLAYS:
        raise ShadowError(
            "shadow.repair_invalid",
            f"--replays must be between 1 and {_MAX_REPLAYS}",
        )
    requested_isolation = str(plan["requested_isolation"])
    repair_mapping = dict(plan.get("path_mapping") or {})

    with tempfile.TemporaryDirectory(prefix="litai-shadow-repair-") as temporary:
        scratch = Path(temporary).resolve()
        target = _resolve_target_from_shadow(
            shadow_state,
            branch=(
                str(finding["branch"]) if finding["target_kind"] == "branch" else None
            ),
            pr_plan=(
                str(finding["pr_plan_identity"])
                if finding["target_kind"] == "pull_request"
                else None
            ),
            scratch=scratch,
            pin_commit=str(finding["head_commit"]),
        )
        repo = Path(target["repository"])
        lane_source = scratch / "repaired-source"
        _materialize_commit_tree(
            repo,
            str(finding["head_commit"]),
            lane_source,
            path_mapping=repair_mapping,
        )
        _check_test_weakening(
            finding,
            patch,
            source_root=lane_source,
            path_mapping=repair_mapping,
        )
        file_records, unified_diff = _apply_patch_to_tree(lane_source, patch)

        effective_manifest = dict(manifest)
        effective_manifest["path_mapping"] = repair_mapping
        planned_ops, explicit_gaps = _plan_operations_for_commit(
            repo,
            str(finding["head_commit"]),
            effective_manifest,
            requested_isolation=requested_isolation,
            default_timeout=_DEFAULT_TIMEOUT_SECONDS,
        )
        # Re-run all executable operations (reproducer + regressions + oracles)
        # on isolated copies of the repaired shadow lane with immutability checks.
        op_results = []
        for op in planned_ops:
            op_results.append(
                _evaluate_operation_on_tree(
                    lane_source,
                    [],
                    op,
                    replays=replays,
                    base_tree=None,
                    check_source_immutability=True,
                )
            )

    reproducer_result = next(
        (
            item
            for item in op_results
            if item["operation_id"] == finding["operation_id"]
        ),
        None,
    )
    supported_results = [item for item in op_results if item["verdict"] != "gap"]
    shadow_verified = bool(
        not _has_blocking_gap(explicit_gaps)
        and reproducer_result is not None
        and reproducer_result["admitted"]
        and supported_results
        and all(item["admitted"] for item in supported_results)
    )
    repair_body: dict[str, object] = {
        "schema": "literate-ai/shadow-repair@1",
        "plan_identity": plan["plan_identity"],
        "shadow_commit": plan["shadow_commit"],
        "finding_identity": finding["finding_identity"],
        "attempt_identity": finding["attempt_identity"],
        "target_kind": finding["target_kind"],
        "branch": finding["branch"],
        "pr_plan_identity": finding["pr_plan_identity"],
        "base_commit": finding["base_commit"],
        "head_commit": finding["head_commit"],
        "operation_id": finding["operation_id"],
        "patch_identity": plan["patch_identity"],
        "manifest_identity": plan["manifest_identity"],
        "requested_isolation": requested_isolation,
        "rationale": patch["rationale"],
        "modifies_tests_justification": patch["modifies_tests_justification"],
        "path_mapping": plan["path_mapping"],
        "patch_operations": patch["operations"],
        "file_records": file_records,
        "unified_diff_sha256": "sha256:"
        + hashlib.sha256(unified_diff.encode("utf-8")).hexdigest(),
        "explicit_gaps": explicit_gaps,
        "complete_coverage": not explicit_gaps,
        "operations": op_results,
        "shadow_verified": shadow_verified,
        "upstream_verified": False,
        "upstream_accepted": False,
    }
    repair = _with_identity(repair_body, "repair_identity")
    _publish_record(
        shadow,
        "repairs",
        str(repair["repair_identity"]),
        "repair.json",
        repair,
        extra_files={"repair.patch": unified_diff.encode("utf-8")},
    )
    return repair


def plan_shadow_repair_export(args: Any) -> dict[str, object]:
    """Read-only plan to inverse-map and rebase a verified shadow repair."""
    sh = _gt
    shadow_state = sh.status_shadow(args)
    shadow = Path(str(shadow_state["shadow"]))
    repair = _read_verified_record(
        shadow,
        "repairs",
        args.repair,
        "repair.json",
        "literate-ai/shadow-repair@1",
        "repair_identity",
    )
    if not repair.get("shadow_verified"):
        raise ShadowError(
            "shadow.export_unverified_repair",
            "Only a shadow-verified repair may be exported upstream",
        )
    manifest, manifest_bytes = _load_operation_manifest(args.manifest)
    manifest_id = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    if manifest_id != repair.get("manifest_identity"):
        raise ShadowError(
            "shadow.manifest_mismatch",
            "Export manifest must match the verified shadow repair manifest",
        )
    requested_isolation = str(
        getattr(args, "require_isolation", IsolationLevel.PROCESS_LIMITED.value)
        or IsolationLevel.PROCESS_LIMITED.value
    )
    if requested_isolation not in {
        IsolationLevel.PROCESS_LIMITED.value,
        IsolationLevel.OS_SANDBOXED.value,
    }:
        raise ShadowError(
            "shadow.export_invalid",
            "Unsupported isolation level; choose process-limited or os-sandboxed",
        )
    mapped_ops = _inverse_map_operations(
        list(repair["patch_operations"]),
        dict(repair.get("path_mapping") or {}),
    )
    registry = json.loads(
        sh._bounded_file(shadow / ".literate-shadow" / "registry.json", 64 * 1024)
    )
    upstream = sh._upstream_root(str(registry["upstream"]))
    forge = sh._forge_identity(
        sh._git(upstream, "config", "--local", "--get", "remote.origin.url")
    )
    if forge != registry.get("forge"):
        raise ShadowError("shadow.forge_changed", "Upstream forge identity changed")
    target_branch = str(args.target_branch)
    current_target_commit = sh._branch_commit(upstream, target_branch)
    original_commit = str(repair["head_commit"])
    body: dict[str, object] = {
        "schema": "literate-ai/shadow-repair-export-plan@1",
        "shadow": shadow_state["shadow"],
        "shadow_commit": shadow_state["shadow_commit"],
        "repair_identity": repair["repair_identity"],
        "finding_identity": repair["finding_identity"],
        "upstream": str(upstream),
        "target_branch": target_branch,
        "original_commit": original_commit,
        "current_target_commit": current_target_commit,
        "base_drift_detected": current_target_commit != original_commit,
        "manifest_identity": manifest_id,
        "requested_isolation": requested_isolation,
        "mapped_paths": [
            {"shadow_path": item["shadow_path"], "upstream_path": item["upstream_path"]}
            for item in mapped_ops
        ],
        "effect": "read-only; no upstream checkout was created or modified",
    }
    return sh._plan_identity(body)


def _git_export_env() -> dict[str, str]:
    return {
        "GIT_AUTHOR_NAME": "Literate AI Shadow",
        "GIT_AUTHOR_EMAIL": "shadow@literate-ai.invalid",
        "GIT_COMMITTER_NAME": "Literate AI Shadow",
        "GIT_COMMITTER_EMAIL": "shadow@literate-ai.invalid",
    }


def _validate_export_destination(dest_arg: str, upstream: Path, shadow: Path) -> Path:
    dest = Path(dest_arg).expanduser()
    if path_is_link_or_reparse(dest) or dest.exists():
        raise ShadowError(
            "shadow.destination_exists", "Export destination already exists"
        )
    if not dest.parent.is_dir() or path_is_link_or_reparse(dest.parent):
        raise ShadowError(
            "shadow.destination_invalid",
            "Export destination parent must be an existing real directory",
        )
    resolved_parent = dest.parent.resolve(strict=True)
    for forbidden in (upstream.resolve(strict=True), shadow.resolve(strict=True)):
        try:
            resolved_parent.relative_to(forbidden)
        except ValueError:
            continue
        raise ShadowError(
            "shadow.destination_invalid",
            "Export destination cannot be inside upstream or shadow repositories",
        )
    return resolved_parent / dest.name


def apply_shadow_repair_export(args: Any) -> dict[str, object]:
    """Inverse-map and rebase repair into an upstream checkout and rerun gates."""
    sh = _gt
    if not args.acknowledge:
        raise ShadowError(
            "shadow.acknowledgement_required",
            "Repair export requires --acknowledge",
        )
    plan = plan_shadow_repair_export(args)
    if args.expect_plan != plan["plan_identity"]:
        raise ShadowError(
            "shadow.plan_stale", "Repair export plan changed before apply"
        )
    shadow = Path(str(plan["shadow"]))
    repair = _read_verified_record(
        shadow,
        "repairs",
        args.repair,
        "repair.json",
        "literate-ai/shadow-repair@1",
        "repair_identity",
    )
    manifest, manifest_bytes = _load_operation_manifest(args.manifest)
    if (
        "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
        != plan["manifest_identity"]
    ):
        raise ShadowError(
            "shadow.plan_stale",
            "Export manifest changed between plan and apply",
        )
    export_mapping = dict(repair.get("path_mapping") or {})
    upstream_manifest = _inverse_map_manifest_for_upstream(manifest, export_mapping)
    mapped_ops = _inverse_map_operations(
        list(repair["patch_operations"]),
        export_mapping,
    )
    upstream = Path(str(plan["upstream"]))
    original_commit = str(plan["original_commit"])
    current_target_commit = str(plan["current_target_commit"])
    requested_isolation = str(plan["requested_isolation"])
    raw_replays = getattr(args, "replays", None)
    replays = 1 if raw_replays is None else int(raw_replays)
    if not 1 <= replays <= _MAX_REPLAYS:
        raise ShadowError(
            "shadow.export_invalid", f"--replays must be between 1 and {_MAX_REPLAYS}"
        )

    destination_patch: Path | None = None
    if getattr(args, "destination", None):
        destination_patch = _validate_export_destination(
            str(args.destination), upstream, shadow
        )

    with tempfile.TemporaryDirectory(prefix="litai-shadow-export-") as temporary:
        scratch = Path(temporary).resolve()
        checkout = scratch / "upstream-checkout"
        checkout.mkdir(mode=0o700)
        sh._git(
            checkout,
            *_git_init_args(current_target_commit),
            "-q",
            str(checkout),
        )
        # Bundle target branch from upstream without modifying upstream or using
        # network/file transports.
        bundle = scratch / "upstream-export.bundle"
        target_ref = f"refs/heads/{plan['target_branch']}"
        sh._create_bounded_bundle(upstream, bundle, [target_ref])
        unbundled = _unbundle_refs(checkout, bundle)
        if unbundled.get(target_ref) != current_target_commit:
            raise ShadowError(
                "shadow.export_failed",
                "Upstream target branch changed during export",
            )
        sh._git(checkout, "update-ref", "refs/heads/target", current_target_commit)
        # Ensure original_commit is present in the fresh checkout; if it came from
        # a verified PR lane or shadow custody bundle, unbundle it safely.
        has_original = (
            sh._bounded_git(
                checkout,
                "cat-file",
                "-e",
                f"{original_commit}^{{commit}}",
                timeout=10,
                stdout_limit=1024,
                failure_code="shadow.export_failed",
                failure_message="Original commit check failed",
            ).returncode
            == 0
        )
        if not has_original and repair.get("pr_plan_identity"):
            lane_status = sh.status_shadow_pr(
                SimpleNamespace(
                    shadow=str(shadow), plan_identity=str(repair["pr_plan_identity"])
                )
            )
            lane_bundle = Path(str(lane_status["lane"])) / "source.bundle"
            _unbundle_refs(checkout, lane_bundle)
        elif not has_original:
            for candidate_bundle in _all_shadow_bundle_paths(shadow):
                _unbundle_refs(checkout, candidate_bundle)
                if (
                    sh._bounded_git(
                        checkout,
                        "cat-file",
                        "-e",
                        f"{original_commit}^{{commit}}",
                        timeout=10,
                        stdout_limit=1024,
                        failure_code="shadow.export_failed",
                        failure_message="Original commit check failed",
                    ).returncode
                    == 0
                ):
                    break

        # Validate both commit trees for symlinks/unsafe entries BEFORE Git
        # checks out any files into the temporary working tree.
        sh._pr_source_entries(checkout, original_commit)
        sh._pr_source_entries(checkout, current_target_commit)

        sh._git(checkout, "checkout", "-q", "--detach", original_commit)
        inverse_patch = {
            "schema": "literate-ai/shadow-repair-patch@1",
            "rationale": repair["rationale"],
            "modifies_tests_justification": repair.get("modifies_tests_justification"),
            "path_mapping": {},
            "operations": [
                {
                    "action": item["action"],
                    "path": item["upstream_path"],
                    "expected_base_sha256": item["expected_base_sha256"],
                    "content": item["content"],
                    "executable": item["executable"],
                }
                for item in mapped_ops
            ],
        }
        _apply_patch_to_tree(checkout, inverse_patch)
        sh._git(checkout, "add", "-f", "-A")
        sh._git(
            checkout,
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "Shadow repair candidate",
            environment=_git_export_env(),
        )
        repair_commit = sh._git(checkout, "rev-parse", "HEAD")

        conflict_files: list[str] = []
        rebased = current_target_commit != original_commit
        export_status = "clean"
        rebased_commit: str | None = repair_commit
        exported_diff = ""
        op_results: list[dict[str, object]] = []
        explicit_gaps: list[dict[str, object]] = []
        upstream_verified = False

        if rebased:
            sh._git(checkout, "checkout", "-q", "--detach", current_target_commit)
            cherry = sh._bounded_git(
                checkout,
                "-c",
                "commit.gpgsign=false",
                "cherry-pick",
                repair_commit,
                timeout=30,
                stdout_limit=64 * 1024,
                stderr_limit=64 * 1024,
                failure_code="shadow.export_failed",
                failure_message="Git three-way cherry-pick failed",
                environment=_git_export_env(),
            )
            if cherry.returncode != 0:
                unmerged = sh._git(
                    checkout,
                    "-c",
                    "core.quotePath=false",
                    "diff",
                    "--name-only",
                    "--diff-filter=U",
                )
                conflict_files = sorted(line for line in unmerged.splitlines() if line)
                sh._bounded_git(
                    checkout,
                    "cherry-pick",
                    "--abort",
                    timeout=15,
                    stdout_limit=4096,
                    failure_code="shadow.export_failed",
                    failure_message="Cherry-pick abort failed",
                )
                if conflict_files:
                    export_status = "conflict"
                    rebased_commit = None
                else:
                    raise ShadowError(
                        "shadow.export_failed",
                        "Git rebase did not produce a clean patch or merge conflict",
                    )
            else:
                rebased_commit = sh._git(checkout, "rev-parse", "HEAD")

        if export_status == "clean" and rebased_commit is not None:
            diff_res = sh._bounded_git(
                checkout,
                "diff",
                f"{current_target_commit}..{rebased_commit}",
                timeout=30,
                stdout_limit=_MAX_PATCH_BYTES,
                failure_code="shadow.export_failed",
                failure_message="Export diff exceeded bounds",
            )
            if diff_res.returncode != 0:
                raise ShadowError(
                    "shadow.export_failed", "Git diff generation failed for export"
                )
            exported_diff = diff_res.stdout.decode("utf-8", errors="replace")
            # Materialize clean non-.git tree for isolated upstream gate execution.
            verify_source = scratch / "verify-upstream-source"
            verify_entries, _ = _materialize_commit_tree(
                checkout, rebased_commit, verify_source
            )
            planned_ops, explicit_gaps = _plan_operations_for_commit(
                checkout,
                rebased_commit,
                upstream_manifest,
                requested_isolation=requested_isolation,
                default_timeout=_DEFAULT_TIMEOUT_SECONDS,
                apply_path_mapping=False,
            )
            for op in planned_ops:
                op_results.append(
                    _evaluate_operation_on_tree(
                        verify_source,
                        verify_entries,
                        op,
                        replays=replays,
                        base_tree=None,
                        check_source_immutability=True,
                    )
                )
            reproducer_result = next(
                (
                    item
                    for item in op_results
                    if item["operation_id"] == repair["operation_id"]
                ),
                None,
            )
            supported_results = [
                item for item in op_results if item["verdict"] != "gap"
            ]
            upstream_verified = bool(
                not _has_blocking_gap(explicit_gaps)
                and reproducer_result is not None
                and reproducer_result["admitted"]
                and supported_results
                and all(item["admitted"] for item in supported_results)
            )
            if destination_patch is not None and upstream_verified:
                with destination_patch.open("xb") as handle:
                    handle.write(exported_diff.encode("utf-8"))

    export_body: dict[str, object] = {
        "schema": "literate-ai/shadow-repair-export@1",
        "plan_identity": plan["plan_identity"],
        "shadow_commit": plan["shadow_commit"],
        "repair_identity": repair["repair_identity"],
        "finding_identity": repair["finding_identity"],
        "target_branch": plan["target_branch"],
        "original_commit": original_commit,
        "current_target_commit": current_target_commit,
        "rebased": rebased,
        "status": export_status,
        "conflict_files": conflict_files,
        "rebased_commit": rebased_commit,
        "requested_isolation": requested_isolation,
        "exported_diff_sha256": (
            "sha256:" + hashlib.sha256(exported_diff.encode("utf-8")).hexdigest()
            if export_status == "clean"
            else None
        ),
        "explicit_gaps": explicit_gaps,
        "complete_coverage": not explicit_gaps,
        "operations": op_results,
        "upstream_verified": upstream_verified,
        "upstream_published": False,
        "upstream_accepted": False,
    }
    export_record = _with_identity(export_body, "export_identity")
    extra = (
        {"export.patch": exported_diff.encode("utf-8")}
        if export_status == "clean"
        else {}
    )
    _publish_record(
        shadow,
        "exports",
        str(export_record["export_identity"]),
        "export.json",
        export_record,
        extra_files=extra,
    )
    return export_record


def reconcile_shadow_accept(args: Any) -> dict[str, object]:
    """Reconcile an accepted upstream change after ordinary shadow synchronization."""
    sh = _gt
    if not args.acknowledge:
        raise ShadowError(
            "shadow.acknowledgement_required",
            "Reconciling an accepted upstream change requires --acknowledge",
        )
    shadow_state = sh.status_shadow(args)
    shadow = Path(str(shadow_state["shadow"]))
    repair = _read_verified_record(
        shadow,
        "repairs",
        args.repair,
        "repair.json",
        "literate-ai/shadow-repair@1",
        "repair_identity",
    )
    if not repair.get("shadow_verified"):
        raise ShadowError(
            "shadow.reconcile_invalid",
            "Cannot reconcile acceptance for an unverified repair",
        )
    manifest, manifest_bytes = _load_operation_manifest(args.manifest)
    manifest_id = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    if manifest_id != repair.get("manifest_identity"):
        raise ShadowError(
            "shadow.manifest_mismatch",
            "Reconciliation manifest must match the verified shadow repair manifest",
        )
    upstream_link = _validate_upstream_link(getattr(args, "upstream_link", None))
    branch = str(args.branch)
    if branch != repair.get("branch"):
        raise ShadowError(
            "shadow.reconcile_invalid",
            "Acceptance reconciliation branch must match the repair target branch",
        )
    raw_replays = getattr(args, "replays", None)
    replays = 1 if raw_replays is None else int(raw_replays)
    if not 1 <= replays <= _MAX_REPLAYS:
        raise ShadowError(
            "shadow.reconcile_invalid",
            f"--replays must be between 1 and {_MAX_REPLAYS}",
        )
    requested_isolation = str(
        getattr(args, "require_isolation", IsolationLevel.PROCESS_LIMITED.value)
        or IsolationLevel.PROCESS_LIMITED.value
    )
    if requested_isolation not in {
        IsolationLevel.PROCESS_LIMITED.value,
        IsolationLevel.OS_SANDBOXED.value,
    }:
        raise ShadowError(
            "shadow.reconcile_invalid",
            "Unsupported isolation level; choose process-limited or os-sandboxed",
        )

    repair_mapping = dict(repair.get("path_mapping") or {})
    upstream_manifest = _inverse_map_manifest_for_upstream(manifest, repair_mapping)
    with tempfile.TemporaryDirectory(prefix="litai-shadow-accept-") as temporary:
        scratch = Path(temporary).resolve()
        target = _resolve_target_from_shadow(
            shadow_state,
            branch=branch,
            pr_plan=None,
            scratch=scratch,
        )
        merged_commit = str(target["head_commit"])
        anchor_commit = (
            str(repair["head_commit"])
            if repair.get("target_kind") == "branch"
            else str(repair["base_commit"])
        )
        if merged_commit == anchor_commit:
            raise ShadowError(
                "shadow.reconcile_not_synced",
                "Synchronized shadow branch has not advanced past the failing commit",
            )
        repo = Path(target["repository"])
        ancestry = sh._bounded_git(
            repo,
            "merge-base",
            "--is-ancestor",
            anchor_commit,
            merged_commit,
            timeout=10,
            stdout_limit=4096,
            failure_code="shadow.reconcile_invalid",
            failure_message="Ancestry verification failed",
        )
        if ancestry.returncode != 0:
            raise ShadowError(
                "shadow.reconcile_invalid",
                "Synchronized commit does not descend from the failing commit",
            )
        synced_source = scratch / "synced-source"
        synced_entries, synced_inventory = _materialize_commit_tree(
            repo, merged_commit, synced_source
        )
        mapped_ops = _inverse_map_operations(
            list(repair["patch_operations"]),
            repair_mapping,
        )
        exact_match = True
        for item in mapped_ops:
            target_file = _assert_no_link_ancestors(
                synced_source, str(item["upstream_path"]), "shadow.custody_invalid"
            )
            if item["action"] == "delete":
                if target_file.exists():
                    exact_match = False
            else:
                expected_sha = (
                    "sha256:"
                    + hashlib.sha256(str(item["content"]).encode("utf-8")).hexdigest()
                )
                if not target_file.is_file():
                    exact_match = False
                else:
                    actual_sha = (
                        "sha256:" + hashlib.sha256(target_file.read_bytes()).hexdigest()
                    )
                    if actual_sha != expected_sha:
                        exact_match = False

        planned_ops, explicit_gaps = _plan_operations_for_commit(
            repo,
            merged_commit,
            upstream_manifest,
            requested_isolation=requested_isolation,
            default_timeout=_DEFAULT_TIMEOUT_SECONDS,
            apply_path_mapping=False,
        )
        op_results = []
        for op in planned_ops:
            op_results.append(
                _evaluate_operation_on_tree(
                    synced_source,
                    synced_entries,
                    op,
                    replays=replays,
                    base_tree=None,
                    check_source_immutability=True,
                )
            )

    reproducer_result = next(
        (item for item in op_results if item["operation_id"] == repair["operation_id"]),
        None,
    )
    supported_results = [item for item in op_results if item["verdict"] != "gap"]
    verified_resolved = bool(
        not _has_blocking_gap(explicit_gaps)
        and reproducer_result is not None
        and reproducer_result["admitted"]
        and supported_results
        and all(item["admitted"] for item in supported_results)
    )
    if not verified_resolved:
        raise ShadowError(
            "shadow.reconcile_defect_still_present",
            "Synchronized upstream branch did not pass mapped verification; "
            "refusal prevents unearned acceptance",
        )

    reconciliation_body: dict[str, object] = {
        "schema": "literate-ai/shadow-reconciliation@1",
        "disposition": "accepted",
        "shadow_commit": shadow_state["shadow_commit"],
        "source_bundle_identity": shadow_state["source_bundle_identity"],
        "finding_identity": repair["finding_identity"],
        "repair_identity": repair["repair_identity"],
        "branch": branch,
        "merged_commit": merged_commit,
        "synced_inventory_identity": synced_inventory,
        "merge_kind": "exact" if exact_match else "squash_or_adapted",
        "manifest_identity": manifest_id,
        "requested_isolation": requested_isolation,
        "explicit_gaps": explicit_gaps,
        "complete_coverage": not explicit_gaps,
        "operations": op_results,
        "duplicate_application_prevented": True,
        "finding_dismissed": True,
        "local_divergence": False,
        "upstream_link": upstream_link,
        "rationale": (
            "Verified accepted upstream commit via content inspection and "
            "fresh mapped execution"
        ),
    }
    record = _with_identity(reconciliation_body, "reconciliation_identity")
    _publish_record(
        shadow,
        "reconciliations",
        str(record["reconciliation_identity"]),
        "reconciliation.json",
        record,
    )
    return record


def reconcile_shadow_reject(args: Any) -> dict[str, object]:
    """Retain a rejected upstream outcome and contest invalid green claims."""
    sh = _gt
    if not args.acknowledge:
        raise ShadowError(
            "shadow.acknowledgement_required",
            "Recording an upstream rejection requires --acknowledge",
        )
    shadow_state = sh.status_shadow(args)
    shadow = Path(str(shadow_state["shadow"]))
    finding = _read_verified_record(
        shadow,
        "findings",
        args.finding,
        "finding.json",
        "literate-ai/shadow-finding@1",
        "finding_identity",
    )
    attempt = _read_verified_record(
        shadow,
        "attempts",
        str(finding["attempt_identity"]),
        "attempt.json",
        "literate-ai/shadow-qualify-attempt@1",
        "attempt_identity",
    )
    rationale = str(args.rationale or "").strip()
    if not 1 <= len(rationale) <= 4096:
        raise ShadowError(
            "shadow.reconcile_invalid",
            "Rejection requires a non-empty bounded --rationale",
        )
    upstream_link = _validate_upstream_link(getattr(args, "upstream_link", None))
    upstream_ref = _validate_upstream_ref(getattr(args, "upstream_ref", None))
    requested_isolation = str(
        getattr(args, "require_isolation", IsolationLevel.PROCESS_LIMITED.value)
        or IsolationLevel.PROCESS_LIMITED.value
    )
    if requested_isolation not in {
        IsolationLevel.PROCESS_LIMITED.value,
        IsolationLevel.OS_SANDBOXED.value,
    }:
        raise ShadowError(
            "shadow.reconcile_invalid",
            "Unsupported isolation level; choose process-limited or os-sandboxed",
        )
    repair_identity = getattr(args, "repair", None)
    patch_identity = None
    if repair_identity is not None:
        repair = _read_verified_record(
            shadow,
            "repairs",
            repair_identity,
            "repair.json",
            "literate-ai/shadow-repair@1",
            "repair_identity",
        )
        if repair["finding_identity"] != finding["finding_identity"]:
            raise ShadowError(
                "shadow.reconcile_invalid",
                "Specified repair does not belong to this finding",
            )
        patch_identity = repair["patch_identity"]

    claims_green = bool(getattr(args, "upstream_claims_green", False))
    comparison: dict[str, object] | None = None
    disposition = "rejected"
    finding_dismissed = False
    green_claim_verdict: str | None = None

    if claims_green:
        if not getattr(args, "manifest", None) or not getattr(
            args, "upstream_test_manifest", None
        ):
            raise ShadowError(
                "shadow.reconcile_invalid",
                "--upstream-claims-green requires --manifest and "
                "--upstream-test-manifest",
            )
        shadow_manifest, shadow_manifest_bytes = _load_operation_manifest(args.manifest)
        shadow_manifest_id = (
            "sha256:" + hashlib.sha256(shadow_manifest_bytes).hexdigest()
        )
        if shadow_manifest_id != attempt.get("manifest_identity"):
            raise ShadowError(
                "shadow.manifest_mismatch",
                "Shadow manifest must match the original finding attempt manifest",
            )
        upstream_manifest, upstream_manifest_bytes = _load_operation_manifest(
            args.upstream_test_manifest
        )
        branch = getattr(args, "branch", None)
        if branch is not None and branch != finding.get("branch"):
            raise ShadowError(
                "shadow.reconcile_invalid",
                "Cannot dismiss or contest a finding using evidence from a different "
                "branch",
            )
        pr_plan = None if branch else finding.get("pr_plan_identity")
        if branch is None and pr_plan is None:
            branch = str(finding["branch"])
        shadow_mapping = dict(attempt.get("path_mapping") or {})
        with tempfile.TemporaryDirectory(prefix="litai-shadow-reject-") as temporary:
            scratch = Path(temporary).resolve()
            target = _resolve_target_from_shadow(
                shadow_state,
                branch=branch,
                pr_plan=pr_plan,
                scratch=scratch,
            )
            repo = Path(target["repository"])
            commit = str(target["head_commit"])
            if branch is not None:
                anchor = (
                    str(finding["head_commit"])
                    if finding.get("target_kind") == "branch"
                    else str(finding["base_commit"])
                )
                ancestry = sh._bounded_git(
                    repo,
                    "merge-base",
                    "--is-ancestor",
                    anchor,
                    commit,
                    timeout=10,
                    stdout_limit=4096,
                    failure_code="shadow.reconcile_invalid",
                    failure_message="Ancestry verification failed",
                )
                if ancestry.returncode != 0:
                    raise ShadowError(
                        "shadow.reconcile_invalid",
                        "Compared commit does not descend from the finding commit",
                    )
            upstream_source = scratch / "claimed-green-upstream"
            up_entries, inventory = _materialize_commit_tree(
                repo, commit, upstream_source
            )
            shadow_source = scratch / "claimed-green-shadow"
            sh_entries, _ = _materialize_commit_tree(
                repo, commit, shadow_source, path_mapping=shadow_mapping
            )

            up_planned, up_gaps = _plan_operations_for_commit(
                repo,
                commit,
                upstream_manifest,
                requested_isolation=requested_isolation,
                default_timeout=_DEFAULT_TIMEOUT_SECONDS,
                apply_path_mapping=False,
            )
            up_results = [
                _evaluate_operation_on_tree(
                    upstream_source,
                    up_entries,
                    op,
                    replays=1,
                    base_tree=None,
                    check_source_immutability=True,
                )
                for op in up_planned
            ]
            sh_planned, sh_gaps = _plan_operations_for_commit(
                repo,
                commit,
                shadow_manifest,
                requested_isolation=requested_isolation,
                default_timeout=_DEFAULT_TIMEOUT_SECONDS,
            )
            sh_results = [
                _evaluate_operation_on_tree(
                    shadow_source,
                    sh_entries,
                    op,
                    replays=1,
                    base_tree=None,
                    check_source_immutability=True,
                )
                for op in sh_planned
            ]

        upstream_valid_green = bool(
            up_results and not up_gaps and all(item["admitted"] for item in up_results)
        )
        shadow_reproducer = next(
            (
                item
                for item in sh_results
                if item["operation_id"] == finding["operation_id"]
            ),
            None,
        )
        shadow_resolved = bool(
            shadow_reproducer is not None
            and shadow_reproducer["admitted"]
            and not sh_gaps
            and all(item["admitted"] for item in sh_results)
        )
        if upstream_valid_green and shadow_resolved:
            green_claim_verdict = "verified_resolved"
            disposition = "superseded_by_upstream"
            finding_dismissed = True
        else:
            green_claim_verdict = "refused_incomplete_or_invalid"
            disposition = "rejected_contested_green"
            finding_dismissed = False
        comparison = {
            "compared_commit": commit,
            "inventory_identity": inventory,
            "upstream_manifest_identity": "sha256:"
            + hashlib.sha256(upstream_manifest_bytes).hexdigest(),
            "shadow_manifest_identity": shadow_manifest_id,
            "upstream_valid_green": upstream_valid_green,
            "shadow_resolved": shadow_resolved,
            "green_claim_verdict": green_claim_verdict,
            "upstream_results": up_results,
            "shadow_results": sh_results,
        }

    reconciliation_body: dict[str, object] = {
        "schema": "literate-ai/shadow-reconciliation@1",
        "disposition": disposition,
        "shadow_commit": shadow_state["shadow_commit"],
        "source_bundle_identity": shadow_state["source_bundle_identity"],
        "finding_identity": finding["finding_identity"],
        "repair_identity": repair_identity,
        "patch_identity": patch_identity,
        "branch": finding["branch"],
        "base_commit": finding["base_commit"],
        "head_commit": finding["head_commit"],
        "upstream_ref": upstream_ref,
        "upstream_link": upstream_link,
        "rationale": rationale,
        "requested_isolation": requested_isolation,
        "upstream_claims_green": claims_green,
        "green_claim_verdict": green_claim_verdict,
        "green_comparison": comparison,
        "duplicate_repair_suppressed": True,
        "finding_dismissed": finding_dismissed,
        "local_divergence": bool(getattr(args, "retain_shadow_divergence", False)),
    }
    record = _with_identity(reconciliation_body, "reconciliation_identity")
    _publish_record(
        shadow,
        "reconciliations",
        str(record["reconciliation_identity"]),
        "reconciliation.json",
        record,
    )
    return record


__all__ = [
    "apply_shadow_qualify",
    "apply_shadow_repair",
    "apply_shadow_repair_export",
    "plan_shadow_qualify",
    "plan_shadow_repair",
    "plan_shadow_repair_export",
    "read_lifecycle_summary",
    "reconcile_shadow_accept",
    "reconcile_shadow_reject",
]
