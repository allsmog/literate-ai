"""Reusable provider adapters and reference consuming-application seam (ADR 0065).

Provider adapters normalize observations and surface capabilities without owning
team enrollment, shared storage, or conversation archives. The reference
consuming application demonstrates the ADR 0065 boundary: it owns authenticated
enrollment, member permissions, revision leadership, shared work state, and
controlled enforcement boundaries while reusing framework validators.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from literate_ai.application.collaboration import (
    BoundaryEnforcementPolicy,
    CollaborationError,
    DurableObservationQueue,
    ObservationSyncStream,
    RequirementRevisionLedger,
    assemble_scoped_context_package,
    confirm_work_association,
    create_collaboration_handoff,
    derive_checkpoint_identity,
    detect_assumption_mismatches,
    record_per_run_receipt,
    validate_artifact_acceptance_boundary,
    validate_authenticated_run,
    validate_context_delivery,
    verify_per_run_receipt,
)
from literate_ai.application.collaboration_authentication import (
    CollaborationSigningCredential,
    sign_membership_mapping_payload,
    sign_observation_event_payload,
)
from literate_ai.contracts.collaboration import (
    AgentRunRecord,
    AuthenticatedMembershipMapping,
    CostBasisStatus,
    EvidenceSourceKind,
    EvidenceVisibility,
    ExactArtifactRef,
    MemberPermission,
    ProviderControlKind,
    ProviderSurfaceCapabilityReport,
    ProviderSurfaceKind,
    RequirementRevision,
    RunObservationEvent,
    SharedWorkReference,
    SurfaceCoverageLevel,
    WorkRecordState,
    WorkspaceMember,
)
from literate_ai.contracts.collaboration_receipts import (
    ArtifactAcceptanceBoundaryCheck,
    CollaborationHandoff,
    EvidenceMismatchCandidate,
    ObservationSyncAck,
    PerRunRevisionReceipt,
    RunReceiptState,
    ScopedContextPackage,
)
from literate_ai.contracts.identity import ContentIdentity, canonical_identity


class ProviderSurfaceAdapter:
    """Base framework adapter normalizing one provider surface truthfully."""

    def __init__(
        self,
        *,
        provider_id: str,
        surface: ProviderSurfaceKind,
        collector_credential: CollaborationSigningCredential,
        source_id: str,
        capability: ProviderSurfaceCapabilityReport,
        use_local_queue: bool = False,
    ) -> None:
        if capability.provider_id != provider_id or capability.surface != surface:
            raise CollaborationError(
                "collaboration.capability_mismatch",
                "adapter provider_id/surface must match capability report",
            )
        self.provider_id = provider_id
        self.surface = surface
        self.collector_credential = collector_credential
        self.source_id = source_id
        self.capability = capability
        self.queue = (
            DurableObservationQueue(source_id, collector_credential.principal_identity)
            if use_local_queue
            else None
        )
        self._next_sequence = 1

    @property
    def collector_identity(self) -> ContentIdentity:
        return self.collector_credential.principal_identity

    def emit_observation(
        self,
        *,
        event_id: str,
        run_identity: ContentIdentity,
        evidence_source: EvidenceSourceKind,
        record_state: WorkRecordState,
        summary: str,
        observed_at_ms: int,
        artifact_refs: Sequence[ExactArtifactRef] = (),
        assumptions: Sequence[str] = (),
        visibility: EvidenceVisibility = EvidenceVisibility.WORKSPACE,
        allowed_member_identities: Sequence[ContentIdentity] = (),
        contains_full_transcript: bool = False,
        sequence_override: int | None = None,
        enqueue_if_queued: bool = True,
    ) -> RunObservationEvent:
        if self.capability.disconnected or self.capability.coverage in {
            SurfaceCoverageLevel.UNKNOWN,
            SurfaceCoverageLevel.UNSUPPORTED,
        }:
            raise CollaborationError(
                "collaboration.surface_unavailable",
                f"surface {self.provider_id}/{self.surface.value} cannot emit "
                "observations while disconnected or unsupported",
            )
        sequence = (
            sequence_override if sequence_override is not None else self._next_sequence
        )
        self._next_sequence = max(self._next_sequence, sequence + 1)
        ordered_allowed = tuple(
            sorted(set(allowed_member_identities), key=lambda item: item.uri)
        )
        ordered_assumptions = tuple(sorted(set(assumptions)))
        ordered_artifacts = tuple(artifact_refs)
        provenance_identity = canonical_identity(
            {
                "schema": "literate-ai/collaboration-provenance@1",
                "provider_id": self.provider_id,
                "surface": self.surface.value,
                "collector_identity": self.collector_identity.uri,
                "source_id": self.source_id,
                "source_sequence": sequence,
                "event_id": event_id,
            }
        )
        unsigned = {
            "schema": RunObservationEvent.SCHEMA,
            "event_id": event_id,
            "source_id": self.source_id,
            "source_sequence": sequence,
            "collector_identity": self.collector_identity.uri,
            "run_identity": run_identity.uri,
            "provenance_identity": provenance_identity.uri,
            "evidence_source": evidence_source.value,
            "record_state": record_state.value,
            "visibility": visibility.value,
            "allowed_member_identities": [item.uri for item in ordered_allowed],
            "contains_full_transcript": contains_full_transcript,
            "summary": summary,
            "artifact_refs": [item.to_dict() for item in ordered_artifacts],
            "assumptions": list(ordered_assumptions),
            "observed_at_ms": observed_at_ms,
        }
        signature = sign_observation_event_payload(unsigned, self.collector_credential)
        event = RunObservationEvent(
            event_id=event_id,
            source_id=self.source_id,
            source_sequence=sequence,
            collector_identity=self.collector_identity,
            run_identity=run_identity,
            provenance_identity=provenance_identity,
            evidence_source=evidence_source,
            record_state=record_state,
            visibility=visibility,
            allowed_member_identities=ordered_allowed,
            contains_full_transcript=contains_full_transcript,
            summary=summary,
            artifact_refs=ordered_artifacts,
            assumptions=ordered_assumptions,
            observed_at_ms=observed_at_ms,
            provenance_signature=signature,
        )
        if self.queue is not None and enqueue_if_queued:
            self.queue.enqueue(event)
        return event


def create_cli_surface_adapter(
    *,
    provider_id: str,
    collector_credential: CollaborationSigningCredential,
    source_id: str,
    freshness_seconds: int = 5,
    opentelemetry_test_evidence_identity: ContentIdentity | None = None,
) -> ProviderSurfaceAdapter:
    """Adapter for a local CLI surface with durable outgoing queue and checkpoints."""

    capability = ProviderSurfaceCapabilityReport(
        provider_id=provider_id,
        surface=ProviderSurfaceKind.CLI,
        coverage=SurfaceCoverageLevel.ADAPTER_OBSERVED,
        observable_events=(
            "artifact.written",
            "checkpoint.confirmed",
            "run.started",
            "test.observed",
        ),
        available_controls=(
            ProviderControlKind.CHECKPOINT_CONFIRM,
            ProviderControlKind.DELIVER_CONTEXT,
            ProviderControlKind.MANUAL_REFRESH,
            ProviderControlKind.NOTIFY,
        ),
        evidence_sources=(
            EvidenceSourceKind.AGENT_STATEMENT,
            EvidenceSourceKind.COLLECTOR_OBSERVATION,
            EvidenceSourceKind.EXTERNAL_TEST_RESULT,
        ),
        freshness_seconds=freshness_seconds,
        known_gaps=(
            "full-transcripts-not-collected-by-default",
            "interactive-shell-outside-collector-scope-unobserved",
        ),
        mcp_gateway_scoped_only=False,
        opentelemetry_verified=opentelemetry_test_evidence_identity is not None,
        opentelemetry_test_evidence_identity=opentelemetry_test_evidence_identity,
        disconnected=False,
    )
    return ProviderSurfaceAdapter(
        provider_id=provider_id,
        surface=ProviderSurfaceKind.CLI,
        collector_credential=collector_credential,
        source_id=source_id,
        capability=capability,
        use_local_queue=True,
    )


def create_hosted_web_surface_adapter(
    *,
    provider_id: str,
    collector_credential: CollaborationSigningCredential,
    source_id: str,
    surface: ProviderSurfaceKind = ProviderSurfaceKind.HOSTED,
    supports_checkpoint_confirm: bool = False,
    freshness_seconds: int = 15,
) -> ProviderSurfaceAdapter:
    """Adapter for a hosted or web surface using authorized platform facilities."""

    if surface not in {ProviderSurfaceKind.HOSTED, ProviderSurfaceKind.WEB}:
        raise CollaborationError(
            "collaboration.capability_mismatch",
            "hosted/web surface adapter requires hosted or web surface kind",
        )
    controls = [
        ProviderControlKind.DELIVER_CONTEXT,
        ProviderControlKind.MANUAL_REFRESH,
        ProviderControlKind.NOTIFY,
    ]
    gaps = ["no-local-collector-installed-on-hosted-surface"]
    if supports_checkpoint_confirm:
        controls.append(ProviderControlKind.CHECKPOINT_CONFIRM)
    else:
        gaps.append("checkpoint-confirmation-unsupported-on-surface")
    capability = ProviderSurfaceCapabilityReport(
        provider_id=provider_id,
        surface=surface,
        coverage=SurfaceCoverageLevel.NATIVE_TELEMETRY,
        observable_events=(
            "artifact.written",
            "context.delivered",
            "run.started",
        ),
        available_controls=tuple(sorted(controls, key=lambda item: item.value)),
        evidence_sources=(
            EvidenceSourceKind.AGENT_STATEMENT,
            EvidenceSourceKind.COLLECTOR_OBSERVATION,
        ),
        freshness_seconds=freshness_seconds,
        known_gaps=tuple(sorted(gaps)),
        mcp_gateway_scoped_only=False,
        opentelemetry_verified=False,
        opentelemetry_test_evidence_identity=None,
        disconnected=False,
    )
    return ProviderSurfaceAdapter(
        provider_id=provider_id,
        surface=surface,
        collector_credential=collector_credential,
        source_id=source_id,
        capability=capability,
        use_local_queue=False,
    )


def create_mcp_gateway_surface_adapter(
    *,
    provider_id: str,
    collector_credential: CollaborationSigningCredential,
    source_id: str,
    freshness_seconds: int = 10,
) -> ProviderSurfaceAdapter:
    """Adapter honestly scoping observation strictly to MCP gateway traffic."""

    capability = ProviderSurfaceCapabilityReport(
        provider_id=provider_id,
        surface=ProviderSurfaceKind.MCP_GATEWAY,
        coverage=SurfaceCoverageLevel.MCP_GATEWAY_ONLY,
        observable_events=("mcp.tool.called", "mcp.tool.result"),
        available_controls=(
            ProviderControlKind.MANUAL_REFRESH,
            ProviderControlKind.NOTIFY,
        ),
        evidence_sources=(EvidenceSourceKind.COLLECTOR_OBSERVATION,),
        freshness_seconds=freshness_seconds,
        known_gaps=(
            "local-file-edits-outside-mcp-unobserved",
            "non-mcp-agent-session-activity-unobserved",
        ),
        mcp_gateway_scoped_only=True,
        opentelemetry_verified=False,
        opentelemetry_test_evidence_identity=None,
        disconnected=False,
    )
    return ProviderSurfaceAdapter(
        provider_id=provider_id,
        surface=ProviderSurfaceKind.MCP_GATEWAY,
        collector_credential=collector_credential,
        source_id=source_id,
        capability=capability,
        use_local_queue=False,
    )


def create_unsupported_surface_adapter(
    *,
    provider_id: str,
    surface: ProviderSurfaceKind,
    collector_credential: CollaborationSigningCredential,
    source_id: str,
    disconnected: bool = True,
    coverage: SurfaceCoverageLevel = SurfaceCoverageLevel.UNSUPPORTED,
) -> ProviderSurfaceAdapter:
    """Adapter truthfully reporting unknown/unsupported coverage and zero controls."""

    capability = ProviderSurfaceCapabilityReport(
        provider_id=provider_id,
        surface=surface,
        coverage=coverage,
        observable_events=(),
        available_controls=(),
        evidence_sources=(),
        freshness_seconds=None,
        known_gaps=(
            "surface-disconnected-or-unsupported",
            "telemetry-absent-status-unknown",
        ),
        mcp_gateway_scoped_only=surface is ProviderSurfaceKind.MCP_GATEWAY,
        opentelemetry_verified=False,
        opentelemetry_test_evidence_identity=None,
        disconnected=disconnected,
    )
    return ProviderSurfaceAdapter(
        provider_id=provider_id,
        surface=surface,
        collector_credential=collector_credential,
        source_id=source_id,
        capability=capability,
        use_local_queue=False,
    )


@dataclass(frozen=True, slots=True)
class SharedWorkView:
    """Read-only shared work summary exposing coverage, revisions, and receipts."""

    workspace_identity: ContentIdentity
    work_item_id: str
    current_revision: RequirementRevision | None
    runs: tuple[AgentRunRecord, ...]
    receipts: tuple[PerRunRevisionReceipt, ...]
    mismatches: tuple[EvidenceMismatchCandidate, ...]
    surface_capabilities: tuple[ProviderSurfaceCapabilityReport, ...]
    unknown_cost_run_identities: tuple[ContentIdentity, ...]


class ReferenceCollaborationApplication:
    """Reference consuming application demonstrating the ADR 0065 boundary.

    Owns authenticated enrollment, member permissions, revocation, shared work
    storage, revision leadership, sync ingestion, and controlled enforcement
    points, while reusing only the framework's portable contracts and validators.
    """

    def __init__(
        self,
        *,
        workspace_identity: ContentIdentity,
        issuer_credential: CollaborationSigningCredential,
        receipt_credential: CollaborationSigningCredential,
    ) -> None:
        self.workspace_identity = workspace_identity
        self.issuer_credential = issuer_credential
        self.receipt_credential = receipt_credential
        self._members: dict[ContentIdentity, WorkspaceMember] = {}
        self._mappings: dict[ContentIdentity, AuthenticatedMembershipMapping] = {}
        self._collector_credentials: dict[
            ContentIdentity, CollaborationSigningCredential
        ] = {}
        self._capabilities: dict[ContentIdentity, ProviderSurfaceCapabilityReport] = {}
        self._runs: dict[ContentIdentity, AgentRunRecord] = {}
        self._ledgers: dict[str, RequirementRevisionLedger] = {}
        self._receipts: dict[
            tuple[ContentIdentity, ContentIdentity], PerRunRevisionReceipt
        ] = {}
        self.sync_stream = ObservationSyncStream()

    def enroll_member(
        self,
        *,
        member_identity: ContentIdentity,
        display_handle: str,
        permissions: Sequence[MemberPermission],
        enrollment_provenance_identity: ContentIdentity,
    ) -> WorkspaceMember:
        member = WorkspaceMember(
            workspace_identity=self.workspace_identity,
            member_identity=member_identity,
            display_handle=display_handle,
            permissions=tuple(sorted(set(permissions), key=lambda item: item.value)),
            revoked=False,
            enrollment_provenance_identity=enrollment_provenance_identity,
        )
        self._members[member_identity] = member
        return member

    def revoke_member(self, member_identity: ContentIdentity) -> WorkspaceMember:
        existing = self._members[member_identity]
        revoked = WorkspaceMember(
            workspace_identity=existing.workspace_identity,
            member_identity=existing.member_identity,
            display_handle=existing.display_handle,
            permissions=existing.permissions,
            revoked=True,
            enrollment_provenance_identity=existing.enrollment_provenance_identity,
        )
        self._members[member_identity] = revoked
        return revoked

    def authorize_provider_connection(
        self,
        *,
        member_identity: ContentIdentity,
        provider_id: str,
        provider_account_id: str,
        connection_identity: ContentIdentity,
        collector_credential: CollaborationSigningCredential,
        issued_at_ms: int,
        expires_at_ms: int,
    ) -> AuthenticatedMembershipMapping:
        member = self._members.get(member_identity)
        if member is None or member.revoked:
            raise CollaborationError(
                "collaboration.membership_revoked",
                "cannot authorize provider connection for unknown or revoked member",
            )
        collector_id = collector_credential.principal_identity
        unsigned = {
            "schema": AuthenticatedMembershipMapping.SCHEMA,
            "workspace_identity": self.workspace_identity.uri,
            "member_identity": member_identity.uri,
            "provider_id": provider_id,
            "provider_account_id": provider_account_id,
            "connection_identity": connection_identity.uri,
            "collector_identity": collector_id.uri,
            "issuer_identity": self.issuer_credential.principal_identity.uri,
            "issued_at_ms": issued_at_ms,
            "expires_at_ms": expires_at_ms,
            "revoked": False,
        }
        signature = sign_membership_mapping_payload(unsigned, self.issuer_credential)
        mapping = AuthenticatedMembershipMapping(
            workspace_identity=self.workspace_identity,
            member_identity=member_identity,
            provider_id=provider_id,
            provider_account_id=provider_account_id,
            connection_identity=connection_identity,
            collector_identity=collector_id,
            issuer_identity=self.issuer_credential.principal_identity,
            issued_at_ms=issued_at_ms,
            expires_at_ms=expires_at_ms,
            revoked=False,
            attestation_signature=signature,
        )
        self._mappings[mapping.identity] = mapping
        self._collector_credentials[collector_id] = collector_credential
        return mapping

    def register_surface_capability(
        self, capability: ProviderSurfaceCapabilityReport
    ) -> None:
        self._capabilities[capability.identity] = capability

    def register_run(
        self,
        run: AgentRunRecord,
        *,
        mapping: AuthenticatedMembershipMapping,
        capability: ProviderSurfaceCapabilityReport,
        now_ms: int,
    ) -> AgentRunRecord:
        member = self._members.get(run.run_initiator_member_identity)
        if member is None:
            raise CollaborationError(
                "collaboration.membership_spoofed",
                "run initiator is not enrolled in this consuming application",
            )
        validate_authenticated_run(
            run,
            member,
            mapping,
            capability,
            issuer_credential=self.issuer_credential,
            now_ms=now_ms,
        )
        self._capabilities[capability.identity] = capability
        self._runs[run.run_identity] = run
        return run

    def confirm_work_reference(
        self,
        proposed: SharedWorkReference,
        confirming_member_identity: ContentIdentity,
    ) -> SharedWorkReference:
        member = self._members.get(confirming_member_identity)
        if member is None:
            raise CollaborationError(
                "collaboration.permission_denied",
                "unknown confirming member",
            )
        return confirm_work_association(proposed, member)

    def ingest_observations(
        self,
        adapter: ProviderSurfaceAdapter,
        events: Sequence[RunObservationEvent],
        *,
        synced_at_ms: int,
    ) -> ObservationSyncAck:
        collector_cred = self._collector_credentials.get(adapter.collector_identity)
        if collector_cred is None:
            raise CollaborationError(
                "collaboration.collector_unauthorized",
                "collector is not authorized in this consuming application",
            )
        ack = self.sync_stream.ingest_batch(
            adapter.source_id,
            adapter.collector_identity,
            events,
            collector_credential=collector_cred,
            synced_at_ms=synced_at_ms,
        )
        if adapter.queue is not None:
            adapter.queue.apply_ack(ack)
        return ack

    def approve_requirement_revision(
        self,
        *,
        work_item_id: str,
        expected_prior_revision_identity: ContentIdentity | None,
        author_member_identity: ContentIdentity,
        approver_member_identity: ContentIdentity,
        decision_owner_member_identity: ContentIdentity,
        objective: str,
        acceptance_criteria: Sequence[str],
        constraints: Sequence[str],
        dependencies: Sequence[str],
        assigned_run_identities: Sequence[ContentIdentity],
        evidence_identities: Sequence[ContentIdentity],
        approved_at_ms: int,
        proposed_state: WorkRecordState = WorkRecordState.ACCEPTED_DECISION,
    ) -> RequirementRevision:
        ledger = self._ledgers.setdefault(
            work_item_id,
            RequirementRevisionLedger(self.workspace_identity, work_item_id),
        )
        author = self._members.get(author_member_identity)
        approver = self._members.get(approver_member_identity)
        owner = self._members.get(decision_owner_member_identity)
        if author is None or approver is None or owner is None:
            raise CollaborationError(
                "collaboration.permission_denied",
                "author, approver, and decision owner must be enrolled members",
            )
        return ledger.approve_revision(
            expected_prior_revision_identity=expected_prior_revision_identity,
            author=author,
            approver=approver,
            decision_owner=owner,
            objective=objective,
            acceptance_criteria=acceptance_criteria,
            constraints=constraints,
            dependencies=dependencies,
            assigned_run_identities=assigned_run_identities,
            evidence_identities=evidence_identities,
            approved_at_ms=approved_at_ms,
            proposed_state=proposed_state,
        )

    def deliver_context_and_record_receipt(
        self,
        *,
        run_identity: ContentIdentity,
        work_item_id: str,
        actor_member_identity: ContentIdentity,
        state: RunReceiptState,
        now_ms: int,
        control_used: ProviderControlKind | None = None,
        checkpoint_label: str | None = None,
        explicit_requested_evidence_identities: Sequence[ContentIdentity] | None = None,
        allow_restricted_inclusion: bool = True,
    ) -> tuple[ScopedContextPackage | None, PerRunRevisionReceipt]:
        run = self._runs[run_identity]
        ledger = self._ledgers[work_item_id]
        revision = ledger.current
        assert revision is not None
        capability = self._capabilities[run.capability_report_identity]
        actor = self._members[actor_member_identity]
        target_member = self._members[run.run_initiator_member_identity]

        package: ScopedContextPackage | None = None
        if state in {
            RunReceiptState.DELIVERED,
            RunReceiptState.APPLICATION_CONFIRMED,
            RunReceiptState.APPLICATION_UNCONFIRMED,
        }:
            all_events = self.sync_stream.all_events()
            package = assemble_scoped_context_package(
                target_run=run,
                target_member=target_member,
                requirement_revision=revision,
                candidate_events=all_events,
                assembled_at_ms=now_ms,
                explicit_requested_evidence_identities=explicit_requested_evidence_identities,
                allow_restricted_inclusion=allow_restricted_inclusion,
            )
            validate_context_delivery(
                package,
                target_member,
                {ev.identity: ev for ev in all_events},
            )

        checkpoint_id: ContentIdentity | None = None
        if state is RunReceiptState.APPLICATION_CONFIRMED:
            if checkpoint_label is None:
                raise CollaborationError(
                    "collaboration.incorporation_unproven",
                    "checkpoint_label is required for application-confirmed receipt",
                )
            checkpoint_id = derive_checkpoint_identity(
                run_identity=run.run_identity,
                requirement_revision_identity=revision.identity,
                checkpoint_label=checkpoint_label,
                recorded_at_ms=now_ms,
            )

        receipt = record_per_run_receipt(
            run=run,
            requirement_revision=revision,
            capability=capability,
            actor=actor,
            state=state,
            receipt_credential=self.receipt_credential,
            recorded_at_ms=now_ms,
            control_used=control_used,
            checkpoint_identity=checkpoint_id,
            context_package_identity=None if package is None else package.identity,
        )
        verify_per_run_receipt(
            receipt,
            run=run,
            requirement_revision=revision,
            capability=capability,
            receipt_credential=self.receipt_credential,
        )
        self._receipts[(run.run_identity, revision.identity)] = receipt
        return package, receipt

    def create_handoff(
        self,
        *,
        from_run_identity: ContentIdentity,
        to_member_identity: ContentIdentity,
        work_item_id: str,
        evidence_identities: Sequence[ContentIdentity],
        established_findings: Sequence[str],
        accepted_constraints: Sequence[str],
        remaining_uncertainty: Sequence[str],
        created_at_ms: int,
    ) -> CollaborationHandoff:
        run = self._runs[from_run_identity]
        from_member = self._members[run.run_initiator_member_identity]
        to_member = self._members[to_member_identity]
        revision = self._ledgers[work_item_id].current
        assert revision is not None
        events: list[RunObservationEvent] = []
        for ev_id in evidence_identities:
            found = self.sync_stream.event_by_identity(ev_id)
            if found is None:
                raise CollaborationError(
                    "collaboration.evidence_missing",
                    f"handoff evidence {ev_id.uri} not found",
                )
            events.append(found)
        return create_collaboration_handoff(
            from_run=run,
            from_member=from_member,
            to_member=to_member,
            requirement_revision=revision,
            evidence_events=events,
            established_findings=established_findings,
            accepted_constraints=accepted_constraints,
            remaining_uncertainty=remaining_uncertainty,
            created_at_ms=created_at_ms,
        )

    def check_artifact_boundary(
        self,
        *,
        work_item_id: str,
        artifact_refs: Sequence[ExactArtifactRef],
        evidence_events: Sequence[RunObservationEvent],
        evidence_requirement_revision_identity: ContentIdentity,
        policy: BoundaryEnforcementPolicy,
        approver_member_identity: ContentIdentity | None,
        checked_at_ms: int,
        outcome_notes: str,
        mismatch_candidates: Sequence[EvidenceMismatchCandidate] = (),
        request_auto_hold: bool = False,
        fail_closed_on_refusal: bool = False,
    ) -> ArtifactAcceptanceBoundaryCheck:
        revision = self._ledgers[work_item_id].current
        assert revision is not None
        approver = (
            None
            if approver_member_identity is None
            else self._members.get(approver_member_identity)
        )
        return validate_artifact_acceptance_boundary(
            requirement_revision=revision,
            artifact_refs=artifact_refs,
            evidence_events=evidence_events,
            evidence_requirement_revision_identity=evidence_requirement_revision_identity,
            policy=policy,
            approver=approver,
            checked_at_ms=checked_at_ms,
            outcome_notes=outcome_notes,
            collector_credentials=self._collector_credentials,
            mismatch_candidates=mismatch_candidates,
            request_auto_hold=request_auto_hold,
            fail_closed_on_refusal=fail_closed_on_refusal,
        )

    def shared_work_view(
        self,
        work_item_id: str,
        *,
        policy_allows_auto_hold: bool = False,
    ) -> SharedWorkView:
        ledger = self._ledgers.get(work_item_id)
        current = None if ledger is None else ledger.current
        runs = tuple(
            sorted(
                (
                    run
                    for run in self._runs.values()
                    if run.work_reference.work_item_id == work_item_id
                ),
                key=lambda item: item.run_identity.uri,
            )
        )
        run_ids = {run.run_identity for run in runs}
        events = tuple(
            ev for ev in self.sync_stream.all_events() if ev.run_identity in run_ids
        )
        mismatches = (
            ()
            if current is None
            else detect_assumption_mismatches(
                current, events, policy_allows_auto_hold=policy_allows_auto_hold
            )
        )
        receipts = tuple(
            sorted(
                (
                    receipt
                    for receipt in self._receipts.values()
                    if receipt.work_item_id == work_item_id
                ),
                key=lambda item: (
                    item.requirement_revision_number,
                    item.run_identity.uri,
                ),
            )
        )
        capabilities = tuple(
            sorted(
                {
                    self._capabilities[run.capability_report_identity]
                    for run in runs
                    if run.capability_report_identity in self._capabilities
                },
                key=lambda item: (item.provider_id, item.surface.value),
            )
        )
        unknown_cost_runs = tuple(
            run.run_identity
            for run in runs
            if run.cost_basis_status is CostBasisStatus.UNKNOWN
        )
        return SharedWorkView(
            workspace_identity=self.workspace_identity,
            work_item_id=work_item_id,
            current_revision=current,
            runs=runs,
            receipts=receipts,
            mismatches=mismatches,
            surface_capabilities=capabilities,
            unknown_cost_run_identities=unknown_cost_runs,
        )


def collector_credentials_map(
    adapters: Sequence[ProviderSurfaceAdapter],
) -> Mapping[ContentIdentity, CollaborationSigningCredential]:
    """Return a collector_identity -> credential lookup map for validator calls."""

    return {
        adapter.collector_identity: adapter.collector_credential for adapter in adapters
    }
