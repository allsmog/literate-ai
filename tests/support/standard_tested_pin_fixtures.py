"""Real accepted Standard lifecycle, package plan and receipt inputs for G tests.

The lifecycle is executed by the real Standard service over the diamond lock used by
the package/release contract tests; nothing here signs with a real key.
"""

from __future__ import annotations

import functools
import hashlib
from types import SimpleNamespace

from literate_ai.application.artifact_graph import (
    create_artifact_build_graph,
    create_package_plan,
    realize_manifest,
)
from literate_ai.contracts import (
    ProjectTestEvidence,
    ProjectTestReceipt,
    ProjectTestReceiptFinalizedCandidate,
    ProjectTestReceiptPolicy,
    ProjectTestReceiptProvisional,
    ProjectTestSummary,
    TestedPinBinding,
    TestedPinBindingParticipant,
    VersionedContentRef,
    canonical_identity,
    canonical_json_bytes,
    rebuild_project_authority_identity,
)
from literate_ai.contracts.executable_components.packages import (
    PackagedFile,
    PackageEntrypoint,
    PackageKind,
    PackageResult,
)
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.standard_lifecycle_policy import (
    load_current_standard_lifecycle_policy,
)
from tests.support.fixtures_test_application_generation import execution_plan
from tests.support.fixtures_test_component_execution_planning import _diamond_lock
from tests.support.fixtures_test_component_generation_scheduling import (
    _decision,
    _names,
    _prepared_execution,
)
from tests.support.fixtures_test_standard_project_lifecycle import (
    ContractEvidenceLifecyclePorts,
    _prepared_nodes,
    _service,
)

POLICY = load_current_standard_lifecycle_policy()
RUNNER = canonical_identity("g-standard-runner")
RECEIPT_POLICY = ProjectTestReceiptPolicy(
    POLICY.policy_id,
    POLICY.policy_version,
    RUNNER,
    tuple(sorted(POLICY.required_evidence_kinds)),
    1,
)
VALIDATED = canonical_identity("g-validated-project-authority")
REQUEST = canonical_identity("g-lifecycle-request")
INVOCATION = canonical_identity("g-lifecycle-invocation")
PROJECT_ID = "g-fixture"


@functools.cache
def accepted():
    """Execute the real Standard lifecycle once and derive its package inputs."""

    lock = _diamond_lock()
    execution, requests = _prepared_execution(lock)
    names = _names(lock)
    ports = ContractEvidenceLifecyclePorts(execution, names)
    ports.generation_execution_plan = execution_plan(SimpleNamespace(lock=lock))
    lifecycle = _service(ports).execute(
        execution,
        component_lock=lock,
        invalidation=_decision(execution, names, "money", tuple(names.values())),
        prepared_nodes=_prepared_nodes(execution, requests),
        max_parallelism=2,
    )
    if not lifecycle.successful:
        raise AssertionError("fixture lifecycle must be accepted")
    nodes = {item.component_revision.uri: item for item in lifecycle.node_results}
    manifests = tuple(
        sorted(
            (
                realize_manifest(
                    ports.plans[revision].manifest, nodes[revision].exports
                )
                for revision in ports.plans
            ),
            key=lambda item: item.component_revision.uri,
        )
    )
    root_export = next(
        export
        for manifest in manifests
        for export in manifest.exports
        if manifest.component_revision == execution.root_revision
    )
    graph = create_artifact_build_graph(
        build_system_driver_identity=manifests[0].build_system_driver_identity,
        manifests=manifests,
        link_roots=(root_export.identity,),
    )
    linked = next(
        item
        for item in graph.link_plans
        if item.root_artifact_identity == root_export.identity
    )
    exports = {
        export.identity.uri: export
        for manifest in graph.manifests
        for export in manifest.exports
    }
    destinations = {
        identity.uri: (
            "bin/app"
            if identity == root_export.identity
            else f"lib/{exports[identity.uri].export_id}.bin"
        )
        for identity in linked.ordered_artifact_identities
    }
    package_plan = create_package_plan(
        graph,
        root_component_revision=execution.root_revision,
        component_lock_identity=execution.component_lock_identity,
        target_identity=root_export.target_identity,
        root_artifact_identity=root_export.identity,
        package_kind=PackageKind.RUNTIME_BUNDLE,
        packager_identity=canonical_identity("g-standard-packager"),
        destinations=destinations,
        entrypoints=(
            PackageEntrypoint("app", "application", "bin/app", root_export.identity),
        ),
    )
    files = tuple(
        PackagedFile(
            item.path,
            item.role,
            item.kind,
            item.source_identity,
            item.target_identity,
            item.blob,
            item.path == "bin/app",
        )
        for item in package_plan.inputs
    )
    package_result = PackageResult(
        package_plan_identity=package_plan.identity,
        root_component_revision=package_plan.root_component_revision,
        component_lock_identity=package_plan.component_lock_identity,
        target_identity=package_plan.target_identity,
        artifact_graph_identity=package_plan.artifact_graph_identity,
        package_kind=package_plan.package_kind,
        packager_identity=package_plan.packager_identity,
        files=files,
        artifacts=files,
        entrypoints=package_plan.entrypoints,
        runtime_requirements=package_plan.runtime_requirements,
    )
    return SimpleNamespace(
        lock=lock,
        execution=execution,
        names=names,
        lifecycle=lifecycle,
        graph=graph,
        package_plan=package_plan,
        package_result=package_result,
        revision=rebuild_project_authority_identity(VALIDATED, (lock.identity,)),
    )


