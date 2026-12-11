"""End-to-end CLI tests for ADR 0064 GitHub issue work ownership with mocked gh."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.support.fixtures_test_project_cli import invoke

ROOT = Path(__file__).resolve().parents[2]

_FAKE_GH_SCRIPT = r"""#!{python}
import json
import os
import sys
from pathlib import Path

state_path = Path(os.environ["FAKE_GH_STATE"])
state = json.loads(state_path.read_text(encoding="utf-8"))
login = os.environ["FAKE_GH_LOGIN"]
args = sys.argv[1:]

def save():
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

if args[:2] == ["pr", "list"]:
    print(json.dumps(state.get("prs", [])))
    sys.exit(0)

if args[:2] == ["issue", "list"]:
    open_issues = [
        {
            "number": item["number"],
            "title": item["title"],
            "url": item["html_url"],
            "assignees": item["assignees"],
        }
        for item in state["issues"].values()
        if item["state"] == "open"
    ]
    print(json.dumps(open_issues))
    sys.exit(0)

if args[:1] == ["api"]:
    method = "GET"
    endpoint = None
    read_stdin = False
    i = 1
    while i < len(args):
        tok = args[i]
        if tok == "--hostname":
            i += 2
            continue
        if tok == "--method":
            method = args[i + 1]
            i += 2
            continue
        if tok == "--input":
            read_stdin = args[i + 1] == "-"
            i += 2
            continue
        endpoint = tok
        i += 1
    body = json.loads(sys.stdin.read()) if read_stdin else None
    if method == "GET" and endpoint == "user":
        print(json.dumps({"login": login}))
        sys.exit(0)
    base = endpoint.split("?", 1)[0]
    parts = base.split("/")
    num = parts[4]
    if num not in state["issues"]:
        sys.stderr.write("Not Found\n")
        sys.exit(1)
    issue = state["issues"][num]
    if len(parts) == 5 and method == "GET":
        print(json.dumps(issue))
        sys.exit(0)
    if len(parts) == 6 and parts[5] == "assignees":
        if method == "POST":
            race = state.get("inject_race_assignee")
            existing = {a["login"].casefold() for a in issue["assignees"]}
            for user in body["assignees"]:
                if user.casefold() not in existing:
                    issue["assignees"].append({"login": user})
                    existing.add(user.casefold())
            if race and race.casefold() not in existing:
                issue["assignees"].append({"login": race})
                state["inject_race_assignee"] = None
            save()
            print(json.dumps(issue))
            sys.exit(0)
        if method == "DELETE":
            remove_cf = {u.casefold() for u in body["assignees"]}
            issue["assignees"] = [
                a for a in issue["assignees"] if a["login"].casefold() not in remove_cf
            ]
            save()
            print(json.dumps(issue))
            sys.exit(0)
    if len(parts) == 6 and parts[5] == "comments":
        comments = state["comments"].setdefault(num, [])
        if method == "GET":
            query = endpoint.split("?", 1)[1] if "?" in endpoint else ""
            params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
            per_page = int(params.get("per_page", "100"))
            page = int(params.get("page", "1"))
            start = (page - 1) * per_page
            print(json.dumps(comments[start : start + per_page]))
            sys.exit(0)
        if method == "POST":
            state["next_comment_id"] += 1
            cid = state["next_comment_id"]
            created = {
                "id": cid,
                "user": {"login": login},
                "body": body["body"],
                "html_url": f"{issue['html_url']}#issuecomment-{cid}",
            }
            comments.append(created)
            save()
            print(json.dumps(created))
            sys.exit(0)

