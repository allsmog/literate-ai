"""Standard sample execution, native packaging, service stack, and reports."""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import (
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from pathlib import Path

from literate_ai.adapters.cache import CachedCodingCliSourceGenerator
from literate_ai.adapters.conan_packaging import (
    ConanPackageAdapter,
    ConanToolBinding,
)
from literate_ai.adapters.generation_preparation import (
    FilesystemComponentWorkspaceAllocator,
    LockedComponentModelSelectionAdapter,
    LockedComponentNodePreparationAdapter,
)
from literate_ai.adapters.intelligence import DisabledGenerationIndexer
from literate_ai.adapters.lifecycle import (
    LocalIndependentAcceptanceCase,
    LocalSourceTreeRegistry,
    LocalStandardLifecycleError,
)
from literate_ai.adapters.models import RecipeDocument
from literate_ai.adapters.packaging import (
    NpmPackageAdapter,
    WheelPackageAdapter,
    native_archive_package_plan,
    npm_archive_package_plan,
)
from literate_ai.adapters.source_generation import (
    CachedCodingCliSourceGenerationRunner,
    CodingCliSourceGenerationInvocation,
)
from literate_ai.adapters.specifications import LoadedSpecification
from literate_ai.adapters.standard_project import (
    PlannedStandardProject,
    StandardProjectExecutionRequest,
    admit_locked_authored_assets,
    assemble_filesystem_standard_project_runtime,
    project_locked_standard_toolchain_closure,
)
from literate_ai.application.standard_project_lifecycle import (
    StandardProjectLifecycleResult,
)
from literate_ai.application.standard_project_services import (
    StandardProjectApplicationService,
)
from literate_ai.application.standard_test_receipts import (
    project_standard_project_test_receipt,
)
from literate_ai.contracts import (
    ComponentChangeSurface,
    ComponentDefinition,
    ComponentInvalidationDecision,
    ComponentLock,
    ComponentRevision,
    ContentIdentity,
    FlavorAxis,
    GenerationComplexityBudget,
    ModelScopeBinding,
    ProjectTestReceipt,
    ProjectTestReceiptPolicy,
    SourceDerivationCacheKey,
    StandardLifecyclePolicy,
    canonical_identity,
)
from literate_ai.storage import FileSystemCAS
from tests.conformance.support.runtime_oracles import create_post_build_probe
from tests.conformance.support.sample_runner_contracts import (
    _execution_contract,
    _execution_variants,
    _load_markdown_component,
    _load_sample,
)
from tests.conformance.support.sample_runner_diagnostics import (
    STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA,
    SampleFailure,
    _facade_attr,
)
from tests.conformance.support.sample_runner_flavors import _SharedFlavor
from tests.conformance.support.sample_runner_planning import (
    _nvidia_stack_selection_document,
    _sample_execution_plan,
    _sample_runtime_recipe,
    discover,
)
from tests.conformance.support.sample_runner_scenarios_core import (
    _project_component_root,
)
from tests.conformance.support.sample_runner_variants import (
    _ExecutionVariant,
    _host_os,
)


@dataclass(frozen=True, slots=True)
class StandardSampleExecutionSelection:
    """One sample variant proven plannable by the public Standard service."""

    sample_id: str
    variant_id: str
    execution_service: str
    component_count: int
    dependency_edge_count: int


class _StandardSampleAuthoritySnapshot:
    def __init__(self, authority, catalog) -> None:
        self.authority = authority
        self.catalog = catalog

    def component_content(self, authoring_identity, reference):
        return self.catalog.component_content(authoring_identity, reference)

    def admit_component_asset(self, authoring_identity, asset, cas):
        return self.catalog.admit_component_asset(authoring_identity, asset, cas)

    def flavor_content(self, flavor_revision, reference):
        return self.catalog.flavor_content(flavor_revision, reference)

    def require_unchanged(self) -> None:
        self.catalog.require_unchanged()


def _locked_standard_sample_model_bindings(
    snapshot: _StandardSampleAuthoritySnapshot,
    *,
    coding_cli: str,
    pipeline_model: str | None = None,
) -> dict[str, ModelScopeBinding]:
    """Resolve sample models through the same bound adapter as production."""

    return LockedComponentModelSelectionAdapter(pipeline_model=pipeline_model).bindings(
        snapshot, coding_cli=coding_cli
    )


def _locked_standard_sample_model_identities(
    snapshot: _StandardSampleAuthoritySnapshot,
    *,
    coding_cli: str,
    pipeline_model: str | None = None,
) -> dict[str, ContentIdentity]:
    return {
        revision: binding.identity
        for revision, binding in _locked_standard_sample_model_bindings(
            snapshot,
            coding_cli=coding_cli,
            pipeline_model=pipeline_model,
        ).items()
    }


class _StandardSampleAcceptanceOracle:
    def __init__(self, sample_id: str, root_revision: ContentIdentity) -> None:
        self.sample_id = sample_id
        self.root_revision = root_revision

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(
            {
                "schema": "literate-ai/standard-sample-runtime-oracle@1",
                "sample_id": self.sample_id,
                "root_revision": self.root_revision.uri,
                "algorithm": "tests.conformance.runtime-oracles@1",
            }
        )

    def cases(self, component_lock: ComponentLock):
        if component_lock.root_revision != self.root_revision:
            raise SampleFailure("Standard sample oracle received another root")
        probe = create_post_build_probe(self.sample_id)
        return (
            LocalIndependentAcceptanceCase.create(
                probe.case_id, probe.arguments, probe.expected_result
            ),
        )


@dataclass(frozen=True, slots=True)
class ExecutedStandardSampleVariant:
    lifecycle: StandardProjectLifecycleResult
    report: Mapping[str, object]


def _standard_sample_budget() -> GenerationComplexityBudget:
    return GenerationComplexityBudget(
        max_prompt_bytes=1_000_000,
        max_estimated_tokens=250_000,
        max_document_count=100,
        max_direct_interface_bytes=100_000,
        max_dependency_fan_in=32,
        max_model_attempts=3,
        max_wall_time_ms=900_000,
        max_model_tokens=250_000,
        max_cost_microunits=100_000_000,
    )


_STANDARD_SINGLE_COMPONENT_SAMPLES = frozenset(
    {
        "critical-path-scheduler",
        "cuda-vector-transform-cpp",
        "cuda-vector-transform-python",
        "dependency-planner",
        "empty-cache-restart",
        "flavor-matrix",
        "generated-library",
        "hello-component",
        "javascript-ledger-workbench",
        "model-routing",
        "publication-import",
        "security-policies",
        "loan-risk-gate",
        "playback-controller",
    }
)


def _prepare_standard_sample_project(
    *,
    snapshot: _StandardSampleAuthoritySnapshot,
    execution_plan,
    source_root: Path,
    coding_cli: str,
    pipeline_model: str | None,
    execution_documents: tuple[RecipeDocument, ...] = (),
):
    preparation = LockedComponentNodePreparationAdapter(
        model_selector=LockedComponentModelSelectionAdapter(
            pipeline_model=pipeline_model
        ),
        coding_cli=coding_cli,
        execution_documents=execution_documents,
    )
    source_root.mkdir(parents=True, exist_ok=True)
    allocator = FilesystemComponentWorkspaceAllocator(source_root)
    return StandardProjectApplicationService.prepare(
        execution_plan,
        authority=snapshot,
        authority_lock_identity=preparation.authority_lock_identity,
        authority_guard=preparation.guard,
        node_projector=preparation.project,
        workspace_allocator=allocator.allocate,
        framework_envelope=lambda projection: projection.recipe.prompt(
            include_locked_authority_documents=False
        ).encode("utf-8"),
        budget=_standard_sample_budget(),
    )


def _standard_sample_stage_request(
    *,
    sample_root: Path,
    node,
    revision: ComponentRevision,
    source_generator,
    forbidden_acceptance_arguments: list[object] | None = None,
):
    model_plan = _sample_execution_plan(
        sample_root,
        node.definition,
        revision,
        node.recipe,
        source_generator,
    )
    prior: dict[str, object] = {
        "component_revision": node.plan.component_revision.uri,
        "recipe_identity": node.recipe.identity,
        "generation_key_identity": node.plan.generation_key.identity.uri,
        "required_entrypoints": list(node.recipe.all_required_entrypoints),
        "direct_public_interface_identities": [
            item.uri
            for item in node.plan.generation_key.direct_public_interface_identities
        ],
    }
    execution_documents = tuple(
        document
        for document in node.recipe.documents
        if document.path.startswith("execution/")
    )
    if execution_documents:
        try:
            prior["execution_context"] = {
                document.path: json.loads(document.content)
                for document in execution_documents
            }
        except json.JSONDecodeError as exc:
            raise SampleFailure("execution context document is not valid JSON") from exc
    if forbidden_acceptance_arguments is not None:
        prior["generated_test_constraints"] = {
            "must_not_reuse_acceptance_arguments": True,
            "forbidden_argument_vector_identities": [
                canonical_identity(forbidden_acceptance_arguments).uri
            ],
        }
    return model_plan, {
        "stage_id": model_plan.model_stages[-1].stage_id,
        "prior_stage_outputs": {"plan": prior},
        "input_identity": canonical_identity(prior).to_dict(),
    }


def _plan_standard_sample_derivations(
    *,
    sample_root: Path,
    sample_id: str,
    definition: ComponentDefinition,
    loaded: LoadedSpecification,
    contract: Mapping[str, object],
    variant: _ExecutionVariant,
    input_closure,
    generator: CachedCodingCliSourceGenerator,
    scratch: Path,
    pipeline_model: str | None = None,
) -> tuple[tuple[SourceDerivationCacheKey, ContentIdentity], ...]:
    """Plan the exact prepared Standard nodes that the live path executes."""

    _base, _target, _resolved, authority, catalog, _plan, _selected = (
        _sample_runtime_recipe(
            sample_root,
            definition,
            loaded.specification_set,
            contract,
            variant,
            input_closure,
        )
    )
    snapshot = _StandardSampleAuthoritySnapshot(authority, catalog)
    selection = generator.selection
    models = _locked_standard_sample_model_identities(
        snapshot,
        coding_cli=selection.name,
        pipeline_model=pipeline_model,
    )
    execution_plan = StandardProjectApplicationService.plan(
        authority.lock, model_identities=models
    )
    prepared = _prepare_standard_sample_project(
        snapshot=snapshot,
        execution_plan=execution_plan,
        source_root=scratch / "workspaces",
        coding_cli=selection.name,
        pipeline_model=pipeline_model,
    )
    invocation_arguments: dict[str, list[object]] = {}
    if sample_id == "service-stack":
        for locked_node in authority.lock.nodes:
            component_name = locked_node.revision.coordinate.name
            component_root = (
                sample_root
                if component_name == definition.coordinate.name
                else _project_component_root(sample_root, component_name)
            )
            component_definition, component_loaded, _authoring = (
                _load_markdown_component(component_root)
            )
            component_contract, _document = _execution_contract(
                component_root, component_definition, component_loaded
            )
            invocation_arguments[component_name] = component_contract["invocations"][0][
                "arguments"
            ]
    locked = {
        node.revision.identity.uri: node.revision for node in authority.lock.nodes
    }
    results = []
    for node in prepared.nodes:
        revision = locked[node.plan.component_revision.uri]
        model_plan, stage_request = _standard_sample_stage_request(
            sample_root=sample_root,
            node=node,
            revision=revision,
            source_generator=generator,
            forbidden_acceptance_arguments=(
                invocation_arguments[revision.coordinate.name]
                if sample_id == "service-stack"
                else None
            ),
        )
        results.append(
            (
                generator.derivation_cache_key(
                    node.recipe,
                    execution_plan=model_plan,
                    stage_request=stage_request,
                    bounded_prompt=node.request.prompt,
                ),
                node.recipe.component_lock_identity,
            )
        )
    return tuple(results)


def execute_standard_sample_variant(
    *,
    sample_root: Path,
    sample_id: str,
    variant: _ExecutionVariant,
    authority,
    catalog,
    source_generator,
    scratch: Path,
    object_root: Path,
    native_packages: bool = False,
    selected_flavors: Sequence[_SharedFlavor] = (),
    pipeline_model: str | None = None,
) -> ExecutedStandardSampleVariant:
    """Run one ordinary sample solely through the public production Standard path."""

    if len(authority.lock.nodes) != 1:
        raise SampleFailure(
            "generic Standard sample runner currently requires one Component"
        )
    if variant.variant_id == "rust-javascript-full-stack":
        raise SampleFailure(
            "full-stack Rust/JavaScript must be split into bounded Components"
        )
    snapshot = _StandardSampleAuthoritySnapshot(authority, catalog)
    selection = source_generator.selection
    model_bindings = _locked_standard_sample_model_bindings(
        snapshot,
        coding_cli=selection.name,
        pipeline_model=pipeline_model,
    )
    models = {
        revision: binding.identity for revision, binding in model_bindings.items()
    }
    candidate_cas = FileSystemCAS(scratch / "source-generation-cas")
    assets = admit_locked_authored_assets(snapshot, cas=candidate_cas)
    from literate_ai.application.standard_project_services import (
        StandardProjectApplicationService,
    )

    execution_plan = StandardProjectApplicationService.plan(
        authority.lock, model_identities=models, assets=assets
    )
    locked = {
        node.revision.identity.uri: node.revision for node in authority.lock.nodes
    }

    def invocation(node):
        revision = locked[node.plan.component_revision.uri]
        model_plan, request = _standard_sample_stage_request(
            sample_root=sample_root,
            node=node,
            revision=revision,
            source_generator=source_generator,
        )
        return CodingCliSourceGenerationInvocation.create(
            model_plan,
            request,
            application_root_revision_identity=authority.lock.root_revision,
            readiness_identity=canonical_identity(
                {"standard-sample-readiness": node.plan.component_revision.uri}
            ),
        )

    source_runner = CachedCodingCliSourceGenerationRunner(
        source_generator,
        cas=candidate_cas,
        invocation_provider=invocation,
        assets=assets,
    )
    source_trees = LocalSourceTreeRegistry()
    toolchain_closure = project_locked_standard_toolchain_closure(
        snapshot, execution_plan
    )
    execution_documents: tuple[RecipeDocument, ...] = ()
    if any(
        item.definition.primary_axis is FlavorAxis.ACCELERATOR
        and item.descriptor.axis_value == "nvidia-cuda"
        for item in selected_flavors
    ):
        execution_documents = (
            _facade_attr(
                "_nvidia_stack_selection_document", _nvidia_stack_selection_document
            )(variant),
        )
    runtime = assemble_filesystem_standard_project_runtime(
        generator=source_runner,
        object_root=object_root,
        toolchain_closure=toolchain_closure,
        source_trees=source_trees,
        indexer=DisabledGenerationIndexer(source_trees, artifact_root=None),
        source_cache_publisher=source_runner,
        independent_acceptance_oracle=_StandardSampleAcceptanceOracle(
            sample_id, authority.lock.root_revision
        ),
        node_preparation=LockedComponentNodePreparationAdapter(
            model_selector=LockedComponentModelSelectionAdapter(
                pipeline_model=pipeline_model
            ),
            coding_cli=selection.name,
            execution_documents=execution_documents,
        ),
    )
    revisions = tuple(
        plan.component_revision for plan in execution_plan.generation_plans
    )
    try:
        executed = runtime.execute(
            snapshot,
            StandardProjectExecutionRequest(
                PlannedStandardProject(selection, execution_plan),
                scratch / "workspaces",
                ComponentInvalidationDecision(
                    f"standard-sample-{sample_id}-{variant.variant_id}",
                    authority.lock.root_revision,
                    ComponentChangeSurface.LOCAL_AUTHORITY,
                    revisions,
                    revisions,
                    revisions,
                ),
                max_parallelism=1,
                budget=_standard_sample_budget(),
            ),
        )
    except LocalStandardLifecycleError as exc:
        raise SampleFailure(
            f"Standard sample {sample_id}/{variant.variant_id} failed: {exc}"
        ) from exc
    if not executed.lifecycle.successful:
        failures = {
            item.component_revision.uri: item.failure_code
            for item in executed.lifecycle.node_results
        }
        diagnostics = dict(runtime.lifecycle_ports.failure_diagnostics)
        for item in executed.lifecycle.node_results:
            if (failure := item.failure_evidence) is not None and failure.diagnostic:
                diagnostics[item.component_revision.uri] = failure.diagnostic
        raise SampleFailure(
            f"Standard sample {sample_id}/{variant.variant_id} lifecycle failed: "
            f"{failures!r}; diagnostics={diagnostics!r}"
        )
    report = project_standard_sample_execution_report(
        executed.lifecycle,
        component_lock=authority.lock,
        sample_id=sample_id,
        variant_id=variant.variant_id,
        model_bindings=model_bindings,
    )
    if native_packages:
        report["native_packages"] = _build_standard_sample_native_packages(
            sample_root=sample_root,
            sample_id=sample_id,
            variant_id=variant.variant_id,
            lifecycle=executed.lifecycle,
            lifecycle_ports=runtime.lifecycle_ports,
            object_root=object_root,
            selected_flavors=selected_flavors,
        )
    return ExecutedStandardSampleVariant(executed.lifecycle, report)


def _build_standard_sample_native_packages(
    *,
    sample_root: Path,
    sample_id: str,
    variant_id: str,
    lifecycle: StandardProjectLifecycleResult,
    lifecycle_ports,
    object_root: Path,
    selected_flavors: Sequence[_SharedFlavor],
) -> list[dict[str, str]]:
    """Build selected native formats from the already accepted sample closure."""

    providers = tuple(
        item.definition.coordinate.name.removeprefix("package.")
        for item in selected_flavors
        if item.definition.primary_axis is FlavorAxis.PACKAGING
    )
    if not providers:
        return []
    unsupported = sorted(set(providers) - {"pip", "conan", "npm"})
    if unsupported:
        raise SampleFailure(
            "native sample packaging is not implemented for: " + ", ".join(unsupported)
        )
    integration = lifecycle.root_integration
    if integration is None:
        raise SampleFailure("accepted sample omitted root package custody")
    custody = lifecycle_ports.project_package_custody(
        integration.package_plan, integration.package_result
    )
    root_result = next(
        item
        for item in lifecycle.node_results
        if item.component_revision == integration.package_plan.root_component_revision
    )
    if root_result.build_evidence is None:
        raise SampleFailure("accepted sample omitted resolved SBOM evidence")
    resolved_sbom = lifecycle_ports.resolved_sbom_content(root_result.build_evidence)
    source_sbom = lifecycle_ports.source_sbom_content(root_result.build_evidence)
    package_parent = object_root / "sample-native-packages" / sample_id / variant_id
    package_parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        _facade_attr("tempfile", tempfile).mkdtemp(prefix="batch-", dir=package_parent)
    )
    try:
        input_root = staging / "input-root"
        shutil.copytree(custody.root, input_root)
        specification = (sample_root / "component.md").read_bytes()
        spec_path = input_root / "specification" / "component.md"
        spec_path.parent.mkdir(parents=True)
        spec_path.write_bytes(specification)
        sbom_path = input_root / "sbom" / "resolved.cdx.json"
        sbom_path.parent.mkdir(parents=True)
        sbom_path.write_bytes(resolved_sbom)
        records = []
        for provider in providers:
            if provider == "pip":
                adapter = WheelPackageAdapter(sample_id, "1.0.0")
            elif provider == "conan":
                adapter = ConanPackageAdapter(
                    sample_id.lower(), "1.0.0", ConanToolBinding.discover()
                )
            else:
                adapter = NpmPackageAdapter(
                    sample_id.lower().replace("_", "-"), "1.0.0"
                )
            plan = (
                npm_archive_package_plan(
                    integration.package_plan,
                    packager_identity=adapter.packager_identity,
                    specification=specification,
                    source_sbom=source_sbom,
                    source_sbom_identity=(
                        root_result.build_evidence.source_sbom.bom_identity
                    ),
                    resolved_sbom=resolved_sbom,
                    resolved_sbom_source_identity=root_result.build_evidence.identity,
                )
                if provider == "npm"
                else native_archive_package_plan(
                    integration.package_plan,
                    packager_identity=adapter.packager_identity,
                    specification=specification,
                    resolved_sbom=resolved_sbom,
                    resolved_sbom_source_identity=root_result.build_evidence.identity,
                )
            )
            provider_root = staging / provider
            provider_root.mkdir()
            materialized = input_root
            if provider == "npm":
                materialized = provider_root / "materialized"
                shutil.copytree(input_root, materialized)
                source_path = materialized / "sbom" / "source.cdx.json"
                source_path.parent.mkdir(parents=True, exist_ok=True)
                source_path.write_bytes(source_sbom)
            if provider == "pip":
                result = adapter.package(plan, materialized_root=materialized)
                content = adapter.read_created_blob(result.artifacts[0].blob)
                artifact = provider_root / result.artifacts[0].path
                artifact.write_bytes(content)
                WheelPackageAdapter(sample_id, "1.0.0").verify_bytes(result, content)
            elif provider == "conan":
                result = adapter.package(
                    plan, materialized_root=materialized, object_root=provider_root
                )
                content = adapter.read_created_blob(result.artifacts[0].blob)
                artifact = provider_root / result.artifacts[0].path
                verification_root = provider_root / "verify"
                verification_root.mkdir()
                ConanPackageAdapter(
                    sample_id.lower(), "1.0.0", adapter.tool
                ).verify_bytes(result, content, object_root=verification_root)
            else:
                result = adapter.package(plan, materialized_root=materialized)
                content = adapter.read_created_blob(result.artifacts[0].blob)
                artifact = provider_root / result.artifacts[0].path
                artifact.write_bytes(content)
                NpmPackageAdapter(
                    sample_id.lower().replace("_", "-"), "1.0.0"
                ).verify_bytes(result, content)
            records.append(
                {
                    "provider": provider,
                    "artifact": artifact.relative_to(staging).as_posix(),
                    "package_plan_identity": plan.identity.uri,
                    "package_result_identity": result.identity.uri,
                }
            )
        batch_identity = canonical_identity(
            {
                "schema": "literate-ai/sample-native-package-batch@1",
                "sample_id": sample_id,
                "variant_id": variant_id,
                "accepted_lifecycle_identity": lifecycle.identity.uri,
                "results": records,
            }
        )
        final = package_parent / batch_identity.digest
        if final.exists():
            shutil.rmtree(staging)
        else:
            staging.rename(final)
        return [
            {**record, "artifact": str(final / record["artifact"])}
            for record in records
        ]
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise


def execute_standard_service_stack_variant(
    *,
    sample_root: Path,
    variant: _ExecutionVariant,
    authority,
    catalog,
    scratch: Path,
    object_root: Path,
    build_system: str,
    live_source_generator=None,
    invocation_arguments: dict[str, list[object]] | None = None,
    pipeline_model: str | None = None,
) -> ExecutedStandardSampleVariant:
    """Run the dependency-bearing sample through its one public Standard service."""

    from tests.conformance.support.standard_service_stack import (
        execute_live_standard_service_stack,
        execute_standard_service_stack,
    )

    if live_source_generator is None:
        details = execute_standard_service_stack(
            authority=authority,
            catalog=catalog,
            scratch=scratch,
            object_root=object_root,
            build_system=build_system,
            include_lifecycle_result=True,
        )
        cache = details["build_cache"]
    else:
        if invocation_arguments is None:
            raise SampleFailure(
                "live Standard service-stack requires verifier-owned invocations"
            )
        details = execute_live_standard_service_stack(
            sample_root=sample_root,
            authority=authority,
            catalog=catalog,
            scratch=scratch,
            object_root=object_root,
            source_generator=live_source_generator,
            invocation_arguments=invocation_arguments,
            pipeline_model=pipeline_model,
            include_lifecycle_result=True,
        )
        cache = details["_operational_build_cache"]
    lifecycle = details.pop("_lifecycle_result", None)
    if not isinstance(lifecycle, StandardProjectLifecycleResult):
        raise SampleFailure("Standard service-stack omitted its typed lifecycle result")
    model_bindings = (
        _locked_standard_sample_model_bindings(
            _StandardSampleAuthoritySnapshot(authority, catalog),
            coding_cli=live_source_generator.selection.name,
            pipeline_model=pipeline_model,
        )
        if live_source_generator is not None
        else None
    )
    report = project_standard_sample_execution_report(
        lifecycle,
        component_lock=authority.lock,
        sample_id="service-stack",
        variant_id=variant.variant_id,
        model_bindings=model_bindings,
    )
    report["_operational_build_cache"] = cache
    return ExecutedStandardSampleVariant(lifecycle, report)


