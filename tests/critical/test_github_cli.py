"""Unit tests for the unified non-TCB GitHub CLI adapter (F-06)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters._github_cli import (
    GitHubCliError,
    github_cli_environment,
    parse_github_json,
    run_gh,
    run_gh_json,
)
from literate_ai.adapters.builders._errors import BuildError
from literate_ai.adapters.builders._process import BoundedProcessResult


class GitHubCliAdapterTests(unittest.TestCase):
    def test_environment_sets_non_interactive_and_scrubs_git_vars_case_insensitively(
        self,
    ) -> None:
        source = {
            "PATH": "/usr/bin",
            "GH_HOST": "enterprise.example.invalid",
            "GH_TOKEN": "token-value",
            "GIT_DIR": "/tmp/fake",
            "git_dir": "/tmp/lower",
            "Git_Work_Tree": "/tmp/mixed",
            "GIT_INDEX_FILE": "/tmp/idx",
            "GIT_SSH_COMMAND": "evil",
        }
        env = github_cli_environment(environ=source)
        self.assertEqual(env["GH_PROMPT_DISABLED"], "1")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GCM_INTERACTIVE"], "Never")
        self.assertEqual(env["GH_HOST"], "enterprise.example.invalid")
        self.assertEqual(env["GH_TOKEN"], "token-value")
        for forbidden in (
            "GIT_DIR",
            "git_dir",
            "Git_Work_Tree",
            "GIT_INDEX_FILE",
            "GIT_SSH_COMMAND",
        ):
            self.assertNotIn(forbidden, env)

    def test_windows_resolves_gh_via_shutil_which(self) -> None:
        captured: list[list[str]] = []

        def fake_execute(command, **kwargs):
            captured.append(list(command))
            return BoundedProcessResult(returncode=0, stdout=b"{}", stderr=b"")

        with (
            patch.object(os, "name", "nt"),
            patch(
                "literate_ai.adapters._github_cli.shutil.which",
                return_value=r"C:\Tools\gh.cmd",
            ),
        ):
            run_gh(("api", "user"), execute=fake_execute)
        with (
            patch.object(os, "name", "nt"),
            patch(
                "literate_ai.adapters._github_cli.shutil.which",
                return_value=r"C:\Program Files\GitHub CLI\gh.EXE",
            ),
        ):
            run_gh(("api", "user"), execute=fake_execute)
        self.assertEqual(
            captured,
            [
                [r"C:\Tools\gh.cmd", "api", "user"],
                ["gh", "api", "user"],
            ],
        )

    def test_parse_github_json_rejects_duplicate_keys_and_non_utf8(self) -> None:
        self.assertEqual(
            parse_github_json(b'{"a": 1, "b": [2, 3]}'),
            {"a": 1, "b": [2, 3]},
        )
        with self.assertRaises(GitHubCliError) as dup:
            parse_github_json(b'{"id": 1, "id": 2}')
        self.assertEqual(dup.exception.code, "invalid")

        with self.assertRaises(GitHubCliError) as bad_utf8:
            parse_github_json(b"\xff\xfe")
        self.assertEqual(bad_utf8.exception.code, "invalid")

        with self.assertRaises(GitHubCliError) as malformed:
            parse_github_json(b"{not-json")
        self.assertEqual(malformed.exception.code, "invalid")

    def test_run_gh_json_404_handling(self) -> None:
        def fake_404(command, **kwargs):
            return BoundedProcessResult(
                returncode=1,
                stdout=b"",
                stderr=b"gh: Not Found (HTTP 404)\n",
            )

        self.assertIsNone(
            run_gh_json(
                ("api", "repos/o/r/releases/latest"),
                allow_404=True,
                execute=fake_404,
            )
        )
        with self.assertRaises(GitHubCliError) as raised:
            run_gh_json(
                ("api", "repos/o/r/releases/latest"),
                allow_404=False,
                execute=fake_404,
            )
        self.assertEqual(raised.exception.code, "not_found")
        self.assertEqual(raised.exception.returncode, 1)
        self.assertIn("HTTP 404", raised.exception.stderr_excerpt)

    def test_rate_limit_and_http_error_classification(self) -> None:
        cases = (
            (b"gh: API rate limit exceeded for user (HTTP 403)\n", "rate_limited"),
            (
                b"gh: You have exceeded a secondary rate limit (HTTP 403)\n",
                "rate_limited",
            ),
            (b"gh: Too Many Requests (HTTP 429)\n", "rate_limited"),
            (b"gh: Internal Server Error (HTTP 500)\n", "http_error"),
            (b"gh: Bad Gateway (HTTP 502)\n", "http_error"),
            (b"gh: authentication required\n", "unavailable"),
        )
        for stderr, expected_code in cases:
            with self.subTest(expected_code=expected_code, stderr=stderr):
                with self.assertRaises(GitHubCliError) as raised:
                    run_gh(
                        ("api", "user"),
                        execute=lambda cmd, stderr=stderr, **kw: BoundedProcessResult(
                            returncode=1, stdout=b"", stderr=stderr
                        ),
                    )
                self.assertEqual(raised.exception.code, expected_code)
                self.assertEqual(raised.exception.returncode, 1)

    def test_output_limit_and_timeout_classification(self) -> None:
        def raise_output_limit(command, **kwargs):
            raise BuildError("github_cli_output_limit", "exceeded")

        with self.assertRaises(GitHubCliError) as out_err:
            run_gh(("api", "user"), execute=raise_output_limit)
        self.assertEqual(out_err.exception.code, "invalid")

        def raise_timeout(command, **kwargs):
            raise BuildError("github_cli_timeout", "timed out")

        with self.assertRaises(GitHubCliError) as timeout_err:
            run_gh(("api", "user"), execute=raise_timeout)
        self.assertEqual(timeout_err.exception.code, "timeout")

    def test_real_bounded_process_enforces_output_limit(self) -> None:
        with patch(
            "literate_ai.adapters._github_cli._resolve_gh_command",
            return_value=[sys.executable, "-c", "print('x' * 4096)"],
        ):
            with self.assertRaises(GitHubCliError) as raised:
                run_gh(
                    ("api", "user"),
                    cwd=Path.cwd(),
                    stdout_limit_bytes=128,
                    timeout_seconds=10,
                )
        self.assertEqual(raised.exception.code, "invalid")


if __name__ == "__main__":
    unittest.main()
