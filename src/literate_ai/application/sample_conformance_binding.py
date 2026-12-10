"""The framework's own conformance receipt: its tested-pin binding and consumer.

The conformance receipt's subject is ``literate-ai/sample-test-subject@1`` over
every sample execution member: each Component node of every Standard sample run
(several per sample, possibly sharing dependency Components across samples) and
each native execution. It is not a Standard accepted-roots aggregate, so it has
its own ``sample-conformance-subject`` correspondence and consumer contract.

Membership is recomputed from independent owners: the expected sample set and
each sample's Component lock and node revisions come from the samples at the
head (``SampleLockAuthority``); the report (an authenticated derivation input)
supplies only execution products (exports and SBOMs), which must agree with it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.contracts.testing import (
    PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND,
    TESTED_PIN_BINDING_COVERAGE_UNKNOWN,
    TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE,
    ProjectTestReceipt,
    ProjectTestReceiptPolicy,
    TestedPinBinding,
    TestedPinBindingParticipant,
    require_tested_pin_binding,
)

from .pinned_test_dispatch import PinKind, pin_closure_identity
from .standard_tested_pin_binding import (
    StandardTestedPinBindingError,
    standard_root_binding_from_members,
)

CONFORMANCE_REPORT_SCHEMA = "literate-ai/conformance-report@7"
STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA = (
    "literate-ai/standard-sample-execution-report@1"
)
DURABLE_SPLIT_SERVICE_EXECUTION_REPORT_SCHEMA = (
    "literate-ai/durable-split-service-execution@1"
)
SAMPLE_TEST_SUBJECT_SCHEMA = "literate-ai/sample-test-subject@1"
SAMPLE_TEST_SUITE_SCHEMA = "literate-ai/sample-test-suite@1"
SAMPLE_CONFORMANCE_CONSUMER = canonical_identity(
    {
        "schema": "literate-ai/sample-conformance-binding-consumer@1",
        "subject_correspondence": TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE,
    }
)
SAMPLE_CONFORMANCE_COORDINATE = "sample-conformance"
SAMPLE_CONFORMANCE_PIN_SCHEMA = "literate-ai/sample-conformance-pin@1"


def _error(code: str, message: str) -> None:
    raise StandardTestedPinBindingError(code, message)


def _uri(value: object, label: str) -> ContentIdentity:
    try:
        return ContentIdentity.parse_uri(str(value))
    except (TypeError, ValueError) as exc:
        raise StandardTestedPinBindingError(
            "conformance.report_invalid", f"{label} is not a content identity"
        ) from exc


def standard_execution_reports(
    execution: Mapping[str, object],
) -> tuple[Mapping[str, object], ...]:
    """The Standard root reports one execution contributes (the driver's rule)."""

    schema = execution.get("schema")
    if schema == STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA:
        return (execution,)
    if schema != DURABLE_SPLIT_SERVICE_EXECUTION_REPORT_SCHEMA:
        return ()
    if execution.get("proof_status") != "passed":
        _error("conformance.report_invalid", "durable split proof did not pass")
    roots = []
    for field in ("frontend_root", "collector_root"):
        root = execution.get(field)
        if (
            not isinstance(root, Mapping)
            or root.get("schema") != STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA
            or root.get("passed") is not True
            or not isinstance(root.get("component_lock_identity"), str)
        ):
            _error("conformance.report_invalid", "durable split omitted a root")
        roots.append(root)
    declared = execution.get("component_lock_identities")
    if not isinstance(declared, list) or sorted(map(str, declared)) != sorted(
        str(root["component_lock_identity"]) for root in roots
    ):
        _error("conformance.report_invalid", "durable split locks are inconsistent")
    return tuple(roots)


def _samples(report: Mapping[str, object]) -> list[Mapping[str, object]]:
    if (
        report.get("schema") != CONFORMANCE_REPORT_SCHEMA
        or report.get("passed") is not True
    ):
        _error("conformance.report_invalid", "not a passing conformance report")
    samples = report.get("samples")
    if not isinstance(samples, list) or not samples:
        _error("conformance.report_invalid", "conformance report has no samples")
    sample_ids = []
    for sample in samples:
        if not isinstance(sample, Mapping) or sample.get("passed") is not True:
            _error("conformance.report_invalid", "a sample did not pass")
        if not isinstance(sample.get("executions"), list) or not sample["executions"]:
            _error("conformance.report_invalid", "a sample has no executions")
        sample_ids.append(sample.get("sample_id"))
        for execution in sample["executions"]:
            if not isinstance(execution, Mapping):
                _error("conformance.report_invalid", "an execution is not an object")
            schema = execution.get("schema")
            if schema == DURABLE_SPLIT_SERVICE_EXECUTION_REPORT_SCHEMA:
                continue  # its proof and both roots are checked when expanded
            if execution.get("passed") is not True:
                _error(
                    "conformance.execution_failed",
                    "a failed execution cannot be a conformance member",
                )
    if len(set(sample_ids)) != len(sample_ids):
        _error("conformance.report_invalid", "a sample appears twice")
    return samples


def sample_test_subject_members(
    report: Mapping[str, object],
) -> list[dict[str, object]]:
    """The exact ``sample-test-subject@1`` members the driver's receipt binds."""

    members: list[dict[str, object]] = []
    for sample in _samples(report):
        for execution in sample["executions"]:
            if not isinstance(execution, Mapping):
                _error("conformance.report_invalid", "an execution is not an object")
            standard = standard_execution_reports(execution)
            if standard:
                for standard_report in standard:
                    sample_id = standard_report.get("sample_id")
                    if not isinstance(sample_id, str):
                        sample_id = sample.get("sample_id")
                    for node in _nodes(standard_report):
                        members.append(
                            {
                                "sample": sample_id,
                                "variant": standard_report["variant_id"],
                                "recipe": node["recipe_identity"],
                                "tree": node["source_tree_identity"],
                                "artifact": node["build_evidence_identity"],
                                "lifecycle": "standard",
                            }
                        )
                continue
            generation = execution.get("generation_input_closure")
            verifier = execution.get("verifier_input_closure")
            members.append(
                {
                    "sample": sample.get("sample_id"),
                    "variant": execution.get("execution_variant"),
                    "recipe": execution.get("recipe_identity"),
                    "tree": execution.get("accepted_tree_identity"),
                    "artifact": execution.get("build_artifact_identity"),
                    "generation_inputs": (
                        generation.get("identity")
                        if isinstance(generation, Mapping)
                        else None
                    ),
                    "verifier_inputs": (
                        verifier.get("identity")
                        if isinstance(verifier, Mapping)
                        else None
                    ),
                }
            )
    return members


def sample_test_suite_members(
    report: Mapping[str, object],
) -> list[dict[str, object]]:
    """The exact ``sample-test-suite@1`` members the driver's receipt binds."""

    members: list[dict[str, object]] = []
    for sample in _samples(report):
        for execution in sample["executions"]:
            standard = standard_execution_reports(execution)
            if standard:
                for standard_report in standard:
                    sample_id = standard_report.get("sample_id")
                    if not isinstance(sample_id, str):
                        sample_id = sample.get("sample_id")
                    for node in _nodes(standard_report):
                        members.append(
                            {
                                "sample": sample_id,
                                "variant": standard_report["variant_id"],
                                "generated": node.get(
                                    "generated_test_evidence_identity"
                                ),
                                "acceptance": node.get("acceptance_evidence_identity"),
                                "assertions": sample.get("assertions"),
                                "lifecycle": "standard",
                            }
                        )
                continue
            members.append(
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
    return members


def sample_test_suite_identity(report: Mapping[str, object]) -> ContentIdentity:
    return canonical_identity(
        {
            "schema": SAMPLE_TEST_SUITE_SCHEMA,
            "members": sample_test_suite_members(report),
        }
    )


def sample_test_subject_identity(
    report: Mapping[str, object], project_revision_identity: ContentIdentity
) -> ContentIdentity:
    return canonical_identity(
        {
            "schema": SAMPLE_TEST_SUBJECT_SCHEMA,
            "project": project_revision_identity.uri,
            "members": sample_test_subject_members(report),
        }
    )


def authoritative_report_identity(report: Mapping[str, object]) -> ContentIdentity:
    """The receipt's ``result_identity``: the report without operational metrics."""

    value = dict(report)
    value.pop("operational_metrics", None)
    return canonical_identity(value)


_NODE_FIELDS = (
    "component_revision",
    "recipe_identity",
    "source_tree_identity",
    "build_evidence_identity",
    "resolved_sbom_identity",
)


def _nodes(standard_report: Mapping[str, object]) -> list[Mapping[str, object]]:
    nodes = standard_report.get("nodes")
    if (
        not isinstance(nodes, list)
        or not nodes
        or not isinstance(standard_report.get("variant_id"), str)
        or not isinstance(standard_report.get("component_lock_identity"), str)
    ):
        _error("conformance.report_invalid", "Standard report omits typed members")
    for node in nodes:
        if not isinstance(node, Mapping) or any(
            not isinstance(node.get(field), str) for field in _NODE_FIELDS
        ):
            _error("conformance.report_invalid", "Standard node omits typed evidence")
        exports = node.get("artifact_export_identities")
        if not isinstance(exports, list) or any(
            not isinstance(i, str) for i in exports
        ):
            _error("conformance.report_invalid", "Standard node omits its exports")
    return nodes


@dataclass(frozen=True, slots=True)
class SampleLockAuthority:
    """One sample's independently configured variants and Component locks.

    ``variants`` is the exact configured variant set for the sample; ``locks`` maps
    each of the sample's lock identities to that lock's node revisions (a durable
    split sample has two roots, so two locks).
    """

    sample_id: str
    variants: tuple[str, ...]
    locks: tuple[tuple[ContentIdentity, tuple[ContentIdentity, ...]], ...]

    def __post_init__(self) -> None:
        if not isinstance(self.sample_id, str) or not self.sample_id:
            raise TypeError("sample id required")
        if not self.variants or len(set(self.variants)) != len(self.variants):
            raise TypeError("sample variants must be unique and nonempty")
        if not self.locks or len({lock for lock, _ in self.locks}) != len(self.locks):
            raise TypeError("sample locks must be unique and nonempty")
        for lock, revisions in self.locks:
            if not isinstance(lock, ContentIdentity) or not revisions:
                raise TypeError("each lock needs its revisions")
            if len(set(revisions)) != len(revisions):
                raise TypeError("lock revisions must be unique")

    def revisions(self, lock: ContentIdentity) -> tuple[ContentIdentity, ...] | None:
        return dict(self.locks).get(lock)


@dataclass(frozen=True, slots=True)
class StandardRootExpectation:
    """Independent context for one Standard root run of one sample variant.

    ``plan_identity`` is the root's execution plan from the Standard planner at the
    head; the request, command, runner and policies come from the configured
    driver and its finalization owner. None of them is read from the report.
    """

    plan_identity: ContentIdentity
    project_revision_identity: ContentIdentity
    lifecycle_request_identity: ContentIdentity
    lifecycle_command_identity: ContentIdentity
    runner_identity: ContentIdentity
    lifecycle_policy_identity: ContentIdentity
    receipt_policy_identity: ContentIdentity
    # The root's own Standard receipt chain, issued by the original verification
    # owner from that root's independently selected current evidence.
    authenticated: object = None


def _authenticated_root(prepared) -> tuple[object, TestedPinBinding]:
    from literate_ai.contracts.testing import ProjectTestReceiptFinalizedCandidate

    from .standard_tested_pin_admission import _binding_named, _named, _objects

    objects = _objects(prepared)
    content = objects.get(prepared.current.receipt.identity)
    if content is None:
        _error("conformance.root_unauthenticated", "root receipt bytes are absent")
    candidate = ProjectTestReceiptFinalizedCandidate.from_dict(json.loads(content))
    if content != canonical_json_bytes(candidate.to_dict()) + b"\n":
        _error("conformance.root_unauthenticated", "root receipt is not canonical")
    return candidate, _binding_named(objects, _named(candidate))


@dataclass(frozen=True, slots=True)
class ConformanceExpectation:
    """Everything the conformance consumer compares against, from its own owners."""

    project_id: str
    project_revision_identity: ContentIdentity
    plan_identity: ContentIdentity
    lifecycle_request_identity: ContentIdentity
    lifecycle_command_identity: ContentIdentity | None
    receipt_policy: ProjectTestReceiptPolicy
    lifecycle_policy_identity: ContentIdentity | None
    samples: Mapping[str, SampleLockAuthority]
    # Keyed by (sample, variant, lock URI).
    roots: Mapping[tuple[str, str, str], StandardRootExpectation]


def _sorted_unique(values: Iterable[ContentIdentity]) -> tuple[ContentIdentity, ...]:
    return tuple(sorted(set(values), key=lambda item: item.uri))


def expected_root_bindings(
    report: Mapping[str, object], expectation: ConformanceExpectation
) -> dict[tuple[str, str, str], TestedPinBinding]:
    """Every Standard root's binding, recomputed through the Standard owner.

    Revisions come from the sample's own lock, context from the root expectation;
    only execution products (aggregate, exports, SBOMs) come from the report, and
    the report's own plan must equal the independent plan.
    """

    roots: dict[tuple[str, str, str], TestedPinBinding] = {}
    for sample in _samples(report):
        sample_id = str(sample.get("sample_id"))
        authority = expectation.samples.get(sample_id)
        if authority is None:
            _error("conformance.not_member", "a reported sample is not in scope")
        for execution in sample["executions"]:
            for standard_report in standard_execution_reports(execution):
                lock = _uri(standard_report["component_lock_identity"], "lock")
                variant = str(standard_report.get("variant_id"))
                revisions = authority.revisions(lock)
                if revisions is None:
                    _error("conformance.not_member", "Standard run uses another lock")
                key = (sample_id, variant, lock.uri)
                context = expectation.roots.get(key)
                if context is None:
                    _error("conformance.not_member", "Standard root is not configured")
                if key in roots:
                    _error("conformance.not_member", "Standard root repeats")
                nodes = _nodes(standard_report)
                reported = [
                    _uri(node["component_revision"], "revision") for node in nodes
                ]
                if len(set(reported)) != len(reported) or set(reported) != set(
                    revisions
                ):
                    _error(
                        "conformance.not_member",
                        "Standard nodes are not exactly the lock's revisions",
                    )
                if (
                    _uri(standard_report.get("execution_plan_identity"), "plan")
                    != context.plan_identity
                ):
                    _error(
                        "conformance.plan_mismatch",
                        "root plan is not the expected plan",
                    )
                if context.authenticated is None:
                    _error(
                        "conformance.root_unauthenticated",
                        "every Standard root needs its own authenticated receipt",
                    )
                root_candidate, authenticated = _authenticated_root(
                    context.authenticated
                )
                aggregate = _uri(
                    standard_report.get("aggregate_receipt_identity"), "aggregate"
                )
                if (
                    root_candidate.component_lock_identities != (lock,)
                    or root_candidate.receipt.subject_identity != aggregate
                ):
                    _error(
                        "conformance.root_mismatch",
                        "the report root is not the authenticated root receipt",
                    )
                roots[key] = standard_root_binding_from_members(
                    revisions=revisions,
                    aggregate_receipt_identity=_uri(
                        standard_report.get("aggregate_receipt_identity"), "aggregate"
                    ),
                    plan_identity=context.plan_identity,
                    artifact_identities=(
                        _uri(item, "export")
                        for node in nodes
                        for item in node["artifact_export_identities"]
                    ),
                    resolved_sbom_identities=(
                        _uri(node["resolved_sbom_identity"], "sbom") for node in nodes
                    ),
                    project_id=expectation.project_id,
                    project_revision_identity=context.project_revision_identity,
                    component_lock_identity=lock,
                    lifecycle_policy_identity=context.lifecycle_policy_identity,
                    receipt_policy_identity=context.receipt_policy_identity,
                    lifecycle_request_identity=context.lifecycle_request_identity,
                    lifecycle_command_identity=context.lifecycle_command_identity,
                    runner_identity=context.runner_identity,
                )
                if roots[key] != authenticated:
                    _error(
                        "conformance.root_mismatch",
                        "report exports, SBOMs or context differ from the "
                        "authenticated root binding",
                    )
                try:
                    require_tested_pin_binding(
                        root_candidate.receipt,
                        authenticated,
                        subject_correspondence=(authenticated.subject_correspondence),
                        aggregate_receipt_identity=aggregate,
                    )
                except ValueError as exc:
                    raise StandardTestedPinBindingError(
                        "conformance.root_mismatch", str(exc)
                    ) from exc
    if set(roots) != set(expectation.roots):
        _error(
            "conformance.not_member",
            "Standard roots are not exactly the configured roots",
        )
    return roots


def conformance_membership(
    report: Mapping[str, object],
    expectation: ConformanceExpectation,
    root_bindings: Mapping[tuple[str, str, str], TestedPinBinding],
) -> tuple[
    tuple[TestedPinBindingParticipant, ...],
    tuple[ContentIdentity, ...],
    tuple[ContentIdentity, ...],
]:
    """Participants, artifacts and SBOMs over every configured member.

    Each sample's executed variants must be exactly its configured variants and its
    executions must cover exactly its locks; Standard members come only from the
    recomputed root bindings, native members from their own configured lock.
    """

    participants: dict[ContentIdentity, ContentIdentity] = {}
    artifacts: list[ContentIdentity] = []
    sboms: list[ContentIdentity] = []
    seen: set[str] = set()

    def add(pin: ContentIdentity, lock: ContentIdentity) -> None:
        if participants.setdefault(pin, lock) != lock:
            _error("conformance.participant_conflict", "pin conflict")

    for sample in _samples(report):
        sample_id = str(sample.get("sample_id"))
        authority = expectation.samples.get(sample_id)
        if authority is None:
            _error("conformance.not_member", "a reported sample is not in scope")
        seen.add(sample_id)
        variants: list[str] = []
        locks: set[ContentIdentity] = set()
        for execution in sample["executions"]:
            standard = standard_execution_reports(execution)
            if standard:
                execution_variants = {str(item.get("variant_id")) for item in standard}
                if len(execution_variants) != 1:
                    _error("conformance.not_member", "one execution, one variant")
                variants.extend(execution_variants)
                for standard_report in standard:
                    lock = _uri(standard_report["component_lock_identity"], "lock")
                    locks.add(lock)
                    binding = root_bindings[
                        (sample_id, str(standard_report.get("variant_id")), lock.uri)
                    ]
                    for participant in binding.participants:
                        add(participant.pin_identity, participant.lock_identity)
                    artifacts.extend(binding.artifact_identities)
                    sboms.extend(binding.resolved_sbom_identities)
                continue
            variant = str(execution.get("execution_variant"))
            variants.append(variant)
            lock = _uri(execution.get("component_lock_identity"), "lock")
            if authority.revisions(lock) is None:
                _error("conformance.not_member", "native run uses another lock")
            locks.add(lock)
            add(
                pin_closure_identity(
                    kind=PinKind.COMPONENT,
                    coordinate=f"{sample_id}/{variant}",
                    own_identity=_uri(execution.get("recipe_identity"), "recipe"),
                    dependencies=(lock,),
                ),
                lock,
            )
            artifacts.append(_uri(execution.get("build_artifact_identity"), "artifact"))
        if len(set(variants)) != len(variants) or set(variants) != set(
            authority.variants
        ):
            _error(
                "conformance.not_member",
                "executed variants are not exactly the configured variants",
            )
        if locks != {lock for lock, _ in authority.locks}:
            _error(
                "conformance.not_member",
                "a sample's executions do not cover exactly its locks",
            )
    if seen != set(expectation.samples):
        _error(
            "conformance.not_member",
            "reported samples are not exactly the independently configured scope",
        )
    return (
        tuple(
            sorted(
                (
                    TestedPinBindingParticipant(pin, lock)
                    for pin, lock in participants.items()
                ),
                key=lambda item: item.pin_identity.uri,
            )
        ),
        _sorted_unique(artifacts),
        _sorted_unique(sboms),
    )


def sample_conformance_binding(
    receipt: ProjectTestReceipt,
    report: Mapping[str, object],
    expectation: ConformanceExpectation,
) -> tuple[TestedPinBinding, dict[tuple[str, str, str], TestedPinBinding]]:
    """The conformance binding and every root binding, from independent owners."""

    roots = expected_root_bindings(report, expectation)
    participants, artifacts, sboms = conformance_membership(report, expectation, roots)
    pins = tuple(item.pin_identity for item in participants)
    own = canonical_identity(
        {"schema": SAMPLE_CONFORMANCE_PIN_SCHEMA, "participants": [p.uri for p in pins]}
    )
    binding = TestedPinBinding(
        consumer_contract_identity=SAMPLE_CONFORMANCE_CONSUMER,
        subject_correspondence=TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE,
        tested_subject_identity=sample_test_subject_identity(
            report, expectation.project_revision_identity
        ),
        pin_identity=pin_closure_identity(
            kind=PinKind.COMPOSITION,
            coordinate=SAMPLE_CONFORMANCE_COORDINATE,
            own_identity=own,
            dependencies=pins,
        ),
        pin_kind=PinKind.COMPOSITION.value,
        pin_coordinate=SAMPLE_CONFORMANCE_COORDINATE,
        plan_identity=expectation.plan_identity,
        project_id=expectation.project_id,
        project_revision_identity=expectation.project_revision_identity,
        participants=participants,
        lifecycle_policy_identity=expectation.lifecycle_policy_identity,
        receipt_policy_identity=expectation.receipt_policy.identity,
        runner_identity=expectation.receipt_policy.runner_identity,
        lifecycle_request_identity=expectation.lifecycle_request_identity,
        lifecycle_command_identity=expectation.lifecycle_command_identity,
        artifact_identities=artifacts,
        resolved_sbom_identities=sboms,
        native_step_coverage=TESTED_PIN_BINDING_COVERAGE_UNKNOWN,
    )
    return binding, roots


def require_sample_conformance_binding(
    receipt: ProjectTestReceipt,
    binding: TestedPinBinding,
    report_bytes: bytes,
    root_bindings: Mapping[tuple[str, str, str], TestedPinBinding],
    expectation: ConformanceExpectation,
) -> TestedPinBinding:
    """Admit the conformance receipt only if every binding is the exact recomputation.

    ``receipt``, ``binding``, ``report_bytes`` and ``root_bindings`` come from the
    authenticated graph; every expected value comes from ``expectation``.
    """

    try:
        report = json.loads(report_bytes)
    except (ValueError, UnicodeError) as exc:
        raise StandardTestedPinBindingError(
            "conformance.report_invalid", "report is not JSON"
        ) from exc
    if not isinstance(report, dict) or report_bytes != canonical_json_bytes(report):
        _error("conformance.report_invalid", "report bytes are not canonical")
    if authoritative_report_identity(report) != receipt.result_identity:
        _error("conformance.report_mismatch", "report is not the receipt's result")
    if receipt.project_id != expectation.project_id:
        _error("conformance.project_mismatch", "receipt names another project")
    if receipt.project_revision_identity != expectation.project_revision_identity:
        _error("conformance.revision_mismatch", "receipt binds another revision")
    policy = expectation.receipt_policy
    total = report.get("test_count")
    if (
        receipt.outcome != "passed"
        or receipt.suite.kind != "test-suite"
        or receipt.suite.identifier != policy.suite_id
        or receipt.suite.version != policy.suite_version
        or receipt.suite.content_identity != sample_test_suite_identity(report)
    ):
        _error(
            "conformance.suite_mismatch",
            "receipt suite is not the policy suite recomputed from the report",
        )
    if (
        type(total) is not int
        or total < max(1, policy.minimum_test_count)
        or (
            receipt.summary.total,
            receipt.summary.passed,
            receipt.summary.failed,
            receipt.summary.skipped,
        )
        != (total, total, 0, 0)
    ):
        _error(
            "conformance.count_mismatch",
            "receipt summary is not the report's complete passing count",
        )
    expected, roots = sample_conformance_binding(receipt, report, expectation)
    if dict(root_bindings) != roots:
        _error(
            "conformance.root_mismatch",
            "a Standard root binding is not the Standard owner's recomputation",
        )
    named = {item.kind: item.identity for item in receipt.evidence}.get(
        PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND
    )
    if named != expected.identity or binding != expected:
        _error(
            "conformance.binding_mismatch",
            "binding is not the conformance binding recomputed from independent owners",
        )
    try:
        require_tested_pin_binding(
            receipt,
            binding,
            subject_correspondence=TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE,
            aggregate_receipt_identity=expected.tested_subject_identity,
        )
    except ValueError as exc:
        raise StandardTestedPinBindingError(
            "conformance.binding_mismatch", str(exc)
        ) from exc
    return expected


def require_signed_sample_conformance(
    prepared, expectation: ConformanceExpectation
) -> TestedPinBinding:
    """Admit the signed conformance receipt from the issued verification result.

    The candidate and the conformance handoff (binding, report, Standard root
    bindings) are read only from the checked graph the original owner issued.
    """

    from literate_ai.contracts.testing import ProjectTestReceiptFinalizedCandidate

    from .standard_tested_pin_admission import _objects
    from .tested_pin_binding_handoff import (
        SAMPLE_CONFORMANCE_HANDOFF_SCHEMA,
        SampleConformanceHandoff,
    )

    objects = _objects(prepared)
    receipt_bytes = objects.get(prepared.current.receipt.identity)
    if receipt_bytes is None:
        _error("conformance.unverified", "signed receipt bytes are absent")
    candidate = ProjectTestReceiptFinalizedCandidate.from_dict(
        json.loads(receipt_bytes)
    )
    handoffs = [
        content
        for content in objects.values()
        if SAMPLE_CONFORMANCE_HANDOFF_SCHEMA.encode() in content
        and content.startswith(b"{")
    ]
    matching = []
    for content in handoffs:
        try:
            matching.append(SampleConformanceHandoff.from_bytes(content, candidate))
        except ValueError:
            continue
    if len(matching) != 1:
        _error(
            "conformance.handoff_missing",
            "the signed graph carries no unique conformance handoff for its receipt",
        )
    handoff = matching[0]
    return require_sample_conformance_binding(
        candidate.receipt,
        handoff.binding,
        handoff.report,
        handoff.root_bindings,
        expectation,
    )


__all__ = [
    "CONFORMANCE_REPORT_SCHEMA",
    "SAMPLE_CONFORMANCE_CONSUMER",
    "ConformanceExpectation",
    "SampleLockAuthority",
    "StandardRootExpectation",
    "authoritative_report_identity",
    "conformance_membership",
    "expected_root_bindings",
    "require_sample_conformance_binding",
    "require_signed_sample_conformance",
    "sample_conformance_binding",
    "sample_test_subject_identity",
    "sample_test_subject_members",
    "sample_test_suite_identity",
    "sample_test_suite_members",
    "standard_execution_reports",
]
