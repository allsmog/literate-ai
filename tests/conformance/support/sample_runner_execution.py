"""Compiled artifact execution, test/acceptance runners, and SBOM observations."""

from __future__ import annotations

from collections.abc import (
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from literate_ai.adapters.builders import RustJavaScriptToolchain
from literate_ai.adapters.lifecycle import (
    AuthorizedHostArtifactRunner,
    HostArtifactExecution,
    HostArtifactExecutionError,
    HostAuxiliaryArtifact,
)
from literate_ai.adapters.models import GenerationRecipe
from literate_ai.contracts import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.ports import AUTHORIZED_EXECUTION_PROFILE
from literate_ai.projects import PinnedInputClosure
from literate_ai.security import (
    AuthorizationRevocationSet,
    LiveObservationExecutionAuthorizationVerifier,
    SecurityClassification,
    SecurityPolicy,
)
from tests.conformance.support.runtime_oracles import (
    _release_analysis_result,
    _release_dashboard_from_analysis,
    create_post_build_probe,
)
from tests.conformance.support.sample_runner_compiler import _SpecificationCompilerModel
from tests.conformance.support.sample_runner_diagnostics import (
    FIXED_TIME,
    SampleFailure,
    _generated_application_rejection,
    _GeneratedApplicationRejected,
    _GeneratedBehaviorMismatch,
    _GeneratedCandidateRejected,
    _IndependentApplicationRejected,
    _IndependentBehaviorMismatch,
    _IndependentCandidateRejected,
)
from tests.conformance.support.sample_runner_flavors import _classification_from_output
from tests.conformance.support.sample_runner_variants import (
    _ExecutionVariant,
    _independent_verification_cases,
    _require_result_matches_shape,
    _require_sample_inputs_unchanged,
)


@dataclass(frozen=True, slots=True)
class _CompiledSampleArtifact:
    built_toolchain: str
    compiled_files: tuple[str, ...]
    compiled_entrypoint: str
    required_compiled_files: tuple[str, ...]
    execution: HostArtifactExecution


def _compiled_sample_artifact(
    *,
    sample_root: Path,
    runtime_root: Path,
    execution_contract: Mapping[str, object],
    variant: _ExecutionVariant,
    build: Mapping[str, object],
    seed_arguments: list[object],
    runtime_command: tuple[str, ...] | None,
    runtime_toolchain,
    expected_toolchain_identity: str,
    toolchain_output_field: str,
    composite_toolchain: RustJavaScriptToolchain | None,
) -> _CompiledSampleArtifact:
    """Validate one build result and bind its exact executable observation."""

    built_toolchain = build.get(toolchain_output_field)
    if built_toolchain != expected_toolchain_identity:
        raise SampleFailure("sample build used a different exact toolchain")
    if variant.variant_id == "rust-javascript-full-stack":
        if composite_toolchain is None or (
            build.get("compiler_identity") != composite_toolchain.rust.identity
            or build.get("runtime_identity") != composite_toolchain.node.identity
        ):
            raise SampleFailure(
                "full-stack build used a different compiler or runtime identity"
            )
    if runtime_command is not None and variant.variant_id in {
        "javascript",
        "rust-javascript-full-stack",
    }:
        output_command = build.get("runtime_command")
        if (
            not isinstance(output_command, list)
            or tuple(output_command) != runtime_command
        ):
            raise SampleFailure("sample build reported a different runtime command")

    compiled_value = build.get("compiled_files")
    if not isinstance(compiled_value, list) or any(
        not isinstance(item, str) for item in compiled_value
    ):
        raise SampleFailure("sample build reported invalid compiled files")
    compiled_files = tuple(compiled_value)
    backend_relative: str | None = None
    if variant.variant_id == "python":
        compiled_relative = "source/main.pyc"
        required_compiled_files = (compiled_relative,)
    elif variant.variant_id in {"cpp", "rust", "swift"}:
        compiled_relative = str(build.get("executable_file", ""))
        required_compiled_files = (compiled_relative,)
    elif variant.variant_id == "javascript":
        compiled_relative = str(build.get("entrypoint_file", ""))
        required_compiled_files = (compiled_relative,)
    else:
        compiled_relative = str(build.get("frontend_entrypoint_file", ""))
        backend_relative = str(build.get("backend_executable_file", ""))
        required_compiled_files = (compiled_relative, backend_relative)
    if any(path not in compiled_files for path in required_compiled_files):
        raise SampleFailure("declared sample entrypoint was not compiled")

    artifact_root = Path(str(build["artifact_path"])).resolve(strict=True)
    for relative in required_compiled_files:
        compiled_entrypoint = artifact_root.joinpath(*Path(relative).parts)
        if not compiled_entrypoint.is_file():
            raise SampleFailure("compiled sample entrypoint artifact is missing")

    dependencies = execution_contract["dependencies"]
    assert isinstance(dependencies, list)
    support_paths = (
        (sample_root.resolve().parents[1] / "src",)
        if dependencies == ["literate-ai"]
        else ()
    )
    auxiliary_artifacts: tuple[HostAuxiliaryArtifact, ...] = ()
    if backend_relative is not None:
        auxiliary_artifacts = (
            HostAuxiliaryArtifact.create(
                artifact_digest=str(build["artifact_digest"]),
                artifact_root=artifact_root,
                entrypoint=backend_relative,
                role="backend",
            ),
        )
    if runtime_toolchain is not None:
        runtime_toolchain.require_unchanged()
    baseline_execution = HostArtifactExecution.create(
        language=variant.variant_id,
        artifact_digest=str(build["artifact_digest"]),
        artifact_root=artifact_root,
        entrypoint=compiled_relative,
        arguments=seed_arguments,
        support_paths=support_paths,
        runtime_root=runtime_root,
        runtime_command=runtime_command,
        runtime_toolchain=(
            runtime_toolchain
            if variant.variant_id in {"javascript", "rust-javascript-full-stack"}
            else None
        ),
        auxiliary_artifacts=auxiliary_artifacts,
    )
    assert isinstance(built_toolchain, str)
    return _CompiledSampleArtifact(
        built_toolchain,
        compiled_files,
        compiled_relative,
        required_compiled_files,
        baseline_execution,
    )


def _execute_sample_case(
    *,
    baseline_execution: HostArtifactExecution,
    case_id: str,
    arguments: list[object],
    expected_result: object,
    verification_source: str,
    result_shape: object,
    variant: _ExecutionVariant,
    runtime_toolchain,
    effective_revision_digest: str,
    classification: SecurityClassification,
    policy: SecurityPolicy,
    allow_host_execution: bool,
) -> dict[str, object]:
    """Execute one exact case without conflating generated and verifier authority."""

    _require_result_matches_shape(expected_result, result_shape)
    host_execution = baseline_execution.with_arguments(arguments)
    if runtime_toolchain is not None:
        runtime_toolchain.require_unchanged()
    observation = host_execution.observation_request(
        effective_revision_digest=effective_revision_digest,
        source_digests=classification.source_digests,
    )
    execution_authorization = policy.authorize_observation(
        classification,
        observation,
        actor="sample-conformance-runner",
        reason=(
            "execute one current generated implementation test against the exact "
            "compiled sample entrypoint as an acknowledged host process"
            if verification_source == "generated-implementation-test"
            else "execute one withheld verifier case against the exact compiled "
            "sample entrypoint as an acknowledged host process"
        ),
        issued_at=FIXED_TIME,
        expires_at=FIXED_TIME + timedelta(minutes=5),
        yolo_acknowledged=True,
    )
    try:
        execution_result = AuthorizedHostArtifactRunner(
            host_execution_acknowledged=allow_host_execution,
            authorization_verifier=LiveObservationExecutionAuthorizationVerifier(
                lambda: AuthorizationRevocationSet()
            ),
            clock=lambda: FIXED_TIME + timedelta(seconds=1),
        ).run(host_execution, observation, execution_authorization)
    except HostArtifactExecutionError as exc:
        candidate_rejection = _generated_application_rejection(
            verification_source=verification_source,
            case_id=case_id,
            expected_result=expected_result,
            execution_error=exc,
        )
        if candidate_rejection is not None:
            raise candidate_rejection from exc
        raise
    if runtime_toolchain is not None:
        runtime_toolchain.require_unchanged()
    result = execution_result.result
    auxiliary_results = [
        {
            "role": item.role,
            "result": item.result,
            "stdout_digest": item.stdout_digest,
            "stderr_digest": item.stderr_digest,
        }
        for item in execution_result.auxiliary_results
    ]
    if variant.variant_id == "rust-javascript-full-stack":
        if len(arguments) != 1 or not isinstance(arguments[0], dict):
            raise SampleFailure(
                "full-stack execution requires one release snapshot argument"
            )
        if len(auxiliary_results) != 1 or auxiliary_results[0]["role"] != "backend":
            raise SampleFailure(
                "full-stack execution did not expose exactly one backend result"
            )
        if verification_source != "generated-implementation-test":
            expected_analysis = _release_analysis_result(arguments[0])
            observed_analysis = auxiliary_results[0]["result"]
            if canonical_json_bytes(observed_analysis) != canonical_json_bytes(
                expected_analysis
            ):
                raise _IndependentBehaviorMismatch(
                    case_id=case_id,
                    verification_source=verification_source,
                    expected_result=expected_analysis,
                    observed_result=observed_analysis,
                )
            if canonical_json_bytes(
                _release_dashboard_from_analysis(expected_analysis)
            ) != canonical_json_bytes(expected_result):
                raise SampleFailure(
                    "full-stack acceptance oracle does not match its backend-to-"
                    "frontend protocol"
                )
    elif auxiliary_results:
        raise SampleFailure(
            "single-role host execution unexpectedly reported an auxiliary role"
        )
    try:
        _require_result_matches_shape(result, result_shape)
    except SampleFailure as exc:
        if verification_source == "generated-implementation-test":
            raise _GeneratedBehaviorMismatch(
                case_id=case_id,
                expected_result=expected_result,
                observed_result=result,
            ) from exc
        raise _IndependentBehaviorMismatch(
            case_id=case_id,
            verification_source=verification_source,
            expected_result=expected_result,
            observed_result=result,
        ) from exc
    if canonical_json_bytes(result) != canonical_json_bytes(expected_result):
        if verification_source == "generated-implementation-test":
            raise _GeneratedBehaviorMismatch(
                case_id=case_id,
                expected_result=expected_result,
                observed_result=result,
            )
        raise _IndependentBehaviorMismatch(
            case_id=case_id,
            verification_source=verification_source,
            expected_result=expected_result,
            observed_result=result,
        )
    return {
        "case_id": case_id,
        "passed": True,
        "verification_source": verification_source,
        "result": result,
        "artifact_digest": host_execution.artifact_digest,
        "artifact_tree_digest": host_execution.artifact_tree_digest,
        "entrypoint_digest": host_execution.entrypoint_digest,
        "harness_digest": host_execution.harness_digest,
        "observation_request_identity": canonical_identity(observation.to_dict()).uri,
        "execution_authorization_id": execution_authorization.authorization_id,
        "observation_request": observation.to_dict(),
        "execution_authorization": execution_authorization.to_dict(),
        "execution_authorization_classification_digest": (
            execution_authorization.classification_digest
        ),
        "execution_security_profile": execution_authorization.profile.value,
        "execution_mode": execution_result.execution_mode,
        "stdout_digest": execution_result.stdout_digest,
        "stderr_digest": execution_result.stderr_digest,
        "auxiliary_results": auxiliary_results,
    }


class _SampleGeneratedTestRunner:
    """Run recipe-bound generated cases before the workspace tree is accepted."""

    runner_id = "tester:sample-generated-implementation@1"

    def __init__(
        self,
        *,
        sample_root: Path,
        runtime_root: Path,
        recipe: GenerationRecipe,
        model: _SpecificationCompilerModel,
        execution_contract: Mapping[str, object],
        variant: _ExecutionVariant,
        policy: SecurityPolicy,
        effective_revision_digest: str,
        runtime_command: tuple[str, ...] | None,
        runtime_toolchain,
        expected_toolchain_identity: str,
        toolchain_output_field: str,
        composite_toolchain: RustJavaScriptToolchain | None,
        allow_host_execution: bool,
        input_closure: PinnedInputClosure,
    ) -> None:
        self.sample_root = sample_root
        self.runtime_root = runtime_root
        self.recipe = recipe
        self.model = model
        self.execution_contract = execution_contract
        self.variant = variant
        self.policy = policy
        self.effective_revision_digest = effective_revision_digest
        self.runtime_command = runtime_command
        self.runtime_toolchain = runtime_toolchain
        self.expected_toolchain_identity = expected_toolchain_identity
        self.toolchain_output_field = toolchain_output_field
        self.composite_toolchain = composite_toolchain
        self.allow_host_execution = allow_host_execution
        self.input_closure = input_closure

    def run(
        self,
        artifact,
        build,
        classification,
        dependency_resolution,
        test_suite,
    ):
        _require_sample_inputs_unchanged(self.input_closure, label="generation")
        invocations = self.execution_contract["invocations"]
        assert isinstance(invocations, list)
        suite = test_suite
        if suite.content_identity != artifact["generated_test_suite_identity"]:
            raise SampleFailure("generated-test runner received another admitted suite")
        if dependency_resolution.get("artifact_digest") != build["artifact_digest"]:
            raise SampleFailure(
                "generated-test runner received another dependency graph"
            )
        if (
            self.model.generation is None
            or self.model.generation.generated_test_suite_identity
            != suite.content_identity
        ):
            raise SampleFailure(
                "generated implementation tests differ from generation provenance"
            )
        first_invocation = invocations[0]
        assert isinstance(first_invocation, dict)
        seed_arguments = first_invocation["arguments"]
        assert isinstance(seed_arguments, list)
        compiled = _compiled_sample_artifact(
            sample_root=self.sample_root,
            runtime_root=self.runtime_root,
            execution_contract=self.execution_contract,
            variant=self.variant,
            build=build,
            seed_arguments=seed_arguments,
            runtime_command=self.runtime_command,
            runtime_toolchain=self.runtime_toolchain,
            expected_toolchain_identity=self.expected_toolchain_identity,
            toolchain_output_field=self.toolchain_output_field,
            composite_toolchain=self.composite_toolchain,
        )
        current_classification = _classification_from_output(classification)
        try:
            case_results = [
                _execute_sample_case(
                    baseline_execution=compiled.execution,
                    case_id=case.case_id,
                    arguments=list(case.arguments),
                    expected_result=case.expected_result,
                    verification_source="generated-implementation-test",
                    result_shape=self.execution_contract["result_shape"],
                    variant=self.variant,
                    runtime_toolchain=self.runtime_toolchain,
                    effective_revision_digest=self.effective_revision_digest,
                    classification=current_classification,
                    policy=self.policy,
                    allow_host_execution=self.allow_host_execution,
                )
                for case in suite.cases
            ]
        except (_GeneratedBehaviorMismatch, _GeneratedApplicationRejected) as exc:
            raise _GeneratedCandidateRejected(
                exc,
                source_bundle_digest=str(artifact["source_bundle_digest"]),
                artifact_digest=str(build["artifact_digest"]),
                generated_test_suite_identity=suite.content_identity,
            ) from exc
        _require_sample_inputs_unchanged(self.input_closure, label="generation")
        return {
            "passed": True,
            "runner_id": self.runner_id,
            "execution_profile": AUTHORIZED_EXECUTION_PROFILE,
            "classification_digest": classification["classification_digest"],
            "effective_revision_digest": artifact["effective_revision_digest"],
            "source_bundle_digest": artifact["source_bundle_digest"],
            "artifact_digest": build["artifact_digest"],
            "dependency_resolution_identity": dependency_resolution[
                "resolution_identity"
            ],
            "verified_tree_identity": artifact["tree_identity"],
            "test_suite_identity": suite.content_identity,
            "total": len(suite.cases),
            "passed_count": len(suite.cases),
            "failed_count": 0,
            "skipped_count": 0,
            "case_results": case_results,
            "categories": sorted(suite.categories),
        }


class _SampleIndependentAcceptanceRunner:
    """Run verifier-only cases before the candidate tree becomes workspace truth."""

    runner_id = "acceptance:sample-independent-verifier@1"

    def __init__(
        self,
        *,
        sample_id: str,
        sample_root: Path,
        runtime_root: Path,
        execution_contract: Mapping[str, object],
        oracle_results: Sequence[object],
        acceptance_suite_identity: str,
        variant: _ExecutionVariant,
        policy: SecurityPolicy,
        effective_revision_digest: str,
        runtime_command: tuple[str, ...] | None,
        runtime_toolchain,
        expected_toolchain_identity: str,
        toolchain_output_field: str,
        composite_toolchain: RustJavaScriptToolchain | None,
        allow_host_execution: bool,
        input_closure: PinnedInputClosure,
    ) -> None:
        self.sample_id = sample_id
        self.sample_root = sample_root
        self.runtime_root = runtime_root
        self.execution_contract = execution_contract
        self.oracle_results = tuple(oracle_results)
        self.acceptance_suite_identity = acceptance_suite_identity
        self.variant = variant
        self.policy = policy
        self.effective_revision_digest = effective_revision_digest
        self.runtime_command = runtime_command
        self.runtime_toolchain = runtime_toolchain
        self.expected_toolchain_identity = expected_toolchain_identity
        self.toolchain_output_field = toolchain_output_field
        self.composite_toolchain = composite_toolchain
        self.allow_host_execution = allow_host_execution
        self.input_closure = input_closure

    def run(
        self,
        artifact,
        build,
        classification,
        generated_tests,
        dependency_resolution,
    ):
        _require_sample_inputs_unchanged(self.input_closure, label="verifier")
        if dependency_resolution.get("artifact_digest") != build["artifact_digest"]:
            raise SampleFailure(
                "independent verifier received another dependency graph"
            )
        invocations = self.execution_contract["invocations"]
        assert isinstance(invocations, list)
        first_invocation = invocations[0]
        assert isinstance(first_invocation, dict)
        seed_arguments = first_invocation["arguments"]
        assert isinstance(seed_arguments, list)
        compiled = _compiled_sample_artifact(
            sample_root=self.sample_root,
            runtime_root=self.runtime_root,
            execution_contract=self.execution_contract,
            variant=self.variant,
            build=build,
            seed_arguments=seed_arguments,
            runtime_command=self.runtime_command,
            runtime_toolchain=self.runtime_toolchain,
            expected_toolchain_identity=self.expected_toolchain_identity,
            toolchain_output_field=self.toolchain_output_field,
            composite_toolchain=self.composite_toolchain,
        )
        generated_case_results = generated_tests.get("case_results")
        if not isinstance(generated_case_results, Sequence) or isinstance(
            generated_case_results, (str, bytes, bytearray)
        ):
            raise SampleFailure("generated-test evidence omitted its case results")
        reserved_case_ids = tuple(
            str(case.get("case_id"))
            for case in generated_case_results
            if isinstance(case, Mapping)
        )
        if len(reserved_case_ids) != len(generated_case_results):
            raise SampleFailure("generated-test evidence contains an invalid case")
        runtime_probe = create_post_build_probe(self.sample_id)
        cases = _independent_verification_cases(
            invocations,
            self.oracle_results,
            runtime_probe,
            reserved_case_ids=reserved_case_ids,
        )
        current_classification = _classification_from_output(classification)
        try:
            case_results = [
                _execute_sample_case(
                    baseline_execution=compiled.execution,
                    case_id=case_id,
                    arguments=arguments,
                    expected_result=expected_result,
                    verification_source=verification_source,
                    result_shape=self.execution_contract["result_shape"],
                    variant=self.variant,
                    runtime_toolchain=self.runtime_toolchain,
                    effective_revision_digest=self.effective_revision_digest,
                    classification=current_classification,
                    policy=self.policy,
                    allow_host_execution=self.allow_host_execution,
                )
                for case_id, arguments, expected_result, verification_source in cases
            ]
        except (_IndependentBehaviorMismatch, _IndependentApplicationRejected) as exc:
            raise _IndependentCandidateRejected(
                exc,
                source_bundle_digest=str(artifact["source_bundle_digest"]),
                artifact_digest=str(build["artifact_digest"]),
                independent_acceptance_suite_identity=self.acceptance_suite_identity,
            ) from exc
        _require_sample_inputs_unchanged(self.input_closure, label="verifier")
        return {
            "passed": True,
            "runner_id": self.runner_id,
            "execution_profile": AUTHORIZED_EXECUTION_PROFILE,
            "classification_digest": classification["classification_digest"],
            "effective_revision_digest": artifact["effective_revision_digest"],
            "source_bundle_digest": artifact["source_bundle_digest"],
            "artifact_digest": build["artifact_digest"],
            "dependency_resolution_identity": dependency_resolution[
                "resolution_identity"
            ],
            "verified_tree_identity": artifact["tree_identity"],
            "test_suite_identity": self.acceptance_suite_identity,
            "total": len(case_results),
            "passed_count": len(case_results),
            "failed_count": 0,
            "skipped_count": 0,
            "case_results": case_results,
            "post_build_runtime_probe_case_id": runtime_probe.case_id,
            "post_build_runtime_probe_count": 1,
        }


def _accepted_source_files(accepted_root: Path) -> dict[str, str]:
    """Read only generated source, excluding workspace/index sidecars."""

    return {
        path.relative_to(accepted_root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(accepted_root.rglob("*"))
        if path.is_file()
        and path.name
        not in {
            ".literate-tree.json",
            ".literate-source-index.json",
            ".literate-source-intelligence.json",
        }
        and ".codegraph" not in path.relative_to(accepted_root).parts
    }


def _toolchain_sbom_observations(
    root_ref: str, toolchains: Sequence[object]
) -> tuple[tuple[dict[str, object], ...], tuple[tuple[str, str], ...]]:
    """Project only exact toolchain facts already verified by the builders."""

    components: list[dict[str, object]] = []
    edges: list[tuple[str, str]] = []
    for toolchain in toolchains:
        identity = getattr(toolchain, "identity", None)
        version = getattr(toolchain, "version", None)
        if not isinstance(identity, str) or not isinstance(version, str):
            raise SampleFailure("sample toolchain lacks exact SBOM facts")
        try:
            parsed_identity = ContentIdentity.parse_uri(identity)
        except ValueError as exc:
            raise SampleFailure("sample toolchain SBOM identity is invalid") from exc
        name = type(toolchain).__name__
        scopes = ["build"]
        if name in {"PythonToolchain", "NodeToolchain"}:
            scopes.append("runtime")
        ref = f"urn:literate-ai:toolchain:{parsed_identity.digest}"
        components.append(
            {
                "type": "platform",
                "bom-ref": ref,
                "name": name,
                "version": version,
                "scope": "required",
                "properties": [
                    {
                        "name": "literate-ai:dependency-kind",
                        "value": "toolchain",
                    },
                    *(
                        {
                            "name": "literate-ai:dependency-scope",
                            "value": scope,
                        }
                        for scope in scopes
                    ),
                    {
                        "name": "literate-ai:toolchain-identity",
                        "value": identity,
                    },
                ],
            }
        )
        edges.append((root_ref, ref))
    return (
        tuple(sorted(components, key=lambda item: str(item["bom-ref"]))),
        tuple(sorted(edges)),
    )
