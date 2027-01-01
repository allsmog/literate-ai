"""GitHub release gate observation, PR merge, and release asset transport."""

from __future__ import annotations

import hashlib
import json
import re
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from packaging.version import InvalidVersion, Version

from literate_ai.adapters._github_cli import (
    GitHubCliError,
    parse_github_json,
    run_gh,
    run_gh_json,
)
from literate_ai.adapters.builders._process import run_bounded_process
from literate_ai.adapters.github_observation import (
    GitHubObservationError,
    run_identity,
    workflow_runs,
)
from literate_ai.adapters.release_ci_coverage import observe_ci_coverage
from literate_ai.contracts import canonical_identity
from literate_ai.evidence_ledger import EvidenceNode
from literate_ai.projects import ProjectConfigurationStore
from literate_ai.release_ci_coverage import CICoverageError
from literate_ai.release_policy import (
    _RELEASE_LINE,
    RELEASE_POLICY_FILE,
    ProjectReleaseError,
    ReleasePolicy,
)

_GITHUB_POLL_INTERVAL_SECONDS = 15


def _digest_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _github_run_matches(
    root: Path,
    repository: str,
    branch: str,
    revision: str,
    workflow: str = "CI",
    *,
    timeout_seconds: float = 60,
    execute: Callable[..., Any] | None = None,
) -> list[dict[str, object]]:
    runner = run_bounded_process if execute is None else execute
    try:
        return workflow_runs(
            root,
            repository,
            branch,
            revision,
            workflow,
            timeout_seconds=timeout_seconds,
            execute=runner,
        )
    except GitHubObservationError as exc:
        code = {
            "timeout": "release.gate_timeout",
            "invalid": "release.provider_response_invalid",
            "unavailable": "release.provider_unavailable",
        }[exc.code]
        raise ProjectReleaseError(code, str(exc)) from exc


def _github_run_identity(run: dict[str, object]) -> tuple[object, ...]:
    return run_identity(run)


def _strict_ci_coverage(policy: ReleasePolicy) -> bool:
    return (
        policy.qualification is not None
        and policy.qualification.ci_coverage is not None
    )


def _require_supported_ci_promotion(policy: ReleasePolicy, operation: str) -> None:
    if _strict_ci_coverage(policy):
        raise ProjectReleaseError(
            "release.ci_coverage_promotion_unsupported",
            "strict CI coverage currently supports qualification/check preparation, "
            f"not {operation}",
        )


def _strict_ci_source(
    root: Path,
    policy: ReleasePolicy,
    snapshot: dict[str, object],
    *,
    git_runner: Callable[..., Any],
    git_snapshot_fn: Callable[..., dict[str, object]],
    load_policy_fn: Callable[[Path], tuple[Path, ReleasePolicy]],
) -> str:
    """Bind committed policy semantics and the actual Git tree, without fetching.

    JSON whitespace/line-ending conversion is not a policy change. Duplicate keys,
    replacement refs, missing objects and hidden policy changes are not accepted.
    """

    def git(*arguments: str) -> str:
        return git_runner(
            root,
            "--no-optional-locks",
            "--no-replace-objects",
            "--no-lazy-fetch",
            *arguments,
        ).stdout

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate policy field")
            result[key] = value
        return result

    try:
        git_snapshot_fn(root, read_only=True)
        if (
            Path(git("rev-parse", "--show-toplevel").strip()).resolve()
            != root.resolve()
            or git("rev-parse", "HEAD^{commit}").strip() != snapshot["head"]
            or git("symbolic-ref", "--short", "HEAD").strip() != snapshot["branch"]
            or git("status", "--porcelain=v1", "--untracked-files=all").strip()
            or not snapshot["clean"]
        ):
            raise ValueError("source/branch/clean state changed")
        tree = git("rev-parse", f"{snapshot['head']}^{{tree}}").strip()
        paths = [root / RELEASE_POLICY_FILE]
        configuration = ProjectConfigurationStore.discover(root)
        if configuration is not None:
            if configuration.root.resolve() != root.resolve():
                raise ValueError("repository policy belongs to another root")
            paths.append(configuration.manifest_path)
        for path in paths:
            relative = path.relative_to(root).as_posix()
            entry = git("ls-tree", "-z", str(snapshot["head"]), "--", relative)
            if (
                path.is_symlink()
                or path.resolve() != root.resolve() / relative
                or not entry.endswith("\0")
                or entry.count("\0") != 1
                or entry.split(" ", 2)[:2]
                not in (["100644", "blob"], ["100755", "blob"])
            ):
                raise ValueError("policy must be a committed regular file")
            committed = json.loads(
                git("show", f"{snapshot['head']}:{relative}"),
                object_pairs_hook=unique_object,
            )
            current = json.loads(
                path.read_text(encoding="utf-8"), object_pairs_hook=unique_object
            )
            if canonical_identity(committed) != canonical_identity(current):
                raise ValueError("working policy differs from its committed source")
        if load_policy_fn(root)[1].identity != policy.identity:
            raise ValueError("effective release policy changed")
        return tree
    except (OSError, ValueError) as exc:
        raise ProjectReleaseError(
            "release.ci_coverage_source_stale",
            "strict CI source/policy cannot be bound to this clean commit",
        ) from exc


