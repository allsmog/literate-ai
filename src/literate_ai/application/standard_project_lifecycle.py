"""Reusable standard lifecycle over exact per-Component plans and artifact contracts."""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Callable, Generator, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial

from literate_ai.application.action_dag_planning import plan_lifecycle_action_dag
from literate_ai.application.action_dag_scheduler import LifecycleActionKind
from literate_ai.application.artifact_graph import (
    ArtifactAssemblyError,
    realize_manifest,
)
from literate_ai.application.component_generation_preparation import (
    PreparedComponentGenerationNode,
)
from literate_ai.application.component_workers import (
    ComponentNodeCancellation,
    ComponentNodeDispatcher,
    ComponentNodeDispatchRequest,
    ComponentNodeRecoveryCandidate,
    ComponentWorkerError,
    component_artifact_handoff,
    recover_component_node_result,
    validate_component_node_outcome,
    validate_component_worker_routing,
)
from literate_ai.application.root_acceptance_repair import (
    is_authentic_live_rejection,
)
from literate_ai.application.source_generation_scheduling import (
    ComponentSourceGenerationExecution,
    ComponentSourceGenerationRunner,
    execute_component_source_generation_node,
    reusable_source_generation_output,
    source_generation_terminal_result,
    validate_prepared_component_generation_node,
)
from literate_ai.application.standard_lifecycle_membership import (
    assemble_standard_lifecycle_membership,
    create_standard_aggregate_receipt,
)
from literate_ai.application.standard_lifecycle_models import (
    StandardAcceptedSourcePublication,
    StandardBuildAuthorization,
    StandardBuildOutput,
    StandardComponentBuildIntent,
    StandardComponentBuildPlan,
    StandardNodeAcceptedCandidate,
    StandardNodeLifecycleResult,
    StandardProjectBuildPlan,
    StandardProjectLifecycleError,
    StandardProjectLifecycleResult,
    StandardSourceCacheMembership,
    _require_identity,
)
from literate_ai.application.standard_lifecycle_ports import (
    AcceptedSourceCachePublisher,
    AdmittedBuildAuthorizer,
    AdmittedBuildIntentDispatcher,
    AdmittedBuildPlanFinalizer,
    AdmittedComponentAcceptor,
    AdmittedComponentBuilder,
    AdmittedComponentExecutor,
    AdmittedComponentLinker,
    AdmittedComponentTester,
    AdmittedGenerationIndexer,
    AdmittedSourceGenerator,
    BuildAuthorizer,
    BuildProviderEvidenceReceiver,
    CompleteAcceptedSourceCachePublisher,
    ComponentAcceptor,
    ComponentBuilder,
    ComponentBuildIntentFactory,
    ComponentBuildPlanFinalizer,
    ComponentExecutor,
    ComponentLinker,
    ComponentTester,
    ExecutionProviderEvidenceReceiver,
    GeneratedCandidateVerifier,
    GenerationIndexer,
    IndependentProjectAcceptor,
    PackagedProjectExecutor,
    ProjectAdmitter,
    ProjectArtifactAssembler,
    ProjectFinalizer,
    ProjectPackageCreator,
    ProjectReceiptIssuer,
    ProjectValidator,
    ReservedLifecycleOperation,
    RootIntegrationTester,
    StandardCandidateRepairPort,
    StandardContextEvidenceRecorder,
    StandardLifecycleCheckpointRecorder,
)
from literate_ai.authority_graph import (
    AuthorityGraph,
    AuthorityGraphEdge,
    AuthorityGraphError,
    AuthorityGraphNode,
)
from literate_ai.contracts.capabilities import DependencyKind
from literate_ai.contracts.component_locking import ComponentLock
from literate_ai.contracts.component_workers import (
    ComponentArtifactHandoff,
    ComponentWorkerAssignment,
    ComponentWorkerProduct,
    ComponentWorkerRouting,
)
from literate_ai.contracts.executable_components import (
    ArtifactBuildGraph,
    ArtifactExport,
    CandidateAttempt,
    CandidateAttemptChain,
    CandidateAttemptChainDisposition,
    CandidateAttemptDisposition,
    CandidateFailureClassification,
    CandidateRepairDiagnostic,
    CandidateRepairRequest,
    ComponentBuildManifest,
    ComponentContextBenchmarkRecord,
    ComponentExecutionPlan,
    ComponentGenerationPlan,
    ComponentInvalidationDecision,
    DependencyInputKind,
    ExactLinkPlan,
    ForwardGenerationContextCacheReport,
    GeneratedSourceCandidate,
    NativeRootAcceptanceRejectionClass,
    NativeRootAcceptanceRejectionEvidence,
    NativeRootAcceptanceRepairDisposition,
    NativeRootAcceptanceRepairHistory,
    NativeRootAcceptanceRepairOutcome,
    NativeRootAcceptanceRepairRecord,
    PackagePlan,
    PackageResult,
    SourceGenerationDisposition,
    SourceGenerationNodeResult,
    SourceGenerationProvenance,
    SourceGenerationResumeCandidate,
    SourceGenerationRunOutput,
    SourceGenerationScheduleResult,
)
from literate_ai.contracts.execution_dispatch import ExecutionWorkerCatalog
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
)
from literate_ai.contracts.standard_execution_inputs import StandardExecutionInputScope
from literate_ai.contracts.standard_lifecycle_checkpoint import (
    StandardLifecycleCheckpointOutcome,
    StandardLifecycleStage,
    StandardLifecycleStageEvidence,
)
from literate_ai.contracts.standard_lifecycle_membership import (
    StandardNodeFailureEvidence,
    StandardNodeFailurePhase,
)
from literate_ai.contracts.standard_post_source_evidence import (
    StandardComponentAcceptanceEvidence,
    StandardExecutionEvidence,
    StandardGeneratedTestExecutionEvidence,
)
from literate_ai.contracts.standard_root_integration import (
    StandardRootIntegrationEvidence,
)
from literate_ai.contracts.standard_source_admission import (
    StandardSourceAdmissionMembership,
)
from literate_ai.diagnostics import trace_exception


class _GeneratedCandidateRejected(RuntimeError):
    def __init__(self, failure: StandardNodeFailureEvidence) -> None:
        self.failure = failure
        super().__init__(failure.code)


_PORTABLE_FAILURE_CODE = re.compile(r"[a-z0-9](?:[a-z0-9._-]{0,126}[a-z0-9])?")
_PRIVATE_FAILURE_PATH = re.compile(
    r"(?<![A-Za-z0-9_.-])(?:[A-Za-z]:\\[^\r\n\t\"']+|/(?:[^/\s\"']+/)+[^/\s\"']*)"
)
_SECRET_FAILURE_VALUE = re.compile(
    r"(?i)(authorization|cookie|credential|password|secret|token)"
    r"([\"'\s:=]+)([^\s,\"']+)"
)


def _stable_failure_code(value: object, fallback: str) -> str:
    candidate = value if isinstance(value, str) else getattr(value, "code", None)
    if isinstance(candidate, str) and _PORTABLE_FAILURE_CODE.fullmatch(candidate):
        return candidate
    return fallback


def _portable_failure_diagnostic(value: object) -> str:
    """Retain the nested stable cause while removing secrets and worker paths."""

    parts: list[str] = []
    current: object | None = value
    seen: set[int] = set()
    while current is not None and id(current) not in seen and len(parts) < 4:
        seen.add(id(current))
        candidate = getattr(current, "code", None)
        code = (
            candidate
            if isinstance(candidate, str)
            and _PORTABLE_FAILURE_CODE.fullmatch(candidate)
            else type(current).__name__
        )
        message = getattr(current, "message", current)
        parts.append(f"{code}: {message}")
        current = getattr(current, "__cause__", None)
    text = " caused by ".join(parts).replace("\x00", "")
    text = _SECRET_FAILURE_VALUE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}<redacted>", text
    )
    text = _PRIVATE_FAILURE_PATH.sub("<private-path>", text)
    text = text.replace("/", "<path-separator>").replace("\\", "<path-separator>")
    return text[:8192] or "remote lifecycle stage failed without a public diagnostic"


def _failure(
    component_revision: ContentIdentity,
    phase: StandardNodeFailurePhase,
    subject_identity: ContentIdentity,
    cause: object,
    fallback: str,
) -> StandardNodeFailureEvidence:
    return StandardNodeFailureEvidence(
        component_revision,
        phase,
        _stable_failure_code(cause, fallback),
        subject_identity,
        _portable_failure_diagnostic(cause),
    )


_ExecutionInputResolver = Callable[
    [StandardComponentBuildPlan, tuple[ArtifactExport, ...]],
    tuple[StandardExecutionInputScope, tuple[ArtifactExport, ...]],
]


def _prepared_identity(value: object, label: str) -> ContentIdentity:
    if isinstance(value, ContentIdentity):
        return value
    if isinstance(value, str):
        try:
            return ContentIdentity.parse_uri(value)
        except ValueError as exc:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.prepared_identity_invalid",
                f"{label} must be a canonical content identity",
            ) from exc
    raise StandardProjectLifecycleError(
        "standard_lifecycle.prepared_identity_invalid",
        f"{label} must be a canonical content identity",
    )


def rebind_standard_source_cache_generation(
    execution_plan: ComponentExecutionPlan,
    prepared: PreparedComponentGenerationNode[object, object],
    membership: StandardSourceCacheMembership,
) -> SourceGenerationResumeCandidate:
    """Project immutable cached artifacts into the current authoring custody."""

    plan = prepared.plan
    if (
        membership.component_revision != plan.component_revision
        or membership.generation_key_identity != plan.generation_key.identity
    ):
        raise StandardProjectLifecycleError(
            "standard_lifecycle.cache_membership_mismatch",
            "source-cache membership does not bind its exact planned Component",
        )
    return _rebind_standard_source_generation(
        execution_plan,
        prepared,
        membership.generation,
        input_identity=membership.identity,
        custody_schema="literate-ai/standard-source-cache-custody-rebind@1",
        require_exact_generation=False,
    )


def rebind_standard_source_admission_generation(
    execution_plan: ComponentExecutionPlan,
    prepared: PreparedComponentGenerationNode[object, object],
    membership: StandardSourceAdmissionMembership,
) -> SourceGenerationResumeCandidate:
    """Project verifier-admitted source into current worker custody."""

    plan = prepared.plan
    if (
        membership.component_revision != plan.component_revision
        or membership.generation_key_identity != plan.generation_key.identity
        or membership.evidence.generation_plan_identity != plan.identity
        or membership.evidence.component_lock_identity
        != execution_plan.component_lock_identity
    ):
        raise StandardProjectLifecycleError(
            "standard_lifecycle.source_admission_mismatch",
            "source admission does not bind the exact worker plan and Component lock",
        )
    return _rebind_standard_source_generation(
        execution_plan,
        prepared,
        membership.generation,
        input_identity=membership.identity,
        custody_schema="literate-ai/standard-source-admission-custody-rebind@1",
        require_exact_generation=False,
    )


def rebind_standard_source_checkpoint_generation(
    execution_plan: ComponentExecutionPlan,
    prepared: PreparedComponentGenerationNode[object, object],
    generation: SourceGenerationResumeCandidate,
    *,
    checkpoint_identity: ContentIdentity,
) -> SourceGenerationResumeCandidate:
    """Rebind pre-acceptance source to current workspace custody."""

    if not isinstance(generation, SourceGenerationResumeCandidate):
        raise StandardProjectLifecycleError(
            "standard_lifecycle.source_checkpoint_invalid",
            "source checkpoint generation must be typed",
        )
    return _rebind_standard_source_generation(
        execution_plan,
        prepared,
        generation,
        input_identity=checkpoint_identity,
        custody_schema="literate-ai/standard-source-checkpoint-custody-rebind@1",
        require_exact_generation=True,
    )


def _rebind_standard_source_generation(
    execution_plan: ComponentExecutionPlan,
    prepared: PreparedComponentGenerationNode[object, object],
    generation: SourceGenerationResumeCandidate,
    *,
    input_identity: ContentIdentity,
    custody_schema: str,
    require_exact_generation: bool,
) -> SourceGenerationResumeCandidate:
    plan = prepared.plan
    request = prepared.request.request
    workspace = prepared.workspace
    recipe_identity = _prepared_identity(
        getattr(prepared.recipe, "identity", None), "prepared recipe identity"
    )
    raw_component_lock_identity = getattr(
        prepared.recipe, "component_lock_identity", None
    )
    if raw_component_lock_identity is not None:
        prepared_component_lock_identity = _prepared_identity(
            raw_component_lock_identity,
            "prepared recipe Component lock identity",
        )
        if prepared_component_lock_identity != execution_plan.component_lock_identity:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.cache_custody_lock_mismatch",
                "prepared recipe Component lock differs from the execution plan",
            )
    component_lock_identity = execution_plan.component_lock_identity
    cached = generation.output
    cached_candidate = cached.candidate
    if require_exact_generation and (
        cached_candidate.component_revision != plan.component_revision
        or cached_candidate.component_generation_plan_identity != plan.identity
        or cached_candidate.generation_key_identity != plan.generation_key.identity
        or cached_candidate.recipe_identity != recipe_identity
    ):
        raise StandardProjectLifecycleError(
            "standard_lifecycle.source_checkpoint_mismatch",
            "reusable source does not bind the exact planned Component and recipe",
        )
    candidate = GeneratedSourceCandidate(
        plan.component_revision,
        request.identity,
        cached_candidate.planned_coding_cli_request_identity,
        plan.identity,
        plan.generation_key.identity,
        request.context_manifest_identity,
        request.prompt_identity,
        recipe_identity,
        workspace.allocation_identity,
        cached_candidate.tree_identity,
        cached_candidate.source_bundle_identity,
        cached_candidate.source_manifest_identity,
        cached_candidate.source_bom_identity,
        cached_candidate.generated_test_suite_identity,
    )
    provenance = SourceGenerationProvenance(
        request.identity,
        cached_candidate.planned_coding_cli_request_identity,
        component_lock_identity,
        execution_plan.root_revision,
        plan.component_revision,
        plan.identity,
        plan.generation_key.identity,
        request.context_manifest_identity,
        request.prompt_identity,
        recipe_identity,
        workspace.allocation_identity,
        canonical_identity(
            {
                "schema": custody_schema,
                "input_identity": input_identity.uri,
                "component_lock_identity": component_lock_identity.uri,
                "application_root_revision_identity": execution_plan.root_revision.uri,
                "component_generation_plan_identity": plan.identity.uri,
                "source_generation_request_identity": request.identity.uri,
                "planned_coding_cli_request_identity": (
                    cached_candidate.planned_coding_cli_request_identity.uri
                ),
                "recipe_identity": recipe_identity.uri,
                "workspace_allocation_identity": workspace.allocation_identity.uri,
            }
        ),
        cached.provenance.route_decision_identities,
        cached.provenance.model_stage_output_identities,
        candidate.identity,
        provider_evidence_identities=cached.provenance.provider_evidence_identities,
        retained_source_identity=cached.provenance.retained_source_identity,
    )
    output = SourceGenerationRunOutput(
        candidate,
        candidate.identity,
        provenance,
        provenance.identity,
        None,
    )
    return SourceGenerationResumeCandidate(
        output,
        output.identity,
        request.budget.identity,
        request.complexity_decision_identity,
    )


def _exports_satisfy_manifest(
    exports: tuple[ArtifactExport, ...], manifest: ComponentBuildManifest
) -> bool:
    try:
        realize_manifest(manifest, exports)
    except ArtifactAssemblyError:
        return False
    return True


def _layers(execution_plan: ComponentExecutionPlan) -> tuple[tuple[str, ...], ...]:
    revisions = {
        item.component_revision.uri: item.component_revision
        for item in execution_plan.generation_plans
    }
    try:
        graph = AuthorityGraph.create(
            "standard-lifecycle",
            (
                AuthorityGraphNode(
                    uri,
                    "component-revision",
                    revision.digest[:12],
                    "component-lock",
                    uri,
                    inheritable=False,
                    properties=(("identity", uri),),
                )
                for uri, revision in revisions.items()
            ),
            (
                AuthorityGraphEdge(
                    edge.provider_revision.uri,
                    edge.consumer_revision.uri,
                    "component-dependency",
                    edge.requirement_id,
                )
                for action in execution_plan.action_plans
                for edge in action.dependency_edges
            ),
        )
        return graph.topological_layers()
    except AuthorityGraphError as exc:
        if exc.code == "graph.cycle":
            raise StandardProjectLifecycleError(
                "standard_lifecycle.graph_cyclic",
                "combined lifecycle graph is cyclic: "
                + exc.message.removeprefix("directed cycle detected: "),
            ) from exc
        raise StandardProjectLifecycleError(exc.code, exc.message) from exc


