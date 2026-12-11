"""Reusable framework validators and services for ADR 0065 collaboration.

The framework owns identity/attribution validation, durable observation sync
with deduplication and explicit gap tracking, optimistic-concurrency revision
validation, deterministic assumption mismatch detection, access-checked context
and handoff assembly, per-run receipt attribution/verification, and artifact
acceptance boundary checks.

Consuming applications own authenticated enrollment, member permissions,
durable storage, network transport, presentation, and enforcement policies.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from literate_ai.application.collaboration_authentication import (
    CollaborationAuthenticationError,
    CollaborationSigningCredential,
    sign_run_receipt_payload,
    verify_membership_mapping_signature,
    verify_observation_event_signature,
    verify_run_receipt_signature,
)
from literate_ai.contracts.collaboration import (
    AgentRunRecord,
    AssociationStatus,
    AuthenticatedMembershipMapping,
    EvidenceVisibility,
    ExactArtifactRef,
    MemberPermission,
    ProviderControlKind,
    ProviderSurfaceCapabilityReport,
    RequirementRevision,
    RunObservationEvent,
    SharedWorkReference,
    WorkRecordState,
    WorkspaceMember,
)
from literate_ai.contracts.collaboration_receipts import (
    AcceptanceDisposition,
    ArtifactAcceptanceBoundaryCheck,
    CollaborationHandoff,
    EnforcementBoundaryKind,
    EvidenceMismatchCandidate,
    MismatchKind,
    ObservationSyncAck,
    PerRunRevisionReceipt,
    RunReceiptState,
    ScopedContextPackage,
)
from literate_ai.contracts.identity import ContentIdentity, canonical_identity


class CollaborationError(ValueError):
    """Fail-closed collaboration contract, attribution, conflict, or policy error."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def _deny(code: str, message: str) -> None:
    raise CollaborationError(code, message)


def validate_authenticated_run(
    run: AgentRunRecord,
    member: WorkspaceMember,
    mapping: AuthenticatedMembershipMapping,
    capability: ProviderSurfaceCapabilityReport,
    *,
    issuer_credential: CollaborationSigningCredential,
    now_ms: int,
    allow_ambiguous_association: bool = False,
) -> None:
    """Fail-closed verification of run attribution, enrollment, and surface binding."""

    try:
        verify_membership_mapping_signature(mapping, issuer_credential)
    except CollaborationAuthenticationError as exc:
        _deny("collaboration.membership_spoofed", str(exc))

    if member.revoked:
        _deny(
            "collaboration.membership_revoked",
            f"member {member.display_handle} is revoked",
        )
    if mapping.revoked:
        _deny(
            "collaboration.membership_revoked",
            "authenticated membership mapping is revoked",
        )
    if not mapping.issued_at_ms <= now_ms <= mapping.expires_at_ms:
        _deny(
            "collaboration.membership_expired",
            "authenticated membership mapping is outside its validity window",
        )
    if (
        run.workspace_identity != member.workspace_identity
        or run.workspace_identity != mapping.workspace_identity
    ):
        _deny(
            "collaboration.workspace_mismatch",
            "run, member, and membership mapping must belong to the same workspace",
        )
    if run.membership_mapping_identity != mapping.identity:
        _deny(
            "collaboration.membership_spoofed",
            "run membership_mapping_identity does not match verified mapping",
        )
    if mapping.member_identity != member.member_identity:
        _deny(
            "collaboration.membership_spoofed",
            "membership mapping does not bind the supplied workspace member",
        )
    if run.run_initiator_member_identity != member.member_identity:
        _deny(
            "collaboration.membership_spoofed",
            "run initiator does not match authenticated mapped member",
        )
    if (
        run.provider_id != mapping.provider_id
        or run.provider_account_id != mapping.provider_account_id
        or run.connection_identity != mapping.connection_identity
        or run.collector_identity != mapping.collector_identity
    ):
        _deny(
            "collaboration.membership_spoofed",
            "run provider/account/connection/collector does not match "
            "authenticated mapping",
        )
    if run.capability_report_identity != capability.identity:
        _deny(
            "collaboration.capability_mismatch",
            "run capability_report_identity does not match supplied capability report",
        )
    if run.provider_id != capability.provider_id or run.surface != capability.surface:
        _deny(
            "collaboration.capability_mismatch",
            "run provider/surface does not match capability report",
        )
    if (
        not allow_ambiguous_association
        and run.work_reference.association_status
        is AssociationStatus.PROPOSED_AMBIGUOUS
    ):
        _deny(
            "collaboration.ambiguous_association",
            "ambiguous semantic work association requires explicit member confirmation",
        )


def confirm_work_association(
    proposed: SharedWorkReference,
    confirming_member: WorkspaceMember,
) -> SharedWorkReference:
    """Promote an ambiguous work association only with explicit member permission."""

    if not confirming_member.has_permission(MemberPermission.CONFIRM_ASSOCIATION):
        _deny(
            "collaboration.permission_denied",
            "member lacks confirm-association permission",
        )
    return SharedWorkReference(
        project_identity=proposed.project_identity,
        repository_identity=proposed.repository_identity,
        work_item_id=proposed.work_item_id,
        association_status=AssociationStatus.CONFIRMED,
        confirmed_by_member_identity=confirming_member.member_identity,
        issue_ref=proposed.issue_ref,
        branch_name=proposed.branch_name,
        commit_sha=proposed.commit_sha,
        document_revision_identity=proposed.document_revision_identity,
        local_path_hint=proposed.local_path_hint,
        hint_host_scope=proposed.hint_host_scope,
        hint_collector_identity=proposed.hint_collector_identity,
    )