def _observe_release_ci_coverage(
    root: Path,
    policy: ReleasePolicy,
    snapshot: dict[str, object],
    *,
    platforms: tuple[str, ...],
    deadline: float,
    expected_run: dict[str, object] | None = None,
    execute: Callable[..., Any] | None = None,
    repository_policy_fn: Callable[[Path], object | None],
    strict_ci_source_fn: Callable[[Path, ReleasePolicy, dict[str, object]], str],
) -> dict[str, Any]:
    runner = run_bounded_process if execute is None else execute
    qualification = policy.qualification
    assert qualification is not None and qualification.ci_coverage is not None
    if policy.provider_kind != "github" or not policy.provider_repository:
        raise ProjectReleaseError(
            "release.target_unconfigured",
            "strict CI coverage requires the configured GitHub provider",
        )
    tree = strict_ci_source_fn(root, policy, snapshot)
    workflow = getattr(repository_policy_fn(root), "release_ci_workflow", "CI")
    required = {
        (platform, action.name)
        for platform in platforms
        for action in qualification.actions
    }
    try:
        proof = observe_ci_coverage(
            root,
            repository=policy.provider_repository,
            branch=str(snapshot["branch"]),
            revision=str(snapshot["head"]),
            tree=tree,
            policy_identity=policy.identity,
            workflow=workflow,
            qualification=qualification,
            required_cells=required,
            deadline=deadline,
            expected_run=expected_run,
            execute=runner,
        )
    except (GitHubObservationError, CICoverageError) as exc:
        raise ProjectReleaseError(f"release.ci_coverage_{exc.code}", str(exc)) from exc
    if (
        strict_ci_source_fn(root, policy, snapshot) != tree
        or getattr(repository_policy_fn(root), "release_ci_workflow", "CI") != workflow
    ):
        raise ProjectReleaseError(
            "release.ci_coverage_source_stale",
            "source or workflow policy changed during coverage observation",
        )
    return proof


def _optional_github_success(runs: list[dict[str, object]]) -> dict[str, object] | None:
    """Optional CI cannot hide an unresolved failure behind a pending retry."""
    for run in runs:
        if run["status"] == "completed":
            if run["conclusion"] == "success":
                return run
            if run["conclusion"] not in {"neutral", "skipped"}:
                raise ProjectReleaseError(
                    "release.rc_ci_failed", "an unresolved exact-head GitHub run failed"
                )
        if run["attempt"] > 1:
            raise ProjectReleaseError(
                "release.rc_ci_unavailable",
                "an unfinished or non-successful retry cannot establish "
                "its prior outcome",
            )
    return None


