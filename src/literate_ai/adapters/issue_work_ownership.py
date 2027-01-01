"""Provider-bounded GitHub assignee issue work ownership adapter (ADR 0064)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from literate_ai.adapters.builders._errors import BuildError
from literate_ai.adapters.builders._process import run_bounded_process
from literate_ai.adapters.project_tracker import (
    ProjectTrackerError,
    inspect_project_tracker,
)
from literate_ai.application.issue_work_ownership import (
    ISSUE_WORK_ACTIONS,
    ISSUE_WORK_OWNERSHIP_SCHEMA,
    GitHubIssueComment,
    GitHubIssueSnapshot,
    GitHubRepositoryRef,
    IssueWorkDomainError,
    evaluate_issue_ownership,
    extract_collaboration_records,
    parse_github_authenticated_login,
    parse_github_issue,
    parse_github_issue_comment,
    parse_github_issue_comments,
    parse_github_repository_selector,
    render_collaboration_accept,
    render_collaboration_invite,
    validate_github_login,
    validate_issue_number,
)
from literate_ai.contracts.identity import canonical_identity

_GITHUB_API_TIMEOUT_SECONDS = 30
_MAX_STDOUT_BYTES = 1024 * 1024
_MAX_STDERR_BYTES = 64 * 1024
_MAX_COMMENT_PAGES = 10
_COMMENTS_PER_PAGE = 100

ApiCommandRunner = Callable[
    [tuple[str, ...], Path, int, bytes | None], subprocess.CompletedProcess[str]
]


class IssueWorkOwnershipError(RuntimeError):
    """Fail-closed error for GitHub issue work ownership operations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def _github_environment() -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GCM_INTERACTIVE"] = "Never"
    environment["GH_PROMPT_DISABLED"] = "1"
    return environment


