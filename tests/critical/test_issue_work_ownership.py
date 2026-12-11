"""Critical fail-closed tests for ADR 0064 GitHub issue work ownership."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from literate_ai.adapters.issue_work_ownership import (
    IssueWorkOwnershipError,
    run_issue_work,
)
from literate_ai.application.issue_work_ownership import (
    IssueWorkDomainError,
    render_collaboration_accept,
    render_collaboration_invite,
)
from tests.support.fixtures_test_project_cli import invoke


def _git(root: Path, *arguments: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "issue-work-test",
        "GIT_AUTHOR_EMAIL": "issue-work-test@example.invalid",
        "GIT_COMMITTER_NAME": "issue-work-test",
        "GIT_COMMITTER_EMAIL": "issue-work-test@example.invalid",
    }
    subprocess.run(
        ("git", "-C", str(root), *arguments),
        check=True,
        capture_output=True,
        env=env,
    )


def _init_repo(
    directory: Path, *, remote_url: str = "https://github.com/org/repo.git"
) -> Path:
    root = directory / "repo"
    root.mkdir()
    _git(root, "init", "--quiet", "-b", "main")
    (root / "README.md").write_text("fixture\n", encoding="utf-8")
    _git(root, "add", "README.md")
    _git(root, "commit", "-q", "-m", "initial")
    if remote_url:
        _git(root, "remote", "add", "origin", remote_url)
    return root


class _FakeGitHubApi:
    """In-memory deterministic GitHub REST fixture for bounded adapter tests."""

    def __init__(
        self,
        *,
        login: str = "alice",
        issues: dict[int, dict[str, Any]] | None = None,
        comments: dict[int, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.login = login
        self.issues: dict[int, dict[str, Any]] = issues or {}
        self.comments: dict[int, list[dict[str, Any]]] = comments or {}
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []
        self.next_comment_id = 100
        self.on_post_assignees: Any = None
        self.on_delete_assignees: Any = None
        self.fail_on: dict[tuple[str, str], tuple[int, str]] = {}
        self.fail_readback_after_write = False
        self._wrote_once = False

    def __call__(
        self,
        command: tuple[str, ...],
        _root: Path,
        _timeout: int,
        input_bytes: bytes | None,
    ) -> subprocess.CompletedProcess[str]:
        assert command[:2] == ("gh", "api")
        method_index = command.index("--method") + 1
        method = command[method_index]
        endpoint = command[method_index + 1]
        body = json.loads(input_bytes.decode("utf-8")) if input_bytes else None
        self.calls.append((method, endpoint, body))

        if (method, endpoint) in self.fail_on:
            rc, err = self.fail_on[(method, endpoint)]
            return subprocess.CompletedProcess(command, rc, "", err)

        if method == "GET" and endpoint == "user":
            return subprocess.CompletedProcess(
                command, 0, json.dumps({"login": self.login}), ""
            )

        parts = endpoint.split("?", 1)[0].split("/")
        # repos/<owner>/<repo>/issues/<number>[/assignees|/comments]
        assert parts[:3] == ["repos", "org", "repo"] and parts[3] == "issues"
        number = int(parts[4])
        if number not in self.issues:
            return subprocess.CompletedProcess(command, 1, "", "Not Found")

        if len(parts) == 5 and method == "GET":
            if self.fail_readback_after_write and self._wrote_once:
                return subprocess.CompletedProcess(command, 1, "", "Readback Error")
            return subprocess.CompletedProcess(
                command, 0, json.dumps(self.issues[number]), ""
            )

        if len(parts) == 6 and parts[5] == "assignees":
            self._wrote_once = True
            issue = self.issues[number]
            if method == "POST":
                if self.on_post_assignees is not None:
                    self.on_post_assignees(issue, body)
                else:
                    existing = [item["login"] for item in issue["assignees"]]
                    for login in body["assignees"]:
                        if login.casefold() not in {x.casefold() for x in existing}:
                            issue["assignees"].append({"login": login})
                return subprocess.CompletedProcess(command, 0, json.dumps(issue), "")
            if method == "DELETE":
                if self.on_delete_assignees is not None:
                    self.on_delete_assignees(issue, body)
                else:
                    remove_cf = {login.casefold() for login in body["assignees"]}
                    issue["assignees"] = [
                        item
                        for item in issue["assignees"]
                        if item["login"].casefold() not in remove_cf
                    ]
                return subprocess.CompletedProcess(command, 0, json.dumps(issue), "")

        if len(parts) == 6 and parts[5] == "comments":
            if method == "GET":
                query = endpoint.split("?", 1)[1] if "?" in endpoint else ""
                params = dict(
                    pair.split("=", 1) for pair in query.split("&") if "=" in pair
                )
                per_page = int(params.get("per_page", "100"))
                page = int(params.get("page", "1"))
                items = self.comments.get(number, [])
                start = (page - 1) * per_page
                page_items = items[start : start + per_page]
                return subprocess.CompletedProcess(
                    command, 0, json.dumps(page_items), ""
                )
            if method == "POST":
                self._wrote_once = True
                self.next_comment_id += 1
                created = {
                    "id": self.next_comment_id,
                    "user": {"login": self.login},
                    "body": body["body"],
                    "html_url": (
                        f"https://github.com/org/repo/issues/{number}"
                        f"#issuecomment-{self.next_comment_id}"
                    ),
                }
                self.comments.setdefault(number, []).append(created)
                return subprocess.CompletedProcess(command, 0, json.dumps(created), "")

        raise AssertionError(f"unexpected endpoint: {method} {endpoint}")


def _issue_doc(
    number: int, *, state: str = "open", assignees: list[str] | None = None
) -> dict[str, Any]:
    return {
        "number": number,
        "state": state,
        "title": f"Issue {number}",
        "html_url": f"https://github.com/org/repo/issues/{number}",
        "assignees": [{"login": login} for login in (assignees or [])],
    }


class IssueWorkCriticalTests(unittest.TestCase):
    def test_unassigned_start_requires_explicit_external_write_authorization(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(Path(directory))
            api = _FakeGitHubApi(login="alice", issues={323: _issue_doc(323)})
            with self.assertRaises(IssueWorkOwnershipError) as ctx:
                run_issue_work(
                    root,
                    action="start",
                    issue_number=323,
                    authorize_external_write=False,
                    run_command=api,
                )
            self.assertEqual(
                ctx.exception.code,
                "project.issue_work_external_authorization_required",
            )
            self.assertEqual(api.issues[323]["assignees"], [])
            self.assertFalse(any(m in {"POST", "DELETE"} for m, _, _ in api.calls))

    def test_claim_and_same_member_resume_without_rewriting(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(Path(directory))
            api = _FakeGitHubApi(login="alice", issues={323: _issue_doc(323)})
            claimed = run_issue_work(
                root,
                action="start",
                issue_number=323,
                authorize_external_write=True,
                run_command=api,
            )
            self.assertEqual(claimed["outcome"], "claimed")
            self.assertTrue(claimed["mutated"])
            self.assertTrue(claimed["verified"])
            self.assertEqual(claimed["observed_assignees_before"], [])
            self.assertEqual(claimed["assignees"], ["alice"])

            api.calls.clear()
            resumed = run_issue_work(
                root,
                action="start",
                issue_number=323,
                authorize_external_write=False,
                run_command=api,
            )
            self.assertEqual(resumed["outcome"], "resumed")
            self.assertFalse(resumed["mutated"])
            self.assertTrue(resumed["permitted_to_work"])
            self.assertFalse(any(m in {"POST", "DELETE"} for m, _, _ in api.calls))

    def test_other_member_claim_refused_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(Path(directory))
            api = _FakeGitHubApi(
                login="bob", issues={323: _issue_doc(323, assignees=["alice"])}
            )
            with self.assertRaises(IssueWorkOwnershipError) as ctx:
                run_issue_work(
                    root,
                    action="start",
                    issue_number=323,
                    authorize_external_write=True,
                    run_command=api,
                )
            self.assertEqual(ctx.exception.code, "project.issue_work_occupied")
            self.assertEqual(api.issues[323]["assignees"], [{"login": "alice"}])
            self.assertFalse(any(m in {"POST", "DELETE"} for m, _, _ in api.calls))

    def test_race_on_claim_readback_fails_closed_as_conflict(self) -> None:
        scenarios = (
            ("additional-assignee", ["alice", "rival"]),
            ("replaced-assignee", ["rival"]),
            ("empty-assignee", []),
        )
        for label, post_state in scenarios:
            with self.subTest(scenario=label), tempfile.TemporaryDirectory() as d:
                root = _init_repo(Path(d))
                api = _FakeGitHubApi(login="alice", issues={323: _issue_doc(323)})

                def inject_race(issue, _body, *, target=post_state):
                    issue["assignees"] = [{"login": u} for u in target]

                api.on_post_assignees = inject_race
                with self.assertRaises(IssueWorkOwnershipError) as ctx:
                    run_issue_work(
                        root,
                        action="start",
                        issue_number=323,
                        authorize_external_write=True,
                        run_command=api,
                    )
                self.assertEqual(ctx.exception.code, "project.issue_work_conflict")

    def test_closed_issue_during_claim_readback_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(Path(directory))
            api = _FakeGitHubApi(login="alice", issues={323: _issue_doc(323)})

            def close_mid_claim(issue, _body):
                issue["assignees"] = [{"login": "alice"}]
                issue["state"] = "closed"

            api.on_post_assignees = close_mid_claim
            with self.assertRaises(IssueWorkOwnershipError) as ctx:
                run_issue_work(
                    root,
                    action="start",
                    issue_number=323,
                    authorize_external_write=True,
                    run_command=api,
                )
            self.assertEqual(ctx.exception.code, "project.issue_work_issue_closed")

    def test_failed_write_and_failed_readback_cannot_succeed_and_redact_stderr(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(Path(directory))
            api = _FakeGitHubApi(login="alice", issues={323: _issue_doc(323)})
            api.fail_on[("POST", "repos/org/repo/issues/323/assignees")] = (
                1,
                "ghp_SUPERSECRETTOKEN1234567890 rejected",
            )
            with self.assertRaises(IssueWorkOwnershipError) as ctx:
                run_issue_work(
                    root,
                    action="start",
                    issue_number=323,
                    authorize_external_write=True,
                    run_command=api,
                )
            self.assertEqual(ctx.exception.code, "project.issue_work_write_failed")
            self.assertNotIn("SUPERSECRETTOKEN", ctx.exception.message)

            api2 = _FakeGitHubApi(login="alice", issues={323: _issue_doc(323)})
            api2.fail_readback_after_write = True
            with self.assertRaises(IssueWorkOwnershipError) as rb_ctx:
                run_issue_work(
                    root,
                    action="start",
                    issue_number=323,
                    authorize_external_write=True,
                    run_command=api2,
                )
            self.assertEqual(
                rb_ctx.exception.code, "project.issue_work_readback_failed"
            )

    def test_collaboration_invite_accept_and_forged_comment_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(Path(directory))
            api = _FakeGitHubApi(
                login="alice", issues={323: _issue_doc(323, assignees=["alice"])}
            )
            # Forged invite posted by mallory pretending to be alice is ignored.
            forged_body = render_collaboration_invite(
                issue=323, inviter="alice", collaborator="bob"
            )
            api.comments[323] = [
                {
                    "id": 50,
                    "user": {"login": "mallory"},
                    "body": forged_body,
                    "html_url": "https://github.com/org/repo/issues/323#issuecomment-50",
                }
            ]
            api.login = "bob"
            with self.assertRaises(IssueWorkOwnershipError) as forged_ctx:
                run_issue_work(
                    root,
                    action="accept",
                    issue_number=323,
                    authorize_external_write=True,
                    run_command=api,
                )
            self.assertEqual(
                forged_ctx.exception.code,
                "project.issue_work_collaboration_not_invited",
            )

            # Real invite by alice, then accept by bob.
            api.login = "alice"
            invited = run_issue_work(
                root,
                action="invite",
                issue_number=323,
                collaborator="bob",
                authorize_external_write=True,
                run_command=api,
            )
            self.assertEqual(invited["outcome"], "invited")
            self.assertEqual(invited["assignees"], ["alice"])

            api.login = "bob"
            accepted = run_issue_work(
                root,
                action="accept",
                issue_number=323,
                authorize_external_write=True,
                run_command=api,
            )
            self.assertEqual(accepted["outcome"], "accepted_collaboration")
            self.assertEqual(accepted["ownership_status"], "collaborating")
            self.assertEqual(accepted["assignees"], ["alice", "bob"])
            self.assertTrue(accepted["permitted_to_work"])

            # Both alice and bob pass verify without rewriting.
            for member in ("alice", "bob"):
                api.login = member
                verified = run_issue_work(
                    root, action="verify", issue_number=323, run_command=api
                )
                self.assertEqual(verified["ownership_status"], "collaborating")
                self.assertTrue(verified["permitted_to_work"])

    def test_unagreed_multiple_assignees_fail_closed_on_verify_and_start(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(Path(directory))
            api = _FakeGitHubApi(
                login="alice",
                issues={323: _issue_doc(323, assignees=["alice", "bob"])},
                comments={323: []},
            )
            checked = run_issue_work(
                root, action="check", issue_number=323, run_command=api
            )
            self.assertEqual(checked["ownership_status"], "conflict")
            self.assertFalse(checked["permitted_to_work"])

            for action in ("verify", "start"):
                with self.assertRaises(IssueWorkOwnershipError) as ctx:
                    run_issue_work(
                        root,
                        action=action,
                        issue_number=323,
                        authorize_external_write=True,
                        run_command=api,
                    )
                self.assertEqual(ctx.exception.code, "project.issue_work_conflict")

    def test_comment_pagination_overflow_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(Path(directory))
            # 1001 comments exceeds the 10 * 100 bounded observation limit.
            many_comments = [
                {
                    "id": i,
                    "user": {"login": "alice"},
                    "body": f"note {i}",
                    "html_url": f"https://github.com/org/repo/issues/323#issuecomment-{i}",
                }
                for i in range(1, 1002)
            ]
            api = _FakeGitHubApi(
                login="alice",
                issues={323: _issue_doc(323, assignees=["alice", "bob"])},
                comments={323: many_comments},
            )
            with self.assertRaises(IssueWorkOwnershipError) as ctx:
                run_issue_work(root, action="verify", issue_number=323, run_command=api)
            self.assertEqual(
                ctx.exception.code, "project.issue_work_comments_truncated"
            )

    def test_handoff_and_relinquish_preserve_unrelated_assignees_and_closed_policy(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(Path(directory))
            api = _FakeGitHubApi(
                login="alice",
                issues={
                    323: _issue_doc(323, assignees=["alice", "bob"]),
                    324: _issue_doc(324, state="closed", assignees=["alice", "bob"]),
                },
            )
            handed = run_issue_work(
                root,
                action="handoff",
                issue_number=323,
                to_member="charlie",
                authorize_external_write=True,
                run_command=api,
            )
            self.assertEqual(handed["outcome"], "handed_off")
            self.assertEqual(handed["assignees"], ["bob", "charlie"])

            # Non-assignable target silently ignored by GitHub fails closed on readback.
            api.login = "charlie"
            api.on_post_assignees = lambda _issue, _body: None
            with self.assertRaises(IssueWorkOwnershipError) as bad_target:
                run_issue_work(
                    root,
                    action="handoff",
                    issue_number=323,
                    to_member="ghost-user",
                    authorize_external_write=True,
                    run_command=api,
                )
            self.assertEqual(bad_target.exception.code, "project.issue_work_conflict")
            api.on_post_assignees = None

            # Closed issue rejected on check/start, allowed on explicit relinquish.
            api.login = "alice"
            with self.assertRaises(IssueWorkOwnershipError) as closed_ctx:
                run_issue_work(root, action="check", issue_number=324, run_command=api)
            self.assertEqual(
                closed_ctx.exception.code, "project.issue_work_issue_closed"
            )

            relinquished = run_issue_work(
                root,
                action="relinquish",
                issue_number=324,
                authorize_external_write=True,
                run_command=api,
            )
            self.assertEqual(relinquished["outcome"], "relinquished")
            self.assertEqual(relinquished["assignees"], ["bob"])

    def test_non_github_forge_refuses_without_local_simulation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(
                Path(directory),
                remote_url="https://gitlab.example.test/team/project.git",
            )
            before_files = sorted(
                p.relative_to(root).as_posix() for p in root.rglob("*")
            )
            with self.assertRaises(IssueWorkOwnershipError) as ctx:
                run_issue_work(root, action="check", issue_number=323)
            self.assertEqual(ctx.exception.code, "project.issue_work_forge_unsupported")
            after_files = sorted(
                p.relative_to(root).as_posix() for p in root.rglob("*")
            )
            self.assertEqual(before_files, after_files)

    def test_cli_rejects_actor_flag_for_issue_work(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _init_repo(Path(directory))
            status, envelope = invoke(
                "project",
                "peer-work",
                "issue-work",
                str(root),
                "--issue",
                "323",
                "--action",
                "check",
                "--actor",
                "spoofed-user",
            )
            self.assertNotEqual(status, 0)
            self.assertEqual(
                envelope["error"]["code"], "project.issue_work_actor_not_allowed"
            )

    def test_accept_helper_roundtrip_strictness(self) -> None:
        # Ensure render helpers reject self-collaboration.
        with self.assertRaises(IssueWorkDomainError):
            render_collaboration_accept(
                issue=1, inviter="alice", collaborator="Alice", invite_comment_id=10
            )


if __name__ == "__main__":
    unittest.main()