class DurableObservationQueue:
    """In-memory model of a local collector's durable outgoing observation queue.

    Retains unacknowledged events across offline disconnects and drains only
    events explicitly acknowledged by an ObservationSyncAck without fabricating
    missing sequences.
    """

    def __init__(self, source_id: str, collector_identity: ContentIdentity) -> None:
        self.source_id = source_id
        self.collector_identity = collector_identity
        self._pending: list[RunObservationEvent] = []
        self._acknowledged_ids: set[str] = set()

    def enqueue(self, event: RunObservationEvent) -> None:
        if (
            event.source_id != self.source_id
            or event.collector_identity != self.collector_identity
        ):
            _deny(
                "collaboration.queue_source_mismatch",
                "enqueued event does not match queue source_id and collector_identity",
            )
        if event.event_id not in self._acknowledged_ids:
            self._pending.append(event)

    def pending_events(self) -> tuple[RunObservationEvent, ...]:
        return tuple(self._pending)

    def apply_ack(self, ack: ObservationSyncAck) -> None:
        if (
            ack.source_id != self.source_id
            or ack.collector_identity != self.collector_identity
        ):
            _deny(
                "collaboration.ack_source_mismatch",
                "sync acknowledgement does not match queue source/collector",
            )
        acked = set(ack.accepted_event_ids) | set(ack.deduplicated_event_ids)
        self._acknowledged_ids.update(acked)
        self._pending = [
            item
            for item in self._pending
            if item.event_id not in self._acknowledged_ids
        ]


class ObservationSyncStream:
    """Authoritative observation ingestor with dedup, replay, and gap tracking."""

    def __init__(self) -> None:
        self._events_by_source: dict[str, dict[str, RunObservationEvent]] = defaultdict(
            dict
        )
        self._sequences_by_source: dict[str, dict[int, str]] = defaultdict(dict)
        self._events_by_identity: dict[ContentIdentity, RunObservationEvent] = {}

    def ingest_batch(
        self,
        source_id: str,
        collector_identity: ContentIdentity,
        events: Sequence[RunObservationEvent],
        *,
        collector_credential: CollaborationSigningCredential,
        synced_at_ms: int,
    ) -> ObservationSyncAck:
        accepted: list[str] = []
        deduplicated: list[str] = []
        seen_events = self._events_by_source[source_id]
        seen_sequences = self._sequences_by_source[source_id]

        for event in events:
            if (
                event.source_id != source_id
                or event.collector_identity != collector_identity
            ):
                _deny(
                    "collaboration.sync_source_mismatch",
                    "event source_id or collector_identity does not match stream",
                )
            try:
                verify_observation_event_signature(event, collector_credential)
            except CollaborationAuthenticationError as exc:
                _deny("collaboration.provenance_tampered", str(exc))

            existing = seen_events.get(event.event_id)
            if existing is not None:
                if existing.identity != event.identity:
                    _deny(
                        "collaboration.event_id_conflict",
                        f"replayed event_id {event.event_id} has conflicting payload",
                    )
                deduplicated.append(event.event_id)
                continue

            existing_seq_event_id = seen_sequences.get(event.source_sequence)
            if (
                existing_seq_event_id is not None
                and existing_seq_event_id != event.event_id
            ):
                _deny(
                    "collaboration.sequence_conflict",
                    f"source sequence {event.source_sequence} already bound to "
                    f"{existing_seq_event_id}",
                )

            seen_events[event.event_id] = event
            seen_sequences[event.source_sequence] = event.event_id
            self._events_by_identity[event.identity] = event
            accepted.append(event.event_id)

        missing_ranges, contiguous_ack = self._sequence_state(seen_sequences)
        return ObservationSyncAck(
            source_id=source_id,
            collector_identity=collector_identity,
            acknowledged_through_sequence=contiguous_ack,
            accepted_event_ids=tuple(sorted(set(accepted))),
            deduplicated_event_ids=tuple(sorted(set(deduplicated))),
            missing_sequence_ranges=missing_ranges,
            synced_at_ms=synced_at_ms,
        )

    @staticmethod
    def _sequence_state(
        seen_sequences: Mapping[int, str],
    ) -> tuple[tuple[tuple[int, int], ...], int]:
        if not seen_sequences:
            return (), 0
        highest = max(seen_sequences)
        gaps: list[tuple[int, int]] = []
        gap_start: int | None = None
        for seq in range(1, highest + 1):
            if seq not in seen_sequences:
                if gap_start is None:
                    gap_start = seq
            elif gap_start is not None:
                gaps.append((gap_start, seq - 1))
                gap_start = None
        if gap_start is not None:
            gaps.append((gap_start, highest))
        contiguous = 0
        while contiguous + 1 in seen_sequences:
            contiguous += 1
        return tuple(gaps), contiguous

    def events_for_run(
        self, run_identity: ContentIdentity
    ) -> tuple[RunObservationEvent, ...]:
        matched = [
            event
            for event in self._events_by_identity.values()
            if event.run_identity == run_identity
        ]
        return tuple(
            sorted(matched, key=lambda item: (item.source_id, item.source_sequence))
        )

    def all_events(self) -> tuple[RunObservationEvent, ...]:
        return tuple(
            sorted(
                self._events_by_identity.values(),
                key=lambda item: (item.source_id, item.source_sequence),
            )
        )

    def event_by_identity(
        self, identity: ContentIdentity
    ) -> RunObservationEvent | None:
        return self._events_by_identity.get(identity)