def _run_release_gate_via_github(
    root: Path,
    policy: ReleasePolicy,
    snapshot: dict[str, object],
    *,
    evidence_node: EvidenceNode | None = None,
    ci_platforms: tuple[str, ...] | None = None,
    execute: Callable[..., Any] | None = None,
    run_gh_fn: Callable[..., Any] | None = None,
    poll_interval_seconds: float = _GITHUB_POLL_INTERVAL_SECONDS,
    repository_policy_fn: Callable[[Path], object | None],
    strict_ci_source_fn: Callable[[Path, ReleasePolicy, dict[str, object]], str],
    observe_ci_coverage_fn: Callable[..., dict[str, Any]] | None = None,
) -> tuple[dict[str, object], dict[str, object]]:
    gh_runner = run_gh if run_gh_fn is None else run_gh_fn
    if policy.provider_kind != "github" or not policy.provider_repository:
        raise ProjectReleaseError(
            "release.target_unconfigured",
            "the github target requires release_policy.provider.kind == "
            '"github" with a configured repository',
        )
    revision = str(snapshot["head"])
    branch = str(snapshot["branch"])
    workflow = getattr(repository_policy_fn(root), "release_ci_workflow", "CI")
    deadline = time.monotonic() + policy.gate_timeout_seconds
    run: dict[str, object] | None = None
    observed: dict[str, object] | None = None
    observed_numbers: dict[object, tuple[object, object]] = {}
    while True:
        matches = _github_run_matches(
            root,
            policy.provider_repository,
            branch,
            revision,
            workflow,
            timeout_seconds=max(0, deadline - time.monotonic()),
            execute=execute,
        )
        selected = matches[0] if matches else None
        for current in matches:
            immutable = (current["workflowDatabaseId"], current["number"])
            if (
                observed_numbers.setdefault(current["databaseId"], immutable)
                != immutable
            ):
                raise ProjectReleaseError(
                    "release.provider_response_invalid",
                    "GitHub changed the workflow or number of an observed run",
                )
        if len(observed_numbers) > 50:
            raise ProjectReleaseError(
                "release.provider_response_invalid",
                "GitHub observation history exceeds the exact-head run bound",
            )
        if observed is not None and (
            selected is None
            or selected["workflowDatabaseId"] != observed["workflowDatabaseId"]
            or (selected["number"], selected["attempt"])
            < (observed["number"], observed["attempt"])
            or (
                selected["number"] == observed["number"]
                and selected["databaseId"] != observed["databaseId"]
            )
        ):
            raise ProjectReleaseError(
                "release.provider_response_invalid",
                "GitHub observation lost or regressed the selected run",
            )
        if selected is not None:
            observed = selected
        if selected is not None and selected["status"] == "completed":
            run = selected
            break
        if time.monotonic() >= deadline:
            raise ProjectReleaseError(
                "release.gate_timeout",
                f"no completed GitHub Actions run for {revision} within "
                f"{policy.gate_timeout_seconds} seconds",
            )
        time.sleep(max(0, min(poll_interval_seconds, deadline - time.monotonic())))
    conclusion = run.get("conclusion")
    target: dict[str, object] = {
        "kind": "github",
        "run_id": run.get("databaseId"),
        "run_url": run.get("url"),
        "conclusion": conclusion,
        "repository": policy.provider_repository,
        "workflow_id": run["workflowDatabaseId"],
        "run_number": run["number"],
        "attempt": run["attempt"],
        "revision": revision,
        "branch": branch,
        "policy_identity": policy.identity,
    }
    if conclusion != "success":
        if evidence_node is not None:
            run_id = run.get("databaseId")
            try:
                if run_id is None:
                    raise ValueError("GitHub run omitted databaseId")
                failed_jobs = gh_runner(
                    ("run", "view", str(run_id), "--log-failed"),
                    cwd=root,
                    timeout_seconds=max(1, int(deadline - time.monotonic())),
                    stdout_limit_bytes=4 * 1024 * 1024,
                    stderr_limit_bytes=64 * 1024,
                    error_prefix="release_failed_jobs",
                    check=False,
                )
                if failed_jobs.returncode:
                    stderr_text = failed_jobs.stderr.decode("utf-8", errors="replace")
                    stdout_text = failed_jobs.stdout.decode("utf-8", errors="replace")
                    raise RuntimeError(
                        (stderr_text or stdout_text).strip()
                        or f"gh exited with status {failed_jobs.returncode}"
                    )
                output = failed_jobs.stdout.decode("utf-8", errors="replace")
                limit = 256 * 1024
                if len(output.encode("utf-8")) > 2 * limit:
                    encoded = output.encode("utf-8")
                    output = (
                        encoded[:limit].decode("utf-8", errors="replace")
                        + "\n...[failed-job log elided]...\n"
                        + encoded[-limit:].decode("utf-8", errors="replace")
                    )
                evidence_node.attach_text(
                    "failed-jobs.log",
                    output,
                    role="failed-jobs",
                    media_type="text/plain",
                )
            except Exception as exc:
                evidence_node.add_pins(
                    failed_jobs_log_unavailable=type(exc).__name__ + ": " + str(exc)
                )
        raise ProjectReleaseError(
            "release.gate_failed",
            f"GitHub Actions run {run.get('url')} concluded {conclusion!r}",
        )
    gate = {
        "argv": list(policy.gate_argv),
        "exit_status": 0,
        "stdout_digest": _digest_text(json.dumps(run, sort_keys=True)),
        "stderr_digest": _digest_text(""),
    }
    if _strict_ci_coverage(policy):
        qualification = policy.qualification
        assert qualification is not None
        platforms = qualification.platforms if ci_platforms is None else ci_platforms
        if qualification.ci_mandatory:
            platforms = tuple(dict.fromkeys((*platforms, *qualification.ci_platforms)))
        if observe_ci_coverage_fn is not None:
            coverage = observe_ci_coverage_fn(
                root,
                policy,
                snapshot,
                platforms=platforms,
                deadline=deadline,
                expected_run=run,
            )
        else:
            coverage = _observe_release_ci_coverage(
                root,
                policy,
                snapshot,
                platforms=platforms,
                deadline=deadline,
                expected_run=run,
                execute=execute,
                repository_policy_fn=repository_policy_fn,
                strict_ci_source_fn=strict_ci_source_fn,
            )
        target["ci"] = {"coverage": coverage}
    return gate, target


