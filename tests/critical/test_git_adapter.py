"""Unit tests for the unified leaf Git adapter (F-03)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters._git import (
    GIT_SCOPE_OVERRIDE_VARS,
    BoundedProcessResult,
    BuildError,
    ambient_git_scope_overrides,
    run_git,
    sanitized_git_environment,
)


class GitAdapterTests(unittest.TestCase):
    def test_ambient_git_scope_overrides_detects_case_insensitive_vars(self) -> None:
        self.assertEqual(ambient_git_scope_overrides({"PATH": "/usr/bin"}), ())
        detected = ambient_git_scope_overrides(
            {
                "PATH": "/usr/bin",
                "git_dir": "/tmp/override",
                "Git_Work_Tree": "/tmp/tree",
                "GIT_INDEX_FILE": "/tmp/index",
                "GIT_TERMINAL_PROMPT": "0",
            }
        )
        self.assertEqual(detected, ("GIT_INDEX_FILE", "Git_Work_Tree", "git_dir"))
        self.assertEqual(
            GIT_SCOPE_OVERRIDE_VARS,
            frozenset(
                {
                    "GIT_DIR",
                    "GIT_WORK_TREE",
                    "GIT_COMMON_DIR",
                    "GIT_INDEX_FILE",
                    "GIT_OBJECT_DIRECTORY",
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                }
            ),
        )

    def test_sanitized_git_environment_scrubs_git_vars_case_insensitively(self) -> None:
        source = {
            "PATH": "/usr/bin",
            "HOME": "/home/test",
            "git_dir": "/tmp/lower",
            "GIT_WORK_TREE": "/tmp/work",
            "Git_Config_Parameters": "'core.sshCommand=evil'",
            "GIT_SSH_COMMAND": "ssh -i /key",
            "GIT_ASKPASS": "/bin/askpass",
            "GIT_CONFIG_GLOBAL": "/home/test/.gitconfig",
        }
        strict = sanitized_git_environment(environ=source)
        self.assertEqual(strict["PATH"], "/usr/bin")
        self.assertEqual(strict["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(strict["GCM_INTERACTIVE"], "Never")
        self.assertEqual(strict["GIT_NO_REPLACE_OBJECTS"], "1")
        self.assertEqual(strict["GIT_NO_LAZY_FETCH"], "1")
        self.assertEqual(strict["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(strict["GIT_CONFIG_SYSTEM"], os.devnull)
        self.assertEqual(strict["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(strict["GIT_ATTR_NOSYSTEM"], "1")
        self.assertEqual(strict["GIT_OPTIONAL_LOCKS"], "0")
        self.assertEqual(strict["GIT_ALLOW_PROTOCOL"], "")
        for stripped in (
            "git_dir",
            "GIT_WORK_TREE",
            "Git_Config_Parameters",
            "GIT_SSH_COMMAND",
            "GIT_ASKPASS",
        ):
            self.assertNotIn(stripped, strict)

    def test_sanitized_git_environment_transport_and_user_config_modes(self) -> None:
        source = {
            "PATH": "/usr/bin",
            "git_dir": "/tmp/lower",
            "GIT_SSH_COMMAND": "ssh -i /key",
            "GIT_ASKPASS": "/bin/askpass",
            "GIT_CONFIG_GLOBAL": "/home/test/.gitconfig",
            "GIT_CONFIG_PARAMETERS": "'core.fsmonitor=evil'",
        }
        transport = sanitized_git_environment(
            allow_transport=True,
            allow_user_config=True,
            allowed_protocols="ssh:https",
            read_only=False,
            extra={"GIT_AUTHOR_NAME": "Release Bot"},
            environ=source,
        )
        self.assertEqual(transport["GIT_SSH_COMMAND"], "ssh -i /key")
        self.assertEqual(transport["GIT_ASKPASS"], "/bin/askpass")
        self.assertEqual(transport["GIT_CONFIG_GLOBAL"], "/home/test/.gitconfig")
        self.assertEqual(transport["GIT_ALLOW_PROTOCOL"], "ssh:https")
        self.assertEqual(transport["GIT_AUTHOR_NAME"], "Release Bot")
        self.assertNotIn("GIT_CONFIG_NOSYSTEM", transport)
        self.assertNotIn("GIT_CONFIG_SYSTEM", transport)
        self.assertNotIn("GIT_OPTIONAL_LOCKS", transport)
        self.assertEqual(transport["GIT_NO_LAZY_FETCH"], "1")
        self.assertNotIn("git_dir", transport)
        self.assertNotIn("GIT_CONFIG_PARAMETERS", transport)

        lazy = sanitized_git_environment(
            allow_transport=True,
            allow_lazy_fetch=True,
            environ=source,
        )
        self.assertNotIn("GIT_NO_LAZY_FETCH", lazy)

    def test_run_git_adds_hardening_flags_and_windows_longpaths(self) -> None:
        captured: list[list[str]] = []

        def fake_execute(command, **kwargs):
            captured.append(list(command))
            return BoundedProcessResult(returncode=0, stdout=b"ok\n", stderr=b"")

        root = Path("/tmp/example")
        with patch.object(os, "name", "nt"):
            run_git(
                root,
                "status",
                "--porcelain",
                read_only=True,
                disable_attributes=True,
                execute=fake_execute,
            )

        command = captured[0]
        self.assertEqual(command[:3], ["git", "--no-pager", "--no-optional-locks"])
        self.assertIn("core.longpaths=true", command)
        self.assertIn("core.fsmonitor=false", command)
        self.assertIn(f"core.hooksPath={os.devnull}", command)
        self.assertIn(f"core.attributesFile={os.devnull}", command)
        self.assertEqual(command[-4:], ["-C", str(root), "status", "--porcelain"])

    def test_run_git_enforces_timeout_and_tree_kill(self) -> None:
        def sleep_runner(command, **kwargs):
            from literate_ai.adapters.builders._process import run_bounded_process

            return run_bounded_process(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                **kwargs,
            )

        with self.assertRaises(BuildError) as raised:
            run_git(
                None,
                "status",
                timeout_seconds=0.2,
                poll_interval_seconds=0.05,
                error_prefix="test_git_timeout",
                execute=sleep_runner,
            )
        self.assertEqual(raised.exception.code, "test_git_timeout_timeout")


if __name__ == "__main__":
    unittest.main()
