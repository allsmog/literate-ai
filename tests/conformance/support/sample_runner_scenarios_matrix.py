"""Policy, flavor-matrix, and feature sample handlers plus HANDLERS dispatch."""

from __future__ import annotations

from collections.abc import (
    Callable,
    Mapping,
)
from datetime import timedelta
from pathlib import Path

from literate_ai.adapters.component_lock_planning import (
    ComponentLockPlanningError,
    FilesystemComponentLockPlanner,
)
from literate_ai.composition import (
    CompositionError,
    FlavorResolver,
)
from literate_ai.contracts import (
    Capability,
    ComponentCoordinate,
    ComponentRevision,
    ComponentRevisionRef,
    FlavorAxis,
    FlavorCardinality,
    FlavorCoordinate,
    FlavorDefinition,
    FlavorRevision,
    FlavorSlot,
    TargetConstraint,
    TargetProfile,
    canonical_json_bytes,
)
from literate_ai.publication import (
    FilesystemPublicationTarget,
    ImportPolicy,
    ImportRequest,
    PublicationError,
    PublicationManifest,
    PublicationPolicy,
    PublicationRequest,
    PublicationService,
)
from literate_ai.registry import (
    DescriptorRegistry,
    FlavorDescriptor,
)
from literate_ai.security import (
    AuthorizationError,
    BuildRequest,
    FindingSeverity,
    OriginAttestation,
    SecurityFinding,
    SecurityPolicy,
    SecurityProfile,
)
from literate_ai.storage import (
    AppendOnlyEventStore,
    FileSystemCAS,
    StorageSafetyError,
)
from literate_ai.workspace import WorkspaceTreeStore
from tests.conformance.support.runtime_oracles import (
    _backend_base_result,
    _framework_readiness_result,
    _frontend_base_result,
    _linux_cgroup_budget_result,
    _loan_risk_gate_result,
    _macos_launch_agent_result,
    _playback_controller_result,
    _python_service_example_result,
    _react_dashboard_example_result,
    _regenerative_roundtrip_result,
    _webmcp_page_result,
    _windows_path_auditor_result,
)
from tests.conformance.support.sample_runner_diagnostics import (
    FIXED_TIME,
    SampleFailure,
    _definition,
    _facade_attr,
    _identity,
    _reference,
    _specification,
)
from tests.conformance.support.sample_runner_scenarios_core import (
    _containerized_log_tally,
    _critical_path_scheduler,
    _cuda_foundation,
    _dependency_planner,
    _fixed_application_case,
    _full_stack_rust_js,
    _generated_library,
    _hello,
    _javascript_ledger_workbench,
    _model_routing,
    _multi_repository,
    _service_stack,
)


