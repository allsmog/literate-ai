"""Schema, contract, diagnostic, and anti-forgery tests for ADR 0087."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from literate_ai.adapters.candidate_repair import (
    FilesystemStandardCandidateRepairAdapter,
)
from literate_ai.application.root_acceptance_repair import (
    LiveNativeRootAcceptanceRejection,
    construct_live_root_acceptance_rejection,
    is_authentic_live_rejection,
)
from literate_ai.contracts import (
    StandardNodeFailureEvidence,
    StandardNodeFailurePhase,
)
from literate_ai.contracts.executable_components import (
    NATIVE_ROOT_ACCEPTANCE_REJECTION_EVIDENCE_SCHEMA,
    NATIVE_ROOT_ACCEPTANCE_REPAIR_HISTORY_SCHEMA,
    NATIVE_ROOT_ACCEPTANCE_REPAIR_RECORD_SCHEMA,
    NATIVE_ROOT_RETRYABLE_ACCEPT_CODES,
    NATIVE_ROOT_VALUE_MISMATCH_CODE,
    NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
    RUST_HARNESS_RESULT_MISMATCH_CODE,
    CandidateFailureClassification,
    CandidateRepairDiagnostic,
    CandidateRepairRequest,
    NativeRootAcceptanceRejectionClass,
    NativeRootAcceptanceRejectionEvidence,
    NativeRootAcceptanceRepairDisposition,
    NativeRootAcceptanceRepairHistory,
    NativeRootAcceptanceRepairOutcome,
    NativeRootAcceptanceRepairRecord,
)
from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from literate_ai.schema_catalog import verify_schema_catalog

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCHEMAS_V2 = _REPO_ROOT / "schemas" / "v2"
_SCHEMA_PATH = _SCHEMAS_V2 / "root-acceptance-repair.schema.json"
_INDEX_PATH = _SCHEMAS_V2 / "index.json"
_COMPAT_PATH = _SCHEMAS_V2 / "compatibility.json"


def _id(label: str) -> ContentIdentity:
    return canonical_identity({"root-acceptance-repair-contract-test": label})


def _rejection(
    *,
    attempt_index: int = 0,
    rejection_class: NativeRootAcceptanceRejectionClass = (
        NativeRootAcceptanceRejectionClass.VALUE_MISMATCH
    ),
    code: str = NATIVE_ROOT_VALUE_MISMATCH_CODE,
    sanitized_feedback: str = NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
    node_attempt_identity: ContentIdentity | None = None,
    package_result_identity: ContentIdentity | None = None,
    generation_request_identity: ContentIdentity | None = None,
) -> NativeRootAcceptanceRejectionEvidence:
    return NativeRootAcceptanceRejectionEvidence(
        component_revision=_id("component-revision"),
        attempt_index=attempt_index,
        node_attempt_identity=(
            node_attempt_identity or _id(f"node-attempt-{attempt_index}")
        ),
        generation_request_identity=(
            generation_request_identity or _id(f"request-{attempt_index}")
        ),
        repair_request_identity=(
            None if attempt_index == 0 else _id(f"repair-request-{attempt_index}")
        ),
        node_lifecycle_result_identity=_id(f"node-result-{attempt_index}"),
        root_build_result_identity=_id(f"root-build-{attempt_index}"),
        artifact_graph_identity=_id(f"artifact-graph-{attempt_index}"),
        link_plan_identity=_id(f"link-plan-{attempt_index}"),
        package_plan_identity=_id(f"package-plan-{attempt_index}"),
        package_result_identity=(
            package_result_identity or _id(f"package-result-{attempt_index}")
        ),
        package_custody_identity=_id(f"package-custody-{attempt_index}"),
        target_identity=_id("target"),
        verifier_identity=_id("verifier"),
        profile_identity=_id("profile"),
        approved_authority_identity=_id("authority"),
        run_owner_identity=_id("run-owner"),
        deadline_epoch_ms=1_800_000_000_000,
        rejection_class=rejection_class,
        code=code,
        failure_evidence_identity=_id(f"failure-evidence-{attempt_index}"),
        sanitized_feedback=sanitized_feedback,
    )


def _diagnostic(
    rejection: NativeRootAcceptanceRejectionEvidence,
    *,
    classification: CandidateFailureClassification = (
        CandidateFailureClassification.RETRYABLE
    ),
) -> CandidateRepairDiagnostic:
    return CandidateRepairDiagnostic(
        component_revision=rejection.component_revision,
        phase=StandardNodeFailurePhase.ACCEPT,
        code=rejection.code,
        sanitized_text=rejection.sanitized_feedback,
        classification=classification,
        failure_evidence_identity=rejection.identity,
    )


def _repair_request(
    rejection: NativeRootAcceptanceRejectionEvidence,
    diagnostic: CandidateRepairDiagnostic,
    *,
    rejected_chain_attempt_identity: ContentIdentity,
    next_generation_request_identity: ContentIdentity | None = None,
) -> CandidateRepairRequest:
    return CandidateRepairRequest(
        component_revision=rejection.component_revision,
        attempt_index=rejection.attempt_index + 1,
        predecessor_attempt_identities=tuple(
            [
                *(_id(f"prior-attempt-{i}") for i in range(rejection.attempt_index)),
                rejected_chain_attempt_identity,
            ]
        ),
        diagnostic_identity=diagnostic.identity,
        original_recipe_identity=_id("recipe"),
        bounded_generation_request_identity=(
            next_generation_request_identity
            or _id(f"request-{rejection.attempt_index + 1}")
        ),
        workspace_allocation_identity=_id(f"workspace-{rejection.attempt_index + 1}"),
    )


def _v2_registry() -> Registry:
    resources = []
    for folder in (_REPO_ROOT / "schemas" / "v1", _SCHEMAS_V2):
        for path in sorted(folder.glob("*.schema.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            resource = Resource.from_contents(doc, default_specification=DRAFT202012)
            if "$id" in doc:
                resources.append((doc["$id"], resource))
            for entry in doc.get("$defs", {}).values():
                if isinstance(entry, dict) and "$id" in entry:
                    resources.append(
                        (
                            entry["$id"],
                            Resource.from_contents(
                                entry, default_specification=DRAFT202012
                            ),
                        )
                    )
    return Registry().with_resources(resources)


def _schema_validator(resource_id: str) -> Draft202012Validator:
    document = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(document)
    return Draft202012Validator({"$ref": resource_id}, registry=_v2_registry())


class RootAcceptanceRepairSchemaAndContractTests(unittest.TestCase):
    def test_v2_schema_catalog_and_compatibility_register_root_repair_contracts(
        self,
    ) -> None:
        summary = verify_schema_catalog("v2")
        self.assertEqual(summary["catalog_version"], "v2")

        index = json.loads(_INDEX_PATH.read_text(encoding="utf-8"))
        entries = {item["file"]: item for item in index["schemas"]}
        self.assertIn("root-acceptance-repair.schema.json", entries)
        published_resources = set(
            entries["root-acceptance-repair.schema.json"]["public_ids"]
        )
        expected = {
            NATIVE_ROOT_ACCEPTANCE_REJECTION_EVIDENCE_SCHEMA,
            NATIVE_ROOT_ACCEPTANCE_REPAIR_RECORD_SCHEMA,
            NATIVE_ROOT_ACCEPTANCE_REPAIR_HISTORY_SCHEMA,
        }
        self.assertTrue(expected.issubset(published_resources))

        compatibility = json.loads(_COMPAT_PATH.read_text(encoding="utf-8"))
        self.assertTrue(expected.issubset(set(compatibility["write_contracts"])))

    def test_all_three_contracts_validate_against_draft_2020_12_schema_and_round_trip(
        self,
    ) -> None:
        rej_validator = _schema_validator(
            NATIVE_ROOT_ACCEPTANCE_REJECTION_EVIDENCE_SCHEMA
        )
        rec_validator = _schema_validator(NATIVE_ROOT_ACCEPTANCE_REPAIR_RECORD_SCHEMA)
        hist_validator = _schema_validator(NATIVE_ROOT_ACCEPTANCE_REPAIR_HISTORY_SCHEMA)

        rejection = _rejection(attempt_index=0)
        self.assertEqual(list(rej_validator.iter_errors(rejection.to_dict())), [])
        self.assertEqual(
            NativeRootAcceptanceRejectionEvidence.from_dict(rejection.to_dict()),
            rejection,
        )

        rejected_chain_attempt = _id("chain-attempt-0")
        diag = _diagnostic(rejection)
        req = _repair_request(
            rejection,
            diag,
            rejected_chain_attempt_identity=rejected_chain_attempt,
        )
        record = NativeRootAcceptanceRepairRecord(
            component_revision=rejection.component_revision,
            attempt_index=0,
            rejected_chain_attempt_identity=rejected_chain_attempt,
            rejection=rejection,
            diagnostic=diag,
            replacement_repair_request=req,
            disposition=NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION,
        )
        self.assertEqual(list(rec_validator.iter_errors(record.to_dict())), [])
        self.assertEqual(
            NativeRootAcceptanceRepairRecord.from_dict(record.to_dict()),
            record,
        )

        history = NativeRootAcceptanceRepairHistory(
            component_revision=rejection.component_revision,
            approved_authority_identity=rejection.approved_authority_identity,
            run_owner_identity=rejection.run_owner_identity,
            records=(record,),
            final_candidate_attempt_identity=_id("final-attempt-1"),
            final_root_integration_identity=_id("final-root-integration"),
            outcome=NativeRootAcceptanceRepairOutcome.ACCEPTED,
        )
        self.assertEqual(list(hist_validator.iter_errors(history.to_dict())), [])
        self.assertEqual(
            NativeRootAcceptanceRepairHistory.from_dict(history.to_dict()),
            history,
        )

    def test_schema_and_deserializers_reject_legacy_and_unknown_fields(self) -> None:
        rejection = _rejection(attempt_index=0)
        payload = rejection.to_dict()

        wrong_schema = dict(payload)
        wrong_schema["schema"] = "urn:literate-ai:schema:v0:legacy-root-rejection"
        with self.assertRaises(ValueError):
            NativeRootAcceptanceRejectionEvidence.from_dict(wrong_schema)

        extra_field = dict(payload)
        extra_field["oracle_secret"] = "leaked"
        with self.assertRaises(ValueError):
            NativeRootAcceptanceRejectionEvidence.from_dict(extra_field)
        rej_validator = _schema_validator(
            NATIVE_ROOT_ACCEPTANCE_REJECTION_EVIDENCE_SCHEMA
        )
        self.assertTrue(list(rej_validator.iter_errors(extra_field)))

    def test_value_mismatch_feedback_is_strictly_fixed_and_rejects_oracle_leakage(
        self,
    ) -> None:
        for forbidden_feedback in (
            "case secret_case_42 returned 99 instead of 100",
            "failed in /tmp/private_oracle/verifier.rs",
            "api_key=sk-secret-token",
            "line1\x00line2",
            "",
        ):
            with self.assertRaises(ValueError):
                _rejection(sanitized_feedback=forbidden_feedback)

        with self.assertRaises(ValueError):
            _rejection(code="component_acceptance.capability_mismatch")

        non_value = _rejection(
            rejection_class=(
                NativeRootAcceptanceRejectionClass.PROTOCOL_OR_INVENTORY_MISMATCH
            ),
            code="component_acceptance.capability_mismatch",
            sanitized_feedback=(
                "packaged root acceptance rejected due to capability mismatch"
            ),
        )
        self.assertEqual(
            NativeRootAcceptanceRejectionEvidence.from_dict(non_value.to_dict()),
            non_value,
        )
        with self.assertRaises(ValueError):
            _rejection(
                rejection_class=(
                    NativeRootAcceptanceRejectionClass.PROTOCOL_OR_INVENTORY_MISMATCH
                ),
                code="component_acceptance.capability_mismatch",
                sanitized_feedback="failed at /private/oracle/secret.py",
            )

    def test_rejection_record_and_history_invariants_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            _rejection(attempt_index=3)

        with self.assertRaises(ValueError):
            replace(_rejection(), deadline_epoch_ms=0)

        rejection = _rejection(attempt_index=0)
        diag = _diagnostic(rejection)
        req = _repair_request(
            rejection,
            diag,
            rejected_chain_attempt_identity=_id("chain-attempt-0"),
        )
        with self.assertRaises(ValueError):
            NativeRootAcceptanceRepairRecord(
                component_revision=rejection.component_revision,
                attempt_index=0,
                rejected_chain_attempt_identity=rejection.node_attempt_identity,
                rejection=rejection,
                diagnostic=diag,
                replacement_repair_request=req,
                disposition=NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION,
            )

        with self.assertRaises(ValueError):
            NativeRootAcceptanceRepairRecord(
                component_revision=rejection.component_revision,
                attempt_index=0,
                rejected_chain_attempt_identity=_id("chain-attempt-0"),
                rejection=rejection,
                diagnostic=diag,
                replacement_repair_request=None,
                disposition=NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION,
            )

        rejection_last = _rejection(attempt_index=2)
        diag_last = _diagnostic(rejection_last)
        exhausted_record = NativeRootAcceptanceRepairRecord(
            component_revision=rejection_last.component_revision,
            attempt_index=2,
            rejected_chain_attempt_identity=_id("chain-attempt-2"),
            rejection=rejection_last,
            diagnostic=diag_last,
            replacement_repair_request=None,
            disposition=NativeRootAcceptanceRepairDisposition.EXHAUSTED,
        )
        with self.assertRaises(ValueError):
            NativeRootAcceptanceRepairHistory(
                component_revision=rejection_last.component_revision,
                approved_authority_identity=rejection_last.approved_authority_identity,
                run_owner_identity=rejection_last.run_owner_identity,
                records=(exhausted_record,),
                final_candidate_attempt_identity=_id("chain-attempt-2"),
                final_root_integration_identity=_id("forbidden-integration"),
                outcome=NativeRootAcceptanceRepairOutcome.EXHAUSTED,
            )

        cont_record = NativeRootAcceptanceRepairRecord(
            component_revision=rejection.component_revision,
            attempt_index=0,
            rejected_chain_attempt_identity=_id("chain-attempt-0"),
            rejection=rejection,
            diagnostic=diag,
            replacement_repair_request=req,
            disposition=NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION,
        )
        with self.assertRaises(ValueError):
            NativeRootAcceptanceRepairHistory(
                component_revision=rejection.component_revision,
                approved_authority_identity=rejection.approved_authority_identity,
                run_owner_identity=rejection.run_owner_identity,
                records=(cont_record,),
                final_candidate_attempt_identity=_id("chain-attempt-0"),
                final_root_integration_identity=_id("root-integration"),
                outcome=NativeRootAcceptanceRepairOutcome.ACCEPTED,
            )

    def test_candidate_repair_diagnostic_admits_only_exact_native_value_mismatch_codes(
        self,
    ) -> None:
        self.assertEqual(
            NATIVE_ROOT_RETRYABLE_ACCEPT_CODES,
            frozenset(
                {
                    RUST_HARNESS_RESULT_MISMATCH_CODE,
                    NATIVE_ROOT_VALUE_MISMATCH_CODE,
                }
            ),
        )
        for code in NATIVE_ROOT_RETRYABLE_ACCEPT_CODES:
            diagnostic = CandidateRepairDiagnostic(
                component_revision=_id("component"),
                phase=StandardNodeFailurePhase.ACCEPT,
                code=code,
                sanitized_text=NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
                classification=CandidateFailureClassification.RETRYABLE,
                failure_evidence_identity=_id(f"failure-{code}"),
            )
            self.assertEqual(
                diagnostic.classification, CandidateFailureClassification.RETRYABLE
            )

        with self.assertRaises(ValueError):
            CandidateRepairDiagnostic(
                component_revision=_id("component"),
                phase=StandardNodeFailurePhase.ACCEPT,
                code="component_acceptance.capability_mismatch",
                sanitized_text="capability mismatch",
                classification=CandidateFailureClassification.RETRYABLE,
                failure_evidence_identity=_id("failure-cap"),
            )

        with self.assertRaises(ValueError):
            StandardNodeFailureEvidence(
                component_revision=_id("component"),
                phase=StandardNodeFailurePhase.ACCEPT,
                code=NATIVE_ROOT_VALUE_MISMATCH_CODE,
                subject_identity=_id("subject"),
                diagnostic="failed at /private/oracle.rs api_key=sk-secret",
            )

        from types import SimpleNamespace

        from tests.support import fixtures_test_standard_project_lifecycle as fx
        from tests.support.fixtures_test_component_execution_planning import (
            _diamond_lock,
        )
        from tests.support.fixtures_test_component_generation_scheduling import (
            _names,
            _prepared_execution,
        )

        lock = fx._single_component_lock(_diamond_lock(), "money")
        execution, requests = _prepared_execution(lock)
        names = _names(lock)
        prepared = fx._prepared_nodes(execution, requests)
        output = fx.LifecyclePorts(execution, names)(prepared[lock.root_revision.uri])
        adapter = SimpleNamespace(
            _diagnostics={},
            _pre_build_diagnostics={},
            _last_root_cause_class={},
            _failure_history={},
            _premise_challenge_strike_limit=2,
            _include_opaque_acceptance_in_tripwire=False,
            _premise_challenges={},
        )
        failure = StandardNodeFailureEvidence(
            component_revision=lock.root_revision,
            phase=StandardNodeFailurePhase.ACCEPT,
            code=NATIVE_ROOT_VALUE_MISMATCH_CODE,
            subject_identity=_id("subject"),
            diagnostic="case_7 returned 99 instead of 42",
        )
        diagnosed = FilesystemStandardCandidateRepairAdapter.diagnose(
            adapter, failure, output
        )
        self.assertEqual(
            diagnosed.classification, CandidateFailureClassification.RETRYABLE
        )
        self.assertEqual(diagnosed.sanitized_text, NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK)
        self.assertNotIn("case_7", diagnosed.sanitized_text)
        self.assertNotIn("99", diagnosed.sanitized_text)
        self.assertNotIn("42", diagnosed.sanitized_text)

    def test_live_rejection_token_is_unforgeable_and_decoded_records_never_opt_in(
        self,
    ) -> None:
        live = construct_live_root_acceptance_rejection(
            component_revision=_id("component-revision"),
            package_plan_identity=_id("pkg-plan"),
            package_result_identity=_id("pkg-result"),
            package_custody_identity=_id("pkg-custody"),
            target_identity=_id("target"),
            verifier_identity=_id("verifier"),
            profile_identity=_id("profile"),
            approved_authority_identity=_id("authority"),
            rejection_class=NativeRootAcceptanceRejectionClass.VALUE_MISMATCH,
            code=NATIVE_ROOT_VALUE_MISMATCH_CODE,
            failure_evidence_identity=_id("failure-evidence"),
            sanitized_feedback=NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
            revalidate_current=lambda: None,
        )
        self.assertTrue(is_authentic_live_rejection(live))

        forged = LiveNativeRootAcceptanceRejection(
            component_revision=_id("component-revision"),
            package_plan_identity=_id("pkg-plan"),
            package_result_identity=_id("pkg-result"),
            package_custody_identity=_id("pkg-custody"),
            target_identity=_id("target"),
            verifier_identity=_id("verifier"),
            profile_identity=_id("profile"),
            approved_authority_identity=_id("authority"),
            rejection_class=NativeRootAcceptanceRejectionClass.VALUE_MISMATCH,
            code=NATIVE_ROOT_VALUE_MISMATCH_CODE,
            failure_evidence_identity=_id("failure-evidence"),
            sanitized_feedback=NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
            revalidate_current=lambda: None,
            _live_token=object(),
        )
        self.assertFalse(is_authentic_live_rejection(forged))

        decoded = NativeRootAcceptanceRejectionEvidence.from_dict(
            _rejection().to_dict()
        )
        self.assertFalse(is_authentic_live_rejection(decoded))
        self.assertFalse(is_authentic_live_rejection(decoded.to_dict()))
        self.assertFalse(is_authentic_live_rejection(None))


if __name__ == "__main__":
    unittest.main()
