"""Unit tests for pure ADR 0064 GitHub issue work ownership domain logic."""

from __future__ import annotations

import unittest

from literate_ai.application.issue_work_ownership import (
    GitHubIssueComment,
    GitHubIssueSnapshot,
    IssueWorkDomainError,
    classify_survey_issue_ownership,
    evaluate_issue_ownership,
    extract_collaboration_records,
    parse_assignee_logins,
    parse_github_authenticated_login,
    parse_github_issue,
    parse_github_issue_comments,
    parse_github_repository_selector,
    render_collaboration_accept,
    render_collaboration_invite,
    validate_github_login,
    validate_issue_number,
    verify_multi_assignee_collaboration,
)


class IssueWorkValidationUnitTests(unittest.TestCase):
    def test_validate_github_login_accepts_valid_and_rejects_invalid(self) -> None:
        for valid in ("alice", "octo-cat", "A1", "dependabot[bot]", "user-1-test"):
            self.assertEqual(validate_github_login(valid), valid)
        for invalid in (
            "",
            " alice",
            "alice ",
            "-alice",
            "alice-",
            "alice--bob",
            "alice/bob",
            "@alice",
            "a" * 40,
            123,
            None,
        ):
            with self.assertRaises(IssueWorkDomainError) as ctx:
                validate_github_login(invalid)
            self.assertEqual(ctx.exception.code, "project.issue_work_login_invalid")

    def test_validate_issue_number_bounds(self) -> None:
        self.assertEqual(validate_issue_number(323), 323)
        for invalid in (0, -1, True, False, "323", 2**31, None):
            with self.assertRaises(IssueWorkDomainError) as ctx:
                validate_issue_number(invalid)
            self.assertEqual(ctx.exception.code, "project.issue_work_number_invalid")

    def test_parse_repository_selector(self) -> None:
        ref = parse_github_repository_selector("github.enterprise.test/team/project")
        self.assertEqual(ref.host, "github.enterprise.test")
        self.assertEqual(ref.owner, "team")
        self.assertEqual(ref.repo, "project")
        self.assertEqual(ref.selector, "github.enterprise.test/team/project")
        for bad in (
            "",
            "owner/repo",
            "gitlab.com/team/project",
            "github.com/../repo",
            "github.com/team/project/extra",
            "https://github.com/team/project",
        ):
            with self.assertRaises(IssueWorkDomainError):
                parse_github_repository_selector(bad)

    def test_parse_github_issue_rejects_pull_requests_and_duplicate_assignees(
        self,
    ) -> None:
        with self.assertRaises(IssueWorkDomainError) as pr_ctx:
            parse_github_issue(
                {
                    "number": 12,
                    "state": "open",
                    "title": "A PR",
                    "html_url": "https://github.com/org/repo/pull/12",
                    "assignees": [],
                    "pull_request": {
                        "url": "https://api.github.com/repos/org/repo/pulls/12"
                    },
                },
                expected_number=12,
                expected_host="github.com",
            )
        self.assertEqual(pr_ctx.exception.code, "project.issue_work_not_an_issue")

        with self.assertRaises(IssueWorkDomainError) as dup_ctx:
            parse_assignee_logins([{"login": "Alice"}, {"login": "alice"}])
        self.assertEqual(dup_ctx.exception.code, "project.issue_work_response_invalid")

    def test_parse_authenticated_login_and_comments(self) -> None:
        self.assertEqual(parse_github_authenticated_login({"login": "alice"}), "alice")
        with self.assertRaises(IssueWorkDomainError):
            parse_github_authenticated_login({"name": "Alice"})

        comments = parse_github_issue_comments(
            [
                {
                    "id": 20,
                    "user": {"login": "bob"},
                    "body": "second",
                    "html_url": "https://github.com/org/repo/issues/1#issuecomment-20",
                },
                {
                    "id": 10,
                    "user": {"login": "alice"},
                    "body": "first",
                    "html_url": "https://github.com/org/repo/issues/1#issuecomment-10",
                },
            ],
            expected_host="github.com",
        )
        self.assertEqual([c.comment_id for c in comments], [10, 20])