def receipt_arguments(fixture, **overrides):
    arguments = dict(
        project_id=PROJECT_ID,
        project_revision_identity=fixture.revision,
        lifecycle_policy=POLICY,
        receipt_policy=RECEIPT_POLICY,
        lifecycle_request_identity=REQUEST,
        lifecycle_invocation_identity=INVOCATION,
        runner_identity=RUNNER,
    )
    arguments.update(overrides)
    return arguments


def finalize(receipt, lock_identity):
    evidence = {item.kind: item.identity for item in receipt.evidence}
    return ProjectTestReceiptFinalizedCandidate.finalize(
        ProjectTestReceiptProvisional(
            evidence["lifecycle-request"],
            evidence["lifecycle-command"],
            canonical_identity(("g-cache-control", lock_identity.uri)),
            (lock_identity,),
            receipt.identity,
            receipt,
        ),
        source_cache_decision_identity=evidence["source-cache-decision"],
        source_cache_lifecycle_identity=evidence["source-cache-lifecycle"],
    )


def synthetic_root(label, *, base=VALIDATED, bound=True, binding_override=None):
    """A root candidate and its binding without executing a lifecycle."""

    lock = canonical_identity(("g-lock", label))
    evidence = {
        kind: canonical_identity((label, kind))
        for kind in POLICY.required_evidence_kinds
    }
    evidence["test-runner"] = RUNNER
    revision = rebuild_project_authority_identity(base, (lock,))
    subject = canonical_identity((label, "subject"))
    member = canonical_identity((label, "member"))
    from literate_ai.application.standard_tested_pin_binding import (
        STANDARD_TESTED_PIN_BINDING_CONSUMER,
        standard_participant_pin_identity,
    )

    participant = TestedPinBindingParticipant(
        standard_participant_pin_identity(member, lock), lock
    )
    binding = TestedPinBinding(
        consumer_contract_identity=STANDARD_TESTED_PIN_BINDING_CONSUMER,
        subject_correspondence="standard-aggregate-receipt",
        tested_subject_identity=subject,
        pin_identity=canonical_identity((label, "pin")),
        pin_kind="component",
        pin_coordinate=lock.uri,
        plan_identity=evidence["lifecycle-plan"],
        project_id=PROJECT_ID,
        project_revision_identity=revision,
        participants=(participant,),
        lifecycle_policy_identity=POLICY.identity,
        receipt_policy_identity=RECEIPT_POLICY.identity,
        runner_identity=RUNNER,
        lifecycle_request_identity=evidence["lifecycle-request"],
        lifecycle_command_identity=evidence["lifecycle-command"],
        artifact_identities=(canonical_identity((label, "artifact")),),
        resolved_sbom_identities=(canonical_identity((label, "sbom")),),
        native_step_coverage="unknown",
    )
    if binding_override is not None:
        binding = binding_override(binding)
    if bound:
        evidence["tested-pin-binding"] = binding.identity
    receipt = ProjectTestReceipt(
        project_id=PROJECT_ID,
        project_revision_identity=revision,
        subject_identity=subject,
        suite=VersionedContentRef(
            "test-suite", POLICY.policy_id, POLICY.policy_version, POLICY.identity
        ),
        outcome="passed",
        summary=ProjectTestSummary(3, 3, 0, 0),
        result_identity=canonical_identity((label, "result")),
        evidence=tuple(ProjectTestEvidence(k, v) for k, v in sorted(evidence.items())),
    )
    return finalize(receipt, lock), binding, lock


