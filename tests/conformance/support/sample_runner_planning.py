"""Runtime/generation recipes, execution plans, platform probing, and discovery."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
from collections import Counter
from collections.abc import (
    Mapping,
    Sequence,
)
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from literate_ai.adapters.component_lock_planning import (
    ComponentCatalogSnapshot,
    FilesystemComponentLockPlanner,
)
from literate_ai.adapters.models import (
    GenerationRecipe,
    RecipeDocument,
    RecipeSkill,
    portable_source_entrypoint,
)
from literate_ai.adapters.specifications import LoadedSpecification
from literate_ai.adapters.worker_capabilities import probe_worker_capabilities
from literate_ai.application import compile_generation_execution_plan
from literate_ai.application.component_lock_resolution import ComponentLockResolver
from literate_ai.application.locked_generation_authority import (
    LockedGenerationAuthority,
    project_locked_generation_authority,
)
from literate_ai.contracts import (
    ComponentDefinition,
    ComponentRevision,
    CycloneDxManagedGraph,
    DependencyKind,
    ExecutionRequirements,
    ExecutionWorker,
    ExecutionWorkerKind,
    FlavorAxis,
    LockedComponentRevision,
    ModelScopeBinding,
    NvidiaProbeStatus,
    SpecificationSet,
    TargetConstraint,
    TargetProfile,
    canonical_identity,
    canonical_json_bytes,
    source_cache_model_selector,
)
from literate_ai.models import (
    Locality,
    ModelEndpoint,
)
from literate_ai.projects import (
    PinnedInputClosure,
    PinnedInputClosureError,
    project_boundary,
)
from tests.conformance.support.sample_runner_contracts import (
    _execution_contract,
    _execution_variants,
    _load_sample,
)
from tests.conformance.support.sample_runner_diagnostics import (
    _SAMPLE_PLANNER_ENDPOINT_ID,
    SAMPLE_HARNESS_DIRECTORY,
    SampleFailure,
    _facade_attr,
    _specification_contents,
)
from tests.conformance.support.sample_runner_flavors import (
    _BoundSharedFlavor,
    _framework_skill_catalog,
    _shared_flavors,
)
from tests.conformance.support.sample_runner_variants import (
    _OS_FLAVOR_COORDINATES,
    _axis_target,
    _ExecutionVariant,
    _host_os,
    sample_harness_root,
)


def _sample_runtime_recipe(
    sample_root: Path,
    definition: ComponentDefinition,
    specification: SpecificationSet,
    execution: Mapping[str, object],
    variant: _ExecutionVariant,
    input_closure: PinnedInputClosure | None = None,
):
    base = ComponentRevision(definition, specification, None, (), ())
    shared = _shared_flavors(sample_root.parent)
    if input_closure is not None:
        try:
            for flavor in shared:
                input_closure.include(flavor.input_closure)
        except PinnedInputClosureError as exc:
            raise SampleFailure(
                f"sample Flavor input closure is invalid: {exc.message}"
            ) from exc
    selectors: list[str] = []
    constraints: list[TargetConstraint] = []
    resolved_targets: dict[str, object] = {}
    axis_counts = Counter(slot.axis for slot in definition.flavor_slots)
    for slot in definition.flavor_slots:
        if not variant.has_value(slot.slot_id):
            continue
        slot_scoped = axis_counts[slot.axis] > 1
        resolved_values: list[str] = []
        requested_values = variant.values_for(slot.slot_id)
        for requested in requested_values:
            value = (
                _host_os()
                if (slot.axis is FlavorAxis.PLATFORM_OS and requested == "host")
                else requested
            )
            if slot.axis is FlavorAxis.PLATFORM_OS and value != _host_os():
                raise SampleFailure(
                    f"sample platform target {value!r} is incompatible with host "
                    f"{_host_os()!r}"
                )
            # TargetProfile has one constraint target per axis or slot. Repeated
            # selections for a ONE_OR_MORE slot therefore travel through the
            # exact Flavor selectors below; the provider configuration still
            # binds the complete resolved target set into the profile identity.
            if len(requested_values) == 1:
                constraints.append(
                    TargetConstraint(
                        slot.axis,
                        value,
                        slot_id=slot.slot_id if slot_scoped else None,
                    )
                )
            # The execution interface is the sample's exact target authority. In
            # particular, Bazel-authored conformance samples must not inherit a
            # different project-level build-system default.
            if not (slot.axis is FlavorAxis.BUILD_SYSTEM and value == "make"):
                selectors.append(f"+{slot.slot_id}:{value}")
            resolved_values.append(value)
        resolved_targets[slot.slot_id if slot_scoped else slot.axis.value] = (
            resolved_values[0] if len(resolved_values) == 1 else resolved_values
        )
    target_name = f"{definition.coordinate.name}-host-e2e"
    target = TargetProfile(
        target_name,
        "1.0.0",
        "sample-execution-contract",
        canonical_identity(
            {
                "execution": dict(execution),
                "variant": variant.variant_id,
                "resolved_target": resolved_targets,
            }
        ),
        tuple(constraints),
    )
    planner = FilesystemComponentLockPlanner()
    plan, snapshot = planner.plan_with_snapshot(
        sample_root,
        target_name=target_name,
        flavor_selectors=tuple(selectors),
    )
    result = _facade_attr("ComponentLockResolver", ComponentLockResolver)().resolve(
        plan,
        expected_input_evidence_identity=plan.identity,
    )
    authority = project_locked_generation_authority(
        result.lock,
        root_authoring=snapshot.root_authoring,
        authorings=result.lock.authorings,
        flavor_catalog=snapshot.flavor_revisions,
        target_name=target_name,
        flavor_selectors=tuple(selectors),
    )
    selected_identities = {item.identity.uri for item in authority.selected_flavors}
    selected = tuple(
        item
        for item in shared
        if item.descriptor.revision_identity.uri in selected_identities
    )
    if not selected or len(selected) != len(selected_identities):
        raise SampleFailure("sample recipe did not resolve an exact Flavor set")
    return (
        base,
        target,
        resolved_targets,
        authority,
        snapshot,
        plan,
        selected,
    )


def _generation_recipe(
    *,
    sample_root: Path,
    definition: ComponentDefinition,
    loaded: LoadedSpecification,
    acceptance_document: RecipeDocument,
    selected_flavors: Sequence[_BoundSharedFlavor],
    base_skills: tuple[RecipeSkill, ...],
    variant: _ExecutionVariant,
    authority: LockedGenerationAuthority,
    catalog: ComponentCatalogSnapshot,
    resolved_inputs: tuple[tuple[str, str], ...],
    model_scope: ModelScopeBinding | None = None,
) -> GenerationRecipe:
    if variant.variant_id == "rust-javascript-full-stack":
        required_entrypoint = None
        required_entrypoints = (
            "source/backend/main.rs",
            "source/frontend/main.js",
        )
    else:
        try:
            required_entrypoint = portable_source_entrypoint(variant.languages[0])
        except ValueError as exc:
            raise SampleFailure(
                "unsupported sample implementation language: " + variant.languages[0]
            ) from exc
        required_entrypoints = ()
    lock = authority.lock
    nodes = {item.revision.identity.uri: item for item in lock.nodes}
    interface_documents: list[RecipeDocument] = []
    for edge in lock.edges:
        if (
            edge.consumer_revision != lock.root_revision
            or edge.kind is not DependencyKind.GENERATION
        ):
            continue
        provider = nodes[edge.provider_revision.uri]
        references = tuple(
            item
            for item in provider.revision.public_interfaces
            if item.identity == edge.public_interface_identity
        )
        if len(references) != 1:
            raise SampleFailure(
                "direct generation dependency lacks one exact public interface"
            )
        reference = references[0]
        content = catalog.component_content(
            provider.revision.authoring_identity, reference
        )
        interface_documents.append(
            RecipeDocument.create(
                f"dependency-interfaces/{provider.revision.identity.digest}/"
                f"{reference.uri}",
                content.decode("utf-8"),
            )
        )
    execution_documents: tuple[RecipeDocument, ...] = ()
    if any(
        item.flavor.definition.primary_axis is FlavorAxis.ACCELERATOR
        and item.flavor.descriptor.axis_value == "nvidia-cuda"
        for item in selected_flavors
    ):
        execution_documents = (
            _facade_attr(
                "_nvidia_stack_selection_document", _nvidia_stack_selection_document
            )(variant),
        )
    specification_documents = tuple(
        RecipeDocument.create(
            path,
            content.decode("utf-8") if isinstance(content, bytes) else content,
        )
        for path, content in _specification_contents(loaded)
    )
    if all(document.path != "component.md" for document in specification_documents):
        specification_documents = (
            RecipeDocument.create(
                "component.md",
                (sample_root / "component.md").read_text(encoding="utf-8"),
            ),
            *specification_documents,
        )
    recipe = GenerationRecipe(
        recipe_id=f"{definition.coordinate.name}-{_host_os()}-{variant.variant_id}",
        application_id=definition.coordinate.name,
        documents=(
            *specification_documents,
            *interface_documents,
            acceptance_document,
            *execution_documents,
        ),
        component_lock_identity=lock.identity,
        flavors=tuple(item.recipe_flavor() for item in selected_flavors),
        required_entrypoint=required_entrypoint,
        models=(),
        skills=base_skills,
        resolved_inputs=resolved_inputs,
        required_entrypoints=required_entrypoints,
        managed_sbom_graph=CycloneDxManagedGraph.from_component_lock(lock),
        model_scope=model_scope,
        skill_catalog=_framework_skill_catalog(),
    )
    covered_stages = {
        stage for skill in recipe.resolved_skills for stage in skill.stages
    }
    if not {"plan", "generate"}.issubset(covered_stages):
        raise SampleFailure(
            "sample generation skills must cover plan and generate stages"
        )
    return recipe


def _sample_execution_plan(
    sample_root: Path,
    definition: ComponentDefinition,
    locked_revision: LockedComponentRevision,
    recipe: GenerationRecipe,
    source_generator,
):
    selection = getattr(source_generator, "selection", None)
    coding_cli = getattr(selection, "name", "external-adapter")
    endpoint = ModelEndpoint(
        endpoint_id=f"sample-coding-cli-{coding_cli}",
        provider=f"coding-cli/{coding_cli}",
        model=source_cache_model_selector(
            recipe.model_for(coding_cli),
            path="sample.execution_plan.model",
        ),
        base_url=f"cli://{coding_cli}",
        locality=Locality.UNKNOWN,
        capabilities=("structured-output", "source-generation"),
        context_tokens=1_000_000,
        model_revision=None,
    )
    planner_endpoint = ModelEndpoint(
        endpoint_id=_SAMPLE_PLANNER_ENDPOINT_ID,
        provider="literate-ai/deterministic-spec-planner",
        model="pinned-sample-plan-v2",
        base_url="unix:///in-process/literate-ai/sample-plan",
        locality=Locality.LOCAL,
        capabilities=("structured-output",),
        context_tokens=1_000_000,
        model_revision=canonical_identity(
            {
                "planner": "pinned-sample-plan-v2",
                "output_fields": [
                    "specification_id",
                    "recipe_identity",
                    "flavor_specification_ids",
                    "generation_skill_ids",
                    "requirement_id",
                    "scenario_id",
                    "required_entrypoints",
                ],
            }
        ).uri,
    )
    locked_definition = replace(
        definition,
        workflow_definition=locked_revision.workflow_definition,
        routing_policy=locked_revision.routing_policy,
    )
    boundary = project_boundary(sample_root, legacy=sample_root.parent)
    workflow_path = boundary / locked_revision.workflow_definition.uri
    routing_path = boundary / locked_revision.routing_policy.uri
    plan = compile_generation_execution_plan(
        component=locked_definition,
        workflow_content=workflow_path.read_bytes(),
        routing_content=routing_path.read_bytes(),
        endpoint=endpoint,
        generation_prompt=recipe.prompt(),
        stage_endpoints={"plan": planner_endpoint},
    )
    stage_ids = {item.stage_id for item in plan.model_stages}
    if any(
        not set(skill.stages).issubset(stage_ids) for skill in recipe.resolved_skills
    ):
        raise SampleFailure("generation skill targets a stage outside the workflow")
    return plan


def _sample_platform_pin(sample_root: Path) -> str | None:
    """Return an explicit OS pin without loading generation authority."""

    path = sample_harness_root(sample_root) / "acceptance" / "execution.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        target = value["target"]
        configured = target[FlavorAxis.PLATFORM_OS.value]
    except (KeyError, OSError, UnicodeError, json.JSONDecodeError, TypeError) as exc:
        raise SampleFailure(
            f"sample platform target is unavailable: {sample_root.name}"
        ) from exc
    if configured == "host":
        return None
    if not isinstance(configured, str):
        raise SampleFailure(
            "sample platform target must be host or one exact OS Flavor"
        )
    selected = _axis_target(FlavorAxis.PLATFORM_OS, configured)
    if selected not in _OS_FLAVOR_COORDINATES:
        raise SampleFailure(f"sample platform target is unsupported: {configured}")
    return selected


def _sample_accelerator_pin(sample_root: Path) -> str | None:
    """Return an explicit accelerator target without loading generation authority."""

    path = sample_harness_root(sample_root) / "acceptance" / "execution.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        configured = value["target"].get(FlavorAxis.ACCELERATOR.value)
    except (
        AttributeError,
        KeyError,
        OSError,
        UnicodeError,
        json.JSONDecodeError,
    ) as exc:
        raise SampleFailure(
            f"sample accelerator target is unavailable: {sample_root.name}"
        ) from exc
    if configured is None:
        return None
    if not isinstance(configured, str) or not configured:
        raise SampleFailure("sample accelerator target must be one exact Flavor target")
    return _axis_target(FlavorAxis.ACCELERATOR, configured)


@lru_cache(maxsize=1)
def _local_worker_observation():
    worker = ExecutionWorker(
        "sample-host",
        ExecutionWorkerKind.LOCAL,
        requirements=ExecutionRequirements(os_family=_host_os()),
    )
    return probe_worker_capabilities(worker)


@lru_cache(maxsize=4)
def _nvidia_stack_selection_document(
    variant: _ExecutionVariant,
) -> RecipeDocument:
    """Bind observed hardware and the exact installed CUDA closure into generation."""

    try:
        observation = _local_worker_observation()
    except Exception as exc:
        raise SampleFailure(
            "CUDA generation requires a current local worker observation"
        ) from exc
    devices = tuple(device for device in observation.gpus if device.vendor == "nvidia")
    if observation.nvidia_status is not NvidiaProbeStatus.OK or not devices:
        raise SampleFailure("CUDA generation requires one healthy observed NVIDIA GPU")
    language = variant.languages[0]
    if language == "python":
        executable = os.environ.get("PYTHON", "").strip() or shutil.which("python3")
        if executable is None:
            executable = shutil.which("python")
        if executable is None:
            raise SampleFailure("CUDA Python generation requires Python on PATH")
        probe = (
            "import hashlib,importlib.metadata as m,json,sys; import cupy as cp; "
            "ds=[]; "
            "[(lambda r,n,v,f,q: ds.append({'name':n,'version':v,'record_identity':"
            "('sha256:'+hashlib.sha256(r.encode()).hexdigest()) if r else None,"
            "'top_level_imports':sorted({str(x).split('/')[0].split('.')[0] for x in f "
            "if '/' in str(x) and not str(x).split('/')[0].endswith("
            "('.dist-info','.data'))}),"
            "'requires':sorted(q or [])}))"
            "(d.read_text('RECORD'),d.metadata['Name'],d.version,d.files or (),"
            "d.requires) for d in m.distributions() "
            "if d.metadata.get('Name')]; "
            "print(json.dumps({'interpreter':sys.executable,'python':sys.version.split()[0],"
            "'cupy':cp.__version__,'cuda_runtime':cp.cuda.runtime.runtimeGetVersion(),"
            "'device_count':cp.cuda.runtime.getDeviceCount(),'packages':sorted(ds,"
            "key=lambda x:"
            "(x['name'].casefold(),x['version']))},sort_keys=True,separators=(',',':')))"
        )
        command = (str(executable), "-c", probe)
        stack_kind = "cupy-cuda"
    elif language == "cpp":
        executable = os.environ.get("CXX", "").strip() or shutil.which("nvcc")
        if executable is None:
            raise SampleFailure("CUDA C++ generation requires nvcc on PATH")
        command = (str(executable), "--version")
        stack_kind = "cuda-cpp"
    else:
        raise SampleFailure(f"CUDA sample language is unsupported: {language}")
    resolved = Path(str(executable)).resolve()
    try:
        completed = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        executable_identity = (
            "sha256:" + hashlib.sha256(resolved.read_bytes()).hexdigest()
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SampleFailure(
            "the selected CUDA stack failed its local preflight"
        ) from exc
    details: object
    if language == "python":
        try:
            details = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise SampleFailure(
                "the selected CuPy stack returned invalid evidence"
            ) from exc
    else:
        details = {"version_output": completed.stdout.strip()}
    device = devices[0]
    target = (
        "sm_" + device.compute_capability.replace(".", "")
        if device.compute_capability is not None
        else None
    )
    observed_hardware = observation.to_dict()
    # Freshness and reachability are admission evidence, not source semantics.  Keep
    # timestamps, worker aliases, and transient diagnostics out of the derivation key so
    # an unchanged compatible machine can reuse its generated source across runs.
    for transient in ("worker_id", "observed_at", "diagnostic"):
        observed_hardware.pop(transient)
    record = {
        "schema": "literate-ai/nvidia-accelerated-stack-selection@1",
        "selection": stack_kind,
        "worker_observation_validated_current": True,
        "observed_hardware": observed_hardware,
        "selected_device_uuid": device.uuid,
        "compiler_target": target,
        "executable": str(resolved),
        "executable_identity": executable_identity,
        "stack": details,
        "rationale": (
            "exact installed stack passed a live preflight on the selected observed "
            "worker"
        ),
        "rejected_alternatives": ["cpu-fallback", "unobserved-cuda-stack"],
    }
    return RecipeDocument.create(
        "execution/nvidia-accelerated-stack-selection.json",
        canonical_json_bytes(record).decode("utf-8"),
    )


def _host_supports_nvidia_cuda() -> bool:
    """Probe once and reject CUDA samples before any generation work begins."""

    try:
        observation = _local_worker_observation()
    except Exception:
        return False
    return observation.nvidia_status is NvidiaProbeStatus.OK and any(
        device.vendor == "nvidia" for device in observation.gpus
    )


def discover(
    root: Path,
    patterns: Sequence[str] = ("*",),
    *,
    platform: str | None = None,
) -> tuple[Path, ...]:
    if not patterns or any(not item.strip() for item in patterns):
        raise SampleFailure("sample patterns must be non-empty glob expressions")
    harness_collection = root / SAMPLE_HARNESS_DIRECTORY
    if harness_collection.is_symlink() or not harness_collection.is_dir():
        raise SampleFailure("central sample harness directory is unavailable")
    catalog = tuple(
        sorted(
            root / path.parent.name
            for path in harness_collection.glob("*/sample.json")
            if path.parent.name != "source-to-specification"
            and (root / path.parent.name / "component.md").is_file()
            and any(
                fnmatch.fnmatchcase(path.parent.name, pattern) for pattern in patterns
            )
        )
    )
    if platform is not None and platform not in _OS_FLAVOR_COORDINATES:
        raise SampleFailure(f"sample discovery platform is unsupported: {platform}")
    discovered = tuple(
        sample
        for sample in catalog
        if platform is None
        or (pin := _sample_platform_pin(sample)) is None
        or pin == platform
    )
    discovered = tuple(
        sample
        for sample in discovered
        if _sample_accelerator_pin(sample) != "nvidia-cuda"
        or _facade_attr("_host_supports_nvidia_cuda", _host_supports_nvidia_cuda)()
    )
    if not discovered:
        raise SampleFailure(
            "sample pattern matched no applications: " + ", ".join(patterns)
        )
    return discovered


def required_host_flavor_names(
    root: Path,
    *,
    sample_patterns: Sequence[str] = ("*",),
    flavor_selectors: Sequence[str] = (),
    platform: str | None = None,
) -> tuple[str, ...]:
    """Project selected sample variants to host-toolchain Flavor mix-ins.

    This is deliberately a local deterministic planning helper. Worker bootstrap uses
    it before generation so language and build dependencies come from the same Flavor
    selections as execution rather than from a second hardcoded worker profile.
    """

    names: set[str] = set()
    for sample_root in discover(root, sample_patterns, platform=platform):
        _metadata, definition, loaded, _closures = _load_sample(sample_root)
        contract, _document = _execution_contract(sample_root, definition, loaded)
        for variant in _execution_variants(definition, contract, flavor_selectors):
            names.update(f"lang-{language}" for language in variant.languages)
            for slot_id, value in variant.slot_values:
                slot = next(
                    item for item in definition.flavor_slots if item.slot_id == slot_id
                )
                if slot.axis is FlavorAxis.BUILD_SYSTEM:
                    names.add(f"build-{value}")
                elif slot.axis is FlavorAxis.TOOLCHAIN:
                    names.add(f"toolchain-{value}")
        target = contract.get("target")
        if isinstance(target, Mapping):
            packaging = target.get(FlavorAxis.PACKAGING.value)
            if isinstance(packaging, str):
                names.add(f"package-{_axis_target(FlavorAxis.PACKAGING, packaging)}")
    return tuple(sorted(names))
