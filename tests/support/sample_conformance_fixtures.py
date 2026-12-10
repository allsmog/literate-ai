"""Driver-shape conformance report fixtures (not a real driver run).

Field shapes follow ``project_standard_sample_execution_report`` nodes and native
executions exactly; a real service-stack capture failed in this environment and
is recorded in track-g.
"""

from __future__ import annotations

from literate_ai.application.sample_conformance_binding import (
    CONFORMANCE_REPORT_SCHEMA,
    DURABLE_SPLIT_SERVICE_EXECUTION_REPORT_SCHEMA,
    STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA,
    ConformanceExpectation,
    SampleLockAuthority,
    StandardRootExpectation,
)
from literate_ai.contracts import (
    ProjectTestReceiptPolicy,
    canonical_identity,
)

REVISION = canonical_identity("g56-project-revision")
RUNNER = canonical_identity("g56-conformance-runner")
POLICY = ProjectTestReceiptPolicy(
    "sample-host-e2e", "1.4.0", RUNNER, ("test-runner",), 1
)
LIFECYCLE_POLICY = canonical_identity("g56-lifecycle-policy")


def _id(*parts):
    return canonical_identity(("g56", *parts))


def _node(sample, revision):
    return {
        "component_revision": revision.uri,
        "recipe_identity": _id(sample, revision.uri, "recipe").uri,
        "source_tree_identity": _id(sample, revision.uri, "tree").uri,
        "build_evidence_identity": _id(sample, revision.uri, "build").uri,
        "resolved_sbom_identity": _id(sample, revision.uri, "sbom").uri,
        "artifact_export_identities": [_id(sample, revision.uri, "export").uri],
        "generated_test_evidence_identity": _id(sample, revision.uri, "tests").uri,
        "acceptance_evidence_identity": _id(sample, revision.uri, "accept").uri,
    }


def _root_plan(sample, lock):
    return _id(sample, lock.uri, "execution-plan")


def _standard(sample, lock, revisions, variant="python-bazel"):
    return {
        "schema": STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA,
        "sample_id": sample,
        "variant_id": variant,
        "passed": True,
        "component_lock_identity": lock.uri,
        "execution_plan_identity": _root_plan(sample, lock).uri,
        "aggregate_receipt_identity": _id(sample, lock.uri, "aggregate").uri,
        "nodes": [_node(sample, revision) for revision in revisions],
    }


# A dependency Component revision shared by two samples' locks.
SHARED = _id("money-calculation")
LOCKS = {
    "service-stack": (
        (_id("lock", "service-stack"), (_id("service"), _id("invoice"), SHARED)),
    ),
    "billing": ((_id("lock", "billing"), (_id("billing"), SHARED)),),
    "native-cli": ((_id("lock", "native-cli"), (_id("native"),)),),
    "durable": (
        (_id("lock", "frontend"), (_id("frontend"),)),
        (_id("lock", "collector"), (_id("collector"), SHARED)),
    ),
}


VARIANTS = {
    "service-stack": ("python-bazel",),
    "billing": ("python-bazel",),
    "native-cli": ("c-make",),
    "durable": ("python-bazel",),
}
PLAN = _id("conformance-plan")
REQUEST = _id("request")
COMMAND = _id("command")


def expectation(
    locks=None,
    variants=None,
    roots=None,
    authenticated=None,
    root_context=None,
    **changes,
):
    locks = locks or LOCKS
    variants = variants or VARIANTS
    samples = {
        sample: SampleLockAuthority(sample, variants[sample], value)
        for sample, value in locks.items()
    }
    root_map = roots
    if root_map is None:
        root_map = {}
        for sample, value in LOCKS.items():
            if sample == "native-cli":
                continue
            for lock, _ in value:
                key = (sample, "python-bazel", lock.uri)
                root_map[key] = (root_context or root_expectation)(
                    sample, lock, (authenticated or {}).get(key)
                )
    value = dict(
        project_id="literate-ai",
        project_revision_identity=REVISION,
        plan_identity=PLAN,
        lifecycle_request_identity=REQUEST,
        lifecycle_command_identity=COMMAND,
        receipt_policy=POLICY,
        lifecycle_policy_identity=LIFECYCLE_POLICY,
        samples=samples,
        roots=root_map,
    )
    value.update(changes)
    return ConformanceExpectation(**value)


def root_expectation(sample, lock, authenticated=None):
    return StandardRootExpectation(
        plan_identity=_root_plan(sample, lock),
        project_revision_identity=_id(sample, lock.uri, "revision"),
        lifecycle_request_identity=_id(sample, "root-request"),
        lifecycle_command_identity=_id(sample, "root-command"),
        runner_identity=_id("standard-runner"),
        lifecycle_policy_identity=LIFECYCLE_POLICY,
        receipt_policy_identity=_id("standard-receipt-policy"),
        authenticated=authenticated,
    )


def report():
    stack_lock, stack_revisions = LOCKS["service-stack"][0]
    billing_lock, billing_revisions = LOCKS["billing"][0]
    native_lock = LOCKS["native-cli"][0][0]
    (front_lock, front_revisions), (collect_lock, collect_revisions) = LOCKS["durable"]
    return {
        "schema": CONFORMANCE_REPORT_SCHEMA,
        "passed": True,
        "test_count": 12,
        "operational_metrics": {"wall_seconds": 1},
        "samples": [
            {
                "sample_id": "service-stack",
                "passed": True,
                "executions": [_standard("service-stack", stack_lock, stack_revisions)],
            },
            {
                "sample_id": "billing",
                "passed": True,
                "executions": [_standard("billing", billing_lock, billing_revisions)],
            },
            {
                "sample_id": "native-cli",
                "passed": True,
                "executions": [
                    {
                        "passed": True,
                        "execution_variant": "c-make",
                        "component_lock_identity": native_lock.uri,
                        "recipe_identity": _id("native", "recipe").uri,
                        "accepted_tree_identity": _id("native", "tree").uri,
                        "build_artifact_identity": _id("native", "artifact").uri,
                        "generation_input_closure": {"identity": _id("gen").uri},
                        "generated_test_suite_identity": _id("native-suite").uri,
                        "acceptance_contract_identity": _id("native-accept").uri,
                        "acceptance_oracle_identity": _id("native-oracle").uri,
                        "post_build_runtime_probe_case_id": "probe-1",
                        "verifier_input_closure": {"identity": _id("ver").uri},
                    }
                ],
            },
            {
                "sample_id": "durable",
                "passed": True,
                "executions": [
                    {
                        "schema": DURABLE_SPLIT_SERVICE_EXECUTION_REPORT_SCHEMA,
                        "proof_status": "passed",
                        "component_lock_identities": [
                            front_lock.uri,
                            collect_lock.uri,
                        ],
                        "frontend_root": _standard(
                            "durable", front_lock, front_revisions
                        ),
                        "collector_root": _standard(
                            "durable", collect_lock, collect_revisions
                        ),
                    }
                ],
            },
        ],
    }