class RequirementRevisionLedger:
    """Versioned shared-intent ledger with permissions and optimistic concurrency."""

    def __init__(self, workspace_identity: ContentIdentity, work_item_id: str) -> None:
        self.workspace_identity = workspace_identity
        self.work_item_id = work_item_id
        self._revisions: list[RequirementRevision] = []

    @property
    def current(self) -> RequirementRevision | None:
        return self._revisions[-1] if self._revisions else None

    @property
    def history(self) -> tuple[RequirementRevision, ...]:
        return tuple(self._revisions)

    def approve_revision(
        self,
        *,
        expected_prior_revision_identity: ContentIdentity | None,
        author: WorkspaceMember,
        approver: WorkspaceMember,
        decision_owner: WorkspaceMember,
        objective: str,
        acceptance_criteria: Sequence[str],
        constraints: Sequence[str],
        dependencies: Sequence[str],
        assigned_run_identities: Sequence[ContentIdentity],
        evidence_identities: Sequence[ContentIdentity],
        approved_at_ms: int,
        proposed_state: WorkRecordState = WorkRecordState.ACCEPTED_DECISION,
    ) -> RequirementRevision:
        if proposed_state is not WorkRecordState.ACCEPTED_DECISION:
            _deny(
                "collaboration.unapproved_state",
                "findings, hypotheses, and proposals cannot be stored as "
                "approved requirement revisions",
            )
        if author.revoked or author.workspace_identity != self.workspace_identity:
            _deny(
                "collaboration.permission_denied",
                "author is not an active member of this workspace",
            )
        if (
            approver.workspace_identity != self.workspace_identity
            or not approver.has_permission(MemberPermission.REVISE_INTENT)
        ):
            _deny(
                "collaboration.permission_denied",
                "approver lacks revise-intent permission",
            )
        if (
            decision_owner.revoked
            or decision_owner.workspace_identity != self.workspace_identity
        ):
            _deny(
                "collaboration.permission_denied",
                "decision owner is not an active member of this workspace",
            )

        current = self.current
        actual_prior = None if current is None else current.identity
        if expected_prior_revision_identity != actual_prior:
            _deny(
                "collaboration.revision_conflict",
                "expected prior revision does not match current approved revision; "
                "reconcile explicitly",
            )

        revision = RequirementRevision(
            workspace_identity=self.workspace_identity,
            work_item_id=self.work_item_id,
            revision_number=1 if current is None else current.revision_number + 1,
            prior_revision_identity=actual_prior,
            state=WorkRecordState.ACCEPTED_DECISION,
            objective=objective,
            acceptance_criteria=tuple(sorted(set(acceptance_criteria))),
            constraints=tuple(sorted(set(constraints))),
            dependencies=tuple(sorted(set(dependencies))),
            assigned_run_identities=tuple(
                sorted(set(assigned_run_identities), key=lambda item: item.uri)
            ),
            decision_owner_member_identity=decision_owner.member_identity,
            authored_by_member_identity=author.member_identity,
            approved_by_member_identity=approver.member_identity,
            evidence_identities=tuple(
                sorted(set(evidence_identities), key=lambda item: item.uri)
            ),
            approved_at_ms=approved_at_ms,
        )
        self._revisions.append(revision)
        return revision


