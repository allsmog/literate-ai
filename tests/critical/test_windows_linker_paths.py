"""Cargo outputs passed to link.exe must stay within 259 characters.

Windows MAX_PATH is 260, including the terminating NUL. link.exe is not
long-path aware, and a longer output fails with LNK1104 before the file
exists. The lengths below are the pytest-xdist temporary directory from
the Windows Python 3.12 shards, plus the directories this repository adds.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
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
from tests.support.fixtures_rust_harness_boundaries import (
    BOUNDARY_EVIDENCE_DIRECTORY,
    BOUNDARY_TEMP_PREFIX,
)
from tests.support.fixtures_rust_own_graph import (
    OWN_GRAPH_EVIDENCE_DIRECTORY,
    OWN_GRAPH_TEMP_PREFIX,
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
    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO refusal control")
    def test_fifo_workspace_key_refuses_without_waiting_for_a_writer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent = root / CARGO_WORKSPACE_DIRECTORY
            parent.mkdir()
            digest = "a" * 64
            key = parent / f"{digest[: CARGO_WORKSPACE_ID_LENGTHS[0]]}.key"
            os.mkfifo(key)
            program = """
import sys
from pathlib import Path
from literate_ai.adapters.lifecycle.standard_cargo import cargo_workspace_paths
from literate_ai.adapters.lifecycle.standard_local import LocalStandardLifecycleError
try:
    cargo_workspace_paths(Path(sys.argv[1]), sys.argv[2])
except LocalStandardLifecycleError as error:
    assert str(error) == 'Cargo workspace key is unsafe', error
else:
    raise AssertionError('FIFO workspace key was admitted')
"""
            result = subprocess.run(
                [sys.executable, "-B", "-c", program, str(root), digest],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(key.is_fifo())
            self.assertEqual(list(parent.iterdir()), [key])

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
            self.assertEqual(first_key.read_text(encoding="utf-8"), first_digest)
            second, second_key = cargo_workspace_paths(root, second_digest)
            self.assertNotEqual(first, second)
            self.assertEqual(first.name, shared)
            self.assertEqual(
                second.name, second_digest[: CARGO_WORKSPACE_ID_LENGTHS[1]]
            )
            self.assertEqual(second_key.read_text(encoding="utf-8"), second_digest)

    def test_concurrent_prefix_claims_receive_distinct_directories(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = "d" * CARGO_WORKSPACE_ID_LENGTHS[0]
            digests = (
                shared + "e" * (64 - len(shared)),
                shared + "f" * (64 - len(shared)),
            )
            barrier = threading.Barrier(2)
            claimed: dict[str, Path] = {}
            errors: list[BaseException] = []

            def claim(digest: str) -> None:
                try:
                    barrier.wait(timeout=5)
                    workspace, key = cargo_workspace_paths(root, digest)
                    if key.read_text(encoding="utf-8") != digest:
                        raise AssertionError(key.read_text(encoding="utf-8"))
                    claimed[digest] = workspace
                except BaseException as exc:
                    errors.append(exc)

            threads = [
                threading.Thread(target=claim, args=(digest,)) for digest in digests
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(len({path for path in claimed.values()}), 2)
            self.assertEqual(set(claimed), set(digests))

    def test_rust_library_targets_fit_a_long_windows_user(self) -> None:
        repository = Path(__file__).resolve().parents[2]
        driver = (
            repository / "src/literate_ai/adapters/standard_project.py"
        ).read_text(encoding="utf-8")
        library_test = (
            repository / "tests/e2e/test_rust_library_test_driver.py"
        ).read_text(encoding="utf-8")
        harness = (
            repository / "tests/support/fixtures_rust_library_harness.py"
        ).read_text(encoding="utf-8")
        execution = (
            repository / "src/literate_ai/adapters/rust_library_harness_execution.py"
        ).read_text(encoding="utf-8")
        self.assertIn('mkdtemp(prefix="litai-library-test-")', driver)
        self.assertIn('prefix="rust library targets "', library_test)
        self.assertIn('prefix="native Rust verifier "', library_test)
        self.assertIn('prefix="native Rust verifier seed "', library_test)
        self.assertIn('name="fixture-library"', library_test)
        self.assertIn('name="litai-library-acceptance"', harness)
        self.assertIn('name="litai-library-acceptance"', execution)
        username = "u" * 30
        # mkdtemp's parent. The directory it creates is the next segment.
        parent = (
            f"C:\\Users\\{username}\\AppData\\Local\\Temp"
            f"\\pytest-of-{username}\\pytest-0\\popen-gw0\\tmp"
        )
        library = _linker_output(
            f"{parent}\\litai-library-test-{_RANDOM}\\target",
            "fixture-library",
            f"fixture_library-{_UNIT}.exe",
        )
        seed = _linker_output(
            f"{parent}\\native Rust verifier seed {_RANDOM}\\target",
            "litai-library-acceptance",
            "litai-library-acceptance.exe",
        )
        stage = _linker_output(
            f"{parent}\\native Rust verifier {_RANDOM}\\stage\\target",
            "litai-library-acceptance",
            "litai-library-acceptance.exe",
        )
        own_graph = _linker_output(
            f"{parent}\\{OWN_GRAPH_TEMP_PREFIX}{_RANDOM}"
            f"\\{OWN_GRAPH_EVIDENCE_DIRECTORY}\\target",
            "litai-library-acceptance",
            "litai-library-acceptance.exe",
        )
        boundary = _linker_output(
            f"{parent}\\{BOUNDARY_TEMP_PREFIX}{_RANDOM}"
            f"\\{BOUNDARY_EVIDENCE_DIRECTORY}\\target",
            "litai-library-acceptance",
            "litai-library-acceptance.exe",
        )
        for path in (library, seed, stage, own_graph, boundary):
            self.assertLessEqual(len(path), _LINKER_PATH_MAX, path)
        # The library driver and the seed already fit. The own-graph and
        # boundary evidence directories are the ones that used to exceed 259.
        self.assertGreater(_LINKER_PATH_MAX - len(own_graph), 20)
        self.assertGreater(_LINKER_PATH_MAX - len(boundary), 20)