def _close_release_ci_coverage(
    root: Path,
    policy: ReleasePolicy,
    snapshot: dict[str, object],
    target: dict[str, Any],
    *,
    strict_ci_source_fn: Callable[[Path, ReleasePolicy, dict[str, object]], str],
    observe_ci_coverage_fn: Callable[..., dict[str, Any]],
) -> None:
    if not _strict_ci_coverage(policy):
        return
    qualification = policy.qualification
    assert qualification is not None
    strict_ci_source_fn(root, policy, snapshot)
    ci = target.get("ci")
    if ci is None:
        if qualification.ci_mandatory or any(
            cell.get("tier") == "ci" for cell in target.get("coverage", [])
        ):
            raise ProjectReleaseError(
                "release.ci_coverage_incomplete", "strict CI proof is required"
            )
        return
    if not isinstance(ci, dict) or not isinstance(ci.get("coverage"), dict):
        raise ProjectReleaseError(
            "release.ci_coverage_incomplete", "strict CI proof is missing"
        )
    platforms = (
        qualification.platforms
        if target.get("kind") == "github"
        else tuple(
            dict.fromkeys(
                cell["platform"]
                for cell in target.get("coverage", [])
                if cell["tier"] == "ci"
            )
        )
    )
    if qualification.ci_mandatory:
        platforms = tuple(dict.fromkeys((*platforms, *qualification.ci_platforms)))
    current = observe_ci_coverage_fn(
        root,
        policy,
        snapshot,
        platforms=platforms,
        deadline=time.monotonic() + min(300, policy.gate_timeout_seconds),
    )
    if current["identity"] != ci["coverage"].get("identity"):
        raise ProjectReleaseError(
            "release.ci_coverage_stale",
            "CI proof changed before recording qualification",
        )