@dataclass(frozen=True, slots=True)
class _SourceGenerationReservation:
    execute: Callable[[], object]
    reservation: ReservedLifecycleOperation | None = None

    def run(self):
        return self.execute()

    def release(self):
        if self.reservation is not None:
            self.reservation.release()


@dataclass(frozen=True, slots=True)
class _LifecycleStep:
    """One local operation; a continuation is never a serializable worker request."""

    stage: StandardLifecycleStage
    operation: Callable[[], object]
    guard: Callable[[], None] | None = None
    reserve: Callable[[], ReservedLifecycleOperation | None] | None = None

    def execute(self) -> object:
        if self.guard is not None:
            self.guard()
        return self.operation()


@dataclass(frozen=True, slots=True)
class _ValidatedExecutionRequest:
    """Validated immutable authority and graph bindings for one lifecycle run."""

    execution_plan: ComponentExecutionPlan
    component_lock: ComponentLock
    invalidation: ComponentInvalidationDecision
    effective_deadline: datetime
    deadline_epoch_ms: int
    run_owner_identity: ContentIdentity
    max_parallelism: int
    component_worker_routing: ComponentWorkerRouting | None
    worker_catalog: ExecutionWorkerCatalog | None
    component_node_dispatcher: ComponentNodeDispatcher | None
    cancellation: ComponentNodeCancellation | None
    generation_plans: dict[str, ComponentGenerationPlan]
    expected: set[str]
    nodes: dict[str, PreparedComponentGenerationNode[object, object]]
    supplied: dict[str, StandardNodeAcceptedCandidate]
    cached: dict[str, StandardSourceCacheMembership | StandardSourceAdmissionMembership]
    source_resumes: dict[str, SourceGenerationResumeCandidate]
    worker_recovery: dict[str, ComponentNodeRecoveryCandidate]
    input_membership_identities: dict[str, ContentIdentity]
    validation: ContentIdentity
    scoped_execution: bool
    runtime_providers: dict[str, set[str]]
    dependencies: dict[str, set[str]]
    build_providers: dict[str, set[str]]
    package_providers: dict[str, set[str]]
    regenerate: set[str]
    rebuild_set: set[str]
    retest_set: set[str]
    strict_invalidation: bool
    worker_assignments: dict[str, ComponentWorkerAssignment]


@dataclass(slots=True)
class _LifecycleRunState:
    """Explicit mutable state accumulated across one Standard lifecycle run."""

    generated: dict[str, SourceGenerationNodeResult] = field(default_factory=dict)
    planned: dict[str, StandardComponentBuildPlan] = field(default_factory=dict)
    results: dict[str, StandardNodeLifecycleResult] = field(default_factory=dict)
    evidence_nodes: dict[str, PreparedComponentGenerationNode[object, object]] = field(
        default_factory=dict
    )
    repair_chains: dict[str, CandidateAttemptChain] = field(default_factory=dict)
    worker_products: dict[str, ComponentWorkerProduct] = field(default_factory=dict)
    linked: dict[str, ComponentBuildManifest] = field(default_factory=dict)
    root_repair_records: list[NativeRootAcceptanceRepairRecord] = field(
        default_factory=list
    )


