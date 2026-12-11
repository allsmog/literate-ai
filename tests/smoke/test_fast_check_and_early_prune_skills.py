"""Tests for fast-check seeded probes and real native-fixture skill execution."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
FAST_CHECK = REPOSITORY / "scripts" / "fast_check.py"
GENERATE_VERIFY = (
    REPOSITORY
    / "skills"
    / "agent"
    / "generate-verify-skill"
    / "scripts"
    / "generate_verify_skill.py"
)
INTERROGATE = (
    REPOSITORY
    / "skills"
    / "agent"
    / "interrogate-change"
    / "scripts"
    / "interrogate.py"
)


def _create_native_repo_fixture(root: Path) -> Path:
    """Create a realistic native Python + Makefile repo without spec conversion."""

    (root / "src" / "greeter").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "litai").mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname = "greeter"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    (root / "Makefile").write_text(
        ".PHONY: test lint\n"
        "test:\n\tpython3 -m unittest discover -s tests\n"
        "lint:\n\tpython3 -m compileall -q src tests\n",
        encoding="utf-8",
    )
    (root / "src" / "greeter" / "__init__.py").write_text(
        'def greet(name: str) -> str:\n    return f"hello {name}"\n',
        encoding="utf-8",
    )
    (root / "tests" / "test_greeter.py").write_text(
        "import unittest\n"
        "from greeter import greet\n\n"
        "class GreeterTests(unittest.TestCase):\n"
        "    def test_greet(self) -> None:\n"
        '        self.assertEqual(greet("world"), "hello world")\n',
        encoding="utf-8",
    )
    return root


class FastCheckSeededProbeTests(unittest.TestCase):
    def test_impact_selection_maps_python_cli_contract_and_skill_edits(self) -> None:
        sys.path.insert(0, str(REPOSITORY / "scripts"))
        try:
            import fast_check
        finally:
            sys.path.pop(0)

        selected = fast_check.select_impact_test_modules(
            REPOSITORY,
            (
                "src/literate_ai/adapters/candidate_repair.py",
                "skills/agent/interrogate-change/SKILL.md",
                "schemas/v2/index.json",
            ),
        )
        self.assertIn("tests.smoke.test_candidate_repair_pruning", selected)
        self.assertIn("tests.smoke.test_agent_skill_catalog", selected)
        self.assertIn("tests.smoke.test_schema_catalog", selected)

    def test_seeded_python_syntax_and_contract_test_defects_caught_early(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = _create_native_repo_fixture(Path(raw) / "native-app")
            # 1. Clean baseline passes fast-check well within budget.
            clean = subprocess.run(
                (
                    sys.executable,
                    str(FAST_CHECK),
                    "--repository",
                    str(repo),
                    "--paths",
                    "src/greeter/__init__.py",
                    "tests/test_greeter.py",
                    "--json",
                ),
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
            clean_report = json.loads(clean.stdout)
            self.assertTrue(clean_report["passed"])
            self.assertTrue(clean_report["within_budget"])
            self.assertIn("tests.test_greeter", clean_report["impact_test_modules"])

            # 2. Seeded contract regression is caught by impact-selected test.
            (repo / "src" / "greeter" / "__init__.py").write_text(
                'def greet(name: str) -> str:\n    return f"broken {name}"\n',
                encoding="utf-8",
            )
            broken_contract = subprocess.run(
                (
                    sys.executable,
                    str(FAST_CHECK),
                    "--repository",
                    str(repo),
                    "--paths",
                    "src/greeter/__init__.py",
                    "--json",
                ),
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(broken_contract.returncode, 1)
            broken_report = json.loads(broken_contract.stdout)
            self.assertFalse(broken_report["passed"])
            steps = {step["name"]: step for step in broken_report["steps"]}
            self.assertFalse(steps["contract-and-impact-tests"]["passed"])

            # 3. Seeded Python syntax error is caught immediately at py_compile.
            (repo / "src" / "greeter" / "__init__.py").write_text(
                "def greet(name:\n    return name\n", encoding="utf-8"
            )
            broken_syntax = subprocess.run(
                (
                    sys.executable,
                    str(FAST_CHECK),
                    "--repository",
                    str(repo),
                    "--paths",
                    "src/greeter/__init__.py",
                    "--json",
                ),
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(broken_syntax.returncode, 1)
            syntax_report = json.loads(broken_syntax.stdout)
            syntax_steps = {step["name"]: step for step in syntax_report["steps"]}
            self.assertFalse(syntax_steps["py-compile-touched"]["passed"])


class GenerateVerifySkillEndToEndTests(unittest.TestCase):
    def test_plan_generate_check_and_fail_closed_drift_on_native_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = _create_native_repo_fixture(Path(raw) / "native-project")

            # Plan is read-only.
            plan_run = subprocess.run(
                (
                    sys.executable,
                    str(GENERATE_VERIFY),
                    "--repository",
                    str(repo),
                    "--mode",
                    "plan",
                ),
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(plan_run.returncode, 0, plan_run.stderr)
            plan = json.loads(plan_run.stdout)
            self.assertIn("make", plan["ecosystems"])
            self.assertIn("python", plan["ecosystems"])
            self.assertFalse(
                (repo / "litai/skills/agent/verify-project/SKILL.md").exists()
            )

            # Generate writes minimal skill + feature map without moving native source.
            gen_run = subprocess.run(
                (
                    sys.executable,
                    str(GENERATE_VERIFY),
                    "--repository",
                    str(repo),
                    "--mode",
                    "generate",
                ),
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(gen_run.returncode, 0, gen_run.stderr)
            skill_file = repo / "litai/skills/agent/verify-project/SKILL.md"
            map_file = repo / "litai/verification/feature-map.json"
            self.assertTrue(skill_file.is_file())
            self.assertTrue(map_file.is_file())
            skill_text = skill_file.read_text(encoding="utf-8")
            for heading in (
                "## Launch",
                "## Doctor",
                "## Drive",
                "## Evidence",
                "## Cleanup",
            ):
                self.assertIn(heading, skill_text)

            # Honesty check passes on clean native fixture.
            check_ok = subprocess.run(
                (
                    sys.executable,
                    str(GENERATE_VERIFY),
                    "--repository",
                    str(repo),
                    "--mode",
                    "check",
                ),
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(check_ok.returncode, 0, check_ok.stdout + check_ok.stderr)
            self.assertTrue(json.loads(check_ok.stdout)["passed"])

            # Adding an unmapped source module fails closed.
            (repo / "src" / "billing").mkdir()
            (repo / "src" / "billing" / "__init__.py").write_text("", encoding="utf-8")
            check_drift = subprocess.run(
                (
                    sys.executable,
                    str(GENERATE_VERIFY),
                    "--repository",
                    str(repo),
                    "--mode",
                    "check",
                ),
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(check_drift.returncode, 1)
            drift_report = json.loads(check_drift.stdout)
            self.assertFalse(drift_report["passed"])
            self.assertTrue(
                any(
                    "unmapped native source unit: src/billing" in issue
                    for issue in drift_report["issues"]
                )
            )

            # Path traversal attempt fails closed.
            escape_run = subprocess.run(
                (
                    sys.executable,
                    str(GENERATE_VERIFY),
                    "--repository",
                    str(repo),
                    "--mode",
                    "generate",
                    "--skill-path",
                    "../escaped/SKILL.md",
                ),
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(escape_run.returncode, 2)

            if os.name == "posix":
                outside = Path(raw) / "outside"
                outside.mkdir()
                (repo / "litai" / "escape-link").symlink_to(outside)
                symlink_run = subprocess.run(
                    (
                        sys.executable,
                        str(GENERATE_VERIFY),
                        "--repository",
                        str(repo),
                        "--mode",
                        "generate",
                        "--skill-path",
                        "litai/escape-link/SKILL.md",
                    ),
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(symlink_run.returncode, 2)


class InterrogateChangeEndToEndTests(unittest.TestCase):
    def test_only_executable_failing_repros_survive_and_nitpicks_are_dropped(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = _create_native_repo_fixture(Path(raw) / "native-interrogate")
            # Seed a real defect in greet() for empty names.
            findings_path = Path(raw) / "findings.json"
            findings_path.write_text(
                json.dumps(
                    {
                        "findings": [
                            {
                                "id": "F-1",
                                "title": "greet accepts empty string",
                                "severity": "high",
                                "claim": "greet('') should reject empty input",
                                "command": [
                                    sys.executable,
                                    "-c",
                                    "import sys; sys.path.insert(0, 'src'); "
                                    "from greeter import greet; "
                                    "assert greet('') != 'hello ', 'empty name'",
                                ],
                                "match_output": "empty name",
                            },
                            {
                                "id": "F-2",
                                "title": "Normal greet works (false positive)",
                                "severity": "medium",
                                "claim": "Claims greet('world') fails",
                                "command": [
                                    sys.executable,
                                    "-c",
                                    "import sys; sys.path.insert(0, 'src'); "
                                    "from greeter import greet; "
                                    "assert greet('world') == 'hello world'",
                                ],
                            },
                            {
                                "id": "F-3",
                                "title": "Style nitpick with no executable repro",
                                "severity": "low",
                                "claim": "Prefer single quotes over double quotes",
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            output_path = Path(raw) / "report.json"
            completed = subprocess.run(
                (
                    sys.executable,
                    str(INTERROGATE),
                    "--repository",
                    str(repo),
                    "--findings",
                    str(findings_path),
                    "--output",
                    str(output_path),
                    "--fail-on-proven",
                ),
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(completed.returncode, 1)
            report = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(report["schema"], "literate-ai/interrogation-report@1")
            self.assertEqual(report["total_candidates"], 3)
            self.assertEqual(report["proven_count"], 1)
            self.assertEqual(report["dropped_count"], 2)
            self.assertEqual(
                [item["id"] for item in report["surviving_findings"]], ["F-1"]
            )
            dropped_by_id = {
                item["id"]: item["drop_reason"] for item in report["dropped_findings"]
            }
            self.assertEqual(dropped_by_id["F-2"], "repro_passed")
            self.assertEqual(dropped_by_id["F-3"], "missing_command")

            # Working-directory escape fails closed.
            bad_findings = Path(raw) / "escape-findings.json"
            bad_findings.write_text(
                json.dumps(
                    [
                        {
                            "id": "F-BAD",
                            "title": "Escape cwd",
                            "command": [sys.executable, "-c", "raise SystemExit(1)"],
                            "cwd": "../",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            refused = subprocess.run(
                (
                    sys.executable,
                    str(INTERROGATE),
                    "--repository",
                    str(repo),
                    "--findings",
                    str(bad_findings),
                ),
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(refused.returncode, 2)


if __name__ == "__main__":
    unittest.main()
