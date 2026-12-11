"""Versioned identity, surface, work, observation, and revision contracts (ADR 0065).

These contracts define the portable framework boundary for multi-member,
cross-provider collaboration. Decoded envelopes are data only: they never grant
enrollment, permission, run control, or acceptance authority without independent
application verification.
"""

from __future__ import annotations

import re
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
    optional_string,
    string_value,
)
from .identity import ContentIdentity, canonical_identity, contract_identity
from .paths import canonical_relative_posix_path

COLLABORATION_MEMBER_SCHEMA = "literate-ai/collaboration-member@1"
COLLABORATION_MEMBERSHIP_MAPPING_SCHEMA = (
    "literate-ai/collaboration-membership-mapping@1"
)
COLLABORATION_ARTIFACT_REF_SCHEMA = "literate-ai/collaboration-artifact-ref@1"
COLLABORATION_WORK_REF_SCHEMA = "literate-ai/collaboration-work-ref@1"
COLLABORATION_SURFACE_CAPABILITY_SCHEMA = (
    "literate-ai/collaboration-surface-capability@1"
)
COLLABORATION_AGENT_RUN_SCHEMA = "literate-ai/collaboration-agent-run@1"
COLLABORATION_OBSERVATION_EVENT_SCHEMA = "literate-ai/collaboration-observation-event@1"
COLLABORATION_REQUIREMENT_REVISION_SCHEMA = (
    "literate-ai/collaboration-requirement-revision@1"
)

_HEX_64_RE = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_MUTABLE_CUSTODY_PREFIXES = ("refs/heads/", "branch:", "tag:", "title:")
_ASSUMPTION_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}=[^\x00-\x1f]{1,256}$")
_MAX_TIMESTAMP_MS = 2**63 - 1
_MAX_ITEMS = 256


class ProviderSurfaceKind(StrEnum):
    CLI = "cli"
    DESKTOP = "desktop"
    WEB = "web"
    HOSTED = "hosted"
    MCP_GATEWAY = "mcp-gateway"


class SurfaceCoverageLevel(StrEnum):
    NATIVE_TELEMETRY = "native-telemetry"
    ADAPTER_OBSERVED = "adapter-observed"
    MCP_GATEWAY_ONLY = "mcp-gateway-only"
    UNKNOWN = "unknown"
    UNSUPPORTED = "unsupported"


class ProviderControlKind(StrEnum):
    NOTIFY = "notify"
    DELIVER_CONTEXT = "deliver-context"
    CHECKPOINT_CONFIRM = "checkpoint-confirm"
    MANUAL_REFRESH = "manual-refresh"
    HOLD_BOUNDARY = "hold-boundary"


class MemberPermission(StrEnum):
    READ_EVIDENCE = "read-evidence"
    READ_TRANSCRIPTS = "read-transcripts"
    REVISE_INTENT = "revise-intent"
    CONTROL_RUN = "control-run"
    ACCEPT_OUTCOME = "accept-outcome"
    CONFIRM_ASSOCIATION = "confirm-association"


class WorkRecordState(StrEnum):
    FINDING = "finding"
    HYPOTHESIS = "hypothesis"
    PROPOSAL = "proposal"
    ACCEPTED_DECISION = "accepted-decision"


class EvidenceSourceKind(StrEnum):
    AGENT_STATEMENT = "agent-statement"
    COLLECTOR_OBSERVATION = "collector-observation"
    EXTERNAL_TEST_RESULT = "external-test-result"
    HUMAN_ACCEPTANCE = "human-acceptance"


class EvidenceVisibility(StrEnum):
    WORKSPACE = "workspace"
    RESTRICTED = "restricted"


class CostBasisStatus(StrEnum):
    MEASURED = "measured"
    ESTIMATED = "estimated"
    UNKNOWN = "unknown"


class AssociationStatus(StrEnum):
    CONFIRMED = "confirmed"
    PROPOSED_AMBIGUOUS = "proposed-ambiguous"


def _require_identity(value: object, path: str) -> ContentIdentity:
    if not isinstance(value, ContentIdentity):
        fail(path, "must be a ContentIdentity")
    return value


def _optional_identity(value: object, path: str) -> ContentIdentity | None:
    if value is None:
        return None
    return _require_identity(value, path)


def _parse_identity(value: object, path: str) -> ContentIdentity:
    return ContentIdentity.parse_uri(string_value(value, path, max_length=128))


def _parse_optional_identity(value: object, path: str) -> ContentIdentity | None:
    if value is None:
        return None
    return _parse_identity(value, path)


def _require_hex64(value: object, path: str) -> str:
    text = string_value(value, path, max_length=64)
    if not _HEX_64_RE.fullmatch(text):
        fail(path, "must be 64 lower-case hexadecimal characters")
    return text


def _require_sorted_unique_strings(
    values: tuple[str, ...], path: str, *, max_length: int = 512
) -> None:
    if not isinstance(values, tuple) or len(values) > _MAX_ITEMS:
        fail(path, f"must be a tuple with at most {_MAX_ITEMS} items")
    for index, item in enumerate(values):
        string_value(item, f"{path}[{index}]", max_length=max_length)
    if values != tuple(sorted(set(values))):
        fail(path, "must be sorted and deduplicated")


def _require_sorted_unique_identities(
    values: tuple[ContentIdentity, ...], path: str
) -> None:
    if not isinstance(values, tuple) or len(values) > _MAX_ITEMS:
        fail(path, f"must be a tuple with at most {_MAX_ITEMS} identities")
    for index, item in enumerate(values):
        _require_identity(item, f"{path}[{index}]")
    uris = tuple(item.uri for item in values)
    if uris != tuple(sorted(set(uris))):
        fail(path, "must be sorted and deduplicated by canonical URI")


def _require_sorted_unique_enums(
    values: tuple[Any, ...], enum_type: type[StrEnum], path: str
) -> None:
    if not isinstance(values, tuple) or len(values) > _MAX_ITEMS:
        fail(path, f"must be a tuple with at most {_MAX_ITEMS} items")
    for index, item in enumerate(values):
        if not isinstance(item, enum_type):
            fail(f"{path}[{index}]", f"must be a {enum_type.__name__}")
    raw = tuple(item.value for item in values)
    if raw != tuple(sorted(set(raw))):
        fail(path, "must be sorted and deduplicated")