__all__ = [
    "INVOCATION",
    "POLICY",
    "PROJECT_ID",
    "RECEIPT_POLICY",
    "REQUEST",
    "RUNNER",
    "VALIDATED",
    "accepted",
    "finalize",
    "receipt_arguments",
    "synthetic_root",
]


# --- signed receipt-root chain with a private test key (never a real key) ---

REPOSITORY = "https://github.com/example/standard-project"
REVISION = "a" * 40
STORE_ID = "receipt-evidence"
CELLS = ("linux", "macos", "windows")
STARTED, FINISHED, NOW = 1_000, 2_000, 2_100


def private_signer(seed=0):
    from literate_ai.security.evidence import Ed25519EvidenceSigner

    return Ed25519EvidenceSigner(bytes((seed + index) % 256 for index in range(32)))


HEAD = REVISION
RUN_ID, RUN_ATTEMPT = "4242", "1"
REQUIRED_JOB_STEPS = (
    (
        "linux",
        (
            ("conformance-3.11-0", ("python-check", "validate")),
            ("conformance-3.11-1", ("python-check",)),
        ),
    ),
    ("macos", (("macos-qualification-3.11-1", ("python-check", "python-check-1")),)),
    ("windows", (("windows-tests-3.12-1", ("python-check",)),)),
)


HEAD_AUTHORITY = canonical_identity("g-head-unittest-authority")


def step_pattern(job, step):
    return "test_" + f"{job}_{step}".replace("-", "_").replace(".", "_") + ".py"


def required_jobs(shape=REQUIRED_JOB_STEPS, authority=None):
    """Reviewed per-job step requirements, as G5 derives them from the CI profile."""

    from literate_ai.application.receipt_evidence_matrix import (
        ReceiptEvidenceJobRequirement,
        ReceiptEvidenceStepRequirement,
    )

    return tuple(
        (
            cell,
            tuple(
                ReceiptEvidenceJobRequirement(
                    name=job,
                    target=f"{cell}/{job}",
                    steps=tuple(
                        ReceiptEvidenceStepRequirement(
                            step,
                            "make python-check PYTHON_TEST_RELEASE_EVIDENCE=1 "
                            f"PYTHON_TEST_PATTERN={step_pattern(job, step)}",
                            "python-unittest",
                            "tests",
                            step_pattern(job, step),
                            authority or HEAD_AUTHORITY,
                        )
                        for step in steps
                    ),
                )
                for job, steps in jobs
            ),
        )
        for cell, jobs in shape
    )


REQUIRED_JOBS = required_jobs()


