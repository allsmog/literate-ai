"""Unit and integration tests for pre-build pruning and 2-strike premise tripwire."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from literate_ai.adapters.candidate_repair import (
    FilesystemStandardCandidateRepairAdapter,
    classify_root_cause,
    pre_build_prune_candidate,
)
from literate_ai.contracts import ContentIdentity, HashAlgorithm
from literate_ai.contracts.capabilities import DependencyKind
from literate_ai.contracts.executable_components import (
    CandidateAttemptChainDisposition,
    CandidateFailureClassification,
    SourceGenerationRunOutput,
)
from literate_ai.contracts.standard_lifecycle_membership import (
    StandardNodeFailureEvidence,
    StandardNodeFailurePhase,
)
from tests.support import fixtures_test_standard_project_lifecycle as lifecycle


def _id(seed: str) -> ContentIdentity:
    import hashlib

    return ContentIdentity(
        HashAlgorithm.SHA256, hashlib.sha256(seed.encode()).hexdigest()
    )


def _output(component_revision: ContentIdentity) -> SourceGenerationRunOutput:
    output = mock.Mock(spec=SourceGenerationRunOutput)
    output.candidate = mock.Mock(component_revision=component_revision)
    return output


def _failure(
    component_revision: ContentIdentity,
    phase: StandardNodeFailurePhase,
    code: str,
    seed: str,
) -> StandardNodeFailureEvidence:
    return StandardNodeFailureEvidence(
        component_revision=component_revision,
        phase=phase,
        code=code,
        subject_identity=_id(f"subject:{seed}"),
    )


class PreBuildStaticPruningTests(unittest.TestCase):
    def test_clean_python_candidate_with_declared_sbom_and_entrypoint_passes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "source"
            (root / ".literate").mkdir(parents=True)
            (root / "app").mkdir()
            (root / "app" / "__init__.py").write_text("", encoding="utf-8")
            (root / "app" / "cli.py").write_text(
                "import json\nimport requests\n\n"
                "def main(argv=None):\n"
                "    return json.dumps({'ok': True})\n",
                encoding="utf-8",
            )
            (root / "__main__.py").write_text(
                "from app.cli import main\n\nif __name__ == '__main__':\n    main()\n",
                encoding="utf-8",
            )
            (root / ".literate" / "sbom.cdx.json").write_text(
                json.dumps(
                    {
                        "bomFormat": "CycloneDX",
                        "specVersion": "1.7",
                        "components": [
                            {
                                "type": "library",
                                "name": "requests",
                                "purl": "pkg:pypi/requests@2.32.3",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            report = pre_build_prune_candidate(
                root,
                declared_entrypoints=("app.cli:main",),
                require_sbom=True,
            )
            self.assertTrue(report.passed, report.to_dict())
            self.assertEqual(report.checked_python_files, 3)
            self.assertEqual(report.checked_json_files, 1)
            self.assertGreaterEqual(report.checked_entrypoints, 2)

    def test_catches_python_syntax_and_json_syntax_errors_before_build(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "source"
            (root / ".literate").mkdir(parents=True)
            (root / "broken.py").write_text(
                "def broken(:\n    pass\n", encoding="utf-8"
            )
            (root / ".literate" / "sbom.cdx.json").write_text(
                "{not valid json", encoding="utf-8"
            )
            report = pre_build_prune_candidate(root, require_sbom=True)
            self.assertFalse(report.passed)
            codes = {finding.code for finding in report.findings}
            self.assertIn("pre_build.python_syntax_error", codes)
            self.assertIn("pre_build.json_syntax_error", codes)
            self.assertIn("syntax_error", report.root_cause_classes)
            self.assertIn("json_syntax_error", report.root_cause_classes)

    def test_catches_undeclared_external_import_and_missing_sbom(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "source"
            root.mkdir()
            (root / "worker.py").write_text(
                "import os\nimport secret_unadmitted_pkg\n",
                encoding="utf-8",
            )
            report = pre_build_prune_candidate(root, require_sbom=True)
            self.assertFalse(report.passed)
            codes = {finding.code for finding in report.findings}
            self.assertIn("pre_build.sbom_missing", codes)
            self.assertIn("pre_build.import_sbom_mismatch", codes)
            self.assertNotIn(str(root), report.to_sanitized_diagnostic())

    def test_catches_entrypoint_missing_and_required_argv_signature_mismatch(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "source"
            root.mkdir()
            (root / "cli.py").write_text(
                "def _cli(argv):\n    return argv\n", encoding="utf-8"
            )
            (root / "__main__.py").write_text(
                "from cli import _cli\n_cli()\n", encoding="utf-8"
            )
            report = pre_build_prune_candidate(
                root,
                declared_entrypoints=("cli:_cli", "cli:missing_entry"),
            )
            self.assertFalse(report.passed)
            codes = [finding.code for finding in report.findings]
            self.assertIn("pre_build.entrypoint_signature_mismatch", codes)
            self.assertIn("pre_build.entrypoint_missing", codes)
            self.assertIn("entrypoint_signature_mismatch", report.root_cause_classes)

    @unittest.skipUnless(os.name == "posix", "POSIX symlink refusal check")
    def test_refuses_symlink_escaping_source_root_as_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            outside = Path(raw) / "outside.py"
            outside.write_text("x = 1\n", encoding="utf-8")
            root = Path(raw) / "source"
            root.mkdir()
            (root / "escape.py").symlink_to(outside)
            report = pre_build_prune_candidate(root)
            self.assertFalse(report.passed)
            self.assertTrue(report.has_terminal_finding)
            self.assertEqual(report.primary_code, "pre_build.symlink_escape")

            revision = _id("component:symlink")
            adapter = FilesystemStandardCandidateRepairAdapter({})
            adapter.prune_candidate(revision, root)
            diagnostic = adapter.diagnose(
                _failure(
                    revision,
                    StandardNodeFailurePhase.BUILD,
                    "pre_build.symlink_escape",
                    "symlink-1",
                ),
                _output(revision),
            )
            self.assertIs(
                diagnostic.classification, CandidateFailureClassification.TERMINAL
            )


class TwoStrikePremiseTripwireTests(unittest.TestCase):
    def test_two_strikes_with_same_root_cause_halt_blind_retries(self) -> None:
        revision = _id("component:same-root")
        diagnostics = {
            revision.uri: (
                "generated external imports are absent from manifests and "
                "the source BOM"
            )
        }
        adapter = FilesystemStandardCandidateRepairAdapter(diagnostics)

        first = adapter.diagnose(
            _failure(
                revision,
                StandardNodeFailurePhase.BUILD,
                "dependencies.import-bom-mismatch",
                "attempt-0",
            ),
            _output(revision),
        )
        self.assertIs(first.classification, CandidateFailureClassification.RETRYABLE)
        self.assertIsNone(adapter.premise_challenge_for(revision))

        second = adapter.diagnose(
            _failure(
                revision,
                StandardNodeFailurePhase.BUILD,
                "dependencies.import-bom-mismatch",
                "attempt-1",
            ),
            _output(revision),
        )
        self.assertIs(second.classification, CandidateFailureClassification.TERMINAL)
        self.assertIn(
            "premise-challenge tripwire (2-strike halt)", second.sanitized_text
        )
        self.assertIn("import_bom_mismatch", second.sanitized_text)

        challenge = adapter.premise_challenge_for(revision)
        self.assertIsNotNone(challenge)
        assert challenge is not None
        self.assertEqual(challenge.root_cause_class, "import_bom_mismatch")
        self.assertEqual(challenge.strike_count, 2)
        self.assertEqual(len(challenge.failure_evidence_identities), 2)
        self.assertGreaterEqual(len(challenge.premise_checks), 1)
        self.assertEqual(
            challenge.to_dict()["schema"],
            "literate-ai/candidate-premise-challenge@1",
        )

    def test_distinct_root_causes_do_not_trip_prematurely(self) -> None:
        revision = _id("component:distinct-roots")
        diagnostics: dict[str, str] = {}
        adapter = FilesystemStandardCandidateRepairAdapter(diagnostics)

        diagnostics[revision.uri] = "SyntaxError: invalid syntax"
        first = adapter.diagnose(
            _failure(
                revision,
                StandardNodeFailurePhase.BUILD,
                "builder.generated-source-rejected",
                "attempt-0",
            ),
            _output(revision),
        )
        self.assertIs(first.classification, CandidateFailureClassification.RETRYABLE)

        diagnostics[revision.uri] = (
            "_cli() missing 1 required positional argument: 'argv'"
        )
        second = adapter.diagnose(
            _failure(
                revision,
                StandardNodeFailurePhase.TEST,
                "generated-test.failed",
                "attempt-1",
            ),
            _output(revision),
        )
        self.assertIs(second.classification, CandidateFailureClassification.RETRYABLE)
        self.assertIsNone(adapter.premise_challenge_for(revision))

    def test_opaque_native_accept_preserves_budget_by_default_and_trips_when_opted_in(
        self,
    ) -> None:
        revision = _id("component:opaque-accept")
        default_adapter = FilesystemStandardCandidateRepairAdapter({})
        for idx in range(2):
            diag = default_adapter.diagnose(
                _failure(
                    revision,
                    StandardNodeFailurePhase.ACCEPT,
                    "component_acceptance.rust_harness_result_mismatch",
                    f"default-{idx}",
                ),
                _output(revision),
            )
            self.assertIs(diag.classification, CandidateFailureClassification.RETRYABLE)

        strict_adapter = FilesystemStandardCandidateRepairAdapter(
            {}, include_opaque_acceptance_in_tripwire=True
        )
        first = strict_adapter.diagnose(
            _failure(
                revision,
                StandardNodeFailurePhase.ACCEPT,
                "component_acceptance.rust_harness_result_mismatch",
                "strict-0",
            ),
            _output(revision),
        )
        second = strict_adapter.diagnose(
            _failure(
                revision,
                StandardNodeFailurePhase.ACCEPT,
                "component_acceptance.rust_harness_result_mismatch",
                "strict-1",
            ),
            _output(revision),
        )
        self.assertIs(first.classification, CandidateFailureClassification.RETRYABLE)
        self.assertIs(second.classification, CandidateFailureClassification.TERMINAL)
        self.assertIsNotNone(strict_adapter.premise_challenge_for(revision))

    def test_classify_root_cause_sanitizes_paths_and_secrets(self) -> None:
        revision = _id("component:sanitize")
        root_class, fact = classify_root_cause(
            _failure(
                revision,
                StandardNodeFailurePhase.BUILD,
                "pre_build.python_syntax_error",
                "san-1",
            ),
            "error in /home/secret/api_key=12345 file.py",
        )
        self.assertEqual(root_class, "syntax_error")
        self.assertNotIn("/home/secret", fact)
        self.assertNotIn("api_key", fact.lower())

    def test_standard_lifecycle_halts_after_two_same_class_failures(self) -> None:
        lock = lifecycle._diamond_lock(dependency_kind=DependencyKind.GENERATION)
        execution, requests = lifecycle._prepared_execution(lock)
        nodes = lifecycle._prepared_nodes(execution, requests)
        names = lifecycle._names(lock)
        money = next(
            ContentIdentity.parse_uri(revision)
            for revision, name in names.items()
            if name == "money"
        )
        with tempfile.TemporaryDirectory() as raw:
            workspace_root = Path(raw).resolve() / "workspaces"
            workspace_root.mkdir()
            # Re-seat Money's workspace under temporary directory so prepare_repair
            # can allocate a real fresh sibling workspace.
            money_workspace = workspace_root / "money-0"
            money_workspace.mkdir()
            from dataclasses import replace

            money_node = nodes[money.uri]
            updated_nodes = {
                **nodes,
                money.uri: replace(
                    money_node,
                    workspace=replace(
                        money_node.workspace, locator=str(money_workspace)
                    ),
                ),
            }
            adapter = FilesystemStandardCandidateRepairAdapter(
                {money.uri: "generated build did not produce the exact declared export"}
            )
            result = lifecycle._service(
                lifecycle.RepairableBuildPorts(execution, names, rejected_attempts=3),
                candidate_repair_port=adapter,
            ).execute(
                execution,
                component_lock=lock,
                invalidation=lifecycle._decision(
                    execution, names, "money", tuple(names.values())
                ),
                prepared_nodes=updated_nodes,
                max_parallelism=2,
            )

        chain = next(
            item
            for item in result.candidate_attempt_chains
            if item.component_revision == money
        )
        self.assertFalse(result.successful)
        self.assertIs(chain.disposition, CandidateAttemptChainDisposition.TERMINAL)
        self.assertEqual(len(chain.attempts), 2)
        self.assertIn(
            "premise-challenge tripwire (2-strike halt)",
            chain.attempts[-1].diagnostic.sanitized_text,
        )
        challenge = adapter.premise_challenge_for(money)
        self.assertIsNotNone(challenge)
        assert challenge is not None
        self.assertEqual(challenge.root_cause_class, "missing_declared_export")


if __name__ == "__main__":
    unittest.main()