@dataclass(frozen=True, slots=True)
class WorkspaceMember:
    """One authenticated workspace member and their independent permissions."""

    workspace_identity: ContentIdentity
    member_identity: ContentIdentity
    display_handle: str
    permissions: tuple[MemberPermission, ...]
    revoked: bool
    enrollment_provenance_identity: ContentIdentity

    SCHEMA: ClassVar[str] = COLLABORATION_MEMBER_SCHEMA

    def __post_init__(self) -> None:
        _require_identity(self.workspace_identity, "WorkspaceMember.workspace_identity")
        _require_identity(self.member_identity, "WorkspaceMember.member_identity")
        string_value(
            self.display_handle, "WorkspaceMember.display_handle", max_length=128
        )
        _require_sorted_unique_enums(
            self.permissions, MemberPermission, "WorkspaceMember.permissions"
        )
        bool_value(self.revoked, "WorkspaceMember.revoked")
        _require_identity(
            self.enrollment_provenance_identity,
            "WorkspaceMember.enrollment_provenance_identity",
        )

    def has_permission(self, permission: MemberPermission) -> bool:
        return not self.revoked and permission in self.permissions

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "workspace_identity": self.workspace_identity.uri,
            "member_identity": self.member_identity.uri,
            "display_handle": self.display_handle,
            "permissions": [item.value for item in self.permissions],
            "revoked": self.revoked,
            "enrollment_provenance_identity": self.enrollment_provenance_identity.uri,
        }

    @classmethod
    def from_dict(cls, value: Any, *, path: str = "WorkspaceMember") -> WorkspaceMember:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "workspace_identity",
                    "member_identity",
                    "display_handle",
                    "permissions",
                    "revoked",
                    "enrollment_provenance_identity",
                }
            ),
        )
        raw_permissions = list_value(data["permissions"], f"{path}.permissions")
        permissions = tuple(
            enum_value(MemberPermission, item, f"{path}.permissions[{index}]")
            for index, item in enumerate(raw_permissions)
        )
        return cls(
            workspace_identity=_parse_identity(
                data["workspace_identity"], f"{path}.workspace_identity"
            ),
            member_identity=_parse_identity(
                data["member_identity"], f"{path}.member_identity"
            ),
            display_handle=string_value(
                data["display_handle"], f"{path}.display_handle", max_length=128
            ),
            permissions=permissions,
            revoked=bool_value(data["revoked"], f"{path}.revoked"),
            enrollment_provenance_identity=_parse_identity(
                data["enrollment_provenance_identity"],
                f"{path}.enrollment_provenance_identity",
            ),
        )


@dataclass(frozen=True, slots=True)
class AuthenticatedMembershipMapping:
    """Application-signed mapping from a provider account ID to a workspace member."""

    workspace_identity: ContentIdentity
    member_identity: ContentIdentity
    provider_id: str
    provider_account_id: str
    connection_identity: ContentIdentity
    collector_identity: ContentIdentity
    issuer_identity: ContentIdentity
    issued_at_ms: int
    expires_at_ms: int
    revoked: bool
    attestation_signature: str

    SCHEMA: ClassVar[str] = COLLABORATION_MEMBERSHIP_MAPPING_SCHEMA

    def __post_init__(self) -> None:
        for name in (
            "workspace_identity",
            "member_identity",
            "connection_identity",
            "collector_identity",
            "issuer_identity",
        ):
            _require_identity(
                getattr(self, name), f"AuthenticatedMembershipMapping.{name}"
            )
        string_value(
            self.provider_id,
            "AuthenticatedMembershipMapping.provider_id",
            max_length=128,
        )
        string_value(
            self.provider_account_id,
            "AuthenticatedMembershipMapping.provider_account_id",
            max_length=256,
        )
        int_value(
            self.issued_at_ms,
            "AuthenticatedMembershipMapping.issued_at_ms",
            minimum=0,
            maximum=_MAX_TIMESTAMP_MS,
        )
        int_value(
            self.expires_at_ms,
            "AuthenticatedMembershipMapping.expires_at_ms",
            minimum=1,
            maximum=_MAX_TIMESTAMP_MS,
        )
        if self.expires_at_ms <= self.issued_at_ms:
            fail(
                "AuthenticatedMembershipMapping.expires_at_ms",
                "must be strictly greater than issued_at_ms",
            )
        bool_value(self.revoked, "AuthenticatedMembershipMapping.revoked")
        _require_hex64(
            self.attestation_signature,
            "AuthenticatedMembershipMapping.attestation_signature",
        )

    def unsigned_payload(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "workspace_identity": self.workspace_identity.uri,
            "member_identity": self.member_identity.uri,
            "provider_id": self.provider_id,
            "provider_account_id": self.provider_account_id,
            "connection_identity": self.connection_identity.uri,
            "collector_identity": self.collector_identity.uri,
            "issuer_identity": self.issuer_identity.uri,
            "issued_at_ms": self.issued_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "revoked": self.revoked,
        }

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            **self.unsigned_payload(),
            "attestation_signature": self.attestation_signature,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "AuthenticatedMembershipMapping"
    ) -> AuthenticatedMembershipMapping:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "workspace_identity",
                    "member_identity",
                    "provider_id",
                    "provider_account_id",
                    "connection_identity",
                    "collector_identity",
                    "issuer_identity",
                    "issued_at_ms",
                    "expires_at_ms",
                    "revoked",
                    "attestation_signature",
                }
            ),
        )
        return cls(
            workspace_identity=_parse_identity(
                data["workspace_identity"], f"{path}.workspace_identity"
            ),
            member_identity=_parse_identity(
                data["member_identity"], f"{path}.member_identity"
            ),
            provider_id=string_value(
                data["provider_id"], f"{path}.provider_id", max_length=128
            ),
            provider_account_id=string_value(
                data["provider_account_id"],
                f"{path}.provider_account_id",
                max_length=256,
            ),
            connection_identity=_parse_identity(
                data["connection_identity"], f"{path}.connection_identity"
            ),
            collector_identity=_parse_identity(
                data["collector_identity"], f"{path}.collector_identity"
            ),
            issuer_identity=_parse_identity(
                data["issuer_identity"], f"{path}.issuer_identity"
            ),
            issued_at_ms=int_value(
                data["issued_at_ms"],
                f"{path}.issued_at_ms",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            ),
            expires_at_ms=int_value(
                data["expires_at_ms"],
                f"{path}.expires_at_ms",
                minimum=1,
                maximum=_MAX_TIMESTAMP_MS,
            ),
            revoked=bool_value(data["revoked"], f"{path}.revoked"),
            attestation_signature=_require_hex64(
                data["attestation_signature"], f"{path}.attestation_signature"
            ),
        )