def _run_github_api(
    command: tuple[str, ...],
    root: Path,
    timeout: int,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[str]:
    env = _github_environment()
    if os.name == "nt" and command:
        resolved = shutil.which(command[0], path=env.get("PATH"))
        if resolved:
            command = (resolved, *command[1:])
    try:
        completed = run_bounded_process(
            command,
            cwd=root,
            environment=env,
            timeout_seconds=timeout,
            stdout_limit_bytes=_MAX_STDOUT_BYTES,
            stderr_limit_bytes=_MAX_STDERR_BYTES,
            error_prefix="issue_work_github_api",
            input_bytes=input_bytes,
            terminate_descendants=True,
            trace=False,
        )
    except BuildError as exc:
        if exc.code.endswith("_timeout"):
            raise IssueWorkOwnershipError(
                "project.issue_work_timeout",
                "GitHub API request timed out before completion",
            ) from exc
        if exc.code.endswith("_output_limit"):
            raise IssueWorkOwnershipError(
                "project.issue_work_response_invalid",
                "GitHub API response exceeded bounded size limit",
            ) from exc
        raise IssueWorkOwnershipError(
            "project.issue_work_unavailable",
            "GitHub API request could not complete safely",
        ) from exc
    except OSError as exc:
        raise IssueWorkOwnershipError(
            "project.issue_work_unavailable",
            "GitHub issue work ownership requires an authenticated gh CLI",
        ) from exc
    stdout = completed.stdout.decode("utf-8", errors="strict")
    stderr = completed.stderr.decode("utf-8", errors="replace")
    return subprocess.CompletedProcess(command, completed.returncode, stdout, stderr)


def _parse_json_strict(raw: str, *, context: str) -> object:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate provider field")
            result[key] = value
        return result

    try:
        return json.loads(raw, object_pairs_hook=unique_object)
    except ValueError as exc:
        raise IssueWorkOwnershipError(
            "project.issue_work_response_invalid",
            f"GitHub {context} did not return unambiguous JSON",
        ) from exc


def _call_github_json(
    runner: ApiCommandRunner,
    root: Path,
    *,
    host: str,
    method: str,
    endpoint: str,
    body: Mapping[str, Any] | None = None,
    context: str,
    failure_code: str,
) -> object:
    argv: list[str] = [
        "gh",
        "api",
        "--hostname",
        host,
        "--method",
        method,
        endpoint,
    ]
    input_bytes: bytes | None = None
    if body is not None:
        argv.extend(("--input", "-"))
        input_bytes = json.dumps(body, sort_keys=True).encode("utf-8")
    try:
        completed = runner(tuple(argv), root, _GITHUB_API_TIMEOUT_SECONDS, input_bytes)
    except IssueWorkOwnershipError:
        raise
    except UnicodeDecodeError as exc:
        raise IssueWorkOwnershipError(
            "project.issue_work_response_invalid",
            f"GitHub {context} returned non-UTF-8 output",
        ) from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise IssueWorkOwnershipError(
            "project.issue_work_unavailable",
            f"GitHub {context} could not complete",
        ) from exc
    if completed.returncode != 0:
        # Never forward raw stderr in case provider diagnostics contain tokens.
        raise IssueWorkOwnershipError(
            failure_code,
            f"GitHub {context} failed with exit status {completed.returncode}",
        )
    return _parse_json_strict(completed.stdout, context=context)


def resolve_github_repository(
    inspect: Mapping[str, Any],
) -> GitHubRepositoryRef:
    """Resolve and validate the GitHub host/owner/repo from tracker inspection."""

    forge = inspect.get("forge")
    cli = inspect.get("cli")
    if forge != "github" or cli != "gh":
        raise IssueWorkOwnershipError(
            "project.issue_work_forge_unsupported",
            f"GitHub issue work ownership is unsupported for forge {forge!r}; "
            "no local simulation is permitted",
        )
    selector: str | None = None
    for field in ("issue_status", "issue_list", "review_status"):
        argv = inspect.get(field)
        if isinstance(argv, list) and len(argv) >= 2 and argv[-2] == "--repo":
            candidate = argv[-1]
            if isinstance(candidate, str) and candidate:
                selector = candidate
                break
    try:
        return parse_github_repository_selector(selector)
    except IssueWorkDomainError as exc:
        raise IssueWorkOwnershipError(exc.code, exc.message) from exc


def resolve_authenticated_github_account(
    root: Path,
    *,
    host: str,
    run_command: ApiCommandRunner | None = None,
) -> str:
    """Resolve the acting member from the authenticated GitHub account on `host`."""

    runner = run_command or _run_github_api
    payload = _call_github_json(
        runner,
        root,
        host=host,
        method="GET",
        endpoint="user",
        context="authenticated account lookup",
        failure_code="project.issue_work_identity_unavailable",
    )
    try:
        return parse_github_authenticated_login(payload)
    except IssueWorkDomainError as exc:
        raise IssueWorkOwnershipError(exc.code, exc.message) from exc


def _read_issue(
    runner: ApiCommandRunner,
    root: Path,
    repo: GitHubRepositoryRef,
    issue_number: int,
    *,
    failure_code: str = "project.issue_work_unavailable",
    context: str = "issue read",
) -> GitHubIssueSnapshot:
    payload = _call_github_json(
        runner,
        root,
        host=repo.host,
        method="GET",
        endpoint=f"repos/{repo.full_name}/issues/{issue_number}",
        context=context,
        failure_code=failure_code,
    )
    try:
        return parse_github_issue(
            payload, expected_number=issue_number, expected_host=repo.host
        )
    except IssueWorkDomainError as exc:
        raise IssueWorkOwnershipError(exc.code, exc.message) from exc


def _read_issue_comments(
    runner: ApiCommandRunner,
    root: Path,
    repo: GitHubRepositoryRef,
    issue_number: int,
) -> tuple[GitHubIssueComment, ...]:
    all_raw: list[Any] = []
    for page in range(1, _MAX_COMMENT_PAGES + 1):
        payload = _call_github_json(
            runner,
            root,
            host=repo.host,
            method="GET",
            endpoint=(
                f"repos/{repo.full_name}/issues/{issue_number}/comments"
                f"?per_page={_COMMENTS_PER_PAGE}&page={page}"
            ),
            context="issue comments read",
            failure_code="project.issue_work_comments_unavailable",
        )
        if not isinstance(payload, list):
            raise IssueWorkOwnershipError(
                "project.issue_work_response_invalid",
                "GitHub issue comments response must be a JSON array",
            )
        all_raw.extend(payload)
        if len(payload) < _COMMENTS_PER_PAGE:
            break
        if page == _MAX_COMMENT_PAGES:
            # One extra check to distinguish exact multiple of 100 from truncation.
            overflow = _call_github_json(
                runner,
                root,
                host=repo.host,
                method="GET",
                endpoint=(
                    f"repos/{repo.full_name}/issues/{issue_number}/comments"
                    f"?per_page=1&page={_MAX_COMMENT_PAGES * _COMMENTS_PER_PAGE + 1}"
                ),
                context="issue comments truncation check",
                failure_code="project.issue_work_comments_unavailable",
            )
            if not isinstance(overflow, list) or overflow:
                raise IssueWorkOwnershipError(
                    "project.issue_work_comments_truncated",
                    "GitHub issue comments exceed the bounded observation limit; "
                    "cannot verify multi-assignee collaboration safely",
                )
    try:
        return parse_github_issue_comments(all_raw, expected_host=repo.host)
    except IssueWorkDomainError as exc:
        raise IssueWorkOwnershipError(exc.code, exc.message) from exc


def _require_open_issue(issue: GitHubIssueSnapshot) -> None:
    if issue.state != "open":
        raise IssueWorkOwnershipError(
            "project.issue_work_issue_closed",
            f"GitHub issue #{issue.number} is {issue.state}; active issue work "
            "requires an open issue",
        )


def _require_external_write(authorize_external_write: bool, *, action: str) -> None:
    if not authorize_external_write:
        raise IssueWorkOwnershipError(
            "project.issue_work_external_authorization_required",
            f"peer-work issue-work --action {action} requires "
            "--authorize-external-write before mutating GitHub state",
        )


def _finalize_result(
    *,
    action: str,
    repo: GitHubRepositoryRef,
    authenticated_account: str,
    issue: GitHubIssueSnapshot,
    observed_assignees_before: tuple[str, ...],
    ownership_status: str,
    permitted_to_work: bool,
    mutated: bool,
    outcome: str,
    verified: bool,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": ISSUE_WORK_OWNERSHIP_SCHEMA,
        "forge": "github",
        "repository": repo.selector,
        "action": action,
        "outcome": outcome,
        "authenticated_account": authenticated_account,
        "issue": issue.to_dict(),
        "observed_assignees_before": list(observed_assignees_before),
        "assignees": list(issue.assignees),
        "ownership_status": ownership_status,
        "permitted_to_work": permitted_to_work,
        "mutated": mutated,
        "verified": verified,
    }
    if extra:
        payload.update(extra)
    payload["identity"] = canonical_identity(payload).uri
    return payload


def run_issue_work(
    path: Path,
    *,
    action: str,
    issue_number: int,
    collaborator: str | None = None,
    to_member: str | None = None,
    authorize_external_write: bool = False,
    run_command: ApiCommandRunner | None = None,
) -> dict[str, Any]:
    """Execute one bounded ADR 0064 GitHub issue work ownership operation."""

    if action not in ISSUE_WORK_ACTIONS:
        raise IssueWorkOwnershipError(
            "project.issue_work_action_invalid",
            "issue-work action must be check, verify, start, invite, accept, "
            "handoff, or relinquish",
        )
    try:
        validated_issue = validate_issue_number(issue_number)
    except IssueWorkDomainError as exc:
        raise IssueWorkOwnershipError(exc.code, exc.message) from exc

    if action == "invite":
        if collaborator is None:
            raise IssueWorkOwnershipError(
                "project.issue_work_collaborator_required",
                "issue-work invite requires --collaborator LOGIN",
            )
        try:
            collaborator = validate_github_login(collaborator, field="collaborator")
        except IssueWorkDomainError as exc:
            raise IssueWorkOwnershipError(exc.code, exc.message) from exc
    elif collaborator is not None:
        raise IssueWorkOwnershipError(
            "project.issue_work_option_unexpected",
            "--collaborator is accepted only with --action invite",
        )

    if action == "handoff":
        if to_member is None:
            raise IssueWorkOwnershipError(
                "project.issue_work_target_required",
                "issue-work handoff requires --to LOGIN",
            )
        try:
            to_member = validate_github_login(to_member, field="to")
        except IssueWorkDomainError as exc:
            raise IssueWorkOwnershipError(exc.code, exc.message) from exc
    elif to_member is not None:
        raise IssueWorkOwnershipError(
            "project.issue_work_option_unexpected",
            "--to is accepted only with --action handoff",
        )

    try:
        inspect = inspect_project_tracker(path)
    except ProjectTrackerError as exc:
        raise IssueWorkOwnershipError(exc.code, exc.message) from exc

    repo = resolve_github_repository(inspect)
    root = Path(str(inspect["git_root"]))
    runner = run_command or _run_github_api
    me = resolve_authenticated_github_account(root, host=repo.host, run_command=runner)
    me_cf = me.casefold()

    before = _read_issue(runner, root, repo, validated_issue)
    before_assignees = before.assignees
    before_cf = {login.casefold() for login in before_assignees}

    if action in {"check", "verify"}:
        _require_open_issue(before)
        comments = (
            _read_issue_comments(runner, root, repo, validated_issue)
            if len(before_assignees) > 1 and me_cf in before_cf
            else None
        )
        evaluation = evaluate_issue_ownership(before, me, comments=comments)
        if action == "verify" and not evaluation.permitted_to_work:
            if evaluation.status == "unassigned":
                raise IssueWorkOwnershipError(
                    "project.issue_work_unassigned",
                    f"GitHub issue #{validated_issue} is unassigned; claim it via "
                    "`litai project peer-work issue-work --action start` before work",
                )
            if evaluation.status == "occupied_by_other":
                owners = ", ".join(before_assignees)
                raise IssueWorkOwnershipError(
                    "project.issue_work_occupied",
                    f"GitHub issue #{validated_issue} is assigned to {owners}, "
                    f"not authenticated account {me}; stop issue work",
                )
            raise IssueWorkOwnershipError(
                "project.issue_work_conflict",
                evaluation.conflict_reason
                or f"GitHub issue #{validated_issue} has conflicting assignees; "
                "stop issue work",
            )
        extra: dict[str, Any] = {
            "collaboration_agreements": [
                item.to_dict() for item in evaluation.agreements
            ]
        }
        if evaluation.conflict_reason is not None:
            extra["conflict_reason"] = evaluation.conflict_reason
        return _finalize_result(
            action=action,
            repo=repo,
            authenticated_account=me,
            issue=before,
            observed_assignees_before=before_assignees,
            ownership_status=evaluation.status,
            permitted_to_work=evaluation.permitted_to_work,
            mutated=False,
            outcome="verified" if action == "verify" else "observed",
            verified=evaluation.permitted_to_work,
            extra=extra,
        )

    if action == "start":
        _require_open_issue(before)
        if len(before_assignees) == 1 and next(iter(before_cf)) == me_cf:
            return _finalize_result(
                action=action,
                repo=repo,
                authenticated_account=me,
                issue=before,
                observed_assignees_before=before_assignees,
                ownership_status="owned_by_current_member",
                permitted_to_work=True,
                mutated=False,
                outcome="resumed",
                verified=True,
            )
        if before_assignees and me_cf not in before_cf:
            owners = ", ".join(before_assignees)
            raise IssueWorkOwnershipError(
                "project.issue_work_occupied",
                f"GitHub issue #{validated_issue} is already assigned to {owners}; "
                "refusing claim without explicit handoff or collaboration agreement",
            )
        if len(before_assignees) > 1 and me_cf in before_cf:
            comments = _read_issue_comments(runner, root, repo, validated_issue)
            evaluation = evaluate_issue_ownership(before, me, comments=comments)
            if not evaluation.permitted_to_work:
                raise IssueWorkOwnershipError(
                    "project.issue_work_conflict",
                    evaluation.conflict_reason
                    or f"GitHub issue #{validated_issue} has unagreed multiple "
                    "assignees; stop implementation",
                )
            return _finalize_result(
                action=action,
                repo=repo,
                authenticated_account=me,
                issue=before,
                observed_assignees_before=before_assignees,
                ownership_status="collaborating",
                permitted_to_work=True,
                mutated=False,
                outcome="resumed_collaboration",
                verified=True,
                extra={
                    "collaboration_agreements": [
                        item.to_dict() for item in evaluation.agreements
                    ]
                },
            )
        # Unassigned open issue: requires explicit external-write authorization.
        _require_external_write(authorize_external_write, action="start")
        _call_github_json(
            runner,
            root,
            host=repo.host,
            method="POST",
            endpoint=f"repos/{repo.full_name}/issues/{validated_issue}/assignees",
            body={"assignees": [me]},
            context="issue assignee claim write",
            failure_code="project.issue_work_write_failed",
        )
        after = _read_issue(
            runner,
            root,
            repo,
            validated_issue,
            failure_code="project.issue_work_readback_failed",
            context="issue assignee claim readback",
        )
        _require_open_issue(after)
        after_cf = [login.casefold() for login in after.assignees]
        if after_cf != [me_cf]:
            observed = ", ".join(after.assignees) or "(none)"
            raise IssueWorkOwnershipError(
                "project.issue_work_conflict",
                f"conflicting assignee state on readback for issue #{validated_issue}: "
                f"expected sole assignee {me}, observed {observed}; "
                "stop implementation",
            )
        return _finalize_result(
            action=action,
            repo=repo,
            authenticated_account=me,
            issue=after,
            observed_assignees_before=before_assignees,
            ownership_status="owned_by_current_member",
            permitted_to_work=True,
            mutated=True,
            outcome="claimed",
            verified=True,
        )

    if action == "invite":
        assert collaborator is not None
        _require_open_issue(before)
        if collaborator.casefold() == me_cf:
            raise IssueWorkOwnershipError(
                "project.issue_work_collaborator_invalid",
                "cannot invite the authenticated owner as their own collaborator",
            )
        comments = (
            _read_issue_comments(runner, root, repo, validated_issue)
            if len(before_assignees) > 1
            else None
        )
        evaluation = evaluate_issue_ownership(before, me, comments=comments)
        if not evaluation.permitted_to_work:
            if evaluation.status == "conflict":
                raise IssueWorkOwnershipError(
                    "project.issue_work_conflict",
                    evaluation.conflict_reason
                    or "current assignees are in conflict; resolve before inviting",
                )
            raise IssueWorkOwnershipError(
                "project.issue_work_not_owner",
                f"authenticated account {me} does not currently own GitHub issue "
                f"#{validated_issue}",
            )
        if collaborator.casefold() in before_cf:
            raise IssueWorkOwnershipError(
                "project.issue_work_already_assigned",
                f"{collaborator} is already assigned to "
                f"GitHub issue #{validated_issue}",
            )
        _require_external_write(authorize_external_write, action="invite")
        comment_body = render_collaboration_invite(
            issue=validated_issue, inviter=me, collaborator=collaborator
        )
        created_raw = _call_github_json(
            runner,
            root,
            host=repo.host,
            method="POST",
            endpoint=f"repos/{repo.full_name}/issues/{validated_issue}/comments",
            body={"body": comment_body},
            context="collaboration invite comment write",
            failure_code="project.issue_work_write_failed",
        )
        try:
            created = parse_github_issue_comment(created_raw, expected_host=repo.host)
        except IssueWorkDomainError as exc:
            raise IssueWorkOwnershipError(exc.code, exc.message) from exc
        fresh_comments = _read_issue_comments(runner, root, repo, validated_issue)
        invites, _agreements = extract_collaboration_records(
            fresh_comments, issue=validated_issue
        )
        confirmed = next(
            (
                item
                for item in invites
                if item.comment_id == created.comment_id
                and item.inviter.casefold() == me_cf
                and item.collaborator.casefold() == collaborator.casefold()
            ),
            None,
        )
        if confirmed is None:
            raise IssueWorkOwnershipError(
                "project.issue_work_readback_failed",
                "collaboration invite comment could not be verified on readback",
            )
        return _finalize_result(
            action=action,
            repo=repo,
            authenticated_account=me,
            issue=before,
            observed_assignees_before=before_assignees,
            ownership_status=evaluation.status,
            permitted_to_work=True,
            mutated=True,
            outcome="invited",
            verified=True,
            extra={"invite": confirmed.to_dict()},
        )

    if action == "accept":
        _require_open_issue(before)
        if not before_assignees:
            raise IssueWorkOwnershipError(
                "project.issue_work_collaboration_not_invited",
                f"GitHub issue #{validated_issue} has no current owner "
                "to collaborate with",
            )
        if me_cf in before_cf:
            # Already assigned: verify whether collaboration is valid or conflicted.
            comments = _read_issue_comments(runner, root, repo, validated_issue)
            evaluation = evaluate_issue_ownership(before, me, comments=comments)
            if evaluation.status == "owned_by_current_member":
                raise IssueWorkOwnershipError(
                    "project.issue_work_already_assigned",
                    f"authenticated account {me} is already the sole owner of "
                    f"GitHub issue #{validated_issue}",
                )
            if evaluation.status == "collaborating":
                return _finalize_result(
                    action=action,
                    repo=repo,
                    authenticated_account=me,
                    issue=before,
                    observed_assignees_before=before_assignees,
                    ownership_status="collaborating",
                    permitted_to_work=True,
                    mutated=False,
                    outcome="already_collaborating",
                    verified=True,
                    extra={
                        "collaboration_agreements": [
                            item.to_dict() for item in evaluation.agreements
                        ]
                    },
                )
            raise IssueWorkOwnershipError(
                "project.issue_work_conflict",
                evaluation.conflict_reason
                or "multiple assignees exist without verified collaboration agreement",
            )
        comments = _read_issue_comments(runner, root, repo, validated_issue)
        invites, existing_agreements = extract_collaboration_records(
            comments, issue=validated_issue
        )
        # If multiple assignees already exist, they must form a valid collaboration.
        if len(before_assignees) > 1:
            existing_eval = evaluate_issue_ownership(
                before, before_assignees[0], comments=comments
            )
            if not existing_eval.permitted_to_work:
                raise IssueWorkOwnershipError(
                    "project.issue_work_conflict",
                    existing_eval.conflict_reason
                    or "existing assignees are in conflict; "
                    "cannot accept collaboration",
                )
        matching_invites = [
            item
            for item in invites
            if item.collaborator.casefold() == me_cf
            and item.inviter.casefold() in before_cf
        ]
        if not matching_invites:
            raise IssueWorkOwnershipError(
                "project.issue_work_collaboration_not_invited",
                f"no authenticated collaboration invite from a current assignee "
                f"found for {me} on GitHub issue #{validated_issue}",
            )
        selected_invite = matching_invites[-1]
        _require_external_write(authorize_external_write, action="accept")
        accept_body = render_collaboration_accept(
            issue=validated_issue,
            inviter=selected_invite.inviter,
            collaborator=me,
            invite_comment_id=selected_invite.comment_id,
        )
        _call_github_json(
            runner,
            root,
            host=repo.host,
            method="POST",
            endpoint=f"repos/{repo.full_name}/issues/{validated_issue}/comments",
            body={"body": accept_body},
            context="collaboration acceptance comment write",
            failure_code="project.issue_work_write_failed",
        )
        _call_github_json(
            runner,
            root,
            host=repo.host,
            method="POST",
            endpoint=f"repos/{repo.full_name}/issues/{validated_issue}/assignees",
            body={"assignees": [me]},
            context="collaboration assignee write",
            failure_code="project.issue_work_write_failed",
        )
        after = _read_issue(
            runner,
            root,
            repo,
            validated_issue,
            failure_code="project.issue_work_readback_failed",
            context="collaboration assignee readback",
        )
        _require_open_issue(after)
        expected_cf = before_cf | {me_cf}
        after_cf = {login.casefold() for login in after.assignees}
        if after_cf != expected_cf:
            raise IssueWorkOwnershipError(
                "project.issue_work_conflict",
                f"conflicting assignee state after collaboration acceptance on issue "
                f"#{validated_issue}; stop implementation",
            )
        fresh_comments = _read_issue_comments(runner, root, repo, validated_issue)
        evaluation = evaluate_issue_ownership(after, me, comments=fresh_comments)
        if not evaluation.permitted_to_work or evaluation.status != "collaborating":
            raise IssueWorkOwnershipError(
                "project.issue_work_conflict",
                evaluation.conflict_reason
                or "collaboration acceptance could not be verified on readback",
            )
        return _finalize_result(
            action=action,
            repo=repo,
            authenticated_account=me,
            issue=after,
            observed_assignees_before=before_assignees,
            ownership_status="collaborating",
            permitted_to_work=True,
            mutated=True,
            outcome="accepted_collaboration",
            verified=True,
            extra={
                "invite": selected_invite.to_dict(),
                "collaboration_agreements": [
                    item.to_dict() for item in evaluation.agreements
                ],
                "prior_agreements_count": len(existing_agreements),
            },
        )

    if action == "handoff":
        assert to_member is not None
        to_cf = to_member.casefold()
        if to_cf == me_cf:
            raise IssueWorkOwnershipError(
                "project.issue_work_target_invalid",
                "handoff target must be a different GitHub account "
                "than the current owner",
            )
        if me_cf not in before_cf:
            raise IssueWorkOwnershipError(
                "project.issue_work_not_owner",
                f"authenticated account {me} is not an assignee of GitHub issue "
                f"#{validated_issue}; refusing handoff",
            )
        _require_external_write(authorize_external_write, action="handoff")
        # Add incoming member first (additive), then remove only current owner
        # so unrelated assignees are never removed.
        if to_cf not in before_cf:
            _call_github_json(
                runner,
                root,
                host=repo.host,
                method="POST",
                endpoint=f"repos/{repo.full_name}/issues/{validated_issue}/assignees",
                body={"assignees": [to_member]},
                context="issue handoff add-assignee write",
                failure_code="project.issue_work_write_failed",
            )
        _call_github_json(
            runner,
            root,
            host=repo.host,
            method="DELETE",
            endpoint=f"repos/{repo.full_name}/issues/{validated_issue}/assignees",
            body={"assignees": [me]},
            context="issue handoff remove-current-owner write",
            failure_code="project.issue_work_write_failed",
        )
        after = _read_issue(
            runner,
            root,
            repo,
            validated_issue,
            failure_code="project.issue_work_readback_failed",
            context="issue handoff readback",
        )
        expected_cf = (before_cf - {me_cf}) | {to_cf}
        after_cf = {login.casefold() for login in after.assignees}
        if after_cf != expected_cf:
            observed = ", ".join(after.assignees) or "(none)"
            raise IssueWorkOwnershipError(
                "project.issue_work_conflict",
                f"handoff verification failed for issue #{validated_issue}: "
                f"observed assignees {observed}",
            )
        return _finalize_result(
            action=action,
            repo=repo,
            authenticated_account=me,
            issue=after,
            observed_assignees_before=before_assignees,
            ownership_status="occupied_by_other",
            permitted_to_work=False,
            mutated=True,
            outcome="handed_off",
            verified=True,
            extra={"handed_off_to": to_member},
        )

    # action == "relinquish"
    if me_cf not in before_cf:
        raise IssueWorkOwnershipError(
            "project.issue_work_not_owner",
            f"authenticated account {me} is not an assignee of GitHub issue "
            f"#{validated_issue}; refusing relinquishment",
        )
    _require_external_write(authorize_external_write, action="relinquish")
    _call_github_json(
        runner,
        root,
        host=repo.host,
        method="DELETE",
        endpoint=f"repos/{repo.full_name}/issues/{validated_issue}/assignees",
        body={"assignees": [me]},
        context="issue relinquish write",
        failure_code="project.issue_work_write_failed",
    )
    after = _read_issue(
        runner,
        root,
        repo,
        validated_issue,
        failure_code="project.issue_work_readback_failed",
        context="issue relinquish readback",
    )
    expected_cf = before_cf - {me_cf}
    after_cf = {login.casefold() for login in after.assignees}
    if after_cf != expected_cf:
        observed = ", ".join(after.assignees) or "(none)"
        raise IssueWorkOwnershipError(
            "project.issue_work_conflict",
            f"relinquish verification failed for issue #{validated_issue}: "
            f"observed assignees {observed}",
        )
    after_status = "unassigned" if not after.assignees else "occupied_by_other"
    return _finalize_result(
        action=action,
        repo=repo,
        authenticated_account=me,
        issue=after,
        observed_assignees_before=before_assignees,
        ownership_status=after_status,
        permitted_to_work=False,
        mutated=True,
        outcome="relinquished",
        verified=True,
    )


__all__ = [
    "ApiCommandRunner",
    "IssueWorkOwnershipError",
    "resolve_authenticated_github_account",
    "resolve_github_repository",
    "run_issue_work",
]