def merge_release_pull_request(
    project: Path,
    *,
    number: int,
    actor: str | None,
    authorize_external_write: bool,
    qualification: Path | None = None,
    load_policy_fn: Callable[[Path], tuple[Path, ReleasePolicy]],
    require_semver_fn: Callable[[ReleasePolicy], None],
    authorize_fn: Callable[..., dict[str, str | None]],
    left_tier_qualification_fn: Callable[..., dict[str, Any] | None],
    repository_policy_fn: Callable[[Path], object | None],
    run_gh_fn: Callable[..., Any] | None = None,
    run_gh_json_fn: Callable[..., Any] | None = None,
) -> dict[str, object]:
    gh_runner = run_gh if run_gh_fn is None else run_gh_fn
    gh_json_runner = run_gh_json if run_gh_json_fn is None else run_gh_json_fn
    if not authorize_external_write:
        raise ProjectReleaseError(
            "release.external_authorization_required",
            "release-line PR merge requires --authorize-external-write",
        )
    root, policy = load_policy_fn(project)
    _require_supported_ci_promotion(policy, "release-line merge")
    require_semver_fn(policy)
    if policy.provider_kind != "github" or not policy.provider_repository:
        raise ProjectReleaseError(
            "release.target_unconfigured", "release-line PR merge requires GitHub"
        )
    authorization = authorize_fn(
        root, policy, actor=actor, operation="release-line pull request merge"
    )
    try:
        metadata = gh_json_runner(
            (
                "pr",
                "view",
                str(number),
                "--repo",
                policy.provider_repository,
                "--json",
                "number,state,isDraft,baseRefName,headRefOid,body,statusCheckRollup",
            ),
            cwd=root,
            timeout_seconds=60,
            error_prefix="release_pr_view",
        )
    except GitHubCliError as exc:
        raise ProjectReleaseError(
            "release.provider_unavailable",
            "cannot inspect immutable GitHub PR metadata",
        ) from exc
    if not isinstance(metadata, dict):
        raise ProjectReleaseError(
            "release.provider_unavailable",
            "cannot inspect immutable GitHub PR metadata",
        )
    base = metadata.get("baseRefName")
    if not isinstance(base, str) or not _RELEASE_LINE.fullmatch(base):
        raise ProjectReleaseError(
            "release.pr_base_invalid",
            "release merge command only accepts release-line PRs",
        )
    body = metadata.get("body")
    trailer = f"Release-Line: {base}"
    if not isinstance(body, str) or trailer not in body.splitlines():
        raise ProjectReleaseError(
            "release.pr_trailer_invalid",
            f"PR body must contain exact trailer {trailer!r}",
        )
    checks = metadata.get("statusCheckRollup")
    if metadata.get("state") != "OPEN" or metadata.get("isDraft") is not False:
        raise ProjectReleaseError(
            "release.pr_not_mergeable", "PR must be open and non-draft"
        )
    head = metadata.get("headRefOid")
    if not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40,64}", head):
        raise ProjectReleaseError(
            "release.provider_response_invalid", "PR head is invalid"
        )
    left_tiers = left_tier_qualification_fn(root, policy, qualification, revision=head)
    if not isinstance(checks, list) or any(
        not isinstance(check, dict) for check in checks
    ):
        raise ProjectReleaseError(
            "release.provider_response_invalid", "PR checks are invalid"
        )
    if left_tiers is not None:
        # CI is optional here, but a check that completed and failed is still
        # evidence against this head; only pending or absent checks are waived.
        if any(
            check.get("conclusion") not in {None, "", "SUCCESS", "NEUTRAL", "SKIPPED"}
            for check in checks
        ):
            raise ProjectReleaseError(
                "release.pr_checks_not_green", "a release-line PR check failed"
            )
    elif not checks or any(
        check.get("conclusion") not in {"SUCCESS", "NEUTRAL", "SKIPPED"}
        for check in checks
    ):
        raise ProjectReleaseError(
            "release.pr_checks_not_green", "all release-line PR checks must be green"
        )
    method = getattr(
        getattr(repository_policy_fn(root), "merge_method", None), "value", "merge"
    )
    try:
        merged = gh_runner(
            (
                "pr",
                "merge",
                str(number),
                "--repo",
                policy.provider_repository,
                f"--{method}",
                "--match-head-commit",
                head,
            ),
            cwd=root,
            timeout_seconds=120,
            error_prefix="release_pr_merge",
            check=False,
        )
    except GitHubCliError as exc:
        raise ProjectReleaseError(
            "release.pr_merge_failed", "GitHub rejected the guarded release-line merge"
        ) from exc
    if merged.returncode:
        raise ProjectReleaseError(
            "release.pr_merge_failed", "GitHub rejected the guarded release-line merge"
        )
    return {
        "schema": "literate-ai/release-line-merge-receipt@1",
        "pull_request": number,
        "base": base,
        "head_revision": head,
        "merge_method": method,
        **(
            {"qualification_identity": left_tiers["identity"]}
            if left_tiers is not None
            else {}
        ),
        "authorization": authorization,
    }