@dataclass(frozen=True, slots=True)
class ExactArtifactRef:
    """Exact artifact binding content identity and immutable custody reference."""

    repository_identity: ContentIdentity
    artifact_path: str
    content_identity: ContentIdentity
    custody_reference: str
    commit_sha: str | None = None
    document_revision_identity: ContentIdentity | None = None

    SCHEMA: ClassVar[str] = COLLABORATION_ARTIFACT_REF_SCHEMA

    def __post_init__(self) -> None:
        _require_identity(
            self.repository_identity, "ExactArtifactRef.repository_identity"
        )
        try:
            normalized = canonical_relative_posix_path(
                self.artifact_path, label="ExactArtifactRef.artifact_path"
            ).as_posix()
        except (TypeError, ValueError) as exc:
            fail("ExactArtifactRef.artifact_path", str(exc))
        if normalized != self.artifact_path:
            fail(
                "ExactArtifactRef.artifact_path",
                "must be a canonical relative POSIX path",
            )
        _require_identity(self.content_identity, "ExactArtifactRef.content_identity")
        custody = string_value(
            self.custody_reference,
            "ExactArtifactRef.custody_reference",
            max_length=512,
        )
        lowered = custody.lower()
        if lowered.startswith(_MUTABLE_CUSTODY_PREFIXES):
            fail(
                "ExactArtifactRef.custody_reference",
                "mutable branch, tag, or document title cannot substitute for custody",
            )
        if self.commit_sha is not None:
            sha = string_value(
                self.commit_sha, "ExactArtifactRef.commit_sha", max_length=64
            )
            if not _COMMIT_SHA_RE.fullmatch(sha):
                fail(
                    "ExactArtifactRef.commit_sha",
                    "must be a 40- or 64-character lower-case hexadecimal commit SHA",
                )
        _optional_identity(
            self.document_revision_identity,
            "ExactArtifactRef.document_revision_identity",
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "repository_identity": self.repository_identity.uri,
            "artifact_path": self.artifact_path,
            "content_identity": self.content_identity.uri,
            "custody_reference": self.custody_reference,
            "commit_sha": self.commit_sha,
            "document_revision_identity": (
                None
                if self.document_revision_identity is None
                else self.document_revision_identity.uri
            ),
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ExactArtifactRef"
    ) -> ExactArtifactRef:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "repository_identity",
                    "artifact_path",
                    "content_identity",
                    "custody_reference",
                    "commit_sha",
                    "document_revision_identity",
                }
            ),
        )
        return cls(
            repository_identity=_parse_identity(
                data["repository_identity"], f"{path}.repository_identity"
            ),
            artifact_path=string_value(
                data["artifact_path"], f"{path}.artifact_path", max_length=512
            ),
            content_identity=_parse_identity(
                data["content_identity"], f"{path}.content_identity"
            ),
            custody_reference=string_value(
                data["custody_reference"], f"{path}.custody_reference", max_length=512
            ),
            commit_sha=optional_string(data["commit_sha"], f"{path}.commit_sha"),
            document_revision_identity=_parse_optional_identity(
                data["document_revision_identity"],
                f"{path}.document_revision_identity",
            ),
        )