def detect_assumption_mismatches(
    requirement_revision: RequirementRevision,
    events: Sequence[RunObservationEvent],
    *,
    policy_allows_auto_hold: bool = False,
) -> tuple[EvidenceMismatchCandidate, ...]:
    """Deterministically detect conflicting assumptions backed by exact artifacts."""

    by_key: dict[str, dict[str, list[RunObservationEvent]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for event in events:
        if not event.artifact_refs:
            continue
        for assumption in event.assumptions:
            key, _, val = assumption.partition("=")
            if key and val:
                by_key[key][val].append(event)

    candidates: list[EvidenceMismatchCandidate] = []
    for key in sorted(by_key):
        values_map = by_key[key]
        if len(values_map) < 2:
            continue
        involved_events = [ev for group in values_map.values() for ev in group]
        artifact_by_id: dict[str, ExactArtifactRef] = {}
        for ev in involved_events:
            for ref in ev.artifact_refs:
                artifact_by_id[ref.identity.uri] = ref
        ordered_artifacts = tuple(artifact_by_id[uri] for uri in sorted(artifact_by_id))
        event_ids = tuple(sorted({ev.event_id for ev in involved_events}))
        candidates.append(
            EvidenceMismatchCandidate(
                workspace_identity=requirement_revision.workspace_identity,
                work_item_id=requirement_revision.work_item_id,
                requirement_revision_identity=requirement_revision.identity,
                mismatch_kind=MismatchKind.DETERMINISTIC_CONFLICT,
                assumption_key=key,
                conflicting_values=tuple(sorted(values_map)),
                artifact_refs=ordered_artifacts,
                evidence_event_ids=event_ids,
                review_required=True,
                auto_hold_eligible=policy_allows_auto_hold,
            )
        )
    return tuple(candidates)


def create_heuristic_drift_request(
    requirement_revision: RequirementRevision,
    *,
    assumption_key: str,
    observed_values: Sequence[str],
    artifact_refs: Sequence[ExactArtifactRef],
    evidence_event_ids: Sequence[str],
) -> EvidenceMismatchCandidate:
    """Create a heuristic drift review request (never auto-hold eligible)."""

    return EvidenceMismatchCandidate(
        workspace_identity=requirement_revision.workspace_identity,
        work_item_id=requirement_revision.work_item_id,
        requirement_revision_identity=requirement_revision.identity,
        mismatch_kind=MismatchKind.HEURISTIC_DRIFT,
        assumption_key=assumption_key,
        conflicting_values=tuple(sorted(set(observed_values))),
        artifact_refs=tuple(artifact_refs),
        evidence_event_ids=tuple(sorted(set(evidence_event_ids))),
        review_required=True,
        auto_hold_eligible=False,
    )


def _member_can_read_event(member: WorkspaceMember, event: RunObservationEvent) -> bool:
    if not member.has_permission(MemberPermission.READ_EVIDENCE):
        return False
    if event.contains_full_transcript and not member.has_permission(
        MemberPermission.READ_TRANSCRIPTS
    ):
        return False
    if event.visibility is EvidenceVisibility.RESTRICTED:
        return member.member_identity in event.allowed_member_identities
    return True


def assemble_scoped_context_package(
    *,
    target_run: AgentRunRecord,
    target_member: WorkspaceMember,
    requirement_revision: RequirementRevision,
    candidate_events: Sequence[RunObservationEvent],
    assembled_at_ms: int,
    explicit_requested_evidence_identities: Sequence[ContentIdentity] | None = None,
    allow_restricted_inclusion: bool = True,
) -> ScopedContextPackage:
    """Assemble an access-checked context package for an authorized run.

    Refuses unauthorized access, full-transcript leakage without explicit
    read-transcripts permission, and restricted-summary leakage.
    """

    if (
        target_member.workspace_identity != requirement_revision.workspace_identity
        or target_run.workspace_identity != requirement_revision.workspace_identity
    ):
        _deny(
            "collaboration.workspace_mismatch",
            "run, member, and requirement revision must belong to the same workspace",
        )
    if not target_member.has_permission(MemberPermission.READ_EVIDENCE):
        _deny(
            "collaboration.permission_denied",
            "target member lacks read-evidence permission",
        )

    events_by_id = {event.identity: event for event in candidate_events}
    if explicit_requested_evidence_identities is not None:
        for req_id in explicit_requested_evidence_identities:
            event = events_by_id.get(req_id)
            if event is None:
                _deny(
                    "collaboration.evidence_missing",
                    f"requested evidence {req_id.uri} is unavailable",
                )
            if event.contains_full_transcript and not target_member.has_permission(
                MemberPermission.READ_TRANSCRIPTS
            ):
                _deny(
                    "collaboration.transcript_permission_denied",
                    "full transcript inclusion requires read-transcripts permission",
                )
            if event.visibility is EvidenceVisibility.RESTRICTED and (
                not allow_restricted_inclusion
                or target_member.member_identity not in event.allowed_member_identities
            ):
                _deny(
                    "collaboration.restricted_summary_leak",
                    "restricted evidence cannot be included in a summary or "
                    "context package for this member",
                )
        pool: Iterable[RunObservationEvent] = [
            events_by_id[req_id] for req_id in explicit_requested_evidence_identities
        ]
    else:
        pool = candidate_events

    included: list[ContentIdentity] = []
    omitted_restricted = 0
    inherits_restricted = False
    includes_transcripts = False

    for event in pool:
        if not _member_can_read_event(target_member, event):
            omitted_restricted += 1
            continue
        if (
            event.visibility is EvidenceVisibility.RESTRICTED
            and not allow_restricted_inclusion
        ):
            _deny(
                "collaboration.restricted_summary_leak",
                "restricted source material cannot leak into a workspace summary",
            )
        included.append(event.identity)
        if event.visibility is EvidenceVisibility.RESTRICTED:
            inherits_restricted = True
        if event.contains_full_transcript:
            includes_transcripts = True

    return ScopedContextPackage(
        workspace_identity=requirement_revision.workspace_identity,
        target_run_identity=target_run.run_identity,
        target_member_identity=target_member.member_identity,
        work_item_id=requirement_revision.work_item_id,
        requirement_revision_identity=requirement_revision.identity,
        requirement_revision_number=requirement_revision.revision_number,
        objective=requirement_revision.objective,
        constraints=requirement_revision.constraints,
        dependencies=requirement_revision.dependencies,
        decision_owner_member_identity=requirement_revision.decision_owner_member_identity,
        included_evidence_identities=tuple(
            sorted(set(included), key=lambda item: item.uri)
        ),
        omitted_restricted_evidence_count=omitted_restricted,
        inherits_restricted_visibility=inherits_restricted,
        includes_full_transcripts=includes_transcripts,
        assembled_at_ms=assembled_at_ms,
    )


def validate_context_delivery(
    package: ScopedContextPackage,
    target_member: WorkspaceMember,
    events_by_identity: Mapping[ContentIdentity, RunObservationEvent],
) -> None:
    """Re-verify member permissions immediately before delivering *package*."""

    if (
        target_member.revoked
        or target_member.workspace_identity != package.workspace_identity
        or target_member.member_identity != package.target_member_identity
    ):
        _deny(
            "collaboration.permission_denied",
            "context delivery target member is unauthorized or revoked",
        )
    if not target_member.has_permission(MemberPermission.READ_EVIDENCE):
        _deny(
            "collaboration.permission_denied",
            "target member lacks read-evidence permission at delivery",
        )
    if package.includes_full_transcripts and not target_member.has_permission(
        MemberPermission.READ_TRANSCRIPTS
    ):
        _deny(
            "collaboration.transcript_permission_denied",
            "target member lacks read-transcripts permission at delivery",
        )
    for ev_id in package.included_evidence_identities:
        event = events_by_identity.get(ev_id)
        if event is None:
            _deny(
                "collaboration.evidence_missing",
                f"evidence {ev_id.uri} missing during delivery check",
            )
        if not _member_can_read_event(target_member, event):
            _deny(
                "collaboration.restricted_summary_leak",
                "target member no longer authorized to receive restricted evidence",
            )


def create_collaboration_handoff(
    *,
    from_run: AgentRunRecord,
    from_member: WorkspaceMember,
    to_member: WorkspaceMember,
    requirement_revision: RequirementRevision,
    evidence_events: Sequence[RunObservationEvent],
    established_findings: Sequence[str],
    accepted_constraints: Sequence[str],
    remaining_uncertainty: Sequence[str],
    created_at_ms: int,
) -> CollaborationHandoff:
    """Create an access-checked handoff preserving uncertainty without incorporation."""

    if (
        from_member.revoked
        or to_member.revoked
        or from_member.workspace_identity != requirement_revision.workspace_identity
        or to_member.workspace_identity != requirement_revision.workspace_identity
    ):
        _deny(
            "collaboration.permission_denied",
            "handoff sender and recipient must be active workspace members",
        )
    if not to_member.has_permission(MemberPermission.READ_EVIDENCE):
        _deny(
            "collaboration.permission_denied",
            "handoff recipient lacks read-evidence permission",
        )
    inherits_restricted = False
    for event in evidence_events:
        if event.contains_full_transcript and not to_member.has_permission(
            MemberPermission.READ_TRANSCRIPTS
        ):
            _deny(
                "collaboration.transcript_permission_denied",
                "handoff cannot include full transcripts without recipient "
                "read-transcripts permission",
            )
        if not _member_can_read_event(to_member, event):
            _deny(
                "collaboration.restricted_summary_leak",
                "handoff cannot include restricted evidence inaccessible to recipient",
            )
        if event.visibility is EvidenceVisibility.RESTRICTED:
            inherits_restricted = True

    return CollaborationHandoff(
        workspace_identity=requirement_revision.workspace_identity,
        work_item_id=requirement_revision.work_item_id,
        from_run_identity=from_run.run_identity,
        from_member_identity=from_member.member_identity,
        to_member_identity=to_member.member_identity,
        requirement_revision_identity=requirement_revision.identity,
        established_findings=tuple(sorted(set(established_findings))),
        evidence_identities=tuple(
            sorted({event.identity for event in evidence_events}, key=lambda i: i.uri)
        ),
        accepted_constraints=tuple(sorted(set(accepted_constraints))),
        remaining_uncertainty=tuple(sorted(set(remaining_uncertainty))),
        claims_incorporation=False,
        inherits_restricted_visibility=inherits_restricted,
        created_at_ms=created_at_ms,
    )


_ACTIVE_CONTROL_STATES: dict[RunReceiptState, ProviderControlKind | None] = {
    RunReceiptState.NOTIFICATION_PENDING: None,
    RunReceiptState.DELIVERED: ProviderControlKind.DELIVER_CONTEXT,
    RunReceiptState.APPLICATION_CONFIRMED: ProviderControlKind.CHECKPOINT_CONFIRM,
    RunReceiptState.APPLICATION_UNCONFIRMED: ProviderControlKind.DELIVER_CONTEXT,
    RunReceiptState.OFFLINE: None,
    RunReceiptState.MANUAL_REFRESH_REQUIRED: ProviderControlKind.MANUAL_REFRESH,
}


def record_per_run_receipt(
    *,
    run: AgentRunRecord,
    requirement_revision: RequirementRevision,
    capability: ProviderSurfaceCapabilityReport,
    actor: WorkspaceMember,
    state: RunReceiptState,
    receipt_credential: CollaborationSigningCredential,
    recorded_at_ms: int,
    control_used: ProviderControlKind | None = None,
    checkpoint_identity: ContentIdentity | None = None,
    context_package_identity: ContentIdentity | None = None,
) -> PerRunRevisionReceipt:
    """Create and sign a per-run receipt bound to run, revision, and capability."""

    if (
        actor.revoked
        or actor.workspace_identity != requirement_revision.workspace_identity
    ):
        _deny(
            "collaboration.permission_denied",
            "actor is not an active workspace member",
        )
    if (
        run.workspace_identity != requirement_revision.workspace_identity
        or run.work_reference.work_item_id != requirement_revision.work_item_id
    ):
        _deny(
            "collaboration.work_mismatch",
            "run does not belong to the requirement revision's workspace and work item",
        )
    if run.capability_report_identity != capability.identity:
        _deny(
            "collaboration.capability_mismatch",
            "capability report does not match run capability_report_identity",
        )

    effective_control = (
        control_used if control_used is not None else _ACTIVE_CONTROL_STATES[state]
    )

    if effective_control in {
        ProviderControlKind.DELIVER_CONTEXT,
        ProviderControlKind.CHECKPOINT_CONFIRM,
        ProviderControlKind.HOLD_BOUNDARY,
    }:
        if not actor.has_permission(MemberPermission.CONTROL_RUN):
            _deny(
                "collaboration.permission_denied",
                f"actor lacks control-run permission for {effective_control.value}",
            )

    if effective_control is not None:
        if (
            state is RunReceiptState.MANUAL_REFRESH_REQUIRED
            and not capability.supports_control(effective_control)
        ):
            # When the surface does not even support manual refresh controls (e.g.
            # unsupported/disconnected surface), record control_used=None rather
            # than falsely claiming a supported control was invoked.
            if control_used is not None:
                _deny(
                    "collaboration.unsupported_control",
                    f"surface {capability.provider_id}/{capability.surface.value} "
                    f"does not support {control_used.value}",
                )
            effective_control = None
        elif not capability.supports_control(effective_control):
            _deny(
                "collaboration.unsupported_control",
                f"surface {capability.provider_id}/{capability.surface.value} "
                f"does not support {effective_control.value}",
            )

    if state is RunReceiptState.APPLICATION_CONFIRMED:
        if checkpoint_identity is None:
            _deny(
                "collaboration.incorporation_unproven",
                "application-confirmed receipt requires a checkpoint_identity",
            )
        incorporation_proven = True
    else:
        if checkpoint_identity is not None:
            _deny(
                "collaboration.incorporation_unproven",
                "only application-confirmed state may bind a checkpoint_identity",
            )
        incorporation_proven = False

    unsigned = {
        "schema": PerRunRevisionReceipt.SCHEMA,
        "workspace_identity": requirement_revision.workspace_identity.uri,
        "work_item_id": requirement_revision.work_item_id,
        "run_identity": run.run_identity.uri,
        "requirement_revision_identity": requirement_revision.identity.uri,
        "requirement_revision_number": requirement_revision.revision_number,
        "state": state.value,
        "provider_id": run.provider_id,
        "surface": run.surface.value,
        "control_used": (
            None if effective_control is None else effective_control.value
        ),
        "checkpoint_identity": (
            None if checkpoint_identity is None else checkpoint_identity.uri
        ),
        "context_package_identity": (
            None if context_package_identity is None else context_package_identity.uri
        ),
        "run_initiator_member_identity": run.run_initiator_member_identity.uri,
        "work_owner_member_identity": run.work_owner_member_identity.uri,
        "collector_identity": run.collector_identity.uri,
        "recorded_at_ms": recorded_at_ms,
        "incorporation_proven": incorporation_proven,
        "artifact_compliance_proven": False,
    }
    signature = sign_run_receipt_payload(unsigned, receipt_credential)
    return PerRunRevisionReceipt(
        workspace_identity=requirement_revision.workspace_identity,
        work_item_id=requirement_revision.work_item_id,
        run_identity=run.run_identity,
        requirement_revision_identity=requirement_revision.identity,
        requirement_revision_number=requirement_revision.revision_number,
        state=state,
        provider_id=run.provider_id,
        surface=run.surface,
        control_used=effective_control,
        checkpoint_identity=checkpoint_identity,
        context_package_identity=context_package_identity,
        run_initiator_member_identity=run.run_initiator_member_identity,
        work_owner_member_identity=run.work_owner_member_identity,
        collector_identity=run.collector_identity,
        recorded_at_ms=recorded_at_ms,
        incorporation_proven=incorporation_proven,
        artifact_compliance_proven=False,
        receipt_signature=signature,
    )


def verify_per_run_receipt(
    receipt: PerRunRevisionReceipt,
    *,
    run: AgentRunRecord,
    requirement_revision: RequirementRevision,
    capability: ProviderSurfaceCapabilityReport,
    receipt_credential: CollaborationSigningCredential,
) -> None:
    """Fail-closed verification of a per-run receipt's integrity and attribution."""

    try:
        verify_run_receipt_signature(receipt, receipt_credential)
    except CollaborationAuthenticationError as exc:
        _deny("collaboration.receipt_tampered", str(exc))

    if (
        receipt.workspace_identity != requirement_revision.workspace_identity
        or receipt.work_item_id != requirement_revision.work_item_id
        or receipt.requirement_revision_identity != requirement_revision.identity
        or receipt.requirement_revision_number != requirement_revision.revision_number
    ):
        _deny(
            "collaboration.receipt_revision_mismatch",
            "receipt does not match the target requirement revision",
        )
    if (
        receipt.run_identity != run.run_identity
        or receipt.provider_id != run.provider_id
        or receipt.surface != run.surface
        or receipt.run_initiator_member_identity != run.run_initiator_member_identity
        or receipt.work_owner_member_identity != run.work_owner_member_identity
        or receipt.collector_identity != run.collector_identity
    ):
        _deny(
            "collaboration.receipt_attribution_mismatch",
            "receipt attribution does not match the recorded agent run",
        )
    if receipt.control_used is not None and not capability.supports_control(
        receipt.control_used
    ):
        _deny(
            "collaboration.unsupported_control",
            f"receipt claims control {receipt.control_used.value} "
            "unsupported by capability report",
        )


@dataclass(frozen=True, slots=True)
class BoundaryEnforcementPolicy:
    """Consuming application's explicit boundary enforcement policy."""

    policy_identity: ContentIdentity
    boundary: EnforcementBoundaryKind
    require_current_coverage: bool
    allow_automatic_hold: bool
    enforcement_point_supported: bool


def validate_artifact_acceptance_boundary(
    *,
    requirement_revision: RequirementRevision,
    artifact_refs: Sequence[ExactArtifactRef],
    evidence_events: Sequence[RunObservationEvent],
    evidence_requirement_revision_identity: ContentIdentity,
    policy: BoundaryEnforcementPolicy,
    approver: WorkspaceMember | None,
    checked_at_ms: int,
    outcome_notes: str,
    collector_credentials: Mapping[ContentIdentity, CollaborationSigningCredential],
    mismatch_candidates: Sequence[EvidenceMismatchCandidate] = (),
    request_auto_hold: bool = False,
    fail_closed_on_refusal: bool = False,
) -> ArtifactAcceptanceBoundaryCheck:
    """Validate exact artifacts and revision coverage at an enforcement boundary.

    - Refuses stale evidence when policy.require_current_coverage is True.
    - Refuses unattributed/tampered evidence (verifies provenance signatures).
    - Refuses unauthorized acceptance (requires MemberPermission.ACCEPT_OUTCOME).
    - Keeps heuristic concerns as review requests; automatic hold requires
      explicit policy, authorized actor, supported enforcement point, and a
      deterministic conflict.
    - Permits accepting investigation / disproved-approach outcomes without
      token totals or PR counts.
    """

    ordered_artifacts = tuple(artifact_refs)
    if not ordered_artifacts:
        _deny(
            "collaboration.artifact_missing",
            "artifact acceptance check requires at least one exact artifact reference",
        )

    verified_evidence_ids: list[ContentIdentity] = []
    for event in evidence_events:
        cred = collector_credentials.get(event.collector_identity)
        if cred is None:
            if fail_closed_on_refusal:
                _deny(
                    "collaboration.evidence_unattributed",
                    f"no collector credential for {event.collector_identity.uri}",
                )
            return ArtifactAcceptanceBoundaryCheck(
                workspace_identity=requirement_revision.workspace_identity,
                work_item_id=requirement_revision.work_item_id,
                boundary=policy.boundary,
                requirement_revision_identity=requirement_revision.identity,
                artifact_refs=ordered_artifacts,
                evidence_identities=(),
                evidence_requirement_revision_identity=evidence_requirement_revision_identity,
                approver_member_identity=(
                    None if approver is None else approver.member_identity
                ),
                require_current_coverage=policy.require_current_coverage,
                disposition=AcceptanceDisposition.REFUSED_UNATTRIBUTED,
                policy_identity=policy.policy_identity,
                enforcement_point_supported=policy.enforcement_point_supported,
                checked_at_ms=checked_at_ms,
                outcome_notes=outcome_notes,
            )
        try:
            verify_observation_event_signature(event, cred)
        except CollaborationAuthenticationError as exc:
            if fail_closed_on_refusal:
                _deny("collaboration.provenance_tampered", str(exc))
            return ArtifactAcceptanceBoundaryCheck(
                workspace_identity=requirement_revision.workspace_identity,
                work_item_id=requirement_revision.work_item_id,
                boundary=policy.boundary,
                requirement_revision_identity=requirement_revision.identity,
                artifact_refs=ordered_artifacts,
                evidence_identities=(),
                evidence_requirement_revision_identity=evidence_requirement_revision_identity,
                approver_member_identity=(
                    None if approver is None else approver.member_identity
                ),
                require_current_coverage=policy.require_current_coverage,
                disposition=AcceptanceDisposition.REFUSED_UNATTRIBUTED,
                policy_identity=policy.policy_identity,
                enforcement_point_supported=policy.enforcement_point_supported,
                checked_at_ms=checked_at_ms,
                outcome_notes=outcome_notes,
            )
        verified_evidence_ids.append(event.identity)

    sorted_evidence_ids = tuple(
        sorted(set(verified_evidence_ids), key=lambda item: item.uri)
    )

    # Check exact staleness against current approved requirement revision.
    if (
        policy.require_current_coverage
        and evidence_requirement_revision_identity != requirement_revision.identity
    ):
        if fail_closed_on_refusal:
            _deny(
                "collaboration.stale_evidence",
                "evidence covers an older requirement revision while policy "
                "requires current coverage",
            )
        return ArtifactAcceptanceBoundaryCheck(
            workspace_identity=requirement_revision.workspace_identity,
            work_item_id=requirement_revision.work_item_id,
            boundary=policy.boundary,
            requirement_revision_identity=requirement_revision.identity,
            artifact_refs=ordered_artifacts,
            evidence_identities=sorted_evidence_ids,
            evidence_requirement_revision_identity=evidence_requirement_revision_identity,
            approver_member_identity=(
                None if approver is None else approver.member_identity
            ),
            require_current_coverage=policy.require_current_coverage,
            disposition=AcceptanceDisposition.REFUSED_STALE_EVIDENCE,
            policy_identity=policy.policy_identity,
            enforcement_point_supported=policy.enforcement_point_supported,
            checked_at_ms=checked_at_ms,
            outcome_notes=outcome_notes,
        )

    # Handle mismatches and optional automatic hold boundary.
    if mismatch_candidates:
        has_deterministic = any(
            item.mismatch_kind is MismatchKind.DETERMINISTIC_CONFLICT
            for item in mismatch_candidates
        )
        if request_auto_hold:
            can_hold = (
                has_deterministic
                and policy.allow_automatic_hold
                and policy.enforcement_point_supported
                and approver is not None
                and approver.workspace_identity
                == requirement_revision.workspace_identity
                and (
                    approver.has_permission(MemberPermission.ACCEPT_OUTCOME)
                    or approver.has_permission(MemberPermission.CONTROL_RUN)
                )
            )
            if not can_hold:
                if not has_deterministic:
                    # Heuristic concerns ALWAYS stay review requests.
                    return ArtifactAcceptanceBoundaryCheck(
                        workspace_identity=requirement_revision.workspace_identity,
                        work_item_id=requirement_revision.work_item_id,
                        boundary=policy.boundary,
                        requirement_revision_identity=requirement_revision.identity,
                        artifact_refs=ordered_artifacts,
                        evidence_identities=sorted_evidence_ids,
                        evidence_requirement_revision_identity=evidence_requirement_revision_identity,
                        approver_member_identity=(
                            None if approver is None else approver.member_identity
                        ),
                        require_current_coverage=policy.require_current_coverage,
                        disposition=AcceptanceDisposition.REVIEW_REQUESTED,
                        policy_identity=policy.policy_identity,
                        enforcement_point_supported=policy.enforcement_point_supported,
                        checked_at_ms=checked_at_ms,
                        outcome_notes=outcome_notes,
                    )
                if fail_closed_on_refusal:
                    _deny(
                        "collaboration.auto_hold_unauthorized",
                        "automatic hold requires explicit policy, authorized actor, "
                        "and supported enforcement point",
                    )
                return ArtifactAcceptanceBoundaryCheck(
                    workspace_identity=requirement_revision.workspace_identity,
                    work_item_id=requirement_revision.work_item_id,
                    boundary=policy.boundary,
                    requirement_revision_identity=requirement_revision.identity,
                    artifact_refs=ordered_artifacts,
                    evidence_identities=sorted_evidence_ids,
                    evidence_requirement_revision_identity=evidence_requirement_revision_identity,
                    approver_member_identity=(
                        None if approver is None else approver.member_identity
                    ),
                    require_current_coverage=policy.require_current_coverage,
                    disposition=AcceptanceDisposition.REFUSED_UNAUTHORIZED,
                    policy_identity=policy.policy_identity,
                    enforcement_point_supported=policy.enforcement_point_supported,
                    checked_at_ms=checked_at_ms,
                    outcome_notes=outcome_notes,
                )
            assert approver is not None
            return ArtifactAcceptanceBoundaryCheck(
                workspace_identity=requirement_revision.workspace_identity,
                work_item_id=requirement_revision.work_item_id,
                boundary=policy.boundary,
                requirement_revision_identity=requirement_revision.identity,
                artifact_refs=ordered_artifacts,
                evidence_identities=sorted_evidence_ids,
                evidence_requirement_revision_identity=evidence_requirement_revision_identity,
                approver_member_identity=approver.member_identity,
                require_current_coverage=policy.require_current_coverage,
                disposition=AcceptanceDisposition.HELD,
                policy_identity=policy.policy_identity,
                enforcement_point_supported=policy.enforcement_point_supported,
                checked_at_ms=checked_at_ms,
                outcome_notes=outcome_notes,
            )
        return ArtifactAcceptanceBoundaryCheck(
            workspace_identity=requirement_revision.workspace_identity,
            work_item_id=requirement_revision.work_item_id,
            boundary=policy.boundary,
            requirement_revision_identity=requirement_revision.identity,
            artifact_refs=ordered_artifacts,
            evidence_identities=sorted_evidence_ids,
            evidence_requirement_revision_identity=evidence_requirement_revision_identity,
            approver_member_identity=(
                None if approver is None else approver.member_identity
            ),
            require_current_coverage=policy.require_current_coverage,
            disposition=AcceptanceDisposition.REVIEW_REQUESTED,
            policy_identity=policy.policy_identity,
            enforcement_point_supported=policy.enforcement_point_supported,
            checked_at_ms=checked_at_ms,
            outcome_notes=outcome_notes,
        )

    # Normal acceptance requires an authorized approver with ACCEPT_OUTCOME.
    if (
        approver is None
        or approver.workspace_identity != requirement_revision.workspace_identity
        or not approver.has_permission(MemberPermission.ACCEPT_OUTCOME)
    ):
        if fail_closed_on_refusal:
            _deny(
                "collaboration.permission_denied",
                "outcome acceptance requires an active accept-outcome member",
            )
        return ArtifactAcceptanceBoundaryCheck(
            workspace_identity=requirement_revision.workspace_identity,
            work_item_id=requirement_revision.work_item_id,
            boundary=policy.boundary,
            requirement_revision_identity=requirement_revision.identity,
            artifact_refs=ordered_artifacts,
            evidence_identities=sorted_evidence_ids,
            evidence_requirement_revision_identity=evidence_requirement_revision_identity,
            approver_member_identity=(
                None if approver is None else approver.member_identity
            ),
            require_current_coverage=policy.require_current_coverage,
            disposition=AcceptanceDisposition.REFUSED_UNAUTHORIZED,
            policy_identity=policy.policy_identity,
            enforcement_point_supported=policy.enforcement_point_supported,
            checked_at_ms=checked_at_ms,
            outcome_notes=outcome_notes,
        )

    return ArtifactAcceptanceBoundaryCheck(
        workspace_identity=requirement_revision.workspace_identity,
        work_item_id=requirement_revision.work_item_id,
        boundary=policy.boundary,
        requirement_revision_identity=requirement_revision.identity,
        artifact_refs=ordered_artifacts,
        evidence_identities=sorted_evidence_ids,
        evidence_requirement_revision_identity=evidence_requirement_revision_identity,
        approver_member_identity=approver.member_identity,
        require_current_coverage=policy.require_current_coverage,
        disposition=AcceptanceDisposition.ACCEPTED,
        policy_identity=policy.policy_identity,
        enforcement_point_supported=policy.enforcement_point_supported,
        checked_at_ms=checked_at_ms,
        outcome_notes=outcome_notes,
    )


def derive_checkpoint_identity(
    *,
    run_identity: ContentIdentity,
    requirement_revision_identity: ContentIdentity,
    checkpoint_label: str,
    recorded_at_ms: int,
) -> ContentIdentity:
    """Deterministic identity for a supported checkpoint confirmation."""

    return canonical_identity(
        {
            "schema": "literate-ai/collaboration-checkpoint-identity@1",
            "run_identity": run_identity.uri,
            "requirement_revision_identity": requirement_revision_identity.uri,
            "checkpoint_label": checkpoint_label,
            "recorded_at_ms": recorded_at_ms,
        }
    )