def _upload_wheel_asset(
    root: Path,
    repository: str,
    tag: str,
    wheel: Path,
    *,
    run_gh_fn: Callable[..., Any] | None = None,
) -> None:
    """Upload a wheel as a GitHub Release asset, idempotently.

    ``--clobber`` makes a re-run or resumed publish overwrite an identical
    already-attached asset instead of failing ``release.wheel_upload_failed``
    after the wheel is already present (RELEASE-018-IDEMPOTENT).
    """

    gh_runner = run_gh if run_gh_fn is None else run_gh_fn
    try:
        gh_runner(
            (
                "release",
                "upload",
                tag,
                str(wheel),
                "--repo",
                repository,
                "--clobber",
            ),
            cwd=root,
            timeout_seconds=120,
            error_prefix="release_asset_upload",
        )
    except GitHubCliError as exc:
        raise ProjectReleaseError(
            "release.wheel_upload_failed",
            f"GitHub Release asset upload failed: {exc}",
        ) from exc


def _github_release_evidence(
    root: Path,
    repository: str,
    tag: str,
    *,
    run_gh_fn: Callable[..., Any] | None = None,
) -> dict[str, object] | None:
    """Observe the externally meaningful GitHub release, not only its URL."""

    gh_runner = run_gh if run_gh_fn is None else run_gh_fn
    try:
        completed = gh_runner(
            (
                "release",
                "view",
                tag,
                "--repo",
                repository,
                "--json",
                "url,isDraft,isPrerelease,body,assets",
            ),
            cwd=root,
            timeout_seconds=120,
            error_prefix="release_view",
            check=False,
        )
    except GitHubCliError as exc:
        if exc.code == "invalid":
            raise ProjectReleaseError(
                "release.provider_response_invalid",
                "GitHub release response exceeded bounded size limit",
            ) from exc
        raise ProjectReleaseError(
            "release.provider_unavailable",
            "GitHub publication requires an authenticated gh command",
        ) from exc
    if completed.returncode != 0:
        return None
    try:
        payload = parse_github_json(completed.stdout)
    except GitHubCliError as exc:
        raise ProjectReleaseError(
            "release.provider_response_invalid",
            "GitHub release response is not valid JSON",
        ) from exc
    if not isinstance(payload, dict):
        raise ProjectReleaseError(
            "release.provider_response_invalid",
            "GitHub release response must be an object",
        )
    url = payload.get("url")
    body = payload.get("body")
    draft = payload.get("isDraft")
    prerelease = payload.get("isPrerelease")
    assets = payload.get("assets")
    if (
        not isinstance(url, str)
        or not url.strip()
        or not isinstance(body, str)
        or not isinstance(draft, bool)
        or not isinstance(prerelease, bool)
        or not isinstance(assets, list)
    ):
        raise ProjectReleaseError(
            "release.provider_response_invalid",
            "GitHub release response omits URL, state, notes, or assets",
        )
    observed_assets: list[dict[str, object]] = []
    for index, asset in enumerate(assets):
        if not isinstance(asset, dict):
            raise ProjectReleaseError(
                "release.provider_response_invalid",
                f"GitHub release asset {index} must be an object",
            )
        name = asset.get("name")
        size = asset.get("size")
        state = asset.get("state", "uploaded")
        digest = asset.get("digest")
        if (
            not isinstance(name, str)
            or not name
            or not isinstance(size, int)
            or isinstance(size, bool)
            or size < 0
            or not isinstance(state, str)
            or (digest is not None and not isinstance(digest, str))
        ):
            raise ProjectReleaseError(
                "release.provider_response_invalid",
                f"GitHub release asset {index} has invalid name, size, state, "
                "or digest",
            )
        observed_assets.append(
            {
                "name": name,
                "size": size,
                "state": state,
                **({"digest": digest} if digest is not None else {}),
            }
        )
    return {
        "url": url.strip(),
        "draft": draft,
        "prerelease": prerelease,
        "notes_present": bool(body.strip()),
        "assets": observed_assets,
    }


