"""Unit tests for declarative CommandExecutionPolicy and zero-adapter CLI parsers."""

from __future__ import annotations

import ast
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from literate_ai.cli import dispatch
from literate_ai.cli._parsers import (
    AGENT_ENTRYPOINTS_POLICY,
    AUTHORED_QUALIFICATION_POLICY,
    DEFAULT_EXECUTION_POLICY,
    DEFERRED_RETAINED_FRONTDOOR_POLICY,
    LAYOUT_POLICY,
    NATIVE_CI_POLICY,
    NO_MCP_CATALOG_POLICY,
    NO_PERF_SPAN_POLICY,
    REPOSITORY_LOCK_POLICY,
    SCOPED_ORCHESTRATION_POLICY,
    SHADOW_POLICY,
    TREE_RENDER_POLICY,
    UPDATE_POLICY,
    VERIFY_POLICY,
    WORKER_HEALTH_POLICY,
    CommandExecutionPolicy,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PARSER_MODULES = (
    REPO_ROOT / "src/literate_ai/cli/_parsers.py",
    REPO_ROOT / "src/literate_ai/cli/_parsers_ops.py",
    REPO_ROOT / "src/literate_ai/cli/_parsers_lifecycle.py",
    REPO_ROOT / "src/literate_ai/cli/_parsers_project.py",
)
FORBIDDEN_PARSER_IMPORT_PREFIXES = (
    "literate_ai.adapters",
    "literate_ai.application",
    "cryptography",
    "yaml",
    "jsonschema",
)
DEFAULT_SCOPED_MESSAGE = (
    "read-only inspection does not admit MCP discovery or debug-file output"
)
QUALIFICATION_SCOPED_MESSAGE = (
    "qualification does not admit MCP discovery or debug-file output"
)


class CliExecutionPolicyTests(unittest.TestCase):
    def _invoke(self, *argv: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        status = dispatch.main(argv, stdout=stdout, stderr=stderr)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_zero_adapter_parser_modules_avoid_heavy_imports(self) -> None:
        for path in PARSER_MODULES:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            imported: list[str] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if node.level == 0:
                        imported.append(node.module)
            for name in imported:
                for forbidden in FORBIDDEN_PARSER_IMPORT_PREFIXES:
                    self.assertFalse(
                        name == forbidden or name.startswith(forbidden + "."),
                        f"{path.name} must not import {name}",
                    )

    def test_subparsers_bind_expected_execution_policies(self) -> None:
        parser = dispatch._parser()
        cases: list[tuple[list[str], CommandExecutionPolicy]] = [
            (["status"], DEFAULT_EXECUTION_POLICY),
            (["help"], NO_MCP_CATALOG_POLICY),
            (["config", "paths"], NO_MCP_CATALOG_POLICY),
            (["shadow", "plan", "--upstream", "u", "--shadow", "s"], SHADOW_POLICY),
            (["verify"], VERIFY_POLICY),
            (["update"], UPDATE_POLICY),
            (["lock"], REPOSITORY_LOCK_POLICY),
            (["plan", "."], REPOSITORY_LOCK_POLICY),
            (["build"], DEFERRED_RETAINED_FRONTDOOR_POLICY),
            (["test"], DEFERRED_RETAINED_FRONTDOOR_POLICY),
            (["rebuild", "."], DEFERRED_RETAINED_FRONTDOOR_POLICY),
            (
                [
                    "package",
                    "retained-project",
                    "--retained-project",
                    "m.json",
                    "--retained-project-profile",
                    "p",
                    "--provider-lock",
                    "lock",
                ],
                DEFERRED_RETAINED_FRONTDOOR_POLICY,
            ),
            (
                ["orchestrate", "plan", "build", "--declaration", "d.json"],
                SCOPED_ORCHESTRATION_POLICY,
            ),
            (
                ["onboard", "orchestrate", "plan", "--declaration", "d.json"],
                SCOPED_ORCHESTRATION_POLICY,
            ),
            (["task", "queue"], SCOPED_ORCHESTRATION_POLICY),
            (["test", "impact"], SCOPED_ORCHESTRATION_POLICY),
            (["test", "fast-check"], SCOPED_ORCHESTRATION_POLICY),
            (
                ["worker", "health", "--worker-id", "w", "--health-config", "c.json"],
                WORKER_HEALTH_POLICY,
            ),
            (["render", "html"], NO_PERF_SPAN_POLICY),
            (["render", "tree", "--declaration", "d.json"], TREE_RENDER_POLICY),
            (["project", "layout", "plan"], LAYOUT_POLICY),
            (["project", "ci", "verify", "--pr", "1"], NATIVE_CI_POLICY),
            (["project", "agent-entrypoints"], AGENT_ENTRYPOINTS_POLICY),
            (["project", "qualify", "plan", "comp"], AUTHORED_QUALIFICATION_POLICY),
            (
                ["project", "identity", "migrate", "--from-project-id", "old"],
                NO_PERF_SPAN_POLICY,
            ),
            (["project", "retained-scope", "refresh"], NO_PERF_SPAN_POLICY),
            (
                ["project", "relocate-implementation", "src/new"],
                NO_PERF_SPAN_POLICY,
            ),
            (
                [
                    "project",
                    "retained-cargo",
                    "check",
                    "--binding",
                    "b",
                    "--plan",
                    "p",
                    "--gates",
                    "g",
                    "--reviewed-binding",
                    "rb",
                    "--reviewed-gates",
                    "rg",
                    "--provider-project",
                    "pp",
                    "--provider-component",
                    "pc",
                    "--provider-profile",
                    "pf",
                    "--provider-id",
                    "pid",
                    "--store-id",
                    "sid",
                    "--binding-size",
                    "1",
                    "--gate-size",
                    "1",
                    "--archive",
                    "a",
                ],
                SCOPED_ORCHESTRATION_POLICY,
            ),
            (
                ["project", "retained-python", "check"],
                SCOPED_ORCHESTRATION_POLICY,
            ),
            (
                [
                    "project",
                    "test-receipt",
                    "promote-retained",
                    "out.json",
                    "--retained-project",
                    "rp.json",
                    "--retained-project-profile",
                    "p",
                    "--custody-root",
                    "c",
                    "--retained-receipt",
                    "r.json",
                    "--promotion-evidence",
                    "e",
                ],
                SCOPED_ORCHESTRATION_POLICY,
            ),
            (
                [
                    "project",
                    "test-receipt",
                    "verify-evidence",
                    "plan.json",
                    "--policy",
                    "p.json",
                    "--revocations",
                    "r.json",
                    "--current-map",
                    "m.json",
                ],
                SCOPED_ORCHESTRATION_POLICY,
            ),
        ]
        for argv, expected in cases:
            with self.subTest(argv=argv):
                args = parser.parse_args(argv)
                self.assertEqual(
                    getattr(args, "_execution_policy", DEFAULT_EXECUTION_POLICY),
                    expected,
                )

    def test_scoped_read_only_options_emit_policy_error_codes(self) -> None:
        cases = [
            (
                ["--json", "--discover-mcps", "project", "layout", "plan"],
                "project.layout.read_only_options",
                DEFAULT_SCOPED_MESSAGE,
            ),
            (
                [
                    "--json",
                    "--debug",
                    "trace.log",
                    "project",
                    "ci",
                    "verify",
                    "--pr",
                    "1",
                ],
                "project.native_ci.read_only_options",
                DEFAULT_SCOPED_MESSAGE,
            ),
            (
                ["--json", "--discover-mcps", "project", "agent-entrypoints"],
                "project.agent_entrypoints_read_only_options",
                DEFAULT_SCOPED_MESSAGE,
            ),
            (
                ["--json", "--discover-mcps", "project", "qualify", "plan", "comp"],
                "qualification.authored.scoped_options",
                QUALIFICATION_SCOPED_MESSAGE,
            ),
            (
                [
                    "--json",
                    "--discover-mcps",
                    "worker",
                    "health",
                    "--worker-id",
                    "w",
                    "--health-config",
                    "h.json",
                ],
                "worker.health_read_only_options",
                DEFAULT_SCOPED_MESSAGE,
            ),
            (
                [
                    "--json",
                    "--discover-mcps",
                    "render",
                    "tree",
                    "--declaration",
                    "d.json",
                ],
                "render.tree.scoped_options",
                DEFAULT_SCOPED_MESSAGE,
            ),
            (
                [
                    "--json",
                    "--discover-mcps",
                    "orchestrate",
                    "plan",
                    "build",
                    "--declaration",
                    "d.json",
                ],
                "orchestration.read_only_options",
                DEFAULT_SCOPED_MESSAGE,
            ),
            (
                [
                    "--json",
                    "--discover-mcps",
                    "onboard",
                    "orchestrate",
                    "plan",
                    "--declaration",
                    "d.json",
                ],
                "orchestration.read_only_options",
                DEFAULT_SCOPED_MESSAGE,
            ),
            (
                ["--json", "--discover-mcps", "task", "queue"],
                "orchestration.read_only_options",
                DEFAULT_SCOPED_MESSAGE,
            ),
            (
                ["--json", "--discover-mcps", "test", "impact"],
                "orchestration.read_only_options",
                DEFAULT_SCOPED_MESSAGE,
            ),
            (
                ["--json", "--discover-mcps", "build", "--retained-project-plan"],
                "orchestration.read_only_options",
                DEFAULT_SCOPED_MESSAGE,
            ),
        ]
        for argv, expected_code, expected_message in cases:
            with self.subTest(argv=argv):
                with (
                    mock.patch.object(dispatch, "maybe_host_self_update") as self_up,
                    mock.patch.object(dispatch, "ensure_user_mcp_catalog") as mcp_cat,
                    mock.patch.object(
                        dispatch, "_run_operator_mcp_discovery"
                    ) as mcp_disc,
                ):
                    status, _stdout, stderr = self._invoke(*argv)
                self.assertEqual(status, 2)
                payload = json.loads(stderr)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["error"]["code"], expected_code)
                self.assertEqual(payload["error"]["message"], expected_message)
                self_up.assert_not_called()
                mcp_cat.assert_not_called()
                mcp_disc.assert_not_called()

    def test_mcp_discovery_and_catalog_opt_outs_follow_policy(self) -> None:
        with (
            mock.patch.object(dispatch, "maybe_host_self_update") as self_up,
            mock.patch.object(dispatch, "ensure_user_mcp_catalog") as mcp_cat,
            mock.patch.object(dispatch, "_run_operator_mcp_discovery") as mcp_disc,
            mock.patch.object(
                dispatch, "_handle", return_value=({"ok": True}, 0)
            ) as handle,
        ):
            status, _stdout, _stderr = self._invoke(
                "--json", "shadow", "plan", "--upstream", "u", "--shadow", "s"
            )
        self.assertEqual(status, 0)
        handle.assert_called_once()
        self_up.assert_not_called()
        mcp_cat.assert_not_called()
        mcp_disc.assert_not_called()

        with (
            mock.patch.object(dispatch, "maybe_host_self_update") as self_up,
            mock.patch.object(dispatch, "ensure_user_mcp_catalog") as mcp_cat,
            mock.patch.object(dispatch, "_run_operator_mcp_discovery") as mcp_disc,
            mock.patch.object(
                dispatch, "_handle", return_value=({"paths": {}}, 0)
            ) as handle,
        ):
            status, _stdout, _stderr = self._invoke("--json", "config", "paths")
        self.assertEqual(status, 0)
        handle.assert_called_once()
        self_up.assert_called_once()
        mcp_cat.assert_not_called()
        mcp_disc.assert_called_once()

    def test_pre_parse_self_update_opt_out_and_deferral(self) -> None:
        self.assertTrue(dispatch._skips_pre_parse_self_update(("verify",)))
        self.assertTrue(dispatch._skips_pre_parse_self_update(("update", ".")))
        self.assertTrue(
            dispatch._skips_pre_parse_self_update(
                ("--json", "onboard", "orchestrate", "plan")
            )
        )
        self.assertTrue(
            dispatch._skips_pre_parse_self_update(
                ("project", "test-receipt", "verify-evidence", "plan.json")
            )
        )
        self.assertFalse(dispatch._skips_pre_parse_self_update(("status",)))
        self.assertFalse(
            dispatch._skips_pre_parse_self_update(("onboard", "create", "."))
        )
        self.assertFalse(
            dispatch._skips_pre_parse_self_update(("project", "validate", "."))
        )

        # `update` defers self-update until post-parse with check_now=True.
        with (
            mock.patch.object(dispatch, "maybe_host_self_update") as self_up,
            mock.patch.object(dispatch, "ensure_user_mcp_catalog"),
            mock.patch.object(dispatch, "_run_operator_mcp_discovery"),
            mock.patch.object(dispatch, "journal_mutagenic_event", return_value=None),
            mock.patch.object(dispatch, "_handle", return_value=({"plan": {}}, 0)),
        ):
            status, _stdout, _stderr = self._invoke("--json", "update", ".")
        self.assertEqual(status, 0)
        self_up.assert_called_once_with(["--json", "update", "."], check_now=True)

        # `build` without --retained-project-plan runs deferred self-update; with
        # --retained-project-plan it skips self-update and MCP discovery.
        with (
            mock.patch.object(dispatch, "maybe_host_self_update") as self_up,
            mock.patch.object(dispatch, "ensure_user_mcp_catalog") as mcp_cat,
            mock.patch.object(dispatch, "_run_operator_mcp_discovery") as mcp_disc,
            mock.patch.object(dispatch, "journal_mutagenic_event", return_value=None),
            mock.patch.object(dispatch, "_handle", return_value=({"plan": {}}, 0)),
        ):
            status, _stdout, _stderr = self._invoke(
                "--json", "build", "--retained-project-plan"
            )
        self.assertEqual(status, 0)
        self_up.assert_not_called()
        mcp_cat.assert_not_called()
        mcp_disc.assert_not_called()

        with (
            mock.patch.object(dispatch, "maybe_host_self_update") as self_up,
            mock.patch.object(dispatch, "ensure_user_mcp_catalog") as mcp_cat,
            mock.patch.object(dispatch, "_run_operator_mcp_discovery") as mcp_disc,
            mock.patch.object(dispatch, "journal_mutagenic_event", return_value=None),
            mock.patch.object(dispatch, "_handle", return_value=({"built": True}, 0)),
        ):
            status, _stdout, _stderr = self._invoke("--json", "build")
        self.assertEqual(status, 0)
        self_up.assert_called_once_with(["--json", "build"])
        mcp_cat.assert_called_once()
        mcp_disc.assert_called_once()


if __name__ == "__main__":
    unittest.main()
