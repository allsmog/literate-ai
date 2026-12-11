"""Versioned context, handoff, receipt, sync, mismatch, and acceptance contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar

from ._validation import (
    bool_value,
    contract_fields,
    enum_value,
    fail,
    int_value,
    list_value,
    string_value,
)
from .collaboration import (
    _MAX_ITEMS,
    _MAX_TIMESTAMP_MS,
    ExactArtifactRef,
    ProviderControlKind,
    ProviderSurfaceKind,
    _optional_identity,
    _parse_identity,
    _parse_optional_identity,
    _require_hex64,
    _require_identity,
    _require_sorted_unique_identities,
    _require_sorted_unique_strings,
)
from .identity import ContentIdentity, contract_identity

COLLABORATION_CONTEXT_PACKAGE_SCHEMA = "literate-ai/collaboration-context-package@1"
COLLABORATION_HANDOFF_SCHEMA = "literate-ai/collaboration-handoff@1"
COLLABORATION_RUN_RECEIPT_SCHEMA = "literate-ai/collaboration-run-receipt@1"
COLLABORATION_SYNC_ACK_SCHEMA = "literate-ai/collaboration-sync-ack@1"
COLLABORATION_MISMATCH_CANDIDATE_SCHEMA = (
    "literate-ai/collaboration-mismatch-candidate@1"
)
COLLABORATION_ARTIFACT_ACCEPTANCE_SCHEMA = (
    "literate-ai/collaboration-artifact-acceptance@1"
)


class RunReceiptState(StrEnum):
    NOTIFICATION_PENDING = "notification-pending"
    DELIVERED = "delivered"
    APPLICATION_CONFIRMED = "application-confirmed"
    APPLICATION_UNCONFIRMED = "application-unconfirmed"
    OFFLINE = "offline"
    MANUAL_REFRESH_REQUIRED = "manual-refresh-required"


class EnforcementBoundaryKind(StrEnum):
    CONTROLLED_OPERATION = "controlled-operation"
    REVIEW = "review"
    MERGE = "merge"
    RELEASE = "release"
    DEPLOYMENT = "deployment"


class MismatchKind(StrEnum):
    DETERMINISTIC_CONFLICT = "deterministic-conflict"
    HEURISTIC_DRIFT = "heuristic-drift"


class AcceptanceDisposition(StrEnum):
    ACCEPTED = "accepted"
    REVIEW_REQUESTED = "review-requested"
    HELD = "held"
    REFUSED_STALE_EVIDENCE = "refused-stale-evidence"
    REFUSED_UNATTRIBUTED = "refused-unattributed"
    REFUSED_UNAUTHORIZED = "refused-unauthorized"


@dataclass(frozen=True, slots=True)
class ScopedContextPackage:
    """Access-checked context package delivered to one authorized agent run."""

    workspace_identity: ContentIdentity
    target_run_identity: ContentIdentity
    target_member_identity: ContentIdentity
    work_item_id: str
    requirement_revision_identity: ContentIdentity
    requirement_revision_number: int
    objective: str
    constraints: tuple[str, ...]
    dependencies: tuple[str, ...]
    decision_owner_member_identity: ContentIdentity
    included_evidence_identities: tuple[ContentIdentity, ...]
    omitted_restricted_evidence_count: int
    inherits_restricted_visibility: bool
    includes_full_transcripts: bool
    assembled_at_ms: int

    SCHEMA: ClassVar[str] = COLLABORATION_CONTEXT_PACKAGE_SCHEMA

    def __post_init__(self) -> None:
        for name in (
            "workspace_identity",
            "target_run_identity",
            "target_member_identity",
            "requirement_revision_identity",
            "decision_owner_member_identity",
        ):
            _require_identity(getattr(self, name), f"ScopedContextPackage.{name}")
        string_value(
            self.work_item_id, "ScopedContextPackage.work_item_id", max_length=256
        )
        int_value(
            self.requirement_revision_number,
            "ScopedContextPackage.requirement_revision_number",
            minimum=1,
            maximum=10**9,
        )
        string_value(self.objective, "ScopedContextPackage.objective", max_length=2048)
        _require_sorted_unique_strings(
            self.constraints, "ScopedContextPackage.constraints", max_length=512
        )
        _require_sorted_unique_strings(
            self.dependencies, "ScopedContextPackage.dependencies", max_length=256
        )
        _require_sorted_unique_identities(
            self.included_evidence_identities,
            "ScopedContextPackage.included_evidence_identities",
        )
        int_value(
            self.omitted_restricted_evidence_count,
            "ScopedContextPackage.omitted_restricted_evidence_count",
            minimum=0,
            maximum=10**9,
        )
        bool_value(
            self.inherits_restricted_visibility,
            "ScopedContextPackage.inherits_restricted_visibility",
        )
        bool_value(
            self.includes_full_transcripts,
            "ScopedContextPackage.includes_full_transcripts",
        )
        int_value(
            self.assembled_at_ms,
            "ScopedContextPackage.assembled_at_ms",
            minimum=0,
            maximum=_MAX_TIMESTAMP_MS,
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "workspace_identity": self.workspace_identity.uri,
            "target_run_identity": self.target_run_identity.uri,
            "target_member_identity": self.target_member_identity.uri,
            "work_item_id": self.work_item_id,
            "requirement_revision_identity": self.requirement_revision_identity.uri,
            "requirement_revision_number": self.requirement_revision_number,
            "objective": self.objective,
            "constraints": list(self.constraints),
            "dependencies": list(self.dependencies),
            "decision_owner_member_identity": self.decision_owner_member_identity.uri,
            "included_evidence_identities": [
                item.uri for item in self.included_evidence_identities
            ],
            "omitted_restricted_evidence_count": self.omitted_restricted_evidence_count,
            "inherits_restricted_visibility": self.inherits_restricted_visibility,
            "includes_full_transcripts": self.includes_full_transcripts,
            "assembled_at_ms": self.assembled_at_ms,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ScopedContextPackage"
    ) -> ScopedContextPackage:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "workspace_identity",
                    "target_run_identity",
                    "target_member_identity",
                    "work_item_id",
                    "requirement_revision_identity",
                    "requirement_revision_number",
                    "objective",
                    "constraints",
                    "dependencies",
                    "decision_owner_member_identity",
                    "included_evidence_identities",
                    "omitted_restricted_evidence_count",
                    "inherits_restricted_visibility",
                    "includes_full_transcripts",
                    "assembled_at_ms",
                }
            ),
        )
        return cls(
            workspace_identity=_parse_identity(
                data["workspace_identity"], f"{path}.workspace_identity"
            ),
            target_run_identity=_parse_identity(
                data["target_run_identity"], f"{path}.target_run_identity"
            ),
            target_member_identity=_parse_identity(
                data["target_member_identity"], f"{path}.target_member_identity"
            ),
            work_item_id=string_value(
                data["work_item_id"], f"{path}.work_item_id", max_length=256
            ),
            requirement_revision_identity=_parse_identity(
                data["requirement_revision_identity"],
                f"{path}.requirement_revision_identity",
            ),
            requirement_revision_number=int_value(
                data["requirement_revision_number"],
                f"{path}.requirement_revision_number",
                minimum=1,
                maximum=10**9,
            ),
            objective=string_value(
                data["objective"], f"{path}.objective", max_length=2048
            ),
            constraints=tuple(
                string_value(item, f"{path}.constraints[{i}]", max_length=512)
                for i, item in enumerate(
                    list_value(data["constraints"], f"{path}.constraints")
                )
            ),
            dependencies=tuple(
                string_value(item, f"{path}.dependencies[{i}]", max_length=256)
                for i, item in enumerate(
                    list_value(data["dependencies"], f"{path}.dependencies")
                )
            ),
            decision_owner_member_identity=_parse_identity(
                data["decision_owner_member_identity"],
                f"{path}.decision_owner_member_identity",
            ),
            included_evidence_identities=tuple(
                _parse_identity(item, f"{path}.included_evidence_identities[{i}]")
                for i, item in enumerate(
                    list_value(
                        data["included_evidence_identities"],
                        f"{path}.included_evidence_identities",
                    )
                )
            ),
            omitted_restricted_evidence_count=int_value(
                data["omitted_restricted_evidence_count"],
                f"{path}.omitted_restricted_evidence_count",
                minimum=0,
                maximum=10**9,
            ),
            inherits_restricted_visibility=bool_value(
                data["inherits_restricted_visibility"],
                f"{path}.inherits_restricted_visibility",
            ),
            includes_full_transcripts=bool_value(
                data["includes_full_transcripts"],
                f"{path}.includes_full_transcripts",
            ),
            assembled_at_ms=int_value(
                data["assembled_at_ms"],
                f"{path}.assembled_at_ms",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            ),
        )


@dataclass(frozen=True, slots=True)
class CollaborationHandoff:
    """Explicit handoff preserving findings, constraints, uncertainty, and owner."""

    workspace_identity: ContentIdentity
    work_item_id: str
    from_run_identity: ContentIdentity
    from_member_identity: ContentIdentity
    to_member_identity: ContentIdentity
    requirement_revision_identity: ContentIdentity
    established_findings: tuple[str, ...]
    evidence_identities: tuple[ContentIdentity, ...]
    accepted_constraints: tuple[str, ...]
    remaining_uncertainty: tuple[str, ...]
    claims_incorporation: bool
    inherits_restricted_visibility: bool
    created_at_ms: int

    SCHEMA: ClassVar[str] = COLLABORATION_HANDOFF_SCHEMA

    def __post_init__(self) -> None:
        for name in (
            "workspace_identity",
            "from_run_identity",
            "from_member_identity",
            "to_member_identity",
            "requirement_revision_identity",
        ):
            _require_identity(getattr(self, name), f"CollaborationHandoff.{name}")
        string_value(
            self.work_item_id, "CollaborationHandoff.work_item_id", max_length=256
        )
        _require_sorted_unique_strings(
            self.established_findings,
            "CollaborationHandoff.established_findings",
            max_length=512,
        )
        _require_sorted_unique_identities(
            self.evidence_identities, "CollaborationHandoff.evidence_identities"
        )
        _require_sorted_unique_strings(
            self.accepted_constraints,
            "CollaborationHandoff.accepted_constraints",
            max_length=512,
        )
        _require_sorted_unique_strings(
            self.remaining_uncertainty,
            "CollaborationHandoff.remaining_uncertainty",
            max_length=512,
        )
        bool_value(
            self.claims_incorporation, "CollaborationHandoff.claims_incorporation"
        )
        if self.claims_incorporation:
            fail(
                "CollaborationHandoff.claims_incorporation",
                "handoff cannot claim incorporation without a checkpoint receipt",
            )
        bool_value(
            self.inherits_restricted_visibility,
            "CollaborationHandoff.inherits_restricted_visibility",
        )
        int_value(
            self.created_at_ms,
            "CollaborationHandoff.created_at_ms",
            minimum=0,
            maximum=_MAX_TIMESTAMP_MS,
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "workspace_identity": self.workspace_identity.uri,
            "work_item_id": self.work_item_id,
            "from_run_identity": self.from_run_identity.uri,
            "from_member_identity": self.from_member_identity.uri,
            "to_member_identity": self.to_member_identity.uri,
            "requirement_revision_identity": self.requirement_revision_identity.uri,
            "established_findings": list(self.established_findings),
            "evidence_identities": [item.uri for item in self.evidence_identities],
            "accepted_constraints": list(self.accepted_constraints),
            "remaining_uncertainty": list(self.remaining_uncertainty),
            "claims_incorporation": self.claims_incorporation,
            "inherits_restricted_visibility": self.inherits_restricted_visibility,
            "created_at_ms": self.created_at_ms,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "CollaborationHandoff"
    ) -> CollaborationHandoff:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "workspace_identity",
                    "work_item_id",
                    "from_run_identity",
                    "from_member_identity",
                    "to_member_identity",
                    "requirement_revision_identity",
                    "established_findings",
                    "evidence_identities",
                    "accepted_constraints",
                    "remaining_uncertainty",
                    "claims_incorporation",
                    "inherits_restricted_visibility",
                    "created_at_ms",
                }
            ),
        )
        return cls(
            workspace_identity=_parse_identity(
                data["workspace_identity"], f"{path}.workspace_identity"
            ),
            work_item_id=string_value(
                data["work_item_id"], f"{path}.work_item_id", max_length=256
            ),
            from_run_identity=_parse_identity(
                data["from_run_identity"], f"{path}.from_run_identity"
            ),
            from_member_identity=_parse_identity(
                data["from_member_identity"], f"{path}.from_member_identity"
            ),
            to_member_identity=_parse_identity(
                data["to_member_identity"], f"{path}.to_member_identity"
            ),
            requirement_revision_identity=_parse_identity(
                data["requirement_revision_identity"],
                f"{path}.requirement_revision_identity",
            ),
            established_findings=tuple(
                string_value(item, f"{path}.established_findings[{i}]", max_length=512)
                for i, item in enumerate(
                    list_value(
                        data["established_findings"], f"{path}.established_findings"
                    )
                )
            ),
            evidence_identities=tuple(
                _parse_identity(item, f"{path}.evidence_identities[{i}]")
                for i, item in enumerate(
                    list_value(
                        data["evidence_identities"], f"{path}.evidence_identities"
                    )
                )
            ),
            accepted_constraints=tuple(
                string_value(item, f"{path}.accepted_constraints[{i}]", max_length=512)
                for i, item in enumerate(
                    list_value(
                        data["accepted_constraints"], f"{path}.accepted_constraints"
                    )
                )
            ),
            remaining_uncertainty=tuple(
                string_value(item, f"{path}.remaining_uncertainty[{i}]", max_length=512)
                for i, item in enumerate(
                    list_value(
                        data["remaining_uncertainty"], f"{path}.remaining_uncertainty"
                    )
                )
            ),
            claims_incorporation=bool_value(
                data["claims_incorporation"], f"{path}.claims_incorporation"
            ),
            inherits_restricted_visibility=bool_value(
                data["inherits_restricted_visibility"],
                f"{path}.inherits_restricted_visibility",
            ),
            created_at_ms=int_value(
                data["created_at_ms"],
                f"{path}.created_at_ms",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            ),
        )


@dataclass(frozen=True, slots=True)
class PerRunRevisionReceipt:
    """Per-run tracking receipt for one approved requirement revision change.

    Publication or delivery never proves incorporation; incorporation requires a
    checkpoint-confirmed receipt, and no delivery/checkpoint receipt alone proves
    downstream artifact compliance.
    """

    workspace_identity: ContentIdentity
    work_item_id: str
    run_identity: ContentIdentity
    requirement_revision_identity: ContentIdentity
    requirement_revision_number: int
    state: RunReceiptState
    provider_id: str
    surface: ProviderSurfaceKind
    control_used: ProviderControlKind | None
    checkpoint_identity: ContentIdentity | None
    context_package_identity: ContentIdentity | None
    run_initiator_member_identity: ContentIdentity
    work_owner_member_identity: ContentIdentity
    collector_identity: ContentIdentity
    recorded_at_ms: int
    incorporation_proven: bool
    artifact_compliance_proven: bool
    receipt_signature: str

    SCHEMA: ClassVar[str] = COLLABORATION_RUN_RECEIPT_SCHEMA

    def __post_init__(self) -> None:
        for name in (
            "workspace_identity",
            "run_identity",
            "requirement_revision_identity",
            "run_initiator_member_identity",
            "work_owner_member_identity",
            "collector_identity",
        ):
            _require_identity(getattr(self, name), f"PerRunRevisionReceipt.{name}")
        string_value(
            self.work_item_id, "PerRunRevisionReceipt.work_item_id", max_length=256
        )
        int_value(
            self.requirement_revision_number,
            "PerRunRevisionReceipt.requirement_revision_number",
            minimum=1,
            maximum=10**9,
        )
        if not isinstance(self.state, RunReceiptState):
            fail("PerRunRevisionReceipt.state", "must be a RunReceiptState")
        string_value(
            self.provider_id, "PerRunRevisionReceipt.provider_id", max_length=128
        )
        if not isinstance(self.surface, ProviderSurfaceKind):
            fail("PerRunRevisionReceipt.surface", "must be a ProviderSurfaceKind")
        if self.control_used is not None and not isinstance(
            self.control_used, ProviderControlKind
        ):
            fail(
                "PerRunRevisionReceipt.control_used",
                "must be a ProviderControlKind or null",
            )
        _optional_identity(
            self.checkpoint_identity, "PerRunRevisionReceipt.checkpoint_identity"
        )
        _optional_identity(
            self.context_package_identity,
            "PerRunRevisionReceipt.context_package_identity",
        )
        int_value(
            self.recorded_at_ms,
            "PerRunRevisionReceipt.recorded_at_ms",
            minimum=0,
            maximum=_MAX_TIMESTAMP_MS,
        )
        bool_value(
            self.incorporation_proven, "PerRunRevisionReceipt.incorporation_proven"
        )
        bool_value(
            self.artifact_compliance_proven,
            "PerRunRevisionReceipt.artifact_compliance_proven",
        )
        if self.artifact_compliance_proven:
            fail(
                "PerRunRevisionReceipt.artifact_compliance_proven",
                "context insertion or checkpoint cannot prove artifact compliance",
            )
        if self.state is RunReceiptState.APPLICATION_CONFIRMED:
            if self.checkpoint_identity is None:
                fail(
                    "PerRunRevisionReceipt.checkpoint_identity",
                    "application-confirmed state requires a bound checkpoint_identity",
                )
            if self.control_used is not ProviderControlKind.CHECKPOINT_CONFIRM:
                fail(
                    "PerRunRevisionReceipt.control_used",
                    "application-confirmed state requires checkpoint-confirm control",
                )
            if not self.incorporation_proven:
                fail(
                    "PerRunRevisionReceipt.incorporation_proven",
                    "application-confirmed state with checkpoint must set "
                    "incorporation_proven=true",
                )
        else:
            if self.checkpoint_identity is not None:
                fail(
                    "PerRunRevisionReceipt.checkpoint_identity",
                    "only application-confirmed receipts may carry checkpoint_identity",
                )
            if self.incorporation_proven:
                fail(
                    "PerRunRevisionReceipt.incorporation_proven",
                    "non-confirmed receipts cannot claim incorporation_proven=true",
                )
        _require_hex64(
            self.receipt_signature, "PerRunRevisionReceipt.receipt_signature"
        )

    def unsigned_payload(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "workspace_identity": self.workspace_identity.uri,
            "work_item_id": self.work_item_id,
            "run_identity": self.run_identity.uri,
            "requirement_revision_identity": self.requirement_revision_identity.uri,
            "requirement_revision_number": self.requirement_revision_number,
            "state": self.state.value,
            "provider_id": self.provider_id,
            "surface": self.surface.value,
            "control_used": (
                None if self.control_used is None else self.control_used.value
            ),
            "checkpoint_identity": (
                None
                if self.checkpoint_identity is None
                else self.checkpoint_identity.uri
            ),
            "context_package_identity": (
                None
                if self.context_package_identity is None
                else self.context_package_identity.uri
            ),
            "run_initiator_member_identity": self.run_initiator_member_identity.uri,
            "work_owner_member_identity": self.work_owner_member_identity.uri,
            "collector_identity": self.collector_identity.uri,
            "recorded_at_ms": self.recorded_at_ms,
            "incorporation_proven": self.incorporation_proven,
            "artifact_compliance_proven": self.artifact_compliance_proven,
        }

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            **self.unsigned_payload(),
            "receipt_signature": self.receipt_signature,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "PerRunRevisionReceipt"
    ) -> PerRunRevisionReceipt:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "workspace_identity",
                    "work_item_id",
                    "run_identity",
                    "requirement_revision_identity",
                    "requirement_revision_number",
                    "state",
                    "provider_id",
                    "surface",
                    "control_used",
                    "checkpoint_identity",
                    "context_package_identity",
                    "run_initiator_member_identity",
                    "work_owner_member_identity",
                    "collector_identity",
                    "recorded_at_ms",
                    "incorporation_proven",
                    "artifact_compliance_proven",
                    "receipt_signature",
                }
            ),
        )
        control_raw = data["control_used"]
        control = (
            None
            if control_raw is None
            else enum_value(ProviderControlKind, control_raw, f"{path}.control_used")
        )
        return cls(
            workspace_identity=_parse_identity(
                data["workspace_identity"], f"{path}.workspace_identity"
            ),
            work_item_id=string_value(
                data["work_item_id"], f"{path}.work_item_id", max_length=256
            ),
            run_identity=_parse_identity(data["run_identity"], f"{path}.run_identity"),
            requirement_revision_identity=_parse_identity(
                data["requirement_revision_identity"],
                f"{path}.requirement_revision_identity",
            ),
            requirement_revision_number=int_value(
                data["requirement_revision_number"],
                f"{path}.requirement_revision_number",
                minimum=1,
                maximum=10**9,
            ),
            state=enum_value(RunReceiptState, data["state"], f"{path}.state"),
            provider_id=string_value(
                data["provider_id"], f"{path}.provider_id", max_length=128
            ),
            surface=enum_value(ProviderSurfaceKind, data["surface"], f"{path}.surface"),
            control_used=control,
            checkpoint_identity=_parse_optional_identity(
                data["checkpoint_identity"], f"{path}.checkpoint_identity"
            ),
            context_package_identity=_parse_optional_identity(
                data["context_package_identity"], f"{path}.context_package_identity"
            ),
            run_initiator_member_identity=_parse_identity(
                data["run_initiator_member_identity"],
                f"{path}.run_initiator_member_identity",
            ),
            work_owner_member_identity=_parse_identity(
                data["work_owner_member_identity"],
                f"{path}.work_owner_member_identity",
            ),
            collector_identity=_parse_identity(
                data["collector_identity"], f"{path}.collector_identity"
            ),
            recorded_at_ms=int_value(
                data["recorded_at_ms"],
                f"{path}.recorded_at_ms",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            ),
            incorporation_proven=bool_value(
                data["incorporation_proven"], f"{path}.incorporation_proven"
            ),
            artifact_compliance_proven=bool_value(
                data["artifact_compliance_proven"],
                f"{path}.artifact_compliance_proven",
            ),
            receipt_signature=_require_hex64(
                data["receipt_signature"], f"{path}.receipt_signature"
            ),
        )


@dataclass(frozen=True, slots=True)
class ObservationSyncAck:
    """Durable synchronization acknowledgement exposing replays and explicit gaps."""

    source_id: str
    collector_identity: ContentIdentity
    acknowledged_through_sequence: int
    accepted_event_ids: tuple[str, ...]
    deduplicated_event_ids: tuple[str, ...]
    missing_sequence_ranges: tuple[tuple[int, int], ...]
    synced_at_ms: int

    SCHEMA: ClassVar[str] = COLLABORATION_SYNC_ACK_SCHEMA

    def __post_init__(self) -> None:
        string_value(self.source_id, "ObservationSyncAck.source_id", max_length=128)
        _require_identity(
            self.collector_identity, "ObservationSyncAck.collector_identity"
        )
        int_value(
            self.acknowledged_through_sequence,
            "ObservationSyncAck.acknowledged_through_sequence",
            minimum=0,
            maximum=_MAX_TIMESTAMP_MS,
        )
        _require_sorted_unique_strings(
            self.accepted_event_ids,
            "ObservationSyncAck.accepted_event_ids",
            max_length=128,
        )
        _require_sorted_unique_strings(
            self.deduplicated_event_ids,
            "ObservationSyncAck.deduplicated_event_ids",
            max_length=128,
        )
        if (
            not isinstance(self.missing_sequence_ranges, tuple)
            or len(self.missing_sequence_ranges) > _MAX_ITEMS
        ):
            fail(
                "ObservationSyncAck.missing_sequence_ranges",
                f"must be a tuple of at most {_MAX_ITEMS} [start, end] pairs",
            )
        previous_end = 0
        for index, span in enumerate(self.missing_sequence_ranges):
            if not isinstance(span, tuple) or len(span) != 2:
                fail(
                    f"ObservationSyncAck.missing_sequence_ranges[{index}]",
                    "must be a 2-tuple (start, end)",
                )
            start = int_value(
                span[0],
                f"ObservationSyncAck.missing_sequence_ranges[{index}][0]",
                minimum=1,
                maximum=_MAX_TIMESTAMP_MS,
            )
            end = int_value(
                span[1],
                f"ObservationSyncAck.missing_sequence_ranges[{index}][1]",
                minimum=start,
                maximum=_MAX_TIMESTAMP_MS,
            )
            if start <= previous_end:
                fail(
                    f"ObservationSyncAck.missing_sequence_ranges[{index}]",
                    "missing sequence ranges must be strictly increasing and disjoint",
                )
            previous_end = end
        int_value(
            self.synced_at_ms,
            "ObservationSyncAck.synced_at_ms",
            minimum=0,
            maximum=_MAX_TIMESTAMP_MS,
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "source_id": self.source_id,
            "collector_identity": self.collector_identity.uri,
            "acknowledged_through_sequence": self.acknowledged_through_sequence,
            "accepted_event_ids": list(self.accepted_event_ids),
            "deduplicated_event_ids": list(self.deduplicated_event_ids),
            "missing_sequence_ranges": [
                [start, end] for start, end in self.missing_sequence_ranges
            ],
            "synced_at_ms": self.synced_at_ms,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ObservationSyncAck"
    ) -> ObservationSyncAck:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "source_id",
                    "collector_identity",
                    "acknowledged_through_sequence",
                    "accepted_event_ids",
                    "deduplicated_event_ids",
                    "missing_sequence_ranges",
                    "synced_at_ms",
                }
            ),
        )
        raw_ranges = list_value(
            data["missing_sequence_ranges"], f"{path}.missing_sequence_ranges"
        )
        ranges: list[tuple[int, int]] = []
        for index, span in enumerate(raw_ranges):
            pair = list_value(span, f"{path}.missing_sequence_ranges[{index}]")
            if len(pair) != 2:
                fail(
                    f"{path}.missing_sequence_ranges[{index}]",
                    "must have exactly 2 integers [start, end]",
                )
            ranges.append(
                (
                    int_value(
                        pair[0],
                        f"{path}.missing_sequence_ranges[{index}][0]",
                        minimum=1,
                        maximum=_MAX_TIMESTAMP_MS,
                    ),
                    int_value(
                        pair[1],
                        f"{path}.missing_sequence_ranges[{index}][1]",
                        minimum=1,
                        maximum=_MAX_TIMESTAMP_MS,
                    ),
                )
            )
        return cls(
            source_id=string_value(
                data["source_id"], f"{path}.source_id", max_length=128
            ),
            collector_identity=_parse_identity(
                data["collector_identity"], f"{path}.collector_identity"
            ),
            acknowledged_through_sequence=int_value(
                data["acknowledged_through_sequence"],
                f"{path}.acknowledged_through_sequence",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            ),
            accepted_event_ids=tuple(
                string_value(item, f"{path}.accepted_event_ids[{i}]", max_length=128)
                for i, item in enumerate(
                    list_value(data["accepted_event_ids"], f"{path}.accepted_event_ids")
                )
            ),
            deduplicated_event_ids=tuple(
                string_value(
                    item, f"{path}.deduplicated_event_ids[{i}]", max_length=128
                )
                for i, item in enumerate(
                    list_value(
                        data["deduplicated_event_ids"], f"{path}.deduplicated_event_ids"
                    )
                )
            ),
            missing_sequence_ranges=tuple(ranges),
            synced_at_ms=int_value(
                data["synced_at_ms"],
                f"{path}.synced_at_ms",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            ),
        )


@dataclass(frozen=True, slots=True)
class EvidenceMismatchCandidate:
    """Evidence-backed conflict or heuristic drift review candidate."""

    workspace_identity: ContentIdentity
    work_item_id: str
    requirement_revision_identity: ContentIdentity
    mismatch_kind: MismatchKind
    assumption_key: str
    conflicting_values: tuple[str, ...]
    artifact_refs: tuple[ExactArtifactRef, ...]
    evidence_event_ids: tuple[str, ...]
    review_required: bool
    auto_hold_eligible: bool

    SCHEMA: ClassVar[str] = COLLABORATION_MISMATCH_CANDIDATE_SCHEMA

    def __post_init__(self) -> None:
        _require_identity(
            self.workspace_identity, "EvidenceMismatchCandidate.workspace_identity"
        )
        string_value(
            self.work_item_id, "EvidenceMismatchCandidate.work_item_id", max_length=256
        )
        _require_identity(
            self.requirement_revision_identity,
            "EvidenceMismatchCandidate.requirement_revision_identity",
        )
        if not isinstance(self.mismatch_kind, MismatchKind):
            fail("EvidenceMismatchCandidate.mismatch_kind", "must be a MismatchKind")
        string_value(
            self.assumption_key,
            "EvidenceMismatchCandidate.assumption_key",
            max_length=128,
        )
        _require_sorted_unique_strings(
            self.conflicting_values,
            "EvidenceMismatchCandidate.conflicting_values",
            max_length=256,
        )
        if (
            not isinstance(self.artifact_refs, tuple)
            or len(self.artifact_refs) > _MAX_ITEMS
        ):
            fail(
                "EvidenceMismatchCandidate.artifact_refs",
                f"must be a tuple of at most {_MAX_ITEMS} ExactArtifactRef items",
            )
        for index, ref in enumerate(self.artifact_refs):
            if not isinstance(ref, ExactArtifactRef):
                fail(
                    f"EvidenceMismatchCandidate.artifact_refs[{index}]",
                    "must be an ExactArtifactRef",
                )
        _require_sorted_unique_strings(
            self.evidence_event_ids,
            "EvidenceMismatchCandidate.evidence_event_ids",
            max_length=128,
        )
        bool_value(self.review_required, "EvidenceMismatchCandidate.review_required")
        bool_value(
            self.auto_hold_eligible, "EvidenceMismatchCandidate.auto_hold_eligible"
        )
        if not self.review_required:
            fail(
                "EvidenceMismatchCandidate.review_required",
                "mismatch candidates always require review",
            )
        if self.mismatch_kind is MismatchKind.HEURISTIC_DRIFT:
            if self.auto_hold_eligible:
                fail(
                    "EvidenceMismatchCandidate.auto_hold_eligible",
                    "heuristic drift stays a review request and cannot auto-hold",
                )
        else:
            if len(self.conflicting_values) < 2:
                fail(
                    "EvidenceMismatchCandidate.conflicting_values",
                    "deterministic conflict requires at least two conflicting values",
                )
            if not self.artifact_refs:
                fail(
                    "EvidenceMismatchCandidate.artifact_refs",
                    "deterministic conflict requires exact artifact references",
                )
            if not self.evidence_event_ids:
                fail(
                    "EvidenceMismatchCandidate.evidence_event_ids",
                    "deterministic conflict requires evidence event IDs",
                )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "workspace_identity": self.workspace_identity.uri,
            "work_item_id": self.work_item_id,
            "requirement_revision_identity": self.requirement_revision_identity.uri,
            "mismatch_kind": self.mismatch_kind.value,
            "assumption_key": self.assumption_key,
            "conflicting_values": list(self.conflicting_values),
            "artifact_refs": [item.to_dict() for item in self.artifact_refs],
            "evidence_event_ids": list(self.evidence_event_ids),
            "review_required": self.review_required,
            "auto_hold_eligible": self.auto_hold_eligible,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "EvidenceMismatchCandidate"
    ) -> EvidenceMismatchCandidate:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "workspace_identity",
                    "work_item_id",
                    "requirement_revision_identity",
                    "mismatch_kind",
                    "assumption_key",
                    "conflicting_values",
                    "artifact_refs",
                    "evidence_event_ids",
                    "review_required",
                    "auto_hold_eligible",
                }
            ),
        )
        return cls(
            workspace_identity=_parse_identity(
                data["workspace_identity"], f"{path}.workspace_identity"
            ),
            work_item_id=string_value(
                data["work_item_id"], f"{path}.work_item_id", max_length=256
            ),
            requirement_revision_identity=_parse_identity(
                data["requirement_revision_identity"],
                f"{path}.requirement_revision_identity",
            ),
            mismatch_kind=enum_value(
                MismatchKind, data["mismatch_kind"], f"{path}.mismatch_kind"
            ),
            assumption_key=string_value(
                data["assumption_key"], f"{path}.assumption_key", max_length=128
            ),
            conflicting_values=tuple(
                string_value(item, f"{path}.conflicting_values[{i}]", max_length=256)
                for i, item in enumerate(
                    list_value(data["conflicting_values"], f"{path}.conflicting_values")
                )
            ),
            artifact_refs=tuple(
                ExactArtifactRef.from_dict(item, path=f"{path}.artifact_refs[{i}]")
                for i, item in enumerate(
                    list_value(data["artifact_refs"], f"{path}.artifact_refs")
                )
            ),
            evidence_event_ids=tuple(
                string_value(item, f"{path}.evidence_event_ids[{i}]", max_length=128)
                for i, item in enumerate(
                    list_value(data["evidence_event_ids"], f"{path}.evidence_event_ids")
                )
            ),
            review_required=bool_value(
                data["review_required"], f"{path}.review_required"
            ),
            auto_hold_eligible=bool_value(
                data["auto_hold_eligible"], f"{path}.auto_hold_eligible"
            ),
        )


@dataclass(frozen=True, slots=True)
class ArtifactAcceptanceBoundaryCheck:
    """Artifact acceptance check bound to exact artifact and requirement revisions."""

    workspace_identity: ContentIdentity
    work_item_id: str
    boundary: EnforcementBoundaryKind
    requirement_revision_identity: ContentIdentity
    artifact_refs: tuple[ExactArtifactRef, ...]
    evidence_identities: tuple[ContentIdentity, ...]
    evidence_requirement_revision_identity: ContentIdentity
    approver_member_identity: ContentIdentity | None
    require_current_coverage: bool
    disposition: AcceptanceDisposition
    policy_identity: ContentIdentity
    enforcement_point_supported: bool
    checked_at_ms: int
    outcome_notes: str

    SCHEMA: ClassVar[str] = COLLABORATION_ARTIFACT_ACCEPTANCE_SCHEMA

    def __post_init__(self) -> None:
        for name in (
            "workspace_identity",
            "requirement_revision_identity",
            "evidence_requirement_revision_identity",
            "policy_identity",
        ):
            _require_identity(
                getattr(self, name), f"ArtifactAcceptanceBoundaryCheck.{name}"
            )
        string_value(
            self.work_item_id,
            "ArtifactAcceptanceBoundaryCheck.work_item_id",
            max_length=256,
        )
        if not isinstance(self.boundary, EnforcementBoundaryKind):
            fail(
                "ArtifactAcceptanceBoundaryCheck.boundary",
                "must be an EnforcementBoundaryKind",
            )
        if (
            not isinstance(self.artifact_refs, tuple)
            or not self.artifact_refs
            or len(self.artifact_refs) > _MAX_ITEMS
        ):
            fail(
                "ArtifactAcceptanceBoundaryCheck.artifact_refs",
                f"must contain 1..{_MAX_ITEMS} ExactArtifactRef items",
            )
        for index, ref in enumerate(self.artifact_refs):
            if not isinstance(ref, ExactArtifactRef):
                fail(
                    f"ArtifactAcceptanceBoundaryCheck.artifact_refs[{index}]",
                    "must be an ExactArtifactRef",
                )
        _require_sorted_unique_identities(
            self.evidence_identities,
            "ArtifactAcceptanceBoundaryCheck.evidence_identities",
        )
        _optional_identity(
            self.approver_member_identity,
            "ArtifactAcceptanceBoundaryCheck.approver_member_identity",
        )
        bool_value(
            self.require_current_coverage,
            "ArtifactAcceptanceBoundaryCheck.require_current_coverage",
        )
        if not isinstance(self.disposition, AcceptanceDisposition):
            fail(
                "ArtifactAcceptanceBoundaryCheck.disposition",
                "must be an AcceptanceDisposition",
            )
        bool_value(
            self.enforcement_point_supported,
            "ArtifactAcceptanceBoundaryCheck.enforcement_point_supported",
        )
        int_value(
            self.checked_at_ms,
            "ArtifactAcceptanceBoundaryCheck.checked_at_ms",
            minimum=0,
            maximum=_MAX_TIMESTAMP_MS,
        )
        string_value(
            self.outcome_notes,
            "ArtifactAcceptanceBoundaryCheck.outcome_notes",
            max_length=1024,
        )
        if self.disposition is AcceptanceDisposition.ACCEPTED:
            if self.approver_member_identity is None:
                fail(
                    "ArtifactAcceptanceBoundaryCheck.approver_member_identity",
                    "accepted disposition needs an authorized approver_member_identity",
                )
            if (
                self.require_current_coverage
                and self.evidence_requirement_revision_identity
                != self.requirement_revision_identity
            ):
                fail(
                    "ArtifactAcceptanceBoundaryCheck.evidence_requirement_revision_identity",
                    "stale evidence cannot satisfy accepted disposition when "
                    "current coverage is required",
                )
        if self.disposition is AcceptanceDisposition.HELD:
            if not self.enforcement_point_supported:
                fail(
                    "ArtifactAcceptanceBoundaryCheck.enforcement_point_supported",
                    "held disposition requires a supported enforcement point",
                )
            if self.approver_member_identity is None:
                fail(
                    "ArtifactAcceptanceBoundaryCheck.approver_member_identity",
                    "held disposition requires an authorized actor",
                )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "workspace_identity": self.workspace_identity.uri,
            "work_item_id": self.work_item_id,
            "boundary": self.boundary.value,
            "requirement_revision_identity": self.requirement_revision_identity.uri,
            "artifact_refs": [item.to_dict() for item in self.artifact_refs],
            "evidence_identities": [item.uri for item in self.evidence_identities],
            "evidence_requirement_revision_identity": (
                self.evidence_requirement_revision_identity.uri
            ),
            "approver_member_identity": (
                None
                if self.approver_member_identity is None
                else self.approver_member_identity.uri
            ),
            "require_current_coverage": self.require_current_coverage,
            "disposition": self.disposition.value,
            "policy_identity": self.policy_identity.uri,
            "enforcement_point_supported": self.enforcement_point_supported,
            "checked_at_ms": self.checked_at_ms,
            "outcome_notes": self.outcome_notes,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ArtifactAcceptanceBoundaryCheck"
    ) -> ArtifactAcceptanceBoundaryCheck:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "workspace_identity",
                    "work_item_id",
                    "boundary",
                    "requirement_revision_identity",
                    "artifact_refs",
                    "evidence_identities",
                    "evidence_requirement_revision_identity",
                    "approver_member_identity",
                    "require_current_coverage",
                    "disposition",
                    "policy_identity",
                    "enforcement_point_supported",
                    "checked_at_ms",
                    "outcome_notes",
                }
            ),
        )
        return cls(
            workspace_identity=_parse_identity(
                data["workspace_identity"], f"{path}.workspace_identity"
            ),
            work_item_id=string_value(
                data["work_item_id"], f"{path}.work_item_id", max_length=256
            ),
            boundary=enum_value(
                EnforcementBoundaryKind, data["boundary"], f"{path}.boundary"
            ),
            requirement_revision_identity=_parse_identity(
                data["requirement_revision_identity"],
                f"{path}.requirement_revision_identity",
            ),
            artifact_refs=tuple(
                ExactArtifactRef.from_dict(item, path=f"{path}.artifact_refs[{i}]")
                for i, item in enumerate(
                    list_value(data["artifact_refs"], f"{path}.artifact_refs")
                )
            ),
            evidence_identities=tuple(
                _parse_identity(item, f"{path}.evidence_identities[{i}]")
                for i, item in enumerate(
                    list_value(
                        data["evidence_identities"], f"{path}.evidence_identities"
                    )
                )
            ),
            evidence_requirement_revision_identity=_parse_identity(
                data["evidence_requirement_revision_identity"],
                f"{path}.evidence_requirement_revision_identity",
            ),
            approver_member_identity=_parse_optional_identity(
                data["approver_member_identity"], f"{path}.approver_member_identity"
            ),
            require_current_coverage=bool_value(
                data["require_current_coverage"], f"{path}.require_current_coverage"
            ),
            disposition=enum_value(
                AcceptanceDisposition, data["disposition"], f"{path}.disposition"
            ),
            policy_identity=_parse_identity(
                data["policy_identity"], f"{path}.policy_identity"
            ),
            enforcement_point_supported=bool_value(
                data["enforcement_point_supported"],
                f"{path}.enforcement_point_supported",
            ),
            checked_at_ms=int_value(
                data["checked_at_ms"],
                f"{path}.checked_at_ms",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            ),
            outcome_notes=string_value(
                data["outcome_notes"], f"{path}.outcome_notes", max_length=1024
            ),
        )
