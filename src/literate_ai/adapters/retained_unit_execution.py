"""Reviewed native unit packaging inside the genuine retained lifecycle.

Historical receipts are absent from this execution boundary. Original lifecycle
owners issue fresh admission; packaging rechecks genuine SDK and LINK owners.
"""

from __future__ import annotations

import io
import json
import os
import platform
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from literate_ai._filesystem import path_is_link_or_reparse
from literate_ai.adapters.action_dispatch_wire import ActionDispatchDeadline
from literate_ai.adapters.action_filesystem_blob_source import (
    FileSystemActionBlobSource,
)
from literate_ai.adapters.component_lock_application import (
    current_project_component_locks,
)
from literate_ai.adapters.execution_worker_selection import (
    ExecutionWorkerSelectionRequest,
    SelectedExecutionWorker,
    admit_execution_worker_health,
    dispatch_with_worker_health_poll,
    select_execution_worker,
)
from literate_ai.adapters.freebsd_packaging import FreeBsdPkgToolBinding
from literate_ai.adapters.native_tar_archives import NativeTarToolBinding
from literate_ai.adapters.retained_project_inputs import _stream
from literate_ai.adapters.retained_project_planning import (
    RetainedProjectPlanningResult,
    plan_retained_project_with_graph,
)
from literate_ai.adapters.retained_project_runtime import (
    execute_local_retained_project,
    execute_receiver_retained_project,
)
from literate_ai.adapters.retained_project_unit_packages import (
    RetainedProjectUnitPackages,
)
from literate_ai.adapters.retained_unit_inspection import (
    retained_unit_metadata_reference,
)
from literate_ai.adapters.retained_unit_link import link_retained_unit_packages
from literate_ai.adapters.retained_unit_results import read_retained_unit_results
from literate_ai.adapters.retained_unit_specifications import (
    RetainedUnitSpecificationContext,
    bind_retained_unit_specifications,
)
from literate_ai.adapters.retained_unit_tool_observations import (
    parse_retained_unit_tool_observations,
    retained_unit_tool_observations,
)
from literate_ai.adapters.retained_unit_transfer import (
    receive_retained_unit_package_set,
)
from literate_ai.adapters.retained_unit_verification import (
    RetainedUnitVerificationSelection,
)
from literate_ai.adapters.standard_lifecycle_binding import (
    ResolvedStandardProjectLifecycleDriver,
    resolve_standard_project_lifecycle_driver,
)
from literate_ai.cache_directories import (
    ensure_cache_directory,
    select_cache_directories,
)
from literate_ai.contracts import (
    ContentIdentity,
    ExecutionWorkerKind,
    StandardProjectLifecycleDriver,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.contracts.retained_project import RetainedProjectManifest
from literate_ai.contracts.retained_project_lifecycle import RetainedProjectProfile
from literate_ai.contracts.retained_unit_policy import RetainedUnitPackagePolicy
from literate_ai.projects import discover_project
from literate_ai.storage.cas import FileSystemCAS

EXECUTION_PLAN_SCHEMA = "literate-ai/retained-unit-package-execution-plan@1"
EXECUTION_SCHEMA = "literate-ai/retained-unit-package-execution@1"


def _unique_object(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise ValueError("Retained authority contains duplicate JSON keys")
        result[key] = value
    return result


def read_bounded_retained_json_document(
    path: Path, *, maximum_bytes: int = 64 * 1024**2
) -> tuple[bytes, object]:
    """Read a non-redirected, size-bounded JSON document with unique keys."""

    if path.absolute() != path.resolve(strict=True) or path_is_link_or_reparse(path):
        raise ValueError("Retained authority may not use redirected paths")
    if type(maximum_bytes) is not int or not 1 <= maximum_bytes <= 64 * 1024**2:
        raise ValueError("Retained authority requires a bounded document read")
    buffer = io.BytesIO()
    _stream(path.parent, path.name, maximum_bytes, output=buffer)
    content = buffer.getvalue()
    return content, json.loads(content, object_pairs_hook=_unique_object)


def resolve_standard_lifecycle_binding(
    driver: StandardProjectLifecycleDriver,
) -> ResolvedStandardProjectLifecycleDriver:
    """Resolve and verify the immutable Standard lifecycle driver binding."""

    resolved = resolve_standard_project_lifecycle_driver(driver)
    resolved.require_unchanged()
    return resolved


@dataclass(frozen=True, slots=True)
class RetainedUnitExecutionRequest:
    """Typed retained-unit execution/verification request (no CLI Namespace)."""

    project: Path | str
    worker_config: Path | str | None
    worker: str | None
    target: str
    retained_project: str
    retained_project_profile: str
    policy: str
    tools: str
    build_dir: Path | str | None = None
    obj_dir: Path | str | None = None
    command: str = "execution-plan"
    worker_params: tuple[str, ...] = ()
    specification: str = "."
    force_regeneration: bool = False
    authorize_retained_project: str | None = None
    authorize_unit_packages: str | None = None
    allow_host_execution: bool = False
    worker_health_config: Path | str | None = None
    worker_health_poll_seconds: int = 30
    verification_evidence_output: Path | str | None = None
    custody_root: Path | str | None = None
    result: str | None = None
    verification_timeout_seconds: int | None = None
    original_evidence: Path | str | None = None
    retained_source: Any = None
    from_accepted_source: bool = False
    update_receipt: bool = False
    flavor: tuple[str, ...] = ()
    model: str | None = None
    jobs: int | None = None
    source_cache_entry: tuple[str, ...] = ()

    @classmethod
    def from_args(cls, args: Any) -> RetainedUnitExecutionRequest:
        return cls(
            project=args.project,
            worker_config=getattr(args, "worker_config", None),
            worker=getattr(args, "worker", None),
            target=args.target,
            retained_project=args.retained_project,
            retained_project_profile=args.retained_project_profile,
            policy=args.policy,
            tools=args.tools,
            build_dir=getattr(args, "build_dir", None),
            obj_dir=getattr(args, "obj_dir", None),
            command=args.retained_unit_command,
            worker_params=tuple(getattr(args, "worker_param", ()) or ()),
            specification=getattr(args, "specification", "."),
            force_regeneration=bool(getattr(args, "force_regeneration", False)),
            authorize_retained_project=getattr(
                args, "authorize_retained_project", None
            ),
            authorize_unit_packages=getattr(args, "authorize_unit_packages", None),
            allow_host_execution=bool(getattr(args, "allow_host_execution", False)),
            worker_health_config=getattr(args, "worker_health_config", None),
            worker_health_poll_seconds=getattr(args, "worker_health_poll_seconds", 30),
            verification_evidence_output=getattr(
                args, "verification_evidence_output", None
            ),
            custody_root=getattr(args, "custody_root", None),
            result=getattr(args, "result", None),
            verification_timeout_seconds=getattr(
                args, "verification_timeout_seconds", None
            ),
            original_evidence=getattr(args, "original_evidence", None),
            retained_source=getattr(args, "retained_source", None),
            from_accepted_source=bool(getattr(args, "from_accepted_source", False)),
            update_receipt=bool(getattr(args, "update_receipt", False)),
            flavor=tuple(getattr(args, "flavor", ()) or ()),
            model=getattr(args, "model", None),
            jobs=getattr(args, "jobs", None),
            source_cache_entry=tuple(getattr(args, "source_cache_entry", ()) or ()),
        )

    @property
    def worker_selection(self) -> ExecutionWorkerSelectionRequest:
        return ExecutionWorkerSelectionRequest(
            worker=self.worker,
            worker_config=self.worker_config,
            worker_params=self.worker_params,
        )


def _worker_selection_identity(selected: SelectedExecutionWorker) -> ContentIdentity:
    return canonical_identity(
        {
            "worker": selected.worker.identity.uri,
            "catalog": selected.catalog_identity.uri,
            "parameters": dict(selected.parameters),
        }
    )


def verification_selection_from_request(
    request: RetainedUnitExecutionRequest, policy: RetainedUnitPackagePolicy
) -> RetainedUnitVerificationSelection:
    """Bind private custody and a complete root reference without host execution."""

    seconds = request.verification_timeout_seconds
    if type(seconds) is not int or not 1 <= seconds <= 3 * 60 * 60:
        raise ValueError("retained.unit.finite-verification-deadline-required")
    if request.custody_root is None or request.result is None:
        raise ValueError("retained.unit.explicit-verification-selection-required")
    store = FileSystemCAS(Path(request.custody_root), create=False)
    deadline = ActionDispatchDeadline(datetime.now(UTC) + timedelta(seconds=seconds))
    source = FileSystemActionBlobSource(store, deadline)
    reference = retained_unit_metadata_reference(
        store,
        ContentIdentity.parse_uri(request.result),
        maximum_bytes=policy.max_index_bytes,
    )
    evidence = None
    if request.original_evidence is not None:
        from literate_ai.adapters.retained_original_unit_evidence import (
            OriginalRetainedUnitEvidence,
        )

        _raw, document = read_bounded_retained_json_document(
            Path(request.original_evidence), maximum_bytes=65536
        )
        evidence = OriginalRetainedUnitEvidence.from_dict(document)
    selection = RetainedUnitVerificationSelection(
        reference, source.identity, source, original_evidence=evidence
    )
    selection.require_current(policy)
    return selection


def receive_selected_unit_packages(
    selection: RetainedUnitVerificationSelection,
    owner: Any,
    *,
    object_root: Path,
    receiver_context: Any,
    original_context: Any = None,
):
    """Transfer original selected bytes outside the accepted lifecycle payload."""

    if not isinstance(selection, RetainedUnitVerificationSelection):
        raise TypeError("retained.unit.explicit-verification-selection-required")
    owner.require_current()
    if receiver_context is None:
        source = selection.source
        if source is None:
            raise ValueError("retained.unit.private-verification-source-required")
        deadline = source.deadline

        def guard():
            source.require_current()

    else:
        source = receiver_context.package_source
        deadline = receiver_context.deadline
        guard = receiver_context.require_custody_current
    if source is None:
        raise ValueError("retained.unit.private-verification-source-required")

    def cancelled():
        return False

    custody = None
    if original_context is not None:
        from literate_ai.adapters.retained_unit_transfer import (
            RetainedUnitReturnCustody,
        )

        custody = original_context.transfer_custody
        if custody is None:
            custody = RetainedUnitReturnCustody(
                original_context.projection.set_plan,
                owner.admission.store,
                source,
                object_root,
                deadline,
                guard,
                cancelled,
            )
        elif (
            not isinstance(custody, RetainedUnitReturnCustody)
            or custody.source is not source
            or custody.store.root != owner.admission.store.root
            or custody.parent != Path(object_root).absolute()
            or custody.deadline != deadline
        ):
            raise ValueError("retained.unit.original-transfer-operation-differs")
        source, deadline = custody.source, custody.deadline
        guard, cancelled = custody.guard, custody.cancelled
        references = dict(original_context.inputs.store.observed)
        for parameters in original_context.projection.parameters:
            for resource in parameters.evidence:
                references[resource.blob.identity] = resource.blob
        for reference in references.values():
            custody.ensure(
                reference,
                maximum=min(
                    64 * 1024**2, owner.provider_policy["max_provider_metadata_bytes"]
                ),
            )
    receive_retained_unit_package_set(
        owner.projection if original_context is None else original_context.projection,
        selection.result,
        store=owner.admission.store if custody is None else custody.store,
        source=source,
        object_root=object_root,
        deadline=deadline,
        admission_guard=guard,
        custody=custody,
        cancelled=cancelled,
        **owner.tree_policy,
    )
    guard()
    owner.require_current()
    return selection.result


def write_original_verification_evidence(path: Path | str, evidence: Any) -> None:
    """Publish explicit assertions without overwriting another operation's record."""

    from literate_ai.adapters.retained_original_unit_evidence import (
        OriginalRetainedUnitEvidence,
    )

    if not isinstance(evidence, OriginalRetainedUnitEvidence):
        raise TypeError("retained.unit.typed-original-evidence-required")
    content = canonical_json_bytes(evidence.to_dict())
    descriptor = os.open(
        path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
    )
    with os.fdopen(descriptor, "wb") as output:
        output.write(content)


def original_context_for_verification(
    selection: RetainedUnitVerificationSelection,
    *,
    project: Any,
    binding: Any,
    manifest: RetainedProjectManifest,
    planning: RetainedProjectPlanningResult,
    selected: SelectedExecutionWorker,
    policy: RetainedUnitPackagePolicy,
    pkg_tool: Any,
    tar_tool: Any,
    request: dict[str, object],
    specification_context: RetainedUnitSpecificationContext,
    receiver_context: Any = None,
    object_root: Path | None = None,
    store: Any = None,
):
    """Preflight original named roots before starting a fresh retained lifecycle."""

    from literate_ai.adapters.retained_original_unit_context import (
        OriginalUnitMetadataBudget,
        read_original_unit_context,
    )
    from literate_ai.adapters.retained_sdk_authority import (
        current_retained_sdk_snapshots,
    )
    from literate_ai.adapters.retained_unit_transfer import RetainedUnitReturnCustody

    evidence = selection.original_evidence
    if evidence is None:
        return None
    locks = current_project_component_locks(project)
    custody = None
    if receiver_context is None:
        if selection.source is None:
            raise ValueError("retained.unit.original-source-custody-required")
        guard = selection.source.require_current
        metadata = selection.source.store
    else:
        if object_root is None or store is None:
            raise ValueError("retained.unit.original-receiver-custody-required")
        guard = receiver_context.require_custody_current
        custody = RetainedUnitReturnCustody(
            policy,
            store,
            receiver_context.package_source,
            object_root,
            receiver_context.deadline,
            guard,
            lambda: False,
        )
        metadata = custody.metadata_store(
            maximum_bytes=min(64 * 1024**2, policy.max_provider_metadata_bytes)
        )
    budget = OriginalUnitMetadataBudget(metadata, policy, guard)
    expected_request = {
        key: value for key, value in request.items() if key not in selection.to_dict()
    }
    expected_request["operation"] = "execute"
    context = read_original_unit_context(
        evidence,
        source=project.root,
        manifest=manifest,
        planning=planning,
        component_locks=locks,
        store=budget,
        policy=policy,
        pkg_tool=pkg_tool,
        tar_tool=tar_tool,
        test_receipt_policy=project.definition.test_receipt_policy,
        admission_guard=guard,
        expected_request=expected_request,
        expected_worker_identity=selected.worker.identity,
        sdk_snapshots=(
            current_retained_sdk_snapshots(project, locks)
            if any(m.role == "sdk-policy" for m in manifest.members)
            else ()
        ),
        specification_context=specification_context,
        transfer_custody=custody,
    )
    if selection.source is not None:
        selection.require_original_source(
            context.projection,
            policy,
            admission_guard=guard,
        )
    return context


def current_retained_project_authority_for_request(
    project: Any,
    binding: Any,
    request: RetainedUnitExecutionRequest,
    *,
    worker_selector: Callable[..., SelectedExecutionWorker] | None = None,
):
    """Return the read-only re-planner shared by retained execution owners."""

    if not request.retained_project_profile:
        raise ValueError("Retained-project mode requires an explicit locked profile")
    if (
        request.retained_source
        or request.from_accepted_source
        or request.force_regeneration
        or request.update_receipt
    ):
        raise ValueError(
            "Retained authority cannot replace existing source/receipt modes"
        )
    overrides = [
        "--" + key.replace("_", "-")
        for key, value in (
            ("flavor", request.flavor),
            ("model", request.model),
            ("jobs", request.jobs),
            ("source_cache_entry", request.source_cache_entry),
        )
        if value is not None and (key in {"model", "jobs"} or value)
    ]
    if overrides:
        raise ValueError(
            "Retained-project execution uses its locked profile; unsupported "
            "overrides: " + ", ".join(overrides)
        )
    if request.specification != ".":
        raise ValueError("Retained-project admission requires the complete project")

    profile_path = project.root / request.retained_project_profile

    def current_authority():
        _manifest_bytes, manifest_data = read_bounded_retained_json_document(
            project.root / request.retained_project
        )
        profile_bytes, profile_data = read_bounded_retained_json_document(profile_path)
        manifest = RetainedProjectManifest.from_dict(manifest_data)
        profile = RetainedProjectProfile.from_dict(profile_data)
        if worker_selector is not None:
            worker = worker_selector(
                project_root=project.root, target_profile=request.target
            )
        else:
            worker = select_execution_worker(
                request.worker_selection,
                project_root=project.root,
                target_profile=request.target,
            )
        planning = plan_retained_project_with_graph(
            project,
            binding,
            manifest,
            profile,
            worker_identity=worker.worker.identity,
            target=request.target,
            profile_path=profile_path,
            profile_bytes=profile_bytes,
        )
        return manifest, worker, planning

    return current_authority


def _project_context_for_request(
    request: RetainedUnitExecutionRequest,
    *,
    binding_resolver: Callable[[StandardProjectLifecycleDriver], Any] | None = None,
    worker_selector: Callable[..., SelectedExecutionWorker] | None = None,
):
    project = discover_project(Path(request.project))
    if project is None:
        raise ValueError("retained.unit.project-required")
    driver = project.definition.lifecycle_driver
    if not isinstance(driver, StandardProjectLifecycleDriver):
        raise ValueError("retained.unit.standard-lifecycle-required")
    _, document = read_bounded_retained_json_document(
        project.root / request.policy, maximum_bytes=65536
    )
    policy = RetainedUnitPackagePolicy.from_dict(document)
    _, observations = read_bounded_retained_json_document(
        project.root / request.tools, maximum_bytes=65536
    )
    pkg_tool, tar_tool = parse_retained_unit_tool_observations(observations)
    resolve_binding = (
        resolve_standard_lifecycle_binding
        if binding_resolver is None
        else binding_resolver
    )
    binding = resolve_binding(driver)
    authority = current_retained_project_authority_for_request(
        project, binding, request, worker_selector=worker_selector
    )
    return project, binding, policy, observations, pkg_tool, tar_tool, authority


@dataclass(frozen=True, slots=True)
class _PreparedRetainedUnitExecution:
    """Actual invocation-local planning objects, never decoded admission grants."""

    context: tuple
    manifest: RetainedProjectManifest
    selected: SelectedExecutionWorker
    planning: RetainedProjectPlanningResult
    specification_context: RetainedUnitSpecificationContext
    verification_selection: RetainedUnitVerificationSelection | None
    request: dict[str, object]
    authorization: ContentIdentity
    original_context: object

    def preview(self):
        return {
            "schema": "literate-ai/retained-unit-package-verification-plan@1"
            if self.verification_selection is not None
            else EXECUTION_PLAN_SCHEMA,
            "request": self.request,
            "authorization_identity": self.authorization.uri,
            "executed": False,
            "release_authorized": False,
        }


def prepare_retained_unit_execution(
    request: RetainedUnitExecutionRequest,
    *,
    receiver_context: Any = None,
    verification_selection: RetainedUnitVerificationSelection | None = None,
    binding_resolver: Callable[[StandardProjectLifecycleDriver], Any] | None = None,
    worker_selector: Callable[..., SelectedExecutionWorker] | None = None,
) -> _PreparedRetainedUnitExecution:
    context = _project_context_for_request(
        request,
        binding_resolver=binding_resolver,
        worker_selector=worker_selector,
    )
    project, binding, policy, observations, _pkg, _tar, authority = context
    manifest, selected, planning = authority()
    plan = planning.plan
    specification_context = bind_retained_unit_specifications(
        project,
        project.root,
        manifest,
        current_project_component_locks(project),
        maximum_units=policy.max_units,
        maximum_memory_bytes=policy.max_provider_memory_bytes,
    )
    verifying = request.command in {"verify-plan", "verify"}
    if verifying:
        if verification_selection is None:
            verification_selection = verification_selection_from_request(
                request, policy
            )
        verification_selection.require_current(policy)
    elif verification_selection is not None:
        raise ValueError("retained.unit.verification-operation-required")
    execution_request: dict[str, object] = {
        "authority_mode": "retained-project",
        "operation": "verify" if verifying else "execute",
        "retained_plan_identity": plan.identity.uri,
        "worker_selection_identity": _worker_selection_identity(selected).uri,
        "policy_identity": policy.identity.uri,
        "native_tool_observations_identity": canonical_identity(observations).uri,
        "requires_host_execution_authorization": True,
        "release_authorized": False,
    }
    if verifying:
        assert verification_selection is not None
        execution_request.update(verification_selection.to_dict())
    authorization = canonical_identity(execution_request)
    original_context = None
    if (
        verifying
        and verification_selection is not None
        and verification_selection.original_evidence is not None
        and receiver_context is None
        and (
            verification_selection.source is not None
            or request.command != "verify-plan"
        )
    ):
        original_context = original_context_for_verification(
            verification_selection,
            project=project,
            binding=binding,
            manifest=manifest,
            planning=planning,
            selected=selected,
            policy=policy,
            pkg_tool=_pkg,
            tar_tool=_tar,
            request=execution_request,
            specification_context=specification_context,
        )
    return _PreparedRetainedUnitExecution(
        context,
        manifest,
        selected,
        planning,
        specification_context,
        verification_selection,
        execution_request,
        authorization,
        original_context,
    )


_CANONICAL_AUTHORITY_PLAN = object()


@dataclass(frozen=True, slots=True, init=False, eq=False)
class _CanonicalRetainedAuthorityPlan:
    """Original assertions, with reuse limited to a fresh receiver plan."""

    _authority: object
    _selected: object
    _plan: object
    _verification_selection: object
    _policy: object
    _pid: int
    _seal: object

    def __init__(self, prepared, *, _seal=None):
        if _seal is not _CANONICAL_AUTHORITY_PLAN:
            raise TypeError("retained.receiver.private-authority-plan-required")
        for name, value in {
            "_authority": prepared.context[-1],
            "_selected": prepared.selected,
            "_plan": prepared.planning.plan,
            "_verification_selection": prepared.verification_selection,
            "_policy": prepared.context[2],
            "_pid": os.getpid(),
            "_seal": _seal,
        }.items():
            object.__setattr__(self, name, value)

    def __reduce__(self):
        raise TypeError("retained.receiver.authority-plan-cannot-be-transported")

    def _require_original(self):
        if self._seal is not _CANONICAL_AUTHORITY_PLAN or self._pid != os.getpid():
            raise ValueError("retained.receiver.authority-plan-not-original")
        if self._verification_selection is not None:
            self._verification_selection.require_current(self._policy)

    def __call__(self):
        self._require_original()
        _manifest, selected, current = self._authority()
        if _worker_selection_identity(selected) != _worker_selection_identity(
            self._selected
        ):
            raise ValueError("retained.unit.execution-worker-selection-changed")
        return current.plan

    def _from_receiver_preparation(self, plan):
        self._require_original()
        if plan != self._plan:
            raise ValueError("retained.unit.execution-authority-changed")
        return plan

    def _matches_receiver_selection(self, context):
        self._require_original()
        return context.matches_canonical_worker_selection(
            _worker_selection_identity(self._selected)
        )


def execute_retained_unit_package(
    request: RetainedUnitExecutionRequest,
    *,
    receiver_context: Any = None,
    verification_selection: RetainedUnitVerificationSelection | None = None,
    binding_resolver: Callable[[StandardProjectLifecycleDriver], Any] | None = None,
    worker_selector: Callable[..., SelectedExecutionWorker] | None = None,
    remote_executor: Callable[..., tuple[dict[str, object], int]] | None = None,
    health_admitter: Callable[..., dict[str, Any] | None] | None = None,
    health_poller: Callable[..., tuple[Any, tuple[dict[str, Any], ...]]] | None = None,
) -> tuple[dict[str, object], int]:
    prepared = prepare_retained_unit_execution(
        request,
        receiver_context=receiver_context,
        verification_selection=verification_selection,
        binding_resolver=binding_resolver,
        worker_selector=worker_selector,
    )
    project, binding, policy, observations, _pkg, _tar, authority = prepared.context
    manifest, selected, planning = (
        prepared.manifest,
        prepared.selected,
        prepared.planning,
    )
    plan = planning.plan
    specification_context = prepared.specification_context
    verification_selection = prepared.verification_selection
    verifying = verification_selection is not None
    execution_request, authorization = prepared.request, prepared.authorization
    original_context = prepared.original_context
    if request.command in {"execution-plan", "verify-plan"}:
        return prepared.preview(), 0
    plan.require_authorization(request.authorize_retained_project)
    if request.authorize_unit_packages != authorization.uri:
        raise ValueError("retained.unit.exact-package-authorization-required")
    if request.allow_host_execution is not True:
        raise ValueError("retained.execution.authorization-required")
    if receiver_context is None:
        if selected.worker.kind is not ExecutionWorkerKind.LOCAL:
            if remote_executor is None:
                raise ValueError("retained.unit.remote-executor-required")
            return remote_executor(
                project=project,
                binding=binding,
                policy=policy,
                observations=observations,
                pkg_tool=_pkg,
                tar_tool=_tar,
                manifest=manifest,
                selected=selected,
                planning=planning,
                execution_request=execution_request,
                verification_selection=verification_selection,
            )
    else:
        from literate_ai.adapters.retained_receiver_context import (
            RetainedReceiverContext,
        )

        if not isinstance(receiver_context, RetainedReceiverContext):
            raise TypeError("retained.receiver.live-measured-context-required")
        receiver_context.require_plan(plan)
        if (
            selected.worker != receiver_context.worker
            or selected.catalog_identity != receiver_context.catalog_identity
        ):
            raise ValueError("retained.unit.execution-worker-selection-changed")
    if platform.system().casefold() != "freebsd":
        raise ValueError("retained.unit.native-execution-requires-freebsd")
    pkg_tool, tar_tool = (
        FreeBsdPkgToolBinding.discover(),
        NativeTarToolBinding.discover(),
    )
    if retained_unit_tool_observations(pkg_tool, tar_tool) != observations:
        raise ValueError("retained.unit.current-native-tools-differ")

    current_authority_plan = _CanonicalRetainedAuthorityPlan(
        prepared, _seal=_CANONICAL_AUTHORITY_PLAN
    )

    def current_plan():
        if receiver_context is not None:
            receiver_context.require_plan(plan)
        return current_authority_plan()

    if (
        receiver_context is not None
        and type(receiver_context) is RetainedReceiverContext
    ):
        from literate_ai.adapters.retained_project_platform import (
            _compose_receiver_current_plan,
        )

        runtime_current_plan = _compose_receiver_current_plan(
            receiver_context, plan, current_authority_plan
        )
        current_plan = runtime_current_plan
    else:
        runtime_current_plan = current_plan

    if current_plan() != plan:
        raise ValueError("retained.unit.execution-authority-changed")
    if receiver_context is None:
        if health_admitter is not None:
            health = health_admitter(selected, authorization)
        else:
            health = admit_execution_worker_health(
                selected,
                authorization,
                worker_health_config=request.worker_health_config,
            )
    else:
        health = None
    directories = select_cache_directories(
        project.root, build_dir=request.build_dir, obj_dir=request.obj_dir
    )
    work = (
        ensure_cache_directory(
            directories.obj_dir,
            kind="object",
            project_root=project.root,
            required_subdirectories=(Path("retained-unit-packages"),),
        )
        / "retained-unit-packages"
    )
    if (
        verifying
        and verification_selection is not None
        and verification_selection.original_evidence is not None
        and receiver_context is not None
    ):
        custody = (
            ensure_cache_directory(
                directories.build_dir,
                kind="generated-source",
                project_root=project.root,
                required_subdirectories=(Path("retained-project-cas"),),
            )
            / "retained-project-cas"
        )
        original_context = original_context_for_verification(
            verification_selection,
            project=project,
            binding=binding,
            manifest=manifest,
            planning=planning,
            selected=selected,
            policy=policy,
            pkg_tool=pkg_tool,
            tar_tool=tar_tool,
            request=execution_request,
            specification_context=specification_context,
            receiver_context=receiver_context,
            object_root=work,
            store=FileSystemCAS(custody),
        )
    completed = []
    original_evidence = []
    verified_projections = []

    def consume(admission, workspace):
        if current_plan() != plan:
            raise ValueError("retained.unit.execution-authority-changed")
        owner = RetainedProjectUnitPackages(
            admission,
            pkg_tool=pkg_tool,
            tar_tool=tar_tool,
            specification_context=specification_context,
            **policy.owner_arguments(),
        )
        evidence = owner.retain_planning_evidence()
        handoff = link_retained_unit_packages(owner)
        run_reference = None
        if (
            receiver_context is not None
            or original_context is not None
            or request.verification_evidence_output is not None
        ):
            from literate_ai.adapters.retained_unit_run_evidence import (
                retain_retained_unit_run_evidence,
            )

            run_reference = retain_retained_unit_run_evidence(
                admission,
                maximum_bytes=policy.max_provider_metadata_bytes,
                maximum_memory_bytes=policy.max_provider_memory_bytes,
                admission_guard=(
                    admission.require_current
                    if receiver_context is None
                    else receiver_context.require_current
                ),
                metadata_poll_guard=(
                    receiver_context.require_custody_current
                    if type(receiver_context) is RetainedReceiverContext
                    else None
                ),
            )
            handoff.require_current(owner)
        fresh_workspace_roots = ()
        if original_context is not None:
            from literate_ai.adapters.retained_original_unit_context import (
                reopen_fresh_unit_workspace_roots,
            )
            from literate_ai.adapters.retained_sdk_authority import (
                current_retained_sdk_snapshots,
            )

            locks = current_project_component_locks(project)
            snapshots = (
                current_retained_sdk_snapshots(project, locks)
                if any(m.role == "sdk-policy" for m in manifest.members)
                else ()
            )
            fresh_workspace_roots = reopen_fresh_unit_workspace_roots(
                original_context,
                owner,
                planning,
                policy,
                run_reference,
                sdk_snapshots=snapshots,
                guard=(
                    admission.require_current
                    if receiver_context is None
                    else receiver_context.require_custody_current
                ),
            )
        if verifying:
            assert verification_selection is not None
            reference = receive_selected_unit_packages(
                verification_selection,
                owner,
                object_root=work,
                receiver_context=receiver_context,
                original_context=original_context,
            )
            if original_context is None:
                owner.verify_set(reference, object_root=work)
            else:
                owner.verify_original_set(
                    original_context,
                    object_root=work,
                    link_handoff=handoff,
                    fresh_workspace_roots=fresh_workspace_roots,
                )
            verified_projections.append(
                owner.projection
                if original_context is None
                else original_context.projection
            )
        else:
            reference = owner.construct_set(object_root=work, link_handoff=handoff)
        package_projection = (
            owner.projection
            if original_context is None
            else original_context.projection
        )
        index, _results = read_retained_unit_results(
            package_projection, reference, admission.store, **owner.tree_policy
        )
        handoff.require_current(owner)
        request_reference = admission.store.put_manifest(
            execution_request, media_type="application/json"
        )
        if request_reference.identity != authorization.uri:
            raise ValueError("retained.unit.execution-request-retention-differs")
        completed.append(
            {
                "schema": "literate-ai/retained-unit-package-verification@1"
                if verifying
                else EXECUTION_SCHEMA,
                "authority_mode": "retained-project",
                "authorization_identity": authorization.uri,
                "execution_request": request_reference.to_dict(),
                "retained_plan_identity": plan.identity.uri,
                "retained_receipt_identity": admission.receipt.identity.uri,
                "planning_evidence": evidence.to_dict(),
                "link_proof": handoff.reference.to_dict(),
                "set_plan_identity": package_projection.set_plan.identity.uri,
                "result_index": reference.to_dict(),
                "archive_bytes": index.archive_bytes,
                "unit_count": index.unit_count,
                "custody_root": str(admission.store.root),
                "workspace": str(workspace.root),
                "admitted": True,
                "native_verified": True,
                "release_authorized": False,
            }
        )
        if verifying:
            completed[-1].update(
                operation="verify", verified_result_index=reference.to_dict()
            )
        if run_reference is not None:
            completed[-1]["accepted_run_evidence"] = run_reference.to_dict()
        if original_context is not None:
            from literate_ai.adapters.retained_original_unit_context import (
                original_unit_verification_proof,
            )
            from literate_ai.contracts.blobs import BlobRef

            proof = original_unit_verification_proof(
                original_context,
                owner.projection,
                fresh_completed_run=admission.run,
                fresh_inputs=owner.inputs,
                fresh_workspace_roots=fresh_workspace_roots,
                fresh_receipt=retained_unit_metadata_reference(
                    admission.store,
                    admission.receipt.identity,
                    maximum_bytes=min(64 * 1024**2, policy.max_provider_metadata_bytes),
                ),
                fresh_planning=evidence,
                fresh_run=BlobRef.from_dict(completed[-1]["accepted_run_evidence"]),
                fresh_link=handoff.reference,
                result_index=reference,
                results=_results,
            )
            completed[-1]["original_verification_proof"] = admission.store.put_manifest(
                proof, media_type="application/json"
            ).to_dict()
            handoff.require_current(owner)
        if request.verification_evidence_output is not None:
            from literate_ai.adapters.retained_original_unit_evidence import (
                OriginalRetainedUnitEvidence,
            )
            from literate_ai.contracts.blobs import BlobRef

            original_evidence.append(
                OriginalRetainedUnitEvidence(
                    plan.identity,
                    selected.worker.identity,
                    request_reference,
                    retained_unit_metadata_reference(
                        admission.store,
                        admission.receipt.identity,
                        maximum_bytes=min(
                            64 * 1024**2, policy.max_provider_metadata_bytes
                        ),
                    ),
                    evidence,
                    BlobRef.from_dict(completed[-1]["accepted_run_evidence"]),
                    handoff.reference,
                    reference,
                )
            )

    def execute():
        runtime = (
            execute_local_retained_project
            if receiver_context is None
            else execute_receiver_retained_project
        )
        return runtime(
            project.root,
            manifest,
            planning,
            component_locks=current_project_component_locks(project),
            **(
                {"worker": selected.worker}
                if receiver_context is None
                else {"receiver_context": receiver_context}
            ),
            current_plan=runtime_current_plan,
            test_receipt_policy=project.definition.test_receipt_policy,
            cache_directories=directories,
            authorization=request.authorize_retained_project,
            allow_host_execution=request.allow_host_execution,
            operator_environment=dict(os.environ),
            sdk_project=project,
            sdk_binding=binding,
            consume_admission=consume,
        )

    if receiver_context is None:
        if health_poller is not None:
            (admission, _workspace), polls = health_poller(
                selected, authorization, execute
            )
        else:
            (admission, _workspace), polls = dispatch_with_worker_health_poll(
                selected,
                authorization,
                execute,
                worker_health_config=request.worker_health_config,
                worker_health_poll_seconds=request.worker_health_poll_seconds,
            )
    else:
        admission, _workspace = execute()
        polls = ()
    if len(completed) != 1 or current_plan() != plan:
        raise ValueError("retained.unit.complete-current-execution-required")
    if (
        verifying
        and verification_selection is not None
        and verification_selection.source is not None
    ):
        if len(verified_projections) != 1:
            raise ValueError("retained.unit.complete-original-verification-required")
        verification_selection.require_original_source(
            verified_projections[0],
            policy,
            admission_guard=verification_selection.source.require_current,
        )
    admission.require_current()
    pkg_tool.require_unchanged()
    tar_tool.require_current()
    if request.verification_evidence_output is not None:
        if len(original_evidence) != 1:
            raise ValueError("retained.unit.complete-original-evidence-required")
        original_evidence[0].require_budget(policy)
        write_original_verification_evidence(
            request.verification_evidence_output, original_evidence[0]
        )
    return {
        **completed[0],
        "worker_health": health,
        "worker_health_polls": list(polls),
    }, 0


__all__ = [
    "EXECUTION_PLAN_SCHEMA",
    "EXECUTION_SCHEMA",
    "RetainedUnitExecutionRequest",
    "_CANONICAL_AUTHORITY_PLAN",
    "_CanonicalRetainedAuthorityPlan",
    "_PreparedRetainedUnitExecution",
    "_worker_selection_identity",
    "current_retained_project_authority_for_request",
    "execute_retained_unit_package",
    "original_context_for_verification",
    "prepare_retained_unit_execution",
    "read_bounded_retained_json_document",
    "receive_selected_unit_packages",
    "resolve_standard_lifecycle_binding",
    "verification_selection_from_request",
    "write_original_verification_evidence",
]