def unittest_report(
    passed=3,
    *,
    skipped=0,
    failed=0,
    known=0,
    suite="python-unittest",
    pin=None,
    fresh=True,
):
    """A real KnownTestFailureReport document as run_checkpointed_unittests writes."""

    from literate_ai.contracts.known_test_failures import (
        KnownTestFailureOutcome,
        KnownTestFailureReport,
        KnownTestFailureSummary,
        TestOutcomeStatus,
    )

    outcomes = []
    for status, count in (
        (TestOutcomeStatus.PASSED, passed),
        (TestOutcomeStatus.SKIPPED, skipped),
        (TestOutcomeStatus.FAILED, failed),
        (TestOutcomeStatus.KNOWN_FAILURE, known),
    ):
        outcomes.extend(
            KnownTestFailureOutcome(
                f"tests.g.case_{status.value}_{index}",
                status,
                canonical_identity(("failure", index))
                if status in (TestOutcomeStatus.KNOWN_FAILURE, TestOutcomeStatus.FAILED)
                else None,
                canonical_identity(("annotation", index))
                if status is TestOutcomeStatus.KNOWN_FAILURE
                else None,
            )
            for index in range(count)
        )
    total = passed + skipped + failed + known
    report = KnownTestFailureReport(
        suite,
        pin or canonical_identity("g-report-pin"),
        None,
        fresh and not known,
        KnownTestFailureSummary(total, passed + failed, passed, failed, known, skipped),
        tuple(outcomes),
    )
    return canonical_json_bytes(report.to_dict())


def evidence_manifest(*, head=HEAD, attempt=RUN_ATTEMPT, required=REQUIRED_JOBS):
    from literate_ai.application.receipt_evidence_matrix import (
        ReceiptEvidenceManifest,
    )

    return ReceiptEvidenceManifest(
        REPOSITORY,
        RUN_ID,
        attempt,
        head,
        "example/standard-project/.github/workflows/ci.yml@refs/heads/main",
        "b" * 40,
        required,
        STARTED,
        FINISHED,
    )


def report_keys(passed=3, skipped=0, failed=0, known=0):
    return [
        f"tests.g.case_{status}_{index}"
        for status, count in (
            ("passed", passed),
            ("skipped", skipped),
            ("failed", failed),
            ("known-failure", known),
        )
        for index in range(count)
    ]


_SOURCES = None


def fixture_source_root():
    """A head checkout stand-in holding every fixture step's test source."""

    global _SOURCES
    if _SOURCES is None:
        import atexit
        import tempfile

        _SOURCES = tempfile.TemporaryDirectory()
        atexit.register(_SOURCES.cleanup)
    from pathlib import Path

    return Path(_SOURCES.name)


def fixture_source(job, step):
    label = f"tests/g/{job}/{step.pattern}"
    path = fixture_source_root().joinpath(*label.split("/"))
    content = f"# fixture source for {job} {step.step}\n".encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return label, hashlib.sha256(content).hexdigest()


def step_selection(step, keys, *, job="job", authority=None, complete=True):
    """A pre-execution selection document in the runner's exact shape."""

    from literate_ai.test_checkpointing import (
        UNITTEST_SELECTION_SCHEMA,
        unittest_selection_pin,
    )

    authority = authority or step.authority_identity
    label, digest = fixture_source(job, step)
    members = [{"test_key": key, "source": label, "sha256": digest} for key in keys]
    return canonical_json_bytes(
        {
            "schema": UNITTEST_SELECTION_SCHEMA,
            "start_directory": step.start_directory,
            "pattern": step.pattern,
            "keys": list(keys),
            "authority": authority.uri,
            "members": members,
            "complete": complete,
            "pin": unittest_selection_pin(authority, members, complete).uri,
        }
    )


def selection_pin(selection):
    import json

    return ContentIdentity.parse_uri(json.loads(selection)["pin"])


