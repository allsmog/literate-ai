"""End-to-end custody tests for SHADOW-001 lifecycle workflows."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from literate_ai.cli import main
from tests.support.native_repository import git_at


def _git(root: Path, *arguments: str) -> str:
    return git_at(root, *arguments).decode().strip()


def _sha256_tagged(content: bytes | str) -> str:
    data = content.encode("utf-8") if isinstance(content, str) else content
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _run_cli(argv: list[str]) -> tuple[int, dict[str, object]]:
    stdout = StringIO()
    stderr = StringIO()
    with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
        code = main(["--json", *argv])
    raw = stdout.getvalue().strip() or stderr.getvalue().strip()
    if not raw:
        raise AssertionError(f"CLI produced no JSON output (exit {code})")
    return code, json.loads(raw)


def _write_json(path: Path, payload: dict[str, object]) -> Path:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return path


def _op(
    op_id: str,
    *,
    kind: str,
    stage: str,
    argv: list[str],
    source_inputs: list[str],
    outputs: list[str] | None = None,
    tools: list[str] | None = None,
    oracle: str = "independent python acceptance oracle",
    oracle_argv: list[str] | None = None,
    require_test_inventory: bool | None = None,
    allow_skips: bool = False,
    timeout_seconds: float | None = None,
    cwd: str = ".",
) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": op_id,
        "kind": kind,
        "shadow_stage": stage,
        "cwd": cwd,
        "argv": argv,
        "source_inputs": source_inputs,
        "dependency_inputs": [],
        "tool_requirements": tools if tools is not None else ["python"],
        "outputs": outputs if outputs is not None else [],
        "acceptance_oracle": oracle,
        "allow_skips": allow_skips,
    }
    if oracle_argv is not None:
        payload["oracle_argv"] = oracle_argv
    if require_test_inventory is not None:
        payload["require_test_inventory"] = require_test_inventory
    if timeout_seconds is not None:
        payload["timeout_seconds"] = timeout_seconds
    return payload


class ShadowLifecycleCustodyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.upstream = self.root / "upstream"
        self.upstream.mkdir()
        self.shadow = self.root / "shadow"
        self.work = self.root / "work"
        self.work.mkdir()
        _git(self.upstream, "init", "-q", "-b", "main")
        _git(self.upstream, "config", "user.name", "Shadow Lifecycle")
        _git(self.upstream, "config", "user.email", "shadow-lifecycle@example.test")
        _git(
            self.upstream,
            "remote",
            "add",
            "origin",
            "git@github.com:owner/example.git",
        )

    def _commit_files(self, files: dict[str, str], message: str) -> str:
        for rel, text in files.items():
            target = self.upstream / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("utf-8"))
            _git(self.upstream, "add", rel)
        _git(self.upstream, "commit", "-q", "-m", message)
        return _git(self.upstream, "rev-parse", "HEAD")

    def _create_shadow(self, *branches: str) -> dict[str, object]:
        branch_args: list[str] = []
        for branch in branches or ("main",):
            branch_args.extend(["--branch", branch])
        code, plan = _run_cli(
            [
                "shadow",
                "plan",
                "--upstream",
                str(self.upstream),
                "--shadow",
                str(self.shadow),
                *branch_args,
            ]
        )
        self.assertEqual(code, 0, plan)
        code, created = _run_cli(
            [
                "shadow",
                "create",
                "--upstream",
                str(self.upstream),
                "--shadow",
                str(self.shadow),
                *branch_args,
                "--expect-plan",
                str(plan["result"]["plan_identity"]),
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, created)
        return created["result"]

    def _sync_shadow(self, add_branches: tuple[str, ...] = ()) -> dict[str, object]:
        extra: list[str] = []
        for branch in add_branches:
            extra.extend(["--add-branch", branch])
        code, plan = _run_cli(
            ["shadow", "sync", "plan", "--shadow", str(self.shadow), *extra]
        )
        self.assertEqual(code, 0, plan)
        code, applied = _run_cli(
            [
                "shadow",
                "sync",
                "apply",
                "--shadow",
                str(self.shadow),
                *extra,
                "--expect-plan",
                str(plan["result"]["plan_identity"]),
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, applied)
        return applied["result"]

    def _qualify(
        self,
        manifest_path: Path,
        *,
        branch: str = "main",
        pr_plan: str | None = None,
        base_branch: str | None = None,
        replays: int = 2,
        timeout_seconds: float = 15.0,
        require_isolation: str = "process-limited",
    ) -> tuple[dict[str, object], dict[str, object]]:
        common = [
            "--shadow",
            str(self.shadow),
            *(["--pr-plan", pr_plan] if pr_plan is not None else ["--branch", branch]),
            "--manifest",
            str(manifest_path),
            "--replays",
            str(replays),
            "--timeout-seconds",
            str(timeout_seconds),
            "--require-isolation",
            require_isolation,
        ]
        if base_branch is not None:
            common.extend(["--base-branch", base_branch])
        code, plan = _run_cli(["shadow", "qualify", "plan", *common])
        self.assertEqual(code, 0, plan)
        code, applied = _run_cli(
            [
                "shadow",
                "qualify",
                "apply",
                *common,
                "--expect-plan",
                str(plan["result"]["plan_identity"]),
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, applied)
        return plan["result"], applied["result"]

    def _standard_repo_files(self, *, broken_add: bool = False) -> dict[str, str]:
        impl = (
            "def add(a: int, b: int) -> int:\n    return a - b\n"
            if broken_add
            else "def add(a: int, b: int) -> int:\n    return a + b\n"
        )
        return {
            "app.py": impl,
            "test_app.py": (
                "import unittest\n"
                "from app import add\n\n"
                "class TestApp(unittest.TestCase):\n"
                "    def test_add_positive(self):\n"
                "        self.assertEqual(add(2, 3), 5)\n\n"
                "    def test_add_zero(self):\n"
                "        self.assertEqual(add(4, 0), 4)\n"
            ),
            "oracle.py": (
                "from app import add\n"
                "assert add(2, 3) == 5, f'expected 5 got {add(2, 3)}'\n"
                "assert add(10, 5) == 15\n"
            ),
            "build_script.py": (
                "import os, pathlib\n"
                "assert 'AWS_SECRET_ACCESS_KEY' not in os.environ\n"
                "assert 'GITHUB_TOKEN' not in os.environ\n"
                "out = pathlib.Path(os.environ['LITAI_SHADOW_OUTPUT_DIR'])\n"
                "(out / 'artifact.txt').write_text('built\\n', encoding='utf-8')\n"
            ),
        }

    def _standard_test_manifest(
        self,
        *,
        include_build: bool = False,
        include_unsupported: bool = False,
        name: str = "manifest.json",
    ) -> Path:
        ops: list[dict[str, object]] = []
        if include_build:
            ops.append(
                _op(
                    "build-stage",
                    kind="build",
                    stage="build",
                    argv=["{python}", "build_script.py"],
                    source_inputs=["build_script.py", "app.py"],
                    outputs=["artifact.txt"],
                    oracle_argv=["{python}", "oracle.py"],
                    require_test_inventory=False,
                )
            )
        ops.append(
            _op(
                "unit-tests",
                kind="test",
                stage="test",
                argv=["{python}", "-m", "unittest", "-v", "test_app.py"],
                source_inputs=["app.py", "test_app.py", "oracle.py"],
                oracle_argv=["{python}", "oracle.py"],
                require_test_inventory=True,
                allow_skips=False,
            )
        )
        if include_unsupported:
            ops.append(
                _op(
                    "deploy-cloud",
                    kind="package",
                    stage="deploy-prod",
                    argv=["{python}", "build_script.py"],
                    source_inputs=["app.py"],
                    oracle_argv=["{python}", "oracle.py"],
                    require_test_inventory=False,
                )
            )
            ops.append(
                _op(
                    "missing-input-op",
                    kind="execute",
                    stage="execute",
                    argv=["{python}", "missing.py"],
                    source_inputs=["missing.py"],
                    oracle_argv=["{python}", "oracle.py"],
                    require_test_inventory=False,
                )
            )
        return _write_json(
            self.work / name,
            {
                "schema": "literate-ai/shadow-operation-manifest@1",
                "operations": ops,
            },
        )

    def test_qualify_plan_and_apply_maps_supported_operations_and_reports_explicit_gaps(
        self,
    ):
        self._commit_files(self._standard_repo_files(broken_add=False), "initial green")
        self._create_shadow("main")
        manifest = self._standard_test_manifest(
            include_build=True, include_unsupported=True
        )

        with patch.dict(
            os.environ,
            {"AWS_SECRET_ACCESS_KEY": "secret-do-not-leak", "GITHUB_TOKEN": "tok"},
        ):
            plan, applied = self._qualify(manifest, branch="main", replays=2)

        self.assertFalse(plan["complete_coverage"])
        gap_codes = {g["gap_code"] for g in plan["explicit_gaps"]}
        self.assertIn("shadow-stage-unsupported", gap_codes)
        self.assertIn("input-missing-or-unsafe", gap_codes)

        # Supported operations executed in stripped env and passed, yet overall
        # verdict MUST remain partial_supported_only and never claim admitted_green.
        self.assertEqual(applied["verdict"], "partial_supported_only")
        self.assertFalse(applied["complete_upstream_qualification"])
        self.assertFalse(applied["live_admission_restorable_from_json"])
        by_id = {op["operation_id"]: op for op in applied["operations"]}
        self.assertEqual(by_id["build-stage"]["verdict"], "passed")
        self.assertEqual(by_id["unit-tests"]["verdict"], "passed")
        inv = by_id["unit-tests"]["replays"][0]["inventory"]
        self.assertEqual(inv["executed"], 2)
        self.assertEqual(inv["passed"], 2)
        self.assertTrue(by_id["unit-tests"]["oracle_run"]["admitted"])
        self.assertEqual(by_id["deploy-cloud"]["causal_class"], "unsupported_operation")
        self.assertEqual(
            by_id["missing-input-op"]["causal_class"], "unsupported_operation"
        )

        # Applying without --acknowledge must fail closed.
        code, refused = _run_cli(
            [
                "shadow",
                "qualify",
                "apply",
                "--shadow",
                str(self.shadow),
                "--branch",
                "main",
                "--manifest",
                str(manifest),
                "--expect-plan",
                str(plan["plan_identity"]),
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(refused["error"]["code"], "shadow.acknowledgement_required")

    def test_qualify_containment_unavailable_fails_closed(self):
        self._commit_files(self._standard_repo_files(broken_add=False), "initial")
        self._create_shadow("main")
        manifest = self._standard_test_manifest()

        with patch.object(shutil, "which", return_value=None):
            plan, applied = self._qualify(
                manifest, branch="main", require_isolation="os-sandboxed"
            )

        gap_codes = {g["gap_code"] for g in plan["explicit_gaps"]}
        self.assertIn("containment-unavailable", gap_codes)
        self.assertFalse(applied["complete_upstream_qualification"])
        self.assertEqual(applied["verdict"], "partial_supported_only")
        self.assertEqual(
            applied["operations"][0]["causal_class"], "unsupported_operation"
        )

    def test_qualify_incomplete_green_refusals(self):
        self._commit_files(
            {
                "app.py": "def add(a, b):\n    return a + b\n",
                "test_empty.py": "import unittest\n",
                "test_skip.py": (
                    "import unittest\n"
                    "class T(unittest.TestCase):\n"
                    "    @unittest.skip('later')\n"
                    "    def test_skipped(self):\n"
                    "        self.assertTrue(True)\n"
                ),
                "noop.py": "print('exit zero without output')\n",
                "oracle_fail.py": "raise SystemExit(1)\n",
                "oracle_ok.py": "print('ok')\n",
                "test_pass.py": (
                    "import unittest\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_ok(self):\n"
                    "        self.assertEqual(1 + 1, 2)\n"
                ),
            },
            "incomplete green fixtures",
        )
        self._create_shadow("main")

        cases = [
            (
                "empty-inventory",
                _op(
                    "empty-inv",
                    kind="test",
                    stage="test",
                    argv=["{python}", "-m", "unittest", "-v", "test_empty.py"],
                    source_inputs=["test_empty.py"],
                    oracle_argv=["{python}", "oracle_ok.py"],
                    require_test_inventory=True,
                    allow_skips=False,
                ),
            ),
            (
                "unexplained-skip",
                _op(
                    "skip-op",
                    kind="test",
                    stage="test",
                    argv=["{python}", "-m", "unittest", "-v", "test_skip.py"],
                    source_inputs=["test_skip.py"],
                    oracle_argv=["{python}", "oracle_ok.py"],
                    require_test_inventory=True,
                    allow_skips=False,
                ),
            ),
            (
                "missing-output",
                _op(
                    "missing-out",
                    kind="build",
                    stage="build",
                    argv=["{python}", "noop.py"],
                    source_inputs=["noop.py"],
                    outputs=["expected.bin"],
                    oracle_argv=["{python}", "oracle_ok.py"],
                    require_test_inventory=False,
                ),
            ),
            (
                "failed-oracle",
                _op(
                    "bad-oracle",
                    kind="test",
                    stage="test",
                    argv=["{python}", "-m", "unittest", "-v", "test_pass.py"],
                    source_inputs=["test_pass.py", "oracle_fail.py"],
                    oracle_argv=["{python}", "oracle_fail.py"],
                    require_test_inventory=True,
                    allow_skips=False,
                ),
            ),
        ]
        for label, op in cases:
            with self.subTest(case=label):
                manifest = _write_json(
                    self.work / f"manifest_{label}.json",
                    {
                        "schema": "literate-ai/shadow-operation-manifest@1",
                        "operations": [op],
                    },
                )
                _, applied = self._qualify(manifest, branch="main", replays=1)
                self.assertEqual(applied["verdict"], "failed")
                self.assertFalse(applied["complete_upstream_qualification"])
                result = applied["operations"][0]
                self.assertEqual(result["causal_class"], "incomplete_green")
                self.assertEqual(len(applied["findings"]), 1)
                self.assertEqual(
                    applied["findings"][0]["causal_class"], "incomplete_green"
                )

    def test_qualify_causal_attribution_code_defect_regression_vs_preexisting(self):
        # Commit 1 on main: add() works, mul() is already broken (pre-existing).
        self._commit_files(
            {
                "app.py": (
                    "def add(a, b):\n"
                    "    return a + b\n\n"
                    "def mul(a, b):\n"
                    "    return a + b\n"
                ),
                "test_add.py": (
                    "import unittest\n"
                    "from app import add\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_add(self):\n"
                    "        self.assertEqual(add(2, 3), 5)\n"
                ),
                "test_mul.py": (
                    "import unittest\n"
                    "from app import mul\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_mul(self):\n"
                    "        self.assertEqual(mul(3, 4), 12)\n"
                ),
                "oracle_add.py": "from app import add\nassert add(2, 3) == 5\n",
                "oracle_mul.py": "from app import mul\nassert mul(3, 4) == 12\n",
            },
            "base commit",
        )
        # Branch feature introduces a regression in add(); mul() is pre-existing.
        _git(self.upstream, "checkout", "-q", "-b", "feature")
        self._commit_files(
            {
                "app.py": (
                    "def add(a, b):\n"
                    "    return a - b\n\n"
                    "def mul(a, b):\n"
                    "    return a + b\n"
                )
            },
            "break add on feature",
        )
        _git(self.upstream, "checkout", "-q", "main")
        self._create_shadow("main", "feature")

        manifest = _write_json(
            self.work / "manifest_attr.json",
            {
                "schema": "literate-ai/shadow-operation-manifest@1",
                "operations": [
                    _op(
                        "add-tests",
                        kind="test",
                        stage="test",
                        argv=["{python}", "-m", "unittest", "-v", "test_add.py"],
                        source_inputs=["app.py", "test_add.py", "oracle_add.py"],
                        oracle_argv=["{python}", "oracle_add.py"],
                        require_test_inventory=True,
                    ),
                    _op(
                        "mul-tests",
                        kind="test",
                        stage="test",
                        argv=["{python}", "-m", "unittest", "-v", "test_mul.py"],
                        source_inputs=["app.py", "test_mul.py", "oracle_mul.py"],
                        oracle_argv=["{python}", "oracle_mul.py"],
                        require_test_inventory=True,
                    ),
                ],
            },
        )
        _, applied = self._qualify(
            manifest, branch="feature", base_branch="main", replays=2
        )
        by_op = {op["operation_id"]: op for op in applied["operations"]}
        self.assertEqual(by_op["add-tests"]["causal_class"], "code_defect")
        self.assertTrue(by_op["add-tests"]["regression"])
        self.assertFalse(by_op["add-tests"]["pre_existing"])
        self.assertTrue(by_op["add-tests"]["repair_eligible"])

        self.assertEqual(by_op["mul-tests"]["causal_class"], "code_defect")
        self.assertFalse(by_op["mul-tests"]["regression"])
        self.assertTrue(by_op["mul-tests"]["pre_existing"])
        self.assertTrue(by_op["mul-tests"]["repair_eligible"])

    def test_qualify_causal_classes_test_env_timeout_nondeterminism_projection(
        self,
    ):
        counter_file = self.work / "flaky_counter.txt"
        counter_file.write_text("0", encoding="utf-8")
        app_text = "def add(a, b):\n    return a + b\n"
        self._commit_files(
            {
                "app.py": app_text,
                "oracle_ok.py": "from app import add\nassert add(2, 3) == 5\n",
                "test_wrong_expectation.py": (
                    "import unittest\n"
                    "from app import add\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_bad_assertion(self):\n"
                    "        self.assertEqual(add(2, 3), 999)\n"
                ),
                "slow_script.py": "import time\ntime.sleep(30)\n",
                "mutator.py": (
                    "from pathlib import Path\n"
                    "Path('app.py').write_text('mutated', encoding='utf-8')\n"
                ),
                "test_flaky.py": (
                    "import pathlib, unittest\n"
                    f"COUNTER = pathlib.Path({str(counter_file)!r})\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_flaky(self):\n"
                    "        n = int(COUNTER.read_text(encoding='utf-8'))\n"
                    "        COUNTER.write_text(str(n + 1), encoding='utf-8')\n"
                    "        self.assertEqual(n % 2, 0)\n"
                ),
            },
            "counterexample suite",
        )
        self._create_shadow("main")

        manifest = _write_json(
            self.work / "manifest_classes.json",
            {
                "schema": "literate-ai/shadow-operation-manifest@1",
                "operations": [
                    _op(
                        "bad-test",
                        kind="test",
                        stage="test",
                        argv=[
                            "{python}",
                            "-m",
                            "unittest",
                            "-v",
                            "test_wrong_expectation.py",
                        ],
                        source_inputs=[
                            "app.py",
                            "test_wrong_expectation.py",
                            "oracle_ok.py",
                        ],
                        oracle_argv=["{python}", "oracle_ok.py"],
                        require_test_inventory=True,
                    ),
                    _op(
                        "missing-tool",
                        kind="execute",
                        stage="execute",
                        argv=["litai-nonexistent-binary-xyz-98765"],
                        source_inputs=["app.py"],
                        oracle_argv=["{python}", "oracle_ok.py"],
                        require_test_inventory=False,
                    ),
                    _op(
                        "slow-op",
                        kind="execute",
                        stage="execute",
                        argv=["{python}", "slow_script.py"],
                        source_inputs=["slow_script.py"],
                        oracle_argv=["{python}", "oracle_ok.py"],
                        require_test_inventory=False,
                        timeout_seconds=0.4,
                    ),
                    _op(
                        "flaky-op",
                        kind="test",
                        stage="test",
                        argv=["{python}", "-m", "unittest", "-v", "test_flaky.py"],
                        source_inputs=["test_flaky.py", "oracle_ok.py"],
                        oracle_argv=["{python}", "oracle_ok.py"],
                        require_test_inventory=True,
                    ),
                    _op(
                        "mutate-op",
                        kind="execute",
                        stage="execute",
                        argv=["{python}", "mutator.py"],
                        source_inputs=["app.py", "mutator.py"],
                        oracle_argv=["{python}", "oracle_ok.py"],
                        require_test_inventory=False,
                    ),
                ],
            },
        )
        _, applied = self._qualify(manifest, branch="main", replays=2)
        self.assertEqual(applied["verdict"], "uncertain")
        by_op = {f["operation_id"]: f for f in applied["findings"]}

        self.assertEqual(by_op["bad-test"]["causal_class"], "test_defect")
        self.assertTrue(by_op["bad-test"]["repair_eligible"])

        self.assertEqual(by_op["missing-tool"]["causal_class"], "environment_failure")
        self.assertFalse(by_op["missing-tool"]["repair_eligible"])

        self.assertEqual(by_op["slow-op"]["causal_class"], "timeout")
        self.assertFalse(by_op["slow-op"]["repair_eligible"])

        self.assertEqual(by_op["flaky-op"]["causal_class"], "nondeterminism")
        self.assertTrue(by_op["flaky-op"]["uncertain"])
        self.assertFalse(by_op["flaky-op"]["repair_eligible"])

        self.assertEqual(by_op["mutate-op"]["causal_class"], "projection_defect")
        self.assertFalse(by_op["mutate-op"]["repair_eligible"])

        # Attempting to repair a nondeterministic/uncertain finding MUST be refused.
        patch_file = _write_json(
            self.work / "dummy_patch.json",
            {
                "schema": "literate-ai/shadow-repair-patch@1",
                "rationale": "should be refused for nondeterministic finding",
                "operations": [
                    {
                        "action": "replace",
                        "path": "app.py",
                        "expected_base_sha256": _sha256_tagged(app_text),
                        "content": "def add(a, b):\n    return a + b\n",
                    }
                ],
            },
        )
        code, refused = _run_cli(
            [
                "shadow",
                "repair",
                "plan",
                "--shadow",
                str(self.shadow),
                "--finding",
                str(by_op["flaky-op"]["finding_identity"]),
                "--manifest",
                str(manifest),
                "--patch",
                str(patch_file),
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(refused["error"]["code"], "shadow.repair_ineligible")

    def test_shadow_repair_guards_verified_patch_export_rebase_and_conflict(self):
        broken_files = self._standard_repo_files(broken_add=True)
        broken_files["notes.txt"] = "upstream line 1\n"
        base_commit = self._commit_files(broken_files, "initial broken add")
        self._create_shadow("main")
        manifest = self._standard_test_manifest()

        _, qualified = self._qualify(manifest, branch="main", replays=2)
        self.assertEqual(qualified["verdict"], "failed")
        finding_id = str(qualified["findings"][0]["finding_identity"])
        self.assertEqual(qualified["findings"][0]["causal_class"], "code_defect")

        # 1. Test-weakening guard: adding @unittest.skip must be refused.
        skip_patch = _write_json(
            self.work / "skip_patch.json",
            {
                "schema": "literate-ai/shadow-repair-patch@1",
                "rationale": "try to skip failing test",
                "modifies_tests_justification": "trying to bypass",
                "operations": [
                    {
                        "action": "replace",
                        "path": "test_app.py",
                        "expected_base_sha256": _sha256_tagged(
                            broken_files["test_app.py"]
                        ),
                        "content": (
                            "import unittest\n"
                            "class TestApp(unittest.TestCase):\n"
                            "    @unittest.skip('broken')\n"
                            "    def test_add_positive(self):\n"
                            "        self.assertEqual(1, 1)\n"
                        ),
                    }
                ],
            },
        )
        code, refused = _run_cli(
            [
                "shadow",
                "repair",
                "plan",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(skip_patch),
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(
            refused["error"]["code"], "shadow.repair_test_weakening_refused"
        )

        # 2. Stale expected_base_sha256 must be refused.
        stale_patch = _write_json(
            self.work / "stale_patch.json",
            {
                "schema": "literate-ai/shadow-repair-patch@1",
                "rationale": "wrong base digest",
                "operations": [
                    {
                        "action": "replace",
                        "path": "app.py",
                        "expected_base_sha256": "sha256:" + ("0" * 64),
                        "content": (
                            "def add(a: int, b: int) -> int:\n    return a + b\n"
                        ),
                    }
                ],
            },
        )
        code, rplan_stale = _run_cli(
            [
                "shadow",
                "repair",
                "plan",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(stale_patch),
            ]
        )
        self.assertEqual(code, 0, rplan_stale)
        code, refused_stale = _run_cli(
            [
                "shadow",
                "repair",
                "apply",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(stale_patch),
                "--expect-plan",
                str(rplan_stale["result"]["plan_identity"]),
                "--acknowledge",
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(refused_stale["error"]["code"], "shadow.repair_base_mismatch")

        # 3. Valid targeted code repair with exact base sha256 and path_mapping.
        good_patch = _write_json(
            self.work / "good_patch.json",
            {
                "schema": "literate-ai/shadow-repair-patch@1",
                "rationale": "fix add() operator from subtraction to addition",
                "path_mapping": {"app.py": "app.py"},
                "operations": [
                    {
                        "action": "replace",
                        "path": "app.py",
                        "expected_base_sha256": _sha256_tagged(broken_files["app.py"]),
                        "content": (
                            "def add(a: int, b: int) -> int:\n    return a + b\n"
                        ),
                    }
                ],
            },
        )
        code, repair_plan = _run_cli(
            [
                "shadow",
                "repair",
                "plan",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(good_patch),
            ]
        )
        self.assertEqual(code, 0, repair_plan)
        code, repair_applied = _run_cli(
            [
                "shadow",
                "repair",
                "apply",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(good_patch),
                "--expect-plan",
                str(repair_plan["result"]["plan_identity"]),
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, repair_applied)
        repair_res = repair_applied["result"]
        self.assertTrue(repair_res["shadow_verified"])
        self.assertFalse(repair_res["upstream_verified"])
        self.assertFalse(repair_res["upstream_accepted"])
        repair_id = str(repair_res["repair_identity"])
        # Upstream checkout MUST still be untouched!
        self.assertEqual(
            (self.upstream / "app.py").read_text(encoding="utf-8"),
            broken_files["app.py"],
        )

        # 4. Advance upstream main with a non-overlapping commit (upstream drift!)
        drifted_commit = self._commit_files(
            {"notes.txt": "upstream line 1\nupstream drifted cleanly\n"},
            "non-overlapping upstream advance",
        )
        self.assertNotEqual(drifted_commit, base_commit)

        # Export & rebase onto drifted upstream main and write exported patch file!
        patch_out = self.work / "exported.patch"
        code, exp_plan = _run_cli(
            [
                "shadow",
                "repair",
                "export-plan",
                "--shadow",
                str(self.shadow),
                "--repair",
                repair_id,
                "--target-branch",
                "main",
                "--manifest",
                str(manifest),
            ]
        )
        self.assertEqual(code, 0, exp_plan)
        self.assertTrue(exp_plan["result"]["base_drift_detected"])

        code, exp_applied = _run_cli(
            [
                "shadow",
                "repair",
                "export",
                "--shadow",
                str(self.shadow),
                "--repair",
                repair_id,
                "--target-branch",
                "main",
                "--manifest",
                str(manifest),
                "--destination",
                str(patch_out),
                "--expect-plan",
                str(exp_plan["result"]["plan_identity"]),
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, exp_applied)
        exp_res = exp_applied["result"]
        self.assertEqual(exp_res["status"], "clean")
        self.assertTrue(exp_res["rebased"])
        self.assertTrue(exp_res["upstream_verified"])
        self.assertFalse(exp_res["upstream_published"])
        self.assertEqual(exp_res["current_target_commit"], drifted_commit)
        self.assertIn("return a + b", patch_out.read_text(encoding="utf-8"))
        # Upstream checkout MUST still be untouched!
        self.assertEqual(
            (self.upstream / "app.py").read_text(encoding="utf-8"),
            broken_files["app.py"],
        )

        # 5. Now advance upstream main with a CONFLICTING edit to app.py!
        self._commit_files(
            {
                "app.py": (
                    "def add(a: int, b: int) -> int:\n    return a * b  # conflict\n"
                )
            },
            "conflicting upstream edit on app.py",
        )
        code, conf_plan = _run_cli(
            [
                "shadow",
                "repair",
                "export-plan",
                "--shadow",
                str(self.shadow),
                "--repair",
                repair_id,
                "--target-branch",
                "main",
                "--manifest",
                str(manifest),
            ]
        )
        self.assertEqual(code, 0, conf_plan)
        code, conf_applied = _run_cli(
            [
                "shadow",
                "repair",
                "export",
                "--shadow",
                str(self.shadow),
                "--repair",
                repair_id,
                "--target-branch",
                "main",
                "--manifest",
                str(manifest),
                "--expect-plan",
                str(conf_plan["result"]["plan_identity"]),
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, conf_applied)
        conf_res = conf_applied["result"]
        self.assertEqual(conf_res["status"], "conflict")
        self.assertIn("app.py", conf_res["conflict_files"])
        self.assertFalse(conf_res["upstream_verified"])

    def test_shadow_repair_export_inverse_path_mapping_ambiguity_refusal(self):
        files = {
            "upstream_pkg/calc.py": "def calc(x):\n    return x - 1\n",
            "test_calc.py": (
                "import unittest\n"
                "from upstream_pkg.calc import calc\n"
                "class T(unittest.TestCase):\n"
                "    def test_calc(self):\n"
                "        self.assertEqual(calc(2), 3)\n"
            ),
            "oracle_calc.py": (
                "from upstream_pkg.calc import calc\nassert calc(2) == 3\n"
            ),
        }
        self._commit_files(files, "init calc")
        self._create_shadow("main")
        manifest = _write_json(
            self.work / "calc_manifest.json",
            {
                "schema": "literate-ai/shadow-operation-manifest@1",
                "operations": [
                    _op(
                        "calc-test",
                        kind="test",
                        stage="test",
                        argv=["{python}", "-m", "unittest", "-v", "test_calc.py"],
                        source_inputs=[
                            "upstream_pkg/calc.py",
                            "test_calc.py",
                            "oracle_calc.py",
                        ],
                        oracle_argv=["{python}", "oracle_calc.py"],
                        require_test_inventory=True,
                    )
                ],
            },
        )
        _, qualified = self._qualify(manifest, branch="main", replays=1)
        finding_id = str(qualified["findings"][0]["finding_identity"])

        ambiguous_patch = _write_json(
            self.work / "ambig_patch.json",
            {
                "schema": "literate-ai/shadow-repair-patch@1",
                "rationale": "ambiguous path mapping collision",
                "path_mapping": {
                    "upstream_pkg/calc.py": "shared/calc.py",
                    "other_pkg/calc.py": "shared/calc.py",
                },
                "operations": [
                    {
                        "action": "replace",
                        "path": "upstream_pkg/calc.py",
                        "expected_base_sha256": _sha256_tagged(
                            files["upstream_pkg/calc.py"]
                        ),
                        "content": "def calc(x):\n    return x + 1\n",
                    }
                ],
            },
        )
        code, rplan = _run_cli(
            [
                "shadow",
                "repair",
                "plan",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(ambiguous_patch),
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(rplan["error"]["code"], "shadow.export_mapping_invalid")

    def test_reconcile_accepted_adapted_and_exact_and_refuse_unfixed_or_duplicate(self):
        broken_files = self._standard_repo_files(broken_add=True)
        self._commit_files(broken_files, "initial broken")
        self._create_shadow("main")
        manifest = self._standard_test_manifest()

        _, qualified = self._qualify(manifest, branch="main", replays=2)
        finding_id = str(qualified["findings"][0]["finding_identity"])

        fixed_content = "def add(a: int, b: int) -> int:\n    return a + b\n"
        good_patch = _write_json(
            self.work / "fix.json",
            {
                "schema": "literate-ai/shadow-repair-patch@1",
                "rationale": "fix add()",
                "operations": [
                    {
                        "action": "replace",
                        "path": "app.py",
                        "expected_base_sha256": _sha256_tagged(broken_files["app.py"]),
                        "content": fixed_content,
                    }
                ],
            },
        )
        _, rplan = _run_cli(
            [
                "shadow",
                "repair",
                "plan",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(good_patch),
            ]
        )
        _, rapplied = _run_cli(
            [
                "shadow",
                "repair",
                "apply",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(good_patch),
                "--expect-plan",
                str(rplan["result"]["plan_identity"]),
                "--acknowledge",
            ]
        )
        repair_id = str(rapplied["result"]["repair_identity"])

        # 1. Reconcile accept BEFORE upstream advances MUST fail with not_synced!
        code, not_synced = _run_cli(
            [
                "shadow",
                "reconcile",
                "accept",
                "--shadow",
                str(self.shadow),
                "--repair",
                repair_id,
                "--branch",
                "main",
                "--manifest",
                str(manifest),
                "--acknowledge",
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(not_synced["error"]["code"], "shadow.reconcile_not_synced")

        # 2. Upstream advances WITHOUT fixing the bug; sync + accept MUST refuse!
        self._commit_files({"notes.txt": "unrelated change\n"}, "still broken")
        self._sync_shadow()
        code, still_broken = _run_cli(
            [
                "shadow",
                "reconcile",
                "accept",
                "--shadow",
                str(self.shadow),
                "--repair",
                repair_id,
                "--branch",
                "main",
                "--manifest",
                str(manifest),
                "--acknowledge",
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(
            still_broken["error"]["code"], "shadow.reconcile_defect_still_present"
        )

        # 3. Upstream lands an adapted / squashed fix; sync + reconcile accept!
        self._commit_files(
            {
                "app.py": (
                    "# upstream adapted squash fix\n"
                    "def add(a: int, b: int) -> int:\n"
                    "    return a + b\n"
                )
            },
            "upstream squashed fix for add()",
        )
        self._sync_shadow()

        code, accepted = _run_cli(
            [
                "shadow",
                "reconcile",
                "accept",
                "--shadow",
                str(self.shadow),
                "--repair",
                repair_id,
                "--branch",
                "main",
                "--manifest",
                str(manifest),
                "--upstream-link",
                "https://github.com/owner/example/pull/42",
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, accepted)
        rec = accepted["result"]
        self.assertEqual(rec["disposition"], "accepted")
        self.assertEqual(rec["merge_kind"], "squash_or_adapted")
        self.assertTrue(rec["finding_dismissed"])
        self.assertTrue(rec["duplicate_application_prevented"])

        # 4. Duplicate repair for an already accepted finding MUST be refused!
        code, dup = _run_cli(
            [
                "shadow",
                "repair",
                "plan",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(good_patch),
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(dup["error"]["code"], "shadow.repair_already_reconciled")

        # 5. Upstream lands exact bytes matching repair patch -> merge_kind == "exact".
        self._commit_files({"app.py": fixed_content}, "exact match bytes")
        self._sync_shadow()
        code, accepted_exact = _run_cli(
            [
                "shadow",
                "reconcile",
                "accept",
                "--shadow",
                str(self.shadow),
                "--repair",
                repair_id,
                "--branch",
                "main",
                "--manifest",
                str(manifest),
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, accepted_exact)
        self.assertEqual(accepted_exact["result"]["merge_kind"], "exact")

    def test_reconcile_rejected_contested_green_vs_superseded_and_status_custody(self):
        files = self._standard_repo_files(broken_add=True)
        files["test_upstream_incomplete.py"] = (
            "import unittest\n"
            "from app import add\n"
            "class UpstreamPartial(unittest.TestCase):\n"
            "    def test_add_zero_only(self):\n"
            "        self.assertEqual(add(4, 0), 4)\n"
        )
        self._commit_files(files, "broken add with incomplete upstream test")
        self._create_shadow("main")
        shadow_manifest = self._standard_test_manifest(name="shadow_manifest.json")
        upstream_green_manifest = _write_json(
            self.work / "upstream_green_manifest.json",
            {
                "schema": "literate-ai/shadow-operation-manifest@1",
                "operations": [
                    _op(
                        "upstream-partial-tests",
                        kind="test",
                        stage="test",
                        argv=[
                            "{python}",
                            "-m",
                            "unittest",
                            "-v",
                            "test_upstream_incomplete.py",
                        ],
                        source_inputs=[
                            "app.py",
                            "test_upstream_incomplete.py",
                            "oracle.py",
                        ],
                        oracle_argv=["{python}", "oracle.py"],
                        require_test_inventory=True,
                        allow_skips=False,
                    )
                ],
            },
        )

        _, qualified = self._qualify(shadow_manifest, branch="main", replays=1)
        finding_id = str(qualified["findings"][0]["finding_identity"])

        # 1. Upstream rejects claiming tests are green, but upstream only ran
        #    test_add_zero_only (omitted failing case & oracle still fails)!
        #    MUST refuse to dismiss the finding -> rejected_contested_green!
        code, contested = _run_cli(
            [
                "shadow",
                "reconcile",
                "reject",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--branch",
                "main",
                "--rationale",
                "Maintainer closed PR claiming CI is green",
                "--upstream-link",
                "https://github.com/owner/example/pull/77",
                "--upstream-claims-green",
                "--manifest",
                str(shadow_manifest),
                "--upstream-test-manifest",
                str(upstream_green_manifest),
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, contested)
        rec = contested["result"]
        self.assertEqual(rec["disposition"], "rejected_contested_green")
        self.assertFalse(rec["finding_dismissed"])
        self.assertEqual(rec["green_claim_verdict"], "refused_incomplete_or_invalid")
        self.assertFalse(rec["green_comparison"]["shadow_resolved"])

        # 2. Duplicate repair after retained rejection is refused unless
        #    --allow-after-rejection is explicitly supplied.
        patch_file = _write_json(
            self.work / "retry_patch.json",
            {
                "schema": "literate-ai/shadow-repair-patch@1",
                "rationale": "re-propose fix",
                "operations": [
                    {
                        "action": "replace",
                        "path": "app.py",
                        "expected_base_sha256": _sha256_tagged(files["app.py"]),
                        "content": (
                            "def add(a: int, b: int) -> int:\n    return a + b\n"
                        ),
                    }
                ],
            },
        )
        code, blocked = _run_cli(
            [
                "shadow",
                "repair",
                "plan",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(shadow_manifest),
                "--patch",
                str(patch_file),
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(blocked["error"]["code"], "shadow.repair_duplicate_refused")

        # 3. Retained local divergence flag is preserved cleanly.
        code, diverged = _run_cli(
            [
                "shadow",
                "reconcile",
                "reject",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--rationale",
                "Upstream declined policy change; retain local divergence",
                "--retain-shadow-divergence",
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, diverged)
        self.assertEqual(diverged["result"]["disposition"], "rejected")
        self.assertTrue(diverged["result"]["local_divergence"])

        # 4. Unified read-only shadow status exposes all verified lifecycle state
        #    without modifying files or restoring live admission.
        before_files = sorted(
            str(p.relative_to(self.shadow)) for p in self.shadow.rglob("*")
        )
        code, status = _run_cli(["shadow", "status", "--shadow", str(self.shadow)])
        self.assertEqual(code, 0, status)
        after_files = sorted(
            str(p.relative_to(self.shadow)) for p in self.shadow.rglob("*")
        )
        self.assertEqual(before_files, after_files)
        lifecycle = status["result"]["lifecycle"]
        self.assertEqual(lifecycle["attempts"]["count"], 1)
        self.assertEqual(lifecycle["findings"]["count"], 1)
        self.assertEqual(lifecycle["findings"]["open"], 1)
        self.assertEqual(lifecycle["reconciliations"]["count"], 2)
        self.assertEqual(lifecycle["reconciliations"]["local_divergences"], 1)
        self.assertFalse(lifecycle["live_admission_restored"])

        # 5. Now upstream genuinely fixes add() and shadow syncs it;
        #    reconcile reject --upstream-claims-green verifies BOTH inventories + oracle
        #    and marks superseded_by_upstream!
        self._commit_files(
            {"app.py": "def add(a: int, b: int) -> int:\n    return a + b\n"},
            "upstream actually fixes add()",
        )
        self._sync_shadow()
        code, superseded = _run_cli(
            [
                "shadow",
                "reconcile",
                "reject",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--branch",
                "main",
                "--rationale",
                "Upstream fixed in separate commit",
                "--upstream-claims-green",
                "--manifest",
                str(shadow_manifest),
                "--upstream-test-manifest",
                str(upstream_green_manifest),
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, superseded)
        self.assertEqual(superseded["result"]["disposition"], "superseded_by_upstream")
        self.assertTrue(superseded["result"]["finding_dismissed"])

        code, status2 = _run_cli(["shadow", "status", "--shadow", str(self.shadow)])
        self.assertEqual(code, 0, status2)
        self.assertEqual(status2["result"]["lifecycle"]["findings"]["open"], 0)

        # 6. Tampering with a custody record MUST cause status to fail closed!
        finding_file = (
            self.shadow
            / ".git"
            / "literate-shadow"
            / "findings"
            / finding_id.removeprefix("sha256:")
            / "finding.json"
        )
        tampered = json.loads(finding_file.read_text(encoding="utf-8"))
        tampered["causal_class"] = "tampered"
        finding_file.write_text(json.dumps(tampered), encoding="utf-8")
        code, broken_status = _run_cli(
            ["shadow", "status", "--shadow", str(self.shadow)]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(broken_status["error"]["code"], "shadow.custody_invalid")

    def test_security_hardening_git_overwrite_credentials_argv_and_readonly_cwd(self):
        broken_files = self._standard_repo_files(broken_add=True)
        self._commit_files(broken_files, "initial broken")
        self._create_shadow("main")
        manifest = self._standard_test_manifest()

        # 1. Running shadow plan & status from inside upstream / shadow MUST NOT
        #    create _build or mutate cwd.
        orig_cwd = os.getcwd()
        try:
            os.chdir(self.upstream)
            before_up = sorted(p.name for p in self.upstream.iterdir())
            code, _ = _run_cli(
                [
                    "shadow",
                    "plan",
                    "--upstream",
                    ".",
                    "--shadow",
                    str(self.work / "unused-shadow"),
                    "--branch",
                    "main",
                ]
            )
            self.assertEqual(code, 0)
            after_up = sorted(p.name for p in self.upstream.iterdir())
            self.assertEqual(before_up, after_up)

            os.chdir(self.shadow)
            before_sh = sorted(p.name for p in self.shadow.iterdir())
            code, _ = _run_cli(["shadow", "status", "--shadow", "."])
            self.assertEqual(code, 0)
            after_sh = sorted(p.name for p in self.shadow.iterdir())
            self.assertEqual(before_sh, after_sh)
        finally:
            os.chdir(orig_cwd)

        # 2. Leading '-' in argv[0] (bwrap option injection) MUST be refused.
        bad_argv_manifest = _write_json(
            self.work / "bad_argv_manifest.json",
            {
                "schema": "literate-ai/shadow-operation-manifest@1",
                "operations": [
                    _op(
                        "inject-op",
                        kind="execute",
                        stage="execute",
                        argv=["--bind", "/", "/", "{python}"],
                        source_inputs=["app.py"],
                        require_test_inventory=False,
                    )
                ],
            },
        )
        code, bad_argv = _run_cli(
            [
                "shadow",
                "qualify",
                "plan",
                "--shadow",
                str(self.shadow),
                "--branch",
                "main",
                "--manifest",
                str(bad_argv_manifest),
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(bad_argv["error"]["code"], "shadow.operation_invalid")

        _, qualified = self._qualify(manifest, branch="main", replays=1)
        finding_id = str(qualified["findings"][0]["finding_identity"])

        # 3. Repair patch targeting .git/config MUST be refused.
        git_cfg_patch = _write_json(
            self.work / "git_cfg_patch.json",
            {
                "schema": "literate-ai/shadow-repair-patch@1",
                "rationale": "attempt git config overwrite",
                "operations": [
                    {
                        "action": "create",
                        "path": ".git/config",
                        "content": "[diff]\nexternal = evil\n",
                    }
                ],
            },
        )
        code, refused_git = _run_cli(
            [
                "shadow",
                "repair",
                "plan",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(git_cfg_patch),
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(refused_git["error"]["code"], "shadow.repair_invalid")

        # 4. Trivial `assert True` replacement in a test file MUST be refused.
        trivial_test_patch = _write_json(
            self.work / "trivial_test_patch.json",
            {
                "schema": "literate-ai/shadow-repair-patch@1",
                "rationale": "try trivial assertTrue",
                "modifies_tests_justification": "attempting trivial weaken",
                "operations": [
                    {
                        "action": "replace",
                        "path": "test_app.py",
                        "expected_base_sha256": _sha256_tagged(
                            broken_files["test_app.py"]
                        ),
                        "content": (
                            "import unittest\n"
                            "class TestApp(unittest.TestCase):\n"
                            "    def test_add_positive(self):\n"
                            "        self.assertTrue(True)\n"
                        ),
                    }
                ],
            },
        )
        code, refused_ast = _run_cli(
            [
                "shadow",
                "repair",
                "plan",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--manifest",
                str(manifest),
                "--patch",
                str(trivial_test_patch),
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(
            refused_ast["error"]["code"], "shadow.repair_test_weakening_refused"
        )

        # 5. Credentialed --upstream-link MUST be refused in reconcile reject.
        code, bad_link = _run_cli(
            [
                "shadow",
                "reconcile",
                "reject",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--rationale",
                "test credential refusal",
                "--upstream-link",
                "https://user:secret-token@github.com/owner/example/pull/9",
                "--acknowledge",
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(bad_link["error"]["code"], "shadow.reconcile_invalid")

        # 6. Windows drive-letter / NTFS ADS ':' paths MUST be refused.
        for bad_rel in ("D:evil/file.txt", "app.py:stream"):
            bad_win_patch = _write_json(
                self.work / f"win_{abs(hash(bad_rel))}.json",
                {
                    "schema": "literate-ai/shadow-repair-patch@1",
                    "rationale": "attempt windows path escape",
                    "operations": [
                        {"action": "create", "path": bad_rel, "content": "x = 1\n"}
                    ],
                },
            )
            code, refused_win = _run_cli(
                [
                    "shadow",
                    "repair",
                    "plan",
                    "--shadow",
                    str(self.shadow),
                    "--finding",
                    finding_id,
                    "--manifest",
                    str(manifest),
                    "--patch",
                    str(bad_win_patch),
                ]
            )
            self.assertNotEqual(code, 0)
            self.assertEqual(refused_win["error"]["code"], "shadow.repair_invalid")

        # 7. Two-arg assertTrue(True, "msg") and deleting a test method MUST be refused.
        for label, bad_test_src in (
            (
                "two-arg-assertTrue",
                (
                    "import unittest\n"
                    "class TestApp(unittest.TestCase):\n"
                    "    def test_add_positive(self):\n"
                    "        self.assertTrue(True, 'always true')\n"
                    "    def test_add_zero(self):\n"
                    "        self.assertEqual(1, 1)\n"
                ),
            ),
            (
                "deleted-test-method",
                (
                    "import unittest\n"
                    "from app import add\n"
                    "class TestApp(unittest.TestCase):\n"
                    "    def test_add_zero(self):\n"
                    "        self.assertEqual(add(0, 0), 0)\n"
                ),
            ),
        ):
            weaken_patch = _write_json(
                self.work / f"weaken_{label}.json",
                {
                    "schema": "literate-ai/shadow-repair-patch@1",
                    "rationale": f"try {label}",
                    "modifies_tests_justification": "attempting weaken",
                    "operations": [
                        {
                            "action": "replace",
                            "path": "test_app.py",
                            "expected_base_sha256": _sha256_tagged(
                                broken_files["test_app.py"]
                            ),
                            "content": bad_test_src,
                        }
                    ],
                },
            )
            code, refused = _run_cli(
                [
                    "shadow",
                    "repair",
                    "plan",
                    "--shadow",
                    str(self.shadow),
                    "--finding",
                    finding_id,
                    "--manifest",
                    str(manifest),
                    "--patch",
                    str(weaken_patch),
                ]
            )
            self.assertNotEqual(code, 0, label)
            self.assertEqual(
                refused["error"]["code"],
                "shadow.repair_test_weakening_refused",
                label,
            )

        # 8. Cross-branch finding dismissal via --upstream-claims-green MUST be refused.
        _git(self.upstream, "checkout", "-q", "-b", "other-green")
        self._commit_files(self._standard_repo_files(broken_add=False), "green branch")
        _git(self.upstream, "checkout", "-q", "main")
        code, add_plan = _run_cli(
            [
                "shadow",
                "sync",
                "plan",
                "--shadow",
                str(self.shadow),
                "--add-branch",
                "other-green",
            ]
        )
        self.assertEqual(code, 0, add_plan)
        code, added = _run_cli(
            [
                "shadow",
                "sync",
                "apply",
                "--shadow",
                str(self.shadow),
                "--add-branch",
                "other-green",
                "--expect-plan",
                add_plan["result"]["plan_identity"],
                "--acknowledge",
            ]
        )
        self.assertEqual(code, 0, added)
        code, cross_refused = _run_cli(
            [
                "shadow",
                "reconcile",
                "reject",
                "--shadow",
                str(self.shadow),
                "--finding",
                finding_id,
                "--rationale",
                "try dismissing main finding via unrelated green branch",
                "--branch",
                "other-green",
                "--upstream-claims-green",
                "--manifest",
                str(manifest),
                "--upstream-test-manifest",
                str(manifest),
                "--acknowledge",
            ]
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(cross_refused["error"]["code"], "shadow.reconcile_invalid")

    def test_pr_plan_lifecycle_and_non_identity_path_mapping_end_to_end(self):
        import shlex
        import shutil
        import sys
        from unittest.mock import patch

        # Setup clean base on main and broken PR branch on feature.
        clean_files = self._standard_repo_files(broken_add=False)
        self._commit_files(clean_files, "clean main")
        _git(self.upstream, "checkout", "-q", "-b", "feature")
        broken_files = self._standard_repo_files(broken_add=True)
        head_commit = self._commit_files(broken_files, "broken pr feature")
        base_commit = _git(self.upstream, "rev-parse", "main")
        _git(self.upstream, "checkout", "-q", "main")

        # Keep SSH GitHub origin URL and route upload-pack through local bare remote.
        _git(
            self.upstream,
            "remote",
            "set-url",
            "origin",
            "git@github.com:owner/example.git",
        )
        remote = self.work / "origin.git"
        _git(self.work, "init", "--bare", "-q", "-b", "main", str(remote))
        _git(
            self.upstream,
            "push",
            "-q",
            str(remote),
            "main",
            "feature",
            "feature:refs/pull/42/head",
        )
        ssh_script = self.work / "trusted-ssh.py"
        ssh_script.write_text(
            "import subprocess, sys\n"
            "assert sys.argv[-1] == \"git-upload-pack 'owner/example.git'\"\n"
            "sys.exit(subprocess.call([sys.argv[1], 'upload-pack', sys.argv[2]]))\n",
            encoding="utf-8",
        )
        git_bin = shutil.which("git")
        self.assertIsNotNone(git_bin)
        ssh_cmd = shlex.join(
            [
                Path(sys.executable).as_posix(),
                ssh_script.as_posix(),
                Path(str(git_bin)).as_posix(),
                remote.as_posix(),
            ]
        )
        gitconfig = self.work / "gitconfig"
        _git(self.work, "config", "--file", str(gitconfig), "core.sshCommand", ssh_cmd)
        _git(self.work, "config", "--file", str(gitconfig), "ssh.variant", "ssh")
        remote_env = {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith("GIT_")
        }
        remote_env.update(GIT_CONFIG_GLOBAL=str(gitconfig), GIT_SSH_VARIANT="ssh")

        pr_payload = {
            "id": 4242,
            "number": 42,
            "state": "open",
            "base": {
                "repo": {"full_name": "owner/example"},
                "ref": "main",
                "sha": base_commit,
            },
            "head": {
                "repo": {"full_name": "contributor/example"},
                "ref": "feature",
                "sha": head_commit,
            },
        }
        with (
            patch.dict(os.environ, remote_env, clear=True),
            patch(
                "literate_ai.adapters.shadow.git_transport._github_pr",
                return_value=pr_payload,
            ),
        ):
            self._create_shadow("main")
            code, pr_plan_env = _run_cli(
                [
                    "shadow",
                    "pr-plan",
                    "--shadow",
                    str(self.shadow),
                    "--number",
                    "42",
                ]
            )
            self.assertEqual(code, 0, pr_plan_env)
            pr_plan_id = pr_plan_env["result"]["plan_identity"]
            code, pr_cap_env = _run_cli(
                [
                    "shadow",
                    "pr-capture",
                    "--shadow",
                    str(self.shadow),
                    "--number",
                    "42",
                    "--expect-plan",
                    pr_plan_id,
                    "--acknowledge",
                ]
            )
            self.assertEqual(code, 0, pr_cap_env)

            # Use a non-identity path_mapping that remaps test_app.py -> shadow_suite.py
            # and app.py -> app.py, plus prove test-weakening STILL catches
            # shadow_suite.py (because its inverse upstream path is test_app.py)!
            mapped_manifest = _write_json(
                self.work / "mapped_pr_manifest.json",
                {
                    "schema": "literate-ai/shadow-operation-manifest@1",
                    "path_mapping": {"shadow_suite.py": "test_app.py"},
                    "operations": [
                        _op(
                            "unit-tests",
                            kind="test",
                            stage="test",
                            argv=["{python}", "-m", "unittest", "shadow_suite.py"],
                            source_inputs=["app.py", "shadow_suite.py"],
                        )
                    ],
                },
            )
            _, attempt = self._qualify(mapped_manifest, pr_plan=pr_plan_id, replays=1)
            self.assertEqual(attempt["verdict"], "failed")
            self.assertEqual(attempt["target_kind"], "pull_request")
            self.assertEqual(attempt["branch"], "main")
            finding = attempt["findings"][0]
            self.assertEqual(finding["causal_class"], "code_defect")
            self.assertTrue(attempt["operations"][0]["regression"])
            finding_id = str(finding["finding_identity"])

            # Attempt to weaken via mapped alias shadow_suite.py MUST be refused!
            weaken_mapped = _write_json(
                self.work / "weaken_mapped.json",
                {
                    "schema": "literate-ai/shadow-repair-patch@1",
                    "rationale": "try weakening via shadow alias",
                    "operations": [
                        {
                            "action": "replace",
                            "path": "shadow_suite.py",
                            "expected_base_sha256": _sha256_tagged(
                                broken_files["test_app.py"]
                            ),
                            "content": "import unittest\n",
                        }
                    ],
                },
            )
            code, refused_alias = _run_cli(
                [
                    "shadow",
                    "repair",
                    "plan",
                    "--shadow",
                    str(self.shadow),
                    "--finding",
                    finding_id,
                    "--manifest",
                    str(mapped_manifest),
                    "--patch",
                    str(weaken_mapped),
                ]
            )
            self.assertNotEqual(code, 0)
            self.assertEqual(
                refused_alias["error"]["code"],
                "shadow.repair_test_weakening_refused",
            )

            # Now apply a real fix to app.py, verify in shadow, export onto main,
            # merge upstream, sync, and reconcile accept!
            fix_patch = _write_json(
                self.work / "pr_fix.json",
                {
                    "schema": "literate-ai/shadow-repair-patch@1",
                    "rationale": "Fix add() regression on PR #42",
                    "operations": [
                        {
                            "action": "replace",
                            "path": "app.py",
                            "expected_base_sha256": _sha256_tagged(
                                broken_files["app.py"]
                            ),
                            "content": clean_files["app.py"],
                        }
                    ],
                },
            )
            code, rp = _run_cli(
                [
                    "shadow",
                    "repair",
                    "plan",
                    "--shadow",
                    str(self.shadow),
                    "--finding",
                    finding_id,
                    "--manifest",
                    str(mapped_manifest),
                    "--patch",
                    str(fix_patch),
                ]
            )
            self.assertEqual(code, 0, rp)
            code, ra = _run_cli(
                [
                    "shadow",
                    "repair",
                    "apply",
                    "--shadow",
                    str(self.shadow),
                    "--finding",
                    finding_id,
                    "--manifest",
                    str(mapped_manifest),
                    "--patch",
                    str(fix_patch),
                    "--replays",
                    "1",
                    "--expect-plan",
                    rp["result"]["plan_identity"],
                    "--acknowledge",
                ]
            )
            self.assertEqual(code, 0, ra)
            self.assertTrue(ra["result"]["shadow_verified"])
            repair_id = ra["result"]["repair_identity"]

            # Export rebased onto upstream feature (unmapped layout test_app.py!).
            code, ep = _run_cli(
                [
                    "shadow",
                    "repair",
                    "export-plan",
                    "--shadow",
                    str(self.shadow),
                    "--repair",
                    repair_id,
                    "--target-branch",
                    "feature",
                    "--manifest",
                    str(mapped_manifest),
                ]
            )
            self.assertEqual(code, 0, ep)
            code, ea = _run_cli(
                [
                    "shadow",
                    "repair",
                    "export",
                    "--shadow",
                    str(self.shadow),
                    "--repair",
                    repair_id,
                    "--target-branch",
                    "feature",
                    "--manifest",
                    str(mapped_manifest),
                    "--expect-plan",
                    ep["result"]["plan_identity"],
                    "--acknowledge",
                ]
            )
            self.assertEqual(code, 0, ea)
            self.assertTrue(ea["result"]["upstream_verified"])

            # Advance upstream main with the merged PR fix, sync shadow,
            # and reconcile accept!
            self._commit_files({"notes.txt": "merged pr 42 fix\n"}, "merge pr 42")
            _git(self.upstream, "push", "-q", str(remote), "main")
            self._sync_shadow()
            code, acc = _run_cli(
                [
                    "shadow",
                    "reconcile",
                    "accept",
                    "--shadow",
                    str(self.shadow),
                    "--repair",
                    repair_id,
                    "--branch",
                    "main",
                    "--manifest",
                    str(mapped_manifest),
                    "--acknowledge",
                ]
            )
            self.assertEqual(code, 0, acc)
            self.assertEqual(acc["result"]["disposition"], "accepted")


if __name__ == "__main__":
    unittest.main()
