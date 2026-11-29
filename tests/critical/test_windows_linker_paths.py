"""Cargo outputs passed to link.exe must stay within 259 characters.

Windows MAX_PATH is 260, including the terminating NUL. link.exe is not
long-path aware, and a longer output fails with LNK1104 before the file
exists. The lengths below are the pytest-xdist temporary directory from
the Windows Python 3.12 shards, plus the directories this repository adds.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from literate_ai.adapters.harness_inventory import (
    CONVERT_BASELINE_PREFIX,
    CONVERT_SOURCE_DIRECTORY,
    CONVERT_WRAPPER_PREFIX,
)
from literate_ai.adapters.lifecycle.standard_cargo import (
    CARGO_STAGING_DIRECTORY,
    CARGO_TARGET_DIRECTORY,
    CARGO_WORKSPACE_DIRECTORY,
    CARGO_WORKSPACE_ID_LENGTHS,
    cargo_workspace_paths,
)

_LINKER_PATH_MAX = 259
_UNIT = "0848bbd86b368700"
# tempfile.mkdtemp appends eight random characters to the prefix.
_RANDOM = "x" * 8


def _pytest_xdist_root(username: str) -> str:
    return (
        f"C:\\Users\\{username}\\AppData\\Local\\Temp"
        f"\\pytest-of-{username}\\pytest-0\\popen-gw0\\tmp\\tmp{_RANDOM}"
    )


def _linker_output(target: str, package: str, artifact: str) -> str:
    return f"{target}\\debug\\build\\{package}\\{_UNIT}\\out\\{artifact}"


class WindowsLinkerPathTests(unittest.TestCase):
    def test_convert_baseline_and_cargo_workspace_fit_a_long_windows_user(self) -> None:
        self.assertEqual(len(CONVERT_BASELINE_PREFIX), len(CONVERT_WRAPPER_PREFIX))
        username = "u" * 30
        root = _pytest_xdist_root(username)
        baseline = (
            f"{root}\\proj\\{CONVERT_BASELINE_PREFIX}{_RANDOM}"
            f"\\{CONVERT_SOURCE_DIRECTORY}\\target"
        )
        adoption = _linker_output(
            baseline,
            "adoption",
            f"adoption-{_UNIT}.exe",
        )
        short = "f" * CARGO_WORKSPACE_ID_LENGTHS[0]
        cargo_target = (
            f"{root}\\objects\\{CARGO_WORKSPACE_DIRECTORY}\\{short}"
            f"\\{CARGO_STAGING_DIRECTORY}\\{CARGO_TARGET_DIRECTORY}"
        )
        lifecycle = _linker_output(cargo_target, "fixture", "litai_artifact.exe")
        self.assertLessEqual(len(adoption), _LINKER_PATH_MAX, adoption)
        self.assertLessEqual(len(lifecycle), _LINKER_PATH_MAX, lifecycle)
        self.assertGreater(_LINKER_PATH_MAX - len(adoption), 20)
        self.assertGreater(_LINKER_PATH_MAX - len(lifecycle), 20)

    def test_short_workspace_ids_keep_distinct_digests_apart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = "a" * CARGO_WORKSPACE_ID_LENGTHS[0]
            first_digest = shared + "b" * (64 - len(shared))
            second_digest = shared + "c" * (64 - len(shared))
            first, first_key = cargo_workspace_paths(root, first_digest)
            first_key.write_text(first_digest, encoding="utf-8")
            second, _second_key = cargo_workspace_paths(root, second_digest)
            self.assertNotEqual(first, second)
            self.assertEqual(first.name, shared)
