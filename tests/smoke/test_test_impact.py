"""Tests for dependency-closure pinning, pin caching, impact planning, and CLI."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from literate_ai.cli.dispatch import _parser
from literate_ai.cli.dispatch import main as cli_main
from literate_ai.test_impact import (
    BASELINE_CONTRACT_MODULES,
    DependencyChainImpactAnalyzer,
    TestPinCache,
    classify_planes,
    compute_test_module_pin,
    plan_test_impact,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_mini_repo(root: Path) -> Path:
    """Create a minimal multi-module Python repository with transitive imports."""

    (root / "src" / "demo").mkdir(parents=True)
    (root / "tests").mkdir(parents=True)
    (root / "src" / "demo" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "demo" / "leaf.py").write_text(
        "VALUE = 1\n\ndef compute() -> int:\n    return VALUE\n",
        encoding="utf-8",
    )
    (root / "src" / "demo" / "mid.py").write_text(
        "from demo.leaf import compute\n\n"
        "def doubled() -> int:\n"
        "    return compute() * 2\n",
        encoding="utf-8",
    )
    (root / "src" / "demo" / "unrelated.py").write_text(
        "def other() -> str:\n    return 'unchanged'\n",
        encoding="utf-8",
    )
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "test_mid.py").write_text(
        "import unittest\n"
        "from demo.mid import doubled\n\n"
        "class MidTests(unittest.TestCase):\n"
        "    def test_doubled(self) -> None:\n"
        "        self.assertEqual(doubled(), 2)\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_unrelated.py").write_text(
        "import unittest\n"
        "from demo.unrelated import other\n\n"
        "class UnrelatedTests(unittest.TestCase):\n"
        "    def test_other(self) -> None:\n"
        "        self.assertEqual(other(), 'unchanged')\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_extra_a.py").write_text(
        "import unittest\n\n"
        "class ExtraATests(unittest.TestCase):\n"
        "    def test_ok(self) -> None:\n"
        "        self.assertTrue(True)\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_extra_b.py").write_text(
        "import unittest\n\n"
        "class ExtraBTests(unittest.TestCase):\n"
        "    def test_ok(self) -> None:\n"
        "        self.assertTrue(True)\n",
        encoding="utf-8",
    )
    return root


class DependencyClosurePinningTests(unittest.TestCase):
    def test_pin_stable_across_unrelated_edit_and_invalidated_by_transitive_edit(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = _make_mini_repo(Path(raw) / "mini")
            pin_mid_initial = compute_test_module_pin(
                repo, "tests.test_mid", include_input_paths=True
            )
            pin_unrelated_initial = compute_test_module_pin(
                repo, "tests.test_unrelated", include_input_paths=True
            )
            self.assertIn("src/demo/leaf.py", pin_mid_initial.inputs)
            self.assertIn("src/demo/mid.py", pin_mid_initial.inputs)
            self.assertNotIn("src/demo/unrelated.py", pin_mid_initial.inputs)
            self.assertNotIn("src/demo/leaf.py", pin_unrelated_initial.inputs)

            # Editing unrelated.py must NOT invalidate tests.test_mid's pin.
            (repo / "src" / "demo" / "unrelated.py").write_text(
                "def other() -> str:\n    return 'modified'\n",
                encoding="utf-8",
            )
            pin_mid_after_unrelated = compute_test_module_pin(repo, "tests.test_mid")
            pin_unrelated_after = compute_test_module_pin(repo, "tests.test_unrelated")
            self.assertEqual(
                pin_mid_initial.pin_digest, pin_mid_after_unrelated.pin_digest
            )
            self.assertNotEqual(
                pin_unrelated_initial.pin_digest, pin_unrelated_after.pin_digest
            )

            # Editing transitive dependency leaf.py MUST invalidate tests.test_mid's pin
            # while leaving tests.test_unrelated's pin identical.
            (repo / "src" / "demo" / "leaf.py").write_text(
                "VALUE = 42\n\ndef compute() -> int:\n    return VALUE\n",
                encoding="utf-8",
            )
            pin_mid_after_leaf = compute_test_module_pin(repo, "tests.test_mid")
            pin_unrelated_still = compute_test_module_pin(repo, "tests.test_unrelated")
            self.assertNotEqual(
                pin_mid_initial.pin_digest, pin_mid_after_leaf.pin_digest
            )
            self.assertEqual(
                pin_unrelated_after.pin_digest, pin_unrelated_still.pin_digest
            )

    def test_pin_cache_hit_invalidation_and_corrupt_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = _make_mini_repo(Path(raw) / "mini")
            cache_path = repo / "_build" / "cache" / "pins.json"

            # Record passing pins for both modules.
            analyzer = DependencyChainImpactAnalyzer(repo)
            pins = analyzer.compute_pins_for_modules(
                ("tests.test_mid", "tests.test_unrelated")
            )
            cache = TestPinCache.load(cache_path)
            cache.record_passes({m: p.pin_digest for m, p in pins.items()})
            cache.save()

            # Unchanged edit plan produces 100% cache hit.
            plan_hit = plan_test_impact(
                repo,
                ("src/demo/leaf.py",),
                pin_cache_path=cache_path,
                max_impact_ratio=1.0,
            )
            self.assertEqual(plan_hit.impacted_modules, ("tests.test_mid",))
            self.assertEqual(plan_hit.cached_hit_modules, ("tests.test_mid",))
            self.assertEqual(plan_hit.modules_to_run, ())
            self.assertEqual(plan_hit.pin_cache_hit_rate, 1.0)
            self.assertFalse(plan_hit.pin_cache_corrupt)

            # Transitive edit to leaf.py invalidates tests.test_mid cache hit!
            (repo / "src" / "demo" / "leaf.py").write_text(
                "VALUE = 99\n\ndef compute() -> int:\n    return VALUE\n",
                encoding="utf-8",
            )
            plan_miss = plan_test_impact(
                repo,
                ("src/demo/leaf.py",),
                pin_cache_path=cache_path,
                max_impact_ratio=1.0,
            )
            self.assertEqual(plan_miss.cached_hit_modules, ())
            self.assertEqual(plan_miss.modules_to_run, ("tests.test_mid",))
            self.assertEqual(plan_miss.pin_cache_hit_rate, 0.0)

            # Corrupt pin cache fails closed (no skips).
            cache_path.write_text("{corrupt-json", encoding="utf-8")
            plan_corrupt = plan_test_impact(
                repo,
                ("src/demo/unrelated.py",),
                pin_cache_path=cache_path,
                max_impact_ratio=1.0,
            )
            self.assertTrue(plan_corrupt.pin_cache_corrupt)
            self.assertEqual(plan_corrupt.cached_hit_modules, ())
            self.assertEqual(plan_corrupt.modules_to_run, ("tests.test_unrelated",))

    def test_fail_closed_shared_core_escalation_and_syntax_error(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = _make_mini_repo(Path(raw) / "mini")
            for critical_path in (
                "pyproject.toml",
                "scripts/select_ci_profile.py",
                "src/literate_ai/_filesystem.py",
                "src/literate_ai/security/policy.py",
            ):
                with self.subTest(path=critical_path):
                    plan = plan_test_impact(
                        repo, (critical_path,), use_pin_cache=False
                    )
                    self.assertTrue(plan.escalated)
                    self.assertEqual(
                        plan.escalation_reason,
                        f"shared_core_escalation:{critical_path}",
                    )
                    self.assertEqual(
                        set(plan.selected_modules),
                        {
                            "tests.test_mid",
                            "tests.test_unrelated",
                            "tests.test_extra_a",
                            "tests.test_extra_b",
                        },
                    )

            # Syntax error in changed Python module also fails closed to full suite.
            (repo / "src" / "demo" / "leaf.py").write_text(
                "def broken(:\n    pass\n", encoding="utf-8"
            )
            parse_plan = plan_test_impact(
                repo, ("src/demo/leaf.py",), use_pin_cache=False
            )
            self.assertTrue(parse_plan.escalated)
            self.assertEqual(
                parse_plan.escalation_reason, "parse_error:src/demo/leaf.py"
            )

    def test_checkpointing_pin_cache_skip_write_only_and_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = _make_mini_repo(Path(raw) / "mini")
            cache_path = repo / "_build" / "cache" / "pins.json"
            state_path = repo / "_build" / "state.json"

            env = dict(os.environ)
            env["PYTHONPATH"] = os.pathsep.join(
                [str(repo / "src"), str(repo), str(REPO_ROOT / "src")]
            )

            def run_ckpt(*extra: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    (
                        sys.executable,
                        "-m",
                        "literate_ai.test_checkpointing",
                        "python",
                        "--start-directory",
                        "tests",
                        "--state",
                        str(state_path),
                        "--workers",
                        "1",
                        *extra,
                    ),
                    cwd=str(repo),
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=60,
                )

            # 1. Cold run with --pin-cache-path runs all 4 modules and seeds cache.
            r1 = run_ckpt("--pin-cache-path", str(cache_path))
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertTrue(cache_path.is_file())
            self.assertIn("pin cache hit 0/4", r1.stdout + r1.stderr)

            # 2. Warm run skips 4/4 cached modules!
            r2 = run_ckpt("--pin-cache-path", str(cache_path))
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("pin cache hit 4/4", r2.stdout + r2.stderr)

            # 3. Write-only mode (main push) runs 100% fresh without skipping.
            r3 = run_ckpt(
                "--pin-cache-path", str(cache_path), "--pin-cache-write-only"
            )
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
            self.assertNotIn("pin cache hit", r3.stdout + r3.stderr)

            # 4. --no-pin-cache disables reading and writing.
            r_no = run_ckpt("--pin-cache-path", str(cache_path), "--no-pin-cache")
            self.assertEqual(r_no.returncode, 0, r_no.stdout + r_no.stderr)
            self.assertNotIn("pin cache hit", r_no.stdout + r_no.stderr)

            # 5. Transitive edit invalidates ONLY tests.test_mid (3/4 hit, 1 run).
            (repo / "src" / "demo" / "leaf.py").write_text(
                "VALUE = 1\n\ndef compute() -> int:\n    return VALUE + 0\n",
                encoding="utf-8",
            )
            r4 = run_ckpt("--pin-cache-path", str(cache_path))
            self.assertEqual(r4.returncode, 0, r4.stdout + r4.stderr)
            self.assertIn("pin cache hit 3/4", r4.stdout + r4.stderr)
            self.assertIn("running 1 module(s)", r4.stdout + r4.stderr)

    def test_plane_classification_and_real_repo_impact_bounds(self) -> None:
        self.assertEqual(
            classify_planes(("src/literate_ai/adapters/project_identity_migration.py",)),
            ("control-plane",),
        )
        self.assertEqual(
            classify_planes(("src/literate_ai/adapters/builders/elixir.py",)),
            ("codegen-kernel", "flavor-elixir"),
        )
        self.assertEqual(classify_planes(("docs/README.md",)), ("docs",))

        plan = plan_test_impact(
            REPO_ROOT,
            ("src/literate_ai/adapters/project_identity_migration.py",),
            use_pin_cache=False,
        )
        self.assertFalse(plan.escalated)
        self.assertEqual(plan.planes, ("control-plane",))
        self.assertIn(
            "tests.e2e.test_project_identity_migration",
            plan.impacted_modules,
        )
        self.assertLessEqual(len(plan.impacted_modules), 10)
        self.assertIn("tests.smoke.test_cli_help", BASELINE_CONTRACT_MODULES)
        self.assertIn("tests.smoke.test_schema_catalog", BASELINE_CONTRACT_MODULES)
        self.assertEqual(
            classify_planes((".github/workflows/conference-pages.yml",)),
            ("docs",),
        )

    def test_checkpointing_partial_failure_saves_verified_passing_pins_only(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = _make_mini_repo(Path(raw) / "mini")
            # Break tests/test_mid.py so the shard partially fails (3 pass, 1 fails).
            broken = repo / "tests" / "test_mid.py"
            broken.write_text(
                "import unittest\n"
                "from demo.mid import doubled\n\n"
                "class MidTests(unittest.TestCase):\n"
                "    def test_doubled(self) -> None:\n"
                "        self.assertEqual(doubled(), 999)\n",
                encoding="utf-8",
            )
            cache_path = repo / "_build" / "cache" / "pins.json"
            state_path = repo / "_build" / "state.json"

            env = dict(os.environ)
            env["PYTHONPATH"] = os.pathsep.join(
                [str(repo / "src"), str(repo), str(REPO_ROOT / "src")]
            )

            def run_ckpt(*extra: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    (
                        sys.executable,
                        "-m",
                        "literate_ai.test_checkpointing",
                        "python",
                        "--start-directory",
                        "tests",
                        "--state",
                        str(state_path),
                        "--workers",
                        "1",
                        *extra,
                    ),
                    cwd=str(repo),
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=60,
                )

            r_fail = run_ckpt("--pin-cache-path", str(cache_path))
            self.assertNotEqual(r_fail.returncode, 0)
            self.assertTrue(cache_path.is_file())
            # Fail-fast stops at tests.test_mid after 2 passing modules; ONLY
            # the 2 verified passing modules are saved (never failing or unrun).
            self.assertIn(
                "saved 2/4 verified passing module pin(s) to pin cache "
                "after partial failure",
                r_fail.stdout + r_fail.stderr,
            )
            cache = TestPinCache.load(cache_path)
            self.assertIn("tests.test_extra_a", cache.entries)
            self.assertIn("tests.test_extra_b", cache.entries)
            self.assertNotIn("tests.test_mid", cache.entries)
            self.assertNotIn("tests.test_unrelated", cache.entries)

            # Fix tests/test_mid.py and re-run: the 2 previously passing modules
            # MUST skip via pin cache while tests.test_mid + tests.test_unrelated
            # run fresh and pass, then populate all 4 pins!
            broken.write_text(
                "import unittest\n"
                "from demo.mid import doubled\n\n"
                "class MidTests(unittest.TestCase):\n"
                "    def test_doubled(self) -> None:\n"
                "        self.assertEqual(doubled(), 2)\n",
                encoding="utf-8",
            )
            r_pass = run_ckpt("--pin-cache-path", str(cache_path))
            self.assertEqual(r_pass.returncode, 0, r_pass.stdout + r_pass.stderr)
            self.assertIn("pin cache hit 2/4", r_pass.stdout + r_pass.stderr)
            cache_after = TestPinCache.load(cache_path)
            self.assertEqual(
                set(cache_after.entries),
                {
                    "tests.test_extra_a",
                    "tests.test_extra_b",
                    "tests.test_mid",
                    "tests.test_unrelated",
                },
            )


class CliTestImpactCommandsTests(unittest.TestCase):
    def _invoke(self, *args: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        status = cli_main(args, stdout=stdout, stderr=stderr)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_test_parser_preserves_positional_component_and_subcommands(self) -> None:
        parser = _parser()
        comp_args = parser.parse_args(
            ["test", "hello-component", "--project", "/tmp/p"]
        )
        self.assertEqual(comp_args.command, "test")
        self.assertIsNone(comp_args.test_command)
        self.assertEqual(comp_args.component, "hello-component")
        self.assertEqual(comp_args.project, "/tmp/p")

        opt_first = parser.parse_args(
            ["test", "--project", "/tmp/p", "hello-component"]
        )
        self.assertIsNone(opt_first.test_command)
        self.assertEqual(opt_first.component, "hello-component")

        impact_args = parser.parse_args(
            ["test", "impact", "--paths", "src/a.py", "--no-pin-cache"]
        )
        self.assertEqual(impact_args.command, "test")
        self.assertEqual(impact_args.test_command, "impact")
        self.assertEqual(impact_args.paths, ["src/a.py"])
        self.assertTrue(impact_args.no_pin_cache)

        fc_args = parser.parse_args(
            ["test", "fast-check", "--paths", "src/a.py", "--workers", "2"]
        )
        self.assertEqual(fc_args.command, "test")
        self.assertEqual(fc_args.test_command, "fast-check")
        self.assertEqual(fc_args.workers, "2")

    def test_cli_test_impact_json_and_human_output(self) -> None:
        status, stdout, stderr = self._invoke(
            "--json",
            "test",
            "impact",
            "--repository",
            str(REPO_ROOT),
            "--paths",
            "src/literate_ai/adapters/project_identity_migration.py",
            "--no-pin-cache",
            "--include-pins",
        )
        self.assertEqual(status, 0, stderr)
        envelope = json.loads(stdout)
        self.assertTrue(envelope["ok"])
        self.assertEqual(envelope["command"], "test.impact")
        result = envelope["result"]
        self.assertEqual(result["schema"], "literate-ai/test-impact-plan@1")
        self.assertFalse(result["escalated"])
        self.assertIn(
            "tests.e2e.test_project_identity_migration", result["impacted_modules"]
        )
        self.assertIn("pins", result)
        self.assertIn(
            "tests.e2e.test_project_identity_migration", result["pins"]
        )

        # Interactive TTY human output mode works cleanly too.
        tty_stdout = io.StringIO()
        tty_stdout.isatty = lambda: True  # type: ignore[method-assign]
        tty_stderr = io.StringIO()
        h_status = cli_main(
            (
                "test",
                "impact",
                "--repository",
                str(REPO_ROOT),
                "--paths",
                "src/literate_ai/adapters/project_identity_migration.py",
                "--no-pin-cache",
            ),
            stdout=tty_stdout,
            stderr=tty_stderr,
        )
        self.assertEqual(h_status, 0, tty_stderr.getvalue())
        self.assertIn("Literate AI test impact:", tty_stdout.getvalue())
        self.assertIn("Planes: control-plane", tty_stdout.getvalue())

    def test_cli_test_fast_check_cold_and_warm_cache_hit(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = _make_mini_repo(Path(raw) / "mini")
            cache_path = repo / "_build" / "cache" / "pins.json"

            # Cold run executes tests.test_mid and populates pin cache.
            status1, stdout1, stderr1 = self._invoke(
                "--json",
                "test",
                "fast-check",
                "--repository",
                str(repo),
                "--paths",
                "src/demo/leaf.py",
                "--pin-cache-path",
                str(cache_path),
                "--workers",
                "1",
            )
            self.assertEqual(status1, 0, stdout1 + stderr1)
            report1 = json.loads(stdout1)["result"]
            self.assertTrue(report1["passed"])
            self.assertEqual(report1["cache_hit_count"], 0)
            self.assertEqual(report1["modules_to_run"], ["tests.test_mid"])
            self.assertTrue(cache_path.is_file())

            # Warm run hits pin cache and executes 0 modules!
            status2, stdout2, stderr2 = self._invoke(
                "--json",
                "test",
                "fast-check",
                "--repository",
                str(repo),
                "--paths",
                "src/demo/leaf.py",
                "--pin-cache-path",
                str(cache_path),
                "--workers",
                "1",
            )
            self.assertEqual(status2, 0, stdout2 + stderr2)
            report2 = json.loads(stdout2)["result"]
            self.assertTrue(report2["passed"])
            self.assertEqual(report2["cache_hit_count"], 1)
            self.assertEqual(report2["modules_to_run"], [])
            self.assertEqual(report2["pin_cache_hit_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
