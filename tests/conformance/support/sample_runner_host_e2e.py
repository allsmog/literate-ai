"""Single-attempt host end-to-end sample execution lifecycle."""

from __future__ import annotations

import hashlib
import os
from collections.abc import (
    Mapping,
    Sequence,
)
from pathlib import Path

from literate_ai.adapters.builders import (
    BAZEL_DEPENDENCY_EVIDENCE_OUTPUT,
    UNSANDBOXED_HOST_BUILD_PRIVILEGES,
    UNSANDBOXED_HOST_BUILD_PROFILE,
    BazelConformanceBuildAdapter,
    RustJavaScriptToolchain,
    discover_bazel_toolchain,
    discover_cpp_toolchain,
    discover_node_toolchain,
    discover_python_toolchain,
    discover_rust_toolchain,
)
from literate_ai.adapters.builders.cpp import bazel_sdk_build_options
from literate_ai.adapters.cache import CachedBuildAdapter
from literate_ai.adapters.dependencies import (
    CycloneDxLifecycleResolver,
    PortableHostDependencyObserver,
)
from literate_ai.adapters.intelligence import select_source_intelligence_provider
from literate_ai.adapters.lifecycle import (
    CppBuildAdapter,
    GeneratedTreeSecurityClassifier,
    JavaScriptBuildAdapter,
    LifecycleEventStoreAdapter,
    PipelineValidatorAdapter,
    PolicyBuildAuthorizer,
    PythonBuildAdapter,
    RustBuildAdapter,
    RustJavaScriptBuildAdapter,
    SwiftBuildAdapter,
    WorkspaceTreeAdapter,
)
from literate_ai.adapters.specifications import LoadedSpecification
from literate_ai.application import (
    GeneratedTestSuitePolicy,
    GenerationContextBinding,
    GenerationOrchestrator,
    GenerationRequest,
    GenerationStatus,
    HostComponentLifecycleSession,
)
from literate_ai.contracts import (
    ComponentDefinition,
    ContentIdentity,
    ContentReference,
    FlavorAxis,
    SourceIntelligenceStage,
    canonical_identity,
    canonical_json_bytes,
    source_cache_model_selector,
)
from literate_ai.generated_tests import (
    GENERATED_TEST_SUITE_PATH,
    GeneratedTestSuiteError,
    validate_generated_test_suite,
)
from literate_ai.projects import (
    PinnedInputClosureError,
    discover_project,
    project_boundary,
)
from literate_ai.security import (
    AuthorizationRevocationSet,
    BuildRequestDeclaration,
    LiveBuildAuthorizationVerifier,
    RuleBasedSourceScanner,
    SecurityPolicy,
    SecurityProfile,
    baseline_cpp_rules,
    baseline_javascript_rules,
    baseline_python_rules,
    baseline_rust_rules,
    baseline_swift_rules,
)
from literate_ai.storage import AppendOnlyEventStore
from literate_ai.validation import (
    CppPortableLifetimeValidator,
    CppSourceValidator,
    CppTranslationUnitIncludeValidator,
    JavaScriptSourceValidator,
    PythonSyntaxValidator,
    RustSourceValidator,
    SwiftSourceValidator,
    ValidationPipeline,
)
from literate_ai.workspace import WorkspaceTreeStore
from tests.conformance.support.sample_runner_compiler import (
    _coding_cli_generation_provenance,
    _ExactSampleReadiness,
    _SpecificationCompilerModel,
)
from tests.conformance.support.sample_runner_contracts import (
    _execution_contract,
    _execution_oracle,
)
from tests.conformance.support.sample_runner_diagnostics import (
    _EXPECTED_LIFECYCLE_STEPS,
    FIXED_TIME,
    SampleFailure,
)
from tests.conformance.support.sample_runner_execution import (
    _accepted_source_files,
    _compiled_sample_artifact,
    _SampleGeneratedTestRunner,
    _SampleIndependentAcceptanceRunner,
    _toolchain_sbom_observations,
)
from tests.conformance.support.sample_runner_flavors import (
    _authoring_toolchain_constraints,
    _classification_from_output,
    _coding_skills,
    _effective_toolchain_constraints,
    _ordered_selected_flavors,
    _required_toolchain_constraint,
    _toolchain_discovery_options,
)
from tests.conformance.support.sample_runner_planning import (
    _generation_recipe,
    _sample_execution_plan,
    _sample_runtime_recipe,
)
from tests.conformance.support.sample_runner_standard import (
    _locked_standard_sample_model_bindings,
    _StandardSampleAuthoritySnapshot,
)
from tests.conformance.support.sample_runner_variants import (
    _ExecutionVariant,
    _primary_pinned_case,
    _require_sample_inputs_unchanged,
    _sample_input_closure_report,
    _SampleInputClosures,
)