@dataclass(frozen=True, slots=True)
class SharedWorkReference:
    """Canonical project, repository, and typed work-item reference."""

    project_identity: ContentIdentity
    repository_identity: ContentIdentity
    work_item_id: str
    association_status: AssociationStatus
    confirmed_by_member_identity: ContentIdentity | None = None
    issue_ref: str | None = None
    branch_name: str | None = None
    commit_sha: str | None = None
    document_revision_identity: ContentIdentity | None = None
    local_path_hint: str | None = None
    hint_host_scope: str | None = None
    hint_collector_identity: ContentIdentity | None = None

    SCHEMA: ClassVar[str] = COLLABORATION_WORK_REF_SCHEMA

    def __post_init__(self) -> None:
        _require_identity(self.project_identity, "SharedWorkReference.project_identity")
        _require_identity(
            self.repository_identity, "SharedWorkReference.repository_identity"
        )
        string_value(
            self.work_item_id, "SharedWorkReference.work_item_id", max_length=256
        )
        if not isinstance(self.association_status, AssociationStatus):
            fail(
                "SharedWorkReference.association_status",
                "must be an AssociationStatus",
            )
        _optional_identity(
            self.confirmed_by_member_identity,
            "SharedWorkReference.confirmed_by_member_identity",
        )
        if self.association_status is AssociationStatus.CONFIRMED:
            if self.confirmed_by_member_identity is None:
                fail(
                    "SharedWorkReference.confirmed_by_member_identity",
                    "must be set when association_status is confirmed",
                )
        elif self.confirmed_by_member_identity is not None:
            fail(
                "SharedWorkReference.confirmed_by_member_identity",
                "must be null when association_status is proposed-ambiguous",
            )
        optional_string(self.issue_ref, "SharedWorkReference.issue_ref")
        optional_string(self.branch_name, "SharedWorkReference.branch_name")
        if self.commit_sha is not None:
            sha = string_value(
                self.commit_sha, "SharedWorkReference.commit_sha", max_length=64
            )
            if not _COMMIT_SHA_RE.fullmatch(sha):
                fail(
                    "SharedWorkReference.commit_sha",
                    "must be a 40- or 64-character lower-case hexadecimal commit SHA",
                )
        _optional_identity(
            self.document_revision_identity,
            "SharedWorkReference.document_revision_identity",
        )
        optional_string(self.local_path_hint, "SharedWorkReference.local_path_hint")
        optional_string(self.hint_host_scope, "SharedWorkReference.hint_host_scope")
        _optional_identity(
            self.hint_collector_identity,
            "SharedWorkReference.hint_collector_identity",
        )
        hint_present = self.local_path_hint is not None
        if hint_present and (
            self.hint_host_scope is None or self.hint_collector_identity is None
        ):
            fail(
                "SharedWorkReference.local_path_hint",
                "local path hint requires hint_host_scope and hint_collector_identity",
            )
        if not hint_present and (
            self.hint_host_scope is not None or self.hint_collector_identity is not None
        ):
            fail(
                "SharedWorkReference.hint_host_scope",
                "hint_host_scope and hint_collector_identity require local_path_hint",
            )

    @property
    def canonical_work_identity(self) -> ContentIdentity:
        """Stable shared work identity independent of local host path hints."""

        return canonical_identity(
            {
                "schema": "literate-ai/collaboration-canonical-work-identity@1",
                "project_identity": self.project_identity.uri,
                "repository_identity": self.repository_identity.uri,
                "work_item_id": self.work_item_id,
            }
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "project_identity": self.project_identity.uri,
            "repository_identity": self.repository_identity.uri,
            "work_item_id": self.work_item_id,
            "association_status": self.association_status.value,
            "confirmed_by_member_identity": (
                None
                if self.confirmed_by_member_identity is None
                else self.confirmed_by_member_identity.uri
            ),
            "issue_ref": self.issue_ref,
            "branch_name": self.branch_name,
            "commit_sha": self.commit_sha,
            "document_revision_identity": (
                None
                if self.document_revision_identity is None
                else self.document_revision_identity.uri
            ),
            "local_path_hint": self.local_path_hint,
            "hint_host_scope": self.hint_host_scope,
            "hint_collector_identity": (
                None
                if self.hint_collector_identity is None
                else self.hint_collector_identity.uri
            ),
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "SharedWorkReference"
    ) -> SharedWorkReference:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "project_identity",
                    "repository_identity",
                    "work_item_id",
                    "association_status",
                    "confirmed_by_member_identity",
                    "issue_ref",
                    "branch_name",
                    "commit_sha",
                    "document_revision_identity",
                    "local_path_hint",
                    "hint_host_scope",
                    "hint_collector_identity",
                }
            ),
        )
        return cls(
            project_identity=_parse_identity(
                data["project_identity"], f"{path}.project_identity"
            ),
            repository_identity=_parse_identity(
                data["repository_identity"], f"{path}.repository_identity"
            ),
            work_item_id=string_value(
                data["work_item_id"], f"{path}.work_item_id", max_length=256
            ),
            association_status=enum_value(
                AssociationStatus,
                data["association_status"],
                f"{path}.association_status",
            ),
            confirmed_by_member_identity=_parse_optional_identity(
                data["confirmed_by_member_identity"],
                f"{path}.confirmed_by_member_identity",
            ),
            issue_ref=optional_string(data["issue_ref"], f"{path}.issue_ref"),
            branch_name=optional_string(data["branch_name"], f"{path}.branch_name"),
            commit_sha=optional_string(data["commit_sha"], f"{path}.commit_sha"),
            document_revision_identity=_parse_optional_identity(
                data["document_revision_identity"],
                f"{path}.document_revision_identity",
            ),
            local_path_hint=optional_string(
                data["local_path_hint"], f"{path}.local_path_hint"
            ),
            hint_host_scope=optional_string(
                data["hint_host_scope"], f"{path}.hint_host_scope"
            ),
            hint_collector_identity=_parse_optional_identity(
                data["hint_collector_identity"], f"{path}.hint_collector_identity"
            ),
        )


