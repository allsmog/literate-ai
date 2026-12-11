"""Candidate retries, sample checkpoints, run_sample, and run_all execution."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import threading
from collections.abc import (
    Iterator,
    Mapping,
    Sequence,
)
from concurrent.futures import ThreadPoolExecutor
from contextlib import (
    contextmanager,
    nullcontext,
)
from pathlib import Path
from typing import Any

from literate_ai.adapters.cache import CachedCodingCliSourceGenerator
from literate_ai.adapters.models import CodingCliSourceGenerator
from literate_ai.adapters.project_lifecycle_driver import (
    lifecycle_driver_implementation_identity,
)
from literate_ai.adapters.specifications import LoadedSpecification
from literate_ai.application import GenerationFailure
from literate_ai.cache_directories import resolve_cache_directories
from literate_ai.contracts import (
    ComponentDefinition,
    ContentReference,
    FlavorAxis,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.diagnostics import report_progress
from literate_ai.evidence_ledger import (
    EvidenceNode,
    attach_run,
    record_retained_output,
)
from literate_ai.projects import discover_project
from tests.conformance.support.sample_runner_contracts import (
    _execution_contract,
    _execution_variants,
    _load_markdown_component,
    _load_sample,
    _sample_oracle_reference,
)
from tests.conformance.support.sample_runner_diagnostics import (
    _MAX_GENERATED_CANDIDATE_ATTEMPTS,
    REPORT_SCHEMA,
    SampleFailure,
    _candidate_rejection_envelope,
    _facade_attr,
    _generated_candidate_rejection,
    _write_candidate_rejection_evidence,
)
from tests.conformance.support.sample_runner_host_e2e import _run_host_e2e_once
from tests.conformance.support.sample_runner_planning import (
    _sample_runtime_recipe,
    discover,
)
from tests.conformance.support.sample_runner_receipts import _standard_execution_reports
from tests.conformance.support.sample_runner_scenarios_core import (
    _project_component_root,
)
from tests.conformance.support.sample_runner_scenarios_matrix import HANDLERS
from tests.conformance.support.sample_runner_standard import (
    _STANDARD_SINGLE_COMPONENT_SAMPLES,
    execute_standard_sample_variant,
    execute_standard_service_stack_variant,
)
from tests.conformance.support.sample_runner_variants import (
    _BUILD_FLAVOR_COORDINATES,
    _LANGUAGE_FLAVOR_COORDINATES,
    _OS_FLAVOR_COORDINATES,
    _ExecutionVariant,
    _host_os,
    _require_host_os_selection,
    _require_sample_inputs_unchanged,
    _SampleInputClosures,
)


def _run_host_e2e(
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
    pipeline_model: str | None = None,
) -> dict[str, object]:
    rejections: list[dict[str, object]] = []
    candidate_root = scratch / "candidate-attempts" / variant.variant_id
    candidate_root.mkdir(parents=True, exist_ok=False)
    candidate_root = candidate_root.resolve(strict=True)
    for attempt in range(1, _MAX_GENERATED_CANDIDATE_ATTEMPTS + 1):
        attempt_scratch = candidate_root / f"{attempt:02d}"
        try:
            result = _facade_attr("_run_host_e2e_once", _run_host_e2e_once)(
                sample_root,
                attempt_scratch,
                sample_id,
                oracle_reference,
                definition,
                loaded,
                input_closures,
                variant=variant,
                source_generator=source_generator,
                object_root=object_root,
                cpp_toolchain=cpp_toolchain,
                allow_host_execution=allow_host_execution,
                planning_only=planning_only,
                candidate_feedback=rejections,
                pipeline_model=pipeline_model,
            )
        except GenerationFailure as exc:
            rejection = _generated_candidate_rejection(exc, attempt=attempt)
            if rejection is None:
                raise
            rejections.append(rejection)
            envelope = _candidate_rejection_envelope(variant.variant_id, rejections)
            _write_candidate_rejection_evidence(
                candidate_root, f"rejections-{attempt:02d}.json", envelope
            )
            if attempt == _MAX_GENERATED_CANDIDATE_ATTEMPTS:
                raise GenerationFailure(
                    "generation.generated-candidate-attempts-exhausted",
                    "generated candidate attempts exhausted: "
                    + canonical_json_bytes(envelope).decode("utf-8"),
                    None,
                ) from exc
            continue
        return {
            **result,
            "generation_candidate_attempt_count": attempt,
            "rejected_generation_candidates": rejections,
        }
    raise AssertionError("generated candidate attempt loop did not terminate")


def _external_runtime_root(configured: Path) -> Path:
    if configured.is_symlink():
        raise SampleFailure("sample runtime root cannot be a symbolic link")
    resolved = configured.resolve()
    repository_root = Path(__file__).resolve().parents[3]
    if resolved == repository_root or resolved.is_relative_to(repository_root):
        raise SampleFailure("sample runtime root must be outside the repository")
    return resolved


@contextmanager
def _sample_evidence_phase(
    *,
    evidence_run,
    sample_id: str,
    variant: _ExecutionVariant,
    phase: str,
    scratch: Path,
    flavor_selectors: Sequence[str],
    pipeline_model: str | None,
    source_generator,
) -> Iterator[Path]:
    language = "-".join(variant.languages)
    pins: dict[str, object] = {
        "sample": sample_id,
        "variant": variant.variant_id,
        "phase": phase,
        "languages": list(variant.languages),
        "flavor_selectors": list(flavor_selectors),
    }
    if pipeline_model is not None:
        pins["model"] = pipeline_model
    source_cache_key = os.environ.get("LITAI_SOURCE_CACHE_CONTROL_IDENTITY")
    if source_cache_key:
        pins["source_cache_key"] = source_cache_key
    coding_cli = getattr(source_generator, "coding_cli", None)
    if isinstance(coding_cli, str) and coding_cli:
        pins["coding_cli"] = coding_cli
    context = (
        evidence_run.node(
            f"samples/{sample_id}/{language}/{phase}",
            operation="sample.conformance",
            parent=os.environ.get("LITAI_EVIDENCE_PARENT"),
            pins=pins,
        )
        if evidence_run is not None
        else nullcontext()
    )
    with context as node:
        phase_scratch = scratch
        phase_scratch.mkdir(parents=True, exist_ok=True)
        try:
            yield phase_scratch
        except BaseException:
            if isinstance(node, EvidenceNode):
                node.add_output(
                    role="scratch",
                    path=phase_scratch,
                    media_type="inode/directory",
                )
                report_progress(f"Retained sample scratch: {phase_scratch.resolve()}")
            raise


def run_sample(
    sample_root: Path,
    scratch: Path,
    *,
    source_generator,
    standard_source_generator=None,
    cpp_toolchain,
    object_root: Path | None = None,
    allow_host_execution: bool,
    flavor_selectors: Sequence[str] = (),
    native_packages: bool = False,
    pipeline_model: str | None = None,
) -> dict[str, Any]:
    sample_root = sample_root.resolve(strict=True)
    scratch = _external_runtime_root(scratch)
    metadata, definition, loaded, input_closures = _load_sample(sample_root)
    sample_id = str(metadata["sample_id"])
    oracle_reference = _sample_oracle_reference(metadata)
    scenario = metadata["scenario"]
    handler = HANDLERS.get(scenario)
    if handler is None:
        raise SampleFailure(f"unknown sample scenario: {scenario}")
    contract, _contract_document = _execution_contract(sample_root, definition, loaded)
    _require_host_os_selection(flavor_selectors)
    variants = _execution_variants(definition, contract, flavor_selectors)
    executions_list = []
    for variant in variants:
        if sample_id == "durable-split-service":
            with _sample_evidence_phase(
                evidence_run=attach_run(),
                sample_id=sample_id,
                variant=variant,
                phase="standard-portfolio",
                scratch=scratch,
                flavor_selectors=flavor_selectors,
                pipeline_model=pipeline_model,
                source_generator=(standard_source_generator or source_generator),
            ) as phase_scratch:
                from tests.conformance.support.durable_split_service import (
                    DurableSplitPortfolioError,
                    execute_durable_split_service_portfolio,
                )

                try:
                    portfolio_execution = execute_durable_split_service_portfolio(
                        sample_root=sample_root,
                        source_generator=(
                            standard_source_generator or source_generator
                        ),
                        scratch=phase_scratch / "standard-portfolio",
                        object_root=(object_root or phase_scratch / "standard-objects")
                        / sample_id
                        / variant.variant_id,
                        allow_host_execution=allow_host_execution,
                        pipeline_model=pipeline_model,
                    )
                except DurableSplitPortfolioError as exc:
                    raise SampleFailure(str(exc)) from exc
            executions_list.append(portfolio_execution)
            continue
        if sample_id in _STANDARD_SINGLE_COMPONENT_SAMPLES or variant.languages == (
            "elixir",
        ):
            with _sample_evidence_phase(
                evidence_run=attach_run(),
                sample_id=sample_id,
                variant=variant,
                phase="standard",
                scratch=scratch,
                flavor_selectors=flavor_selectors,
                pipeline_model=pipeline_model,
                source_generator=(standard_source_generator or source_generator),
            ) as phase_scratch:
                _base, _target, _resolved, authority, catalog, _plan, selected = (
                    _sample_runtime_recipe(
                        sample_root,
                        definition,
                        loaded.specification_set,
                        contract,
                        variant,
                        input_closures.generation.fork(),
                    )
                )
                standard_execution = execute_standard_sample_variant(
                    sample_root=sample_root,
                    sample_id=sample_id,
                    variant=variant,
                    authority=authority,
                    catalog=catalog,
                    source_generator=(standard_source_generator or source_generator),
                    scratch=phase_scratch / "standard" / variant.variant_id,
                    object_root=(object_root or phase_scratch / "standard-objects")
                    / sample_id
                    / variant.variant_id,
                    native_packages=native_packages,
                    selected_flavors=selected,
                    pipeline_model=pipeline_model,
                )
            executions_list.append(dict(standard_execution.report))
            continue
        if sample_id == "service-stack" and variant.variant_id == "python":
            with _sample_evidence_phase(
                evidence_run=attach_run(),
                sample_id=sample_id,
                variant=variant,
                phase="standard",
                scratch=scratch,
                flavor_selectors=flavor_selectors,
                pipeline_model=pipeline_model,
                source_generator=standard_source_generator,
            ) as phase_scratch:
                _base, _target, _resolved, authority, catalog, _plan, selected = (
                    _sample_runtime_recipe(
                        sample_root,
                        definition,
                        loaded.specification_set,
                        contract,
                        variant,
                        input_closures.generation.fork(),
                    )
                )
                build_system = (
                    "bazel"
                    if any(
                        item.definition.primary_axis is FlavorAxis.BUILD_SYSTEM
                        and item.definition.coordinate.name == "build-bazel"
                        for item in selected
                    )
                    else "native"
                )
                invocation_arguments = None
                if standard_source_generator is not None:
                    invocation_arguments = {}
                    for node in authority.lock.nodes:
                        component_name = node.revision.coordinate.name
                        component_root = (
                            sample_root
                            if component_name == definition.coordinate.name
                            else _project_component_root(sample_root, component_name)
                        )
                        (
                            component_definition,
                            component_loaded,
                            _component_authoring_identity,
                        ) = _load_markdown_component(component_root)
                        component_contract, _component_document = _execution_contract(
                            component_root, component_definition, component_loaded
                        )
                        invocation_arguments[component_name] = component_contract[
                            "invocations"
                        ][0]["arguments"]
                standard_execution = execute_standard_service_stack_variant(
                    sample_root=sample_root,
                    variant=variant,
                    authority=authority,
                    catalog=catalog,
                    scratch=phase_scratch / "standard" / variant.variant_id,
                    object_root=(object_root or phase_scratch / "standard-objects")
                    / sample_id
                    / variant.variant_id,
                    build_system=build_system,
                    live_source_generator=standard_source_generator,
                    invocation_arguments=invocation_arguments,
                    pipeline_model=pipeline_model,
                )
            executions_list.append(dict(standard_execution.report))
            continue
        with _sample_evidence_phase(
            evidence_run=attach_run(),
            sample_id=sample_id,
            variant=variant,
            phase="host-e2e",
            scratch=scratch,
            flavor_selectors=flavor_selectors,
            pipeline_model=pipeline_model,
            source_generator=source_generator,
        ) as phase_scratch:
            executions_list.append(
                _facade_attr("_run_host_e2e", _run_host_e2e)(
                    sample_root,
                    phase_scratch,
                    sample_id,
                    oracle_reference,
                    definition,
                    loaded,
                    _SampleInputClosures(
                        input_closures.generation.fork(),
                        input_closures.verifier.fork(),
                    ),
                    variant=variant,
                    source_generator=source_generator,
                    object_root=object_root,
                    cpp_toolchain=cpp_toolchain,
                    allow_host_execution=allow_host_execution,
                    pipeline_model=pipeline_model,
                )
            )
    executions = tuple(executions_list)
    _require_sample_inputs_unchanged(input_closures.verifier, label="verifier")
    assertions = handler(sample_root, scratch, executions)
    _require_sample_inputs_unchanged(input_closures.verifier, label="verifier")
    expected = tuple(metadata["expected_assertions"])
    if assertions != expected:
        raise SampleFailure(f"assertion fixture drift: {metadata['sample_id']}")
    result = {
        "sample_id": metadata["sample_id"],
        "component_identity": definition.identity.uri,
        "proof_level": metadata["proof_level"],
        "assertions": list(assertions),
        "expected_failures": metadata["expected_failures"],
        "executions": list(executions),
        "flavor_matrix": [
            {
                "languages": [
                    _LANGUAGE_FLAVOR_COORDINATES[language]
                    for language in variant.languages
                ],
                "build_system": next(
                    (
                        _BUILD_FLAVOR_COORDINATES[variant.value_for(slot.slot_id)]
                        for slot in definition.flavor_slots
                        if slot.axis is FlavorAxis.BUILD_SYSTEM
                    ),
                    _BUILD_FLAVOR_COORDINATES["make"],
                ),
                "operating_system": _OS_FLAVOR_COORDINATES[_host_os()],
            }
            for variant in variants
        ],
        "passed": True,
    }
    return result


SAMPLE_CHECKPOINT_SCHEMA = "literate-ai/samples-checkpoint@1"


SAMPLE_CHECKPOINT_FILE = "samples-checkpoint.json"


SAMPLE_CHECKPOINT_DISABLE_ENVIRONMENT = "LITAI_SAMPLES_CHECKPOINT"


def _sample_tree_identity(sample: Path) -> str:
    """Digest one sample's complete authored specification tree."""

    digest = hashlib.sha256()
    for path in sorted(item for item in sample.rglob("*") if item.is_file()):
        digest.update(str(path.relative_to(sample).as_posix()).encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return "sha256:" + digest.hexdigest()


def _sample_checkpoint_key(
    sample: Path,
    *,
    flavor_selectors: Sequence[str],
    native_packages: bool,
    project_revision: str,
    pipeline_model: str | None = None,
) -> str:
    """Bind every input whose change must invalidate a recorded pass.

    ``project_revision`` is the lifecycle driver's trusted implementation digest, so any
    change to the framework code that decides sample behavior discards the whole
    checkpoint. That is stricter than strictly necessary, and intentionally so: a
    checkpoint whose invalidation is too loose reports a stale result as a current pass,
    which is worse than regenerating.
    """

    return canonical_identity(
        {
            "schema": SAMPLE_CHECKPOINT_SCHEMA,
            "sample": sample.name,
            "tree": _sample_tree_identity(sample),
            "flavor_selectors": list(flavor_selectors),
            "native_packages": native_packages,
            "platform": _host_os(),
            "project_revision": project_revision,
            "pipeline_model": pipeline_model,
        }
    ).uri


def _sample_checkpoint_framework_revision(project_root: Path) -> str:
    """Identify the framework code that decides how a sample behaves.

    This is deliberately the lifecycle driver's own trusted implementation digest and
    not the validated project authority identity: the samples gate must not acquire a
    dependency on documentation-authority freshness, which is a separate gate's concern.
    Returns an empty string when the digest cannot be computed, which disables the
    checkpoint rather than guessing at invalidation.
    """

    try:
        project = discover_project(project_root)
        driver = project.definition.lifecycle_driver
        if driver is None:
            return ""
        return lifecycle_driver_implementation_identity(project, driver).uri
    except Exception:  # pragma: no cover - a diagnostic aid never fails the run
        return ""


def _load_sample_checkpoint(path: Path) -> dict[str, Any]:
    try:
        recorded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if (
        not isinstance(recorded, dict)
        or recorded.get("schema") != SAMPLE_CHECKPOINT_SCHEMA
        or not isinstance(recorded.get("entries"), dict)
    ):
        return {}
    return {
        key: value
        for key, value in recorded["entries"].items()
        if isinstance(key, str) and isinstance(value, dict)
    }


def _store_sample_checkpoint(path: Path, entries: Mapping[str, Any]) -> None:
    """Persist recorded passes; a diagnostic aid must never fail the run."""

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(
                {"schema": SAMPLE_CHECKPOINT_SCHEMA, "entries": dict(entries)},
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        temporary.replace(path)
    except (OSError, TypeError, ValueError):
        return


def run_all(
    root: Path,
    scratch_root: Path,
    *,
    source_generator=None,
    allow_host_execution: bool,
    sample_patterns: Sequence[str] = ("*",),
    force_regeneration: bool = False,
    jobs: int | None = None,
    flavor_selectors: Sequence[str] = (),
    native_packages: bool = False,
    pipeline_model: str | None = None,
) -> dict[str, Any]:
    if not allow_host_execution:
        raise SampleFailure(
            "host build and execution require the explicit "
            "--allow-host-execution acknowledgement"
        )
    evidence_run = attach_run()
    configured_scratch_root = _external_runtime_root(scratch_root)
    project_root = Path(__file__).resolve().parents[3]
    directories = resolve_cache_directories(project_root)
    object_root: Path | None = None
    standard_generator = None
    if source_generator is None:
        generator = CachedCodingCliSourceGenerator(
            _facade_attr("CodingCliSourceGenerator", CodingCliSourceGenerator)(),
            cache_root=directories.build_dir,
            project_root=project_root,
            force_regeneration=force_regeneration,
        )
        standard_generator = CachedCodingCliSourceGenerator(
            _facade_attr("CodingCliSourceGenerator", CodingCliSourceGenerator)(
                source_intelligence_mode="off"
            ),
            cache_root=directories.build_dir,
            project_root=project_root,
            force_regeneration=force_regeneration,
        )
        object_root = directories.obj_dir
    else:
        generator = source_generator
    samples = discover(root, sample_patterns, platform=_host_os())
    worker_count = min(len(samples), 4 if jobs is None else jobs)
    if type(worker_count) is not int or worker_count < 1:
        raise SampleFailure("sample worker count must be a positive integer")

    checkpoint_enabled = (
        object_root is not None
        and not force_regeneration
        and os.environ.get(SAMPLE_CHECKPOINT_DISABLE_ENVIRONMENT, "").strip().lower()
        not in {"off", "0", "false"}
    )
    checkpoint_path = (
        (object_root / SAMPLE_CHECKPOINT_FILE)
        if checkpoint_enabled and object_root is not None
        else None
    )
    project_revision = (
        _sample_checkpoint_framework_revision(project_root)
        if checkpoint_path is not None
        else ""
    )
    if not project_revision:
        # Without an exact framework revision there is no sound invalidation rule, so
        # run every sample rather than risk reporting a stale pass as a current one.
        checkpoint_path = None
    sample_records = _load_sample_checkpoint(checkpoint_path) if checkpoint_path else {}
    checkpoint_lock = threading.Lock()

    def execute(sample: Path) -> dict[str, Any]:
        key = (
            _sample_checkpoint_key(
                sample,
                flavor_selectors=flavor_selectors,
                native_packages=native_packages,
                project_revision=project_revision,
                pipeline_model=pipeline_model,
            )
            if checkpoint_path is not None
            else None
        )
        if key is not None and key in sample_records:
            # A recorded entry carries the sample's complete case, not merely a pass
            # flag: the receipt aggregates evidence from every sample, so a skipped
            # sample must still contribute exactly what it contributed when it ran.
            print(
                f"sample: {sample.name} skipped (checkpointed pass)",
                file=sys.stderr,
                flush=True,
            )
            return json.loads(json.dumps(sample_records[key]))
        # Identify which sample is in flight to stderr regardless of how it fails:
        # some failure paths (an unwrapped GenerationFailure from the host lifecycle,
        # not this module's own SampleFailure) previously propagated with no sample
        # identity in the traceback at all, making a multi-sample run's failure
        # impossible to attribute without re-running under a debugger.
        print(f"sample: {sample.name} starting", file=sys.stderr, flush=True)
        sample_scratch = configured_scratch_root / sample.name
        sample_scratch.mkdir(parents=True, exist_ok=True)
        try:
            case = _facade_attr("run_sample", run_sample)(
                sample,
                sample_scratch,
                source_generator=generator,
                standard_source_generator=standard_generator,
                cpp_toolchain=None,
                object_root=object_root,
                allow_host_execution=allow_host_execution,
                flavor_selectors=flavor_selectors,
                native_packages=native_packages,
                pipeline_model=pipeline_model,
            )
        except BaseException as exc:
            retained = sample_scratch
            if evidence_run is not None:
                try:
                    evidence_nodes = evidence_run.reduced().get("nodes", ())
                    has_sample_scratch = any(
                        isinstance(item, Mapping)
                        and str(item.get("path", "")).startswith(
                            f"samples/{sample.name}/"
                        )
                        and any(
                            isinstance(output, Mapping)
                            and output.get("role") == "scratch"
                            for output in item.get("outputs", ())
                        )
                        for item in evidence_nodes
                    )
                except Exception:
                    has_sample_scratch = False
                if not has_sample_scratch:
                    record_retained_output(
                        retained,
                        node_path=f"samples/{sample.name}/failure",
                        operation="sample.conformance.failure",
                        role="scratch",
                        failed=True,
                    )
            else:
                report_progress(f"Retained sample scratch: {retained.resolve()}")
            print(
                f"sample: {sample.name} failed: {type(exc).__name__}: {exc}",
                file=sys.stderr,
                flush=True,
            )
            raise
        else:
            shutil.rmtree(sample_scratch, ignore_errors=True)
        print(f"sample: {sample.name} passed", file=sys.stderr, flush=True)
        if key is not None and checkpoint_path is not None:
            with checkpoint_lock:
                # Snapshot before the caller strips its private `_operational_*` keys,
                # so a resumed case is byte-identical to the one this run produced.
                sample_records[key] = json.loads(json.dumps(case))
                _store_sample_checkpoint(checkpoint_path, sample_records)
        return case

    if worker_count == 1:
        cases = tuple(execute(sample) for sample in samples)
    else:
        with ThreadPoolExecutor(
            max_workers=worker_count, thread_name_prefix="litai-sample"
        ) as executor:
            cases = tuple(executor.map(execute, samples))
    if checkpoint_path is not None:
        # A complete matrix pass is the natural reset point; the next run must prove
        # every sample again rather than inheriting this run's recorded state.
        checkpoint_path.unlink(missing_ok=True)
    build_cache_reports: list[dict[str, object]] = []
    adoption_proofs: list[dict[str, object]] = []
    for item in cases:
        raw_proofs = item.pop("_operational_adoption_proofs", None)
        if isinstance(raw_proofs, list):
            adoption_proofs.extend(
                proof for proof in raw_proofs if isinstance(proof, dict)
            )
        for execution in item["executions"]:
            raw_cache = execution.pop("_operational_build_cache", None)
            if isinstance(raw_cache, dict):
                build_cache_reports.append(raw_cache)
    execution_metrics = []

    def append_standard_metrics(execution: Mapping[str, object]) -> None:
        nodes = execution.get("nodes")
        if not isinstance(nodes, list) or not nodes:
            raise SampleFailure("Standard sample report omitted node evidence")
        generated_count = int(execution["generated_test_count"])
        independent_count = int(execution["independent_acceptance_case_count"])
        execution_metrics.append(
            (
                generated_count + independent_count,
                generated_count,
                tuple(str(node["source_sbom_identity"]) for node in nodes),
                tuple(str(node["resolved_sbom_identity"]) for node in nodes),
            )
        )

    for item in cases:
        for execution in item["executions"]:
            standard_reports = _standard_execution_reports(execution)
            if standard_reports:
                for standard_report in standard_reports:
                    append_standard_metrics(standard_report)
            else:
                execution_metrics.append(
                    (
                        int(execution["execution_case_count"]),
                        int(execution["generated_test_case_count"]),
                        (str(execution["source_sbom_identity"]),),
                        (str(execution["resolved_sbom_identity"]),),
                    )
                )
    invocation_count = sum(item[0] for item in execution_metrics)
    generated_test_count = sum(item[1] for item in execution_metrics)
    assertion_count = sum(len(item["assertions"]) for item in cases)
    source_sbom_members = sorted(
        identity for item in execution_metrics for identity in item[2]
    )
    resolved_sbom_members = sorted(
        identity for item in execution_metrics for identity in item[3]
    )
    source_cache_report = getattr(generator, "report", None)
    return {
        "schema": REPORT_SCHEMA,
        "passed": all(item["passed"] for item in cases),
        "recipe_count": sum(len(item["executions"]) for item in cases),
        "generated_test_count": generated_test_count,
        "verifier_test_count": invocation_count - generated_test_count,
        "assertion_count": assertion_count,
        "test_count": invocation_count + assertion_count,
        "invocation_count": invocation_count,
        "source_sbom_members": source_sbom_members,
        "resolved_sbom_members": resolved_sbom_members,
        "source_sbom_identity": canonical_identity(
            {
                "schema": "literate-ai/cyclonedx-sbom-set@1",
                "lifecycle": "pre-build",
                "members": source_sbom_members,
            }
        ).uri,
        "resolved_sbom_identity": canonical_identity(
            {
                "schema": "literate-ai/cyclonedx-sbom-set@1",
                "lifecycle": "post-build",
                "members": resolved_sbom_members,
            }
        ).uri,
        "operational_metrics": {
            "schema": "literate-ai/conformance-operational-metrics@1",
            "generated_source_cache": (
                source_cache_report() if callable(source_cache_report) else None
            ),
            "build_caches": build_cache_reports,
            "standard_adoption_proofs": adoption_proofs,
        },
        "samples": list(cases),
    }
