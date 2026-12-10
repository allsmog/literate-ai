"""Source-test child CLI checkout binding and installed-wheel isolation tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import venv
from pathlib import Path

from tests.support.native_repository import cli_subprocess_environment

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _write_fake_package(package_parent: Path, origin_marker: str) -> Path:
    package = package_parent / "literate_ai"
    cli = package / "cli"
    cli.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text(
        f'ORIGIN = "{origin_marker}"\n', encoding="utf-8"
    )
    (cli / "__init__.py").write_text("", encoding="utf-8")
    (cli / "__main__.py").write_text(
        "import json, literate_ai\n"
        "payload = {'origin': literate_ai.ORIGIN, 'file': literate_ai.__file__}\n"
        "print(json.dumps(payload))\n",
        encoding="utf-8",
    )
    return package / "__init__.py"


def _venv_python(env_root: Path) -> Path:
    if os.name == "nt":
        return env_root / "Scripts" / "python.exe"
    return env_root / "bin" / "python"


def _venv_site_packages(python: Path) -> Path:
    output = subprocess.run(
        [
            str(python),
            "-c",
            "import sysconfig; print(sysconfig.get_path('purelib'))",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()
    return Path(output).resolve()


class NativeRepositoryCliBindingTests(unittest.TestCase):
    def test_reused_mismatched_editable_venv_binds_child_to_target_checkout(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout_a = root / "worktree-a"
            checkout_b = root / "worktree-b"
            consumer = root / "consumer"
            consumer.mkdir()
            for checkout, marker in (
                (checkout_a, "checkout-a"),
                (checkout_b, "checkout-b"),
            ):
                checkout.mkdir(parents=True, exist_ok=True)
                (checkout / "pyproject.toml").write_text(
                    "[project]\nname = 'literate-ai'\n", encoding="utf-8"
                )
                _write_fake_package(checkout / "src", marker)

            env_root = root / "reused-venv"
            venv.EnvBuilder(with_pip=False, symlinks=os.name != "nt").create(env_root)
            python = _venv_python(env_root)
            site_packages = _venv_site_packages(python)
            (site_packages / "__editable__.literate_ai.pth").write_text(
                f"{checkout_b / 'src'}\n", encoding="utf-8"
            )

            # Control: raw relative PYTHONPATH=src after cwd changes to consumer
            # falls through to the mismatched editable .pth (checkout-b).
            raw_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {
                "PYTHONPATH": "src"
            }
            leaked = json.loads(
                subprocess.run(
                    [str(python), "-m", "literate_ai.cli"],
                    cwd=consumer,
                    env=raw_env,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                ).stdout
            )
            self.assertEqual(leaked["origin"], "checkout-b")

            # Fix: resolving the source-test environment in worktree-a binds the
            # child CLI running in consumer to checkout-a, overriding the .pth.
            bound_env = cli_subprocess_environment(
                raw_env,
                base_cwd=checkout_a,
                imported_package_file=checkout_a
                / "src"
                / "literate_ai"
                / "__init__.py",
                checkout_source_root=checkout_a / "src",
            )
            bound = json.loads(
                subprocess.run(
                    [str(python), "-m", "literate_ai.cli"],
                    cwd=consumer,
                    env=bound_env,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                ).stdout
            )
            self.assertEqual(bound["origin"], "checkout-a")
            self.assertTrue(
                Path(bound["file"]).resolve().is_relative_to(checkout_a / "src")
            )

    def test_mismatched_editable_origin_without_pythonpath_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout_a = root / "worktree-a"
            checkout_b = root / "worktree-b"
            for checkout, marker in (
                (checkout_a, "checkout-a"),
                (checkout_b, "checkout-b"),
            ):
                checkout.mkdir(parents=True, exist_ok=True)
                (checkout / "pyproject.toml").write_text(
                    "[project]\nname = 'literate-ai'\n", encoding="utf-8"
                )
                _write_fake_package(checkout / "src", marker)

            with self.assertRaises(RuntimeError) as raised:
                cli_subprocess_environment(
                    {},
                    base_cwd=checkout_a,
                    imported_package_file=(
                        checkout_b / "src" / "literate_ai" / "__init__.py"
                    ),
                    checkout_source_root=checkout_a / "src",
                )
            self.assertIn("different editable checkout", str(raised.exception))

    def test_installed_wheel_mode_preserves_isolated_imports(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            consumer = root / "consumer"
            consumer.mkdir()
            env_root = root / "installed-venv"
            venv.EnvBuilder(with_pip=False, symlinks=os.name != "nt").create(env_root)
            python = _venv_python(env_root)
            site_packages = _venv_site_packages(python)
            installed_init = _write_fake_package(site_packages, "installed-wheel")

            clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            bound_env = cli_subprocess_environment(
                clean_env,
                base_cwd=consumer,
                imported_package_file=installed_init,
            )
            self.assertNotIn("PYTHONPATH", bound_env)
            installed = json.loads(
                subprocess.run(
                    [str(python), "-m", "literate_ai.cli"],
                    cwd=consumer,
                    env=bound_env,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                ).stdout
            )
            self.assertEqual(installed["origin"], "installed-wheel")
            self.assertTrue(
                Path(installed["file"]).resolve().is_relative_to(site_packages)
            )

    def test_checkpointed_unittest_runner_exports_absolute_source_pythonpath(
        self,
    ) -> None:
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {
            "PYTHONPATH": "src"
        }
        output = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import os, scripts.run_checkpointed_unittests; "
                    "print(os.environ['PYTHONPATH'])"
                ),
            ],
            cwd=_REPO_ROOT,
            env=env,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout.strip()
        entries = output.split(os.pathsep)
        self.assertTrue(all(Path(entry).is_absolute() for entry in entries))
        self.assertEqual(entries[0], str((_REPO_ROOT / "src").resolve()))


if __name__ == "__main__":
    unittest.main()