def _publication(
    _root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    source_cas = FileSystemCAS(scratch / "source-cache")
    source = source_cas.put_bytes(b"portable source\n", media_type="text/plain")
    provenance = source_cas.put_bytes(
        b'{"generator":"fixture"}\n', media_type="application/json"
    )
    component_ref = ComponentRevisionRef(
        ComponentCoordinate("samples", "publication-sample"),
        "1.0.0",
        _identity("publication-sample-revision"),
    )
    target = FilesystemPublicationTarget("offline-publication", scratch / "published")
    publication_policy = PublicationPolicy(
        _identity("publication-sample-policy").uri,
        (target.target_id,),
    )
    classification_digest = _identity("publication-sample-classification").uri
    component_lock_identity = _identity("publication-sample-component-lock")
    publication_request = PublicationRequest.create(
        component_ref=component_ref,
        component_lock_identity=component_lock_identity,
        effective_revision_digest=component_ref.revision_identity.uri,
        source_bundle=source,
        roots={"source": source, "provenance": provenance},
        blobs=(source, provenance),
        provenance=(provenance,),
        security_classification_digest=classification_digest,
        security_profile=SecurityProfile.CONSTRAINED,
        target_id=target.target_id,
        target_identity_digest=target.identity,
        policy_digest=publication_policy.policy_digest,
        actor="sample-publication-publisher",
    )
    publication_authorization = publication_policy.authorize(
        publication_request,
        reason="publish the exact sample source and provenance",
        issued_at=FIXED_TIME,
        expires_at=FIXED_TIME + timedelta(minutes=5),
    )
    manifest = PublicationManifest.create(
        request=publication_request,
        authorization=publication_authorization,
        created_at=FIXED_TIME,
    )
    publisher = PublicationService(
        source_cas,
        AppendOnlyEventStore(scratch / "publish-events"),
        publication_policy,
        clock=lambda: FIXED_TIME + timedelta(seconds=1),
    )
    published = publisher.publish(manifest, target)
    repeated = publisher.publish(manifest, target)
    destination = FileSystemCAS(scratch / "destination-cache")
    import_policy = ImportPolicy(
        _identity("publication-sample-import-policy").uri,
        (target.target_id,),
        (classification_digest,),
        (publication_policy.policy_digest,),
    )
    importer = PublicationService(
        destination,
        AppendOnlyEventStore(scratch / "import-events"),
        import_policy=import_policy,
        clock=lambda: FIXED_TIME + timedelta(seconds=1),
    )
    import_request = ImportRequest.create(
        manifest=manifest,
        publication_manifest=published.publication_manifest,
        destination_identity_digest=importer.import_destination_identity,
        policy_digest=import_policy.policy_digest,
        actor="sample-publication-importer",
    )
    import_authorization = import_policy.authorize(
        import_request,
        reason="import the exact trusted sample publication",
        issued_at=FIXED_TIME,
        expires_at=FIXED_TIME + timedelta(minutes=5),
    )
    imported = importer.import_release(
        published.publication_manifest,
        target,
        expected_component=component_ref,
        import_authorization=import_authorization,
    )
    if published != repeated or imported.direction != "import":
        raise SampleFailure("publication was not idempotent and importable")
    if destination.get_bytes(source) != b"portable source\n":
        raise SampleFailure("import changed source bytes")
    overlap_rejected = False
    overlapping = FilesystemPublicationTarget(
        "overlapping-publication", source_cas.root / "published"
    )
    overlap_policy = PublicationPolicy(
        _identity("overlapping-publication-policy").uri,
        (overlapping.target_id,),
    )
    overlap_request = PublicationRequest.create(
        component_ref=component_ref,
        component_lock_identity=component_lock_identity,
        effective_revision_digest=component_ref.revision_identity.uri,
        source_bundle=source,
        roots={"source": source, "provenance": provenance},
        blobs=(source, provenance),
        provenance=(provenance,),
        security_classification_digest=classification_digest,
        security_profile=SecurityProfile.CONSTRAINED,
        target_id=overlapping.target_id,
        target_identity_digest=overlapping.identity,
        policy_digest=overlap_policy.policy_digest,
        actor="sample-publication-publisher",
    )
    overlap_manifest = PublicationManifest.create(
        request=overlap_request,
        authorization=overlap_policy.authorize(
            overlap_request,
            reason="prove overlapping storage is rejected",
            issued_at=FIXED_TIME,
            expires_at=FIXED_TIME + timedelta(minutes=5),
        ),
        created_at=FIXED_TIME,
    )
    try:
        PublicationService(
            source_cas,
            AppendOnlyEventStore(scratch / "overlap-events"),
            overlap_policy,
            clock=lambda: FIXED_TIME + timedelta(seconds=1),
        ).publish(overlap_manifest, overlapping)
    except (PublicationError, StorageSafetyError):
        overlap_rejected = True
    if not overlap_rejected:
        raise SampleFailure("overlapping publication target was accepted")
    return ("publication-is-idempotent", "import-verifies-identical-bytes")


def _security(
    _root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    digest = _identity("security-source").uri
    revision = _identity("security-revision").uri
    policy = SecurityPolicy(_identity("security-policy").uri)
    classification = policy.classify(
        effective_revision_digest=revision,
        attestations=(OriginAttestation(digest, "fixture", "root", "sig", True),),
        findings=(
            SecurityFinding(
                "critical-fixture",
                digest,
                "unsafe-operation",
                FindingSeverity.CRITICAL,
                "fixture-scanner@1",
                "critical fixture finding",
            ),
        ),
    )
    privileges = (
        "compiler",
        "devices",
        "host-filesystem",
        "network",
        "package-manager",
        "processes",
        "sandbox-escape",
        "secrets",
    )
    request = BuildRequest(
        revision,
        digest,
        "fixture-builder@1",
        _identity("toolchain").uri,
        "isolated",
        privileges,
        ("build/**",),
    )
    blocked = False
    try:
        policy.authorize_build(
            classification,
            request,
            actor="sample-reviewer",
            reason="negative gate",
            issued_at=FIXED_TIME,
            expires_at=FIXED_TIME + timedelta(minutes=5),
        )
    except AuthorizationError as exc:
        blocked = exc.code == "security.build_blocked"
    authorization = policy.authorize_build(
        classification,
        request,
        actor="sample-reviewer",
        reason="explicit maximum privilege conformance",
        issued_at=FIXED_TIME,
        expires_at=FIXED_TIME + timedelta(minutes=5),
        yolo_acknowledged=True,
    )
    partial_request = BuildRequest(
        revision,
        digest,
        "fixture-builder@1",
        _identity("toolchain").uri,
        "isolated",
        privileges[:-1],
        ("build/**",),
    )
    partial_authorization = policy.authorize_build(
        classification,
        partial_request,
        actor="sample-reviewer",
        reason="explicit risk acceptance still grants only requested privileges",
        issued_at=FIXED_TIME,
        expires_at=FIXED_TIME + timedelta(minutes=5),
        yolo_acknowledged=True,
    )
    if not blocked or authorization.profile is not SecurityProfile.YOLO:
        raise SampleFailure("blocked source bypassed explicit yolo acknowledgement")
    if partial_authorization.privileges != tuple(sorted(privileges[:-1])):
        raise SampleFailure("yolo authorization escalated beyond requested privileges")
    if (
        authorization.warning != policy.yolo_warning
        or "MAXIMUM PRIVILEGE" not in authorization.warning
    ):
        raise SampleFailure("yolo warning is not persistent and explicit")
    return (
        "critical-source-is-blocked",
        "yolo-requires-explicit-acknowledgement",
        "yolo-warning-is-persisted",
    )


def _empty_cache_restart(
    _root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    cache_root = scratch / "cas"
    first = FileSystemCAS(cache_root)
    if tuple(first.iter_refs()):
        raise SampleFailure("cache did not start empty")
    reference = first.put_bytes(b"faulted into cache\n")
    restarted = FileSystemCAS(cache_root)
    if not restarted.contains(reference):
        raise SampleFailure("restarted cache lost exact object")
    workspace_root = scratch / "workspace"
    workspace = WorkspaceTreeStore(workspace_root)
    prepared = workspace.prepare({"output.txt": restarted.get_bytes(reference)})
    committed = workspace.commit(prepared, "samples/restart")
    after_restart = WorkspaceTreeStore(workspace_root).resolve("samples/restart")
    if after_restart != committed:
        raise SampleFailure("workspace reference did not survive restart")
    return (
        "cache-starts-empty",
        "object-faults-in-by-identity",
        "cache-and-workspace-survive-restart",
    )


def _flavor(
    name: str,
    axis: FlavorAxis,
    value: str,
    *,
    conflicts: tuple[str, ...] = (),
) -> FlavorDescriptor:
    definition = FlavorDefinition(
        FlavorCoordinate("samples", name),
        "1.0.0",
        name.title(),
        axis,
        (),
        ("sample.app",),
        (),
        (),
        (_reference("specification", f"flavor-{name}-spec"),),
        (),
        (),
        conflicts,
        (),
        (),
        (),
        (value,),
    )
    revision = FlavorRevision(definition, None, ())
    return FlavorDescriptor(revision.identity, definition, value)


def _flavor_matrix(
    _root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    slots = (
        FlavorSlot("os", FlavorAxis.PLATFORM_OS, FlavorCardinality.EXACTLY_ONE, "os"),
        FlavorSlot(
            "accelerator",
            FlavorAxis.ACCELERATOR,
            FlavorCardinality.EXACTLY_ONE,
            "accelerator",
        ),
        FlavorSlot(
            "language",
            FlavorAxis.IMPLEMENTATION_LANGUAGE_ECOSYSTEM,
            FlavorCardinality.EXACTLY_ONE,
            "language",
        ),
    )
    base = ComponentRevision(
        _definition(
            "flavor-matrix-base",
            provides=(Capability("sample.app", "1.0.0"),),
            slots=slots,
        ),
        _specification("flavor-base"),
        None,
        (),
        (),
    )
    linux = _flavor("linux", FlavorAxis.PLATFORM_OS, "linux")
    windows = _flavor("windows", FlavorAxis.PLATFORM_OS, "windows")
    cpu = _flavor("cpu", FlavorAxis.ACCELERATOR, "cpu")
    cuda = _flavor(
        "cuda",
        FlavorAxis.ACCELERATOR,
        "cuda",
        conflicts=(windows.coordinate,),
    )
    python = _flavor("python", FlavorAxis.IMPLEMENTATION_LANGUAGE_ECOSYSTEM, "python")
    rust = _flavor("rust", FlavorAxis.IMPLEMENTATION_LANGUAGE_ECOSYSTEM, "rust")
    registry = DescriptorRegistry(flavors=(linux, windows, cpu, cuda, python, rust))
    resolver = _facade_attr("FlavorResolver", FlavorResolver)(registry)

    def profile(profile_id: str, os_value: str, accelerator: str, language: str):
        return TargetProfile(
            profile_id,
            "1.0.0",
            "explicit",
            _identity(f"target-{profile_id}"),
            (
                TargetConstraint(FlavorAxis.PLATFORM_OS, os_value),
                TargetConstraint(FlavorAxis.ACCELERATOR, accelerator),
                TargetConstraint(
                    FlavorAxis.IMPLEMENTATION_LANGUAGE_ECOSYSTEM, language
                ),
            ),
        )

    linux_cpu_python = resolver.resolve(
        base, profile("linux-cpu-python", "linux", "cpu", "python")
    )
    windows_cpu_rust = resolver.resolve(
        base, profile("windows-cpu-rust", "windows", "cpu", "rust")
    )
    linux_cuda_rust = resolver.resolve(
        base, profile("linux-cuda-rust", "linux", "cuda", "rust")
    )
    identities = {
        item.effective_revision.identity.uri
        for item in (linux_cpu_python, windows_cpu_rust, linux_cuda_rust)
    }
    if len(identities) != 3:
        raise SampleFailure("Flavor effective revisions were not cache-isolated")
    conflict = False
    try:
        resolver.resolve(
            base, profile("windows-cuda-python", "windows", "cuda", "python")
        )
    except CompositionError as exc:
        conflict = exc.code == "flavor-conflict"
    if not conflict:
        raise SampleFailure("Windows/CUDA Flavor conflict was not explicit")
    ambiguity = False
    linux_two = _flavor("linux-two", FlavorAxis.PLATFORM_OS, "linux")
    try:
        _facade_attr("FlavorResolver", FlavorResolver)(
            DescriptorRegistry(
                flavors=(linux, linux_two, windows, cpu, cuda, python, rust)
            )
        ).resolve(base, profile("linux-cpu-rust", "linux", "cpu", "rust"))
    except CompositionError as exc:
        ambiguity = exc.code == "ambiguous-provider"
    if not ambiguity:
        raise SampleFailure("ambiguous Flavor candidates were not rejected")
    cardinality = False
    try:
        resolver.resolve(base, profile("linux-metal-rust", "linux", "metal", "rust"))
    except CompositionError as exc:
        cardinality = exc.code in {
            "flavor-cardinality",
            "flavor-target-unsatisfied",
        }
    if not cardinality:
        raise SampleFailure("missing exactly-one Flavor was not rejected")

    cas = FileSystemCAS(scratch / "flavor-source-cache")
    flavor_blob = cas.put_bytes(canonical_json_bytes(linux.to_dict()))
    flavor_provenance = cas.put_bytes(
        canonical_json_bytes(
            {
                "flavor_revision": linux.revision_identity.uri,
                "effective_revision": linux_cpu_python.effective_revision.identity.uri,
            }
        ),
        media_type="application/json",
    )
    component_ref = ComponentRevisionRef(
        ComponentCoordinate("samples", "linux-flavor"),
        "1.0.0",
        linux.revision_identity,
    )
    target = FilesystemPublicationTarget(
        "flavor-publication", scratch / "flavor-published"
    )
    publication_policy = PublicationPolicy(
        _identity("flavor-publication-policy").uri,
        (target.target_id,),
    )
    classification_digest = _identity("flavor-publication-classification").uri
    publication_request = PublicationRequest.create(
        component_ref=component_ref,
        component_lock_identity=_identity("flavor-sample-component-lock"),
        effective_revision_digest=linux_cpu_python.effective_revision.identity.uri,
        source_bundle=flavor_blob,
        roots={"descriptor": flavor_blob, "provenance": flavor_provenance},
        blobs=(flavor_blob, flavor_provenance),
        provenance=(flavor_provenance,),
        security_classification_digest=classification_digest,
        security_profile=SecurityProfile.CONSTRAINED,
        target_id=target.target_id,
        target_identity_digest=target.identity,
        policy_digest=publication_policy.policy_digest,
        actor="flavor-sample-publisher",
    )
    manifest = PublicationManifest.create(
        request=publication_request,
        authorization=publication_policy.authorize(
            publication_request,
            reason="publish an exact resolved Flavor descriptor",
            issued_at=FIXED_TIME,
            expires_at=FIXED_TIME + timedelta(minutes=5),
        ),
        created_at=FIXED_TIME,
    )
    published = PublicationService(
        cas,
        AppendOnlyEventStore(scratch / "flavor-publish-events"),
        publication_policy,
        clock=lambda: FIXED_TIME + timedelta(seconds=1),
    ).publish(manifest, target)
    imported_cas = FileSystemCAS(scratch / "flavor-import-cache")
    import_policy = ImportPolicy(
        _identity("flavor-import-policy").uri,
        (target.target_id,),
        (classification_digest,),
        (publication_policy.policy_digest,),
    )
    importer = PublicationService(
        imported_cas,
        AppendOnlyEventStore(scratch / "flavor-import-events"),
        import_policy=import_policy,
        clock=lambda: FIXED_TIME + timedelta(seconds=1),
    )
    import_request = ImportRequest.create(
        manifest=manifest,
        publication_manifest=published.publication_manifest,
        destination_identity_digest=importer.import_destination_identity,
        policy_digest=import_policy.policy_digest,
        actor="flavor-sample-importer",
    )
    importer.import_release(
        published.publication_manifest,
        target,
        expected_component=component_ref,
        import_authorization=import_policy.authorize(
            import_request,
            reason="import the exact trusted Flavor publication",
            issued_at=FIXED_TIME,
            expires_at=FIXED_TIME + timedelta(minutes=5),
        ),
    )
    if imported_cas.get_bytes(flavor_blob) != canonical_json_bytes(linux.to_dict()):
        raise SampleFailure("Flavor publication/import changed descriptor bytes")
    return (
        "windows-linux-resolve-independently",
        "cpu-cuda-resolve-independently",
        "python-rust-resolve-independently",
        "flavor-conflict-is-explicit",
        "effective-revision-caches-are-isolated",
        "flavor-publication-import-roundtrips",
    )


def _feature_case(
    root: Path, calculator: Callable[[dict[str, object]], object]
) -> None:
    _fixed_application_case(root, calculator)


def _loan_risk_gate(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _loan_risk_gate_result)
    return (
        "unique-dmn-table-selects-risk-category",
        "pinned-income-band-selects-score-band",
    )


def _playback_controller(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _playback_controller_result)
    return (
        "parallel-region-events-replay",
        "deep-history-restores-leaves-after-power",
    )


def _linux_cgroup_budget(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _linux_cgroup_budget_result)
    return (
        "quota-and-period-become-millicores",
        "unlimited-values-are-negative-one",
    )


def _macos_launch_agent(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _macos_launch_agent_result)
    return (
        "label-derives-plist-filename",
        "program-is-the-first-argument",
        "run-at-load-is-preserved",
    )


def _windows_path_auditor(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _windows_path_auditor_result)
    return (
        "drive-unc-rooted-and-relative-kinds",
        "separators-normalize-without-posix-folding",
    )


def _python_service_example(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _python_service_example_result)
    return (
        "page-size-bounds-the-first-page",
        "unknown-cluster-returns-404",
    )


def _react_dashboard_example(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _react_dashboard_example_result)
    return (
        "deselect-keeps-the-fetched-dataset",
        "fetch-count-stays-one",
    )


def _regenerative_roundtrip(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _regenerative_roundtrip_result)
    return (
        "whitespace-normalizes-before-aggregation",
        "repeated-order-lines-aggregate",
        "manifest-identity-is-deterministic",
    )


def _backend_base(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _backend_base_result)
    return (
        "known-resource-is-local",
        "missing-resource-is-typed-404",
    )


def _assert_frontend_language_lock(root: Path) -> None:
    planner = FilesystemComponentLockPlanner()
    try:
        planner.plan(
            root,
            target_name=f"{root.name}-javascript",
            flavor_selectors=("+language:javascript", "+os:linux"),
        )
    except ComponentLockPlanningError as exc:
        raise SampleFailure("JavaScript frontend selection cannot lock") from exc
    try:
        planner.plan(
            root,
            target_name=f"{root.name}-python-only",
            flavor_selectors=("+language:python", "+os:linux"),
        )
    except ComponentLockPlanningError as exc:
        if (
            exc.code == "component_lock.flavor_cardinality"
            and "language" in exc.message
        ):
            return
        raise SampleFailure(
            "non-JavaScript frontend selection failed before lock cardinality"
        ) from exc
    raise SampleFailure("non-JavaScript frontend selection locked")


def _frontend_base(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _frontend_base_result)
    _assert_frontend_language_lock(root)
    return (
        "landmarks-render-in-order",
        "javascript-selection-locks",
        "non-javascript-selection-cannot-lock",
    )


def _webmcp_page(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _feature_case(root, _webmcp_page_result)
    return (
        "tool-field-updates-visible-title",
        "missing-title-is-a-structured-error",
    )


def _framework_readiness(
    root: Path,
    scratch: Path,
    _executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    del scratch
    _fixed_application_case(root, _framework_readiness_result)
    return (
        "generated-readiness-artifact-executes",
        "framework-version-compatibility-is-evaluated",
        "packaged-skill-readiness-is-evaluated",
    )


def _durable_split_service(
    _root: Path,
    _scratch: Path,
    executions: tuple[Mapping[str, object], ...],
) -> tuple[str, ...]:
    from tests.conformance.support.durable_split_service import (
        DurableSplitPortfolioError,
        verify_durable_split_service_report,
    )

    try:
        return verify_durable_split_service_report(executions)
    except DurableSplitPortfolioError as exc:
        raise SampleFailure(str(exc)) from exc


HANDLERS: dict[
    str,
    Callable[
        [Path, Path, tuple[Mapping[str, object], ...]],
        tuple[str, ...],
    ],
] = {
    "backend-base": _backend_base,
    "containerized-log-tally": _containerized_log_tally,
    "critical-path-scheduler": _critical_path_scheduler,
    "cuda-foundation": _cuda_foundation,
    "dependency-planner": _dependency_planner,
    "durable-split-service": _durable_split_service,
    "frontend-base": _frontend_base,
    "full-stack-rust-js": _full_stack_rust_js,
    "hello": _hello,
    "javascript-ledger-workbench": _javascript_ledger_workbench,
    "generated-library": _generated_library,
    "linux-cgroup-budget": _linux_cgroup_budget,
    "loan-risk-gate": _loan_risk_gate,
    "macos-launch-agent": _macos_launch_agent,
    "service-stack": _service_stack,
    "multi-repository": _multi_repository,
    "model-routing": _model_routing,
    "playback-controller": _playback_controller,
    "publication": _publication,
    "python-service-example": _python_service_example,
    "react-dashboard-example": _react_dashboard_example,
    "regenerative-roundtrip": _regenerative_roundtrip,
    "security": _security,
    "empty-cache-restart": _empty_cache_restart,
    "flavor-matrix": _flavor_matrix,
    "framework-readiness": _framework_readiness,
    "webmcp-page": _webmcp_page,
    "windows-path-auditor": _windows_path_auditor,
}