@dataclass(frozen=True, slots=True)
class ProviderSurfaceCapabilityReport:
    """Truthful, versioned capability and coverage report for one provider surface."""

    provider_id: str
    surface: ProviderSurfaceKind
    coverage: SurfaceCoverageLevel
    observable_events: tuple[str, ...]
    available_controls: tuple[ProviderControlKind, ...]
    evidence_sources: tuple[EvidenceSourceKind, ...]
    freshness_seconds: int | None
    known_gaps: tuple[str, ...]
    mcp_gateway_scoped_only: bool
    opentelemetry_verified: bool
    opentelemetry_test_evidence_identity: ContentIdentity | None
    disconnected: bool

    SCHEMA: ClassVar[str] = COLLABORATION_SURFACE_CAPABILITY_SCHEMA

    def __post_init__(self) -> None:
        string_value(
            self.provider_id,
            "ProviderSurfaceCapabilityReport.provider_id",
            max_length=128,
        )
        if not isinstance(self.surface, ProviderSurfaceKind):
            fail(
                "ProviderSurfaceCapabilityReport.surface",
                "must be a ProviderSurfaceKind",
            )
        if not isinstance(self.coverage, SurfaceCoverageLevel):
            fail(
                "ProviderSurfaceCapabilityReport.coverage",
                "must be a SurfaceCoverageLevel",
            )
        _require_sorted_unique_strings(
            self.observable_events,
            "ProviderSurfaceCapabilityReport.observable_events",
            max_length=128,
        )
        _require_sorted_unique_enums(
            self.available_controls,
            ProviderControlKind,
            "ProviderSurfaceCapabilityReport.available_controls",
        )
        _require_sorted_unique_enums(
            self.evidence_sources,
            EvidenceSourceKind,
            "ProviderSurfaceCapabilityReport.evidence_sources",
        )
        if self.freshness_seconds is not None:
            int_value(
                self.freshness_seconds,
                "ProviderSurfaceCapabilityReport.freshness_seconds",
                minimum=0,
                maximum=86400 * 365,
            )
        _require_sorted_unique_strings(
            self.known_gaps,
            "ProviderSurfaceCapabilityReport.known_gaps",
            max_length=256,
        )
        bool_value(
            self.mcp_gateway_scoped_only,
            "ProviderSurfaceCapabilityReport.mcp_gateway_scoped_only",
        )
        bool_value(
            self.opentelemetry_verified,
            "ProviderSurfaceCapabilityReport.opentelemetry_verified",
        )
        _optional_identity(
            self.opentelemetry_test_evidence_identity,
            "ProviderSurfaceCapabilityReport.opentelemetry_test_evidence_identity",
        )
        bool_value(self.disconnected, "ProviderSurfaceCapabilityReport.disconnected")
        if self.disconnected or self.coverage in {
            SurfaceCoverageLevel.UNKNOWN,
            SurfaceCoverageLevel.UNSUPPORTED,
        }:
            if self.coverage not in {
                SurfaceCoverageLevel.UNKNOWN,
                SurfaceCoverageLevel.UNSUPPORTED,
            }:
                fail(
                    "ProviderSurfaceCapabilityReport.coverage",
                    "disconnected surface must report unknown or unsupported coverage",
                )
            if self.available_controls:
                fail(
                    "ProviderSurfaceCapabilityReport.available_controls",
                    "unavailable surface cannot list controls",
                )
            if self.freshness_seconds is not None:
                fail(
                    "ProviderSurfaceCapabilityReport.freshness_seconds",
                    "unavailable surface requires null freshness",
                )
        if (
            self.surface is ProviderSurfaceKind.MCP_GATEWAY
            or self.coverage is SurfaceCoverageLevel.MCP_GATEWAY_ONLY
        ) and not self.mcp_gateway_scoped_only:
            fail(
                "ProviderSurfaceCapabilityReport.mcp_gateway_scoped_only",
                "MCP gateway observation must declare mcp_gateway_scoped_only=true",
            )
        if (
            self.opentelemetry_verified
            and self.opentelemetry_test_evidence_identity is None
        ):
            fail(
                "ProviderSurfaceCapabilityReport.opentelemetry_test_evidence_identity",
                "OpenTelemetry coverage claims require working test evidence identity",
            )
        if (
            not self.opentelemetry_verified
            and self.opentelemetry_test_evidence_identity is not None
        ):
            fail(
                "ProviderSurfaceCapabilityReport.opentelemetry_verified",
                "opentelemetry_test_evidence_identity requires "
                "opentelemetry_verified=true",
            )

    def supports_control(self, control: ProviderControlKind) -> bool:
        return not self.disconnected and control in self.available_controls

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "provider_id": self.provider_id,
            "surface": self.surface.value,
            "coverage": self.coverage.value,
            "observable_events": list(self.observable_events),
            "available_controls": [item.value for item in self.available_controls],
            "evidence_sources": [item.value for item in self.evidence_sources],
            "freshness_seconds": self.freshness_seconds,
            "known_gaps": list(self.known_gaps),
            "mcp_gateway_scoped_only": self.mcp_gateway_scoped_only,
            "opentelemetry_verified": self.opentelemetry_verified,
            "opentelemetry_test_evidence_identity": (
                None
                if self.opentelemetry_test_evidence_identity is None
                else self.opentelemetry_test_evidence_identity.uri
            ),
            "disconnected": self.disconnected,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ProviderSurfaceCapabilityReport"
    ) -> ProviderSurfaceCapabilityReport:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "provider_id",
                    "surface",
                    "coverage",
                    "observable_events",
                    "available_controls",
                    "evidence_sources",
                    "freshness_seconds",
                    "known_gaps",
                    "mcp_gateway_scoped_only",
                    "opentelemetry_verified",
                    "opentelemetry_test_evidence_identity",
                    "disconnected",
                }
            ),
        )
        freshness = data["freshness_seconds"]
        if freshness is not None:
            freshness = int_value(
                freshness, f"{path}.freshness_seconds", minimum=0, maximum=86400 * 365
            )
        return cls(
            provider_id=string_value(
                data["provider_id"], f"{path}.provider_id", max_length=128
            ),
            surface=enum_value(ProviderSurfaceKind, data["surface"], f"{path}.surface"),
            coverage=enum_value(
                SurfaceCoverageLevel, data["coverage"], f"{path}.coverage"
            ),
            observable_events=tuple(
                string_value(item, f"{path}.observable_events[{i}]", max_length=128)
                for i, item in enumerate(
                    list_value(data["observable_events"], f"{path}.observable_events")
                )
            ),
            available_controls=tuple(
                enum_value(ProviderControlKind, item, f"{path}.available_controls[{i}]")
                for i, item in enumerate(
                    list_value(data["available_controls"], f"{path}.available_controls")
                )
            ),
            evidence_sources=tuple(
                enum_value(EvidenceSourceKind, item, f"{path}.evidence_sources[{i}]")
                for i, item in enumerate(
                    list_value(data["evidence_sources"], f"{path}.evidence_sources")
                )
            ),
            freshness_seconds=freshness,
            known_gaps=tuple(
                string_value(item, f"{path}.known_gaps[{i}]", max_length=256)
                for i, item in enumerate(
                    list_value(data["known_gaps"], f"{path}.known_gaps")
                )
            ),
            mcp_gateway_scoped_only=bool_value(
                data["mcp_gateway_scoped_only"], f"{path}.mcp_gateway_scoped_only"
            ),
            opentelemetry_verified=bool_value(
                data["opentelemetry_verified"], f"{path}.opentelemetry_verified"
            ),
            opentelemetry_test_evidence_identity=_parse_optional_identity(
                data["opentelemetry_test_evidence_identity"],
                f"{path}.opentelemetry_test_evidence_identity",
            ),
            disconnected=bool_value(data["disconnected"], f"{path}.disconnected"),
        )