def step_report(
    requirement, step_name, *, fresh=True, suite="python-unittest", **counts
):
    """A report whose pin is its step's selection pin, with ``counts`` cases."""

    step = next(item for item in requirement.steps if item.step == step_name)
    selection = step_selection(step, report_keys(**counts), job=requirement.name)
    return unittest_report(
        **counts, pin=selection_pin(selection), fresh=fresh, suite=suite
    )


def step_reports(requirement, **overrides):
    """Passing real-shape reports for one job requirement, keyed by step."""

    reports = {
        step.step: step_report(requirement, step.step) for step in requirement.steps
    }
    reports.update(overrides)
    return reports


def _keys_of(report):
    import json

    try:
        return [item["test_key"] for item in json.loads(report)["outcomes"]]
    except (ValueError, KeyError, TypeError):
        return report_keys()


def evidence_job(
    cell, requirement, number, *, manifest=None, reports=None, selections=None, **edits
):
    from literate_ai.application.receipt_evidence_matrix import (
        ReceiptEvidenceJob,
        receipt_evidence_job_archive,
    )

    manifest = manifest or evidence_manifest()
    reports = reports or step_reports(requirement)
    derived = {
        step.step: step_selection(
            step, _keys_of(reports[step.step]), job=requirement.name
        )
        for step in requirement.steps
    }
    derived.update(selections or {})
    archive = edits.pop("archive", None) or receipt_evidence_job_archive(
        manifest, requirement, reports, derived
    )
    job = ReceiptEvidenceJob(
        cell,
        requirement.name,
        str(number),
        manifest.run_id,
        manifest.run_attempt,
        manifest.head_sha,
        "success",
        str(number + 1000),
        f"{requirement.name}-reports",
        "sha256:" + hashlib.sha256(archive).hexdigest(),
        archive,
    )
    from dataclasses import replace

    return replace(job, **edits)


def discovery_archive(members):
    """A discovery job's uploaded archive holding ``selections/<step>.json``."""

    import io
    import zipfile

    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for step, content in sorted(members.items()):
            archive.writestr(
                zipfile.ZipInfo(f"selections/{step}.json", (1980, 1, 1, 0, 0, 0)),
                content,
            )
    return stream.getvalue()


def independent_selections(manifest, jobs, *, offset=5000, fallback=(), targets=None):
    """Selections as a separate discovery job published them (read from jobs).

    One discovery artifact per job, holding every step's selection member. Tests
    that substitute an executing job's archive pass the originals here, so the
    archive never supplies its own expected selection.
    """

    import io
    import zipfile

    from literate_ai.application.receipt_evidence_matrix import (
        ReceiptEvidenceSelection,
    )

    pristine = {item.name: item for item in fallback}
    required = {
        requirement.name: requirement.target
        for _, requirements in manifest.required_jobs
        for requirement in requirements
    }
    result = []
    for job in jobs:
        source = job
        try:
            with zipfile.ZipFile(io.BytesIO(job.archive)) as archive:
                if not any(n.startswith("selections/") for n in archive.namelist()):
                    raise zipfile.BadZipFile
        except zipfile.BadZipFile:
            source = pristine.get(job.name, job)
        try:
            with zipfile.ZipFile(io.BytesIO(source.archive)) as archive:
                members = {
                    name.removeprefix("selections/").removesuffix(
                        ".json"
                    ): archive.read(name)
                    for name in archive.namelist()
                    if name.startswith("selections/")
                }
        except zipfile.BadZipFile:
            continue
        archive_bytes = discovery_archive(members)
        for step, content in sorted(members.items()):
            result.append(
                ReceiptEvidenceSelection(
                    job=job.name,
                    step=step,
                    discovery_job_id=str(int(job.job_id) + offset),
                    discovery_job_name=f"discover/{job.name}",
                    run_id=manifest.run_id,
                    run_attempt=manifest.run_attempt,
                    head_sha=manifest.head_sha,
                    target=(targets or required).get(job.name, ""),
                    artifact_id=str(int(job.artifact_id) + offset),
                    artifact_name=f"discover-{job.name}",
                    artifact_digest="sha256:"
                    + hashlib.sha256(archive_bytes).hexdigest(),
                    member_digest="sha256:" + hashlib.sha256(content).hexdigest(),
                    archive=archive_bytes,
                )
            )
    return tuple(result)


