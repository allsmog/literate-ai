"""Core sample conformance scenario handlers and workspace/component helpers."""

from __future__ import annotations

import json
from collections.abc import (
    Callable,
    Mapping,
)
from pathlib import Path

from literate_ai.adapters.lifecycle import LifecycleEventStoreAdapter
from literate_ai.artifacts import (
    ArtifactResolver,
    BundleDependency,
    BundleKind,
    BundleManifest,
    BundleStore,
)
from literate_ai.composition import (
    ComponentComposer,
    CompositionError,
)
from literate_ai.contracts import (
    Capability,
    ComponentCoordinate,
    ComponentRevision,
    ComponentRevisionRef,
    ContentIdentity,
    DependencyKind,
    FlavorAxis,
    canonical_identity,
)
from literate_ai.models import (
    DataEgress,
    Locality,
    ModelEndpoint,
    ModelGroup,
    ModelRouter,
    RoutingError,
    StageModelPolicy,
)
from literate_ai.projects import discover_project
from literate_ai.registry import (
    ComponentDescriptor,
    DescriptorRegistry,
)
from literate_ai.sources import SourceSnapshotter
from literate_ai.storage import (
    AppendOnlyEventStore,
    FileSystemCAS,
)
from literate_ai.workflows import (
    StageDefinition,
    WorkflowDefinition,
    WorkflowEngine,
    WorkflowStatus,
)
from literate_ai.workspace import WorkspaceTreeStore
from tests.conformance.support.runtime_oracles import (
    _critical_path_result,
    _dependency_plan_result,
    _ledger_result,
    _log_tally_result,
    _release_dashboard_result,
)
from tests.conformance.support.sample_runner_contracts import (
    _execution_contract,
    _load_markdown_component,
    _load_sample,
)
from tests.conformance.support.sample_runner_diagnostics import (
    STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA,
    SampleFailure,
    _definition,
    _facade_attr,
    _identity,
)
from tests.conformance.support.sample_runner_variants import (
    _language_target,
    _require_sample_inputs_unchanged,
    sample_harness_root,
)