@dataclass(frozen=True, slots=True)
class AgentRunRecord:
    """One agent run with distinct initiator, owner, service, and approver roles."""

    run_identity: ContentIdentity
    workspace_identity: ContentIdentity
    work_reference: SharedWorkReference
    provider_id: str
    surface: ProviderSurfaceKind
    connection_identity: ContentIdentity
    collector_identity: ContentIdentity
    provider_account_id: str
    membership_mapping_identity: ContentIdentity
    run_initiator_member_identity: ContentIdentity
    work_owner_member_identity: ContentIdentity
    service_actor_identity: ContentIdentity | None
    outcome_approver_member_identity: ContentIdentity | None
    capability_report_identity: ContentIdentity
    cost_basis_status: CostBasisStatus
    measured_cost_micro_usd: int | None
    started_at_ms: int

    SCHEMA: ClassVar[str] = COLLABORATION_AGENT_RUN_SCHEMA

    def __post_init__(self) -> None:
        for name in (
            "run_identity",
            "workspace_identity",
            "connection_identity",
            "collector_identity",
            "membership_mapping_identity",
            "run_initiator_member_identity",
            "work_owner_member_identity",
            "capability_report_identity",
        ):
            _require_identity(getattr(self, name), f"AgentRunRecord.{name}")
        if not isinstance(self.work_reference, SharedWorkReference):
            fail("AgentRunRecord.work_reference", "must be a SharedWorkReference")
        string_value(self.provider_id, "AgentRunRecord.provider_id", max_length=128)
        if not isinstance(self.surface, ProviderSurfaceKind):
            fail("AgentRunRecord.surface", "must be a ProviderSurfaceKind")
        string_value(
            self.provider_account_id,
            "AgentRunRecord.provider_account_id",
            max_length=256,
        )
        _optional_identity(
            self.service_actor_identity, "AgentRunRecord.service_actor_identity"
        )
        _optional_identity(
            self.outcome_approver_member_identity,
            "AgentRunRecord.outcome_approver_member_identity",
        )
        if not isinstance(self.cost_basis_status, CostBasisStatus):
            fail("AgentRunRecord.cost_basis_status", "must be a CostBasisStatus")
        if self.cost_basis_status is CostBasisStatus.UNKNOWN:
            if self.measured_cost_micro_usd is not None:
                fail(
                    "AgentRunRecord.measured_cost_micro_usd",
                    "must be null when cost_basis_status is unknown",
                )
        else:
            if self.measured_cost_micro_usd is None:
                fail(
                    "AgentRunRecord.measured_cost_micro_usd",
                    "must be provided when cost_basis_status is measured or estimated",
                )
            int_value(
                self.measured_cost_micro_usd,
                "AgentRunRecord.measured_cost_micro_usd",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            )
        int_value(
            self.started_at_ms,
            "AgentRunRecord.started_at_ms",
            minimum=0,
            maximum=_MAX_TIMESTAMP_MS,
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "run_identity": self.run_identity.uri,
            "workspace_identity": self.workspace_identity.uri,
            "work_reference": self.work_reference.to_dict(),
            "provider_id": self.provider_id,
            "surface": self.surface.value,
            "connection_identity": self.connection_identity.uri,
            "collector_identity": self.collector_identity.uri,
            "provider_account_id": self.provider_account_id,
            "membership_mapping_identity": self.membership_mapping_identity.uri,
            "run_initiator_member_identity": self.run_initiator_member_identity.uri,
            "work_owner_member_identity": self.work_owner_member_identity.uri,
            "service_actor_identity": (
                None
                if self.service_actor_identity is None
                else self.service_actor_identity.uri
            ),
            "outcome_approver_member_identity": (
                None
                if self.outcome_approver_member_identity is None
                else self.outcome_approver_member_identity.uri
            ),
            "capability_report_identity": self.capability_report_identity.uri,
            "cost_basis_status": self.cost_basis_status.value,
            "measured_cost_micro_usd": self.measured_cost_micro_usd,
            "started_at_ms": self.started_at_ms,
        }

    @classmethod
    def from_dict(cls, value: Any, *, path: str = "AgentRunRecord") -> AgentRunRecord:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "run_identity",
                    "workspace_identity",
                    "work_reference",
                    "provider_id",
                    "surface",
                    "connection_identity",
                    "collector_identity",
                    "provider_account_id",
                    "membership_mapping_identity",
                    "run_initiator_member_identity",
                    "work_owner_member_identity",
                    "service_actor_identity",
                    "outcome_approver_member_identity",
                    "capability_report_identity",
                    "cost_basis_status",
                    "measured_cost_micro_usd",
                    "started_at_ms",
                }
            ),
        )
        cost = data["measured_cost_micro_usd"]
        if cost is not None:
            cost = int_value(
                cost,
                f"{path}.measured_cost_micro_usd",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            )
        return cls(
            run_identity=_parse_identity(data["run_identity"], f"{path}.run_identity"),
            workspace_identity=_parse_identity(
                data["workspace_identity"], f"{path}.workspace_identity"
            ),
            work_reference=SharedWorkReference.from_dict(
                data["work_reference"], path=f"{path}.work_reference"
            ),
            provider_id=string_value(
                data["provider_id"], f"{path}.provider_id", max_length=128
            ),
            surface=enum_value(ProviderSurfaceKind, data["surface"], f"{path}.surface"),
            connection_identity=_parse_identity(
                data["connection_identity"], f"{path}.connection_identity"
            ),
            collector_identity=_parse_identity(
                data["collector_identity"], f"{path}.collector_identity"
            ),
            provider_account_id=string_value(
                data["provider_account_id"],
                f"{path}.provider_account_id",
                max_length=256,
            ),
            membership_mapping_identity=_parse_identity(
                data["membership_mapping_identity"],
                f"{path}.membership_mapping_identity",
            ),
            run_initiator_member_identity=_parse_identity(
                data["run_initiator_member_identity"],
                f"{path}.run_initiator_member_identity",
            ),
            work_owner_member_identity=_parse_identity(
                data["work_owner_member_identity"],
                f"{path}.work_owner_member_identity",
            ),
            service_actor_identity=_parse_optional_identity(
                data["service_actor_identity"], f"{path}.service_actor_identity"
            ),
            outcome_approver_member_identity=_parse_optional_identity(
                data["outcome_approver_member_identity"],
                f"{path}.outcome_approver_member_identity",
            ),
            capability_report_identity=_parse_identity(
                data["capability_report_identity"],
                f"{path}.capability_report_identity",
            ),
            cost_basis_status=enum_value(
                CostBasisStatus,
                data["cost_basis_status"],
                f"{path}.cost_basis_status",
            ),
            measured_cost_micro_usd=cost,
            started_at_ms=int_value(
                data["started_at_ms"],
                f"{path}.started_at_ms",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            ),
        )


