"""Pure value, plan, and result models for the Standard project lifecycle.

This leaf module owns the immutable dataclasses shared across
``standard_project_lifecycle``, ``release_artifacts``, and
``standard_execution_inputs`` so those application modules remain acyclic.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from literate_ai.application.artifact_graph import validate_composite_build_request
from literate_ai.contracts.executable_components import (
    ArtifactExport,
    ArtifactMaterializationPlan,
    CandidateAttemptChain,
    ComponentBuildManifest,
    ComponentContextBenchmarkRecord,
    CompositeBuildRequest,
    ForwardGenerationContextCacheReport,
    NativeRootAcceptanceRepairHistory,
    NativeRootAcceptanceRepairOutcome,
    SourceGenerationDisposition,
    SourceGenerationNodeResult,
    SourceGenerationResumeCandidate,
    SourceGenerationRunOutput,
    SourceGenerationScheduleResult,
)
from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from literate_ai.contracts.standard_lifecycle import (
    StandardBuildAuthorizationDocument,
    StandardComponentBuildIntentDocument,
    StandardComponentBuildPlanDocument,
    StandardSourceCacheMembershipDocument,
)
from literate_ai.contracts.standard_lifecycle_membership import (
    StandardAggregateReceipt,
    StandardNodeCacheOutcome,
    StandardNodeFailureEvidence,
    StandardProjectLifecycleMembership,
)
from literate_ai.contracts.standard_post_source_evidence import (
    StandardBuildEvidence,
    StandardComponentAcceptanceEvidence,
    StandardExecutionEvidence,
    StandardGeneratedTestExecutionEvidence,
)
from literate_ai.contracts.standard_root_integration import (
    StandardRootIntegrationEvidence,
)
from literate_ai.security import BuildAuthorization, BuildRequest


class StandardProjectLifecycleError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _uri(value: ContentIdentity | None) -> str | None:
    return None if value is None else value.uri


def _require_identity(value: object, label: str) -> ContentIdentity:
    if not isinstance(value, ContentIdentity):
        raise StandardProjectLifecycleError(
            "standard_lifecycle.evidence_identity_invalid",
            f"{label} port must return a ContentIdentity",
        )
    return value


@dataclass(frozen=True, slots=True)
class StandardComponentBuildPlan:
    component_revision: ContentIdentity
    manifest: ComponentBuildManifest
    materialization: ArtifactMaterializationPlan
    request: CompositeBuildRequest
    provider_artifact_identities: tuple[ContentIdentity, ...] = ()
    package_artifact_identities: tuple[ContentIdentity, ...] = ()

    def __post_init__(self) -> None:
        if (
            self.manifest.component_revision != self.component_revision
            or self.request.component_revision != self.component_revision
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.build_plan_component_mismatch",
                "typed build plan names different Components",
            )
        validate_composite_build_request(
            self.request,
            self.manifest,
            self.materialization,
            build_system_resolver_identity=(
                self.request.build_system_resolver_identity
            ),
            language_compiler_identity=self.request.language_compiler_identity,
            language_runtime_identity=self.request.language_runtime_identity,
        )
        uris = tuple(item.uri for item in self.provider_artifact_identities)
        if uris != tuple(sorted(set(uris))):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.provider_artifacts_noncanonical",
                "provider artifact identities must be unique and canonical",
            )
        package_uris = tuple(item.uri for item in self.package_artifact_identities)
        if package_uris != tuple(sorted(set(package_uris))):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.package_artifacts_noncanonical",
                "package artifact identities must be unique and canonical",
            )

    @property
    def identity(self) -> ContentIdentity:
        return self.to_document().identity

    def to_document(self) -> StandardComponentBuildPlanDocument:
        return StandardComponentBuildPlanDocument(
            self.component_revision,
            self.manifest,
            self.materialization,
            self.request,
            self.provider_artifact_identities,
            self.package_artifact_identities,
        )

    def to_dict(self) -> dict[str, object]:
        return self.to_document().to_dict()

    @classmethod
    def from_dict(cls, value: object) -> StandardComponentBuildPlan:
        document = StandardComponentBuildPlanDocument.from_dict(value)
        return cls(
            document.component_revision,
            document.manifest,
            document.materialization,
            document.request,
            document.provider_artifact_identities,
            document.package_artifact_identities,
        )


@dataclass(frozen=True, slots=True)
class StandardComponentBuildIntent:
    """Authorization-free build request derived from actual generated source."""

    component_revision: ContentIdentity
    source_tree_identity: ContentIdentity
    source_bundle_identity: ContentIdentity
    build_request: BuildRequest
    provider_artifact_identities: tuple[ContentIdentity, ...] = ()
    package_artifact_identities: tuple[ContentIdentity, ...] = ()
    native_sdk_input_identities: tuple[ContentIdentity, ...] = ()

    def __post_init__(self) -> None:
        for value, label in (
            (self.component_revision, "Component revision"),
            (self.source_tree_identity, "source tree"),
            (self.source_bundle_identity, "source bundle"),
        ):
            _require_identity(value, label)
        if not isinstance(self.build_request, BuildRequest):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.build_request_invalid",
                "build intent requires a typed post-source BuildRequest",
            )
        if (
            self.build_request.effective_revision_digest != self.component_revision.uri
            or self.build_request.source_bundle_digest
            != self.source_bundle_identity.uri
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.build_request_source_mismatch",
                "build request must bind the intent's exact Component and "
                "source bundle",
            )
        for item in self.provider_artifact_identities:
            _require_identity(item, "provider artifact")
        uris = tuple(item.uri for item in self.provider_artifact_identities)
        if uris != tuple(sorted(set(uris))):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.provider_artifacts_noncanonical",
                "provider artifact identities must be unique and canonical",
            )
        for item in self.package_artifact_identities:
            _require_identity(item, "package artifact")
        package_uris = tuple(item.uri for item in self.package_artifact_identities)
        if package_uris != tuple(sorted(set(package_uris))):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.package_artifacts_noncanonical",
                "package artifact identities must be unique and canonical",
            )

        for item in self.native_sdk_input_identities:
            _require_identity(item, "native SDK input")
        sdk_uris = tuple(item.uri for item in self.native_sdk_input_identities)
        if not isinstance(self.native_sdk_input_identities, tuple) or (
            sdk_uris != tuple(sorted(set(sdk_uris)))
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.native_sdk_inputs_noncanonical",
                "native SDK input identities must be a unique canonical tuple",
            )

    @property
    def identity(self) -> ContentIdentity:
        return self.to_document().identity

    def to_document(self) -> StandardComponentBuildIntentDocument:
        return StandardComponentBuildIntentDocument(
            self.component_revision,
            self.source_tree_identity,
            self.source_bundle_identity,
            self.build_request,
            self.provider_artifact_identities,
            self.package_artifact_identities,
            self.native_sdk_input_identities,
        )

    @property
    def build_request_identity(self) -> ContentIdentity:
        return self.to_document().build_request_identity

    def to_dict(self) -> dict[str, object]:
        return self.to_document().to_dict()

    @classmethod
    def from_dict(cls, value: object) -> StandardComponentBuildIntent:
        document = StandardComponentBuildIntentDocument.from_dict(value)
        return cls(
            document.component_revision,
            document.source_tree_identity,
            document.source_bundle_identity,
            document.build_request,
            document.provider_artifact_identities,
            document.package_artifact_identities,
            document.native_sdk_input_identities,
        )


@dataclass(frozen=True, slots=True)
class StandardBuildAuthorization:
    """Exact grant returned after source indexing validates one build intent."""

    build_intent_identity: ContentIdentity
    build_request_identity: ContentIdentity
    index_identity: ContentIdentity
    grant: BuildAuthorization

    def __post_init__(self) -> None:
        for value, label in (
            (self.build_intent_identity, "build intent"),
            (self.build_request_identity, "build request"),
            (self.index_identity, "source index"),
        ):
            _require_identity(value, label)
        if not isinstance(self.grant, BuildAuthorization):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.authorization_grant_invalid",
                "authorization boundary requires a typed BuildAuthorization grant",
            )

    @property
    def authorization_identity(self) -> ContentIdentity:
        return self.to_document().authorization_identity

    @property
    def identity(self) -> ContentIdentity:
        return self.to_document().identity

    def to_document(self) -> StandardBuildAuthorizationDocument:
        return StandardBuildAuthorizationDocument(
            self.build_intent_identity,
            self.build_request_identity,
            self.index_identity,
            self.grant,
        )

    def to_dict(self) -> dict[str, object]:
        return self.to_document().to_dict()

    @classmethod
    def from_dict(cls, value: object) -> StandardBuildAuthorization:
        document = StandardBuildAuthorizationDocument.from_dict(value)
        return cls(
            document.build_intent_identity,
            document.build_request_identity,
            document.index_identity,
            document.grant,
        )


@dataclass(frozen=True, slots=True)
class StandardSourceCacheMembership:
    """Previously accepted source that remains untrusted for the current lifecycle."""

    component_revision: ContentIdentity
    generation_key_identity: ContentIdentity
    generation: SourceGenerationResumeCandidate
    acceptance_identity: ContentIdentity

    @property
    def identity(self) -> ContentIdentity:
        return self.to_document().identity

    def to_document(self) -> StandardSourceCacheMembershipDocument:
        return StandardSourceCacheMembershipDocument(
            self.component_revision,
            self.generation_key_identity,
            self.generation,
            self.acceptance_identity,
        )

    def to_dict(self) -> dict[str, object]:
        return self.to_document().to_dict()

    @classmethod
    def from_dict(cls, value: object) -> StandardSourceCacheMembership:
        document = StandardSourceCacheMembershipDocument.from_dict(value)
        return cls(
            document.component_revision,
            document.generation_key_identity,
            document.generation,
            document.acceptance_identity,
        )


@dataclass(frozen=True, slots=True)
class StandardProjectBuildPlan:
    execution_plan_identity: ContentIdentity
    components: tuple[StandardComponentBuildPlan, ...]

    def __post_init__(self) -> None:
        _require_identity(self.execution_plan_identity, "project execution plan")
        if any(
            not isinstance(item, StandardComponentBuildPlan) for item in self.components
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.project_plan_invalid",
                "project build plan components must be typed",
            )
        uris = tuple(item.component_revision.uri for item in self.components)
        if not uris or uris != tuple(sorted(set(uris))):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.project_plan_noncanonical",
                "project build plan must use unique canonical Component order",
            )

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.identity_document())

    def identity_document(self) -> dict[str, object]:
        """Return the existing project-plan identity payload."""

        return {
            "schema": "literate-ai/standard-project-build-plan@1",
            "execution_plan_identity": self.execution_plan_identity.uri,
            "components": [item.identity.uri for item in self.components],
        }


@dataclass(frozen=True, slots=True)
class StandardNodeAcceptedCandidate:
    generation: SourceGenerationResumeCandidate
    build_plan_identity: ContentIdentity
    exports: tuple[ArtifactExport, ...]
    index_identity: ContentIdentity
    authorization_identity: ContentIdentity
    build_identity: ContentIdentity
    test_identity: ContentIdentity
    execution_identity: ContentIdentity
    acceptance_identity: ContentIdentity
    source_cache_membership: StandardSourceCacheMembership

    def __post_init__(self) -> None:
        if not isinstance(self.source_cache_membership, StandardSourceCacheMembership):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.cache_membership_invalid",
                "accepted node requires typed source-cache membership",
            )
        membership = self.source_cache_membership
        if (
            membership.generation != self.generation
            or membership.acceptance_identity != self.acceptance_identity
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.cache_membership_mismatch",
                "accepted node and source-cache membership must bind the same "
                "source and acceptance",
            )

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(
            {
                "schema": "literate-ai/standard-node-accepted-candidate@2",
                "generation": self.generation.to_dict(),
                "build_plan_identity": self.build_plan_identity.uri,
                "exports": [item.to_dict() for item in self.exports],
                "index_identity": self.index_identity.uri,
                "authorization_identity": self.authorization_identity.uri,
                "build_identity": self.build_identity.uri,
                "test_identity": self.test_identity.uri,
                "execution_identity": self.execution_identity.uri,
                "acceptance_identity": self.acceptance_identity.uri,
                "source_cache_membership_identity": (
                    self.source_cache_membership.identity.uri
                ),
            }
        )


@dataclass(frozen=True, slots=True)
class StandardAcceptedSourcePublication:
    """Complete accepted-node custody offered to a durable source cache."""

    component_revision: ContentIdentity
    build_plan_identity: ContentIdentity
    source_output: SourceGenerationRunOutput
    exports: tuple[ArtifactExport, ...]
    index_identity: ContentIdentity
    authorization_identity: ContentIdentity
    membership: StandardSourceCacheMembership
    build_evidence: StandardBuildEvidence
    generated_test_evidence: StandardGeneratedTestExecutionEvidence
    execution_evidence: StandardExecutionEvidence
    acceptance_evidence: StandardComponentAcceptanceEvidence

    def __post_init__(self) -> None:
        for name in (
            "component_revision",
            "build_plan_identity",
            "index_identity",
            "authorization_identity",
        ):
            if not isinstance(getattr(self, name), ContentIdentity):
                raise TypeError(f"{name} must be a ContentIdentity")
        if not isinstance(self.source_output, SourceGenerationRunOutput):
            raise TypeError("source_output must be a SourceGenerationRunOutput")
        if any(not isinstance(item, ArtifactExport) for item in self.exports):
            raise TypeError("exports must contain only ArtifactExport values")
        for name, expected_type in (
            ("membership", StandardSourceCacheMembership),
            ("build_evidence", StandardBuildEvidence),
            ("generated_test_evidence", StandardGeneratedTestExecutionEvidence),
            ("execution_evidence", StandardExecutionEvidence),
            ("acceptance_evidence", StandardComponentAcceptanceEvidence),
        ):
            if not isinstance(getattr(self, name), expected_type):
                raise TypeError(f"{name} must be {expected_type.__name__}")
        if (
            self.membership.component_revision != self.component_revision
            or self.membership.generation.output != self.source_output
            or self.membership.acceptance_identity != self.acceptance_evidence.identity
            or self.acceptance_evidence.component_revision != self.component_revision
            or self.acceptance_evidence.source_generation_identity
            != self.source_output.identity
            or self.build_evidence.component_revision != self.component_revision
            or self.build_evidence.build_plan_identity != self.build_plan_identity
            or self.acceptance_evidence.build != self.build_evidence
            or self.acceptance_evidence.generated_tests != self.generated_test_evidence
            or self.acceptance_evidence.execution != self.execution_evidence
            or self.build_evidence.exports != self.exports
            or self.generated_test_evidence.build_evidence_identity
            != self.build_evidence.identity
            or self.execution_evidence.build_evidence_identity
            != self.build_evidence.identity
            or any(
                item.authorization_identity != self.authorization_identity
                for item in self.exports
            )
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.cache_publication_custody_mismatch",
                "durable cache publication must bind one complete accepted node",
            )

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(
            {
                "schema": "literate-ai/standard-accepted-source-publication@1",
                "component_revision": self.component_revision.uri,
                "build_plan_identity": self.build_plan_identity.uri,
                "source_output_identity": self.source_output.identity.uri,
                "exports": [item.identity.uri for item in self.exports],
                "index_identity": self.index_identity.uri,
                "authorization_identity": self.authorization_identity.uri,
                "membership_identity": self.membership.identity.uri,
                "build_evidence_identity": self.build_evidence.identity.uri,
                "generated_test_evidence_identity": (
                    self.generated_test_evidence.identity.uri
                ),
                "execution_evidence_identity": self.execution_evidence.identity.uri,
                "acceptance_evidence_identity": self.acceptance_evidence.identity.uri,
            }
        )


@dataclass(frozen=True, slots=True)
class StandardBuildOutput:
    exports: tuple[ArtifactExport, ...]
    build_identity: ContentIdentity
    evidence: StandardBuildEvidence | None = None

    def __post_init__(self) -> None:
        if any(not isinstance(item, ArtifactExport) for item in self.exports):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.build_output_invalid",
                "build exports must be ArtifactExport values",
            )
        _require_identity(self.build_identity, "build")
        if self.evidence is not None and (
            not isinstance(self.evidence, StandardBuildEvidence)
            or self.evidence.identity != self.build_identity
            or self.evidence.exports != self.exports
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.build_evidence_mismatch",
                "typed build evidence must bind the exact build identity and exports",
            )


@dataclass(frozen=True, slots=True)
class StandardNodeLifecycleResult:
    component_revision: ContentIdentity
    source_generation: SourceGenerationNodeResult
    source_output: SourceGenerationRunOutput | None
    build_plan_identity: ContentIdentity | None
    exports: tuple[ArtifactExport, ...]
    index_identity: ContentIdentity | None
    authorization_identity: ContentIdentity | None
    build_identity: ContentIdentity | None
    test_identity: ContentIdentity | None
    execution_identity: ContentIdentity | None
    acceptance_identity: ContentIdentity | None
    failure_code: str | None = None
    source_cache_membership: StandardSourceCacheMembership | None = None
    source_cache_publication_identity: ContentIdentity | None = None
    failure_evidence: StandardNodeFailureEvidence | None = None
    build_evidence: StandardBuildEvidence | None = None
    generated_test_evidence: StandardGeneratedTestExecutionEvidence | None = None
    execution_evidence: StandardExecutionEvidence | None = None
    acceptance_evidence: StandardComponentAcceptanceEvidence | None = None
    source_admission_identity: ContentIdentity | None = None

    def __post_init__(self) -> None:
        typed_evidence = (
            (self.build_evidence, self.build_identity),
            (self.generated_test_evidence, self.test_identity),
            (self.execution_evidence, self.execution_identity),
            (self.acceptance_evidence, self.acceptance_identity),
        )
        if any(
            evidence is not None
            and (
                getattr(evidence, "identity", None) != identity
                or getattr(evidence, "component_revision", None)
                != self.component_revision
            )
            for evidence, identity in typed_evidence
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.post_source_evidence_mismatch",
                "typed post-source evidence must bind its node identity and Component",
            )
        if (self.failure_code is None) != (self.failure_evidence is None):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.failure_evidence_incomplete",
                "failure code and typed failure evidence must exist together",
            )
        if self.failure_evidence is not None and (
            not isinstance(self.failure_evidence, StandardNodeFailureEvidence)
            or self.failure_evidence.component_revision != self.component_revision
            or self.failure_evidence.code != self.failure_code
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.failure_evidence_mismatch",
                "failure evidence must bind the Component and stable failure code",
            )
        if not isinstance(self.source_generation, SourceGenerationNodeResult):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.source_result_invalid",
                "node lifecycle result requires typed source-generation evidence",
            )
        if self.source_generation.component_revision != self.component_revision:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.source_result_component_mismatch",
                "source-generation evidence names another Component",
            )
        source_succeeded = self.source_generation.disposition in {
            SourceGenerationDisposition.GENERATED,
            SourceGenerationDisposition.RETAINED,
            SourceGenerationDisposition.REUSED,
        }
        if not source_succeeded and self.failure_evidence is None:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.failure_evidence_missing",
                "failed or cancelled source evidence requires typed failure evidence",
            )
        if self.failure_evidence is not None and any(
            value is not None
            for value in (
                self.acceptance_identity,
                self.source_cache_membership,
                self.source_cache_publication_identity,
            )
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.failed_node_claims_acceptance",
                "failed nodes cannot claim acceptance or cache publication",
            )
        if source_succeeded:
            if not isinstance(self.source_output, SourceGenerationRunOutput):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.source_output_missing",
                    "successful source evidence requires its complete output",
                )
            if (
                self.source_generation.candidate_identity
                != self.source_output.candidate_identity
                or self.source_generation.provenance_identity
                != self.source_output.provenance_identity
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.source_output_mismatch",
                    "source result does not bind its complete output",
                )
        elif self.source_output is not None:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.failed_source_has_output",
                "failed or cancelled source evidence cannot expose an output",
            )
        if self.source_cache_membership is not None:
            if not isinstance(
                self.source_cache_membership, StandardSourceCacheMembership
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.cache_membership_invalid",
                    "node result cache membership must be typed",
                )
            if (
                self.source_output is None
                or self.source_cache_membership.generation.output != self.source_output
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.cache_membership_mismatch",
                    "node result cache membership must bind its exact source",
                )
        if (self.acceptance_identity is not None) != (
            self.source_cache_membership is not None
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.cache_membership_missing",
                "accepted nodes require exact source-cache membership and rejected "
                "nodes cannot claim it",
            )
        if self.source_cache_publication_identity is not None and (
            self.source_cache_membership is None
            or self.source_cache_publication_identity
            != self.source_cache_membership.identity
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.cache_publication_mismatch",
                "cache publication must identify the exact accepted membership",
            )
        if self.source_admission_identity is not None:
            _require_identity(self.source_admission_identity, "source admission")

    @property
    def disposition(self) -> SourceGenerationDisposition:
        return self.source_generation.disposition

    @property
    def source_candidate_identity(self) -> ContentIdentity | None:
        return self.source_generation.candidate_identity

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.identity_document())

    def identity_document(self) -> dict[str, object]:
        """Return the existing identity payload for evidence retention."""

        return {
            "schema": "literate-ai/standard-node-lifecycle-result@4",
            "component_revision": self.component_revision.uri,
            "source_generation": self.source_generation.to_dict(),
            "source_output": (
                None if self.source_output is None else self.source_output.to_dict()
            ),
            "build_plan_identity": _uri(self.build_plan_identity),
            "exports": [item.to_dict() for item in self.exports],
            "index_identity": _uri(self.index_identity),
            "authorization_identity": _uri(self.authorization_identity),
            "build_identity": _uri(self.build_identity),
            "test_identity": _uri(self.test_identity),
            "execution_identity": _uri(self.execution_identity),
            "acceptance_identity": _uri(self.acceptance_identity),
            "build_evidence": (
                None if self.build_evidence is None else self.build_evidence.to_dict()
            ),
            "generated_test_evidence": (
                None
                if self.generated_test_evidence is None
                else self.generated_test_evidence.to_dict()
            ),
            "execution_evidence": (
                None
                if self.execution_evidence is None
                else self.execution_evidence.to_dict()
            ),
            "acceptance_evidence": (
                None
                if self.acceptance_evidence is None
                else self.acceptance_evidence.to_dict()
            ),
            "failure_code": self.failure_code,
            "failure_evidence": (
                None
                if self.failure_evidence is None
                else self.failure_evidence.to_dict()
            ),
            "source_cache_membership_identity": (
                None
                if self.source_cache_membership is None
                else self.source_cache_membership.identity.uri
            ),
            "source_cache_publication_identity": _uri(
                self.source_cache_publication_identity
            ),
            "source_admission_identity": _uri(self.source_admission_identity),
        }


@dataclass(frozen=True, slots=True)
class StandardProjectLifecycleResult:
    execution_plan_identity: ContentIdentity
    validation_identity: ContentIdentity
    project_build_plan_identity: ContentIdentity | None
    generation_schedule: SourceGenerationScheduleResult
    node_results: tuple[StandardNodeLifecycleResult, ...]
    lifecycle_membership: StandardProjectLifecycleMembership
    admission_identity: ContentIdentity | None
    aggregate_receipt: StandardAggregateReceipt | None
    receipt_identity: ContentIdentity | None
    project_build_plan: StandardProjectBuildPlan | None = field(
        default=None, repr=False, compare=False
    )
    root_integration_evidence_identity: ContentIdentity | None = None
    context_prompt_journal_identities: tuple[ContentIdentity, ...] = ()
    context_benchmark_records: tuple[ComponentContextBenchmarkRecord, ...] = ()
    context_cache_report: ForwardGenerationContextCacheReport | None = None
    candidate_attempt_chains: tuple[CandidateAttemptChain, ...] = ()
    root_integration: StandardRootIntegrationEvidence | None = field(
        default=None, repr=False, compare=False
    )
    root_acceptance_repair_history: NativeRootAcceptanceRepairHistory | None = None

    def __post_init__(self) -> None:
        if (self.root_integration is None) != (
            self.root_integration_evidence_identity is None
        ) or (
            self.root_integration is not None
            and self.root_integration.identity
            != self.root_integration_evidence_identity
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.root_integration_mismatch",
                "retained root integration must match its exact evidence identity",
            )
        chain_components = tuple(
            item.component_revision.uri for item in self.candidate_attempt_chains
        )
        if any(
            not isinstance(item, CandidateAttemptChain)
            for item in self.candidate_attempt_chains
        ) or chain_components != tuple(sorted(set(chain_components))):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.repair_chain_invalid",
                "candidate attempt chains must be typed, unique, and canonical",
            )
        results_by_component = {
            item.component_revision.uri: item for item in self.node_results
        }
        chains_by_component = {
            item.component_revision.uri: item for item in self.candidate_attempt_chains
        }
        for chain in self.candidate_attempt_chains:
            result = results_by_component.get(chain.component_revision.uri)
            if (
                result is None
                or chain.attempts[-1].lifecycle_result_identity != result.identity
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.repair_chain_mismatch",
                    "attempt chain must end at the exact retained lifecycle result",
                )
        if self.root_acceptance_repair_history is not None:
            history = self.root_acceptance_repair_history
            if not isinstance(history, NativeRootAcceptanceRepairHistory):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.root_repair_history_invalid",
                    "root acceptance repair history must be typed",
                )
            root_chain = chains_by_component.get(history.component_revision.uri)
            if (
                root_chain is None
                or history.final_candidate_attempt_identity
                != root_chain.attempts[-1].identity
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.root_repair_history_mismatch",
                    "root acceptance repair history must bind the final root "
                    "candidate attempt",
                )
            if history.outcome is NativeRootAcceptanceRepairOutcome.ACCEPTED:
                if (
                    self.root_integration_evidence_identity
                    != history.final_root_integration_identity
                ):
                    raise StandardProjectLifecycleError(
                        "standard_lifecycle.root_repair_history_mismatch",
                        "accepted root repair history must bind exact final root "
                        "integration",
                    )
            else:
                if (
                    self.admission_identity is not None
                    or self.receipt_identity is not None
                    or self.aggregate_receipt is not None
                    or self.root_integration_evidence_identity is not None
                ):
                    raise StandardProjectLifecycleError(
                        "standard_lifecycle.root_repair_history_mismatch",
                        "failed root acceptance repair cannot claim admission, "
                        "receipt, or final root integration",
                    )
        context_lengths = {
            len(self.context_prompt_journal_identities),
            len(self.context_benchmark_records),
            (
                0
                if self.context_cache_report is None
                else len(self.context_cache_report.entries)
            ),
        }
        if context_lengths != {0} and context_lengths != {len(self.node_results)}:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.context_evidence_incomplete",
                "context journals, benchmarks, and cache entries must cover every node",
            )
        if self.context_cache_report is not None:
            for result, journal_identity, benchmark, cache_entry in zip(
                self.node_results,
                self.context_prompt_journal_identities,
                self.context_benchmark_records,
                self.context_cache_report.entries,
                strict=True,
            ):
                source = result.source_generation
                if (
                    benchmark.component_revision != result.component_revision
                    or benchmark.node_result_identity != source.identity
                    or benchmark.prompt_journal_identity != journal_identity
                    or benchmark.context_manifest_identity
                    != source.context_manifest_identity
                    or benchmark.complexity_budget_identity
                    != source.complexity_budget_identity
                    or benchmark.complexity_decision_identity
                    != source.complexity_decision_identity
                    or cache_entry.component_revision != result.component_revision
                    or cache_entry.prompt_journal_identity != journal_identity
                    or cache_entry.context_manifest_identity
                    != source.context_manifest_identity
                    or cache_entry.complexity_budget_identity
                    != source.complexity_budget_identity
                    or cache_entry.complexity_decision_identity
                    != source.complexity_decision_identity
                ):
                    raise StandardProjectLifecycleError(
                        "standard_lifecycle.context_evidence_mismatch",
                        "context evidence differs from its exact source-generation "
                        "node",
                    )
        if self.project_build_plan is not None and (
            not isinstance(self.project_build_plan, StandardProjectBuildPlan)
            or self.project_build_plan.identity != self.project_build_plan_identity
            or self.project_build_plan.execution_plan_identity
            != self.execution_plan_identity
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.project_plan_mismatch",
                "retained project build plan must match its exact recorded identity",
            )
        if self.project_build_plan is not None:
            planned = {
                item.component_revision: item.identity
                for item in self.project_build_plan.components
            }
            recorded = {
                item.component_revision: item.build_plan_identity
                for item in self.node_results
                if item.build_plan_identity is not None
            }
            if planned != recorded:
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.project_plan_membership_mismatch",
                    "retained project build plans must match every recorded node plan",
                )
        if not isinstance(
            self.lifecycle_membership, StandardProjectLifecycleMembership
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.membership_invalid",
                "project result requires typed lifecycle membership",
            )
        if (
            self.lifecycle_membership.execution_plan_identity
            != self.execution_plan_identity
            or self.lifecycle_membership.lifecycle_result_identities
            != tuple(item.identity for item in self.node_results)
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.membership_mismatch",
                "project membership must bind every exact lifecycle result",
            )
        for decision, result in zip(
            self.lifecycle_membership.cache_decisions,
            self.node_results,
            strict=True,
        ):
            accepted_identity = (
                None
                if result.source_cache_membership is None
                else result.source_cache_membership.identity
            )
            if (
                decision.accepted_membership_identity != accepted_identity
                or decision.publication_identity
                != result.source_cache_publication_identity
                or decision.failure_identity
                != (
                    None
                    if result.failure_evidence is None
                    else result.failure_evidence.identity
                )
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.membership_evidence_mismatch",
                    "cache decision differs from its exact lifecycle result evidence",
                )
        complete_receipt = (
            self.admission_identity is not None
            and self.aggregate_receipt is not None
            and self.receipt_identity is not None
        )
        if complete_receipt:
            assert self.admission_identity is not None
            assert self.aggregate_receipt is not None
            assert self.receipt_identity is not None
            if self.context_cache_report is None:
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.context_evidence_required",
                    "a successful aggregate receipt requires complete context evidence",
                )
            if any(
                decision.accepted_membership_identity is not None
                and decision.outcome is not StandardNodeCacheOutcome.HIT
                and decision.publication_identity
                != decision.accepted_membership_identity
                for decision in self.lifecycle_membership.cache_decisions
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.cache_publication_incomplete",
                    "a successful aggregate receipt requires every accepted cache "
                    "miss to be published",
                )
            if (
                self.aggregate_receipt.execution_plan_identity
                != self.execution_plan_identity
                or self.aggregate_receipt.lifecycle_membership_identity
                != self.lifecycle_membership.identity
                or self.aggregate_receipt.lifecycle_result_identities
                != tuple(item.identity for item in self.node_results)
                or self.aggregate_receipt.admission_identity != self.admission_identity
                or self.aggregate_receipt.root_integration_evidence_identity
                != self.root_integration_evidence_identity
                or self.aggregate_receipt.context_prompt_journal_identities
                != self.context_prompt_journal_identities
                or self.aggregate_receipt.context_benchmark_record_identities
                != tuple(item.identity for item in self.context_benchmark_records)
                or self.aggregate_receipt.context_cache_report_identity
                != self.context_cache_report.identity
                or self.receipt_identity != self.aggregate_receipt.identity
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.receipt_membership_mismatch",
                    "aggregate receipt must bind the exact project membership",
                )
        elif any(
            item is not None
            for item in (
                self.admission_identity,
                self.aggregate_receipt,
                self.receipt_identity,
                self.root_integration_evidence_identity,
            )
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.receipt_state_invalid",
                "admission, aggregate receipt, and receipt identity must exist "
                "together",
            )

    @property
    def successful(self) -> bool:
        return self.admission_identity is not None and self.receipt_identity is not None

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.identity_document())

    def identity_document(self) -> dict[str, object]:
        """Return the existing identity payload for evidence retention."""

        return {
            "schema": "literate-ai/standard-project-lifecycle-result@4",
            "execution_plan_identity": self.execution_plan_identity.uri,
            "validation_identity": self.validation_identity.uri,
            "project_build_plan_identity": _uri(self.project_build_plan_identity),
            "generation_schedule_identity": self.generation_schedule.identity.uri,
            "node_results": [item.identity.uri for item in self.node_results],
            "lifecycle_membership_identity": self.lifecycle_membership.identity.uri,
            "admission_identity": _uri(self.admission_identity),
            "aggregate_receipt_identity": (
                None
                if self.aggregate_receipt is None
                else self.aggregate_receipt.identity.uri
            ),
            "receipt_identity": _uri(self.receipt_identity),
            "root_integration_evidence_identity": _uri(
                self.root_integration_evidence_identity
            ),
            "context_prompt_journal_identities": [
                item.uri for item in self.context_prompt_journal_identities
            ],
            "context_benchmark_record_identities": [
                item.identity.uri for item in self.context_benchmark_records
            ],
            "context_cache_report_identity": (
                None
                if self.context_cache_report is None
                else self.context_cache_report.identity.uri
            ),
            "candidate_attempt_chain_identities": [
                item.identity.uri for item in self.candidate_attempt_chains
            ],
            **(
                {
                    "root_acceptance_repair_history_identity": (
                        self.root_acceptance_repair_history.identity.uri
                    )
                }
                if self.root_acceptance_repair_history is not None
                else {}
            ),
        }


__all__ = [
    "StandardAcceptedSourcePublication",
    "StandardBuildAuthorization",
    "StandardBuildOutput",
    "StandardComponentBuildIntent",
    "StandardComponentBuildPlan",
    "StandardNodeAcceptedCandidate",
    "StandardNodeLifecycleResult",
    "StandardProjectBuildPlan",
    "StandardProjectLifecycleError",
    "StandardProjectLifecycleResult",
    "StandardSourceCacheMembership",
]