def project_standard_sample_execution_report(
    lifecycle: StandardProjectLifecycleResult,
    *,
    component_lock: ComponentLock,
    sample_id: str,
    variant_id: str,
    independent_acceptance_case_count: int = 1,
    model_bindings: Mapping[str, ModelScopeBinding] | None = None,
) -> dict[str, object]:
    """Project only native Standard evidence; never synthesize legacy runner fields."""

    if not isinstance(lifecycle, StandardProjectLifecycleResult):
        raise TypeError("lifecycle must be a StandardProjectLifecycleResult")
    if not isinstance(component_lock, ComponentLock):
        raise TypeError("component_lock must be a ComponentLock")
    if not sample_id or not variant_id:
        raise ValueError("Standard sample report requires sample and variant IDs")
    if (
        isinstance(independent_acceptance_case_count, bool)
        or not isinstance(independent_acceptance_case_count, int)
        or independent_acceptance_case_count < 1
    ):
        raise ValueError("Standard sample report requires independent case evidence")
    if (
        not lifecycle.successful
        or lifecycle.aggregate_receipt is None
        or lifecycle.admission_identity is None
        or lifecycle.receipt_identity is None
        or lifecycle.root_integration_evidence_identity is None
        or lifecycle.project_build_plan is None
    ):
        raise SampleFailure(
            "Standard sample report requires a complete accepted root lifecycle"
        )
    expected_revisions = tuple(
        sorted(
            (node.revision.identity for node in component_lock.nodes),
            key=lambda identity: identity.uri,
        )
    )
    observed_revisions = tuple(
        item.component_revision for item in lifecycle.node_results
    )
    if observed_revisions != expected_revisions:
        raise SampleFailure("Standard sample result differs from its Component lock")
    nodes = []
    generated_test_count = 0
    if model_bindings is not None and set(model_bindings) != {
        identity.uri for identity in expected_revisions
    }:
        raise SampleFailure(
            "Standard sample model evidence differs from its Component lock"
        )
    for node in lifecycle.node_results:
        if (
            node.source_output is None
            or node.index_identity is None
            or node.authorization_identity is None
            or node.build_plan_identity is None
            or node.build_evidence is None
            or node.generated_test_evidence is None
            or node.execution_evidence is None
            or node.acceptance_evidence is None
        ):
            raise SampleFailure(
                "Standard sample result omitted its strict typed node evidence"
            )
        source_bom = node.source_output.candidate.source_bom_identity
        build = node.build_evidence
        if (
            build.source_sbom.bom_identity != source_bom
            or build.source_sbom.resolved_graph_identity != component_lock.identity
            or build.resolved_sbom.resolved_graph_identity != component_lock.identity
        ):
            raise SampleFailure(
                "Standard sample SBOM evidence names another Component lock"
            )
        generated_test_count += node.generated_test_evidence.executed_count
        node_report = {
            "component_revision": node.component_revision.uri,
            "source_generation_identity": node.source_output.identity.uri,
            "recipe_identity": node.source_generation.recipe_identity.uri,
            "source_candidate_identity": node.source_candidate_identity.uri,
            "source_tree_identity": node.source_output.candidate.tree_identity.uri,
            "source_index_identity": node.index_identity.uri,
            "provenance_evidence_identity": node.source_output.provenance_identity.uri,
            "workspace_admission_identity": lifecycle.admission_identity.uri,
            "build_authorization_identity": node.authorization_identity.uri,
            "build_plan_identity": node.build_plan_identity.uri,
            "build_evidence_identity": build.identity.uri,
            "source_sbom_identity": source_bom.uri,
            "resolved_sbom_identity": build.resolved_sbom.bom_identity.uri,
            "generated_test_evidence_identity": (
                node.generated_test_evidence.identity.uri
            ),
            "generated_test_count": node.generated_test_evidence.executed_count,
            "execution_evidence_identity": node.execution_evidence.identity.uri,
            "stdout_identity": node.execution_evidence.stdout_identity.uri,
            "acceptance_evidence_identity": node.acceptance_evidence.identity.uri,
            "artifact_export_identities": [item.identity.uri for item in node.exports],
        }
        if model_bindings is not None:
            binding = model_bindings[node.component_revision.uri]
            node_report.update(
                {
                    "model_selector": binding.model_selector,
                    "model_scope_identity": binding.identity.uri,
                }
            )
        nodes.append(node_report)
    report = {
        "schema": STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA,
        "sample_id": sample_id,
        "variant_id": variant_id,
        "passed": True,
        "component_lock_identity": component_lock.identity.uri,
        "execution_plan_identity": lifecycle.execution_plan_identity.uri,
        "project_build_plan_identity": lifecycle.project_build_plan_identity.uri,
        "lifecycle_result_identity": lifecycle.identity.uri,
        "lifecycle_membership_identity": lifecycle.lifecycle_membership.identity.uri,
        "admission_identity": lifecycle.admission_identity.uri,
        "aggregate_receipt_identity": lifecycle.aggregate_receipt.identity.uri,
        "root_integration_evidence_identity": (
            lifecycle.root_integration_evidence_identity.uri
        ),
        "generated_test_count": generated_test_count,
        "independent_acceptance_case_count": independent_acceptance_case_count,
        "node_count": len(nodes),
        "nodes": nodes,
    }
    return {**report, "identity": canonical_identity(report).uri}


