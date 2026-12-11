"""Pure domain contracts and verification for GitHub issue work ownership (ADR 0064)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal
from urllib.parse import urlsplit

ISSUE_WORK_OWNERSHIP_SCHEMA: Final = "literate-ai/github-issue-work-ownership@1"
COLLABORATION_INVITE_SCHEMA: Final = "literate-ai/issue-collaboration-invite@1"
COLLABORATION_ACCEPT_SCHEMA: Final = "literate-ai/issue-collaboration-accept@1"
COLLABORATION_INVITE_MARKER: Final = "literate-ai-issue-collaboration-invite:v1"
COLLABORATION_ACCEPT_MARKER: Final = "literate-ai-issue-collaboration-accept:v1"

ISSUE_WORK_ACTIONS: Final = frozenset(
    {"check", "verify", "start", "invite", "accept", "handoff", "relinquish"}
)

IssueState = Literal["open", "closed"]
OwnershipStatus = Literal[
    "unassigned",
    "owned_by_current_member",
    "collaborating",
    "occupied_by_other",
    "conflict",
]

# GitHub user logins: 1-39 alphanumeric/single-hyphen chars, optional [bot] suffix.
_GITHUB_LOGIN = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}(?:\[bot\])?$"
)
_REPO_SEGMENT = re.compile(r"^[A-Za-z0-9_.-]+$")
_HOST = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")
_INVITE_MARKER_RE = re.compile(
    rf"<!--\s*{re.escape(COLLABORATION_INVITE_MARKER)}\s*\n"
    r"(?P<payload>\{[^\n]+\})\s*\n-->",
)
_ACCEPT_MARKER_RE = re.compile(
    rf"<!--\s*{re.escape(COLLABORATION_ACCEPT_MARKER)}\s*\n"
    r"(?P<payload>\{[^\n]+\})\s*\n-->",
)


class IssueWorkDomainError(ValueError):
    """Typed domain validation failure for issue work ownership."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class GitHubRepositoryRef:
    host: str
    owner: str
    repo: str

    @property
    def selector(self) -> str:
        return f"{self.host}/{self.owner}/{self.repo}"

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"


@dataclass(frozen=True, slots=True)
class GitHubIssueSnapshot:
    number: int
    state: IssueState
    title: str
    url: str
    assignees: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "state": self.state,
            "title": self.title,
            "url": self.url,
            "assignees": list(self.assignees),
        }


@dataclass(frozen=True, slots=True)
class GitHubIssueComment:
    comment_id: int
    author: str
    body: str
    created_at: str
    url: str


@dataclass(frozen=True, slots=True)
class CollaborationInvite:
    comment_id: int
    issue: int
    inviter: str
    collaborator: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "comment_id": self.comment_id,
            "issue": self.issue,
            "inviter": self.inviter,
            "collaborator": self.collaborator,
        }


@dataclass(frozen=True, slots=True)
class CollaborationAgreement:
    invite_comment_id: int
    accept_comment_id: int
    issue: int
    inviter: str
    collaborator: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "invite_comment_id": self.invite_comment_id,
            "accept_comment_id": self.accept_comment_id,
            "issue": self.issue,
            "inviter": self.inviter,
            "collaborator": self.collaborator,
        }


@dataclass(frozen=True, slots=True)
class OwnershipEvaluation:
    status: OwnershipStatus
    permitted_to_work: bool
    authenticated_account: str
    assignees: tuple[str, ...]
    agreements: tuple[CollaborationAgreement, ...] = ()
    conflict_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ownership_status": self.status,
            "permitted_to_work": self.permitted_to_work,
            "authenticated_account": self.authenticated_account,
            "assignees": list(self.assignees),
            "collaboration_agreements": [item.to_dict() for item in self.agreements],
        }
        if self.conflict_reason is not None:
            result["conflict_reason"] = self.conflict_reason
        return result


def validate_github_login(value: object, *, field: str = "login") -> str:
    """Validate and return a canonical GitHub account login."""

    if (
        not isinstance(value, str)
        or value != value.strip()
        or _GITHUB_LOGIN.fullmatch(value) is None
    ):
        raise IssueWorkDomainError(
            "project.issue_work_login_invalid",
            f"{field} must be a valid GitHub account login",
        )
    return value


def validate_issue_number(value: object) -> int:
    """Validate a positive 32-bit GitHub issue number."""

    if type(value) is not int or not 0 < value < 2**31:
        raise IssueWorkDomainError(
            "project.issue_work_number_invalid",
            "issue number must be a positive integer",
        )
    return value