def _run_host_e2e_once(
    sample_root: Path,
    scratch: Path,
    sample_id: str,
    oracle_reference: ContentReference,
    definition: ComponentDefinition,
    loaded: LoadedSpecification,
    input_closures: _SampleInputClosures,
    *,
    variant: _ExecutionVariant,
    source_generator,
    object_root: Path | None = None,
    cpp_toolchain=None,
    allow_host_execution: bool,
    planning_only: bool = False,
    candidate_feedback: Sequence[Mapping[str, object]] = (),
    pipeline_model: str | None = None,
) -> dict[str, object]:
    if not allow_host_execution and not planning_only:
        raise SampleFailure("host build and execution require explicit acknowledgement")
    execution, execution_document = _execution_contract(sample_root, definition, loaded)
    invocations_value = execution["invocations"]
    assert isinstance(invocations_value, list)
    invocation_ids = tuple(
        str(invocation["case_id"])
        for invocation in invocations_value
        if isinstance(invocation, Mapping)
    )
    oracle, oracle_reference = _execution_oracle(
        sample_root,
        oracle_reference,
        ContentIdentity.parse_uri(execution_document.identity),
        invocation_ids,
        execution["result_shape"],
    )
    oracle_results = oracle["oracle_results"]
    assert isinstance(oracle_results, list)
    runtime_root = scratch / "e2e" / variant.variant_id
    runtime_root.mkdir(parents=True, exist_ok=False)
    execution_identity = ContentIdentity.parse_uri(execution_document.identity)
    acceptance_suite_identity = canonical_identity(
        {
            "profile": "sample-independent-acceptance-suite@1",
            "runner_id": _SampleIndependentAcceptanceRunner.runner_id,
            "acceptance_contract_identity": execution_identity.uri,
            "oracle_identity": oracle_reference.identity.uri,
            "runtime_probe_profile": "post-build-entropy@1",
        }
    ).uri
    (
        base,
        target,
        resolved_targets,
        authority,
        authority_catalog,
        authority_plan,
        selected_flavors,
    ) = _sample_runtime_recipe(
        sample_root,
        definition,
        loaded.specification_set,
        execution,
        variant,
        input_closures.generation,
    )
    try:
        input_closures.verifier.include(input_closures.generation)
    except PinnedInputClosureError as exc:
        raise SampleFailure("sample verifier input closure is invalid") from exc
    ordered_flavors = _ordered_selected_flavors(
        definition,
        selected_flavors,
        variant,
    )
    effective_toolchain_constraints = _effective_toolchain_constraints(
        ordered_flavors,
        _authoring_toolchain_constraints(
            sample_root,
            definition,
            boundary=project_boundary(sample_root, legacy=sample_root.parent),
        ),
    )
    flavor_specification_ids = tuple(
        item.specification_identity for item in ordered_flavors
    )
    selection = getattr(source_generator, "selection", None)
    coding_cli = getattr(selection, "name", "external-adapter")
    model_scope = None
    if pipeline_model is not None:
        model_bindings = _locked_standard_sample_model_bindings(
            _StandardSampleAuthoritySnapshot(authority, authority_catalog),
            coding_cli=coding_cli,
            pipeline_model=pipeline_model,
        )
        model_scope = model_bindings[authority.lock.root_revision.uri]
    recipe = _generation_recipe(
        sample_root=sample_root,
        definition=definition,
        loaded=loaded,
        acceptance_document=execution_document,
        selected_flavors=ordered_flavors,
        base_skills=_coding_skills(
            sample_root,
            definition,
            boundary=project_boundary(sample_root, legacy=sample_root.parent),
            source=f"Component {definition.coordinate.uri}",
        ),
        variant=variant,
        authority=authority,
        catalog=authority_catalog,
        resolved_inputs=(
            ("component_lock", authority.lock.identity.uri),
            ("root_revision", authority.lock.root_revision.uri),
            ("target_profile", authority.lock.target_profile_identity.uri),
            ("selection_policy", authority.lock.selection_policy_identity.uri),
        ),
        model_scope=model_scope,
    )
    effective = next(
        item.revision
        for item in authority.lock.nodes
        if item.revision.identity == authority.lock.root_revision
    )
    authority_evidence = runtime_root / "evidence" / "component.lock.json"
    authority_evidence.parent.mkdir(parents=True, exist_ok=False)
    authority_evidence.write_bytes(
        canonical_json_bytes(authority.lock.to_dict()) + b"\n"
    )
    execution_plan = _sample_execution_plan(
        sample_root, definition, effective, recipe, source_generator
    )
    skill_ids = tuple(item.identity for item in recipe.resolved_skills)
    model = _SpecificationCompilerModel(
        recipe=recipe,
        source_generator=source_generator,
        generation_root=runtime_root / "coding-cli",
        specification=loaded.specification_set,
        flavor_specification_ids=flavor_specification_ids,
        skill_ids=skill_ids,
        execution_contract_id=execution_identity.uri,
        requirement_id=str(execution["requirement_id"]),
        scenario_id=str(execution["scenario_id"]),
        execution_plan=execution_plan,
        candidate_feedback=candidate_feedback,
    )
    policy = SecurityPolicy(
        canonical_identity(
            {
                "policy": "sample-host-e2e@2",
                "sample": sample_id,
                "variant": variant.variant_id,
            }
        ).uri
    )
    live_build_verifier = LiveBuildAuthorizationVerifier(
        lambda: AuthorizationRevocationSet()
    )
    runtime_command: tuple[str, ...] | None = None
    runtime_toolchain = None
    composite_toolchain: RustJavaScriptToolchain | None = None
    observed_toolchains: tuple[object, ...]
    toolchain_output_field = "toolchain_identity"
    bazel_build_options: tuple[str, ...] = ()
    artifact_store = (
        runtime_root / "artifacts" if object_root is None else object_root / "artifacts"
    )
    if variant.variant_id == "python":
        python_constraint = _required_toolchain_constraint(
            effective_toolchain_constraints, "python"
        )
        python_toolchain = discover_python_toolchain(
            **_toolchain_discovery_options(
                python_constraint.constraint,
                operator_environment="PYTHON",
            )
        )
        build_request = {
            "effective_revision_digest": effective.identity.uri,
            "builder_id": "builder:python-bytecode@1",
            "toolchain_digest": python_toolchain.identity,
            "sandbox_profile": UNSANDBOXED_HOST_BUILD_PROFILE,
            "requested_privileges": list(UNSANDBOXED_HOST_BUILD_PRIVILEGES),
            "allowed_outputs": ["python-bytecode"],
        }
        validators = (PythonSyntaxValidator(),)
        scanner_rules = baseline_python_rules()
        scanner_id = "scanner:sample-host-python@2"
        runtime_command = python_toolchain.command
        runtime_toolchain = python_toolchain
        observed_toolchains = (python_toolchain,)
        builder = PythonBuildAdapter(
            artifact_store,
            python_toolchain,
            clock=lambda: FIXED_TIME,
            authorization_verifier=live_build_verifier,
        )
    elif variant.variant_id == "cpp":
        toolchain = cpp_toolchain or discover_cpp_toolchain()
        bazel_build_options = bazel_sdk_build_options(toolchain.environment)
        build_request = {
            "effective_revision_digest": effective.identity.uri,
            "builder_id": "builder:cpp-native@1",
            "toolchain_digest": toolchain.identity,
            "sandbox_profile": UNSANDBOXED_HOST_BUILD_PROFILE,
            "requested_privileges": list(UNSANDBOXED_HOST_BUILD_PRIVILEGES),
            "allowed_outputs": ["native-executable"],
        }
        validators = (
            CppSourceValidator(),
            CppPortableLifetimeValidator(),
            CppTranslationUnitIncludeValidator(),
        )
        scanner_rules = baseline_cpp_rules()
        scanner_id = "scanner:sample-host-cpp@1"
        toolchain_output_field = "compiler_identity"
        builder = CppBuildAdapter(
            artifact_store,
            toolchain,
            clock=lambda: FIXED_TIME,
            authorization_verifier=live_build_verifier,
        )
        observed_toolchains = (toolchain,)
    elif variant.variant_id == "rust":
        toolchain = discover_rust_toolchain()
        build_request = {
            "effective_revision_digest": effective.identity.uri,
            "builder_id": "builder:rust-native@1",
            "toolchain_digest": toolchain.identity,
            "sandbox_profile": UNSANDBOXED_HOST_BUILD_PROFILE,
            "requested_privileges": list(UNSANDBOXED_HOST_BUILD_PRIVILEGES),
            "allowed_outputs": ["native-executable"],
        }
        validators = (RustSourceValidator(),)
        scanner_rules = baseline_rust_rules()
        scanner_id = "scanner:sample-host-rust@1"
        toolchain_output_field = "compiler_identity"
        builder = RustBuildAdapter(
            artifact_store,
            toolchain,
            clock=lambda: FIXED_TIME,
            authorization_verifier=live_build_verifier,
        )
        observed_toolchains = (toolchain,)
    elif variant.variant_id == "swift":
        swift_constraint = _required_toolchain_constraint(
            effective_toolchain_constraints, "swift"
        )
        configured = dict(os.environ)
        configured["CXX"] = " ".join(swift_constraint.constraint.command)
        toolchain = discover_cpp_toolchain(configured)
        build_request = {
            "effective_revision_digest": effective.identity.uri,
            "builder_id": "builder:swift-native@1",
            "toolchain_digest": toolchain.identity,
            "sandbox_profile": UNSANDBOXED_HOST_BUILD_PROFILE,
            "requested_privileges": list(UNSANDBOXED_HOST_BUILD_PRIVILEGES),
            "allowed_outputs": ["native-executable"],
        }
        validators = (SwiftSourceValidator(),)
        scanner_rules = baseline_swift_rules()
        scanner_id = "scanner:sample-host-swift@1"
        toolchain_output_field = "compiler_identity"
        builder = SwiftBuildAdapter(
            artifact_store,
            toolchain,
            clock=lambda: FIXED_TIME,
            authorization_verifier=live_build_verifier,
        )
        observed_toolchains = (toolchain,)
    elif variant.variant_id == "javascript":
        node_constraint = _required_toolchain_constraint(
            effective_toolchain_constraints, "node"
        )
        toolchain = discover_node_toolchain(
            **_toolchain_discovery_options(
                node_constraint.constraint,
                operator_environment="NODE",
            )
        )
        build_request = {
            "effective_revision_digest": effective.identity.uri,
            "builder_id": "builder:javascript-node-check@1",
            "toolchain_digest": toolchain.identity,
            "sandbox_profile": UNSANDBOXED_HOST_BUILD_PROFILE,
            "requested_privileges": list(UNSANDBOXED_HOST_BUILD_PRIVILEGES),
            "allowed_outputs": ["javascript-checked-bundle"],
        }
        validators = (JavaScriptSourceValidator(),)
        scanner_rules = baseline_javascript_rules()
        scanner_id = "scanner:sample-host-javascript@1"
        runtime_command = toolchain.command
        runtime_toolchain = toolchain
        observed_toolchains = (toolchain,)
        builder = JavaScriptBuildAdapter(
            artifact_store,
            toolchain,
            clock=lambda: FIXED_TIME,
            authorization_verifier=live_build_verifier,
        )
    elif variant.variant_id == "rust-javascript-full-stack":
        node_constraint = _required_toolchain_constraint(
            effective_toolchain_constraints, "node"
        )
        toolchain = RustJavaScriptToolchain(
            rust=discover_rust_toolchain(),
            node=discover_node_toolchain(
                **_toolchain_discovery_options(
                    node_constraint.constraint,
                    operator_environment="NODE",
                )
            ),
        )
        composite_toolchain = toolchain
        toolchain.require_unchanged()
        build_request = {
            "effective_revision_digest": effective.identity.uri,
            "builder_id": "builder:rust-javascript-full-stack@1",
            "toolchain_digest": toolchain.identity,
            "sandbox_profile": UNSANDBOXED_HOST_BUILD_PROFILE,
            "requested_privileges": list(UNSANDBOXED_HOST_BUILD_PRIVILEGES),
            "allowed_outputs": [
                "javascript-checked-bundle",
                "native-executable",
            ],
        }
        validators = (RustSourceValidator(), JavaScriptSourceValidator())
        scanner_rules = (*baseline_rust_rules(), *baseline_javascript_rules())
        scanner_id = "scanner:sample-host-rust-javascript@1"
        runtime_command = toolchain.node.command
        runtime_toolchain = toolchain.node
        observed_toolchains = (toolchain.rust, toolchain.node)
        builder = RustJavaScriptBuildAdapter(
            artifact_store,
            toolchain,
            clock=lambda: FIXED_TIME,
            authorization_verifier=live_build_verifier,
        )
    else:
        raise SampleFailure(
            f"unsupported sample execution variant: {variant.variant_id}"
        )
    if variant.variant_id != "cpp":
        validators = (*validators, CppTranslationUnitIncludeValidator())
    selected_build_systems = tuple(
        item
        for item in ordered_flavors
        if item.flavor.definition.primary_axis is FlavorAxis.BUILD_SYSTEM
    )
    if any(
        item.flavor.definition.coordinate.name == "build-bazel"
        for item in selected_build_systems
    ):
        allowed_outputs = build_request["allowed_outputs"]
        assert isinstance(allowed_outputs, list)
        allowed_outputs.append(BAZEL_DEPENDENCY_EVIDENCE_OUTPUT)
        bazel_toolchain = discover_bazel_toolchain()
        builder = BazelConformanceBuildAdapter(
            builder,
            bazel_toolchain,
            artifact_store,
            authorization_verifier=live_build_verifier,
            clock=lambda: FIXED_TIME,
            cache_root=(None if object_root is None else object_root / "bazel"),
            build_options=bazel_build_options,
        )
        observed_toolchains = (*observed_toolchains, bazel_toolchain)
    build_cache = None
    if object_root is not None and not planning_only:
        build_cache = CachedBuildAdapter(
            builder,
            object_root=object_root,
            project_root=Path(__file__).resolve().parents[3],
            namespace_material={
                "variant": variant.variant_id,
                "toolchains": [
                    getattr(item, "identity", None) for item in observed_toolchains
                ],
                "build_system_flavors": [
                    item.flavor.definition.coordinate.uri
                    for item in selected_build_systems
                ],
            },
        )
        builder = build_cache
    if recipe.managed_sbom_graph is None:
        raise SampleFailure("sample recipe omitted its managed dependency graph")
    observed_components, observed_edges = _toolchain_sbom_observations(
        recipe.managed_sbom_graph.root_ref,
        observed_toolchains,
    )
    toolchain_commands: list[tuple[str, ...]] = []
    for observed_toolchain in observed_toolchains:
        command = getattr(observed_toolchain, "command", None)
        if (
            not isinstance(command, tuple)
            or not command
            or any(not isinstance(item, str) or not item for item in command)
        ):
            raise SampleFailure("sample toolchain lacks an exact executable command")
        toolchain_commands.append(command)
    workspace_store = WorkspaceTreeStore(runtime_root / "workspace")
    project = discover_project(sample_root)
    if project is None:
        raise SampleFailure("sample source-intelligence policy is unavailable")
    workspace_source_intelligence = select_source_intelligence_provider(
        project.definition.source_intelligence,
        SourceIntelligenceStage.SOURCE_GENERATION,
    )
    events = LifecycleEventStoreAdapter(AppendOnlyEventStore(runtime_root / "events"))
    acceptance_arguments = tuple(
        invocation["arguments"]
        for invocation in execution["invocations"]
        if isinstance(invocation, dict)
    )
    request = GenerationRequest(
        locked_authority=authority,
        component_revision=effective.identity,
        generation_context=GenerationContextBinding(
            component_revision=effective.identity,
            component_generation_plan_identity=canonical_identity(
                {
                    "lock": authority.lock.identity.uri,
                    "component": effective.identity.uri,
                }
            ),
            generation_key_identity=canonical_identity(
                {
                    "component": effective.identity.uri,
                    "execution_plan": execution_plan.identity.uri,
                }
            ),
            context_manifest_identity=canonical_identity(
                {"component": effective.identity.uri, "prompt": recipe.prompt()}
            ),
            complexity_decision_identity=canonical_identity(
                {"component": effective.identity.uri, "bounded": True}
            ),
            prompt_identity=ContentIdentity.parse_uri(
                "sha256:" + hashlib.sha256(recipe.prompt().encode("utf-8")).hexdigest()
            ),
            generation_recipe_identity=ContentIdentity.parse_uri(recipe.identity),
            workspace_allocation_identity=canonical_identity(
                {
                    "component": effective.identity.uri,
                    "workspace": (f"samples/{sample_id}/{variant.variant_id}"),
                }
            ),
            workspace_reference=(f"samples/{sample_id}/{variant.variant_id}"),
            prompt=recipe.prompt(),
        ),
        execution_plan=execution_plan,
        build_request_declaration=BuildRequestDeclaration.from_dict(
            {
                "schema": BuildRequestDeclaration.SCHEMA,
                **build_request,
            }
        ),
        workspace_reference=(f"samples/{sample_id}/{variant.variant_id}"),
        generated_test_suite_policy=GeneratedTestSuitePolicy(
            recipe.identity,
            recipe.non_acceptance_document_paths,
            acceptance_arguments,
        ),
        managed_sbom_graph=recipe.managed_sbom_graph,
    )
    orchestrator = GenerationOrchestrator(
        readiness_provider=_ExactSampleReadiness(
            loaded.specification_set.identity.uri,
            flavor_specification_ids,
            skill_ids,
            execution_identity.uri,
        ),
        model_provider=model,
        validator=PipelineValidatorAdapter(
            ValidationPipeline(
                validators,
                required_categories=(
                    ("syntax", "correctness")
                    if variant.variant_id == "cpp"
                    else ("syntax",)
                ),
            )
        ),
        classifier=GeneratedTreeSecurityClassifier(
            policy,
            RuleBasedSourceScanner(scanner_id, scanner_rules),
            model.provider_id,
            "sample-local-trust-root",
        ),
        build_authorizer=PolicyBuildAuthorizer(
            policy,
            "sample-conformance-runner",
            "compile exact generated sample source in an acknowledged unsandboxed "
            "host process",
            yolo_acknowledged=allow_host_execution,
            clock=lambda: FIXED_TIME,
        ),
        builder=builder,
        dependency_resolver=CycloneDxLifecycleResolver(
            managed_graph=recipe.managed_sbom_graph,
            observer=PortableHostDependencyObserver(
                toolchain_commands=tuple(toolchain_commands),
            ),
            evidence_path=runtime_root / "evidence" / "resolved-sbom.cdx.json",
            additional_components=observed_components,
            additional_edges=observed_edges,
        ),
        generated_test_runner=_SampleGeneratedTestRunner(
            sample_root=sample_root,
            runtime_root=runtime_root,
            recipe=recipe,
            model=model,
            execution_contract=execution,
            variant=variant,
            policy=policy,
            effective_revision_digest=effective.identity.uri,
            runtime_command=runtime_command,
            runtime_toolchain=runtime_toolchain,
            expected_toolchain_identity=str(build_request["toolchain_digest"]),
            toolchain_output_field=toolchain_output_field,
            composite_toolchain=composite_toolchain,
            allow_host_execution=allow_host_execution,
            input_closure=input_closures.generation,
        ),
        acceptance_runner=_SampleIndependentAcceptanceRunner(
            sample_id=sample_id,
            sample_root=sample_root,
            runtime_root=runtime_root,
            execution_contract=execution,
            oracle_results=oracle_results,
            acceptance_suite_identity=acceptance_suite_identity,
            variant=variant,
            policy=policy,
            effective_revision_digest=effective.identity.uri,
            runtime_command=runtime_command,
            runtime_toolchain=runtime_toolchain,
            expected_toolchain_identity=str(build_request["toolchain_digest"]),
            toolchain_output_field=toolchain_output_field,
            composite_toolchain=composite_toolchain,
            allow_host_execution=allow_host_execution,
            input_closure=input_closures.verifier,
        ),
        workspace=WorkspaceTreeAdapter(
            workspace_store,
            source_intelligence=workspace_source_intelligence,
        ),
        event_store=events,
    )
    _require_sample_inputs_unchanged(input_closures.generation, label="generation")
    _require_sample_inputs_unchanged(input_closures.verifier, label="verifier")
    authority_catalog.require_unchanged(nodes=authority_plan.nodes)
    try:
        lifecycle_result = HostComponentLifecycleSession(orchestrator, request).run()
        run = lifecycle_result.run
    finally:
        _require_sample_inputs_unchanged(input_closures.generation, label="generation")
        _require_sample_inputs_unchanged(input_closures.verifier, label="verifier")
    if run.status is not GenerationStatus.COMPLETE or run.provenance is None:
        raise SampleFailure("sample generation lifecycle did not complete")
    if model.calls != ["plan", "generate"]:
        raise SampleFailure(
            "sample did not execute specification planning and generation"
        )
    lifecycle_steps = tuple(item.step_id for item in run.lifecycle_executions)
    if lifecycle_steps != _EXPECTED_LIFECYCLE_STEPS:
        raise SampleFailure("sample skipped a concrete generation lifecycle step")
    if len(events.stream(run.run_id)) != len(run.events):
        raise SampleFailure("sample lifecycle event stream is incomplete")
    build = run.step("build")
    dependency_resolution_step = run.step("resolve-dependencies")
    build_authorization = run.step("authorize-build")
    classification_step = run.step("classify")
    generated_test_step = run.step("test-generated")
    acceptance_step = run.step("verify-independent")
    commit = run.step("commit-tree")
    assert (
        build is not None
        and dependency_resolution_step is not None
        and build_authorization is not None
        and classification_step is not None
        and generated_test_step is not None
        and acceptance_step is not None
        and commit is not None
    )
    if build_authorization.output.get(
        "profile"
    ) != SecurityProfile.YOLO.value or "MAXIMUM PRIVILEGE" not in str(
        build_authorization.output.get("warning", "")
    ):
        raise SampleFailure("unsandboxed host build lacks explicit yolo authorization")
    invocations = execution["invocations"]
    assert isinstance(invocations, list)
    first_invocation = invocations[0]
    assert isinstance(first_invocation, dict)
    first_arguments = first_invocation["arguments"]
    assert isinstance(first_arguments, list)
    compiled = _compiled_sample_artifact(
        sample_root=sample_root,
        runtime_root=runtime_root,
        execution_contract=execution,
        variant=variant,
        build=build.output,
        seed_arguments=first_arguments,
        runtime_command=runtime_command,
        runtime_toolchain=runtime_toolchain,
        expected_toolchain_identity=str(build_request["toolchain_digest"]),
        toolchain_output_field=toolchain_output_field,
        composite_toolchain=composite_toolchain,
    )
    built_toolchain = compiled.built_toolchain
    compiled_files = list(compiled.compiled_files)
    compiled_relative = compiled.compiled_entrypoint
    required_compiled_files = compiled.required_compiled_files
    baseline_execution = compiled.execution
    accepted_root = workspace_store.resolve(request.workspace_reference)
    generated_files = model.generated_files
    if generated_files is None:
        raise SampleFailure("sample compiler did not emit generated source")
    accepted_files = (
        _accepted_source_files(accepted_root) if accepted_root is not None else {}
    )
    if accepted_files != generated_files:
        raise SampleFailure("accepted sample source differs from generated source")
    suite_content = accepted_files.get(GENERATED_TEST_SUITE_PATH)
    if suite_content is None:
        raise SampleFailure("accepted source omits its generated implementation tests")
    acceptance_arguments = tuple(
        invocation["arguments"]
        for invocation in execution["invocations"]
        if isinstance(invocation, dict)
    )
    try:
        generated_test_suite = validate_generated_test_suite(
            suite_content,
            recipe_identity=recipe.identity,
            specification_references=recipe.non_acceptance_document_paths,
            acceptance_arguments=acceptance_arguments,
        )
    except GeneratedTestSuiteError as exc:
        raise SampleFailure(
            "accepted generated implementation-test suite is invalid: " + exc.message
        ) from exc
    if (
        model.generation is None
        or model.generation.generated_test_suite_identity
        != generated_test_suite.content_identity
    ):
        raise SampleFailure(
            "accepted generated implementation tests differ from generation provenance"
        )
    generated_case_results_value = generated_test_step.output.get("case_results")
    if not isinstance(generated_case_results_value, list) or any(
        not isinstance(item, dict) for item in generated_case_results_value
    ):
        raise SampleFailure("generated-test lifecycle omitted exact case results")
    generated_case_results = [dict(item) for item in generated_case_results_value]
    if (
        generated_test_step.output.get("passed") is not True
        or generated_test_step.output.get("test_suite_identity")
        != generated_test_suite.content_identity
        or generated_test_step.output.get("total") != len(generated_test_suite.cases)
        or generated_test_step.output.get("categories")
        != sorted(generated_test_suite.categories)
        or [item.get("case_id") for item in generated_case_results]
        != list(generated_test_suite.case_ids)
        or any(
            item.get("verification_source") != "generated-implementation-test"
            for item in generated_case_results
        )
    ):
        raise SampleFailure(
            "generated-test lifecycle result does not match the admitted suite"
        )
    classification = _classification_from_output(classification_step.output)
    independent_results_value = acceptance_step.output.get("case_results")
    if not isinstance(independent_results_value, list) or any(
        not isinstance(item, dict) for item in independent_results_value
    ):
        raise SampleFailure("independent acceptance omitted exact case results")
    independent_results = [dict(item) for item in independent_results_value]
    runtime_probe_case_id = acceptance_step.output.get(
        "post_build_runtime_probe_case_id"
    )
    if (
        acceptance_step.output.get("passed") is not True
        or acceptance_step.output.get("runner_id")
        != _SampleIndependentAcceptanceRunner.runner_id
        or acceptance_step.output.get("test_suite_identity")
        != acceptance_suite_identity
        or acceptance_step.output.get("total") != len(invocations) + 1
        or acceptance_step.output.get("post_build_runtime_probe_count") != 1
        or not isinstance(runtime_probe_case_id, str)
        or any(
            item.get("verification_source")
            not in {"pinned-oracle", "post-build-runtime-oracle"}
            for item in independent_results
        )
    ):
        raise SampleFailure("independent acceptance result is incomplete or unbound")
    case_results: list[dict[str, object]] = [
        *generated_case_results,
        *independent_results,
    ]
    _require_sample_inputs_unchanged(input_closures.verifier, label="verifier")
    primary_case = _primary_pinned_case(
        case_results,
        str(first_invocation["case_id"]),
    )
    loaded.require_unchanged(sample_root)
    generation_provenance = _coding_cli_generation_provenance(model)
    source_sbom = dependency_resolution_step.output.get("source_bom")
    resolved_sbom = dependency_resolution_step.output.get("resolved_bom")
    resolved_sbom_path_value = dependency_resolution_step.output.get(
        "resolved_bom_path"
    )
    if (
        not isinstance(source_sbom, Mapping)
        or not isinstance(resolved_sbom, Mapping)
        or not isinstance(resolved_sbom_path_value, str)
    ):
        raise SampleFailure("dependency-resolution lifecycle evidence is incomplete")
    if (
        model.generation is None
        or source_sbom != model.generation.source_sbom.to_dict()
    ):
        raise SampleFailure(
            "dependency-resolution lifecycle did not bind the generated source BOM"
        )
    resolved_sbom_path = Path(resolved_sbom_path_value)
    if (
        resolved_sbom_path.is_symlink()
        or not resolved_sbom_path.is_file()
        or not resolved_sbom_path.resolve().is_relative_to(runtime_root.resolve())
    ):
        raise SampleFailure("resolved SBOM lifecycle evidence path is unsafe")
    _require_sample_inputs_unchanged(input_closures.generation, label="generation")
    _require_sample_inputs_unchanged(input_closures.verifier, label="verifier")
    accept_cached_generation = getattr(model.source_generator, "accept", None)
    if callable(accept_cached_generation) and model.generation is not None:
        accept_cached_generation(model.generation)
    return {
        "specification_identity": loaded.specification_set.identity.uri,
        "recipe_identity": recipe.identity,
        "flavor_specification_identities": list(flavor_specification_ids),
        "resolved_target": resolved_targets,
        "selected_flavor_identities": [
            item.identity.uri for item in run.locked_authority.selected_flavors
        ],
        "component_lock_identity": authority.lock.identity.uri,
        "component_lock_evidence": authority_evidence.relative_to(
            runtime_root
        ).as_posix(),
        "generation_skills": [item.to_dict() for item in recipe.resolved_skills],
        "model_selector": source_cache_model_selector(
            recipe.model_for(coding_cli), path="sample.correctness_evidence.model"
        ),
        "model_scope_identity": (
            None if recipe.model_scope is None else recipe.model_scope.identity.uri
        ),
        "requirement_id": execution["requirement_id"],
        "scenario_id": execution["scenario_id"],
        "component_authoring_identity": effective.authoring_identity.uri,
        "execution_variant": variant.variant_id,
        "implementation_language": variant.variant_id,
        "implementation_languages": list(variant.languages),
        "source_snapshot_identity": None,
        "generated_from_specification": True,
        "generation_input_closure": _sample_input_closure_report(
            input_closures.generation
        ),
        "verifier_input_closure": _sample_input_closure_report(input_closures.verifier),
        **generation_provenance,
        "source_sbom_identity": ContentIdentity.from_dict(
            source_sbom["bom_identity"]
        ).uri,
        "resolved_sbom_identity": ContentIdentity.from_dict(
            resolved_sbom["bom_identity"]
        ).uri,
        "source_sbom": dict(source_sbom),
        "resolved_sbom": dict(resolved_sbom),
        "dependency_resolution_identity": dependency_resolution_step.output[
            "resolution_identity"
        ],
        "resolved_sbom_path": resolved_sbom_path.relative_to(runtime_root).as_posix(),
        "generation_run_id": run.run_id,
        "model_stages": list(model.calls),
        "model_routes": [
            {
                "stage_id": stage.stage_id,
                "endpoint_id": route.selected_endpoint_id,
                "route_digest": route.digest,
            }
            for stage, route in zip(
                execution_plan.model_stages,
                execution_plan.route_decisions,
                strict=True,
            )
        ],
        "lifecycle_steps": list(lifecycle_steps),
        "accepted_tree_identity": run.provenance.accepted_tree_identity.uri,
        "workspace_reference": request.workspace_reference,
        "workspace_tree_digest": commit.output["tree_digest"],
        "accepted_source_intelligence": commit.output["source_intelligence"],
        "accepted_source_intelligence_status": (
            commit.output["source_intelligence_status"]["state"]
        ),
        "accepted_source_intelligence_reason_code": (
            commit.output["source_intelligence_status"].get("reason_code")
        ),
        "build_artifact_identity": build.output["artifact_digest"],
        "build_authorization_id": build_authorization.output["authorization_id"],
        "build_security_profile": build_authorization.output["profile"],
        "build_toolchain_identity": built_toolchain,
        "build_consumed_source_files": list(
            build.output.get(
                "consumed_source_files",
                build.output.get("consumed_backend_files", ()),
            )
        ),
        "build_checked_source_files": list(
            build.output.get(
                "checked_files",
                build.output.get("checked_frontend_files", ()),
            )
        ),
        "toolchain_constraints": [
            item.to_dict() for item in effective_toolchain_constraints
        ],
        "compiled_files": compiled_files,
        "compiled_entrypoint": compiled_relative,
        "compiled_entrypoints": list(required_compiled_files),
        "acceptance_contract_identity": execution_identity.uri,
        "generation_interface_identity": execution_document.identity,
        "acceptance_oracle_identity": oracle_reference.identity.uri,
        "acceptance_oracle_excluded_from_generation_request": True,
        "post_build_runtime_probe_case_id": runtime_probe_case_id,
        "post_build_runtime_probe_count": acceptance_step.output[
            "post_build_runtime_probe_count"
        ],
        "generated_test_runner_id": generated_test_step.output["runner_id"],
        "generated_test_execution_profile": generated_test_step.output[
            "execution_profile"
        ],
        "generated_test_case_count": len(generated_test_suite.cases),
        "generated_test_categories": sorted(generated_test_suite.categories),
        "independent_acceptance_runner_id": acceptance_step.output["runner_id"],
        "independent_acceptance_suite_identity": acceptance_step.output[
            "test_suite_identity"
        ],
        "independent_acceptance_execution_profile": acceptance_step.output[
            "execution_profile"
        ],
        "execution_case_count": len(case_results),
        "execution_cases": case_results,
        "execution_artifact_tree_identity": (baseline_execution.artifact_tree_digest),
        "execution_entrypoint_identity": baseline_execution.entrypoint_digest,
        "execution_auxiliary_artifacts": [
            artifact.identity_document()
            for artifact in baseline_execution.auxiliary_artifacts
        ],
        "execution_auxiliary_results": primary_case["auxiliary_results"],
        "execution_authorization_id": primary_case["execution_authorization_id"],
        "execution_authorization_classification_digest": (
            primary_case["execution_authorization_classification_digest"]
        ),
        "source_security_classification_digest": classification.digest,
        "source_security_profile": classification.profile.value,
        "execution_security_profile": primary_case["execution_security_profile"],
        "execution_mode": primary_case["execution_mode"],
        "execution_stdout_digest": primary_case["stdout_digest"],
        "execution_stderr_digest": primary_case["stderr_digest"],
        "result": primary_case["result"],
        "_operational_build_cache": (
            None if build_cache is None else build_cache.report()
        ),
        "passed": True,
    }