@dataclass(frozen=True, slots=True)
class RunObservationEvent:
    """Durable, sequence-numbered observation emitted for an agent run.

    Signed provenance proves source identity and byte integrity; it does NOT
    prove an agent claim is true.
    """

    event_id: str
    source_id: str
    source_sequence: int
    collector_identity: ContentIdentity
    run_identity: ContentIdentity
    provenance_identity: ContentIdentity
    evidence_source: EvidenceSourceKind
    record_state: WorkRecordState
    visibility: EvidenceVisibility
    allowed_member_identities: tuple[ContentIdentity, ...]
    contains_full_transcript: bool
    summary: str
    artifact_refs: tuple[ExactArtifactRef, ...]
    assumptions: tuple[str, ...]
    observed_at_ms: int
    provenance_signature: str

    SCHEMA: ClassVar[str] = COLLABORATION_OBSERVATION_EVENT_SCHEMA

    def __post_init__(self) -> None:
        string_value(self.event_id, "RunObservationEvent.event_id", max_length=128)
        string_value(self.source_id, "RunObservationEvent.source_id", max_length=128)
        int_value(
            self.source_sequence,
            "RunObservationEvent.source_sequence",
            minimum=1,
            maximum=_MAX_TIMESTAMP_MS,
        )
        _require_identity(
            self.collector_identity, "RunObservationEvent.collector_identity"
        )
        _require_identity(self.run_identity, "RunObservationEvent.run_identity")
        _require_identity(
            self.provenance_identity, "RunObservationEvent.provenance_identity"
        )
        if not isinstance(self.evidence_source, EvidenceSourceKind):
            fail(
                "RunObservationEvent.evidence_source",
                "must be an EvidenceSourceKind",
            )
        if not isinstance(self.record_state, WorkRecordState):
            fail("RunObservationEvent.record_state", "must be a WorkRecordState")
        if not isinstance(self.visibility, EvidenceVisibility):
            fail("RunObservationEvent.visibility", "must be an EvidenceVisibility")
        _require_sorted_unique_identities(
            self.allowed_member_identities,
            "RunObservationEvent.allowed_member_identities",
        )
        if (
            self.visibility is EvidenceVisibility.WORKSPACE
            and self.allowed_member_identities
        ):
            fail(
                "RunObservationEvent.allowed_member_identities",
                "must be empty when visibility is workspace",
            )
        bool_value(
            self.contains_full_transcript,
            "RunObservationEvent.contains_full_transcript",
        )
        string_value(self.summary, "RunObservationEvent.summary", max_length=2048)
        if (
            not isinstance(self.artifact_refs, tuple)
            or len(self.artifact_refs) > _MAX_ITEMS
        ):
            fail(
                "RunObservationEvent.artifact_refs",
                f"must be a tuple of at most {_MAX_ITEMS} ExactArtifactRef items",
            )
        for index, ref in enumerate(self.artifact_refs):
            if not isinstance(ref, ExactArtifactRef):
                fail(
                    f"RunObservationEvent.artifact_refs[{index}]",
                    "must be an ExactArtifactRef",
                )
        _require_sorted_unique_strings(
            self.assumptions, "RunObservationEvent.assumptions", max_length=320
        )
        for index, assumption in enumerate(self.assumptions):
            if not _ASSUMPTION_RE.fullmatch(assumption):
                fail(
                    f"RunObservationEvent.assumptions[{index}]",
                    "must use canonical 'key=value' format",
                )
        int_value(
            self.observed_at_ms,
            "RunObservationEvent.observed_at_ms",
            minimum=0,
            maximum=_MAX_TIMESTAMP_MS,
        )
        _require_hex64(
            self.provenance_signature, "RunObservationEvent.provenance_signature"
        )

    def unsigned_payload(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "event_id": self.event_id,
            "source_id": self.source_id,
            "source_sequence": self.source_sequence,
            "collector_identity": self.collector_identity.uri,
            "run_identity": self.run_identity.uri,
            "provenance_identity": self.provenance_identity.uri,
            "evidence_source": self.evidence_source.value,
            "record_state": self.record_state.value,
            "visibility": self.visibility.value,
            "allowed_member_identities": [
                item.uri for item in self.allowed_member_identities
            ],
            "contains_full_transcript": self.contains_full_transcript,
            "summary": self.summary,
            "artifact_refs": [item.to_dict() for item in self.artifact_refs],
            "assumptions": list(self.assumptions),
            "observed_at_ms": self.observed_at_ms,
        }

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            **self.unsigned_payload(),
            "provenance_signature": self.provenance_signature,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "RunObservationEvent"
    ) -> RunObservationEvent:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "event_id",
                    "source_id",
                    "source_sequence",
                    "collector_identity",
                    "run_identity",
                    "provenance_identity",
                    "evidence_source",
                    "record_state",
                    "visibility",
                    "allowed_member_identities",
                    "contains_full_transcript",
                    "summary",
                    "artifact_refs",
                    "assumptions",
                    "observed_at_ms",
                    "provenance_signature",
                }
            ),
        )
        return cls(
            event_id=string_value(data["event_id"], f"{path}.event_id", max_length=128),
            source_id=string_value(
                data["source_id"], f"{path}.source_id", max_length=128
            ),
            source_sequence=int_value(
                data["source_sequence"],
                f"{path}.source_sequence",
                minimum=1,
                maximum=_MAX_TIMESTAMP_MS,
            ),
            collector_identity=_parse_identity(
                data["collector_identity"], f"{path}.collector_identity"
            ),
            run_identity=_parse_identity(data["run_identity"], f"{path}.run_identity"),
            provenance_identity=_parse_identity(
                data["provenance_identity"], f"{path}.provenance_identity"
            ),
            evidence_source=enum_value(
                EvidenceSourceKind,
                data["evidence_source"],
                f"{path}.evidence_source",
            ),
            record_state=enum_value(
                WorkRecordState, data["record_state"], f"{path}.record_state"
            ),
            visibility=enum_value(
                EvidenceVisibility, data["visibility"], f"{path}.visibility"
            ),
            allowed_member_identities=tuple(
                _parse_identity(item, f"{path}.allowed_member_identities[{i}]")
                for i, item in enumerate(
                    list_value(
                        data["allowed_member_identities"],
                        f"{path}.allowed_member_identities",
                    )
                )
            ),
            contains_full_transcript=bool_value(
                data["contains_full_transcript"], f"{path}.contains_full_transcript"
            ),
            summary=string_value(data["summary"], f"{path}.summary", max_length=2048),
            artifact_refs=tuple(
                ExactArtifactRef.from_dict(item, path=f"{path}.artifact_refs[{i}]")
                for i, item in enumerate(
                    list_value(data["artifact_refs"], f"{path}.artifact_refs")
                )
            ),
            assumptions=tuple(
                string_value(item, f"{path}.assumptions[{i}]", max_length=320)
                for i, item in enumerate(
                    list_value(data["assumptions"], f"{path}.assumptions")
                )
            ),
            observed_at_ms=int_value(
                data["observed_at_ms"],
                f"{path}.observed_at_ms",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            ),
            provenance_signature=_require_hex64(
                data["provenance_signature"], f"{path}.provenance_signature"
            ),
        )