def project_standard_sample_test_receipt(
    lifecycle: StandardProjectLifecycleResult,
    *,
    project_id: str,
    project_revision_identity: ContentIdentity,
    lifecycle_policy: StandardLifecyclePolicy,
    receipt_policy: ProjectTestReceiptPolicy,
    lifecycle_request_identity: ContentIdentity,
    lifecycle_invocation_identity: ContentIdentity,
    runner_identity: ContentIdentity,
) -> ProjectTestReceipt:
    """Use the policy-enforced Standard receipt path, not the legacy sample receipt."""

    return project_standard_project_test_receipt(
        lifecycle,
        project_id=project_id,
        project_revision_identity=project_revision_identity,
        lifecycle_policy=lifecycle_policy,
        receipt_policy=receipt_policy,
        lifecycle_request_identity=lifecycle_request_identity,
        lifecycle_invocation_identity=lifecycle_invocation_identity,
        runner_identity=runner_identity,
    )


def standard_sample_execution_selections(
    root: Path,
) -> tuple[StandardSampleExecutionSelection, ...]:
    """Resolve every sample lock and select the Standard project service."""

    from literate_ai.application.standard_project_services import (
        StandardProjectApplicationService,
    )

    selections = []
    for sample_root in discover(root, platform=_host_os()):
        metadata, definition, loaded, closures = _load_sample(sample_root)
        contract, _document = _execution_contract(sample_root, definition, loaded)
        for variant in _execution_variants(definition, contract):
            if metadata["sample_id"] == "durable-split-service":
                from tests.conformance.support.durable_split_service import (
                    resolve_durable_split_portfolio,
                )

                portfolio = resolve_durable_split_portfolio(
                    sample_root, platform=_host_os()
                )
                component_revisions = {
                    node.revision.identity.uri
                    for lock in portfolio.locks
                    for node in lock.nodes
                }
                edges = {
                    edge.identity.uri for lock in portfolio.locks for edge in lock.edges
                }
                selections.append(
                    StandardSampleExecutionSelection(
                        str(metadata["sample_id"]),
                        variant.variant_id,
                        "filesystem-standard-project-runtime",
                        len(component_revisions),
                        len(edges),
                    )
                )
                continue
            authority = _sample_runtime_recipe(
                sample_root,
                definition,
                loaded.specification_set,
                contract,
                variant,
                closures.generation.fork(),
            )[3]
            models = {
                node.revision.identity.uri: canonical_identity(
                    {
                        "schema": "literate-ai/sample-standard-selection-model@1",
                        "sample_id": metadata["sample_id"],
                        "variant_id": variant.variant_id,
                        "component_revision": node.revision.identity.uri,
                    }
                )
                for node in authority.lock.nodes
            }
            execution = StandardProjectApplicationService.plan(
                authority.lock, model_identities=models
            )
            selections.append(
                StandardSampleExecutionSelection(
                    str(metadata["sample_id"]),
                    variant.variant_id,
                    "filesystem-standard-project-runtime",
                    len(execution.generation_plans),
                    len(authority.lock.edges),
                )
            )
    return tuple(selections)