sys.stderr.write(f"unsupported gh invocation: {args}\n")
sys.exit(2)
"""


def _git(root: Path, *arguments: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "e2e-test",
        "GIT_AUTHOR_EMAIL": "e2e-test@example.invalid",
        "GIT_COMMITTER_NAME": "e2e-test",
        "GIT_COMMITTER_EMAIL": "e2e-test@example.invalid",
    }
    subprocess.run(
        ("git", "-C", str(root), *arguments),
        check=True,
        capture_output=True,
        env=env,
    )


class IssueWorkEndToEndCliTests(unittest.TestCase):
    def _setup_fixture(
        self, tmp: Path, *, remote_url: str = "https://github.com/org/repo.git"
    ) -> tuple[Path, Path, dict[str, str]]:
        repo = tmp / "project"
        repo.mkdir()
        _git(repo, "init", "--quiet", "-b", "main")
        (repo / "README.md").write_text("demo\n", encoding="utf-8")
        _git(repo, "add", "README.md")
        _git(repo, "commit", "-q", "-m", "initial")
        _git(repo, "remote", "add", "origin", remote_url)

        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        gh_path = bin_dir / "gh"
        gh_path.write_text(
            _FAKE_GH_SCRIPT.replace("{python}", sys.executable),
            encoding="utf-8",
        )
        gh_path.chmod(
            gh_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        )

        state_path = tmp / "github-state.json"
        state_path.write_text(
            json.dumps(
                {
                    "next_comment_id": 200,
                    "inject_race_assignee": None,
                    "prs": [],
                    "issues": {
                        "42": {
                            "number": 42,
                            "state": "open",
                            "title": "Implement assignee ownership",
                            "html_url": "https://github.com/org/repo/issues/42",
                            "assignees": [],
                        },
                        "43": {
                            "number": 43,
                            "state": "open",
                            "title": "Concurrent race issue",
                            "html_url": "https://github.com/org/repo/issues/43",
                            "assignees": [],
                        },
                    },
                    "comments": {},
                }
            ),
            encoding="utf-8",
        )
        env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "FAKE_GH_STATE": str(state_path),
            "FAKE_GH_LOGIN": "alice",
        }
        return repo, state_path, env

    def test_full_cross_session_claim_resume_collab_handoff_relinquish_and_race(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo, state_path, env = self._setup_fixture(Path(directory))

            # 1. Start-of-cycle survey shows #42 as selectable (unassigned).
            with mock.patch.dict(os.environ, env, clear=True):
                code, survey1 = invoke(
                    "project", "peer-work", "survey", str(repo), "--when", "start"
                )
            self.assertEqual(code, 0, survey1)
            self.assertEqual(survey1["result"]["authenticated_account"], "alice")
            self.assertEqual(survey1["result"]["recommended_issues"], [])
            self.assertEqual(
                [i["number"] for i in survey1["result"]["selectable_issues"]],
                [42, 43],
            )

            # 2. Claim #42 as alice with --authorize-external-write.
            with mock.patch.dict(os.environ, env, clear=True):
                code, claimed = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "42",
                    "--action",
                    "start",
                    "--authorize-external-write",
                )
            self.assertEqual(code, 0, claimed)
            self.assertEqual(claimed["result"]["outcome"], "claimed")
            self.assertEqual(claimed["result"]["assignees"], ["alice"])
            self.assertTrue(claimed["result"]["mutated"])

            # 3. Fresh session: survey recommends #42; start resumes without rewriting.
            with mock.patch.dict(os.environ, env, clear=True):
                code, survey2 = invoke(
                    "project", "peer-work", "survey", str(repo), "--when", "start"
                )
                self.assertEqual(code, 0, survey2)
                self.assertEqual(
                    [i["number"] for i in survey2["result"]["recommended_issues"]],
                    [42],
                )
                code, resumed = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "42",
                    "--action",
                    "start",
                )
                self.assertEqual(code, 0, resumed)
                self.assertEqual(resumed["result"]["outcome"], "resumed")
                self.assertFalse(resumed["result"]["mutated"])

            # 4. Another member (bob) sees #42 as occupied and is refused claim.
            bob_env = {**env, "FAKE_GH_LOGIN": "bob"}
            with mock.patch.dict(os.environ, bob_env, clear=True):
                code, bob_survey = invoke(
                    "project", "peer-work", "survey", str(repo), "--when", "start"
                )
                self.assertEqual(code, 0, bob_survey)
                self.assertEqual(
                    [i["number"] for i in bob_survey["result"]["occupied_issues"]],
                    [42],
                )
                self.assertNotIn(
                    42,
                    [i["number"] for i in bob_survey["result"]["selectable_issues"]],
                )
                code, bob_claim = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "42",
                    "--action",
                    "start",
                    "--authorize-external-write",
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(
                    bob_claim["error"]["code"], "project.issue_work_occupied"
                )

            # 5. Collaboration: alice invites bob, bob accepts -> both pass verify.
            with mock.patch.dict(os.environ, env, clear=True):
                code, invite = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "42",
                    "--action",
                    "invite",
                    "--collaborator",
                    "bob",
                    "--authorize-external-write",
                )
                self.assertEqual(code, 0, invite)
                self.assertEqual(invite["result"]["outcome"], "invited")

            with mock.patch.dict(os.environ, bob_env, clear=True):
                code, accept = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "42",
                    "--action",
                    "accept",
                    "--authorize-external-write",
                )
                self.assertEqual(code, 0, accept)
                self.assertEqual(accept["result"]["ownership_status"], "collaborating")
                self.assertEqual(accept["result"]["assignees"], ["alice", "bob"])

                code, bob_verify = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "42",
                    "--action",
                    "verify",
                )
                self.assertEqual(code, 0, bob_verify)
                self.assertTrue(bob_verify["result"]["permitted_to_work"])

            # 6. Handoff: alice hands off to charlie while preserving bob.
            with mock.patch.dict(os.environ, env, clear=True):
                code, handoff = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "42",
                    "--action",
                    "handoff",
                    "--to",
                    "charlie",
                    "--authorize-external-write",
                )
                self.assertEqual(code, 0, handoff)
                self.assertEqual(handoff["result"]["assignees"], ["bob", "charlie"])

                # Pre-PR recheck by alice now fails closed because ownership moved!
                code, alice_recheck = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "42",
                    "--action",
                    "verify",
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(
                    alice_recheck["error"]["code"], "project.issue_work_occupied"
                )

            # 7. Relinquish: charlie relinquishes, leaving bob intact.
            charlie_env = {**env, "FAKE_GH_LOGIN": "charlie"}
            with mock.patch.dict(os.environ, charlie_env, clear=True):
                code, relinquish = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "42",
                    "--action",
                    "relinquish",
                    "--authorize-external-write",
                )
                self.assertEqual(code, 0, relinquish)
                self.assertEqual(relinquish["result"]["assignees"], ["bob"])

            # 8. Concurrent race on #43 fails closed with conflict.
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["inject_race_assignee"] = "rival"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            with mock.patch.dict(os.environ, env, clear=True):
                code, raced = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "43",
                    "--action",
                    "start",
                    "--authorize-external-write",
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(raced["error"]["code"], "project.issue_work_conflict")

    def test_gitlab_project_reports_unsupported_and_skills_stay_in_sync(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo, _state, env = self._setup_fixture(
                Path(directory),
                remote_url="https://gitlab.example.test/team/project.git",
            )
            with mock.patch.dict(os.environ, env, clear=True):
                code, err = invoke(
                    "project",
                    "peer-work",
                    "issue-work",
                    str(repo),
                    "--issue",
                    "42",
                    "--action",
                    "check",
                )
            self.assertNotEqual(code, 0)
            self.assertEqual(
                err["error"]["code"], "project.issue_work_forge_unsupported"
            )

        for relative in (
            Path("develop-in-production-workflow/staging/dev/SKILL.md"),
            Path("develop-in-production-workflow/staging/dev/land/SKILL.md"),
            Path(
                "develop-in-production-workflow/staging/dev/survey-peer-work/SKILL.md"
            ),
        ):
            canonical = (ROOT / "skills" / "agent" / relative).read_text(
                encoding="utf-8"
            )
            template = (
                ROOT
                / "src"
                / "literate_ai"
                / "project_template"
                / "skills"
                / "agent"
                / relative
            ).read_text(encoding="utf-8")
            self.assertEqual(canonical, template)
            self.assertIn("peer-work issue-work", canonical)


if __name__ == "__main__":
    unittest.main()