@dataclass(frozen=True, slots=True)
class RequirementRevision:
    """One approved revision of shared goals, acceptance criteria, and constraints."""

    workspace_identity: ContentIdentity
    work_item_id: str
    revision_number: int
    prior_revision_identity: ContentIdentity | None
    state: WorkRecordState
    objective: str
    acceptance_criteria: tuple[str, ...]
    constraints: tuple[str, ...]
    dependencies: tuple[str, ...]
    assigned_run_identities: tuple[ContentIdentity, ...]
    decision_owner_member_identity: ContentIdentity
    authored_by_member_identity: ContentIdentity
    approved_by_member_identity: ContentIdentity
    evidence_identities: tuple[ContentIdentity, ...]
    approved_at_ms: int

    SCHEMA: ClassVar[str] = COLLABORATION_REQUIREMENT_REVISION_SCHEMA

    def __post_init__(self) -> None:
        _require_identity(
            self.workspace_identity, "RequirementRevision.workspace_identity"
        )
        string_value(
            self.work_item_id, "RequirementRevision.work_item_id", max_length=256
        )
        int_value(
            self.revision_number,
            "RequirementRevision.revision_number",
            minimum=1,
            maximum=10**9,
        )
        _optional_identity(
            self.prior_revision_identity,
            "RequirementRevision.prior_revision_identity",
        )
        if self.revision_number == 1 and self.prior_revision_identity is not None:
            fail(
                "RequirementRevision.prior_revision_identity",
                "revision 1 must not declare a prior_revision_identity",
            )
        if self.revision_number > 1 and self.prior_revision_identity is None:
            fail(
                "RequirementRevision.prior_revision_identity",
                "revisions after 1 must bind their prior_revision_identity",
            )
        if self.state is not WorkRecordState.ACCEPTED_DECISION:
            fail(
                "RequirementRevision.state",
                "approved requirement revision must have state accepted-decision",
            )
        string_value(self.objective, "RequirementRevision.objective", max_length=2048)
        _require_sorted_unique_strings(
            self.acceptance_criteria,
            "RequirementRevision.acceptance_criteria",
            max_length=512,
        )
        if not self.acceptance_criteria:
            fail(
                "RequirementRevision.acceptance_criteria",
                "must contain at least one acceptance criterion",
            )
        _require_sorted_unique_strings(
            self.constraints, "RequirementRevision.constraints", max_length=512
        )
        _require_sorted_unique_strings(
            self.dependencies, "RequirementRevision.dependencies", max_length=256
        )
        _require_sorted_unique_identities(
            self.assigned_run_identities,
            "RequirementRevision.assigned_run_identities",
        )
        for name in (
            "decision_owner_member_identity",
            "authored_by_member_identity",
            "approved_by_member_identity",
        ):
            _require_identity(getattr(self, name), f"RequirementRevision.{name}")
        _require_sorted_unique_identities(
            self.evidence_identities, "RequirementRevision.evidence_identities"
        )
        int_value(
            self.approved_at_ms,
            "RequirementRevision.approved_at_ms",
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
            "revision_number": self.revision_number,
            "prior_revision_identity": (
                None
                if self.prior_revision_identity is None
                else self.prior_revision_identity.uri
            ),
            "state": self.state.value,
            "objective": self.objective,
            "acceptance_criteria": list(self.acceptance_criteria),
            "constraints": list(self.constraints),
            "dependencies": list(self.dependencies),
            "assigned_run_identities": [
                item.uri for item in self.assigned_run_identities
            ],
            "decision_owner_member_identity": self.decision_owner_member_identity.uri,
            "authored_by_member_identity": self.authored_by_member_identity.uri,
            "approved_by_member_identity": self.approved_by_member_identity.uri,
            "evidence_identities": [item.uri for item in self.evidence_identities],
            "approved_at_ms": self.approved_at_ms,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "RequirementRevision"
    ) -> RequirementRevision:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "workspace_identity",
                    "work_item_id",
                    "revision_number",
                    "prior_revision_identity",
                    "state",
                    "objective",
                    "acceptance_criteria",
                    "constraints",
                    "dependencies",
                    "assigned_run_identities",
                    "decision_owner_member_identity",
                    "authored_by_member_identity",
                    "approved_by_member_identity",
                    "evidence_identities",
                    "approved_at_ms",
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
            revision_number=int_value(
                data["revision_number"],
                f"{path}.revision_number",
                minimum=1,
                maximum=10**9,
            ),
            prior_revision_identity=_parse_optional_identity(
                data["prior_revision_identity"], f"{path}.prior_revision_identity"
            ),
            state=enum_value(WorkRecordState, data["state"], f"{path}.state"),
            objective=string_value(
                data["objective"], f"{path}.objective", max_length=2048
            ),
            acceptance_criteria=tuple(
                string_value(item, f"{path}.acceptance_criteria[{i}]", max_length=512)
                for i, item in enumerate(
                    list_value(
                        data["acceptance_criteria"], f"{path}.acceptance_criteria"
                    )
                )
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
            assigned_run_identities=tuple(
                _parse_identity(item, f"{path}.assigned_run_identities[{i}]")
                for i, item in enumerate(
                    list_value(
                        data["assigned_run_identities"],
                        f"{path}.assigned_run_identities",
                    )
                )
            ),
            decision_owner_member_identity=_parse_identity(
                data["decision_owner_member_identity"],
                f"{path}.decision_owner_member_identity",
            ),
            authored_by_member_identity=_parse_identity(
                data["authored_by_member_identity"],
                f"{path}.authored_by_member_identity",
            ),
            approved_by_member_identity=_parse_identity(
                data["approved_by_member_identity"],
                f"{path}.approved_by_member_identity",
            ),
            evidence_identities=tuple(
                _parse_identity(item, f"{path}.evidence_identities[{i}]")
                for i, item in enumerate(
                    list_value(
                        data["evidence_identities"], f"{path}.evidence_identities"
                    )
                )
            ),
            approved_at_ms=int_value(
                data["approved_at_ms"],
                f"{path}.approved_at_ms",
                minimum=0,
                maximum=_MAX_TIMESTAMP_MS,
            ),
        )
