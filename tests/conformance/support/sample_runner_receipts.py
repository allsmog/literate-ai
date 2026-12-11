"""Project test-receipt projection, cache keys, and source-intelligence binding."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from literate_ai.adapters.cache.rebuild import write_rebuild_source_cache_lifecycle
from literate_ai.cache_directories import resolve_cache_directories
from literate_ai.contracts import (
    PROJECT_TEST_RUNNER_EVIDENCE_KIND,
    REBUILD_SOURCE_CACHE_DERIVATION_PLAN_SCHEMA,
    ContentIdentity,
    ProjectDefinition,
    ProjectTestEvidence,
    ProjectTestReceipt,
    ProjectTestReceiptProvisional,
    ProjectTestReceiptScope,
    ProjectTestSummary,
    RebuildSourceCacheControl,
    RebuildSourceCacheDecision,
    RebuildSourceCacheDerivationManifest,
    RebuildSourceCacheLifecycleBinding,
    RebuildSourceCacheLifecycleMember,
    SourceCacheModelBinding,
    SourceDerivationCacheKey,
    SourceIntelligenceArtifact,
    VersionedContentRef,
    canonical_identity,
)
from literate_ai.test_receipts import write_project_test_receipt_provisional
from literate_ai.test_runner_authority import sample_test_runner_source_closure_identity
from tests.conformance.support.sample_runner_diagnostics import (
    DURABLE_SPLIT_SERVICE_EXECUTION_REPORT_SCHEMA,
    REPORT_SCHEMA,
    STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA,
    SampleFailure,
)


def _standard_execution_reports(
    execution: Mapping[str, object],
) -> tuple[Mapping[str, object], ...]:
    """Expand a direct Standard run or the validated two-root portfolio envelope."""

    schema = execution.get("schema")
    if schema == STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA:
        return (execution,)
    if schema != DURABLE_SPLIT_SERVICE_EXECUTION_REPORT_SCHEMA:
        return ()
    if execution.get("proof_status") != "passed":
        raise SampleFailure("durable split report does not contain a passing proof")
    roots: list[Mapping[str, object]] = []
    for field in ("frontend_root", "collector_root"):
        root = execution.get(field)
        if (
            not isinstance(root, Mapping)
            or root.get("schema") != STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA
            or root.get("passed") is not True
            or not isinstance(root.get("component_lock_identity"), str)
        ):
            raise SampleFailure("durable split report omitted a passing Standard root")
        roots.append(root)
    declared = execution.get("component_lock_identities")
    nested = sorted(str(root["component_lock_identity"]) for root in roots)
    if (
        not isinstance(declared, list)
        or any(not isinstance(value, str) for value in declared)
        or sorted(declared) != nested
    ):
        raise SampleFailure("durable split report has inconsistent Component locks")
    return tuple(roots)


def _execution_cache_key(
    execution: Mapping[str, object], execution_index: int
) -> SourceDerivationCacheKey:
    bound = execution.get("_receipt_cache_key")
    if isinstance(bound, SourceDerivationCacheKey):
        return bound

    def execution_identity(field: str) -> ContentIdentity:
        value = execution.get(field)
        if not isinstance(value, str):
            raise SampleFailure(
                f"conformance execution[{execution_index}] omits {field} identity"
            )
        try:
            return ContentIdentity.parse_uri(value)
        except ValueError as exc:
            raise SampleFailure(
                f"conformance execution[{execution_index}] has invalid {field} identity"
            ) from exc

    coding_cli = execution.get("coding_cli")
    coding_model = execution.get("coding_model")
    if not isinstance(coding_cli, str) or not isinstance(coding_model, str):
        raise SampleFailure(
            f"conformance execution[{execution_index}] omits its coding model binding"
        )
    return SourceDerivationCacheKey(
        recipe_identity=execution_identity("recipe_identity"),
        execution_plan_identity=execution_identity("execution_plan_identity"),
        coding_cli_tool_binding_identity=execution_identity(
            "coding_cli_tool_binding_identity"
        ),
        model_binding=SourceCacheModelBinding(coding_cli, coding_model),
        request_identity=execution_identity("request_identity"),
    )


def _outer_bound_execution_cache_key(
    execution: Mapping[str, object],
    execution_index: int,
    source_cache_control: RebuildSourceCacheControl,
) -> SourceDerivationCacheKey:
    """Bind legacy execution evidence to its immutable outer derivation key.

    Candidate repair deliberately changes the coding-agent prompt by adding the
    prior rejection chain.  That accepted-attempt request remains provenance,
    but it cannot replace the derivation key that the outer CLI fixed before any
    generation began.  Match on the stable planned axes and permit the request
    identity to differ only for an explicit, complete retry chain.
    """

    observed = _execution_cache_key(execution, execution_index)
    recipe_matches = tuple(
        key
        for key in source_cache_control.derivation_manifest.cache_keys
        if key.recipe_identity == observed.recipe_identity
    )
    matches = tuple(
        key
        for key in recipe_matches
        if key.execution_plan_identity == observed.execution_plan_identity
        and key.coding_cli_tool_binding_identity
        == observed.coding_cli_tool_binding_identity
        and key.model_binding == observed.model_binding
        and key.source_semantics_identity == observed.source_semantics_identity
    )
    if len(matches) != 1:
        if recipe_matches and not matches:
            raise SampleFailure(
                f"conformance execution[{execution_index}] changed a stable outer "
                "derivation-key input"
            )
        raise SampleFailure(
            f"conformance execution[{execution_index}] cannot uniquely bind its "
            "outer derivation key"
        )
    planned = matches[0]
    if planned.request_identity != observed.request_identity:
        attempt_count = execution.get("generation_candidate_attempt_count")
        rejections = execution.get("rejected_generation_candidates")
        if (
            type(attempt_count) is not int
            or attempt_count < 2
            or not isinstance(rejections, list)
            or len(rejections) != attempt_count - 1
            or any(
                not isinstance(rejection, Mapping)
                or rejection.get("schema")
                != "literate-ai/generated-candidate-rejection@1"
                or rejection.get("attempt") != attempt
                for attempt, rejection in enumerate(rejections, start=1)
            )
        ):
            raise SampleFailure(
                f"conformance execution[{execution_index}] changed its planned "
                "request identity without an exact candidate retry chain"
            )
    return planned


def _report_component_lock_identities(
    report: Mapping[str, object],
) -> tuple[ContentIdentity, ...]:
    values: set[ContentIdentity] = set()
    samples = report.get("samples")
    if not isinstance(samples, list):
        raise SampleFailure("conformance report omits sample results")
    for sample in samples:
        executions = sample.get("executions") if isinstance(sample, Mapping) else None
        if not isinstance(executions, list):
            raise SampleFailure("conformance sample omits execution results")
        for execution in executions:
            if not isinstance(execution, Mapping):
                raise SampleFailure("conformance execution is not an object")
            standard_reports = _standard_execution_reports(execution)
            lock_reports = standard_reports or (execution,)
            for lock_report in lock_reports:
                value = lock_report.get("component_lock_identity")
                if not isinstance(value, str):
                    raise SampleFailure(
                        "conformance execution omits its Component lock"
                    )
                try:
                    values.add(ContentIdentity.parse_uri(value))
                except ValueError as exc:
                    raise SampleFailure(
                        "conformance execution has an invalid Component lock"
                    ) from exc
    return tuple(sorted(values, key=lambda identity: identity.uri))


def _receipt_source_intelligence(
    execution: Mapping[str, object],
    *,
    artifact_field: str,
    status_field: str,
    reason_field: str,
    label: str,
) -> tuple[str, str | None, SourceIntelligenceArtifact | None]:
    status = execution.get(status_field)
    if not isinstance(status, str) or status not in {
        "current",
        "off",
        "unavailable",
    }:
        raise SampleFailure(
            f"conformance {label} observed source-intelligence status "
            f"{status!r}; required 'current', 'off', or 'unavailable'"
        )
    reason_code = execution.get(reason_field)
    if reason_code is not None and not isinstance(reason_code, str):
        raise SampleFailure(f"conformance {label} has an invalid reason code")
    raw_artifact = execution.get(artifact_field)
    if status == "current":
        if not isinstance(raw_artifact, Mapping):
            raise SampleFailure(
                f"conformance receipt requires {label} source intelligence"
            )
        try:
            artifact = SourceIntelligenceArtifact.from_dict(raw_artifact)
        except (TypeError, ValueError) as exc:
            raise SampleFailure(
                f"conformance receipt contains invalid {label} source intelligence"
            ) from exc
        return status, reason_code, artifact
    if raw_artifact is not None:
        raise SampleFailure(
            f"conformance {label} source-intelligence status '{status}' "
            "cannot carry an artifact"
        )
    if status == "unavailable" and not reason_code:
        raise SampleFailure(
            f"conformance {label} source-intelligence status "
            "'unavailable' requires a reason code"
        )
    return status, reason_code, None


def _source_intelligence_status_identity(
    status: str, reason_code: str | None
) -> ContentIdentity:
    return canonical_identity(
        {
            "schema": "literate-ai/source-intelligence-status@1",
            "status": status,
            "reason_code": reason_code,
        }
    )


def _standard_receipt_executions(
    execution: Mapping[str, object],
    *,
    source_cache_control: RebuildSourceCacheControl | None,
) -> tuple[dict[str, object], ...]:
    """Expand one typed Standard report into exact derivation receipt members."""

    if execution.get("schema") != STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA:
        return ()
    if source_cache_control is None:
        raise SampleFailure(
            "Standard sample receipts require the outer derivation manifest"
        )
    nodes = execution.get("nodes")
    component_lock_identity = execution.get("component_lock_identity")
    variant_id = execution.get("variant_id")
    if (
        not isinstance(nodes, list)
        or not nodes
        or not isinstance(component_lock_identity, str)
        or not isinstance(variant_id, str)
    ):
        raise SampleFailure("Standard sample report omits typed receipt members")
    keys_by_recipe: dict[str, list[SourceDerivationCacheKey]] = {}
    for key in source_cache_control.derivation_manifest.cache_keys:
        keys_by_recipe.setdefault(key.recipe_identity.uri, []).append(key)
    result: list[dict[str, object]] = []
    required = (
        "recipe_identity",
        "source_tree_identity",
        "source_index_identity",
        "build_evidence_identity",
        "generated_test_evidence_identity",
        "acceptance_evidence_identity",
        "workspace_admission_identity",
        "provenance_evidence_identity",
        "source_sbom_identity",
        "resolved_sbom_identity",
    )
    for index, raw_node in enumerate(nodes):
        if not isinstance(raw_node, Mapping):
            raise SampleFailure(
                f"Standard sample receipt node[{index}] is not an object"
            )
        if any(not isinstance(raw_node.get(field), str) for field in required):
            raise SampleFailure(
                f"Standard sample receipt node[{index}] omits typed evidence"
            )
        recipe_identity = str(raw_node["recipe_identity"])
        matches = keys_by_recipe.get(recipe_identity, [])
        if len(matches) != 1:
            raise SampleFailure(
                "Standard sample receipt cannot uniquely bind its derivation key"
            )
        result.append(
            {
                "passed": True,
                "_standard_receipt_member": True,
                "_receipt_cache_key": matches[0],
                "execution_variant": variant_id,
                "component_lock_identity": component_lock_identity,
                **{field: raw_node[field] for field in required},
            }
        )
    return tuple(result)


def project_test_receipt(
    report: Mapping[str, object],
    project_definition: ProjectDefinition,
    project_revision_identity: ContentIdentity,
    *,
    lifecycle_request_identity: ContentIdentity | None = None,
    lifecycle_command_identity: ContentIdentity | None = None,
    source_cache_control: RebuildSourceCacheControl | None = None,
    source_cache_decision: RebuildSourceCacheDecision | None = None,
    source_cache_lifecycle_path: Path | None = None,
    tested_pin_binding_expectation: object | None = None,
    receipt_scope: ProjectTestReceiptScope | None = None,
) -> ProjectTestReceipt:
    """Collapse one complete passing report into a tiny content-addressed receipt.

    With ``tested_pin_binding_expectation`` (the independently derived sample
    scope, locks, plan and request) the receipt also names its conformance binding,
    computed by the framework owner before the receipt bytes exist. Without it the
    receipt is unchanged.
    """

    policy = project_definition.test_receipt_policy
    if policy is None:
        raise SampleFailure(
            "project test receipt policy is required before a candidate can be produced"
        )
    if project_definition.source_cache is not None:
        raise SampleFailure(
            "sample runner cannot receipt a configured source cache until its exact "
            "resolver decision is wired into every execution"
        )
    runner_identity = sample_test_runner_identity()
    if runner_identity != policy.runner_identity:
        raise SampleFailure(
            "sample test runner does not match the identity authorized by "
            "project policy"
        )
    if receipt_scope is not None and not isinstance(
        receipt_scope, ProjectTestReceiptScope
    ):
        raise SampleFailure("receipt_scope must be a ProjectTestReceiptScope")
    effective_scope = (
        receipt_scope if receipt_scope is not None else ProjectTestReceiptScope()
    )
    if not effective_scope.satisfies(policy.effective_receipt_scope):
        raise SampleFailure(
            "executed receipt scope does not satisfy project test receipt policy"
        )
    if report.get("schema") != REPORT_SCHEMA or report.get("passed") is not True:
        raise SampleFailure(
            "only a complete passing conformance report can be receipted"
        )
    samples = report.get("samples")
    if not isinstance(samples, list) or not samples:
        raise SampleFailure("conformance receipt requires non-empty sample results")
    executions: list[Mapping[str, object]] = []
    suite_members: list[dict[str, object]] = []
    subject_members: list[dict[str, object]] = []
    source_intelligence_members: list[dict[str, object]] = []
    for sample in samples:
        if not isinstance(sample, Mapping) or sample.get("passed") is not True:
            raise SampleFailure("conformance receipt cannot include a failing sample")
        sample_executions = sample.get("executions")
        if not isinstance(sample_executions, list) or not sample_executions:
            raise SampleFailure("conformance receipt requires sample executions")
        for execution in sample_executions:
            if not isinstance(execution, Mapping):
                raise SampleFailure("conformance receipt cannot include a failed run")
            standard_reports = _standard_execution_reports(execution)
            if standard_reports:
                if execution.get("schema") == STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA:
                    if execution.get("passed") is not True:
                        raise SampleFailure(
                            "conformance receipt cannot include a failed run"
                        )
                for standard_report in standard_reports:
                    standard_members = _standard_receipt_executions(
                        standard_report, source_cache_control=source_cache_control
                    )
                    standard_sample = standard_report.get("sample_id")
                    if not isinstance(standard_sample, str):
                        standard_sample = sample.get("sample_id")
                    for member in standard_members:
                        executions.append(member)
                        source_intelligence_members.append(
                            {
                                "sample": standard_sample,
                                "variant": member["execution_variant"],
                                "intelligence": member["source_index_identity"],
                                "tree": member["source_tree_identity"],
                                "lifecycle": "standard",
                            }
                        )
                        suite_members.append(
                            {
                                "sample": standard_sample,
                                "variant": member["execution_variant"],
                                "generated": member["generated_test_evidence_identity"],
                                "acceptance": member["acceptance_evidence_identity"],
                                "assertions": sample.get("assertions"),
                                "lifecycle": "standard",
                            }
                        )
                        subject_members.append(
                            {
                                "sample": standard_sample,
                                "variant": member["execution_variant"],
                                "recipe": member["recipe_identity"],
                                "tree": member["source_tree_identity"],
                                "artifact": member["build_evidence_identity"],
                                "lifecycle": "standard",
                            }
                        )
                continue
            if execution.get("passed") is not True:
                raise SampleFailure("conformance receipt cannot include a failed run")
            executions.append(execution)
            (
                generated_source_intelligence_status,
                generated_source_intelligence_reason_code,
                source_intelligence,
            ) = _receipt_source_intelligence(
                execution,
                artifact_field="generated_source_intelligence",
                status_field="source_intelligence_status",
                reason_field="source_intelligence_reason_code",
                label="generated",
            )
            workspace_tree_identity = execution.get("workspace_tree_digest")
            if source_intelligence is not None:
                if source_intelligence.source_tree_identity != workspace_tree_identity:
                    raise SampleFailure(
                        "conformance source intelligence names another workspace tree"
                    )
            (
                accepted_source_intelligence_status,
                accepted_source_intelligence_reason_code,
                accepted_source_intelligence,
            ) = _receipt_source_intelligence(
                execution,
                artifact_field="accepted_source_intelligence",
                status_field="accepted_source_intelligence_status",
                reason_field="accepted_source_intelligence_reason_code",
                label="accepted",
            )
            if accepted_source_intelligence is not None:
                if (
                    accepted_source_intelligence.source_tree_identity
                    != workspace_tree_identity
                ):
                    raise SampleFailure(
                        "accepted source intelligence names another workspace tree"
                    )
            source_intelligence_members.append(
                {
                    "sample": sample.get("sample_id"),
                    "variant": execution.get("execution_variant"),
                    "generated_status": generated_source_intelligence_status,
                    "generated_reason_code": (
                        generated_source_intelligence_reason_code
                    ),
                    "generated_intelligence": (
                        None
                        if source_intelligence is None
                        else source_intelligence.intelligence_identity
                    ),
                    "generated_binding": (
                        None
                        if source_intelligence is None
                        else source_intelligence.artifact_binding
                    ),
                    "generated_artifact": (
                        None
                        if source_intelligence is None
                        else source_intelligence.artifact_identity
                    ),
                    "accepted_status": accepted_source_intelligence_status,
                    "accepted_reason_code": accepted_source_intelligence_reason_code,
                    "accepted_intelligence": (
                        None
                        if accepted_source_intelligence is None
                        else accepted_source_intelligence.intelligence_identity
                    ),
                    "accepted_binding": (
                        None
                        if accepted_source_intelligence is None
                        else accepted_source_intelligence.artifact_binding
                    ),
                    "accepted_artifact": (
                        None
                        if accepted_source_intelligence is None
                        else accepted_source_intelligence.artifact_identity
                    ),
                    "tree": (
                        None
                        if source_intelligence is None
                        else source_intelligence.source_tree_identity
                    ),
                    "snapshot": (
                        None
                        if source_intelligence is None
                        else source_intelligence.source_snapshot_identity
                    ),
                }
            )
            suite_members.append(
                {
                    "sample": sample.get("sample_id"),
                    "variant": execution.get("execution_variant"),
                    "generated": execution.get("generated_test_suite_identity"),
                    "acceptance": execution.get("acceptance_contract_identity"),
                    "oracle": execution.get("acceptance_oracle_identity"),
                    "probe": execution.get("post_build_runtime_probe_case_id"),
                    "assertions": sample.get("assertions"),
                }
            )
            generation_inputs = execution.get("generation_input_closure")
            verifier_inputs = execution.get("verifier_input_closure")
            subject_members.append(
                {
                    "sample": sample.get("sample_id"),
                    "variant": execution.get("execution_variant"),
                    "recipe": execution.get("recipe_identity"),
                    "tree": execution.get("accepted_tree_identity"),
                    "artifact": execution.get("build_artifact_identity"),
                    "generation_inputs": (
                        generation_inputs.get("identity")
                        if isinstance(generation_inputs, Mapping)
                        else None
                    ),
                    "verifier_inputs": (
                        verifier_inputs.get("identity")
                        if isinstance(verifier_inputs, Mapping)
                        else None
                    ),
                }
            )
    total = report.get("test_count")
    if type(total) is not int or total < 1:
        raise SampleFailure("conformance report has an invalid test count")
    if total < policy.minimum_test_count:
        raise SampleFailure(
            "conformance report contains fewer tests than project policy requires"
        )
    from literate_ai.application.sample_conformance_binding import (
        sample_test_subject_members,
        sample_test_suite_members,
    )

    # The framework-owned consumer recomputes this subject from the report; any
    # divergence between the two constructions refuses here, in every real run.
    if (
        sample_test_subject_members(report) != subject_members
        or sample_test_suite_members(report) != suite_members
    ):
        raise SampleFailure(
            "conformance subject or suite members diverge from the framework owner"
        )
    suite_identity = canonical_identity(
        {"schema": "literate-ai/sample-test-suite@1", "members": suite_members}
    )
    subject_identity = canonical_identity(
        {
            "schema": "literate-ai/sample-test-subject@1",
            "project": project_revision_identity.uri,
            "members": subject_members,
        }
    )
    authoritative_report = dict(report)
    authoritative_report.pop("operational_metrics", None)
    result_identity = canonical_identity(authoritative_report)
    if lifecycle_request_identity is None:
        raise SampleFailure(
            "conformance receipt requires an exact lifecycle request identity"
        )
    planned_cache_keys = tuple(
        sorted(
            (
                _execution_cache_key(execution, index)
                for index, execution in enumerate(executions)
            ),
            key=lambda key: key.identity.uri,
        )
    )
    component_lock_identities = tuple(
        sorted(
            {
                ContentIdentity.parse_uri(str(item["component_lock_identity"]))
                for item in executions
            },
            key=lambda identity: identity.uri,
        )
    )
    if source_cache_control is None:
        lifecycle_plan_identity = canonical_identity(
            {
                "schema": REBUILD_SOURCE_CACHE_DERIVATION_PLAN_SCHEMA,
                "component_lock_identities": [
                    identity.uri for identity in component_lock_identities
                ],
                "cache_key_identities": [
                    key.identity.uri for key in planned_cache_keys
                ],
            }
        )
        manifest = RebuildSourceCacheDerivationManifest(
            planning_request_identity=canonical_identity(
                {
                    "schema": "literate-ai/direct-receipt-planning-request@1",
                    "lifecycle_request_identity": lifecycle_request_identity.uri,
                    "lifecycle_command_identity": (
                        None
                        if lifecycle_command_identity is None
                        else lifecycle_command_identity.uri
                    ),
                }
            ),
            project_revision_identity=project_revision_identity,
            lifecycle_driver_identity=runner_identity,
            lifecycle_plan_identity=lifecycle_plan_identity,
            component_lock_identities=component_lock_identities,
            cache_keys=planned_cache_keys,
        )
        source_cache_control = RebuildSourceCacheControl(
            lifecycle_request_identity=lifecycle_request_identity,
            project_revision_identity=project_revision_identity,
            configuration=None,
            derivation_manifest=manifest,
            component_lock_identities=component_lock_identities,
        )
    if source_cache_decision is None:
        source_cache_decision = RebuildSourceCacheDecision.fresh(source_cache_control)
    if (
        source_cache_control.lifecycle_request_identity != lifecycle_request_identity
        or source_cache_control.project_revision_identity != project_revision_identity
        or source_cache_control.configuration != project_definition.source_cache
        or source_cache_control.component_lock_identities != component_lock_identities
    ):
        raise SampleFailure("source-cache control does not bind this lifecycle")
    try:
        source_cache_decision.validate_against(source_cache_control)
    except (TypeError, ValueError) as exc:
        raise SampleFailure("source-cache decision is invalid") from exc
    lifecycle_plan_identity = (
        source_cache_control.derivation_manifest.lifecycle_plan_identity
    )
    lifecycle_members: list[RebuildSourceCacheLifecycleMember] = []
    for index, item in enumerate(executions):

        def execution_identity(
            field: str,
            execution: Mapping[str, object] = item,
            execution_index: int = index,
        ) -> ContentIdentity:
            value = execution.get(field)
            if not isinstance(value, str):
                raise SampleFailure(
                    f"conformance execution[{execution_index}] omits {field} identity"
                )
            try:
                return ContentIdentity.parse_uri(value)
            except ValueError as exc:
                raise SampleFailure(
                    f"conformance execution[{execution_index}] has invalid {field} "
                    "identity"
                ) from exc

        cache_key = _outer_bound_execution_cache_key(
            item,
            index,
            source_cache_control,
        )
        if item.get("_standard_receipt_member") is True:
            lifecycle_members.append(
                RebuildSourceCacheLifecycleMember(
                    cache_key=cache_key,
                    accepted_entry_identity=None,
                    source_tree_identity=execution_identity("source_tree_identity"),
                    source_intelligence_identity=execution_identity(
                        "source_index_identity"
                    ),
                    build_evidence_identity=execution_identity(
                        "build_evidence_identity"
                    ),
                    test_evidence_identity=execution_identity(
                        "generated_test_evidence_identity"
                    ),
                    acceptance_evidence_identity=execution_identity(
                        "acceptance_evidence_identity"
                    ),
                    workspace_admission_identity=execution_identity(
                        "workspace_admission_identity"
                    ),
                    provenance_evidence_identity=execution_identity(
                        "provenance_evidence_identity"
                    ),
                    source_sbom_identity=execution_identity("source_sbom_identity"),
                    resolved_sbom_identity=execution_identity("resolved_sbom_identity"),
                )
            )
            continue
        (
            accepted_source_intelligence_status,
            accepted_source_intelligence_reason_code,
            accepted_intelligence,
        ) = _receipt_source_intelligence(
            item,
            artifact_field="accepted_source_intelligence",
            status_field="accepted_source_intelligence_status",
            reason_field="accepted_source_intelligence_reason_code",
            label=f"execution[{index}] accepted",
        )
        lifecycle_members.append(
            RebuildSourceCacheLifecycleMember(
                cache_key=cache_key,
                accepted_entry_identity=None,
                source_tree_identity=execution_identity("accepted_tree_identity"),
                source_intelligence_identity=(
                    _source_intelligence_status_identity(
                        accepted_source_intelligence_status,
                        accepted_source_intelligence_reason_code,
                    )
                    if accepted_intelligence is None
                    else ContentIdentity.parse_uri(
                        accepted_intelligence.intelligence_identity
                    )
                ),
                build_evidence_identity=canonical_identity(
                    {
                        "schema": "literate-ai/sample-build-member@1",
                        "artifact": item.get("build_artifact_identity"),
                        "toolchain": item.get("build_toolchain_identity"),
                    }
                ),
                test_evidence_identity=canonical_identity(
                    {
                        "schema": "literate-ai/sample-test-member@1",
                        "suite": item.get("generated_test_suite_identity"),
                        "cases": item.get("execution_cases"),
                    }
                ),
                acceptance_evidence_identity=canonical_identity(
                    {
                        "schema": "literate-ai/sample-acceptance-member@1",
                        "contract": item.get("acceptance_contract_identity"),
                        "oracle": item.get("acceptance_oracle_identity"),
                        "probe": item.get("post_build_runtime_probe_case_id"),
                        "cases": item.get("execution_cases"),
                    }
                ),
                workspace_admission_identity=canonical_identity(
                    {
                        "schema": "literate-ai/sample-workspace-member@1",
                        "tree": item.get("accepted_tree_identity"),
                        "workspace": item.get("workspace_tree_digest"),
                        "source_intelligence": (
                            None
                            if accepted_intelligence is None
                            else accepted_intelligence.to_dict()
                        ),
                        "source_intelligence_status": (
                            accepted_source_intelligence_status
                        ),
                        "source_intelligence_reason_code": (
                            accepted_source_intelligence_reason_code
                        ),
                    }
                ),
                provenance_evidence_identity=canonical_identity(
                    {
                        "schema": "literate-ai/sample-provenance-member@1",
                        "recipe": item.get("recipe_identity"),
                        "request": item.get("request_identity"),
                        "tree": item.get("accepted_tree_identity"),
                        "suite": item.get("generated_test_suite_identity"),
                    }
                ),
                source_sbom_identity=execution_identity("source_sbom_identity"),
                resolved_sbom_identity=execution_identity("resolved_sbom_identity"),
            )
        )
    lifecycle_members.sort(key=lambda member: member.cache_key.identity.uri)
    lifecycle = RebuildSourceCacheLifecycleBinding(
        control_identity=source_cache_control.identity,
        decision_identity=source_cache_decision.identity,
        lifecycle_request_identity=lifecycle_request_identity,
        lifecycle_plan_identity=lifecycle_plan_identity,
        receipt_subject_identity=subject_identity,
        component_lock_identities=component_lock_identities,
        derivation_key_identities=tuple(
            member.cache_key.identity for member in lifecycle_members
        ),
        members=tuple(lifecycle_members),
    )
    evidence_values = {
        "lifecycle-plan": lifecycle_plan_identity,
        "source-cache-decision": source_cache_decision.identity,
        "source-cache-lifecycle": lifecycle.identity,
        **{
            kind: lifecycle.evidence_identity(kind) for kind in lifecycle.EVIDENCE_KINDS
        },
        "observation-result": canonical_identity(
            {
                "executions": [
                    {
                        "artifact_tree": item.get("execution_artifact_tree_identity"),
                        "cases": item.get("execution_cases"),
                    }
                    for item in executions
                ],
                "source_intelligence": source_intelligence_members,
            }
        ),
        "security-scan-report": canonical_identity(
            [
                {
                    "classification": item.get("source_security_classification_digest"),
                    "build_authorization": item.get("build_authorization_id"),
                    "security_profile": item.get("build_security_profile"),
                }
                for item in executions
            ]
        ),
        PROJECT_TEST_RUNNER_EVIDENCE_KIND: runner_identity,
    }
    if lifecycle_request_identity is not None:
        evidence_values["lifecycle-request"] = lifecycle_request_identity
    if lifecycle_command_identity is not None:
        evidence_values["lifecycle-command"] = lifecycle_command_identity
    # BUILD_DIR/OBJ_DIR here are whatever the outer litai bound for this lifecycle --
    # an explicit --build-dir/--obj-dir, else the inherited environment, else the
    # portable default -- so the receipt states the cache custody actually used.
    evidence_values["cache-directory-custody"] = resolve_cache_directories(
        Path(__file__).resolve().parents[3]
    ).identity
    missing_evidence = set(policy.required_evidence_kinds) - evidence_values.keys()
    if missing_evidence:
        raise SampleFailure(
            "sample runner cannot produce project-required evidence: "
            + ", ".join(sorted(missing_evidence))
        )
    evidence = tuple(
        ProjectTestEvidence(kind, identity)
        for kind, identity in sorted(evidence_values.items())
    )
    receipt = ProjectTestReceipt(
        project_id=project_definition.project_id,
        project_revision_identity=project_revision_identity,
        subject_identity=subject_identity,
        suite=VersionedContentRef(
            "test-suite",
            policy.suite_id,
            policy.suite_version,
            suite_identity,
        ),
        outcome="passed",
        summary=ProjectTestSummary(total, total, 0, 0),
        result_identity=result_identity,
        evidence=evidence,
        receipt_scope=receipt_scope,
    )
    try:
        lifecycle.validate_against(
            source_cache_control,
            source_cache_decision,
            receipt,
        )
        if source_cache_lifecycle_path is not None:
            write_rebuild_source_cache_lifecycle(
                source_cache_lifecycle_path,
                lifecycle,
            )
    except (TypeError, ValueError) as exc:
        raise SampleFailure(
            "conformance receipt does not bind exact source-cache lifecycle membership"
        ) from exc
    if tested_pin_binding_expectation is not None:
        from literate_ai.application.sample_conformance_binding import (
            sample_conformance_binding,
        )

        binding, _roots = sample_conformance_binding(
            receipt, report, tested_pin_binding_expectation
        )
        receipt = replace(
            receipt,
            evidence=tuple(
                sorted(
                    (
                        *receipt.evidence,
                        ProjectTestEvidence("tested-pin-binding", binding.identity),
                    ),
                    key=lambda item: item.kind,
                )
            ),
        )
    return receipt


def sample_test_runner_identity() -> ContentIdentity:
    """Identify the complete runner source closure authorized to issue receipts."""

    repository = Path(__file__).resolve().parents[3]
    return sample_test_runner_source_closure_identity(repository)


def write_project_test_receipt_candidate(
    target: Path,
    provisional: ProjectTestReceiptProvisional,
    *,
    repository_root: Path,
) -> None:
    """Write one driver assertion for outer finalization, never a public candidate."""

    if target.is_symlink():
        raise SampleFailure("test receipt candidate cannot be a symbolic link")
    resolved = target.resolve()
    repository = repository_root.resolve(strict=True)
    if resolved == repository or resolved.is_relative_to(repository):
        raise SampleFailure(
            "test receipt candidate must be written outside the repository"
        )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    if resolved.parent.is_symlink() or not resolved.parent.is_dir():
        raise SampleFailure("test receipt candidate parent must be a regular directory")
    write_project_test_receipt_provisional(resolved, provisional)
