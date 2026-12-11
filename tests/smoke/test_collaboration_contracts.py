"""Unit and v2 JSON Schema contract tests for ADR 0065 cross-provider collaboration."""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from literate_ai import schema_catalog
from literate_ai.application.collaboration import derive_checkpoint_identity
from literate_ai.application.collaboration_authentication import (
    CollaborationSigningCredential,
    sign_membership_mapping_payload,
    sign_observation_event_payload,
    sign_run_receipt_payload,
)
from literate_ai.contracts import (
    COLLABORATION_AGENT_RUN_SCHEMA,
    COLLABORATION_ARTIFACT_ACCEPTANCE_SCHEMA,
    COLLABORATION_ARTIFACT_REF_SCHEMA,
    COLLABORATION_CONTEXT_PACKAGE_SCHEMA,
    COLLABORATION_HANDOFF_SCHEMA,
    COLLABORATION_MEMBER_SCHEMA,
    COLLABORATION_MEMBERSHIP_MAPPING_SCHEMA,
    COLLABORATION_MISMATCH_CANDIDATE_SCHEMA,
    COLLABORATION_OBSERVATION_EVENT_SCHEMA,
    COLLABORATION_REQUIREMENT_REVISION_SCHEMA,
    COLLABORATION_RUN_RECEIPT_SCHEMA,
    COLLABORATION_SURFACE_CAPABILITY_SCHEMA,
    COLLABORATION_SYNC_ACK_SCHEMA,
    COLLABORATION_WORK_REF_SCHEMA,
    AcceptanceDisposition,
    AgentRunRecord,
    ArtifactAcceptanceBoundaryCheck,
    AssociationStatus,
    AuthenticatedMembershipMapping,
    CollaborationHandoff,
    ContractValidationError,
    CostBasisStatus,
    EnforcementBoundaryKind,
    EvidenceMismatchCandidate,
    EvidenceSourceKind,
    EvidenceVisibility,
    ExactArtifactRef,
    MemberPermission,
    MismatchKind,
    ObservationSyncAck,
    PerRunRevisionReceipt,
    ProviderControlKind,
    ProviderSurfaceCapabilityReport,
    ProviderSurfaceKind,
    RequirementRevision,
    RunObservationEvent,
    RunReceiptState,
    ScopedContextPackage,
    SharedWorkReference,
    SurfaceCoverageLevel,
    WorkRecordState,
    WorkspaceMember,
    canonical_identity,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_FILE = REPO_ROOT / "schemas/v2/cross-provider-collaboration.schema.json"


def _cid(label: str):
    return canonical_identity({"label": label})


def _sample_records() -> dict[str, object]:
    ws = _cid("workspace-1")
    project = _cid("project-1")
    repo = _cid("repo-1")
    alice_id = _cid("member-alice")
    bob_id = _cid("member-bob")
    service_id = _cid("service-actor-1")
    approver_id = _cid("member-approver")
    conn_id = _cid("conn-1")
    collector_id = _cid("collector-cli-1")
    issuer_id = _cid("app-issuer-1")
    receipt_auth_id = _cid("app-receipt-1")
    run_id = _cid("run-1")
    policy_id = _cid("policy-merge-1")

    issuer_cred = CollaborationSigningCredential(issuer_id, b"i" * 32)
    collector_cred = CollaborationSigningCredential(collector_id, b"c" * 32)
    receipt_cred = CollaborationSigningCredential(receipt_auth_id, b"r" * 32)

    member = WorkspaceMember(
        workspace_identity=ws,
        member_identity=alice_id,
        display_handle="alice",
        permissions=(
            MemberPermission.ACCEPT_OUTCOME,
            MemberPermission.CONTROL_RUN,
            MemberPermission.READ_EVIDENCE,
            MemberPermission.REVISE_INTENT,
        ),
        revoked=False,
        enrollment_provenance_identity=_cid("enroll-alice"),
    )

    mapping_unsigned = {
        "schema": COLLABORATION_MEMBERSHIP_MAPPING_SCHEMA,
        "workspace_identity": ws.uri,
        "member_identity": alice_id.uri,
        "provider_id": "provider-alpha",
        "provider_account_id": "acct_alpha_alice_99",
        "connection_identity": conn_id.uri,
        "collector_identity": collector_id.uri,
        "issuer_identity": issuer_id.uri,
        "issued_at_ms": 1_700_000_000_000,
        "expires_at_ms": 1_700_086_400_000,
        "revoked": False,
    }
    mapping = AuthenticatedMembershipMapping(
        workspace_identity=ws,
        member_identity=alice_id,
        provider_id="provider-alpha",
        provider_account_id="acct_alpha_alice_99",
        connection_identity=conn_id,
        collector_identity=collector_id,
        issuer_identity=issuer_id,
        issued_at_ms=1_700_000_000_000,
        expires_at_ms=1_700_086_400_000,
        revoked=False,
        attestation_signature=sign_membership_mapping_payload(
            mapping_unsigned, issuer_cred
        ),
    )

    artifact_a = ExactArtifactRef(
        repository_identity=repo,
        artifact_path="src/client/retry.py",
        content_identity=_cid("blob-retry-a"),
        custody_reference="git-blob:a" + "0" * 39,
        commit_sha="a" * 40,
        document_revision_identity=_cid("doc-rev-1"),
    )
    artifact_b = ExactArtifactRef(
        repository_identity=repo,
        artifact_path="src/worker/recovery.py",
        content_identity=_cid("blob-recovery-b"),
        custody_reference="git-blob:b" + "0" * 39,
        commit_sha="b" * 40,
        document_revision_identity=None,
    )

    work_ref = SharedWorkReference(
        project_identity=project,
        repository_identity=repo,
        work_item_id="work-retry-42",
        association_status=AssociationStatus.CONFIRMED,
        confirmed_by_member_identity=alice_id,
        issue_ref="github#321",
        branch_name="feat/retry-contract",
        commit_sha="a" * 40,
        document_revision_identity=_cid("doc-rev-1"),
        local_path_hint="/worktrees/alice/repo",
        hint_host_scope="workstation-alice",
        hint_collector_identity=collector_id,
    )

    capability = ProviderSurfaceCapabilityReport(
        provider_id="provider-alpha",
        surface=ProviderSurfaceKind.CLI,
        coverage=SurfaceCoverageLevel.ADAPTER_OBSERVED,
        observable_events=("artifact.written", "checkpoint.confirmed"),
        available_controls=(
            ProviderControlKind.CHECKPOINT_CONFIRM,
            ProviderControlKind.DELIVER_CONTEXT,
            ProviderControlKind.NOTIFY,
        ),
        evidence_sources=(
            EvidenceSourceKind.AGENT_STATEMENT,
            EvidenceSourceKind.COLLECTOR_OBSERVATION,
        ),
        freshness_seconds=5,
        known_gaps=("full-transcripts-excluded",),
        mcp_gateway_scoped_only=False,
        opentelemetry_verified=False,
        opentelemetry_test_evidence_identity=None,
        disconnected=False,
    )

    run = AgentRunRecord(
        run_identity=run_id,
        workspace_identity=ws,
        work_reference=work_ref,
        provider_id="provider-alpha",
        surface=ProviderSurfaceKind.CLI,
        connection_identity=conn_id,
        collector_identity=collector_id,
        provider_account_id="acct_alpha_alice_99",
        membership_mapping_identity=mapping.identity,
        run_initiator_member_identity=alice_id,
        work_owner_member_identity=bob_id,
        service_actor_identity=service_id,
        outcome_approver_member_identity=approver_id,
        capability_report_identity=capability.identity,
        cost_basis_status=CostBasisStatus.UNKNOWN,
        measured_cost_micro_usd=None,
        started_at_ms=1_700_000_010_000,
    )

    ev_unsigned = {
        "schema": COLLABORATION_OBSERVATION_EVENT_SCHEMA,
        "event_id": "ev-cli-1",
        "source_id": "src-cli-alice",
        "source_sequence": 1,
        "collector_identity": collector_id.uri,
        "run_identity": run_id.uri,
        "provenance_identity": _cid("prov-1").uri,
        "evidence_source": EvidenceSourceKind.COLLECTOR_OBSERVATION.value,
        "record_state": WorkRecordState.FINDING.value,
        "visibility": EvidenceVisibility.WORKSPACE.value,
        "allowed_member_identities": [],
        "contains_full_transcript": False,
        "summary": "Observed automatic retry assumption in retry.py",
        "artifact_refs": [artifact_a.to_dict()],
        "assumptions": ["retry-policy=automatic"],
        "observed_at_ms": 1_700_000_020_000,
    }
    event = RunObservationEvent(
        event_id="ev-cli-1",
        source_id="src-cli-alice",
        source_sequence=1,
        collector_identity=collector_id,
        run_identity=run_id,
        provenance_identity=_cid("prov-1"),
        evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
        record_state=WorkRecordState.FINDING,
        visibility=EvidenceVisibility.WORKSPACE,
        allowed_member_identities=(),
        contains_full_transcript=False,
        summary="Observed automatic retry assumption in retry.py",
        artifact_refs=(artifact_a,),
        assumptions=("retry-policy=automatic",),
        observed_at_ms=1_700_000_020_000,
        provenance_signature=sign_observation_event_payload(
            ev_unsigned, collector_cred
        ),
    )

    revision = RequirementRevision(
        workspace_identity=ws,
        work_item_id="work-retry-42",
        revision_number=1,
        prior_revision_identity=None,
        state=WorkRecordState.ACCEPTED_DECISION,
        objective="Align client and worker retry behavior",
        acceptance_criteria=("retry-policy-explicit",),
        constraints=("no-unbounded-retries",),
        dependencies=("dep-storage-api",),
        assigned_run_identities=(run_id,),
        decision_owner_member_identity=approver_id,
        authored_by_member_identity=alice_id,
        approved_by_member_identity=approver_id,
        evidence_identities=(event.identity,),
        approved_at_ms=1_700_000_030_000,
    )

    context_pkg = ScopedContextPackage(
        workspace_identity=ws,
        target_run_identity=run_id,
        target_member_identity=alice_id,
        work_item_id="work-retry-42",
        requirement_revision_identity=revision.identity,
        requirement_revision_number=1,
        objective=revision.objective,
        constraints=revision.constraints,
        dependencies=revision.dependencies,
        decision_owner_member_identity=approver_id,
        included_evidence_identities=(event.identity,),
        omitted_restricted_evidence_count=0,
        inherits_restricted_visibility=False,
        includes_full_transcripts=False,
        assembled_at_ms=1_700_000_040_000,
    )

    handoff = CollaborationHandoff(
        workspace_identity=ws,
        work_item_id="work-retry-42",
        from_run_identity=run_id,
        from_member_identity=alice_id,
        to_member_identity=bob_id,
        requirement_revision_identity=revision.identity,
        established_findings=("client-uses-automatic-retry",),
        evidence_identities=(event.identity,),
        accepted_constraints=("no-unbounded-retries",),
        remaining_uncertainty=("worker-recovery-not-yet-aligned",),
        claims_incorporation=False,
        inherits_restricted_visibility=False,
        created_at_ms=1_700_000_050_000,
    )

    checkpoint_id = derive_checkpoint_identity(
        run_identity=run_id,
        requirement_revision_identity=revision.identity,
        checkpoint_label="cp-1",
        recorded_at_ms=1_700_000_060_000,
    )
    receipt_unsigned = {
        "schema": COLLABORATION_RUN_RECEIPT_SCHEMA,
        "workspace_identity": ws.uri,
        "work_item_id": "work-retry-42",
        "run_identity": run_id.uri,
        "requirement_revision_identity": revision.identity.uri,
        "requirement_revision_number": 1,
        "state": RunReceiptState.APPLICATION_CONFIRMED.value,
        "provider_id": "provider-alpha",
        "surface": ProviderSurfaceKind.CLI.value,
        "control_used": ProviderControlKind.CHECKPOINT_CONFIRM.value,
        "checkpoint_identity": checkpoint_id.uri,
        "context_package_identity": context_pkg.identity.uri,
        "run_initiator_member_identity": alice_id.uri,
        "work_owner_member_identity": bob_id.uri,
        "collector_identity": collector_id.uri,
        "recorded_at_ms": 1_700_000_060_000,
        "incorporation_proven": True,
        "artifact_compliance_proven": False,
    }
    receipt = PerRunRevisionReceipt(
        workspace_identity=ws,
        work_item_id="work-retry-42",
        run_identity=run_id,
        requirement_revision_identity=revision.identity,
        requirement_revision_number=1,
        state=RunReceiptState.APPLICATION_CONFIRMED,
        provider_id="provider-alpha",
        surface=ProviderSurfaceKind.CLI,
        control_used=ProviderControlKind.CHECKPOINT_CONFIRM,
        checkpoint_identity=checkpoint_id,
        context_package_identity=context_pkg.identity,
        run_initiator_member_identity=alice_id,
        work_owner_member_identity=bob_id,
        collector_identity=collector_id,
        recorded_at_ms=1_700_000_060_000,
        incorporation_proven=True,
        artifact_compliance_proven=False,
        receipt_signature=sign_run_receipt_payload(receipt_unsigned, receipt_cred),
    )

    sync_ack = ObservationSyncAck(
        source_id="src-cli-alice",
        collector_identity=collector_id,
        acknowledged_through_sequence=2,
        accepted_event_ids=("ev-cli-4",),
        deduplicated_event_ids=("ev-cli-2",),
        missing_sequence_ranges=((3, 3),),
        synced_at_ms=1_700_000_070_000,
    )

    mismatch = EvidenceMismatchCandidate(
        workspace_identity=ws,
        work_item_id="work-retry-42",
        requirement_revision_identity=revision.identity,
        mismatch_kind=MismatchKind.DETERMINISTIC_CONFLICT,
        assumption_key="retry-policy",
        conflicting_values=("automatic", "manual-recovery"),
        artifact_refs=(artifact_a, artifact_b),
        evidence_event_ids=("ev-cli-1", "ev-web-1"),
        review_required=True,
        auto_hold_eligible=False,
    )

    acceptance = ArtifactAcceptanceBoundaryCheck(
        workspace_identity=ws,
        work_item_id="work-retry-42",
        boundary=EnforcementBoundaryKind.MERGE,
        requirement_revision_identity=revision.identity,
        artifact_refs=(artifact_a,),
        evidence_identities=(event.identity,),
        evidence_requirement_revision_identity=revision.identity,
        approver_member_identity=approver_id,
        require_current_coverage=True,
        disposition=AcceptanceDisposition.ACCEPTED,
        policy_identity=policy_id,
        enforcement_point_supported=True,
        checked_at_ms=1_700_000_080_000,
        outcome_notes="Exact artifacts verified against revision 1",
    )

    return {
        COLLABORATION_MEMBER_SCHEMA: member,
        COLLABORATION_MEMBERSHIP_MAPPING_SCHEMA: mapping,
        COLLABORATION_ARTIFACT_REF_SCHEMA: artifact_a,
        COLLABORATION_WORK_REF_SCHEMA: work_ref,
        COLLABORATION_SURFACE_CAPABILITY_SCHEMA: capability,
        COLLABORATION_AGENT_RUN_SCHEMA: run,
        COLLABORATION_OBSERVATION_EVENT_SCHEMA: event,
        COLLABORATION_REQUIREMENT_REVISION_SCHEMA: revision,
        COLLABORATION_CONTEXT_PACKAGE_SCHEMA: context_pkg,
        COLLABORATION_HANDOFF_SCHEMA: handoff,
        COLLABORATION_RUN_RECEIPT_SCHEMA: receipt,
        COLLABORATION_SYNC_ACK_SCHEMA: sync_ack,
        COLLABORATION_MISMATCH_CANDIDATE_SCHEMA: mismatch,
        COLLABORATION_ARTIFACT_ACCEPTANCE_SCHEMA: acceptance,
    }


class CollaborationContractSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.document = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(cls.document)
        cls.registry = (
            Registry()
            .with_resource(cls.document["$id"], Resource.from_contents(cls.document))
            .crawl()
        )
        cls.records = _sample_records()

    def _validate(self, schema_id: str, payload: dict[str, object]) -> None:
        Draft202012Validator({"$ref": schema_id}, registry=self.registry).validate(
            payload
        )

    def test_all_14_contracts_validate_and_roundtrip_with_exact_identity(self) -> None:
        for schema_id, record in self.records.items():
            with self.subTest(schema=schema_id):
                wire = record.to_dict()
                self._validate(schema_id, wire)
                reconstructed = type(record).from_dict(wire)
                self.assertEqual(reconstructed, record)
                self.assertEqual(reconstructed.identity, record.identity)

    def test_v2_index_compatibility_and_catalog_verification_pass(self) -> None:
        index = json.loads((REPO_ROOT / "schemas/v2/index.json").read_text())
        entry = next(
            item
            for item in index["schemas"]
            if item["file"] == "cross-provider-collaboration.schema.json"
        )
        expected = set(self.records)
        self.assertEqual(entry["root_id"], self.document["$id"])
        self.assertEqual(set(entry["public_ids"]), expected)
        compat = json.loads((REPO_ROOT / "schemas/v2/compatibility.json").read_text())
        self.assertTrue(expected <= set(compat["write_contracts"]))
        verified = schema_catalog.verify_schema_catalog("v2", REPO_ROOT / "schemas/v2")
        self.assertTrue(verified)

    def test_unknown_fields_are_rejected_by_schema_and_contract_reader(self) -> None:
        for schema_id, record in self.records.items():
            mutated = {**record.to_dict(), "unexpected_field": "forged"}
            with self.subTest(schema=schema_id):
                errors = list(
                    Draft202012Validator(
                        {"$ref": schema_id}, registry=self.registry
                    ).iter_errors(mutated)
                )
                self.assertTrue(errors)
                with self.assertRaises(ContractValidationError):
                    type(record).from_dict(mutated)

    def test_exact_artifact_rejects_mutable_branch_or_title_custody(self) -> None:
        repo = _cid("repo-1")
        for bad_custody in (
            "refs/heads/main",
            "branch:feature-x",
            "tag:v1.0",
            "title:Design Doc",
        ):
            with self.subTest(custody=bad_custody):
                with self.assertRaises(ContractValidationError):
                    ExactArtifactRef(
                        repository_identity=repo,
                        artifact_path="src/app.py",
                        content_identity=_cid("blob-1"),
                        custody_reference=bad_custody,
                    )

    def test_shared_work_reference_local_path_hint_does_not_alter_canonical_identity(
        self,
    ) -> None:
        ref_a = self.records[COLLABORATION_WORK_REF_SCHEMA]
        assert isinstance(ref_a, SharedWorkReference)
        ref_b = SharedWorkReference(
            project_identity=ref_a.project_identity,
            repository_identity=ref_a.repository_identity,
            work_item_id=ref_a.work_item_id,
            association_status=AssociationStatus.CONFIRMED,
            confirmed_by_member_identity=ref_a.confirmed_by_member_identity,
            local_path_hint="/different/host/path/repo",
            hint_host_scope="workstation-bob",
            hint_collector_identity=_cid("collector-bob"),
        )
        self.assertEqual(ref_a.canonical_work_identity, ref_b.canonical_work_identity)
        with self.assertRaises(ContractValidationError):
            SharedWorkReference(
                project_identity=ref_a.project_identity,
                repository_identity=ref_a.repository_identity,
                work_item_id=ref_a.work_item_id,
                association_status=AssociationStatus.CONFIRMED,
                confirmed_by_member_identity=ref_a.confirmed_by_member_identity,
                local_path_hint="/unscoped/path",
                hint_host_scope=None,
                hint_collector_identity=None,
            )

    def test_surface_capability_invariants_reject_dishonest_reports(self) -> None:
        # Disconnected surface cannot advertise controls or freshness.
        with self.assertRaises(ContractValidationError):
            ProviderSurfaceCapabilityReport(
                provider_id="p",
                surface=ProviderSurfaceKind.DESKTOP,
                coverage=SurfaceCoverageLevel.UNKNOWN,
                observable_events=(),
                available_controls=(ProviderControlKind.NOTIFY,),
                evidence_sources=(),
                freshness_seconds=None,
                known_gaps=("offline",),
                mcp_gateway_scoped_only=False,
                opentelemetry_verified=False,
                opentelemetry_test_evidence_identity=None,
                disconnected=True,
            )
        # MCP gateway must declare mcp_gateway_scoped_only=True.
        with self.assertRaises(ContractValidationError):
            ProviderSurfaceCapabilityReport(
                provider_id="p",
                surface=ProviderSurfaceKind.MCP_GATEWAY,
                coverage=SurfaceCoverageLevel.MCP_GATEWAY_ONLY,
                observable_events=("mcp.tool.called",),
                available_controls=(),
                evidence_sources=(EvidenceSourceKind.COLLECTOR_OBSERVATION,),
                freshness_seconds=5,
                known_gaps=("non-mcp-unobserved",),
                mcp_gateway_scoped_only=False,
                opentelemetry_verified=False,
                opentelemetry_test_evidence_identity=None,
                disconnected=False,
            )
        # OpenTelemetry verified claim requires working test evidence identity.
        with self.assertRaises(ContractValidationError):
            ProviderSurfaceCapabilityReport(
                provider_id="p",
                surface=ProviderSurfaceKind.CLI,
                coverage=SurfaceCoverageLevel.NATIVE_TELEMETRY,
                observable_events=("run.started",),
                available_controls=(),
                evidence_sources=(EvidenceSourceKind.COLLECTOR_OBSERVATION,),
                freshness_seconds=5,
                known_gaps=(),
                mcp_gateway_scoped_only=False,
                opentelemetry_verified=True,
                opentelemetry_test_evidence_identity=None,
                disconnected=False,
            )

    def test_receipt_handoff_revision_and_mismatch_invariants_are_enforced(
        self,
    ) -> None:
        receipt = self.records[COLLABORATION_RUN_RECEIPT_SCHEMA]
        assert isinstance(receipt, PerRunRevisionReceipt)
        # Receipt can never claim artifact_compliance_proven=True.
        bad_compliance = copy.deepcopy(receipt.to_dict())
        bad_compliance["artifact_compliance_proven"] = True
        with self.assertRaises(ContractValidationError):
            PerRunRevisionReceipt.from_dict(bad_compliance)

        # Delivered receipt cannot claim incorporation_proven=True.
        bad_delivered = copy.deepcopy(receipt.to_dict())
        bad_delivered["state"] = RunReceiptState.DELIVERED.value
        bad_delivered["control_used"] = ProviderControlKind.DELIVER_CONTEXT.value
        bad_delivered["checkpoint_identity"] = None
        bad_delivered["incorporation_proven"] = True
        with self.assertRaises(ContractValidationError):
            PerRunRevisionReceipt.from_dict(bad_delivered)

        # Handoff cannot claim incorporation.
        handoff = self.records[COLLABORATION_HANDOFF_SCHEMA]
        assert isinstance(handoff, CollaborationHandoff)
        bad_handoff = copy.deepcopy(handoff.to_dict())
        bad_handoff["claims_incorporation"] = True
        with self.assertRaises(ContractValidationError):
            CollaborationHandoff.from_dict(bad_handoff)

        # Heuristic mismatch cannot be auto_hold_eligible.
        mismatch = self.records[COLLABORATION_MISMATCH_CANDIDATE_SCHEMA]
        assert isinstance(mismatch, EvidenceMismatchCandidate)
        bad_heuristic = copy.deepcopy(mismatch.to_dict())
        bad_heuristic["mismatch_kind"] = MismatchKind.HEURISTIC_DRIFT.value
        bad_heuristic["auto_hold_eligible"] = True
        with self.assertRaises(ContractValidationError):
            EvidenceMismatchCandidate.from_dict(bad_heuristic)

        # Finding cannot be serialized as RequirementRevision.
        revision = self.records[COLLABORATION_REQUIREMENT_REVISION_SCHEMA]
        assert isinstance(revision, RequirementRevision)
        bad_rev = copy.deepcopy(revision.to_dict())
        bad_rev["state"] = WorkRecordState.FINDING.value
        with self.assertRaises(ContractValidationError):
            RequirementRevision.from_dict(bad_rev)


if __name__ == "__main__":
    unittest.main()
