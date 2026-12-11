"""Versioned acceptance-repair evidence for packaged native root rejections."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar

from .._validation import (
    contract_fields,
    enum_value,
    fail,
    int_value,
    parse_tuple,
    string_value,
)
from ..identity import ContentIdentity, contract_identity
from ..standard_lifecycle_membership import StandardNodeFailurePhase
from ._common import identity, portable_name
from .candidate_repair import (
    CandidateFailureClassification,
    CandidateRepairDiagnostic,
    CandidateRepairRequest,
)

NATIVE_ROOT_ACCEPTANCE_REJECTION_EVIDENCE_SCHEMA = (
    "urn:literate-ai:schema:v1:native-root-acceptance-rejection-evidence"
)
NATIVE_ROOT_ACCEPTANCE_REPAIR_RECORD_SCHEMA = (
    "urn:literate-ai:schema:v1:native-root-acceptance-repair-record"
)
NATIVE_ROOT_ACCEPTANCE_REPAIR_HISTORY_SCHEMA = (
    "urn:literate-ai:schema:v1:native-root-acceptance-repair-history"
)

NATIVE_ROOT_VALUE_MISMATCH_CODE = "component_acceptance.native_root_result_mismatch"
RUST_HARNESS_RESULT_MISMATCH_CODE = "component_acceptance.rust_harness_result_mismatch"
NATIVE_ROOT_RETRYABLE_ACCEPT_CODES = frozenset(
    {
        NATIVE_ROOT_VALUE_MISMATCH_CODE,
        RUST_HARNESS_RESULT_MISMATCH_CODE,
    }
)
NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK = (
    "The independent native library verifier rejected the packaged library's "
    "public behavior; regenerate a complete fresh replacement strictly from "
    "the approved public specifications and interfaces."
)

_ABSOLUTE_PATH = re.compile(r"(?:^|\s)(?:/|[A-Za-z]:[\\/]|\\\\)")
_SECRET = re.compile(
    r"(?i)(?:api[_-]?key|access[_-]?token|bearer|password|private[_-]?key|secret)"
)


class NativeRootAcceptanceRejectionClass(StrEnum):
    VALUE_MISMATCH = "value-mismatch"
    PROTOCOL_OR_INVENTORY_MISMATCH = "protocol-or-inventory-mismatch"
    CUSTODY_OR_AUTHORITY_VIOLATION = "custody-or-authority-violation"
    EXECUTION_OR_DEADLINE_FAILURE = "execution-or-deadline-failure"


class NativeRootAcceptanceRepairDisposition(StrEnum):
    REPAIRED_CONTINUATION = "repaired-continuation"
    EXHAUSTED = "exhausted"
    TERMINAL_REFUSED = "terminal-refused"


class NativeRootAcceptanceRepairOutcome(StrEnum):
    ACCEPTED = "accepted"
    EXHAUSTED = "exhausted"
    TERMINAL = "terminal"


def _validate_sanitized_feedback(value: str, path: str) -> str:
    text = string_value(value, path, max_length=512)
    if any(ord(character) < 32 and character not in "\n\t" for character in text):
        fail(path, "contains control bytes")
    if _ABSOLUTE_PATH.search(text) or _SECRET.search(text):
        fail(path, "must exclude absolute paths and secret-bearing material")
    return text


@dataclass(frozen=True, slots=True)
class NativeRootAcceptanceRejectionEvidence:
    """Versioned evidence linking packaged root rejection to candidate custody.

    This record is data only and never grants continuation authority by itself.
    """

    component_revision: ContentIdentity
    attempt_index: int
    node_attempt_identity: ContentIdentity
    generation_request_identity: ContentIdentity
    repair_request_identity: ContentIdentity | None
    node_lifecycle_result_identity: ContentIdentity
    root_build_result_identity: ContentIdentity
    artifact_graph_identity: ContentIdentity
    link_plan_identity: ContentIdentity
    package_plan_identity: ContentIdentity
    package_result_identity: ContentIdentity
    package_custody_identity: ContentIdentity
    target_identity: ContentIdentity
    verifier_identity: ContentIdentity
    profile_identity: ContentIdentity
    approved_authority_identity: ContentIdentity
    run_owner_identity: ContentIdentity
    deadline_epoch_ms: int
    rejection_class: NativeRootAcceptanceRejectionClass
    code: str
    failure_evidence_identity: ContentIdentity
    sanitized_feedback: str

    SCHEMA: ClassVar[str] = NATIVE_ROOT_ACCEPTANCE_REJECTION_EVIDENCE_SCHEMA

    _REQUIRED_IDENTITIES: ClassVar[tuple[str, ...]] = (
        "component_revision",
        "node_attempt_identity",
        "generation_request_identity",
        "node_lifecycle_result_identity",
        "root_build_result_identity",
        "artifact_graph_identity",
        "link_plan_identity",
        "package_plan_identity",
        "package_result_identity",
        "package_custody_identity",
        "target_identity",
        "verifier_identity",
        "profile_identity",
        "approved_authority_identity",
        "run_owner_identity",
        "failure_evidence_identity",
    )

    def __post_init__(self) -> None:
        for name in self._REQUIRED_IDENTITIES:
            identity(
                getattr(self, name),
                f"NativeRootAcceptanceRejectionEvidence.{name}",
            )
        int_value(
            self.attempt_index,
            "NativeRootAcceptanceRejectionEvidence.attempt_index",
            minimum=0,
            maximum=2,
        )
        if self.attempt_index == 0 and self.repair_request_identity is not None:
            fail(
                "NativeRootAcceptanceRejectionEvidence.repair_request_identity",
                "initial attempt cannot claim a repair request",
            )
        if self.attempt_index > 0:
            identity(
                self.repair_request_identity,
                "NativeRootAcceptanceRejectionEvidence.repair_request_identity",
            )
        int_value(
            self.deadline_epoch_ms,
            "NativeRootAcceptanceRejectionEvidence.deadline_epoch_ms",
            minimum=1,
        )
        if not isinstance(self.rejection_class, NativeRootAcceptanceRejectionClass):
            fail(
                "NativeRootAcceptanceRejectionEvidence.rejection_class",
                "must be a NativeRootAcceptanceRejectionClass",
            )
        portable_name(self.code, "NativeRootAcceptanceRejectionEvidence.code")
        feedback = _validate_sanitized_feedback(
            self.sanitized_feedback,
            "NativeRootAcceptanceRejectionEvidence.sanitized_feedback",
        )
        if self.rejection_class is NativeRootAcceptanceRejectionClass.VALUE_MISMATCH:
            if self.code not in NATIVE_ROOT_RETRYABLE_ACCEPT_CODES:
                fail(
                    "NativeRootAcceptanceRejectionEvidence.code",
                    "value-mismatch rejection requires an exact native-result code",
                )
            if feedback != NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK:
                fail(
                    "NativeRootAcceptanceRejectionEvidence.sanitized_feedback",
                    "value-mismatch feedback must use the exact fixed statement",
                )

    @property
    def is_repair_eligible(self) -> bool:
        return self.rejection_class is NativeRootAcceptanceRejectionClass.VALUE_MISMATCH

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "component_revision": self.component_revision.to_dict(),
            "attempt_index": self.attempt_index,
            "node_attempt_identity": self.node_attempt_identity.to_dict(),
            "generation_request_identity": self.generation_request_identity.to_dict(),
            "repair_request_identity": (
                None
                if self.repair_request_identity is None
                else self.repair_request_identity.to_dict()
            ),
            "node_lifecycle_result_identity": (
                self.node_lifecycle_result_identity.to_dict()
            ),
            "root_build_result_identity": self.root_build_result_identity.to_dict(),
            "artifact_graph_identity": self.artifact_graph_identity.to_dict(),
            "link_plan_identity": self.link_plan_identity.to_dict(),
            "package_plan_identity": self.package_plan_identity.to_dict(),
            "package_result_identity": self.package_result_identity.to_dict(),
            "package_custody_identity": self.package_custody_identity.to_dict(),
            "target_identity": self.target_identity.to_dict(),
            "verifier_identity": self.verifier_identity.to_dict(),
            "profile_identity": self.profile_identity.to_dict(),
            "approved_authority_identity": self.approved_authority_identity.to_dict(),
            "run_owner_identity": self.run_owner_identity.to_dict(),
            "deadline_epoch_ms": self.deadline_epoch_ms,
            "rejection_class": self.rejection_class.value,
            "code": self.code,
            "failure_evidence_identity": self.failure_evidence_identity.to_dict(),
            "sanitized_feedback": self.sanitized_feedback,
        }

    @classmethod
    def from_dict(
        cls,
        value: Any,
        *,
        path: str = "NativeRootAcceptanceRejectionEvidence",
    ) -> NativeRootAcceptanceRejectionEvidence:
        required = frozenset(
            {
                *cls._REQUIRED_IDENTITIES,
                "attempt_index",
                "repair_request_identity",
                "deadline_epoch_ms",
                "rejection_class",
                "code",
                "sanitized_feedback",
            }
        )
        data = contract_fields(
            value, path=path, schema_uri=cls.SCHEMA, required=required
        )
        identities = {
            name: ContentIdentity.from_dict(data[name], path=f"{path}.{name}")
            for name in cls._REQUIRED_IDENTITIES
        }
        raw_repair = data["repair_request_identity"]
        return cls(
            **identities,
            attempt_index=int_value(
                data["attempt_index"], f"{path}.attempt_index", minimum=0, maximum=2
            ),
            repair_request_identity=(
                None
                if raw_repair is None
                else ContentIdentity.from_dict(
                    raw_repair, path=f"{path}.repair_request_identity"
                )
            ),
            deadline_epoch_ms=int_value(
                data["deadline_epoch_ms"], f"{path}.deadline_epoch_ms", minimum=1
            ),
            rejection_class=enum_value(
                NativeRootAcceptanceRejectionClass,
                data["rejection_class"],
                f"{path}.rejection_class",
            ),
            code=portable_name(data["code"], f"{path}.code"),
            sanitized_feedback=string_value(
                data["sanitized_feedback"],
                f"{path}.sanitized_feedback",
                max_length=512,
            ),
        )


@dataclass(frozen=True, slots=True)
class NativeRootAcceptanceRepairRecord:
    """One packaged root-acceptance rejection and bounded continuation decision."""

    component_revision: ContentIdentity
    attempt_index: int
    rejected_chain_attempt_identity: ContentIdentity
    rejection: NativeRootAcceptanceRejectionEvidence
    diagnostic: CandidateRepairDiagnostic
    replacement_repair_request: CandidateRepairRequest | None
    disposition: NativeRootAcceptanceRepairDisposition

    SCHEMA: ClassVar[str] = NATIVE_ROOT_ACCEPTANCE_REPAIR_RECORD_SCHEMA

    def __post_init__(self) -> None:
        identity(
            self.component_revision,
            "NativeRootAcceptanceRepairRecord.component_revision",
        )
        int_value(
            self.attempt_index,
            "NativeRootAcceptanceRepairRecord.attempt_index",
            minimum=0,
            maximum=2,
        )
        identity(
            self.rejected_chain_attempt_identity,
            "NativeRootAcceptanceRepairRecord.rejected_chain_attempt_identity",
        )
        if not isinstance(self.rejection, NativeRootAcceptanceRejectionEvidence):
            fail(
                "NativeRootAcceptanceRepairRecord.rejection",
                "must be a NativeRootAcceptanceRejectionEvidence",
            )
        if not isinstance(self.diagnostic, CandidateRepairDiagnostic):
            fail(
                "NativeRootAcceptanceRepairRecord.diagnostic",
                "must be a CandidateRepairDiagnostic",
            )
        if not isinstance(self.disposition, NativeRootAcceptanceRepairDisposition):
            fail(
                "NativeRootAcceptanceRepairRecord.disposition",
                "must be a NativeRootAcceptanceRepairDisposition",
            )
        if (
            self.rejection.component_revision != self.component_revision
            or self.rejection.attempt_index != self.attempt_index
        ):
            fail(
                "NativeRootAcceptanceRepairRecord.rejection",
                "must bind this exact Component and attempt index",
            )
        if self.rejected_chain_attempt_identity == self.rejection.node_attempt_identity:
            fail(
                "NativeRootAcceptanceRepairRecord.rejected_chain_attempt_identity",
                "must preserve the immutable node-stage attempt separately from "
                "the root-rejected chain attempt",
            )
        if (
            self.diagnostic.component_revision != self.component_revision
            or self.diagnostic.phase is not StandardNodeFailurePhase.ACCEPT
            or self.diagnostic.code != self.rejection.code
            or self.diagnostic.failure_evidence_identity != self.rejection.identity
        ):
            fail(
                "NativeRootAcceptanceRepairRecord.diagnostic",
                "must bind this exact packaged root-acceptance rejection",
            )
        if (
            self.disposition
            is NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION
        ):
            if (
                self.attempt_index >= 2
                or not self.rejection.is_repair_eligible
                or self.diagnostic.classification
                is not CandidateFailureClassification.RETRYABLE
            ):
                fail(
                    "NativeRootAcceptanceRepairRecord.disposition",
                    "continuation requires an eligible retryable rejection "
                    "within the shared three-attempt budget",
                )
            if not isinstance(self.replacement_repair_request, CandidateRepairRequest):
                fail(
                    "NativeRootAcceptanceRepairRecord.replacement_repair_request",
                    "continuation requires a typed CandidateRepairRequest",
                )
            request = self.replacement_repair_request
            if (
                request.component_revision != self.component_revision
                or request.attempt_index != self.attempt_index + 1
                or request.diagnostic_identity != self.diagnostic.identity
                or request.predecessor_attempt_identities[-1]
                != self.rejected_chain_attempt_identity
                or request.bounded_generation_request_identity
                == self.rejection.generation_request_identity
            ):
                fail(
                    "NativeRootAcceptanceRepairRecord.replacement_repair_request",
                    "must bind this exact rejection and a changed generation request",
                )
        elif self.disposition is NativeRootAcceptanceRepairDisposition.EXHAUSTED:
            if (
                self.attempt_index != 2
                or not self.rejection.is_repair_eligible
                or self.diagnostic.classification
                is not CandidateFailureClassification.RETRYABLE
                or self.replacement_repair_request is not None
            ):
                fail(
                    "NativeRootAcceptanceRepairRecord.disposition",
                    "exhaustion occurs only when an eligible rejection consumes "
                    "the final shared attempt",
                )
        else:
            if (
                self.diagnostic.classification
                is not CandidateFailureClassification.TERMINAL
                or self.replacement_repair_request is not None
            ):
                fail(
                    "NativeRootAcceptanceRepairRecord.disposition",
                    "terminal refusal requires a terminal diagnostic and no "
                    "replacement request",
                )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "component_revision": self.component_revision.to_dict(),
            "attempt_index": self.attempt_index,
            "rejected_chain_attempt_identity": (
                self.rejected_chain_attempt_identity.to_dict()
            ),
            "rejection": self.rejection.to_dict(),
            "diagnostic": self.diagnostic.to_dict(),
            "replacement_repair_request": (
                None
                if self.replacement_repair_request is None
                else self.replacement_repair_request.to_dict()
            ),
            "disposition": self.disposition.value,
        }

    @classmethod
    def from_dict(
        cls,
        value: Any,
        *,
        path: str = "NativeRootAcceptanceRepairRecord",
    ) -> NativeRootAcceptanceRepairRecord:
        required = frozenset(
            {
                "component_revision",
                "attempt_index",
                "rejected_chain_attempt_identity",
                "rejection",
                "diagnostic",
                "replacement_repair_request",
                "disposition",
            }
        )
        data = contract_fields(
            value, path=path, schema_uri=cls.SCHEMA, required=required
        )
        raw_request = data["replacement_repair_request"]
        return cls(
            component_revision=ContentIdentity.from_dict(
                data["component_revision"], path=f"{path}.component_revision"
            ),
            attempt_index=int_value(
                data["attempt_index"], f"{path}.attempt_index", minimum=0, maximum=2
            ),
            rejected_chain_attempt_identity=ContentIdentity.from_dict(
                data["rejected_chain_attempt_identity"],
                path=f"{path}.rejected_chain_attempt_identity",
            ),
            rejection=NativeRootAcceptanceRejectionEvidence.from_dict(
                data["rejection"], path=f"{path}.rejection"
            ),
            diagnostic=CandidateRepairDiagnostic.from_dict(
                data["diagnostic"], path=f"{path}.diagnostic"
            ),
            replacement_repair_request=(
                None
                if raw_request is None
                else CandidateRepairRequest.from_dict(
                    raw_request, path=f"{path}.replacement_repair_request"
                )
            ),
            disposition=enum_value(
                NativeRootAcceptanceRepairDisposition,
                data["disposition"],
                f"{path}.disposition",
            ),
        )


@dataclass(frozen=True, slots=True)
class NativeRootAcceptanceRepairHistory:
    """Ordered packaged root-acceptance rejection/replacement history for one run."""

    component_revision: ContentIdentity
    approved_authority_identity: ContentIdentity
    run_owner_identity: ContentIdentity
    records: tuple[NativeRootAcceptanceRepairRecord, ...]
    final_candidate_attempt_identity: ContentIdentity
    final_root_integration_identity: ContentIdentity | None
    outcome: NativeRootAcceptanceRepairOutcome

    SCHEMA: ClassVar[str] = NATIVE_ROOT_ACCEPTANCE_REPAIR_HISTORY_SCHEMA

    def __post_init__(self) -> None:
        for name in (
            "component_revision",
            "approved_authority_identity",
            "run_owner_identity",
            "final_candidate_attempt_identity",
        ):
            identity(
                getattr(self, name),
                f"NativeRootAcceptanceRepairHistory.{name}",
            )
        if not isinstance(self.records, tuple) or not 1 <= len(self.records) <= 3:
            fail(
                "NativeRootAcceptanceRepairHistory.records",
                "must contain one to three ordered repair records",
            )
        if not isinstance(self.outcome, NativeRootAcceptanceRepairOutcome):
            fail(
                "NativeRootAcceptanceRepairHistory.outcome",
                "must be a NativeRootAcceptanceRepairOutcome",
            )
        if self.final_root_integration_identity is not None:
            identity(
                self.final_root_integration_identity,
                "NativeRootAcceptanceRepairHistory.final_root_integration_identity",
            )
        previous_index = -1
        seen_requests: set[str] = set()
        seen_packages: set[str] = set()
        seen_node_attempts: set[str] = set()
        seen_chain_attempts: set[str] = set()
        for position, record in enumerate(self.records):
            if not isinstance(record, NativeRootAcceptanceRepairRecord):
                fail(
                    f"NativeRootAcceptanceRepairHistory.records[{position}]",
                    "must be a NativeRootAcceptanceRepairRecord",
                )
            if (
                record.component_revision != self.component_revision
                or record.rejection.approved_authority_identity
                != self.approved_authority_identity
                or record.rejection.run_owner_identity != self.run_owner_identity
            ):
                fail(
                    f"NativeRootAcceptanceRepairHistory.records[{position}]",
                    "must bind the exact root Component, approved authority, "
                    "and current run owner",
                )
            if record.attempt_index <= previous_index:
                fail(
                    "NativeRootAcceptanceRepairHistory.records",
                    "attempt indices must be strictly increasing",
                )
            previous_index = record.attempt_index
            if (
                position < len(self.records) - 1
                and record.disposition
                is not NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION
            ):
                fail(
                    "NativeRootAcceptanceRepairHistory.records",
                    "only a continuation record may have a successor",
                )
            seen_requests.add(record.rejection.generation_request_identity.uri)
            seen_packages.add(record.rejection.package_result_identity.uri)
            seen_node_attempts.add(record.rejection.node_attempt_identity.uri)
            seen_chain_attempts.add(record.rejected_chain_attempt_identity.uri)
        if (
            len(seen_requests) != len(self.records)
            or len(seen_packages) != len(self.records)
            or len(seen_node_attempts) != len(self.records)
            or len(seen_chain_attempts) != len(self.records)
        ):
            fail(
                "NativeRootAcceptanceRepairHistory.records",
                "rejected requests, packages, and attempts must be distinct",
            )
        last = self.records[-1]
        rejected_identities = seen_node_attempts | seen_chain_attempts
        if self.outcome is NativeRootAcceptanceRepairOutcome.ACCEPTED:
            if (
                self.final_root_integration_identity is None
                or last.disposition
                is not NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION
                or self.final_candidate_attempt_identity.uri in rejected_identities
            ):
                fail(
                    "NativeRootAcceptanceRepairHistory.outcome",
                    "accepted history requires a passing replacement and final "
                    "root integration distinct from every rejected candidate",
                )
        elif self.outcome is NativeRootAcceptanceRepairOutcome.EXHAUSTED:
            if self.final_root_integration_identity is not None:
                fail(
                    "NativeRootAcceptanceRepairHistory.final_root_integration_identity",
                    "exhausted history cannot claim final root integration",
                )
            if last.disposition is NativeRootAcceptanceRepairDisposition.EXHAUSTED:
                if (
                    self.final_candidate_attempt_identity
                    != last.rejected_chain_attempt_identity
                ):
                    fail(
                        "NativeRootAcceptanceRepairHistory.final_candidate_attempt_identity",
                        "must bind the final exhausted chain attempt",
                    )
            elif (
                last.disposition
                is NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION
            ):
                if self.final_candidate_attempt_identity.uri in rejected_identities:
                    fail(
                        "NativeRootAcceptanceRepairHistory.final_candidate_attempt_identity",
                        "post-continuation exhaustion must name the subsequent attempt",
                    )
            else:
                fail(
                    "NativeRootAcceptanceRepairHistory.outcome",
                    "terminal refusal cannot be classified as exhausted",
                )
        else:
            if self.final_root_integration_identity is not None:
                fail(
                    "NativeRootAcceptanceRepairHistory.final_root_integration_identity",
                    "terminal history cannot claim final root integration",
                )
            if (
                last.disposition
                is NativeRootAcceptanceRepairDisposition.TERMINAL_REFUSED
            ):
                if (
                    self.final_candidate_attempt_identity
                    != last.rejected_chain_attempt_identity
                ):
                    fail(
                        "NativeRootAcceptanceRepairHistory.final_candidate_attempt_identity",
                        "must bind the final terminal chain attempt",
                    )
            elif (
                last.disposition
                is NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION
            ):
                if self.final_candidate_attempt_identity.uri in rejected_identities:
                    fail(
                        "NativeRootAcceptanceRepairHistory."
                        "final_candidate_attempt_identity",
                        "post-continuation terminal failure must name next attempt",
                    )
            else:
                fail(
                    "NativeRootAcceptanceRepairHistory.outcome",
                    "exhausted root rejection cannot be classified as terminal",
                )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "component_revision": self.component_revision.to_dict(),
            "approved_authority_identity": self.approved_authority_identity.to_dict(),
            "run_owner_identity": self.run_owner_identity.to_dict(),
            "records": [item.to_dict() for item in self.records],
            "final_candidate_attempt_identity": (
                self.final_candidate_attempt_identity.to_dict()
            ),
            "final_root_integration_identity": (
                None
                if self.final_root_integration_identity is None
                else self.final_root_integration_identity.to_dict()
            ),
            "outcome": self.outcome.value,
        }

    @classmethod
    def from_dict(
        cls,
        value: Any,
        *,
        path: str = "NativeRootAcceptanceRepairHistory",
    ) -> NativeRootAcceptanceRepairHistory:
        required = frozenset(
            {
                "component_revision",
                "approved_authority_identity",
                "run_owner_identity",
                "records",
                "final_candidate_attempt_identity",
                "final_root_integration_identity",
                "outcome",
            }
        )
        data = contract_fields(
            value, path=path, schema_uri=cls.SCHEMA, required=required
        )
        raw_final_root = data["final_root_integration_identity"]
        return cls(
            component_revision=ContentIdentity.from_dict(
                data["component_revision"], path=f"{path}.component_revision"
            ),
            approved_authority_identity=ContentIdentity.from_dict(
                data["approved_authority_identity"],
                path=f"{path}.approved_authority_identity",
            ),
            run_owner_identity=ContentIdentity.from_dict(
                data["run_owner_identity"], path=f"{path}.run_owner_identity"
            ),
            records=parse_tuple(
                data["records"],
                f"{path}.records",
                NativeRootAcceptanceRepairRecord.from_dict,
            ),
            final_candidate_attempt_identity=ContentIdentity.from_dict(
                data["final_candidate_attempt_identity"],
                path=f"{path}.final_candidate_attempt_identity",
            ),
            final_root_integration_identity=(
                None
                if raw_final_root is None
                else ContentIdentity.from_dict(
                    raw_final_root,
                    path=f"{path}.final_root_integration_identity",
                )
            ),
            outcome=enum_value(
                NativeRootAcceptanceRepairOutcome,
                data["outcome"],
                f"{path}.outcome",
            ),
        )


__all__ = [
    "NATIVE_ROOT_ACCEPTANCE_REJECTION_EVIDENCE_SCHEMA",
    "NATIVE_ROOT_ACCEPTANCE_REPAIR_HISTORY_SCHEMA",
    "NATIVE_ROOT_ACCEPTANCE_REPAIR_RECORD_SCHEMA",
    "NATIVE_ROOT_RETRYABLE_ACCEPT_CODES",
    "NATIVE_ROOT_VALUE_MISMATCH_CODE",
    "NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK",
    "RUST_HARNESS_RESULT_MISMATCH_CODE",
    "NativeRootAcceptanceRejectionClass",
    "NativeRootAcceptanceRejectionEvidence",
    "NativeRootAcceptanceRepairDisposition",
    "NativeRootAcceptanceRepairHistory",
    "NativeRootAcceptanceRepairOutcome",
    "NativeRootAcceptanceRepairRecord",
]