def parse_github_repository_selector(selector: object) -> GitHubRepositoryRef:
    """Parse `<host>/<owner>/<repo>` strictly without inheriting ambient state."""

    if not isinstance(selector, str) or selector != selector.strip():
        raise IssueWorkDomainError(
            "project.issue_work_repository_invalid",
            "GitHub repository selector is missing or invalid",
        )
    parts = selector.split("/")
    if len(parts) != 3:
        raise IssueWorkDomainError(
            "project.issue_work_repository_invalid",
            "GitHub repository selector must have host/owner/repo form",
        )
    host, owner, repo = parts
    host_lower = host.casefold()
    if (
        _HOST.fullmatch(host_lower) is None
        or "github" not in host_lower
        or owner in {".", ".."}
        or repo in {".", ".."}
        or _REPO_SEGMENT.fullmatch(owner) is None
        or _REPO_SEGMENT.fullmatch(repo) is None
    ):
        raise IssueWorkDomainError(
            "project.issue_work_repository_invalid",
            "GitHub repository selector contains invalid host, owner, or repo",
        )
    return GitHubRepositoryRef(host=host_lower, owner=owner, repo=repo)


def _safe_github_url(value: object, *, expected_host: str | None = None) -> str:
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub response URL is missing or exceeds bounds",
        )
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or (
            expected_host is not None
            and parsed.hostname.casefold() != expected_host.casefold()
        )
    ):
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub response URL is unsafe or does not match the selected host",
        )
    return value


def parse_github_authenticated_login(payload: object) -> str:
    """Extract and validate the authenticated GitHub account from `gh api user`."""

    if not isinstance(payload, Mapping):
        raise IssueWorkDomainError(
            "project.issue_work_identity_invalid",
            "GitHub authenticated account payload must be a JSON object",
        )
    return validate_github_login(payload.get("login"), field="authenticated_account")


def parse_assignee_logins(raw_assignees: object) -> tuple[str, ...]:
    """Strictly parse and validate GitHub issue assignees."""

    if not isinstance(raw_assignees, list):
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub issue assignees must be a JSON array",
        )
    result: list[str] = []
    seen_cf: set[str] = set()
    for item in raw_assignees:
        if not isinstance(item, Mapping):
            raise IssueWorkDomainError(
                "project.issue_work_response_invalid",
                "GitHub issue assignee entry must be a JSON object",
            )
        login = validate_github_login(item.get("login"), field="assignee.login")
        key = login.casefold()
        if key in seen_cf:
            raise IssueWorkDomainError(
                "project.issue_work_response_invalid",
                "GitHub issue assignees contain duplicate accounts",
            )
        seen_cf.add(key)
        result.append(login)
    return tuple(result)


def parse_github_issue(
    payload: object,
    *,
    expected_number: int,
    expected_host: str | None = None,
) -> GitHubIssueSnapshot:
    """Strictly parse a single GitHub issue REST payload, rejecting pull requests."""

    validate_issue_number(expected_number)
    if not isinstance(payload, Mapping):
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub issue payload must be a JSON object",
        )
    if payload.get("pull_request") is not None:
        raise IssueWorkDomainError(
            "project.issue_work_not_an_issue",
            f"#{expected_number} is a pull request, not a GitHub issue",
        )
    number = payload.get("number")
    if type(number) is not int or number != expected_number:
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub issue response number does not match requested issue",
        )
    raw_state = payload.get("state")
    if not isinstance(raw_state, str):
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub issue state is missing",
        )
    state_lower = raw_state.casefold()
    if state_lower not in {"open", "closed"}:
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            f"GitHub issue state {raw_state!r} is unsupported",
        )
    title = payload.get("title")
    if not isinstance(title, str):
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub issue title is missing",
        )
    raw_url = payload.get("html_url") or payload.get("url")
    url = _safe_github_url(raw_url, expected_host=expected_host)
    assignees = parse_assignee_logins(payload.get("assignees"))
    return GitHubIssueSnapshot(
        number=number,
        state="open" if state_lower == "open" else "closed",
        title=title,
        url=url,
        assignees=assignees,
    )


