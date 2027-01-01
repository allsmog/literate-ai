"""Unit tests for centralized SSH login_shell and remote POSIX PATH helpers."""

from __future__ import annotations

import unittest

from literate_ai.adapters import ssh_execution, ssh_transport
from literate_ai.adapters.ssh_execution import (
    POSIX_REMOTE_TOOL_PATH_PREFIX,
    uses_posix_login_shell,
)


class SshExecutionHelpersTests(unittest.TestCase):
    def test_uses_posix_login_shell_per_os_family(self) -> None:
        self.assertTrue(uses_posix_login_shell("linux"))
        self.assertTrue(uses_posix_login_shell("macos"))
        self.assertTrue(uses_posix_login_shell("Linux"))
        self.assertTrue(uses_posix_login_shell("MacOS"))
        self.assertFalse(uses_posix_login_shell("freebsd"))
        self.assertFalse(uses_posix_login_shell("FreeBSD"))
        self.assertFalse(uses_posix_login_shell("windows"))
        self.assertFalse(uses_posix_login_shell("Windows"))
        self.assertFalse(uses_posix_login_shell("  freebsd  "))
        self.assertIs(uses_posix_login_shell, ssh_transport.uses_posix_login_shell)

    def test_posix_remote_tool_path_prefix_canonical(self) -> None:
        self.assertEqual(
            POSIX_REMOTE_TOOL_PATH_PREFIX,
            "/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin",
        )
        self.assertIs(
            POSIX_REMOTE_TOOL_PATH_PREFIX,
            ssh_transport.POSIX_REMOTE_TOOL_PATH_PREFIX,
        )
        self.assertIn("POSIX_REMOTE_TOOL_PATH_PREFIX", ssh_execution.__all__)
        self.assertIn("uses_posix_login_shell", ssh_execution.__all__)


if __name__ == "__main__":
    unittest.main()