class StandardProjectLifecycleService:
    def __init__(
        self,
        *,
        validator: ProjectValidator,
        build_intent_factory: ComponentBuildIntentFactory,
        build_plan_finalizer: ComponentBuildPlanFinalizer,
        generator: ComponentSourceGenerationRunner,
        indexer: GenerationIndexer,
        authorizer: BuildAuthorizer,
        builder: ComponentBuilder,
        tester: ComponentTester,
        executor: ComponentExecutor,
        acceptor: ComponentAcceptor,
        source_cache_publisher: AcceptedSourceCachePublisher,
        artifact_assembler: ProjectArtifactAssembler,
        package_creator: ProjectPackageCreator,
        root_integration_tester: RootIntegrationTester,
        packaged_project_executor: PackagedProjectExecutor,
        independent_project_acceptor: IndependentProjectAcceptor,
        admitter: ProjectAdmitter,
        receipt_issuer: ProjectReceiptIssuer,
        component_linker: ComponentLinker | None = None,
        project_finalizer: ProjectFinalizer | None = None,
        build_intent_dispatcher: AdmittedBuildIntentDispatcher | None = None,
        checkpoint_recorder: StandardLifecycleCheckpointRecorder | None = None,
        context_evidence_recorder: StandardContextEvidenceRecorder | None = None,
        candidate_repair_port: StandardCandidateRepairPort | None = None,
        generated_candidate_verifier: GeneratedCandidateVerifier | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.validator = validator
        self.build_intent_factory = build_intent_factory
        self.build_intent_dispatcher = build_intent_dispatcher
        self.build_plan_finalizer = build_plan_finalizer
        self.generator = generator
        self.indexer = indexer
        self.authorizer = authorizer
        self.builder = builder
        self.tester = tester
        self.executor = executor
        self.acceptor = acceptor
        self.component_linker = component_linker
        self.project_finalizer = project_finalizer
        self.source_cache_publisher = source_cache_publisher
        self.artifact_assembler = artifact_assembler
        self.package_creator = package_creator
        self.root_integration_tester = root_integration_tester
        self.packaged_project_executor = packaged_project_executor
        self.independent_project_acceptor = independent_project_acceptor
        self.admitter = admitter
        self.receipt_issuer = receipt_issuer
        self.checkpoint_recorder = checkpoint_recorder
        self.context_evidence_recorder = context_evidence_recorder
        self.candidate_repair_port = candidate_repair_port
        self.generated_candidate_verifier = generated_candidate_verifier
        self.clock = clock

    def _record_stage(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        prepared: PreparedComponentGenerationNode[object, object],
        output: SourceGenerationRunOutput,
        stage: StandardLifecycleStage,
        subject_identity: ContentIdentity,
        *,
        failure_code: str | None = None,
    ) -> None:
        recorder = self.checkpoint_recorder
        if recorder is None:
            return
        recipe_identity = _prepared_identity(
            getattr(prepared.recipe, "identity", None), "prepared recipe identity"
        )
        recorder.record(
            StandardLifecycleStageEvidence(
                execution_plan.identity,
                generation_plan.component_revision,
                generation_plan.identity,
                generation_plan.generation_key.identity,
                recipe_identity,
                SourceGenerationResumeCandidate(
                    output,
                    output.identity,
                    prepared.request.request.budget.identity,
                    prepared.request.request.complexity_decision_identity,
                ),
                stage,
                subject_identity,
                (
                    StandardLifecycleCheckpointOutcome.PASSED
                    if failure_code is None
                    else StandardLifecycleCheckpointOutcome.FAILED
                ),
                failure_code,
            )
        )

    def execute(
        self,
        execution_plan: ComponentExecutionPlan,
        *,
        component_lock: ComponentLock,
        invalidation: ComponentInvalidationDecision,
        prepared_nodes: Mapping[str, PreparedComponentGenerationNode[object, object]],
        source_cache_memberships: Mapping[
            str, StandardSourceCacheMembership | StandardSourceAdmissionMembership
        ]
        | None = None,
        source_generation_resume_candidates: Mapping[
            str, SourceGenerationResumeCandidate
        ]
        | None = None,
        resume_candidates: Mapping[str, StandardNodeAcceptedCandidate] | None = None,
        max_parallelism: int = 1,
        component_worker_routing: ComponentWorkerRouting | None = None,
        worker_catalog: ExecutionWorkerCatalog | None = None,
        component_node_dispatcher: ComponentNodeDispatcher | None = None,
        component_node_recovery: (
            Mapping[str, ComponentNodeRecoveryCandidate] | None
        ) = None,
        cancellation: ComponentNodeCancellation | None = None,
        run_deadline: datetime | None = None,
    ) -> StandardProjectLifecycleResult:
        request = self._validate_execute_inputs(
            execution_plan,
            component_lock=component_lock,
            invalidation=invalidation,
            prepared_nodes=prepared_nodes,
            source_cache_memberships=source_cache_memberships,
            source_generation_resume_candidates=source_generation_resume_candidates,
            resume_candidates=resume_candidates,
            max_parallelism=max_parallelism,
            component_worker_routing=component_worker_routing,
            worker_catalog=worker_catalog,
            component_node_dispatcher=component_node_dispatcher,
            component_node_recovery=component_node_recovery,
            cancellation=cancellation,
            run_deadline=run_deadline,
        )
        state = _LifecycleRunState()
        self._run_component_dag(request, state)

        ordered = tuple(state.results[uri] for uri in sorted(state.results))
        if any(
            item.failure_code is not None or item.acceptance_identity is None
            for item in ordered
        ):
            return self._build_failed_lifecycle_result(request, state)

        root_integration, failed_repair_history = self._run_root_integration_and_repair(
            request, state
        )
        if root_integration is None:
            assert failed_repair_history is not None
            return self._build_failed_lifecycle_result(
                request,
                state,
                root_acceptance_repair_history=failed_repair_history,
            )

        schedule = self._current_schedule(request, state)
        project_plan = self._current_project_plan(request, state)
        assert project_plan is not None
        context_journals, context_benchmarks, context_cache_report = (
            self._collect_context_evidence(request, state)
        )
        publication_succeeded = self._publish_accepted_source_caches(request, state)
        return self._finalize_project_result(
            request,
            state,
            schedule=schedule,
            project_plan=project_plan,
            root_integration=root_integration,
            context_journals=context_journals,
            context_benchmarks=context_benchmarks,
            context_cache_report=context_cache_report,
            publication_succeeded=publication_succeeded,
        )

    def _validate_execute_inputs(
        self,
        execution_plan: ComponentExecutionPlan,
        *,
        component_lock: ComponentLock,
        invalidation: ComponentInvalidationDecision,
        prepared_nodes: Mapping[str, PreparedComponentGenerationNode[object, object]],
        source_cache_memberships: Mapping[
            str, StandardSourceCacheMembership | StandardSourceAdmissionMembership
        ]
        | None,
        source_generation_resume_candidates: Mapping[
            str, SourceGenerationResumeCandidate
        ]
        | None,
        resume_candidates: Mapping[str, StandardNodeAcceptedCandidate] | None,
        max_parallelism: int,
        component_worker_routing: ComponentWorkerRouting | None,
        worker_catalog: ExecutionWorkerCatalog | None,
        component_node_dispatcher: ComponentNodeDispatcher | None,
        component_node_recovery: Mapping[str, ComponentNodeRecoveryCandidate] | None,
        cancellation: ComponentNodeCancellation | None,
        run_deadline: datetime | None,
    ) -> _ValidatedExecutionRequest:
        if not isinstance(execution_plan, ComponentExecutionPlan):
            raise TypeError("execution_plan must be a ComponentExecutionPlan")
        if not isinstance(component_lock, ComponentLock):
            raise TypeError("component_lock must be a ComponentLock")
        started_at = self.clock()
        effective_deadline = (
            started_at + timedelta(seconds=900)
            if run_deadline is None
            else run_deadline
        )
        deadline_epoch_ms = max(1, int(effective_deadline.timestamp() * 1000))
        run_owner_identity = canonical_identity(
            {
                "schema": "literate-ai/standard-run-owner@1",
                "execution_plan_identity": execution_plan.identity.uri,
                "component_lock_identity": component_lock.identity.uri,
                "run_nonce": secrets.token_hex(16),
            }
        )
        lock_nodes = {item.revision.identity.uri for item in component_lock.nodes}
        planned_nodes = {
            item.component_revision.uri for item in execution_plan.generation_plans
        }
        if component_lock.identity != execution_plan.component_lock_identity:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.lock_identity_mismatch",
                "Component lock does not match the execution plan's exact authority",
            )
        if component_lock.root_revision != execution_plan.root_revision:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.lock_root_mismatch",
                "Component lock root does not match the execution plan root",
            )
        if lock_nodes != planned_nodes:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.lock_node_set_mismatch",
                "Component lock nodes do not match every and only planned Component",
            )
        if not isinstance(invalidation, ComponentInvalidationDecision):
            raise TypeError("invalidation must be a ComponentInvalidationDecision")
        if (
            isinstance(max_parallelism, bool)
            or not isinstance(max_parallelism, int)
            or not 1 <= max_parallelism <= 256
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.parallelism_invalid",
                "max_parallelism must be between 1 and 256",
            )
        worker_values = (
            component_worker_routing,
            worker_catalog,
            component_node_dispatcher,
        )
        if any(item is not None for item in worker_values) and any(
            item is None for item in worker_values
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.worker_configuration_incomplete",
                "worker routing, current catalog, and dispatcher are required together",
            )
        if component_worker_routing is not None:
            assert worker_catalog is not None
            try:
                validate_component_worker_routing(
                    component_worker_routing,
                    execution_plan,
                    component_lock,
                    worker_catalog,
                )
            except ComponentWorkerError as exc:
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.worker_routing_invalid", str(exc)
                ) from exc
        generation_plans = {
            item.component_revision.uri: item
            for item in execution_plan.generation_plans
        }
        expected = {
            item.component_revision.uri for item in execution_plan.generation_plans
        }
        nodes = dict(prepared_nodes)
        if set(nodes) != expected:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.preparation_incomplete",
                "prepared nodes must cover every and only executable Component",
            )
        for uri, generation_plan in generation_plans.items():
            prepared = nodes[uri]
            if not isinstance(prepared, PreparedComponentGenerationNode):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.preparation_invalid",
                    "prepared node values must be typed",
                )
            try:
                validate_prepared_component_generation_node(
                    prepared, expected_plan=generation_plan
                )
            except Exception as exc:
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.preparation_identity_mismatch",
                    "prepared node does not bind its exact Component plan",
                ) from exc
        supplied = {} if resume_candidates is None else dict(resume_candidates)
        cached = (
            {} if source_cache_memberships is None else dict(source_cache_memberships)
        )
        source_resumes = (
            {}
            if source_generation_resume_candidates is None
            else dict(source_generation_resume_candidates)
        )
        unknown = (set(supplied) | set(cached) | set(source_resumes)) - expected
        if unknown:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.resume_unknown",
                "resume contains an unknown Component",
            )
        worker_recovery = (
            {} if component_node_recovery is None else dict(component_node_recovery)
        )
        if set(worker_recovery) - expected:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.worker_recovery_unknown",
                "worker recovery contains an unknown Component",
            )
        if any(
            not isinstance(item, StandardNodeAcceptedCandidate)
            for item in supplied.values()
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.resume_invalid",
                "resume candidate values must be typed",
            )
        if any(
            not isinstance(
                item,
                (StandardSourceCacheMembership, StandardSourceAdmissionMembership),
            )
            for item in cached.values()
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.cache_membership_invalid",
                "source-cache membership values must be typed",
            )
        if any(
            not isinstance(item, SourceGenerationResumeCandidate)
            for item in source_resumes.values()
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.source_resume_invalid",
                "source-generation resume candidate values must be typed",
            )
        if set(source_resumes) & (set(supplied) | set(cached)):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.source_resume_conflict",
                "source checkpoint resume cannot conflict with accepted source reuse",
            )
        for uri, membership in cached.items():
            generation_plan = generation_plans[uri]
            if (
                membership.component_revision != generation_plan.component_revision
                or membership.generation_key_identity
                != generation_plan.generation_key.identity
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.cache_membership_mismatch",
                    "source-cache membership does not bind its exact planned Component",
                )
        for uri in set(supplied) & set(cached):
            if supplied[uri].source_cache_membership != cached[uri]:
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.cache_membership_conflict",
                    "accepted-node resume and source-cache lookup disagree",
                )
        input_membership_identities = {
            uri: membership.identity for uri, membership in cached.items()
        }
        for uri, candidate in supplied.items():
            input_membership_identities.setdefault(
                uri, candidate.source_cache_membership.identity
            )
        referenced = {
            invalidation.changed_component.uri,
            *(item.uri for item in invalidation.regenerate),
            *(item.uri for item in invalidation.rebuild),
            *(item.uri for item in invalidation.retest),
        }
        if not referenced <= expected:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.invalidation_foreign",
                "invalidation references a Component outside the exact plan",
            )
        validation = _require_identity(
            self.validator.validate(execution_plan), "validation"
        )
        scoped_execution = component_worker_routing is None and callable(
            getattr(self.executor, "execute_scoped", None)
        )
        runtime_providers = {uri: set() for uri in expected}
        dependencies = {uri: set() for uri in expected}
        build_providers = {uri: set() for uri in expected}
        package_providers = {uri: set() for uri in expected}
        for action in execution_plan.action_plans:
            for edge in action.dependency_edges:
                if edge.kind is DependencyKind.RUNTIME and scoped_execution:
                    runtime_providers[edge.consumer_revision.uri].add(
                        edge.provider_revision.uri
                    )
                    continue
                if (
                    edge.semantics.consumed_input
                    is not DependencyInputKind.PUBLIC_INTERFACE
                    and (
                        edge.semantics.consumed_input is not DependencyInputKind.PACKAGE
                        or component_worker_routing is not None
                    )
                ):
                    dependencies[edge.consumer_revision.uri].add(
                        edge.provider_revision.uri
                    )
                # Packaging edges carry exact package provenance into package
                # assembly/acceptance elsewhere (create_package_plan draws on the
                # accepted lifecycle's own artifact graph); they must never require
                # a build-time process environment binding for a Component that
                # only consumes the provider for packaging (issue #110).
                if edge.semantics.consumed_input in {
                    DependencyInputKind.ARTIFACT_EXPORT,
                    DependencyInputKind.TOOLCHAIN,
                }:
                    build_providers[edge.consumer_revision.uri].add(
                        edge.provider_revision.uri
                    )
                elif (
                    edge.semantics.consumed_input is DependencyInputKind.PACKAGE
                    and component_worker_routing is not None
                ):
                    # Complete-node transports retain their legacy input handoff.
                    # Local phases bind these inputs only at project assembly.
                    package_providers[edge.consumer_revision.uri].add(
                        edge.provider_revision.uri
                    )
        regenerate = {item.uri for item in invalidation.regenerate}
        rebuild_set = {item.uri for item in invalidation.rebuild}
        retest_set = {item.uri for item in invalidation.retest}
        strict_invalidation = (rebuild_set < expected) or (retest_set < expected)
        worker_assignments = (
            {}
            if component_worker_routing is None
            else {
                item.component_revision.uri: item
                for item in component_worker_routing.assignments
            }
        )
        _layers(execution_plan)  # Validate the entire graph before running a node.
        return _ValidatedExecutionRequest(
            execution_plan=execution_plan,
            component_lock=component_lock,
            invalidation=invalidation,
            effective_deadline=effective_deadline,
            deadline_epoch_ms=deadline_epoch_ms,
            run_owner_identity=run_owner_identity,
            max_parallelism=max_parallelism,
            component_worker_routing=component_worker_routing,
            worker_catalog=worker_catalog,
            component_node_dispatcher=component_node_dispatcher,
            cancellation=cancellation,
            generation_plans=generation_plans,
            expected=expected,
            nodes=nodes,
            supplied=supplied,
            cached=cached,
            source_resumes=source_resumes,
            worker_recovery=worker_recovery,
            input_membership_identities=input_membership_identities,
            validation=validation,
            scoped_execution=scoped_execution,
            runtime_providers=runtime_providers,
            dependencies=dependencies,
            build_providers=build_providers,
            package_providers=package_providers,
            regenerate=regenerate,
            rebuild_set=rebuild_set,
            retest_set=retest_set,
            strict_invalidation=strict_invalidation,
            worker_assignments=worker_assignments,
        )

    @staticmethod
    def _artifact_inputs(
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
        uri: str,
    ) -> tuple[tuple[ArtifactExport, ...], tuple[ArtifactExport, ...]]:
        # Artifact-export and toolchain providers become process
        # environment bindings for this node's build. Packaging-only
        # providers carry package result/plan provenance into package
        # assembly and acceptance separately (see create_package_plan /
        # create_standard_artifact_build_graph) and must not require a
        # runtime binding here (issue #110).
        provider_artifacts = tuple(
            sorted(
                (
                    export
                    for parent in request.build_providers[uri]
                    for export in state.results[parent].exports
                ),
                key=lambda item: item.identity.uri,
            )
        )
        package_artifacts = tuple(
            sorted(
                (
                    export
                    for parent in request.package_providers[uri]
                    for export in state.results[parent].exports
                ),
                key=lambda item: item.identity.uri,
            )
        )
        return provider_artifacts, package_artifacts

    def _accepted_build_providers(
        self,
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
        uri: str,
    ) -> tuple[StandardComponentAcceptanceEvidence, ...]:
        evidence = []
        from literate_ai.application.standard_provider_receipts import (
            select_build_provider_receipts,
        )

        for parent in sorted(state.results):
            result = state.results[parent]
            if result.acceptance_evidence is None:
                continue
            receipt = result.acceptance_evidence
            if (
                receipt is None
                or receipt.identity != result.acceptance_identity
                or receipt.component_revision != result.component_revision
                or receipt.build.exports != result.exports
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.provider_acceptance_missing",
                    "remote build intent requires exact accepted provider evidence",
                )
            evidence.append(receipt)
        try:
            return select_build_provider_receipts(
                self._artifact_inputs(request, state, uri)[0], tuple(evidence)
            )
        except ValueError as exc:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.provider_acceptance_missing",
                "BUILD requires exact accepted provider evidence "
                "for its complete dependency closure",
            ) from exc

    def _execution_inputs(
        self,
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
        uri: str,
        plan: StandardComponentBuildPlan,
        exports: tuple[ArtifactExport, ...],
    ) -> tuple[StandardExecutionInputScope, tuple[ArtifactExport, ...]]:
        del uri
        from literate_ai.application.standard_execution_inputs import (
            plan_standard_execution_inputs,
            standard_execution_provider_revisions,
        )

        revisions = standard_execution_provider_revisions(
            request.execution_plan, plan.component_revision
        )
        providers = tuple(state.results[revision.uri] for revision in revisions)
        scope = plan_standard_execution_inputs(
            request.execution_plan, plan, exports, providers
        )
        receivers = []
        for receiver in (self.executor, self.acceptor):
            if isinstance(receiver, ExecutionProviderEvidenceReceiver) and all(
                receiver is not previous for previous in receivers
            ):
                receivers.append(receiver)
        if receivers:
            from literate_ai.application.standard_execution_inputs import (
                plan_standard_execution_receipts,
            )

            receipts_list = []
            for provider in providers:
                receipt = provider.acceptance_evidence
                if (
                    not isinstance(receipt, StandardComponentAcceptanceEvidence)
                    or receipt.identity != provider.acceptance_identity
                    or receipt.component_revision != provider.component_revision
                    or receipt.build.exports != provider.exports
                    or receipt.build.build_plan_identity != provider.build_plan_identity
                    or receipt.build.identity != provider.build_identity
                    or receipt.generated_tests.identity != provider.test_identity
                    or receipt.execution.identity != provider.execution_identity
                ):
                    raise StandardProjectLifecycleError(
                        "standard_lifecycle.execution_provider_acceptance_missing",
                        "EXECUTE requires exact accepted runtime provider evidence",
                    )
                receipts_list.append(receipt)
            receipts = tuple(receipts_list)
            if (
                plan_standard_execution_receipts(
                    request.execution_plan, plan, exports, receipts
                )
                != scope
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.execution_provider_scope_mismatch",
                    "runtime receipts differ from current execution scope",
                )
            for receiver in receivers:
                receiver.retain_execution_provider_evidence(plan, scope, receipts)
        all_inputs = {
            item.identity.uri: item
            for provider in providers
            for item in provider.exports
        }
        return scope, tuple(all_inputs[key] for key in sorted(all_inputs))

    def _collect_context_evidence(
        self,
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
    ) -> tuple[
        tuple[ContentIdentity, ...],
        tuple[ComponentContextBenchmarkRecord, ...],
        ForwardGenerationContextCacheReport | None,
    ]:
        if self.context_evidence_recorder is None:
            return (), (), None
        for uri in sorted(state.generated):
            self.context_evidence_recorder.record(
                state.evidence_nodes.get(uri, request.nodes[uri]), state.generated[uri]
            )
        return (
            self.context_evidence_recorder.prompt_journal_identities,
            self.context_evidence_recorder.benchmark_records,
            self.context_evidence_recorder.cache_report(),
        )

    @staticmethod
    def _current_schedule(
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
    ) -> SourceGenerationScheduleResult:
        return SourceGenerationScheduleResult(
            request.execution_plan.identity,
            request.invalidation.identity,
            request.max_parallelism,
            tuple(state.generated[uri] for uri in sorted(state.generated)),
        )

    @staticmethod
    def _current_project_plan(
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
    ) -> StandardProjectBuildPlan | None:
        return (
            StandardProjectBuildPlan(
                request.execution_plan.identity,
                tuple(state.planned[uri] for uri in sorted(state.planned)),
            )
            if set(state.planned) == request.expected
            else None
        )

    def _build_failed_lifecycle_result(
        self,
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
        *,
        root_acceptance_repair_history: NativeRootAcceptanceRepairHistory | None = None,
    ) -> StandardProjectLifecycleResult:
        schedule = self._current_schedule(request, state)
        project_plan = self._current_project_plan(request, state)
        ordered = tuple(state.results[uri] for uri in sorted(state.results))
        context_journals, context_benchmarks, context_cache_report = (
            self._collect_context_evidence(request, state)
        )
        membership = assemble_standard_lifecycle_membership(
            request.execution_plan,
            ordered,
            input_membership_identities=request.input_membership_identities,
            forced_regeneration=frozenset(request.regenerate),
            source_checkpoint_reuse=frozenset(request.source_resumes),
        )
        return StandardProjectLifecycleResult(
            request.execution_plan.identity,
            request.validation,
            None if project_plan is None else project_plan.identity,
            schedule,
            ordered,
            membership,
            None,
            None,
            None,
            project_plan,
            context_prompt_journal_identities=context_journals,
            context_benchmark_records=context_benchmarks,
            context_cache_report=context_cache_report,
            candidate_attempt_chains=tuple(
                state.repair_chains[uri] for uri in sorted(state.repair_chains)
            ),
            root_acceptance_repair_history=root_acceptance_repair_history,
        )

    def _run_component_dag(
        self,
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
    ) -> None:
        # Generation consumes locked interfaces and can precede provider acceptance.
        # Indexing also consumes only this Component's exact source. Build intent
        # waits for accepted providers before resolving their export identities.
        # All phases share one pool and slot bound. Explicit complete-node routing
        # keeps its transport custody until that transport supports separate phases.
        futures: dict[Future[object], tuple[str, str]] = {}
        step_runs: dict[str, Generator[_LifecycleStep, object, object]] = {}
        pending_steps: dict[str, _LifecycleStep] = {}

        def advance_step(uri: str, completed: Future[object] | None = None) -> None:
            steps = step_runs[uri]
            try:
                if completed is None:
                    step = next(steps)
                else:
                    try:
                        value = completed.result()
                    except Exception as exc:
                        step = steps.throw(exc)
                    else:
                        step = steps.send(value)
                if not isinstance(step, _LifecycleStep):
                    raise TypeError("lifecycle continuation returned an invalid step")
                pending_steps[uri] = step
            except StopIteration as finished:
                terminal: Future[object] = Future()
                terminal.set_result(finished.value)
                futures[terminal] = (uri, "lifecycle")
                del step_runs[uri]
            except Exception as exc:
                terminal = Future()
                terminal.set_exception(exc)
                futures[terminal] = (uri, "lifecycle")
                del step_runs[uri]

        stage_kinds = {
            StandardLifecycleStage.SOURCE_GENERATION: LifecycleActionKind.GENERATE,
            StandardLifecycleStage.SOURCE_INDEX: LifecycleActionKind.INDEX,
            StandardLifecycleStage.BUILD_INTENT: LifecycleActionKind.BUILD_INTENT,
            StandardLifecycleStage.BUILD_AUTHORIZATION: LifecycleActionKind.AUTHORIZE,
            StandardLifecycleStage.BUILD_PLAN: LifecycleActionKind.PLAN,
            StandardLifecycleStage.BUILD: LifecycleActionKind.BUILD,
            StandardLifecycleStage.TEST: LifecycleActionKind.TEST,
            StandardLifecycleStage.EXECUTE: LifecycleActionKind.EXECUTE,
            StandardLifecycleStage.ACCEPT: LifecycleActionKind.ACCEPT,
        }
        local_action_order = (
            {
                (action.component_revision.uri, action.kind): action.identity.uri
                for action in plan_lifecycle_action_dag(
                    request.execution_plan, worker_ids=("local",)
                )
            }
            if request.component_worker_routing is None
            else {}
        )
        link_nodes = (
            {
                node.component_revision.uri: node
                for node in plan_lifecycle_action_dag(
                    request.execution_plan, worker_ids=("local",)
                )
                if node.kind is LifecycleActionKind.LINK
            }
            if self.component_linker is not None
            else {}
        )
        link_owners = {node.action_id: uri for uri, node in link_nodes.items()}
        link_dependencies = {
            uri: {
                link_owners[action]
                for action in node.predecessor_ids
                if action in link_owners
            }
            for uri, node in link_nodes.items()
        }
        pending_links: set[str] = set()
        skipped_links: set[str] = set()
        pending = set(request.expected)
        with ThreadPoolExecutor(max_workers=request.max_parallelism) as pool:
            while pending or futures or pending_steps or pending_links:
                ready = sorted(
                    (
                        uri
                        for uri in pending
                        if (
                            request.dependencies[uri] <= state.results.keys()
                            if request.component_worker_routing is not None
                            else True
                        )
                    ),
                    key=lambda uri: request.generation_plans[uri].identity.uri,
                )
                for uri in ready:
                    failed_parent = (
                        request.component_worker_routing is not None
                        and any(
                            state.results[parent].failure_code is not None
                            for parent in request.dependencies[uri]
                        )
                    )
                    if (
                        request.component_worker_routing is not None
                        and len(futures) >= request.max_parallelism
                        and not failed_parent
                    ):
                        continue
                    pending.remove(uri)
                    if failed_parent:
                        generation = self._cancelled_generation(request.nodes[uri])
                        state.generated[uri] = generation
                        state.results[uri] = self._cancelled(
                            request.generation_plans[uri].component_revision,
                            generation,
                            None,
                            None,
                            _failure(
                                request.generation_plans[uri].component_revision,
                                StandardNodeFailurePhase.DEPENDENCY,
                                request.generation_plans[uri].identity,
                                "required provider did not pass acceptance",
                                "dependency.failed",
                            ),
                        )
                        state.evidence_nodes[uri] = request.nodes[uri]
                        continue
                    provider_artifacts, package_artifacts = (
                        self._artifact_inputs(request, state, uri)
                        if request.component_worker_routing is not None
                        else ((), ())
                    )
                    run_arguments = (
                        request.execution_plan,
                        request.generation_plans[uri],
                        request.nodes[uri],
                        request.supplied.get(uri),
                        request.cached.get(uri),
                        request.source_resumes.get(uri),
                        provider_artifacts,
                        package_artifacts,
                        uri in request.regenerate,
                    )
                    if request.component_worker_routing is None:
                        step_runs[uri] = self._run_complete_node_steps(
                            *run_arguments,
                            None,
                            partial(self._artifact_inputs, request, state, uri),
                            partial(self._execution_inputs, request, state, uri)
                            if request.scoped_execution
                            else None,
                            partial(
                                self._accepted_build_providers, request, state, uri
                            ),
                            must_rebuild=(
                                request.strict_invalidation
                                and uri in request.rebuild_set
                            ),
                            must_retest=(
                                request.strict_invalidation
                                and uri in request.retest_set
                            ),
                            in_invalidation_scope=(
                                uri in request.rebuild_set or uri in request.retest_set
                            ),
                        )
                        advance_step(uri)
                        continue
                    assert request.component_node_dispatcher is not None
                    handoff = component_artifact_handoff(
                        request.component_worker_routing,
                        request.execution_plan,
                        request.generation_plans[uri].component_revision,
                        state.worker_products,
                    )
                    reuse = (
                        request.supplied.get(uri)
                        or request.cached.get(uri)
                        or request.source_resumes.get(uri)
                    )
                    dispatch_request = ComponentNodeDispatchRequest(
                        request.component_worker_routing.identity,
                        request.worker_assignments[uri],
                        request.generation_plans[uri].identity,
                        request.nodes[uri].request.request.identity,
                        handoff.identity,
                        tuple(item.identity for item in provider_artifacts),
                        tuple(item.identity for item in package_artifacts),
                        None if reuse is None else reuse.identity,
                        uri in request.regenerate,
                    )
                    if (
                        request.cancellation is not None
                        and request.cancellation.is_set()
                    ):
                        request.component_node_dispatcher.cancel(dispatch_request)
                        generation = self._cancelled_generation(request.nodes[uri])
                        state.generated[uri] = generation
                        state.results[uri] = self._cancelled(
                            request.generation_plans[uri].component_revision,
                            generation,
                            None,
                            None,
                            _failure(
                                request.generation_plans[uri].component_revision,
                                StandardNodeFailurePhase.LIFECYCLE,
                                dispatch_request.identity,
                                "dispatch cancelled",
                                "dispatch.cancelled",
                            ),
                        )
                        state.evidence_nodes[uri] = request.nodes[uri]
                        continue
                    future = pool.submit(
                        copy_context().run,
                        self._dispatch_complete_node,
                        request.component_worker_routing,
                        request.component_node_dispatcher,
                        dispatch_request,
                        handoff,
                        request.worker_recovery.get(uri),
                        request.cancellation,
                        partial(self._run_complete_node, *run_arguments),
                    )
                    futures[future] = (uri, "lifecycle")
                waiting_for_capacity = False
                candidates = [
                    (local_action_order[(uri, stage_kinds[step.stage])], uri, False)
                    for uri, step in pending_steps.items()
                ] + [(link_nodes[uri].identity.uri, uri, True) for uri in pending_links]
                for _, uri, is_link in sorted(candidates):
                    if len(futures) >= request.max_parallelism:
                        break
                    if is_link:
                        required = link_dependencies[uri]
                        if any(
                            parent in skipped_links
                            or (
                                parent in state.results
                                and state.results[parent].failure_code is not None
                            )
                            for parent in required
                        ):
                            pending_links.remove(uri)
                            skipped_links.add(uri)
                            continue
                        if not required <= state.linked.keys():
                            continue
                        plan, result = state.planned[uri], state.results[uri]
                        receipt = result.acceptance_evidence
                        if not isinstance(receipt, StandardComponentAcceptanceEvidence):
                            raise StandardProjectLifecycleError(
                                "standard_lifecycle.link_acceptance_missing",
                                "LINK requires typed current Component acceptance",
                            )
                        reservation = None
                        try:
                            if isinstance(
                                self.component_linker, AdmittedComponentLinker
                            ):
                                reservation = self.component_linker.try_reserve_link(
                                    plan, receipt
                                )
                                if reservation is None:
                                    waiting_for_capacity = True
                                    continue
                            assert self.component_linker is not None
                            operation = (
                                reservation.run
                                if reservation is not None
                                else partial(self.component_linker.link, plan, receipt)
                            )
                            future = pool.submit(copy_context().run, operation)
                        except Exception:
                            if reservation is not None:
                                reservation.release()
                            raise
                        pending_links.remove(uri)
                        futures[future] = (uri, "link")
                        continue
                    step = pending_steps[uri]
                    required = (
                        request.dependencies[uri]
                        if step.stage is StandardLifecycleStage.BUILD_INTENT
                        else request.runtime_providers[uri]
                        if step.stage is StandardLifecycleStage.EXECUTE
                        else set()
                    )
                    if required:
                        if not required <= state.results.keys():
                            continue
                        if any(
                            state.results[parent].failure_code is not None
                            for parent in required
                        ):
                            del pending_steps[uri]
                            failure: Future[object] = Future()
                            failure.set_exception(
                                StandardProjectLifecycleError(
                                    "dependency.failed",
                                    "required provider did not pass acceptance",
                                )
                            )
                            advance_step(uri, failure)
                            continue
                    reservation = None
                    try:
                        if step.reserve is not None:
                            reservation = step.reserve()
                            if reservation is None:
                                waiting_for_capacity = True
                                continue
                        future = pool.submit(
                            copy_context().run,
                            self._run_reserved_step
                            if reservation is not None
                            else self._run_step,
                            step,
                            *(() if reservation is None else (reservation,)),
                        )
                    except Exception as exc:
                        if reservation is not None:
                            reservation.release()
                        del pending_steps[uri]
                        failure = Future()
                        failure.set_exception(exc)
                        advance_step(uri, failure)
                        continue
                    del pending_steps[uri]
                    futures[future] = (uri, "step")
                if not futures:
                    if pending and not ready:
                        raise StandardProjectLifecycleError(
                            "standard_lifecycle.dependency_deadlock",
                            "Component dependencies cannot make progress",
                        )
                    if pending_steps or pending_links:
                        # Capacity can be held by direct port callers outside this pool.
                        # Admission rechecks its finite deadline on each bounded retry.
                        time.sleep(0.01)
                    continue
                completed, _ = wait(
                    tuple(futures),
                    timeout=0.05 if waiting_for_capacity else None,
                    return_when=FIRST_COMPLETED,
                )
                for future in sorted(completed, key=lambda item: futures[item]):
                    uri, phase = futures.pop(future)
                    if phase == "link":
                        manifest = future.result()
                        if not isinstance(
                            manifest, ComponentBuildManifest
                        ) or manifest != realize_manifest(
                            state.planned[uri].manifest, state.results[uri].exports
                        ):
                            raise StandardProjectLifecycleError(
                                "standard_lifecycle.link_manifest_mismatch",
                                "LINK must return the exact accepted "
                                "Component manifest",
                            )
                        state.linked[uri] = manifest
                        continue
                    if phase == "step":
                        advance_step(uri, future)
                        continue
                    try:
                        generation, plan, result, evidence_prepared, repair_chain = (
                            future.result()
                        )
                        failure_ev = result.failure_evidence
                        if failure_ev is not None and result.source_output is not None:
                            try:
                                failed_stage = StandardLifecycleStage(
                                    failure_ev.phase.value
                                )
                            except ValueError:
                                failed_stage = None
                            if failed_stage is not None:
                                self._record_stage(
                                    request.execution_plan,
                                    request.generation_plans[uri],
                                    request.nodes[uri],
                                    result.source_output,
                                    failed_stage,
                                    failure_ev.subject_identity,
                                    failure_code=failure_ev.code,
                                )
                    except Exception as exc:
                        trace_exception("standard lifecycle node", exc)
                        generation = self._failed_generation(request.nodes[uri], exc)
                        plan = None
                        evidence_prepared = request.nodes[uri]
                        repair_chain = None
                        result = self._cancelled(
                            request.generation_plans[uri].component_revision,
                            generation,
                            None,
                            None,
                            _failure(
                                request.generation_plans[uri].component_revision,
                                StandardNodeFailurePhase.LIFECYCLE,
                                request.generation_plans[uri].identity,
                                exc,
                                "lifecycle.failed",
                            ),
                        )
                    state.generated[uri] = generation
                    if plan is not None:
                        state.planned[uri] = plan
                    state.results[uri] = result
                    if (
                        self.component_linker is not None
                        and result.failure_code is None
                        and result.acceptance_identity is not None
                    ):
                        pending_links.add(uri)
                    if (
                        request.component_worker_routing is not None
                        and result.acceptance_identity is not None
                        and result.exports
                    ):
                        state.worker_products[uri] = ComponentWorkerProduct(
                            result.component_revision,
                            request.worker_assignments[uri].worker_identity,
                            result.acceptance_identity,
                            result.exports,
                        )
                    state.evidence_nodes[uri] = evidence_prepared
                    if repair_chain is not None:
                        state.repair_chains[uri] = repair_chain

    def _is_eligible_single_generated_root(
        self,
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
    ) -> bool:
        root_uri = request.component_lock.root_revision.uri
        if (
            self.candidate_repair_port is None
            or request.component_worker_routing is not None
            or self.project_finalizer is not None
            or root_uri not in state.results
            or root_uri not in state.repair_chains
            or root_uri not in request.nodes
            or root_uri not in state.planned
        ):
            return False
        root_result = state.results[root_uri]
        if (
            root_result.source_generation.disposition
            is not SourceGenerationDisposition.GENERATED
            or root_result.source_output is None
            or root_result.source_output.provenance.retained_source_identity is not None
            or root_result.source_admission_identity is not None
            or root_result.build_identity is None
            or root_uri in request.input_membership_identities
            or root_uri in request.source_resumes
            or root_uri in request.supplied
            or root_uri in request.cached
        ):
            return False
        for uri, res in state.results.items():
            if uri == root_uri:
                continue
            is_held_input = (
                res.source_generation.disposition
                is not SourceGenerationDisposition.GENERATED
                or uri in request.input_membership_identities
                or res.source_admission_identity is not None
                or (
                    res.source_output is not None
                    and res.source_output.provenance.retained_source_identity
                    is not None
                )
            )
            if not is_held_input:
                return False
        return True

    @staticmethod
    def _build_root_rejection_evidence(
        request: _ValidatedExecutionRequest,
        *,
        attempt_index: int,
        node_attempt: CandidateAttempt,
        root_result: StandardNodeLifecycleResult,
        artifact_graph: ArtifactBuildGraph,
        link_plan: ExactLinkPlan,
        package_plan: PackagePlan,
        package_result: PackageResult,
        live_rejection: object,
        rejection_class: NativeRootAcceptanceRejectionClass,
        code: str,
        sanitized_feedback: str,
    ) -> NativeRootAcceptanceRejectionEvidence:
        assert root_result.build_identity is not None
        return NativeRootAcceptanceRejectionEvidence(
            component_revision=request.component_lock.root_revision,
            attempt_index=attempt_index,
            node_attempt_identity=node_attempt.identity,
            generation_request_identity=node_attempt.generation_request_identity,
            repair_request_identity=(
                None
                if node_attempt.repair_request is None
                else node_attempt.repair_request.identity
            ),
            node_lifecycle_result_identity=root_result.identity,
            root_build_result_identity=root_result.build_identity,
            artifact_graph_identity=artifact_graph.identity,
            link_plan_identity=link_plan.identity,
            package_plan_identity=package_plan.identity,
            package_result_identity=package_result.identity,
            package_custody_identity=live_rejection.package_custody_identity,
            target_identity=package_plan.target_identity,
            verifier_identity=live_rejection.verifier_identity,
            profile_identity=live_rejection.profile_identity,
            approved_authority_identity=request.component_lock.identity,
            run_owner_identity=request.run_owner_identity,
            deadline_epoch_ms=request.deadline_epoch_ms,
            rejection_class=rejection_class,
            code=code,
            failure_evidence_identity=live_rejection.failure_evidence_identity,
            sanitized_feedback=sanitized_feedback,
        )

    def _handle_root_acceptance_rejection(
        self,
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
        *,
        exc: Exception,
        live_rejection: object,
        original_root_recipe_identity: ContentIdentity,
        artifact_graph: ArtifactBuildGraph,
        link_plan: ExactLinkPlan,
        package_plan: PackagePlan,
        package_result: PackageResult,
    ) -> NativeRootAcceptanceRepairHistory | None:
        """Process one eligible live root rejection.

        Returns a terminal/exhausted repair history when the loop must stop, or
        ``None`` after a successful replacement candidate has been accepted and
        the caller should retry root integration.
        """
        root_uri = request.component_lock.root_revision.uri
        root_result = state.results[root_uri]
        current_chain = state.repair_chains[root_uri]
        node_attempt = current_chain.attempts[-1]
        attempt_index = node_attempt.attempt_index
        assert root_result.source_output is not None
        assert root_result.build_identity is not None
        binding_valid = (
            live_rejection.component_revision == request.component_lock.root_revision
            and live_rejection.package_plan_identity == package_plan.identity
            and live_rejection.package_result_identity == package_result.identity
            and live_rejection.target_identity == package_plan.target_identity
            and live_rejection.approved_authority_identity
            == request.component_lock.identity
        )
        custody_violation = (
            NativeRootAcceptanceRejectionClass.CUSTODY_OR_AUTHORITY_VIOLATION
        )
        custody_current = binding_valid
        rejection_class = live_rejection.rejection_class
        rejection_code = live_rejection.code
        rejection_feedback = live_rejection.sanitized_feedback
        if not binding_valid:
            rejection_class = custody_violation
            rejection_code = "component_acceptance.root_repair_custody_mismatch"
            rejection_feedback = (
                "Root acceptance rejection did not match current package "
                "or approved authority custody."
            )
        elif self.clock() >= request.effective_deadline:
            custody_current = False
            rejection_class = (
                NativeRootAcceptanceRejectionClass.EXECUTION_OR_DEADLINE_FAILURE
            )
            rejection_code = "component_acceptance.root_repair_deadline_expired"
            rejection_feedback = (
                "Root acceptance repair refused because the run deadline expired."
            )
        else:
            try:
                live_rejection.revalidate_current()
            except Exception:
                custody_current = False
                rejection_class = custody_violation
                rejection_code = "component_acceptance.root_repair_custody_changed"
                rejection_feedback = (
                    "Live package, tool, input, or verifier custody "
                    "changed before root acceptance continuation."
                )
        rejection = self._build_root_rejection_evidence(
            request,
            attempt_index=attempt_index,
            node_attempt=node_attempt,
            root_result=root_result,
            artifact_graph=artifact_graph,
            link_plan=link_plan,
            package_plan=package_plan,
            package_result=package_result,
            live_rejection=live_rejection,
            rejection_class=rejection_class,
            code=rejection_code,
            sanitized_feedback=rejection_feedback,
        )
        root_failure = StandardNodeFailureEvidence(
            request.component_lock.root_revision,
            StandardNodeFailurePhase.ACCEPT,
            rejection.code,
            rejection.identity,
            rejection.sanitized_feedback,
        )
        assert self.candidate_repair_port is not None
        if not custody_current or not rejection.is_repair_eligible:
            diagnostic = CandidateRepairDiagnostic(
                request.component_lock.root_revision,
                StandardNodeFailurePhase.ACCEPT,
                rejection.code,
                rejection.sanitized_feedback,
                CandidateFailureClassification.TERMINAL,
                rejection.identity,
            )
        else:
            diagnosed = self.candidate_repair_port.diagnose(
                root_failure, root_result.source_output
            )
            if (
                not isinstance(diagnosed, CandidateRepairDiagnostic)
                or diagnosed.component_revision != request.component_lock.root_revision
                or diagnosed.phase is not StandardNodeFailurePhase.ACCEPT
                or diagnosed.code != rejection.code
                or diagnosed.failure_evidence_identity != root_failure.identity
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.repair_diagnostic_mismatch",
                    "repair port diagnostic must bind the exact root rejection",
                ) from exc
            diagnostic = CandidateRepairDiagnostic(
                request.component_lock.root_revision,
                StandardNodeFailurePhase.ACCEPT,
                rejection.code,
                diagnosed.sanitized_text,
                diagnosed.classification,
                rejection.identity,
            )
        retryable = (
            custody_current
            and rejection.is_repair_eligible
            and diagnostic.classification is CandidateFailureClassification.RETRYABLE
        )
        root_rejected_result = self._cancelled(
            request.component_lock.root_revision,
            root_result.source_generation,
            root_result.source_output,
            root_result.build_plan_identity,
            root_failure,
            exports=root_result.exports,
            index_identity=root_result.index_identity,
            authorization_identity=root_result.authorization_identity,
            build_identity=root_result.build_identity,
            test_identity=root_result.test_identity,
            execution_identity=root_result.execution_identity,
            source_admission_identity=root_result.source_admission_identity,
        )
        chain_rejected_attempt = CandidateAttempt(
            request.component_lock.root_revision,
            attempt_index,
            node_attempt.generation_request_identity,
            node_attempt.generation_response_identity,
            node_attempt.complete_tree_identity,
            node_attempt.source_bundle_identity,
            node_attempt.workspace_allocation_identity,
            root_rejected_result.identity,
            node_attempt.predecessor_attempt_identities,
            (
                CandidateAttemptDisposition.RETRYABLE_REJECTED
                if retryable
                else CandidateAttemptDisposition.TERMINAL_REJECTED
            ),
            diagnostic,
            node_attempt.repair_request,
        )
        prior_attempts = (*current_chain.attempts[:-1], chain_rejected_attempt)
        # Close the rejected active checkpoint before preparing a replacement.
        self._record_stage(
            request.execution_plan,
            request.generation_plans[root_uri],
            state.evidence_nodes[root_uri],
            root_result.source_output,
            StandardLifecycleStage.ACCEPT,
            root_failure.subject_identity,
            failure_code=root_failure.code,
        )
        if not retryable:
            state.root_repair_records.append(
                NativeRootAcceptanceRepairRecord(
                    component_revision=request.component_lock.root_revision,
                    attempt_index=attempt_index,
                    rejected_chain_attempt_identity=chain_rejected_attempt.identity,
                    rejection=rejection,
                    diagnostic=diagnostic,
                    replacement_repair_request=None,
                    disposition=NativeRootAcceptanceRepairDisposition.TERMINAL_REFUSED,
                )
            )
            state.results[root_uri] = root_rejected_result
            state.repair_chains[root_uri] = CandidateAttemptChain(
                request.component_lock.root_revision,
                prior_attempts,
                CandidateAttemptChainDisposition.TERMINAL,
            )
            return NativeRootAcceptanceRepairHistory(
                component_revision=request.component_lock.root_revision,
                approved_authority_identity=request.component_lock.identity,
                run_owner_identity=request.run_owner_identity,
                records=tuple(state.root_repair_records),
                final_candidate_attempt_identity=chain_rejected_attempt.identity,
                final_root_integration_identity=None,
                outcome=NativeRootAcceptanceRepairOutcome.TERMINAL,
            )
        if attempt_index == 2:
            state.root_repair_records.append(
                NativeRootAcceptanceRepairRecord(
                    component_revision=request.component_lock.root_revision,
                    attempt_index=attempt_index,
                    rejected_chain_attempt_identity=chain_rejected_attempt.identity,
                    rejection=rejection,
                    diagnostic=diagnostic,
                    replacement_repair_request=None,
                    disposition=NativeRootAcceptanceRepairDisposition.EXHAUSTED,
                )
            )
            state.results[root_uri] = root_rejected_result
            state.repair_chains[root_uri] = CandidateAttemptChain(
                request.component_lock.root_revision,
                prior_attempts,
                CandidateAttemptChainDisposition.EXHAUSTED,
            )
            return NativeRootAcceptanceRepairHistory(
                component_revision=request.component_lock.root_revision,
                approved_authority_identity=request.component_lock.identity,
                run_owner_identity=request.run_owner_identity,
                records=tuple(state.root_repair_records),
                final_candidate_attempt_identity=chain_rejected_attempt.identity,
                final_root_integration_identity=None,
                outcome=NativeRootAcceptanceRepairOutcome.EXHAUSTED,
            )
        replacement = self.candidate_repair_port.prepare_repair(
            request.nodes[root_uri],
            diagnostic,
            tuple(item.identity for item in prior_attempts),
        )
        if not isinstance(replacement, PreparedComponentGenerationNode):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.repair_preparation_invalid",
                "repair port must return a typed prepared Component",
            ) from exc
        validate_prepared_component_generation_node(
            replacement, expected_plan=request.generation_plans[root_uri]
        )
        replacement_recipe_identity = _prepared_identity(
            getattr(replacement.recipe, "identity", None),
            "replacement recipe identity",
        )
        if (
            replacement_recipe_identity != original_root_recipe_identity
            or replacement.workspace.allocation_identity
            in {item.workspace_allocation_identity for item in prior_attempts}
            or replacement.request.request.identity
            in {item.generation_request_identity for item in prior_attempts}
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.repair_preparation_mismatch",
                "repair must retain the recipe, bind a changed request, "
                "and use a fresh workspace",
            ) from exc
        # Revalidate live custody and deadline at the continuation seam
        # before invoking the fresh replacement run.
        post_prep_terminal_code: str | None = None
        post_prep_terminal_feedback: str | None = None
        post_prep_class: NativeRootAcceptanceRejectionClass | None = None
        if self.clock() >= request.effective_deadline:
            post_prep_terminal_code = (
                "component_acceptance.root_repair_deadline_expired"
            )
            post_prep_terminal_feedback = (
                "Root acceptance repair refused because the run deadline "
                "expired before replacement execution."
            )
            post_prep_class = (
                NativeRootAcceptanceRejectionClass.EXECUTION_OR_DEADLINE_FAILURE
            )
        else:
            try:
                live_rejection.revalidate_current()
            except Exception:
                post_prep_terminal_code = (
                    "component_acceptance.root_repair_custody_changed"
                )
                post_prep_terminal_feedback = (
                    "Live custody changed before replacement execution."
                )
                post_prep_class = custody_violation
        if post_prep_terminal_code is not None:
            assert post_prep_terminal_feedback is not None
            assert post_prep_class is not None
            terminal_rejection = self._build_root_rejection_evidence(
                request,
                attempt_index=attempt_index,
                node_attempt=node_attempt,
                root_result=root_result,
                artifact_graph=artifact_graph,
                link_plan=link_plan,
                package_plan=package_plan,
                package_result=package_result,
                live_rejection=live_rejection,
                rejection_class=post_prep_class,
                code=post_prep_terminal_code,
                sanitized_feedback=post_prep_terminal_feedback,
            )
            terminal_failure = StandardNodeFailureEvidence(
                request.component_lock.root_revision,
                StandardNodeFailurePhase.ACCEPT,
                terminal_rejection.code,
                terminal_rejection.identity,
                terminal_rejection.sanitized_feedback,
            )
            terminal_diag = CandidateRepairDiagnostic(
                request.component_lock.root_revision,
                StandardNodeFailurePhase.ACCEPT,
                terminal_rejection.code,
                terminal_rejection.sanitized_feedback,
                CandidateFailureClassification.TERMINAL,
                terminal_rejection.identity,
            )
            terminal_result = self._cancelled(
                request.component_lock.root_revision,
                root_result.source_generation,
                root_result.source_output,
                root_result.build_plan_identity,
                terminal_failure,
                exports=root_result.exports,
                index_identity=root_result.index_identity,
                authorization_identity=root_result.authorization_identity,
                build_identity=root_result.build_identity,
                test_identity=root_result.test_identity,
                execution_identity=root_result.execution_identity,
                source_admission_identity=root_result.source_admission_identity,
            )
            terminal_attempt = CandidateAttempt(
                request.component_lock.root_revision,
                attempt_index,
                node_attempt.generation_request_identity,
                node_attempt.generation_response_identity,
                node_attempt.complete_tree_identity,
                node_attempt.source_bundle_identity,
                node_attempt.workspace_allocation_identity,
                terminal_result.identity,
                node_attempt.predecessor_attempt_identities,
                CandidateAttemptDisposition.TERMINAL_REJECTED,
                terminal_diag,
                node_attempt.repair_request,
            )
            terminal_attempts = (*current_chain.attempts[:-1], terminal_attempt)
            state.root_repair_records.append(
                NativeRootAcceptanceRepairRecord(
                    component_revision=request.component_lock.root_revision,
                    attempt_index=attempt_index,
                    rejected_chain_attempt_identity=terminal_attempt.identity,
                    rejection=terminal_rejection,
                    diagnostic=terminal_diag,
                    replacement_repair_request=None,
                    disposition=NativeRootAcceptanceRepairDisposition.TERMINAL_REFUSED,
                )
            )
            state.results[root_uri] = terminal_result
            state.repair_chains[root_uri] = CandidateAttemptChain(
                request.component_lock.root_revision,
                terminal_attempts,
                CandidateAttemptChainDisposition.TERMINAL,
            )
            return NativeRootAcceptanceRepairHistory(
                component_revision=request.component_lock.root_revision,
                approved_authority_identity=request.component_lock.identity,
                run_owner_identity=request.run_owner_identity,
                records=tuple(state.root_repair_records),
                final_candidate_attempt_identity=terminal_attempt.identity,
                final_root_integration_identity=None,
                outcome=NativeRootAcceptanceRepairOutcome.TERMINAL,
            )
        next_repair_request = CandidateRepairRequest(
            request.component_lock.root_revision,
            attempt_index + 1,
            original_root_recipe_identity,
            tuple(item.identity for item in prior_attempts),
            diagnostic.identity,
            replacement.request.request.identity,
            replacement.workspace.allocation_identity,
        )
        state.root_repair_records.append(
            NativeRootAcceptanceRepairRecord(
                component_revision=request.component_lock.root_revision,
                attempt_index=attempt_index,
                rejected_chain_attempt_identity=chain_rejected_attempt.identity,
                rejection=rejection,
                diagnostic=diagnostic,
                replacement_repair_request=next_repair_request,
                disposition=NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION,
            )
        )
        if self.checkpoint_recorder is not None:
            self.checkpoint_recorder.start_replacement(
                request.execution_plan.identity, request.component_lock.root_revision
            )
        provider_arts, package_arts = self._artifact_inputs(request, state, root_uri)
        (
            rep_generation,
            rep_plan,
            rep_result,
            rep_prepared,
            rep_chain,
        ) = self._run_complete_node(
            request.execution_plan,
            request.generation_plans[root_uri],
            replacement,
            None,
            None,
            None,
            provider_arts,
            package_arts,
            True,
            None,
            partial(self._artifact_inputs, request, state, root_uri),
            partial(self._execution_inputs, request, state, root_uri)
            if request.scoped_execution
            else None,
            partial(self._accepted_build_providers, request, state, root_uri),
            original_prepared=request.nodes[root_uri],
            initial_attempts=prior_attempts,
            initial_repair_request=next_repair_request,
        )
        state.generated[root_uri] = rep_generation
        if rep_plan is not None:
            state.planned[root_uri] = rep_plan
        else:
            state.planned.pop(root_uri, None)
        state.results[root_uri] = rep_result
        state.evidence_nodes[root_uri] = rep_prepared
        if rep_chain is not None:
            state.repair_chains[root_uri] = rep_chain
        project_plan = self._current_project_plan(request, state)
        if (
            rep_result.failure_code is not None
            or rep_result.acceptance_identity is None
            or project_plan is None
        ):
            rep_failure = rep_result.failure_evidence
            if rep_failure is not None and rep_result.source_output is not None:
                try:
                    failed_stage = StandardLifecycleStage(rep_failure.phase.value)
                except ValueError:
                    failed_stage = None
                if failed_stage is not None:
                    self._record_stage(
                        request.execution_plan,
                        request.generation_plans[root_uri],
                        rep_prepared,
                        rep_result.source_output,
                        failed_stage,
                        rep_failure.subject_identity,
                        failure_code=rep_failure.code,
                    )
            final_chain = state.repair_chains[root_uri]
            outcome = (
                NativeRootAcceptanceRepairOutcome.EXHAUSTED
                if final_chain.disposition is CandidateAttemptChainDisposition.EXHAUSTED
                else NativeRootAcceptanceRepairOutcome.TERMINAL
            )
            return NativeRootAcceptanceRepairHistory(
                component_revision=request.component_lock.root_revision,
                approved_authority_identity=request.component_lock.identity,
                run_owner_identity=request.run_owner_identity,
                records=tuple(state.root_repair_records),
                final_candidate_attempt_identity=final_chain.attempts[-1].identity,
                final_root_integration_identity=None,
                outcome=outcome,
            )
        if self.component_linker is not None:
            assert rep_plan is not None
            assert rep_result.acceptance_evidence is not None
            self.component_linker.link(rep_plan, rep_result.acceptance_evidence)
        return None

    def _run_root_integration_and_repair(
        self,
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
    ) -> tuple[
        StandardRootIntegrationEvidence | None,
        NativeRootAcceptanceRepairHistory | None,
    ]:
        project_plan = self._current_project_plan(request, state)
        if project_plan is None:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.project_plan_incomplete",
                "root integration requires every exact Component build plan",
            )
        if self.component_linker is not None and set(state.linked) != request.expected:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.links_incomplete",
                "project assembly requires every Component LINK result",
            )
        from .release_artifacts import plan_standard_assembly_dependencies

        root_uri = request.component_lock.root_revision.uri
        held_non_root_results = {
            uri: state.results[uri] for uri in request.expected if uri != root_uri
        }
        original_root_recipe_identity = _prepared_identity(
            getattr(request.nodes[root_uri].recipe, "identity", None),
            "prepared recipe identity",
        )

        while True:
            if {
                uri: state.results[uri] for uri in request.expected if uri != root_uri
            } != held_non_root_results:
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.held_dependencies_changed",
                    "immutable held dependencies changed during root continuation",
                )
            project_plan = self._current_project_plan(request, state)
            assert project_plan is not None
            ordered = tuple(state.results[uri] for uri in sorted(state.results))
            artifact_graph, link_plan = (
                self.artifact_assembler.assemble_project_artifacts(
                    request.component_lock,
                    request.execution_plan,
                    project_plan,
                    ordered,
                )
            )
            if not isinstance(artifact_graph, ArtifactBuildGraph) or not isinstance(
                link_plan, ExactLinkPlan
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.artifact_assembly_invalid",
                    "project artifact assembly must return a typed graph and link plan",
                )
            if link_plan not in artifact_graph.link_plans:
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.artifact_link_mismatch",
                    "project link plan must belong to the exact artifact graph",
                )
            if (
                artifact_graph.assembly_dependencies
                != plan_standard_assembly_dependencies(request.execution_plan, ordered)
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.assembly_dependencies_mismatch",
                    "artifact graph must bind exact locked late dependencies "
                    "and accepted providers",
                )
            package_plan, package_result = self.package_creator.create_project_package(
                request.component_lock,
                request.execution_plan,
                project_plan,
                artifact_graph,
                link_plan,
            )
            if not isinstance(package_plan, PackagePlan) or not isinstance(
                package_result, PackageResult
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.package_creation_invalid",
                    "project package creation must return a typed plan and result",
                )
            if (
                package_plan.component_lock_identity != request.component_lock.identity
                or package_plan.artifact_graph_identity != artifact_graph.identity
                or package_plan.link_plan_identity != link_plan.identity
                or package_result.package_plan_identity != package_plan.identity
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.package_creation_mismatch",
                    "project package must bind the exact lock, graph, link, and plan",
                )
            if self.project_finalizer is not None:
                root_integration = self.project_finalizer.finalize(
                    request.component_lock,
                    project_plan,
                    artifact_graph,
                    package_plan,
                    package_result,
                )
                if not isinstance(root_integration, StandardRootIntegrationEvidence):
                    raise StandardProjectLifecycleError(
                        "standard_lifecycle.finalization_invalid",
                        "project finalizer must return typed verified root evidence",
                    )
                if (
                    root_integration.component_lock_identity
                    != request.component_lock.identity
                    or root_integration.execution_plan_identity
                    != request.execution_plan.identity
                    or root_integration.project_build_plan_identity
                    != project_plan.identity
                    or root_integration.artifact_graph != artifact_graph
                    or root_integration.link_plan != link_plan
                    or root_integration.package_plan != package_plan
                    or root_integration.package_result != package_result
                ):
                    raise StandardProjectLifecycleError(
                        "standard_lifecycle.finalization_mismatch",
                        "project finalization differs from exact root package custody",
                    )
                return root_integration, None
            root_test_identity = _require_identity(
                self.root_integration_tester.test_root_integration(
                    request.component_lock,
                    request.execution_plan,
                    project_plan,
                    package_plan,
                    package_result,
                ),
                "root generated integration test",
            )
            packaged_execution_identity = _require_identity(
                self.packaged_project_executor.execute_packaged_project(
                    request.component_lock,
                    request.execution_plan,
                    project_plan,
                    package_plan,
                    package_result,
                ),
                "packaged project execution",
            )
            try:
                independent_acceptance_identity = _require_identity(
                    self.independent_project_acceptor.accept_project_independently(
                        request.component_lock,
                        request.execution_plan,
                        project_plan,
                        package_plan,
                        package_result,
                        root_test_identity,
                        packaged_execution_identity,
                    ),
                    "independent project acceptance",
                )
            except Exception as exc:
                live_rejection = getattr(exc, "live_rejection", None)
                if not is_authentic_live_rejection(
                    live_rejection
                ) or not self._is_eligible_single_generated_root(request, state):
                    raise
                failed_history = self._handle_root_acceptance_rejection(
                    request,
                    state,
                    exc=exc,
                    live_rejection=live_rejection,
                    original_root_recipe_identity=original_root_recipe_identity,
                    artifact_graph=artifact_graph,
                    link_plan=link_plan,
                    package_plan=package_plan,
                    package_result=package_result,
                )
                if failed_history is not None:
                    return None, failed_history
                continue
            root_integration = StandardRootIntegrationEvidence(
                request.component_lock.identity,
                request.execution_plan.identity,
                project_plan.identity,
                artifact_graph,
                link_plan,
                package_plan,
                package_result,
                root_test_identity,
                packaged_execution_identity,
                independent_acceptance_identity,
            )
            return root_integration, None

    def _publish_accepted_source_caches(
        self,
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
    ) -> bool:
        """Publish accepted cache misses; return True if all publications succeeded."""
        publication_failed = False
        for uri in sorted(state.results):
            if (
                uri in request.input_membership_identities
                and uri not in request.regenerate
            ):
                continue
            result = state.results[uri]
            membership = result.source_cache_membership
            if membership is None or result.source_output is None:
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.cache_publication_candidate_missing",
                    "project-accepted cache miss requires its exact accepted source",
                )
            try:
                publication_identity = self._publish_accepted_result(
                    result,
                    state.planned[uri],
                    regenerate=uri in request.regenerate,
                )
                self._record_stage(
                    request.execution_plan,
                    request.generation_plans[uri],
                    state.evidence_nodes[uri],
                    result.source_output,
                    StandardLifecycleStage.SOURCE_CACHE_PUBLICATION,
                    publication_identity,
                )
                result = replace(
                    result,
                    source_cache_publication_identity=publication_identity,
                )
            except Exception as exc:
                trace_exception("source-cache publication", exc)
                failure = _failure(
                    result.component_revision,
                    StandardNodeFailurePhase.SOURCE_CACHE_PUBLICATION,
                    membership.identity,
                    exc,
                    "source-cache-publication.failed",
                )
                result = self._cancelled(
                    result.component_revision,
                    result.source_generation,
                    result.source_output,
                    result.build_plan_identity,
                    failure,
                    exports=result.exports,
                    index_identity=result.index_identity,
                    authorization_identity=result.authorization_identity,
                    build_identity=result.build_identity,
                    test_identity=result.test_identity,
                    execution_identity=result.execution_identity,
                    source_admission_identity=result.source_admission_identity,
                )
                self._record_stage(
                    request.execution_plan,
                    request.generation_plans[uri],
                    state.evidence_nodes[uri],
                    result.source_output,
                    StandardLifecycleStage.SOURCE_CACHE_PUBLICATION,
                    failure.subject_identity,
                    failure_code=failure.code,
                )
                publication_failed = True
            state.results[uri] = result
            state.repair_chains[uri] = self._rebind_attempt_chain(
                state.repair_chains[uri], result
            )
            if publication_failed:
                break
        return not publication_failed

    def _finalize_project_result(
        self,
        request: _ValidatedExecutionRequest,
        state: _LifecycleRunState,
        *,
        schedule: SourceGenerationScheduleResult,
        project_plan: StandardProjectBuildPlan,
        root_integration: StandardRootIntegrationEvidence,
        context_journals: tuple[ContentIdentity, ...],
        context_benchmarks: tuple[ComponentContextBenchmarkRecord, ...],
        context_cache_report: ForwardGenerationContextCacheReport | None,
        publication_succeeded: bool,
    ) -> StandardProjectLifecycleResult:
        ordered = tuple(state.results[uri] for uri in sorted(state.results))
        membership = assemble_standard_lifecycle_membership(
            request.execution_plan,
            ordered,
            input_membership_identities=request.input_membership_identities,
            forced_regeneration=frozenset(request.regenerate),
            source_checkpoint_reuse=frozenset(request.source_resumes),
        )
        root_uri = request.component_lock.root_revision.uri
        root_repair_history: NativeRootAcceptanceRepairHistory | None = None
        if state.root_repair_records:
            root_repair_history = NativeRootAcceptanceRepairHistory(
                component_revision=request.component_lock.root_revision,
                approved_authority_identity=request.component_lock.identity,
                run_owner_identity=request.run_owner_identity,
                records=tuple(state.root_repair_records),
                final_candidate_attempt_identity=(
                    state.repair_chains[root_uri].attempts[-1].identity
                ),
                final_root_integration_identity=(
                    root_integration.identity if publication_succeeded else None
                ),
                outcome=(
                    NativeRootAcceptanceRepairOutcome.ACCEPTED
                    if publication_succeeded
                    else NativeRootAcceptanceRepairOutcome.TERMINAL
                ),
            )
        if not publication_succeeded:
            return StandardProjectLifecycleResult(
                request.execution_plan.identity,
                request.validation,
                project_plan.identity,
                schedule,
                ordered,
                membership,
                None,
                None,
                None,
                project_plan,
                context_prompt_journal_identities=context_journals,
                context_benchmark_records=context_benchmarks,
                context_cache_report=context_cache_report,
                candidate_attempt_chains=tuple(
                    state.repair_chains[uri] for uri in sorted(state.repair_chains)
                ),
                root_acceptance_repair_history=root_repair_history,
            )
        admission = _require_identity(self.admitter.admit(ordered), "admission")
        if context_cache_report is None:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.context_evidence_required",
                "successful project admission requires durable context evidence",
            )
        aggregate_receipt = create_standard_aggregate_receipt(
            request.execution_plan,
            membership,
            admission,
            context_journals,
            tuple(item.identity for item in context_benchmarks),
            context_cache_report.identity,
            root_integration.identity,
        )
        receipt_identity = _require_identity(
            self.receipt_issuer.issue(aggregate_receipt), "receipt"
        )
        if receipt_identity != aggregate_receipt.identity:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.receipt_membership_mismatch",
                "receipt issuer returned an identity outside aggregate membership",
            )
        return StandardProjectLifecycleResult(
            request.execution_plan.identity,
            request.validation,
            project_plan.identity,
            schedule,
            ordered,
            membership,
            admission,
            aggregate_receipt,
            receipt_identity,
            project_plan,
            root_integration.identity,
            context_journals,
            context_benchmarks,
            context_cache_report,
            tuple(state.repair_chains[uri] for uri in sorted(state.repair_chains)),
            root_integration,
            root_acceptance_repair_history=root_repair_history,
        )

    def _dispatch_complete_node(
        self,
        routing: ComponentWorkerRouting,
        dispatcher: ComponentNodeDispatcher,
        request: ComponentNodeDispatchRequest,
        handoff: ComponentArtifactHandoff,
        recovery: ComponentNodeRecoveryCandidate | None,
        cancellation: ComponentNodeCancellation | None,
        execute: Callable[
            [],
            tuple[
                SourceGenerationNodeResult,
                StandardComponentBuildPlan | None,
                StandardNodeLifecycleResult,
                PreparedComponentGenerationNode[object, object],
                CandidateAttemptChain | None,
            ],
        ],
    ) -> tuple[
        SourceGenerationNodeResult,
        StandardComponentBuildPlan | None,
        StandardNodeLifecycleResult,
        PreparedComponentGenerationNode[object, object],
        CandidateAttemptChain | None,
    ]:
        """Dispatch one scheduler-owned node and admit only its correlated evidence."""

        component_revision = request.assignment.component_revision
        if recovery is None:
            outcome = dispatcher.dispatch(
                request,
                execute,
                cancellation=cancellation,
            )
        else:
            outcome = recover_component_node_result(
                routing,
                request,
                recovery,
                component_revision=component_revision,
                handoff=handoff,
            )
        return validate_component_node_outcome(
            request,
            outcome,
            component_revision=component_revision,
            handoff=handoff,
        )

    def _publish_accepted_result(
        self,
        result: StandardNodeLifecycleResult,
        plan: StandardComponentBuildPlan,
        *,
        regenerate: bool,
    ) -> ContentIdentity:
        membership = result.source_cache_membership
        if membership is None or result.source_output is None:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.cache_publication_candidate_missing",
                "cache publication requires an accepted source membership",
            )
        complete_publisher = getattr(
            self.source_cache_publisher, "publish_accepted", None
        )
        publication = None
        if callable(complete_publisher):
            evidence = (
                result.build_evidence,
                result.generated_test_evidence,
                result.execution_evidence,
                result.acceptance_evidence,
            )
            if any(item is None for item in evidence):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.cache_publication_evidence_missing",
                    "durable cache publication requires the complete typed "
                    "post-source evidence chain",
                )
            assert result.build_evidence is not None
            assert result.generated_test_evidence is not None
            assert result.execution_evidence is not None
            assert result.acceptance_evidence is not None
            if result.index_identity is None or result.authorization_identity is None:
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.cache_publication_evidence_missing",
                    "durable cache publication requires index and authorization "
                    "evidence",
                )
            publication = StandardAcceptedSourcePublication(
                result.component_revision,
                plan.identity,
                result.source_output,
                result.exports,
                result.index_identity,
                result.authorization_identity,
                membership,
                result.build_evidence,
                result.generated_test_evidence,
                result.execution_evidence,
                result.acceptance_evidence,
            )
            published = complete_publisher(publication)
        else:
            published = self.source_cache_publisher.publish(membership)
        publication_identity = _require_identity(
            published,
            "source-cache publication",
        )
        if publication_identity != membership.identity:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.cache_publication_mismatch",
                "source-cache publisher returned another membership identity",
            )
        if regenerate and publication is not None:
            retire = getattr(
                self.source_cache_publisher, "retire_prior_membership", None
            )
            if callable(retire):
                retire(publication)
        return publication_identity

    @staticmethod
    def _rebind_attempt_chain(
        chain: CandidateAttemptChain,
        result: StandardNodeLifecycleResult,
    ) -> CandidateAttemptChain:
        final = chain.attempts[-1]
        disposition = chain.disposition
        diagnostic = final.diagnostic
        attempt_disposition = final.disposition
        failure = result.failure_evidence
        if failure is not None:
            diagnostic = CandidateRepairDiagnostic(
                result.component_revision,
                failure.phase,
                failure.code,
                "project-accepted source could not be published to the cache",
                CandidateFailureClassification.TERMINAL,
                failure.identity,
            )
            attempt_disposition = CandidateAttemptDisposition.TERMINAL_REJECTED
            disposition = CandidateAttemptChainDisposition.TERMINAL
        rebound = replace(
            final,
            lifecycle_result_identity=result.identity,
            disposition=attempt_disposition,
            diagnostic=diagnostic,
        )
        return replace(
            chain,
            attempts=(*chain.attempts[:-1], rebound),
            disposition=disposition,
        )

    def _run_complete_node(self, *args, **kwargs):
        """Drive the steps inside an explicitly selected complete-node transport."""
        steps = self._run_complete_node_steps(*args, **kwargs)
        try:
            step = next(steps)
            while True:
                try:
                    value = self._run_step(step)
                except Exception as exc:
                    step = steps.throw(exc)
                else:
                    step = steps.send(value)
        except StopIteration as completed:
            return completed.value

    def _run_reserved_step(
        self, step: _LifecycleStep, reservation: ReservedLifecycleOperation
    ) -> object:
        try:
            if step.guard is not None:
                step.guard()
            return reservation.run()
        finally:
            reservation.release()

    def _run_step(self, step: _LifecycleStep) -> object:
        return step.execute()

    def _run_complete_node_steps(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        prepared: PreparedComponentGenerationNode[object, object],
        candidate: StandardNodeAcceptedCandidate | None,
        source_cache_membership: (
            StandardSourceCacheMembership | StandardSourceAdmissionMembership | None
        ),
        source_generation_resume: SourceGenerationResumeCandidate | None,
        provider_artifacts: tuple[ArtifactExport, ...],
        package_artifacts: tuple[ArtifactExport, ...],
        regenerate: bool,
        source_execution: ComponentSourceGenerationExecution | None = None,
        artifact_inputs: Callable[
            [], tuple[tuple[ArtifactExport, ...], tuple[ArtifactExport, ...]]
        ]
        | None = None,
        execution_inputs: _ExecutionInputResolver | None = None,
        accepted_build_providers: Callable[
            [], tuple[StandardComponentAcceptanceEvidence, ...]
        ]
        | None = None,
        *,
        original_prepared: PreparedComponentGenerationNode[object, object]
        | None = None,
        initial_attempts: tuple[CandidateAttempt, ...] = (),
        initial_repair_request: CandidateRepairRequest | None = None,
        must_rebuild: bool = False,
        must_retest: bool = False,
        in_invalidation_scope: bool = True,
    ) -> Generator[
        _LifecycleStep,
        object,
        tuple[
            SourceGenerationNodeResult,
            StandardComponentBuildPlan | None,
            StandardNodeLifecycleResult,
            PreparedComponentGenerationNode[object, object],
            CandidateAttemptChain | None,
        ],
    ]:
        """Run one candidate plus at most two exact, fresh replacement attempts."""

        base_prepared = prepared if original_prepared is None else original_prepared
        current = prepared
        attempts: list[CandidateAttempt] = list(initial_attempts)
        repair_request: CandidateRepairRequest | None = initial_repair_request
        original_recipe_identity = _prepared_identity(
            getattr(base_prepared.recipe, "identity", None), "prepared recipe identity"
        )
        for attempt_index in range(len(attempts), 3):
            generation, plan, result = yield from self._run_complete_node_once_steps(
                execution_plan,
                generation_plan,
                current,
                candidate if attempt_index == 0 else None,
                source_cache_membership if attempt_index == 0 else None,
                source_generation_resume if attempt_index == 0 else None,
                provider_artifacts,
                package_artifacts,
                regenerate if attempt_index == 0 else True,
                source_execution if attempt_index == 0 else None,
                artifact_inputs,
                execution_inputs,
                accepted_build_providers,
                must_rebuild=(must_rebuild if attempt_index == 0 else True),
                must_retest=(must_retest if attempt_index == 0 else True),
                in_invalidation_scope=(
                    in_invalidation_scope if attempt_index == 0 else True
                ),
            )
            if (
                result.failure_evidence is not None
                and result.failure_evidence.phase is StandardNodeFailurePhase.DEPENDENCY
            ):
                return generation, plan, result, current, None
            output = result.source_output
            if output is None:
                return generation, plan, result, current, None
            failure = result.failure_evidence
            diagnostic = None
            if failure is not None:
                if (
                    self.candidate_repair_port is None
                    or output.provenance.retained_source_identity is not None
                    or isinstance(
                        source_cache_membership, StandardSourceAdmissionMembership
                    )
                ):
                    diagnostic = CandidateRepairDiagnostic(
                        result.component_revision,
                        failure.phase,
                        failure.code,
                        f"{failure.phase.value} rejected candidate with {failure.code}",
                        CandidateFailureClassification.TERMINAL,
                        failure.identity,
                    )
                else:
                    diagnostic = self.candidate_repair_port.diagnose(failure, output)
                    if (
                        not isinstance(diagnostic, CandidateRepairDiagnostic)
                        or diagnostic.component_revision != result.component_revision
                        or diagnostic.phase is not failure.phase
                        or diagnostic.code != failure.code
                        or diagnostic.failure_evidence_identity != failure.identity
                    ):
                        raise StandardProjectLifecycleError(
                            "standard_lifecycle.repair_diagnostic_mismatch",
                            "repair port diagnostic must bind the exact rejection",
                        )
            disposition = (
                CandidateAttemptDisposition.ACCEPTED
                if failure is None
                else CandidateAttemptDisposition.RETRYABLE_REJECTED
                if diagnostic is not None
                and diagnostic.classification
                is CandidateFailureClassification.RETRYABLE
                else CandidateAttemptDisposition.TERMINAL_REJECTED
            )
            source_candidate = output.candidate
            attempt = CandidateAttempt(
                result.component_revision,
                attempt_index,
                source_candidate.source_generation_request_identity,
                output.identity,
                source_candidate.tree_identity,
                source_candidate.source_bundle_identity,
                source_candidate.workspace_allocation_identity,
                result.identity,
                tuple(item.identity for item in attempts),
                disposition,
                diagnostic,
                repair_request,
            )
            attempts.append(attempt)
            if disposition is CandidateAttemptDisposition.ACCEPTED:
                chain_disposition = CandidateAttemptChainDisposition.ACCEPTED
            elif disposition is CandidateAttemptDisposition.TERMINAL_REJECTED:
                chain_disposition = CandidateAttemptChainDisposition.TERMINAL
            elif attempt_index == 2:
                chain_disposition = CandidateAttemptChainDisposition.EXHAUSTED
            else:
                assert diagnostic is not None
                assert self.candidate_repair_port is not None
                assert failure is not None
                # Close the rejected attempt before preparing its replacement, so a
                # refused preparation still never leaves a passing stage as the head.
                try:
                    rejected_stage = StandardLifecycleStage(failure.phase.value)
                except ValueError:
                    rejected_stage = None
                if rejected_stage is not None:
                    self._record_stage(
                        execution_plan,
                        generation_plan,
                        current,
                        output,
                        rejected_stage,
                        failure.subject_identity,
                        failure_code=failure.code,
                    )
                replacement = self.candidate_repair_port.prepare_repair(
                    base_prepared,
                    diagnostic,
                    tuple(item.identity for item in attempts),
                )
                if not isinstance(replacement, PreparedComponentGenerationNode):
                    raise StandardProjectLifecycleError(
                        "standard_lifecycle.repair_preparation_invalid",
                        "repair port must return a typed prepared Component",
                    )
                validate_prepared_component_generation_node(
                    replacement, expected_plan=generation_plan
                )
                replacement_recipe_identity = _prepared_identity(
                    getattr(replacement.recipe, "identity", None),
                    "replacement recipe identity",
                )
                if (
                    replacement_recipe_identity != original_recipe_identity
                    or replacement.workspace.allocation_identity
                    in {item.workspace_allocation_identity for item in attempts}
                    or replacement.request.request.identity
                    == current.request.request.identity
                ):
                    raise StandardProjectLifecycleError(
                        "standard_lifecycle.repair_preparation_mismatch",
                        "repair must retain the recipe, bind a changed request, "
                        "and use a fresh workspace",
                    )
                repair_request = CandidateRepairRequest(
                    generation_plan.component_revision,
                    attempt_index + 1,
                    original_recipe_identity,
                    tuple(item.identity for item in attempts),
                    diagnostic.identity,
                    replacement.request.request.identity,
                    replacement.workspace.allocation_identity,
                )
                if self.checkpoint_recorder is not None:
                    self.checkpoint_recorder.start_replacement(
                        execution_plan.identity, generation_plan.component_revision
                    )
                current = replacement
                continue
            return (
                generation,
                plan,
                result,
                current,
                CandidateAttemptChain(
                    generation_plan.component_revision,
                    tuple(attempts),
                    chain_disposition,
                ),
            )
        raise AssertionError("bounded repair loop must return")

    @staticmethod
    def _source_generation_candidate(
        execution_plan,
        prepared,
        candidate,
        source_cache_membership,
        source_generation_resume,
        regenerate,
    ):
        if source_cache_membership is None and candidate is not None:
            source_cache_membership = candidate.source_cache_membership
        if regenerate:
            candidate = None
            source_cache_membership = None
            source_generation_resume = None
        generation_candidate = None
        if candidate is not None:
            generation_candidate = candidate.generation
        elif isinstance(source_cache_membership, StandardSourceAdmissionMembership):
            generation_candidate = rebind_standard_source_admission_generation(
                execution_plan, prepared, source_cache_membership
            )
            if (
                reusable_source_generation_output(
                    prepared, generation_candidate, explicitly_invalid=False
                )
                is None
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.source_admission_mismatch",
                    "verifier-admitted source cannot fall back to generation",
                )
        elif source_cache_membership is not None:
            generation_candidate = rebind_standard_source_cache_generation(
                execution_plan, prepared, source_cache_membership
            )
        elif source_generation_resume is not None:
            generation_candidate = source_generation_resume
        return generation_candidate

    def _generate_component_source(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        prepared: PreparedComponentGenerationNode[object, object],
        candidate: StandardNodeAcceptedCandidate | None,
        source_cache_membership: (
            StandardSourceCacheMembership | StandardSourceAdmissionMembership | None
        ),
        source_generation_resume: SourceGenerationResumeCandidate | None,
        regenerate: bool,
        *,
        runner: ComponentSourceGenerationRunner | None = None,
    ) -> ComponentSourceGenerationExecution:
        generation_candidate = self._source_generation_candidate(
            execution_plan,
            prepared,
            candidate,
            source_cache_membership,
            source_generation_resume,
            regenerate,
        )
        execution = execute_component_source_generation_node(
            prepared,
            candidate=generation_candidate,
            explicitly_invalid=regenerate,
            runner=self.generator if runner is None else runner,
        )
        if execution.output is not None:
            self._record_stage(
                execution_plan,
                generation_plan,
                prepared,
                execution.output,
                StandardLifecycleStage.SOURCE_GENERATION,
                execution.output.identity,
            )
        return execution

    def _run_complete_node_once_steps(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        prepared: PreparedComponentGenerationNode[object, object],
        candidate: StandardNodeAcceptedCandidate | None,
        source_cache_membership: (
            StandardSourceCacheMembership | StandardSourceAdmissionMembership | None
        ),
        source_generation_resume: SourceGenerationResumeCandidate | None,
        provider_artifacts: tuple[ArtifactExport, ...],
        package_artifacts: tuple[ArtifactExport, ...],
        regenerate: bool,
        source_execution: ComponentSourceGenerationExecution | None = None,
        artifact_inputs: Callable[
            [], tuple[tuple[ArtifactExport, ...], tuple[ArtifactExport, ...]]
        ]
        | None = None,
        execution_inputs: _ExecutionInputResolver | None = None,
        accepted_build_providers: Callable[
            [], tuple[StandardComponentAcceptanceEvidence, ...]
        ]
        | None = None,
        *,
        must_rebuild: bool = False,
        must_retest: bool = False,
        in_invalidation_scope: bool = True,
    ) -> Generator[
        _LifecycleStep,
        object,
        tuple[
            SourceGenerationNodeResult,
            StandardComponentBuildPlan | None,
            StandardNodeLifecycleResult,
        ],
    ]:
        if source_cache_membership is None and candidate is not None:
            source_cache_membership = candidate.source_cache_membership
        if regenerate:
            candidate = None
            source_cache_membership = None
            source_generation_resume = None
        if source_execution is None:

            def generate(runner=None):
                return self._generate_component_source(
                    execution_plan,
                    generation_plan,
                    prepared,
                    candidate,
                    source_cache_membership,
                    source_generation_resume,
                    regenerate,
                    runner=runner,
                )

            def reserve_generation():
                resumable = self._source_generation_candidate(
                    execution_plan,
                    prepared,
                    candidate,
                    source_cache_membership,
                    source_generation_resume,
                    regenerate,
                )
                if (
                    reusable_source_generation_output(
                        prepared, resumable, explicitly_invalid=regenerate
                    )
                    is not None
                ):
                    return _SourceGenerationReservation(generate)
                reservation = self.generator.try_reserve_generate(prepared)
                if reservation is None:
                    return None
                return _SourceGenerationReservation(
                    lambda: generate(lambda _: reservation.run()), reservation
                )

            try:
                source_execution = yield _LifecycleStep(
                    StandardLifecycleStage.SOURCE_GENERATION,
                    generate,
                    reserve=reserve_generation
                    if isinstance(self.generator, AdmittedSourceGenerator)
                    else None,
                )
            except Exception as exc:
                source_execution = ComponentSourceGenerationExecution(
                    self._failed_generation(prepared, exc), None, exc
                )
        generation = source_execution.result
        if generation.disposition in {
            SourceGenerationDisposition.FAILED,
            SourceGenerationDisposition.CANCELLED,
        }:
            failure_cause = (
                source_execution.failure_cause
                if source_execution.failure_cause is not None
                else generation.failure_code
            )
            return (
                generation,
                None,
                self._cancelled(
                    generation_plan.component_revision,
                    generation,
                    None,
                    None,
                    _failure(
                        generation_plan.component_revision,
                        StandardNodeFailurePhase.SOURCE_GENERATION,
                        generation_plan.identity,
                        failure_cause,
                        generation.failure_code or "source-generation.failed",
                    ),
                ),
            )
        output = source_execution.output
        assert output is not None
        if generation.disposition in {
            SourceGenerationDisposition.GENERATED,
            SourceGenerationDisposition.RETAINED,
        }:
            candidate = None
            source_cache_membership = None
        source_candidate = output.candidate
        source = source_candidate.tree_identity
        try:
            index = _require_identity(
                (
                    yield _LifecycleStep(
                        StandardLifecycleStage.SOURCE_INDEX,
                        lambda: self.indexer.index(
                            generation_plan.component_revision, source
                        ),
                        reserve=partial(
                            self.indexer.try_reserve_index,
                            generation_plan.component_revision,
                            source,
                        )
                        if isinstance(self.indexer, AdmittedGenerationIndexer)
                        else None,
                    )
                ),
                "source index",
            )
        except Exception as exc:
            return (
                generation,
                None,
                self._cancelled(
                    generation_plan.component_revision,
                    generation,
                    output,
                    None,
                    _failure(
                        generation_plan.component_revision,
                        StandardNodeFailurePhase.SOURCE_INDEX,
                        source_candidate.identity,
                        exc,
                        "source-index.failed",
                    ),
                ),
            )
        self._record_stage(
            execution_plan,
            generation_plan,
            prepared,
            output,
            StandardLifecycleStage.SOURCE_INDEX,
            index,
        )

        def create_intent() -> StandardComponentBuildIntent:
            nonlocal provider_artifacts, package_artifacts
            if artifact_inputs is not None:
                provider_artifacts, package_artifacts = artifact_inputs()
            return self.build_intent_factory.create(
                execution_plan,
                generation_plan,
                source_candidate,
                provider_artifacts,
                package_artifacts,
            )

        def reserve_intent():
            nonlocal provider_artifacts, package_artifacts
            if artifact_inputs is not None:
                provider_artifacts, package_artifacts = artifact_inputs()
            assert self.build_intent_dispatcher is not None
            assert accepted_build_providers is not None
            return self.build_intent_dispatcher.try_reserve_intent(
                execution_plan,
                generation_plan,
                source_candidate,
                index,
                provider_artifacts,
                package_artifacts,
                tuple(
                    receipt
                    for receipt in accepted_build_providers()
                    if receipt.component_revision
                    in {item.component_revision for item in provider_artifacts}
                ),
            )

        try:
            intent = yield _LifecycleStep(
                StandardLifecycleStage.BUILD_INTENT,
                create_intent,
                reserve=reserve_intent
                if self.build_intent_dispatcher is not None
                and accepted_build_providers is not None
                else None,
            )
            if not isinstance(intent, StandardComponentBuildIntent):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.intent_invalid",
                    "build-intent factory must return a StandardComponentBuildIntent",
                )
            if (
                intent.component_revision != generation_plan.component_revision
                or intent.source_tree_identity != source
                or intent.source_bundle_identity
                != source_candidate.source_bundle_identity
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.intent_identity_mismatch",
                    "build intent does not bind the generated Component source",
                )
            if intent.provider_artifact_identities != tuple(
                item.identity for item in provider_artifacts
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.provider_artifacts_mismatch",
                    "build intent does not bind every exact provider artifact",
                )
            if intent.package_artifact_identities != tuple(
                item.identity for item in package_artifacts
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.package_artifacts_mismatch",
                    "build intent does not bind every exact package artifact",
                )
        except Exception as exc:
            return (
                generation,
                None,
                self._cancelled(
                    generation_plan.component_revision,
                    generation,
                    output,
                    None,
                    _failure(
                        generation_plan.component_revision,
                        StandardNodeFailurePhase.DEPENDENCY
                        if isinstance(exc, StandardProjectLifecycleError)
                        and exc.code == "dependency.failed"
                        else StandardNodeFailurePhase.BUILD_INTENT,
                        source_candidate.identity,
                        exc,
                        "build-intent.failed",
                    ),
                    index_identity=index,
                ),
            )
        self._record_stage(
            execution_plan,
            generation_plan,
            prepared,
            output,
            StandardLifecycleStage.BUILD_INTENT,
            intent.identity,
        )

        try:
            authorization = yield _LifecycleStep(
                StandardLifecycleStage.BUILD_AUTHORIZATION,
                lambda: self.authorizer.authorize(intent, index),
                reserve=partial(
                    self.authorizer.try_reserve_authorization, intent, index
                )
                if isinstance(self.authorizer, AdmittedBuildAuthorizer)
                else None,
            )
            if not isinstance(authorization, StandardBuildAuthorization):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.authorization_invalid",
                    "authorizer must return a StandardBuildAuthorization",
                )
            if (
                authorization.build_intent_identity != intent.identity
                or authorization.build_request_identity != intent.build_request_identity
                or authorization.index_identity != index
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.authorization_binding_mismatch",
                    "authorization does not bind the exact intent, request, and index",
                )
            authorization.grant.require_valid(
                intent.build_request,
                now=self.clock(),
            )
        except Exception as exc:
            return (
                generation,
                None,
                self._cancelled(
                    generation_plan.component_revision,
                    generation,
                    output,
                    None,
                    _failure(
                        generation_plan.component_revision,
                        StandardNodeFailurePhase.BUILD_AUTHORIZATION,
                        intent.identity,
                        exc,
                        "build-authorization.failed",
                    ),
                    index_identity=index,
                ),
            )
        self._record_stage(
            execution_plan,
            generation_plan,
            prepared,
            output,
            StandardLifecycleStage.BUILD_AUTHORIZATION,
            authorization.identity,
        )

        def require_current_authorization() -> None:
            authorization.grant.require_valid(intent.build_request, now=self.clock())

        try:
            plan = yield _LifecycleStep(
                StandardLifecycleStage.BUILD_PLAN,
                lambda: self._finalize_build_plan(intent, authorization),
                require_current_authorization,
                reserve=partial(
                    self.build_plan_finalizer.try_reserve_plan, intent, authorization
                )
                if isinstance(self.build_plan_finalizer, AdmittedBuildPlanFinalizer)
                else None,
            )
            plan = self._validate_build_plan(intent, authorization, plan)
        except Exception as exc:
            return (
                generation,
                None,
                self._cancelled(
                    generation_plan.component_revision,
                    generation,
                    output,
                    None,
                    _failure(
                        generation_plan.component_revision,
                        StandardNodeFailurePhase.BUILD_PLAN,
                        authorization.identity,
                        exc,
                        "build-plan.failed",
                    ),
                    index_identity=index,
                    authorization_identity=authorization.authorization_identity,
                ),
            )
        self._record_stage(
            execution_plan,
            generation_plan,
            prepared,
            output,
            StandardLifecycleStage.BUILD_PLAN,
            plan.identity,
        )
        if (
            candidate is not None
            and not must_rebuild
            and not must_retest
            and (execution_inputs is None or not in_invalidation_scope)
            and self._resume_matches(candidate, plan)
        ):
            return generation, plan, self._reused(plan, candidate, generation, output)
        return (
            generation,
            plan,
            (
                yield from self._run_node_steps(
                    plan,
                    source,
                    provider_artifacts,
                    generation,
                    output,
                    index,
                    authorization.authorization_identity,
                    source_cache_membership,
                    require_current_authorization,
                    lambda stage, subject: self._record_stage(
                        execution_plan,
                        generation_plan,
                        prepared,
                        output,
                        stage,
                        subject,
                    ),
                    execution_inputs,
                    accepted_build_providers,
                )
            ),
        )

    def _finalize_build_plan(
        self,
        intent: StandardComponentBuildIntent,
        authorization: StandardBuildAuthorization,
    ) -> StandardComponentBuildPlan:
        plan = self.build_plan_finalizer.finalize(intent, authorization)
        return self._validate_build_plan(intent, authorization, plan)

    @staticmethod
    def _validate_build_plan(intent, authorization, plan) -> StandardComponentBuildPlan:
        if not isinstance(plan, StandardComponentBuildPlan):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.plan_invalid",
                "build-plan finalizer must return a StandardComponentBuildPlan",
            )
        if (
            plan.component_revision != intent.component_revision
            or plan.request.source_tree_identity != intent.source_tree_identity
            or plan.provider_artifact_identities != intent.provider_artifact_identities
            or plan.package_artifact_identities != intent.package_artifact_identities
            or plan.request.authorization_identity
            != authorization.authorization_identity
        ):
            raise StandardProjectLifecycleError(
                "standard_lifecycle.plan_identity_mismatch",
                "finalized build plan does not bind its exact intent and grant",
            )
        return plan

    @staticmethod
    def _cancelled_generation(
        prepared: PreparedComponentGenerationNode[object, object],
    ) -> SourceGenerationNodeResult:
        return source_generation_terminal_result(
            prepared,
            disposition=SourceGenerationDisposition.CANCELLED,
            failure_code="dependency-failed",
        )

    @staticmethod
    def _failed_generation(
        prepared: PreparedComponentGenerationNode[object, object],
        cause: Exception,
    ) -> SourceGenerationNodeResult:
        return source_generation_terminal_result(
            prepared,
            disposition=SourceGenerationDisposition.FAILED,
            failure_code=_stable_failure_code(cause, "runner-failed"),
        )

    @staticmethod
    def _resume_matches(
        candidate: StandardNodeAcceptedCandidate, plan: StandardComponentBuildPlan
    ) -> bool:
        return (
            isinstance(candidate, StandardNodeAcceptedCandidate)
            and candidate.build_plan_identity == plan.identity
            and candidate.generation.output.candidate.tree_identity
            == plan.request.source_tree_identity
            and candidate.authorization_identity == plan.request.authorization_identity
            and _exports_satisfy_manifest(candidate.exports, plan.manifest)
            and all(
                isinstance(value, ContentIdentity)
                for value in (
                    candidate.index_identity,
                    candidate.authorization_identity,
                    candidate.build_identity,
                    candidate.test_identity,
                    candidate.execution_identity,
                    candidate.acceptance_identity,
                )
            )
        )

    @staticmethod
    def _reused(
        plan: StandardComponentBuildPlan,
        candidate: StandardNodeAcceptedCandidate,
        generation: SourceGenerationNodeResult,
        source_output: SourceGenerationRunOutput,
    ) -> StandardNodeLifecycleResult:
        return StandardNodeLifecycleResult(
            plan.component_revision,
            generation,
            source_output,
            plan.identity,
            candidate.exports,
            candidate.index_identity,
            candidate.authorization_identity,
            candidate.build_identity,
            candidate.test_identity,
            candidate.execution_identity,
            candidate.acceptance_identity,
            source_cache_membership=candidate.source_cache_membership,
        )

    @staticmethod
    def _cancelled(
        component_revision: ContentIdentity,
        generation: SourceGenerationNodeResult,
        source_output: SourceGenerationRunOutput | None,
        build_plan_identity: ContentIdentity | None,
        failure: StandardNodeFailureEvidence,
        *,
        exports: tuple[ArtifactExport, ...] = (),
        index_identity: ContentIdentity | None = None,
        authorization_identity: ContentIdentity | None = None,
        build_identity: ContentIdentity | None = None,
        test_identity: ContentIdentity | None = None,
        execution_identity: ContentIdentity | None = None,
        source_admission_identity: ContentIdentity | None = None,
    ) -> StandardNodeLifecycleResult:
        return StandardNodeLifecycleResult(
            component_revision,
            generation,
            source_output,
            build_plan_identity,
            exports,
            index_identity,
            authorization_identity,
            build_identity,
            test_identity,
            execution_identity,
            None,
            failure.code,
            failure_evidence=failure,
            source_admission_identity=source_admission_identity,
        )

    def _run_node_steps(
        self,
        plan: StandardComponentBuildPlan,
        source: ContentIdentity | None,
        provider_artifacts: tuple[ArtifactExport, ...],
        source_generation: SourceGenerationNodeResult,
        source_output: SourceGenerationRunOutput,
        index: ContentIdentity,
        authorization: ContentIdentity,
        source_cache_membership: (
            StandardSourceCacheMembership | StandardSourceAdmissionMembership | None
        ),
        require_current_authorization: Callable[[], None],
        record_stage: Callable[[StandardLifecycleStage, ContentIdentity], None],
        execution_inputs: _ExecutionInputResolver | None = None,
        accepted_build_providers: Callable[
            [], tuple[StandardComponentAcceptanceEvidence, ...]
        ]
        | None = None,
    ) -> Generator[_LifecycleStep, object, StandardNodeLifecycleResult]:
        source_admission_identity = (
            source_cache_membership.identity
            if isinstance(source_cache_membership, StandardSourceAdmissionMembership)
            else None
        )
        if source != plan.request.source_tree_identity:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.source_identity_mismatch",
                "generated source does not match the typed composite build request",
            )
        if authorization != plan.request.authorization_identity:
            raise StandardProjectLifecycleError(
                "standard_lifecycle.authorization_identity_mismatch",
                "authorization does not match the composite build request",
            )
        try:
            if isinstance(self.builder, BuildProviderEvidenceReceiver):
                require_current_authorization()
                self.builder.retain_build_provider_evidence(
                    plan, accepted_build_providers() if accepted_build_providers else ()
                )
            build = yield _LifecycleStep(
                StandardLifecycleStage.BUILD,
                lambda: self.builder.build(plan, provider_artifacts),
                require_current_authorization,
                reserve=partial(
                    self.builder.try_reserve_build, plan, provider_artifacts
                )
                if isinstance(self.builder, AdmittedComponentBuilder)
                else None,
            )
            if not isinstance(build, StandardBuildOutput):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.build_output_invalid",
                    "builder must return a StandardBuildOutput",
                )
            if not _exports_satisfy_manifest(build.exports, plan.manifest):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.exports_mismatch",
                    "realized builder outputs differ from declared Component exports",
                )
            _require_identity(build.build_identity, "build")
        except Exception as exc:
            trace_exception("component build", exc)
            return self._cancelled(
                plan.component_revision,
                source_generation,
                source_output,
                plan.identity,
                _failure(
                    plan.component_revision,
                    StandardNodeFailurePhase.BUILD,
                    plan.identity,
                    exc,
                    "build.failed",
                ),
                index_identity=index,
                authorization_identity=authorization,
                source_admission_identity=source_admission_identity,
            )
        record_stage(StandardLifecycleStage.BUILD, build.build_identity)
        try:
            raw_test = yield _LifecycleStep(
                StandardLifecycleStage.TEST,
                lambda: self.tester.test(plan, build.exports),
                require_current_authorization,
                reserve=partial(self.tester.try_reserve_test, plan, build.exports)
                if isinstance(self.tester, AdmittedComponentTester)
                else None,
            )
            generated_test_evidence = (
                raw_test
                if isinstance(raw_test, StandardGeneratedTestExecutionEvidence)
                else None
            )
            if build.evidence is not None and (
                generated_test_evidence is None
                or generated_test_evidence.build_evidence_identity
                != build.evidence.identity
                or generated_test_evidence.export_identities
                != build.evidence.export_identities
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.generated_test_evidence_mismatch",
                    "strict builds require generated-test evidence for the exact build",
                )
            test = _require_identity(
                raw_test.identity if generated_test_evidence is not None else raw_test,
                "test",
            )
        except Exception as exc:
            return self._cancelled(
                plan.component_revision,
                source_generation,
                source_output,
                plan.identity,
                _failure(
                    plan.component_revision,
                    StandardNodeFailurePhase.TEST,
                    plan.identity,
                    exc,
                    "test.failed",
                ),
                exports=build.exports,
                index_identity=index,
                authorization_identity=authorization,
                build_identity=build.build_identity,
                source_admission_identity=source_admission_identity,
            )
        record_stage(StandardLifecycleStage.TEST, test)
        execution_providers = provider_artifacts

        def current_execution_scope():
            nonlocal execution_providers
            if execution_inputs is None:
                return None
            scope, execution_providers = execution_inputs(plan, build.exports)
            return scope

        def execute_current():
            scope = current_execution_scope()
            if scope is None:
                return self.executor.execute(plan, build.exports)
            return self.executor.execute_scoped(
                plan, build.exports, scope, execution_providers
            )

        def reserve_execution():
            scope = current_execution_scope()
            return self.executor.try_reserve_execute(
                plan, build.exports, scope, execution_providers
            )

        try:
            raw_execution = yield _LifecycleStep(
                StandardLifecycleStage.EXECUTE,
                execute_current,
                require_current_authorization,
                reserve=reserve_execution
                if isinstance(self.executor, AdmittedComponentExecutor)
                else None,
            )
            # Reservations replace operation(), so admission must apply equally
            # to local and reserved execution, against the current runtime scope.
            if execution_inputs is not None:
                scope = current_execution_scope()
                if (
                    not isinstance(raw_execution, StandardExecutionEvidence)
                    or raw_execution.execution_authority is None
                    or raw_execution.execution_authority.input_scope != scope
                    or raw_execution.execution_authority.source_tree_identity
                    != plan.request.source_tree_identity
                ):
                    raise StandardProjectLifecycleError(
                        "standard_lifecycle.execution_scope_mismatch",
                        "execution must bind the current admitted runtime scope",
                    )
                raw_execution.require_authorized(now=self.clock())
            execution_evidence = (
                raw_execution
                if isinstance(raw_execution, StandardExecutionEvidence)
                else None
            )
            if build.evidence is not None and (
                execution_evidence is None
                or execution_evidence.build_evidence_identity != build.evidence.identity
                or execution_evidence.export_identities
                != build.evidence.export_identities
                or execution_evidence.provider_artifact_identities
                != tuple(item.identity for item in execution_providers)
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.execution_evidence_mismatch",
                    "strict builds require execution evidence for the exact build "
                    "and provider inputs",
                )
            execution = _require_identity(
                (
                    raw_execution.identity
                    if execution_evidence is not None
                    else raw_execution
                ),
                "execution",
            )
        except Exception as exc:
            return self._cancelled(
                plan.component_revision,
                source_generation,
                source_output,
                plan.identity,
                _failure(
                    plan.component_revision,
                    StandardNodeFailurePhase.EXECUTE,
                    plan.identity,
                    exc,
                    "execute.failed",
                ),
                exports=build.exports,
                index_identity=index,
                authorization_identity=authorization,
                build_identity=build.build_identity,
                test_identity=test,
                source_admission_identity=source_admission_identity,
            )
        record_stage(StandardLifecycleStage.EXECUTE, execution)

        def accept_candidate():
            raw = self.acceptor.accept(plan, test, execution)
            verifier = self.generated_candidate_verifier
            if (
                verifier is not None
                and source_generation.disposition
                is SourceGenerationDisposition.GENERATED
                and source_output.provenance.retained_source_identity is None
                and source_cache_membership is None
                and not isinstance(self.acceptor, AdmittedComponentAcceptor)
            ):
                if not isinstance(raw, StandardComponentAcceptanceEvidence):
                    raise StandardProjectLifecycleError(
                        "standard_lifecycle.candidate_verification_evidence_missing",
                        "native candidate verification requires strict stage evidence",
                    )
                failure = verifier.verify(plan, source_output, raw)
                if failure is not None:
                    if (
                        not isinstance(failure, StandardNodeFailureEvidence)
                        or failure.component_revision != plan.component_revision
                        or failure.phase is not StandardNodeFailurePhase.ACCEPT
                    ):
                        raise StandardProjectLifecycleError(
                            "standard_lifecycle.candidate_verification_failure_invalid",
                            "native candidate rejection must bind its exact Component",
                        )
                    raise _GeneratedCandidateRejected(failure)
            return raw

        try:
            raw_acceptance = yield _LifecycleStep(
                StandardLifecycleStage.ACCEPT,
                accept_candidate,
                require_current_authorization,
                reserve=(
                    lambda: self.acceptor.try_reserve_accept(plan, test, execution)
                )
                if isinstance(self.acceptor, AdmittedComponentAcceptor)
                else None,
            )
            acceptance_evidence = (
                raw_acceptance
                if isinstance(raw_acceptance, StandardComponentAcceptanceEvidence)
                else None
            )
            if build.evidence is not None and (
                acceptance_evidence is None
                or acceptance_evidence.source_generation_identity
                != source_output.identity
                or acceptance_evidence.build != build.evidence
                or acceptance_evidence.generated_tests != generated_test_evidence
                or acceptance_evidence.execution != execution_evidence
            ):
                raise StandardProjectLifecycleError(
                    "standard_lifecycle.acceptance_evidence_mismatch",
                    "strict builds require acceptance of the exact source and stages",
                )
            acceptance = _require_identity(
                (
                    raw_acceptance.identity
                    if acceptance_evidence is not None
                    else raw_acceptance
                ),
                "acceptance",
            )
        except Exception as exc:
            return self._cancelled(
                plan.component_revision,
                source_generation,
                source_output,
                plan.identity,
                exc.failure
                if isinstance(exc, _GeneratedCandidateRejected)
                else _failure(
                    plan.component_revision,
                    StandardNodeFailurePhase.ACCEPT,
                    plan.identity,
                    exc,
                    "accept.failed",
                ),
                exports=build.exports,
                index_identity=index,
                authorization_identity=authorization,
                build_identity=build.build_identity,
                test_identity=test,
                execution_identity=execution,
                source_admission_identity=source_admission_identity,
            )
        record_stage(StandardLifecycleStage.ACCEPT, acceptance)
        current_membership = StandardSourceCacheMembership(
            plan.component_revision,
            source_generation.generation_key_identity,
            SourceGenerationResumeCandidate(
                source_output,
                source_output.identity,
                source_generation.complexity_budget_identity,
                source_generation.complexity_decision_identity,
            ),
            acceptance,
        )
        return StandardNodeLifecycleResult(
            plan.component_revision,
            source_generation,
            source_output,
            plan.identity,
            build.exports,
            index,
            authorization,
            build.build_identity,
            test,
            execution,
            acceptance,
            source_cache_membership=current_membership,
            build_evidence=build.evidence,
            generated_test_evidence=generated_test_evidence,
            execution_evidence=execution_evidence,
            acceptance_evidence=acceptance_evidence,
            source_admission_identity=source_admission_identity,
        )


__all__ = [
    "AcceptedSourceCachePublisher",
    "CompleteAcceptedSourceCachePublisher",
    "StandardLifecycleCheckpointRecorder",
    "BuildAuthorizer",
    "ComponentBuildIntentFactory",
    "ComponentBuildPlanFinalizer",
    "ComponentAcceptor",
    "ComponentBuilder",
    "ComponentExecutor",
    "ComponentTester",
    "GenerationIndexer",
    "ProjectAdmitter",
    "ProjectReceiptIssuer",
    "ProjectValidator",
    "StandardComponentBuildPlan",
    "StandardBuildOutput",
    "StandardBuildAuthorization",
    "StandardComponentBuildIntent",
    "StandardNodeAcceptedCandidate",
    "StandardAcceptedSourcePublication",
    "StandardNodeLifecycleResult",
    "StandardProjectBuildPlan",
    "StandardProjectLifecycleError",
    "StandardProjectLifecycleResult",
    "StandardProjectLifecycleService",
    "StandardSourceCacheMembership",
    "rebind_standard_source_admission_generation",
    "rebind_standard_source_cache_generation",
]