def parse_github_issue_comment(
    payload: object, *, expected_host: str | None = None
) -> GitHubIssueComment:
    """Strictly parse one GitHub issue comment REST payload."""

    if not isinstance(payload, Mapping):
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub issue comment must be a JSON object",
        )
    comment_id = payload.get("id")
    if type(comment_id) is not int or not 0 < comment_id < 2**63:
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub issue comment lacks a positive integer id",
        )
    user = payload.get("user")
    if not isinstance(user, Mapping):
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub issue comment lacks an authenticated author object",
        )
    author = validate_github_login(user.get("login"), field="comment.user.login")
    body = payload.get("body")
    if not isinstance(body, str):
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub issue comment body must be a string",
        )
    created_at = payload.get("created_at")
    if not isinstance(created_at, str):
        created_at = ""
    raw_url = payload.get("html_url") or payload.get("url")
    url = _safe_github_url(raw_url, expected_host=expected_host) if raw_url else ""
    return GitHubIssueComment(
        comment_id=comment_id,
        author=author,
        body=body,
        created_at=created_at,
        url=url,
    )


def parse_github_issue_comments(
    payload: object, *, expected_host: str | None = None
) -> tuple[GitHubIssueComment, ...]:
    """Strictly parse a GitHub issue comment array ordered by comment id."""

    if not isinstance(payload, list):
        raise IssueWorkDomainError(
            "project.issue_work_response_invalid",
            "GitHub issue comments response must be a JSON array",
        )
    comments: list[GitHubIssueComment] = []
    seen_ids: set[int] = set()
    for item in payload:
        comment = parse_github_issue_comment(item, expected_host=expected_host)
        if comment.comment_id in seen_ids:
            raise IssueWorkDomainError(
                "project.issue_work_response_invalid",
                "GitHub issue comments contain duplicate comment IDs",
            )
        seen_ids.add(comment.comment_id)
        comments.append(comment)
    comments.sort(key=lambda item: item.comment_id)
    return tuple(comments)


def render_collaboration_invite(*, issue: int, inviter: str, collaborator: str) -> str:
    """Render the machine-readable GitHub comment inviting a named collaborator."""

    issue = validate_issue_number(issue)
    inviter = validate_github_login(inviter, field="inviter")
    collaborator = validate_github_login(collaborator, field="collaborator")
    if inviter.casefold() == collaborator.casefold():
        raise IssueWorkDomainError(
            "project.issue_work_collaborator_invalid",
            "cannot invite the current owner as their own collaborator",
        )
    payload = {
        "collaborator": collaborator,
        "inviter": inviter,
        "issue": issue,
        "schema": COLLABORATION_INVITE_SCHEMA,
    }
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return (
        f"<!-- {COLLABORATION_INVITE_MARKER}\n"
        f"{encoded}\n"
        f"-->\n"
        f"Collaboration invite: `@{inviter}` invites `@{collaborator}` "
        f"to collaborate on issue #{issue}.\n"
    )


def render_collaboration_accept(
    *, issue: int, inviter: str, collaborator: str, invite_comment_id: int
) -> str:
    """Render the machine-readable GitHub comment accepting a collaboration invite."""

    issue = validate_issue_number(issue)
    inviter = validate_github_login(inviter, field="inviter")
    collaborator = validate_github_login(collaborator, field="collaborator")
    if type(invite_comment_id) is not int or not 0 < invite_comment_id < 2**63:
        raise IssueWorkDomainError(
            "project.issue_work_collaboration_invalid",
            "invite_comment_id must be a positive integer",
        )
    if inviter.casefold() == collaborator.casefold():
        raise IssueWorkDomainError(
            "project.issue_work_collaborator_invalid",
            "collaborator and inviter must be distinct GitHub accounts",
        )
    payload = {
        "collaborator": collaborator,
        "invite_comment_id": invite_comment_id,
        "inviter": inviter,
        "issue": issue,
        "schema": COLLABORATION_ACCEPT_SCHEMA,
    }
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return (
        f"<!-- {COLLABORATION_ACCEPT_MARKER}\n"
        f"{encoded}\n"
        f"-->\n"
        f"Collaboration accepted: `@{collaborator}` accepts `@{inviter}`'s "
        f"invitation to collaborate on issue #{issue}.\n"
    )


