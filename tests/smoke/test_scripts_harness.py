"""Unit tests for shared stdlib harness helpers in scripts/_harness.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import _harness, select_ci_profile


class ScriptsHarnessTests(unittest.TestCase):
    def test_atomic_write_json_canonical_and_indented_modes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            canonical_path = root / "nested" / "canonical.json"
            _harness.atomic_write_json(
                canonical_path,
                {"z": 1, "a": "café"},
                canonical=True,
                fsync=True,
            )
            self.assertEqual(
                canonical_path.read_bytes(),
                b'{"a":"caf\xc3\xa9","z":1}\n',
            )
            # No leftover sibling temp files.
            self.assertEqual(
                [p.name for p in canonical_path.parent.iterdir()],
                ["canonical.json"],
            )

            indented_path = root / "indented.json"
            _harness.atomic_write_json(
                indented_path,
                {"b": 2, "a": 1},
                indent=2,
                ensure_ascii=True,
            )
            self.assertEqual(
                json.loads(indented_path.read_text(encoding="utf-8")),
                {"a": 1, "b": 2},
            )
            self.assertIn("\n  ", indented_path.read_text(encoding="utf-8"))

    def test_replace_with_windows_retry_recovers_transient_permission_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.tmp"
            destination = root / "dest.json"
            source.write_text("ok\n", encoding="utf-8")
            original_replace = Path.replace
            attempts = 0

            def flaky_replace(self_path: Path, target: Path) -> Path:
                nonlocal attempts
                attempts += 1
                if attempts < 3:
                    raise PermissionError("transient sharing violation")
                return original_replace(self_path, target)

            with (
                mock.patch.object(Path, "replace", flaky_replace),
                mock.patch.object(_harness.time, "sleep"),
            ):
                _harness.replace_with_windows_retry(
                    source, destination, platform_name="nt"
                )
            self.assertEqual(attempts, 3)
            self.assertEqual(destination.read_text(encoding="utf-8"), "ok\n")

    def test_sanitized_subprocess_environment_strips_python_and_color_vars(
        self,
    ) -> None:
        env = _harness.sanitized_subprocess_environment(
            {
                "PATH": "/usr/bin",
                "PYTHONPATH": "/repo/src",
                "PYTHONHOME": "/bad",
                "PYTHONPYCACHEPREFIX": "/tmp/cache",
                "PYTHONWARNINGS": "error",
                "VIRTUAL_ENV": "/venv",
                "__PYVENV_LAUNCHER__": "/usr/bin/python",
                "FORCE_COLOR": "1",
                "CLICOLOR_FORCE": "1",
                "HTTPS_PROXY": "http://proxy.invalid:8080",
            }
        )
        self.assertEqual(env["PATH"], "/usr/bin")
        self.assertEqual(env["HTTPS_PROXY"], "http://proxy.invalid:8080")
        self.assertEqual(env["NO_COLOR"], "1")
        for stripped in (
            "PYTHONPATH",
            "PYTHONHOME",
            "PYTHONPYCACHEPREFIX",
            "PYTHONWARNINGS",
            "VIRTUAL_ENV",
            "__PYVENV_LAUNCHER__",
            "FORCE_COLOR",
            "CLICOLOR_FORCE",
        ):
            self.assertNotIn(stripped, env)

    def test_normalize_host_platform_and_selected_os_platforms(self) -> None:
        for raw, expected in (
            ("win32", "windows"),
            ("Windows", "windows"),
            ("darwin", "macos"),
            ("Darwin", "macos"),
            ("linux", "linux"),
            ("linux2", "linux"),
            ("Linux", "linux"),
            ("freebsd14", "freebsd"),
            ("FreeBSD", "freebsd"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(_harness.normalize_host_platform(raw), expected)

        self.assertEqual(
            _harness.normalize_host_platform("plan9", default="linux"), "linux"
        )
        with self.assertRaises(ValueError):
            _harness.normalize_host_platform("plan9")

        self.assertEqual(
            _harness.selected_os_platforms(("os.*",)),
            frozenset({"freebsd", "linux", "macos", "windows"}),
        )
        self.assertEqual(
            _harness.selected_os_platforms(
                ("+os-linux", "flavor://literate-ai/os-macos")
            ),
            frozenset({"linux", "macos"}),
        )
        self.assertEqual(
            _harness.selected_os_platforms((), host_system="Darwin"),
            frozenset({"macos"}),
        )
        with self.assertRaisesRegex(ValueError, "unsupported"):
            _harness.selected_os_platforms((), host_system="Plan9")

    def test_fixture_git_argv_and_init_repository(self) -> None:
        argv = _harness.fixture_git_argv("status", "--short")
        self.assertEqual(argv[0], "git")
        self.assertIn("protocol.file.allow=always", argv)
        self.assertIn("commit.gpgsign=false", argv)
        self.assertEqual(argv[-2:], ("status", "--short"))

        calls: list[tuple[tuple[str, ...], Path]] = []

        def fake_git(*args: str, cwd: Path) -> None:
            calls.append((args, cwd))

        repo = Path("/tmp/example-fixture")
        _harness.init_fixture_git_repository(
            repo,
            run_git=fake_git,
            user_name="Harness User",
            user_email="harness@example.invalid",
            branch="main",
        )
        self.assertEqual(
            calls,
            [
                (("init", "-b", "main"), repo),
                (("config", "user.name", "Harness User"), repo),
                (("config", "user.email", "harness@example.invalid"), repo),
            ],
        )

    def test_select_ci_profile_maps_scripts_harness_to_installer_and_wheel_smoke(
        self,
    ) -> None:
        profile = select_ci_profile.classify_profile(
            "pull_request", "main", ("scripts/_harness.py",)
        )
        self.assertTrue(profile["wheel_smoke"])
        self.assertTrue(profile["run_installed_e2e"])

    def test_direct_script_import_without_repo_root_on_pythonpath(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        env = {
            **os.environ,
            "PYTHONPATH": str(repo_root / "src"),
        }
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; sys.path.insert(0, sys.argv[1]); "
                    "import wheel_smoke, fanout_samples; print('ok')"
                ),
                str(repo_root / "scripts"),
            ],
            cwd=str(repo_root / "scripts"),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
