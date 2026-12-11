"""Sample execution contract, oracle loading, and markdown Component/sample loading."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import (
    Mapping,
    Sequence,
)
from pathlib import Path
from typing import Any

from literate_ai.adapters.component_markdown import parse_component_markdown
from literate_ai.adapters.models import RecipeDocument
from literate_ai.adapters.specifications import (
    SPECIFICATION_PROVIDER_ERRORS,
    LoadedSpecification,
    load_specification_provider,
)
from literate_ai.contracts import (
    SAMPLE_HARNESS_ENTRYPOINT_KINDS,
    Capability,
    ComponentDefinition,
    ContentIdentity,
    ContentReference,
    FlavorAxis,
    FlavorCardinality,
    FlavorSlot,
    HashAlgorithm,
    canonical_json_bytes,
)
from literate_ai.projects import (
    PROJECT_FILENAME,
    PinnedInputClosure,
    PinnedInputClosureError,
    discover_project,
    project_boundary,
)
from tests.conformance.support.sample_runner_diagnostics import (
    EXECUTION_CONTRACT_SCHEMA,
    EXECUTION_ORACLE_SCHEMA,
    SAMPLE_SCHEMA,
    SampleFailure,
)
from tests.conformance.support.sample_runner_variants import (
    _axis_target,
    _ExecutionVariant,
    _filter_pinned_languages,
    _host_os,
    _language_target,
    _matrix_builds,
    _matrix_languages,
    _pinned_project_content,
    _require_result_matches_shape,
    _require_valid_result_shape,
    _SampleInputClosures,
    sample_harness_manifest,
    sample_harness_oracle,
    sample_harness_root,
)


def _execution_contract(
    sample_root: Path,
    definition: ComponentDefinition,
    loaded: LoadedSpecification,
) -> tuple[dict[str, object], RecipeDocument]:
    legacy_reference = None
    if definition.acceptance_contracts:
        if (
            len(definition.acceptance_contracts) != 1
            or definition.acceptance_contracts[0].kind != "acceptance-contract"
            or definition.acceptance_contracts[0].uri != "acceptance/execution.json"
        ):
            raise SampleFailure("legacy sample acceptance contract is not canonical")
        legacy_reference = definition.acceptance_contracts[0]
    harness_root = sample_harness_root(sample_root)
    contract_path = harness_root / "acceptance" / "execution.json"
    if contract_path.is_symlink():
        raise SampleFailure("sample execution acceptance contract cannot be a symlink")
    try:
        resolved_path = contract_path.resolve(strict=True)
    except OSError as exc:
        raise SampleFailure(
            "sample execution acceptance contract is unavailable"
        ) from exc
    if not resolved_path.is_relative_to(harness_root) or not resolved_path.is_file():
        raise SampleFailure("sample execution interface escapes its harness")
    content = resolved_path.read_bytes()
    try:
        text = content.decode("utf-8")
        value = json.loads(text)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise SampleFailure(
            "sample execution acceptance contract is invalid JSON"
        ) from exc
    required = {
        "schema",
        "requirement_id",
        "scenario_id",
        "entrypoint",
        "invocations",
        "result_shape",
        "target",
        "dependencies",
    }
    if (
        not isinstance(value, dict)
        or set(value) != required
        or value.get("schema") != EXECUTION_CONTRACT_SCHEMA
    ):
        raise SampleFailure("sample requires one strict host execution interface")
    requirement_id = value["requirement_id"]
    scenario_id = value["scenario_id"]
    if not isinstance(requirement_id, str) or not isinstance(scenario_id, str):
        raise SampleFailure("sample execution must identify an OpenSpec scenario")
    requirement = next(
        (
            item
            for item in loaded.specification_set.requirements
            if item.requirement_id == requirement_id
        ),
        None,
    )
    if requirement is None or scenario_id not in {
        item.scenario_id for item in requirement.scenarios
    }:
        raise SampleFailure("sample execution does not resolve to its loaded OpenSpec")
    entrypoint_name = value["entrypoint"]
    entrypoint = next(
        (item for item in definition.entrypoints if item.name == entrypoint_name), None
    )
    if (
        entrypoint is None
        or entrypoint.kind not in SAMPLE_HARNESS_ENTRYPOINT_KINDS
        or entrypoint.path != entrypoint.name
    ):
        raise SampleFailure(
            "sample execution requires a logical portable, persistent-service, "
            "or web-application entrypoint"
        )
    invocations = value["invocations"]
    result_shape = value["result_shape"]
    target = value["target"]
    dependencies = value["dependencies"]
    if not isinstance(invocations, list) or len(invocations) < 2:
        raise SampleFailure("sample execution requires multiple invocation cases")
    invocation_ids: list[str] = []
    for invocation in invocations:
        if not isinstance(invocation, dict) or set(invocation) != {
            "case_id",
            "arguments",
        }:
            raise SampleFailure("sample invocation case has invalid fields")
        case_id = invocation["case_id"]
        arguments = invocation["arguments"]
        if (
            not isinstance(case_id, str)
            or not case_id
            or not isinstance(arguments, list)
        ):
            raise SampleFailure("sample invocation case has invalid values")
        invocation_ids.append(case_id)
    if len(set(invocation_ids)) != len(invocation_ids):
        raise SampleFailure("sample invocation case IDs must be unique")
    _require_valid_result_shape(result_shape)
    if not isinstance(target, dict) or any(not isinstance(key, str) for key in target):
        raise SampleFailure("sample execution target must map axes to values")
    slots_by_axis: dict[str, list[FlavorSlot]] = {}
    for slot in definition.flavor_slots:
        slots_by_axis.setdefault(slot.axis.value, []).append(slot)
    required_axes = {
        slot.axis.value
        for slot in definition.flavor_slots
        if slot.cardinality is FlavorCardinality.EXACTLY_ONE
    }
    if not required_axes <= set(target) or not set(target) <= set(slots_by_axis):
        raise SampleFailure(
            "sample execution must select every required declared Flavor axis"
        )
    for axis, item in target.items():
        slots = slots_by_axis[axis]
        if len(slots) > 1:
            if (
                not isinstance(item, dict)
                or set(item) != {slot.slot_id for slot in slots}
                or any(
                    not isinstance(value, str) or not value for value in item.values()
                )
            ):
                raise SampleFailure(
                    "a repeated Flavor axis requires one scalar target per slot ID"
                )
            values = tuple(item.values())
            if axis == FlavorAxis.IMPLEMENTATION_LANGUAGE_ECOSYSTEM.value:
                for language_pin in values:
                    _language_target(language_pin)
        elif axis == FlavorAxis.IMPLEMENTATION_LANGUAGE_ECOSYSTEM.value:
            if (
                not isinstance(item, list)
                or any(not isinstance(value, str) for value in item)
                or len(set(item)) != len(item)
            ):
                raise SampleFailure(
                    "sample language execution pins must be unique strings"
                )
            for language_pin in item:
                _language_target(language_pin)
        else:
            slot = slots[0]
            if isinstance(item, str):
                values = (item,)
            elif (
                isinstance(item, list)
                and all(isinstance(value, str) and value for value in item)
                and len(set(item)) == len(item)
            ):
                values = tuple(item)
            else:
                raise SampleFailure(
                    "non-language Flavor targets must be a scalar or unique string list"
                )
            count = len(values)
            accepted = {
                FlavorCardinality.EXACTLY_ONE: count == 1,
                FlavorCardinality.ZERO_OR_ONE: count <= 1,
                FlavorCardinality.ONE_OR_MORE: count >= 1,
                FlavorCardinality.BOUNDED: (
                    slot.minimum is not None
                    and slot.maximum is not None
                    and slot.minimum <= count <= slot.maximum
                ),
            }[slot.cardinality]
            if not accepted:
                raise SampleFailure(
                    "sample execution target violates "
                    f"slot {slot.slot_id!r} cardinality"
                )
    declared_dependencies = {
        requirement.capability for requirement in definition.requires
    }
    supported_dependencies = {"literate-ai", *declared_dependencies}
    if (
        not isinstance(dependencies, list)
        or any(
            not isinstance(item, str) or item not in supported_dependencies
            for item in dependencies
        )
        or len(set(dependencies)) != len(dependencies)
    ):
        raise SampleFailure("sample execution has an unsupported runtime dependency")
    try:
        canonical_json_bytes(value)
    except (TypeError, ValueError) as exc:
        raise SampleFailure("sample execution interface is not canonical JSON") from exc
    document = RecipeDocument.create("acceptance/execution.json", text)
    if (
        (
            legacy_reference is not None
            and document.identity != legacy_reference.identity.uri
        )
        or "oracle_results" in document.content
        or "expected_result" in document.content
    ):
        raise SampleFailure("sample execution oracle leaked into source generation")
    return dict(value), document


def _execution_variants(
    definition: ComponentDefinition,
    execution: Mapping[str, object],
    flavor_selectors: Sequence[str] = (),
) -> tuple[_ExecutionVariant, ...]:
    """Expand a language matrix or one explicit multi-role topology."""

    target = execution["target"]
    assert isinstance(target, Mapping)
    language_axis = FlavorAxis.IMPLEMENTATION_LANGUAGE_ECOSYSTEM
    language_slots = tuple(
        slot for slot in definition.flavor_slots if slot.axis is language_axis
    )
    configured_languages = target[language_axis.value]
    if isinstance(configured_languages, list):
        if len(language_slots) != 1:
            raise SampleFailure(
                "a language matrix requires exactly one implementation role"
            )
        language_slot = language_slots[0]
        pinned_languages = tuple(
            _language_target(language) for language in configured_languages
        )
        languages = (
            _filter_pinned_languages(pinned_languages, flavor_selectors)
            if pinned_languages
            else _matrix_languages(flavor_selectors)
        )
        configured_package = target.get(FlavorAxis.PACKAGING.value)
        if configured_package is not None:
            package = _axis_target(FlavorAxis.PACKAGING, str(configured_package))
            required_language = {
                "crates": "rust",
                "npm": "javascript",
                "pip": "python",
            }.get(package)
            if required_language is not None:
                languages = tuple(
                    language for language in languages if language == required_language
                )
        toolchain_slots = tuple(
            slot
            for slot in definition.flavor_slots
            if slot.axis is FlavorAxis.TOOLCHAIN
        )
        build_slots = tuple(
            slot
            for slot in definition.flavor_slots
            if slot.axis is FlavorAxis.BUILD_SYSTEM
        )
        configured_build = target.get(FlavorAxis.BUILD_SYSTEM.value)
        builds = (
            (_axis_target(FlavorAxis.BUILD_SYSTEM, str(configured_build)),)
            if configured_build is not None
            else _matrix_builds(flavor_selectors)
        )
        variants = []
        for language in languages:
            assert isinstance(language, str)
            for build in builds:
                slot_values: list[tuple[str, str]] = []
                for slot in definition.flavor_slots:
                    if slot.axis.value not in target:
                        continue
                    if slot is language_slot:
                        slot_values.append((slot.slot_id, language))
                        continue
                    configured = target[slot.axis.value]
                    configured_values = (
                        tuple(configured)
                        if isinstance(configured, list)
                        else (configured,)
                    )
                    slot_values.extend(
                        (slot.slot_id, _axis_target(slot.axis, str(value)))
                        for value in configured_values
                    )
                if configured_build is None:
                    if len(build_slots) != 1:
                        raise SampleFailure(
                            "an unpinned build requires one optional build-system slot"
                        )
                    slot_values.append((build_slots[0].slot_id, build))
                if language == "swift":
                    if len(toolchain_slots) != 1:
                        raise SampleFailure(
                            "Swift sample execution requires one optional "
                            "toolchain slot"
                        )
                    realization = {
                        "macos": "swift-apple",
                        "linux": "swift-linux",
                        "windows": "swift-windows",
                    }[_host_os()]
                    slot_values.append((toolchain_slots[0].slot_id, realization))
                variant_id = f"{language}-{build}" if len(builds) > 1 else language
                variants.append(
                    _ExecutionVariant(variant_id, tuple(slot_values), (language,))
                )
        return tuple(variants)

    if not isinstance(configured_languages, Mapping):
        raise SampleFailure("sample implementation topology is invalid")
    role_values = tuple(
        (slot.slot_id, _language_target(str(configured_languages[slot.slot_id])))
        for slot in language_slots
    )
    languages = tuple(value for _slot, value in role_values)
    if set(role_values) == {
        ("backend-language", "rust"),
        ("frontend-language", "javascript"),
    }:
        variant_id = "rust-javascript-full-stack"
    else:
        variant_id = "-".join(f"{slot_id}-{value}" for slot_id, value in role_values)
    base_slot_values: list[tuple[str, str]] = []
    for slot in definition.flavor_slots:
        if slot.axis.value not in target:
            continue
        if slot.axis is language_axis:
            base_slot_values.append((slot.slot_id, dict(role_values)[slot.slot_id]))
            continue
        configured = target[slot.axis.value]
        configured_values = (
            tuple(configured) if isinstance(configured, list) else (configured,)
        )
        base_slot_values.extend(
            (slot.slot_id, _axis_target(slot.axis, str(value)))
            for value in configured_values
        )
    build_slots = tuple(
        slot for slot in definition.flavor_slots if slot.axis is FlavorAxis.BUILD_SYSTEM
    )
    configured_build = target.get(FlavorAxis.BUILD_SYSTEM.value)
    builds = (
        (_axis_target(FlavorAxis.BUILD_SYSTEM, str(configured_build)),)
        if configured_build is not None
        else _matrix_builds(flavor_selectors)
    )
    variants = []
    for build in builds:
        slot_values = list(base_slot_values)
        if configured_build is None:
            if len(build_slots) != 1:
                raise SampleFailure(
                    "an unpinned build requires one optional build-system slot"
                )
            slot_values.append((build_slots[0].slot_id, build))
        selected_id = f"{variant_id}-{build}" if len(builds) > 1 else variant_id
        variants.append(_ExecutionVariant(selected_id, tuple(slot_values), languages))
    return tuple(variants)


def _execution_oracle(
    sample_root: Path,
    reference: ContentReference,
    interface_identity: ContentIdentity,
    invocation_ids: Sequence[str],
    result_shape: object,
) -> tuple[dict[str, object], ContentReference]:
    if not isinstance(reference, ContentReference):
        raise SampleFailure("sample metadata lacks a valid acceptance oracle pin")
    path = sample_harness_oracle(sample_root, reference)
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != reference.identity.digest:
        raise SampleFailure("sample acceptance oracle identity changed")
    try:
        value = json.loads(content.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise SampleFailure("sample acceptance oracle is invalid JSON") from exc
    if (
        not isinstance(value, dict)
        or set(value) != {"schema", "execution_interface_identity", "oracle_results"}
        or value.get("schema") != EXECUTION_ORACLE_SCHEMA
        or value.get("execution_interface_identity") != interface_identity.uri
    ):
        raise SampleFailure("sample acceptance oracle is not bound to its interface")
    oracle_results = value["oracle_results"]
    if not isinstance(oracle_results, list) or len(oracle_results) != len(
        invocation_ids
    ):
        raise SampleFailure("sample acceptance oracle must cover every invocation")
    oracle_ids: list[str] = []
    for oracle in oracle_results:
        if not isinstance(oracle, dict) or set(oracle) != {
            "case_id",
            "expected_result",
        }:
            raise SampleFailure("sample oracle result has invalid fields")
        case_id = oracle["case_id"]
        if not isinstance(case_id, str) or not case_id:
            raise SampleFailure("sample oracle result has an invalid case ID")
        oracle_ids.append(case_id)
        _require_result_matches_shape(oracle["expected_result"], result_shape)
    if oracle_ids != list(invocation_ids):
        raise SampleFailure("sample oracle order must match its invocation cases")
    try:
        canonical_json_bytes(value)
    except (TypeError, ValueError) as exc:
        raise SampleFailure("sample acceptance oracle is not canonical JSON") from exc
    return dict(value), reference


def _sample_oracle_reference(metadata: Mapping[str, object]) -> ContentReference:
    try:
        return ContentReference.from_dict(metadata["acceptance_oracle"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SampleFailure(
            "sample metadata lacks a valid acceptance oracle pin"
        ) from exc


def _load_markdown_component(
    component_root: Path,
) -> tuple[ComponentDefinition, LoadedSpecification, ContentIdentity]:
    component_root = component_root.resolve(strict=True)
    """Project canonical component.md through the normal authoring/provider seam."""

    boundary = project_boundary(component_root, legacy=component_root.parent).resolve()
    manifest = component_root / "component.md"
    if manifest.is_symlink() or not manifest.is_file():
        raise SampleFailure("sample requires one canonical component.md")
    try:
        content = manifest.read_text(encoding="utf-8")
        authoring = parse_component_markdown(manifest, content, project_root=boundary)
        loaded = load_specification_provider(
            authoring.specification_provider,
            component_root,
            authoring.specification_roots,
            id_prefix=(f"{authoring.coordinate.namespace}.{authoring.coordinate.name}"),
        )
    except (
        OSError,
        UnicodeError,
        TypeError,
        ValueError,
        LookupError,
        *SPECIFICATION_PROVIDER_ERRORS,
    ) as exc:
        raise SampleFailure("sample component.md authority is invalid") from exc

    global_kinds = {
        "model-selection",
        "routing-policy",
        "specification-to-source-skill",
        "toolchain-constraint",
        "workflow",
    }

    def reference(selector) -> ContentReference:
        base = boundary if selector.kind in global_kinds else component_root
        path = base.joinpath(*Path(selector.uri).parts)
        if path.is_symlink():
            raise SampleFailure("sample Component selector cannot be a symbolic link")
        try:
            resolved = path.resolve(strict=True)
            data = resolved.read_bytes()
        except OSError as exc:
            raise SampleFailure("sample Component selector is unavailable") from exc
        if not resolved.is_relative_to(boundary) or not resolved.is_file():
            raise SampleFailure("sample Component selector escapes the project")
        identity = ContentIdentity(
            HashAlgorithm.SHA256, hashlib.sha256(data).hexdigest()
        )
        if selector.pin is not None and selector.pin != identity:
            raise SampleFailure("sample Component selector pin is stale")
        relative = os.path.relpath(resolved, component_root).replace(os.sep, "/")
        return ContentReference(selector.kind, relative, identity)

    if authoring.source_dependencies:
        raise SampleFailure(
            "sample harness does not accept unresolved repository source selectors"
        )
    definition = ComponentDefinition(
        authoring.coordinate,
        authoring.version,
        authoring.display_name,
        authoring.description,
        authoring.profiles,
        authoring.sample,
        tuple(
            Capability(
                item.name,
                item.version,
                None if item.interface is None else reference(item.interface).identity,
            )
            for item in authoring.provides
        ),
        authoring.requires,
        authoring.specification_provider,
        authoring.specification_roots,
        tuple(reference(item) for item in authoring.authoring_inputs),
        reference(authoring.workflow_definition),
        reference(authoring.routing_policy),
        authoring.flavor_slots,
        authoring.entrypoints,
        (),
        (),
    )
    if loaded.specification_set.provider_kind != authoring.specification_provider:
        raise SampleFailure("sample specification provider does not match component.md")
    loaded.require_unchanged(component_root)
    return definition, loaded, authoring.identity


def _load_sample(
    sample_root: Path,
) -> tuple[
    dict[str, Any],
    ComponentDefinition,
    LoadedSpecification,
    _SampleInputClosures,
]:
    harness_root = sample_harness_root(sample_root)
    sample_manifest = sample_harness_manifest(sample_root)
    component_manifest = sample_root / "component.md"
    metadata_content = sample_manifest.read_bytes()
    component_content = component_manifest.read_bytes()
    metadata = json.loads(metadata_content)
    if metadata.get("schema") != SAMPLE_SCHEMA:
        raise SampleFailure(f"unsupported sample schema: {sample_root.name}")
    definition, loaded, authoring_identity = _load_markdown_component(sample_root)
    if definition.coordinate.name != metadata["sample_id"] or not definition.sample:
        raise SampleFailure("sample metadata and canonical Component disagree")
    references = (
        *(
            (f"authoring-input:{index}", reference)
            for index, reference in enumerate(definition.authoring_inputs)
        ),
        *(
            (f"repository-source-dependency:{index}", reference)
            for index, reference in enumerate(definition.source_dependencies)
        ),
        ("workflow", definition.workflow_definition),
        ("routing-policy", definition.routing_policy),
    )
    sample_collection = project_boundary(
        sample_root, legacy=sample_root.parent
    ).resolve()
    if loaded.specification_set.provider_kind != definition.specification_provider:
        raise SampleFailure(
            "sample specification provider does not match its Component"
        )
    loaded.require_unchanged(sample_root)
    try:
        expected_authoring = ContentIdentity.parse_uri(
            metadata["component_authoring_identity"]
        )
        expected_specification = ContentIdentity.parse_uri(
            metadata["specification_identity"]
        )
        expected_execution = ContentIdentity.parse_uri(
            metadata["execution_interface_identity"]
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise SampleFailure("sample metadata lacks exact authoring identities") from exc
    if expected_authoring != authoring_identity:
        raise SampleFailure("sample metadata has a stale component.md identity")
    if expected_specification != loaded.specification_set.identity:
        raise SampleFailure("sample metadata has a stale specification identity")
    execution, execution_document = _execution_contract(sample_root, definition, loaded)
    del execution
    if expected_execution != ContentIdentity.parse_uri(execution_document.identity):
        raise SampleFailure("sample metadata has a stale execution interface identity")
    generation = PinnedInputClosure()
    prefix = f"component:{definition.coordinate.uri}"
    try:
        project = discover_project(sample_root)
        if project is not None:
            project_manifest = project.root / PROJECT_FILENAME
            project_content = project_manifest.read_bytes()
            generation.pin(
                project_manifest,
                boundary=project.root,
                label=f"{prefix}:project-manifest",
                expected_content=project_content,
            )
        generation.pin(
            component_manifest,
            boundary=sample_collection,
            label=f"{prefix}:manifest",
            expected_content=component_content,
        )
        for relative, content in loaded.contents:
            generation.pin(
                sample_root.joinpath(*Path(relative).parts),
                boundary=sample_collection,
                label=f"{prefix}:specification:{relative}",
                expected_content=content,
            )
        for role, reference in references:
            content = _pinned_project_content(
                sample_root,
                reference,
                boundary=sample_collection,
                source=f"{prefix}:{role}",
            )
            generation.pin(
                sample_root / reference.uri,
                boundary=sample_collection,
                label=f"{prefix}:{role}:{reference.kind}",
                expected_content=content,
                expected_identity=reference.identity,
            )
        execution_path = harness_root / "acceptance" / "execution.json"
        generation.pin(
            execution_path,
            boundary=harness_root,
            label=f"{prefix}:harness-execution-interface",
            expected_identity=(
                definition.acceptance_contracts[0].identity
                if len(definition.acceptance_contracts) == 1
                else None
            ),
        )
        verifier = generation.fork()
        verifier.pin(
            sample_manifest,
            boundary=harness_root,
            label=f"verifier:{definition.coordinate.uri}:sample-manifest",
            expected_content=metadata_content,
        )
        oracle_reference = _sample_oracle_reference(metadata)
        oracle_content = _pinned_project_content(
            harness_root,
            oracle_reference,
            boundary=harness_root,
            source="acceptance oracle",
        )
        verifier.pin(
            sample_harness_oracle(sample_root, oracle_reference),
            boundary=harness_root,
            label=f"verifier:{definition.coordinate.uri}:acceptance-oracle",
            expected_content=oracle_content,
            expected_identity=oracle_reference.identity,
        )
        if "portfolio_manifest" in metadata:
            from tests.conformance.support.durable_split_service import (
                DurableSplitPortfolioError,
                load_durable_split_portfolio,
            )

            try:
                portfolio = load_durable_split_portfolio(harness_root, metadata)
            except DurableSplitPortfolioError as exc:
                raise SampleFailure("sample portfolio authority is invalid") from exc
            verifier.pin(
                portfolio.path,
                boundary=harness_root,
                label=f"verifier:{definition.coordinate.uri}:portfolio-manifest",
                expected_identity=portfolio.reference.identity,
            )
            verifier.pin(
                portfolio.upstream_path,
                boundary=harness_root,
                label=f"verifier:{definition.coordinate.uri}:upstream-fixture",
                expected_identity=portfolio.upstream_reference.identity,
            )
            verifier.pin(
                portfolio.browser_path,
                boundary=harness_root,
                label=f"verifier:{definition.coordinate.uri}:browser-acceptance",
                expected_identity=portfolio.browser_reference.identity,
            )
            for component_harness in portfolio.component_harnesses:
                verifier.pin(
                    component_harness.execution_path,
                    boundary=harness_root.parent,
                    label=(
                        f"verifier:{definition.coordinate.uri}:"
                        f"{component_harness.role}-execution-interface"
                    ),
                    expected_identity=component_harness.execution_reference.identity,
                )
                verifier.pin(
                    component_harness.oracle_path,
                    boundary=harness_root.parent,
                    label=(
                        f"verifier:{definition.coordinate.uri}:"
                        f"{component_harness.role}-acceptance-oracle"
                    ),
                    expected_identity=component_harness.oracle_reference.identity,
                )
    except (KeyError, TypeError, ValueError, OSError, PinnedInputClosureError) as exc:
        raise SampleFailure("sample input closure is invalid") from exc
    return metadata, definition, loaded, _SampleInputClosures(generation, verifier)