def _loads_unique_object(raw: str) -> dict[str, Any] | None:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        parsed = json.loads(raw, object_pairs_hook=unique_object)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def extract_collaboration_records(
    comments: Sequence[GitHubIssueComment], *, issue: int
) -> tuple[tuple[CollaborationInvite, ...], tuple[CollaborationAgreement, ...]]:
    """Extract only authenticated-author-verified invites and acceptances."""

    validate_issue_number(issue)
    ordered = sorted(comments, key=lambda item: item.comment_id)
    invites_by_id: dict[int, CollaborationInvite] = {}
    agreements: list[CollaborationAgreement] = []

    for comment in ordered:
        for match in _INVITE_MARKER_RE.finditer(comment.body):
            data = _loads_unique_object(match.group("payload"))
            if data is None or set(data) != {
                "schema",
                "issue",
                "inviter",
                "collaborator",
            }:
                continue
            if (
                data.get("schema") != COLLABORATION_INVITE_SCHEMA
                or type(data.get("issue")) is not int
                or data["issue"] != issue
            ):
                continue
            try:
                inviter = validate_github_login(data.get("inviter"), field="inviter")
                collaborator = validate_github_login(
                    data.get("collaborator"), field="collaborator"
                )
            except IssueWorkDomainError:
                continue
            # Attribution invariant: the GitHub comment's authenticated author MUST
            # match the named inviter; forged markers are ignored.
            if comment.author.casefold() != inviter.casefold():
                continue
            if inviter.casefold() == collaborator.casefold():
                continue
            invites_by_id[comment.comment_id] = CollaborationInvite(
                comment_id=comment.comment_id,
                issue=issue,
                inviter=comment.author,
                collaborator=collaborator,
            )

        for match in _ACCEPT_MARKER_RE.finditer(comment.body):
            data = _loads_unique_object(match.group("payload"))
            if data is None or set(data) != {
                "schema",
                "issue",
                "inviter",
                "collaborator",
                "invite_comment_id",
            }:
                continue
            if (
                data.get("schema") != COLLABORATION_ACCEPT_SCHEMA
                or type(data.get("issue")) is not int
                or data["issue"] != issue
                or type(data.get("invite_comment_id")) is not int
            ):
                continue
            try:
                inviter = validate_github_login(data.get("inviter"), field="inviter")
                collaborator = validate_github_login(
                    data.get("collaborator"), field="collaborator"
                )
            except IssueWorkDomainError:
                continue
            # Attribution invariant: acceptance MUST be authored by the collaborator.
            if comment.author.casefold() != collaborator.casefold():
                continue
            invite = invites_by_id.get(data["invite_comment_id"])
            if invite is None or invite.comment_id >= comment.comment_id:
                continue
            if (
                invite.inviter.casefold() != inviter.casefold()
                or invite.collaborator.casefold() != collaborator.casefold()
            ):
                continue
            agreements.append(
                CollaborationAgreement(
                    invite_comment_id=invite.comment_id,
                    accept_comment_id=comment.comment_id,
                    issue=issue,
                    inviter=invite.inviter,
                    collaborator=comment.author,
                )
            )

    return tuple(invites_by_id.values()), tuple(agreements)


def verify_multi_assignee_collaboration(
    assignees: Sequence[str],
    agreements: Sequence[CollaborationAgreement],
) -> tuple[bool, tuple[CollaborationAgreement, ...], str | None]:
    """Verify multiple assignees via the owner->collaborator agreement graph."""

    assignee_cf = {login.casefold() for login in assignees}
    if len(assignee_cf) < 2:
        return True, (), None

    relevant: list[CollaborationAgreement] = []
    adjacency: dict[str, set[str]] = {member: set() for member in assignee_cf}
    for agreement in agreements:
        inv_cf = agreement.inviter.casefold()
        col_cf = agreement.collaborator.casefold()
        if inv_cf in assignee_cf and col_cf in assignee_cf and inv_cf != col_cf:
            relevant.append(agreement)
            adjacency[inv_cf].add(col_cf)

    # A valid collaboration requires at least one root owner among the current
    # assignees from whom every co-assignee is reachable via attributed edges.
    for root in sorted(assignee_cf):
        visited = {root}
        stack = [root]
        while stack:
            current = stack.pop()
            for neighbor in adjacency[current]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    stack.append(neighbor)
        if visited == assignee_cf:
            return True, tuple(relevant), None

    return (
        False,
        tuple(relevant),
        "multiple assignees lack verified owner-invite and collaborator-accept "
        "GitHub issue comments covering all current assignees",
    )