class CollaborationAndOwnershipUnitTests(unittest.TestCase):
    def test_attributed_invite_and_accept_verify_multi_assignee_ownership(
        self,
    ) -> None:
        invite_body = render_collaboration_invite(
            issue=42, inviter="alice", collaborator="bob"
        )
        accept_body = render_collaboration_accept(
            issue=42, inviter="alice", collaborator="bob", invite_comment_id=100
        )
        comments = (
            GitHubIssueComment(100, "alice", invite_body, "", ""),
            GitHubIssueComment(101, "bob", accept_body, "", ""),
        )
        invites, agreements = extract_collaboration_records(comments, issue=42)
        self.assertEqual(len(invites), 1)
        self.assertEqual(len(agreements), 1)

        issue = GitHubIssueSnapshot(
            number=42,
            state="open",
            title="Shared work",
            url="https://github.com/org/repo/issues/42",
            assignees=("alice", "bob"),
        )
        alice_eval = evaluate_issue_ownership(issue, "alice", comments=comments)
        bob_eval = evaluate_issue_ownership(issue, "bob", comments=comments)
        charlie_eval = evaluate_issue_ownership(issue, "charlie", comments=comments)
        self.assertEqual(alice_eval.status, "collaborating")
        self.assertTrue(alice_eval.permitted_to_work)
        self.assertEqual(bob_eval.status, "collaborating")
        self.assertTrue(bob_eval.permitted_to_work)
        self.assertEqual(charlie_eval.status, "occupied_by_other")
        self.assertFalse(charlie_eval.permitted_to_work)

    def test_forged_comment_attribution_and_intruder_assignee_fail_closed(self) -> None:
        forged_invite = render_collaboration_invite(
            issue=42, inviter="alice", collaborator="bob"
        )
        accept_body = render_collaboration_accept(
            issue=42, inviter="alice", collaborator="bob", invite_comment_id=100
        )
        # Comment 100 was authored by bob, NOT alice -> invite is forged and ignored.
        forged_comments = (
            GitHubIssueComment(100, "bob", forged_invite, "", ""),
            GitHubIssueComment(101, "bob", accept_body, "", ""),
        )
        invites, agreements = extract_collaboration_records(forged_comments, issue=42)
        self.assertEqual(invites, ())
        self.assertEqual(agreements, ())

        # Real invite + accept for alice->bob, but charlie snuck into assignees.
        real_comments = (
            GitHubIssueComment(100, "alice", forged_invite, "", ""),
            GitHubIssueComment(101, "bob", accept_body, "", ""),
        )
        _, real_agreements = extract_collaboration_records(real_comments, issue=42)
        verified, _, reason = verify_multi_assignee_collaboration(
            ("alice", "bob", "charlie"), real_agreements
        )
        self.assertFalse(verified)
        self.assertIsNotNone(reason)

    def test_survey_issue_classification(self) -> None:
        self.assertEqual(
            classify_survey_issue_ownership([], current_member="alice"),
            {
                "assignees": [],
                "ownership": "unassigned",
                "recommended": False,
                "selectable": True,
            },
        )
        self.assertEqual(
            classify_survey_issue_ownership(["Alice"], current_member="alice"),
            {
                "assignees": ["Alice"],
                "ownership": "current_member",
                "recommended": True,
                "selectable": True,
            },
        )
        self.assertEqual(
            classify_survey_issue_ownership(["bob"], current_member="alice"),
            {
                "assignees": ["bob"],
                "ownership": "occupied",
                "recommended": False,
                "selectable": False,
            },
        )
        collab = classify_survey_issue_ownership(
            ["alice", "bob"], current_member="alice"
        )
        self.assertEqual(collab["ownership"], "collaborating_candidate")
        self.assertTrue(collab["recommended"])
        self.assertTrue(collab["requires_collaboration_verification"])


if __name__ == "__main__":
    unittest.main()