def _github_release_url(
    root: Path,
    repository: str,
    tag: str,
    *,
    evidence_fn: Callable[[Path, str, str], dict[str, object] | None] | None = None,
    run_gh_fn: Callable[..., Any] | None = None,
) -> str | None:
    if evidence_fn is not None:
        evidence = evidence_fn(root, repository, tag)
    else:
        evidence = _github_release_evidence(root, repository, tag, run_gh_fn=run_gh_fn)
    return None if evidence is None else str(evidence["url"])


def _expected_wheel_prefix(root: Path, version: str) -> str | None:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file() or pyproject.is_symlink():
        return None
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ProjectReleaseError(
            "release.package_metadata_invalid",
            "pyproject.toml cannot be read while deriving the required wheel asset",
        ) from exc
    project = data.get("project")
    name = project.get("name") if isinstance(project, dict) else None
    if not isinstance(name, str) or not name.strip():
        return None
    distribution = re.sub(r"[-_.]+", "_", name.strip())
    try:
        normalized_version = str(Version(version))
    except InvalidVersion as exc:
        raise ProjectReleaseError(
            "release.package_metadata_invalid",
            f"release version {version!r} has no PEP 440 form for the required "
            "wheel asset",
        ) from exc
    return f"{distribution}-{normalized_version}-"


def _require_published_github_release(
    root: Path,
    repository: str,
    tag: str,
    *,
    version: str,
    require_wheel: bool,
    prerelease: bool,
    evidence_fn: Callable[[Path, str, str], dict[str, object] | None] | None = None,
    run_gh_fn: Callable[..., Any] | None = None,
) -> dict[str, object]:
    if evidence_fn is not None:
        evidence = evidence_fn(root, repository, tag)
    else:
        evidence = _github_release_evidence(root, repository, tag, run_gh_fn=run_gh_fn)
    if evidence is None:
        raise ProjectReleaseError(
            "release.published_provider_missing",
            f"GitHub release for {tag} is missing; Git publication may be complete",
        )
    if evidence["draft"] or evidence["prerelease"] != prerelease:
        raise ProjectReleaseError(
            "release.published_provider_unstable",
            f"GitHub release for {tag} is unpublished or has "
            "a mismatched prerelease status",
        )
    if not evidence["notes_present"]:
        raise ProjectReleaseError(
            "release.published_notes_missing",
            f"GitHub release for {tag} has no release notes",
        )
    wheel_prefix = _expected_wheel_prefix(root, version) if require_wheel else None
    if wheel_prefix is not None:
        assets = evidence["assets"]
        assert isinstance(assets, list)
        wheel_assets = [
            asset
            for asset in assets
            if isinstance(asset, dict)
            and str(asset.get("name", "")).startswith(wheel_prefix)
            and str(asset.get("name", "")).endswith(".whl")
            and asset.get("state") == "uploaded"
            and isinstance(asset.get("size"), int)
            and int(asset["size"]) > 0
        ]
        if not wheel_assets:
            raise ProjectReleaseError(
                "release.published_asset_missing",
                f"GitHub release for {tag} lacks a nonempty uploaded "
                f"{wheel_prefix}*.whl asset",
            )
    return evidence


__all__ = [
    "_GITHUB_POLL_INTERVAL_SECONDS",
    "_close_release_ci_coverage",
    "_expected_wheel_prefix",
    "_github_release_evidence",
    "_github_release_url",
    "_github_run_identity",
    "_github_run_matches",
    "_observe_release_ci_coverage",
    "_optional_github_success",
    "_require_published_github_release",
    "_require_supported_ci_promotion",
    "_run_release_gate_via_github",
    "_strict_ci_coverage",
    "_strict_ci_source",
    "_upload_wheel_asset",
    "merge_release_pull_request",
]