def evaluate_issue_ownership(
    issue: GitHubIssueSnapshot,
    authenticated_account: str,
    *,
    comments: Sequence[GitHubIssueComment] | None = None,
) -> OwnershipEvaluation:
    """Evaluate ADR 0064 ownership status for `authenticated_account` on `issue`."""

    me = validate_github_login(authenticated_account, field="authenticated_account")
    me_cf = me.casefold()
    assignees = issue.assignees
    assignee_cf = [login.casefold() for login in assignees]

    if not assignees:
        return OwnershipEvaluation(
            status="unassigned",
            permitted_to_work=False,
            authenticated_account=me,
            assignees=assignees,
        )

    if len(assignees) == 1:
        if assignee_cf[0] == me_cf:
            return OwnershipEvaluation(
                status="owned_by_current_member",
                permitted_to_work=True,
                authenticated_account=me,
                assignees=assignees,
            )
        return OwnershipEvaluation(
            status="occupied_by_other",
            permitted_to_work=False,
            authenticated_account=me,
            assignees=assignees,
        )

    if me_cf not in assignee_cf:
        return OwnershipEvaluation(
            status="occupied_by_other",
            permitted_to_work=False,
            authenticated_account=me,
            assignees=assignees,
        )

    if comments is None:
        return OwnershipEvaluation(
            status="conflict",
            permitted_to_work=False,
            authenticated_account=me,
            assignees=assignees,
            conflict_reason=(
                "multiple assignees require GitHub issue comment verification "
                "before work may proceed"
            ),
        )

    _invites, agreements = extract_collaboration_records(comments, issue=issue.number)
    verified, relevant, reason = verify_multi_assignee_collaboration(
        assignees, agreements
    )
    if verified:
        return OwnershipEvaluation(
            status="collaborating",
            permitted_to_work=True,
            authenticated_account=me,
            assignees=assignees,
            agreements=relevant,
        )
    return OwnershipEvaluation(
        status="conflict",
        permitted_to_work=False,
        authenticated_account=me,
        assignees=assignees,
        agreements=relevant,
        conflict_reason=reason,
    )


def classify_survey_issue_ownership(
    assignees: Sequence[str], *, current_member: str | None
) -> dict[str, Any]:
    """Classify one open issue in `peer-work survey --when start`."""

    assignee_list = list(assignees)
    if current_member is None:
        return {
            "assignees": assignee_list,
            "ownership": "unassigned" if not assignee_list else "unknown",
            "recommended": False,
            "selectable": False,
        }
    me_cf = validate_github_login(
        current_member, field="authenticated_account"
    ).casefold()
    assignee_cf = [login.casefold() for login in assignee_list]
    if not assignee_list:
        return {
            "assignees": [],
            "ownership": "unassigned",
            "recommended": False,
            "selectable": True,
        }
    if len(assignee_list) == 1 and assignee_cf[0] == me_cf:
        return {
            "assignees": assignee_list,
            "ownership": "current_member",
            "recommended": True,
            "selectable": True,
        }
    if me_cf in assignee_cf:
        return {
            "assignees": assignee_list,
            "ownership": "collaborating_candidate",
            "recommended": True,
            "selectable": True,
            "requires_collaboration_verification": True,
        }
    return {
        "assignees": assignee_list,
        "ownership": "occupied",
        "recommended": False,
        "selectable": False,
    }


__all__ = [
    "COLLABORATION_ACCEPT_MARKER",
    "COLLABORATION_ACCEPT_SCHEMA",
    "COLLABORATION_INVITE_MARKER",
    "COLLABORATION_INVITE_SCHEMA",
    "CollaborationAgreement",
    "CollaborationInvite",
    "GitHubIssueComment",
    "GitHubIssueSnapshot",
    "GitHubRepositoryRef",
    "ISSUE_WORK_ACTIONS",
    "ISSUE_WORK_OWNERSHIP_SCHEMA",
    "IssueState",
    "IssueWorkDomainError",
    "OwnershipEvaluation",
    "OwnershipStatus",
    "classify_survey_issue_ownership",
    "evaluate_issue_ownership",
    "extract_collaboration_records",
    "parse_assignee_logins",
    "parse_github_authenticated_login",
    "parse_github_issue",
    "parse_github_issue_comment",
    "parse_github_issue_comments",
    "parse_github_repository_selector",
    "render_collaboration_accept",
    "render_collaboration_invite",
    "validate_github_login",
    "validate_issue_number",
    "verify_multi_assignee_collaboration",
]