def evidence_jobs(*, required=REQUIRED_JOBS, manifest=None):
    manifest = manifest or evidence_manifest(required=required)
    jobs = []
    number = 100
    for cell, requirements in required:
        for requirement in requirements:
            number += 1
            jobs.append(evidence_job(cell, requirement, number, manifest=manifest))
    return tuple(jobs)


def trust_policy(signer, *, valid_until=10_000, issuer="local:test"):
    from literate_ai.application.receipt_evidence_matrix import (
        receipt_evidence_target,
        receipt_evidence_workflow,
    )
    from literate_ai.security.evidence import (
        EvidenceSignerRule,
        EvidenceTrustPolicy,
    )
    from literate_ai.security.evidence.records import PREDICATE_TYPES

    targets = [receipt_evidence_target("derive", "derive")]
    targets.append(receipt_evidence_target("matrix", "matrix"))
    targets.extend(receipt_evidence_target("cell", name) for name in CELLS)
    return EvidenceTrustPolicy(
        (
            EvidenceSignerRule(
                signer.public_key,
                issuer,
                (REPOSITORY,),
                (receipt_evidence_workflow(REPOSITORY),),
                tuple(sorted(targets, key=lambda item: item.uri)),
                tuple(sorted(PREDICATE_TYPES)),
                (STORE_ID,),
                0,
                valid_until,
            ),
        ),
        1,
        600,
        3_600,
        60,
        600,
        90,
    )


def verification_state(now=NOW, **revoked):
    from literate_ai.security.evidence import EvidenceRevocations
    from literate_ai.security.evidence.graph import EvidenceVerificationState

    return EvidenceVerificationState(
        now,
        EvidenceRevocations(
            revoked.pop("issued_at", 2_050),
            revoked.pop("expires_at", 3_000),
            tuple(revoked.pop("keys", ())),
            tuple(revoked.pop("issuers", ())),
            tuple(revoked.pop("invocations", ())),
        ),
    )


def bound_root(fixture=None):
    """The real lifecycle's bound receipt, finalized candidate and binding."""

    from literate_ai.application.standard_test_receipts import (
        project_standard_project_test_receipt,
        standard_project_test_receipt_binding,
    )

    fixture = fixture or accepted()
    lock = fixture.lock.identity
    receipt = project_standard_project_test_receipt(
        fixture.lifecycle,
        **receipt_arguments(fixture),
        tested_pin_binding_lock=lock,
    )
    binding = standard_project_test_receipt_binding(
        fixture.lifecycle,
        **receipt_arguments(fixture),
        tested_pin_binding_lock=lock,
    )
    return finalize(receipt, lock), binding


def signed_chain(
    candidate,
    binding,
    *,
    signer=None,
    manifest=None,
    jobs=None,
    selections=None,
    source_root=None,
    **kwargs,
):
    from literate_ai.application.receipt_evidence_matrix import (
        prepare_receipt_evidence_matrix,
    )

    manifest = manifest or evidence_manifest()
    jobs = evidence_jobs(manifest=manifest) if jobs is None else jobs
    return prepare_receipt_evidence_matrix(
        candidate,
        project_authority=kwargs.pop("project_authority", VALIDATED),
        receipt_policy=RECEIPT_POLICY,
        manifest=manifest,
        jobs=jobs,
        selections=independent_selections(
            manifest, jobs, fallback=evidence_jobs(manifest=manifest)
        )
        if selections is None
        else selections,
        source_root=source_root or fixture_source_root(),
        signer=signer or private_signer(),
        store_id=STORE_ID,
        retained_until=kwargs.pop("retained_until", 10_000),
        binding=binding,
        **kwargs,
    )