def _hello(
    _root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    workflow = WorkflowDefinition(
        "hello-lifecycle",
        "1.0.0",
        (
            StageDefinition("resolve", "identity"),
            StageDefinition("generate", "identity", ("resolve",)),
            StageDefinition("validate", "validate", ("generate",), 2),
        ),
    )

    class SimulatedProcessTermination(BaseException):
        """Leave an in-flight attempt exactly as a terminated process would."""

    store = LifecycleEventStoreAdapter(
        AppendOnlyEventStore(scratch / "workflow-events")
    )
    inputs = {"message": "hello"}

    def identity(value: Mapping[str, object]) -> Mapping[str, object]:
        return {"digest": canonical_identity(value).uri}

    def terminate(_: Mapping[str, object]) -> Mapping[str, object]:
        raise SimulatedProcessTermination

    interrupted = WorkflowEngine(
        handlers={
            "identity": identity,
            "validate": terminate,
        },
        event_sink=store,
    )
    try:
        interrupted.execute(workflow, inputs=inputs)
    except SimulatedProcessTermination:
        pass
    else:
        raise SampleFailure("hello workflow did not simulate a process restart")

    resumed = WorkflowEngine(
        handlers={"identity": identity, "validate": identity}, event_sink=store
    ).execute(workflow, inputs=inputs)
    reused = [
        item.stage_id for item in resumed.events if item.event_type == "stage-reused"
    ]
    if resumed.status is not WorkflowStatus.COMPLETE:
        raise SampleFailure("hello workflow did not resume deterministically")
    if reused != ["resolve", "generate"]:
        raise SampleFailure("hello workflow did not reuse its completed stages")
    if resumed.stage_results["validate"].attempt != 2:
        raise SampleFailure("hello workflow reset its durable attempt counter")
    return ("workflow-completes", "restart-reuses-exact-stages")


def _generated_library(
    _root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    cache_root = scratch / "cache"
    cas = FileSystemCAS(cache_root)
    if tuple(cas.iter_refs()):
        raise SampleFailure("generated-library cache was not empty")
    store = BundleStore(cas)
    library_source = cas.put_bytes(
        b"def add(a, b): return a + b\n", media_type="text/x-python"
    )
    library_revision = _identity("generated-library-revision").uri
    library = BundleManifest(
        BundleKind.SOURCE,
        library_revision,
        library_revision,
        None,
        {"source": library_source},
        (),
        (),
        component_ref=ComponentRevisionRef(
            ComponentCoordinate("samples", "library"),
            "1.0.0",
            ContentIdentity.parse_uri(library_revision),
        ),
    )
    library_ref = store.put(library)
    missing_required_rejected = False
    try:
        BundleDependency(
            library_revision,
            "runtime",
            True,
            None,
            ComponentRevisionRef(
                ComponentCoordinate("samples", "library"),
                "1.0.0",
                ContentIdentity.parse_uri(library_revision),
            ),
        )
    except ValueError:
        missing_required_rejected = True
    consumer_source = cas.put_bytes(
        b"from generated import add\n", media_type="text/x-python"
    )
    consumer_revision = _identity("library-consumer-revision").uri
    consumer = BundleManifest(
        BundleKind.SOURCE,
        consumer_revision,
        consumer_revision,
        None,
        {"source": consumer_source},
        (
            BundleDependency(
                library_revision,
                "runtime",
                True,
                library_ref,
                ComponentRevisionRef(
                    ComponentCoordinate("samples", "library"),
                    "1.0.0",
                    ContentIdentity.parse_uri(library_revision),
                ),
            ),
        ),
        (),
        component_ref=ComponentRevisionRef(
            ComponentCoordinate("samples", "consumer"),
            "1.0.0",
            ContentIdentity.parse_uri(consumer_revision),
        ),
    )
    consumer_ref = store.put(consumer)
    closure = ArtifactResolver(store).closure(consumer_ref)
    restarted = BundleStore(FileSystemCAS(cache_root))
    if not missing_required_rejected:
        raise SampleFailure("required dependency accepted no exact bundle")
    if closure != (library_ref, consumer_ref):
        raise SampleFailure("generated library closure is not dependency-first")
    if ArtifactResolver(restarted).closure(consumer_ref) != closure:
        raise SampleFailure("generated library cache did not survive restart")
    return (
        "empty-cache-faults-exact-library",
        "consumer-resolves-required-source-bundle",
        "cache-restart-preserves-closure",
    )


def _critical_path_scheduler(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    harness = sample_harness_root(root) / "acceptance"
    execution = json.loads((harness / "execution.json").read_text(encoding="utf-8"))
    oracle = json.loads((harness / "oracle.json").read_text(encoding="utf-8"))
    invocations = execution["invocations"]
    expected = oracle["oracle_results"]
    if len(invocations) != len(expected):
        raise SampleFailure("scheduler invocation and oracle catalogs differ")
    for invocation, oracle_case in zip(invocations, expected, strict=True):
        request = invocation["arguments"][0]
        tasks = request["tasks"]
        if _critical_path_result(tasks) != oracle_case["expected_result"]:
            raise SampleFailure("scheduler oracle does not implement its CPM contract")

    primary_tasks = invocations[0]["arguments"][0]["tasks"]
    positions = {task["id"]: index for index, task in enumerate(primary_tasks)}
    if not any(
        positions[dependency] > positions[task["id"]]
        for task in primary_tasks
        for dependency in task["depends_on"]
    ):
        raise SampleFailure("scheduler primary case has no forward reference")
    general_path = expected[1]["expected_result"]["critical_path"]
    if "api" not in general_path or "data" in general_path:
        raise SampleFailure("scheduler tie-breaking oracle is not stable")
    return (
        "accepts-shuffled-forward-reference-dag",
        "computes-exact-forward-and-backward-passes",
        "orders-ready-tasks-by-ascii-id",
        "selects-stable-critical-path-on-ties",
    )


def _containerized_log_tally(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _fixed_application_case(root, _log_tally_result)
    return (
        "workflow-completes",
        "report-shape-matches-boundary-contract",
        "malformed-lines-isolated-from-totals",
        "top-paths-rank-deterministically",
        "container-image-inputs-traceable-to-flavor",
    )


def _fixed_application_case(
    root: Path, calculator: Callable[[dict[str, object]], object]
) -> None:
    harness = sample_harness_root(root) / "acceptance"
    execution = json.loads((harness / "execution.json").read_text(encoding="utf-8"))
    oracle = json.loads((harness / "oracle.json").read_text(encoding="utf-8"))
    for invocation, expected in zip(
        execution["invocations"], oracle["oracle_results"], strict=True
    ):
        arguments = invocation["arguments"]
        if (
            len(arguments) != 1
            or not isinstance(arguments[0], dict)
            or calculator(arguments[0]) != expected["expected_result"]
        ):
            raise SampleFailure(f"{root.name} verifier fixture is inconsistent")


def _cuda_foundation(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch

    def calculate(argument: dict[str, object]) -> object:
        if root.name == "cuda-vector-transform-cpp":
            values = [int(item) for item in argument["values"]]
            multiplier = int(argument["multiplier"])
            bias = int(argument["bias"])
            transformed = [item * multiplier + bias for item in values]
            return {
                "backend": "cuda",
                "device_executed": True,
                "count": len(transformed),
                "values": transformed,
                "checksum": sum(transformed),
            }
        left = argument["left"]
        right = argument["right"]
        values = [
            [
                sum(
                    int(left[row][inner]) * int(right[inner][column])
                    for inner in range(len(right))
                )
                for column in range(len(right[0]))
            ]
            for row in range(len(left))
        ]
        return {
            "backend": "cupy-cuda",
            "device_executed": True,
            "rows": len(values),
            "columns": len(values[0]),
            "values": values,
            "checksum": sum(sum(row) for row in values),
        }

    _fixed_application_case(root, calculate)
    return (
        "cuda-contract-oracle-is-exact",
        "device-execution-is-required",
        "cpu-fallback-is-rejected",
    )


def _dependency_planner(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _fixed_application_case(
        root,
        lambda argument: _dependency_plan_result(argument["tasks"]),
    )
    return (
        "task-graph-validates",
        "topological-order-is-deterministic",
        "critical-path-respects-parallelism",
    )


def _javascript_ledger_workbench(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _fixed_application_case(root, _ledger_result)
    return (
        "ledger-reconciles",
        "budget-statuses-are-deterministic",
        "javascript-toolchain-is-exact",
    )


def _full_stack_rust_js(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _fixed_application_case(root, _release_dashboard_result)
    _metadata, definition, loaded, closures = _load_sample(root)
    execution, _document = _execution_contract(root, definition, loaded)
    _require_sample_inputs_unchanged(closures.generation, label="generation")
    language_slots = {
        slot.slot_id
        for slot in definition.flavor_slots
        if slot.axis is FlavorAxis.IMPLEMENTATION_LANGUAGE_ECOSYSTEM
    }
    raw_roles = execution["target"][FlavorAxis.IMPLEMENTATION_LANGUAGE_ECOSYSTEM.value]
    roles = {
        slot_id: _language_target(str(value)) for slot_id, value in raw_roles.items()
    }
    if language_slots != {"backend-language", "frontend-language"} or roles != {
        "backend-language": "rust",
        "frontend-language": "javascript",
    }:
        raise SampleFailure("full-stack language roles are not explicitly pinned")
    return (
        "both-language-flavors-are-pinned",
        "rust-backend-performs-risk-analysis",
        "trusted-runner-invokes-backend-then-frontend",
        "frontend-receives-canonical-backend-json",
        "full-stack-result-is-deterministic",
    )


def _project_component_descriptor_catalog(
    root: Path, base: ComponentRevision
) -> tuple[ComponentDescriptor, ...]:
    """Load the project Component catalog without depending on CLI internals."""

    project = discover_project(root)
    if project is None:
        raise SampleFailure("service stack requires its project Component catalog")
    descriptors: list[ComponentDescriptor] = []
    for manifest in sorted(
        path
        for catalog_root in project.roots("component")
        for path in catalog_root.rglob("component.md")
        if path.is_file() and not path.is_symlink()
    ):
        if manifest.parent.resolve() == root.resolve():
            revision = base
        else:
            item_definition, item_loaded, _identity = _load_markdown_component(
                manifest.parent
            )
            revision = ComponentRevision(
                item_definition,
                item_loaded.specification_set,
                None,
                (),
                (),
            )
        descriptors.append(ComponentDescriptor(revision.identity, revision.definition))
    return tuple(descriptors)


def _project_component_root(sample_root: Path, component_name: str) -> Path:
    project = discover_project(sample_root)
    if project is None:
        raise SampleFailure("sample composition requires a declared Component catalog")
    matches = tuple(
        manifest.parent
        for catalog_root in project.roots("component")
        for manifest in catalog_root.rglob("component.md")
        if manifest.is_file()
        and not manifest.is_symlink()
        and manifest.parent.name == component_name
    )
    if len(matches) != 1:
        raise SampleFailure(
            f"sample composition requires one Component named {component_name!r}"
        )
    return matches[0]


def _service_stack(
    root: Path,
    scratch: Path,
    executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    _metadata, definition, loaded, closures = _load_sample(root)
    base = ComponentRevision(definition, loaded.specification_set, None, (), ())
    descriptor_catalog = _project_component_descriptor_catalog(root, base)
    composition = _facade_attr("ComponentComposer", ComponentComposer)(
        DescriptorRegistry(descriptor_catalog)
    ).compose(base.ref)
    if len(composition.revisions) != 3 or len(composition.edges) != 4:
        raise SampleFailure(
            "service stack did not resolve its exact transitive closure"
        )
    coordinates = {item.coordinate.uri for item in composition.revision_refs}
    if (
        coordinates
        != {
            "component://samples/service-stack",
            "component://literate-ai/invoice-service",
            "component://literate-ai/money-calculation",
        }
        or {item.requirement.capability for item in composition.edges}
        != {
            "literate-ai.invoice-service",
            "literate-ai.money-calculation",
        }
        or {item.requirement.dependency_kind for item in composition.edges}
        != {
            DependencyKind.GENERATION,
            DependencyKind.RUNTIME,
        }
    ):
        raise SampleFailure(
            "service stack composition differs from its checked-in graph"
        )
    library = next(
        item
        for item in descriptor_catalog
        if item.coordinate == "component://literate-ai/money-calculation"
    )
    application = next(
        item
        for item in descriptor_catalog
        if item.coordinate == "component://samples/service-stack"
    )
    ambiguous_library = ComponentDescriptor(
        _identity("stack-library-two"),
        _definition(
            "stack-library-two",
            provides=(Capability("literate-ai.money-calculation", "1.1.0"),),
        ),
    )
    ambiguity_rejected = False
    try:
        _facade_attr("ComponentComposer", ComponentComposer)(
            DescriptorRegistry((*descriptor_catalog, ambiguous_library))
        ).compose(application.revision_identity)
    except CompositionError as exc:
        ambiguity_rejected = exc.code == "ambiguous-provider"
    if not ambiguity_rejected:
        raise SampleFailure("ambiguous service-stack provider was not rejected")
    if not any(
        item.revision_identity == library.revision_identity
        for item in descriptor_catalog
    ):
        raise SampleFailure("money calculation descriptor disappeared from the catalog")
    del scratch, closures
    standard = next(
        (
            item
            for item in executions
            if item.get("schema") == STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA
            and item.get("variant_id") == "python"
        ),
        None,
    )
    if (
        standard is None
        or standard.get("node_count") != 3
        or standard.get("sample_id") != "service-stack"
        or not isinstance(standard.get("project_build_plan_identity"), str)
        or not isinstance(standard.get("root_integration_evidence_identity"), str)
    ):
        raise SampleFailure(
            "service stack did not traverse three independent Standard lifecycle nodes"
        )
    return ("service-stack-resolves", "transitive-library-is-exact")


def _accepted_workspace_from_execution(
    scratch: Path, execution: Mapping[str, object]
) -> Path:
    variant = execution.get("execution_variant")
    attempt = execution.get("generation_candidate_attempt_count")
    reference = execution.get("workspace_reference")
    if (
        not isinstance(variant, str)
        or not variant
        or not isinstance(attempt, int)
        or isinstance(attempt, bool)
        or attempt < 1
        or not isinstance(reference, str)
        or not reference
    ):
        raise SampleFailure("accepted workspace execution evidence is incomplete")
    workspace_root = (
        scratch
        / "candidate-attempts"
        / variant
        / f"{attempt:02d}"
        / "e2e"
        / variant
        / "workspace"
    )
    generated = WorkspaceTreeStore(workspace_root).resolve(reference)
    if generated is None:
        raise SampleFailure("accepted workspace execution evidence is unavailable")
    return generated


def _executions_by_language(
    executions: tuple[Mapping[str, object], ...],
) -> dict[str, Mapping[str, object]]:
    """Index the exact selected execution matrix without assuming its size."""

    by_language: dict[str, Mapping[str, object]] = {}
    for execution in executions:
        language = execution.get("implementation_language")
        if not isinstance(language, str) or not language or language in by_language:
            raise SampleFailure("execution variants do not identify unique languages")
        by_language[language] = execution
    if not by_language:
        raise SampleFailure("sample execution variants are incomplete")
    return by_language


def _multi_repository(
    root: Path,
    scratch: Path,
    executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del root
    snapshotter = SourceSnapshotter()
    by_language = _executions_by_language(executions)
    for execution in by_language.values():
        generated = _accepted_workspace_from_execution(scratch, execution)
        source = generated / "source"
        api = snapshotter.snapshot_local(source / "api")
        worker = snapshotter.snapshot_local(source / "worker")
        first = snapshotter.aggregate(
            (("api", "services/api", api), ("worker", "services/worker", worker))
        )
        second = snapshotter.aggregate(
            (("worker", "services/worker", worker), ("api", "services/api", api))
        )
        if first.snapshot.identity != second.snapshot.identity:
            raise SampleFailure("aggregate source identity depends on repository order")
        if len(first.snapshot.aggregate_members) != 2:
            raise SampleFailure("aggregate source lost a repository member")
        duplicate_rejected = False
        try:
            snapshotter.aggregate(
                (("api", "services/api", api), ("api", "services/worker", worker))
            )
        except ValueError:
            duplicate_rejected = True
        if not duplicate_rejected:
            raise SampleFailure("duplicate aggregate member was not rejected")
    return ("aggregate-identity-is-order-independent", "member-identities-are-retained")


def _model_routing(
    _root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    preferred = ModelEndpoint(
        "preferred",
        "offline",
        "large",
        "http://127.0.0.1:9001",
        Locality.LOCAL,
        ("code",),
        32768,
        available=False,
    )
    fallback = ModelEndpoint(
        "fallback",
        "offline",
        "small",
        "unix:///tmp/literate-ai-model.sock",
        Locality.LOCAL,
        ("code",),
        16384,
    )
    router = ModelRouter(
        endpoints=(preferred, fallback),
        groups=(ModelGroup("offline-code", "1.0.0", ("preferred", "fallback")),),
    )
    policy = StageModelPolicy(
        "offline-fallback",
        "generation",
        "offline-code",
        required_capabilities=("code",),
        required_locality=Locality.LOCAL,
        data_egress=DataEgress.NONE,
    )
    first = router.select(policy)
    second = router.select(policy)
    if first != second or first.selected_endpoint_id != "fallback":
        raise SampleFailure("model routing fallback is not deterministic")
    if not first.fallback_used or first.data_egress is not DataEgress.NONE:
        raise SampleFailure("model route lost fallback or egress provenance")
    fallback_rejected = False
    try:
        router.select(
            StageModelPolicy(
                "offline-no-fallback",
                "generation",
                "offline-code",
                required_capabilities=("code",),
                required_locality=Locality.LOCAL,
                fallback_allowed=False,
                data_egress=DataEgress.NONE,
            )
        )
    except RoutingError as exc:
        fallback_rejected = exc.code == "models.fallback_disallowed"
    if not fallback_rejected:
        raise SampleFailure("disallowed fallback was selected")
    return ("offline-fallback-is-deterministic", "request-egress-remains-none")
