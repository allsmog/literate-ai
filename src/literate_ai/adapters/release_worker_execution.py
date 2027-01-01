"""SSH remote worker checkout sync and tiered release qualification execution."""

from __future__ import annotations

import hashlib
import re
import subprocess
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from contextvars import copy_context
from pathlib import Path
from typing import Any

from literate_ai.adapters.execution_dispatch import (
    ExecutionDispatchAdapterError,
    load_execution_worker_catalog,
)
from literate_ai.adapters.live_test_selection import (
    remote_live_gate_overlay,
    try_resolve_live_test_selection,
)
from literate_ai.adapters.release_worker_checkout import (
    BUSY_CHECKOUT,
    DIRTY_CHECKOUT,
    UNSAFE_CHECKOUT,
    ReleaseWorkerCheckout,
    release_worker_origin,
)
from literate_ai.adapters.remote_transport import (
    BoundedRemoteProcessRunner,
    RemoteWorkerTransport,
    remote_execute_arguments,
)
from literate_ai.adapters.ssh_transport import SshTransportError
from literate_ai.adapters.user_assets import (
    UserAssetPathError,
    resolve_worker_config_path,
)
from literate_ai.application.project_tracker import exact_git_revision
from literate_ai.contracts import (
    ExecutionWorker,
    ExecutionWorkerKind,
    canonical_identity,
)
from literate_ai.evidence_ledger import EvidenceNode, EvidenceRun
from literate_ai.perf import PerformanceRecorder
from literate_ai.release_policy import ProjectReleaseError, ReleasePolicy
from literate_ai.release_qualification import (
    QualificationRunner,
    ReleaseQualificationError,
    coverage_cells,
    plan_qualification,
)

WORKERS_CATALOG_FILE = "workers.json"
_WORKER_SYNC_TIMEOUT_SECONDS = 1800

# Runner failures that mean "this runner cannot provide the platform", so the
# platform falls through to the next tier. A failed action never falls through.
_RUNNER_UNAVAILABLE = frozenset(
    {
        "release.worker_unreachable",
        "release.worker_revision_mismatch",
        "release.worker_sync_failed",
        "release.gate_unavailable",
    }
)


def _digest_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _select_release_workers(
    root: Path,
) -> tuple[tuple[ExecutionWorker, ...], tuple[dict[str, object], ...]]:
    """Select every SSH worker in the fleet the local target can dispatch to.

    Fails closed when the catalog is missing/invalid or declares no eligible
    worker. The declared gate command (``make release-check``) has no
    Windows-native equivalent today, so Windows SSH workers are recognized
    but excluded rather than attempted; each exclusion is returned with an
    explicit reason instead of silently vanishing from the fleet. POSIX
    workers are dispatched to in parallel, not ranked or subsetted, since
    a release gate that only some configured machines proved is incomplete
    evidence.
    """

    try:
        configured = resolve_worker_config_path(project_root=root)
        catalog = load_execution_worker_catalog(configured)
    except (ExecutionDispatchAdapterError, UserAssetPathError) as exc:
        raise ProjectReleaseError(
            "release.target_unconfigured",
            "the local target requires a configured private worker fleet "
            f"({WORKERS_CATALOG_FILE} in the user configuration root): {exc.message}",
        ) from exc
    ssh_workers = tuple(worker for worker in catalog.workers if worker.is_remote)
    if not ssh_workers:
        raise ProjectReleaseError(
            "release.target_unconfigured",
            "the local target requires at least one SSH worker declared in "
            f"{WORKERS_CATALOG_FILE}",
        )
    posix_workers = tuple(
        worker for worker in ssh_workers if worker.requirements.os_family != "windows"
    )
    excluded = tuple(
        {
            "worker_id": worker.worker_id,
            "endpoint": worker.endpoint,
            "reason": "release.windows_gate_unsupported",
        }
        for worker in ssh_workers
        if worker.requirements.os_family == "windows"
    )
    if not posix_workers:
        raise ProjectReleaseError(
            "release.target_unconfigured",
            "the local target requires at least one non-Windows SSH worker "
            f"declared in {WORKERS_CATALOG_FILE}; the declared gate has no "
            "Windows-native equivalent yet",
        )
    return posix_workers, excluded


def _redact_worker_dialog(text: str, endpoint: str | None) -> str:
    return text.replace(endpoint, "<worker-endpoint>") if endpoint else text


def _remote_live_gate_overlay(
    root: Path,
    *,
    resolve_live_selection_fn: Callable[..., Any] | None = None,
) -> dict[str, str]:
    """The live-test environment every worker gate runs with, or a release error."""

    from literate_ai.adapters.models.coding_cli import CodingCliError

    resolver = (
        try_resolve_live_test_selection
        if resolve_live_selection_fn is None
        else resolve_live_selection_fn
    )
    try:
        return remote_live_gate_overlay(
            resolver(
                project_root=root,
                ignore_environment_pins=True,
                require_opencode=True,
            )
        )
    except CodingCliError as exc:
        raise ProjectReleaseError(
            "release.live_selection_unavailable",
            f"worker release gates need a remote live-test selection: {exc}",
        ) from exc


def _sync_worker_checkout(
    root: Path,
    policy: ReleasePolicy,
    worker: ExecutionWorker,
    revision: str,
    runner: BoundedRemoteProcessRunner,
    *,
    windows: bool,
    evidence_node: EvidenceNode | None,
    git_runner: Callable[..., Any],
    remote_execute_args_fn: Callable[..., tuple[str, ...]] = remote_execute_arguments,
    remote_transport_cls: type[RemoteWorkerTransport] = RemoteWorkerTransport,
) -> ReleaseWorkerCheckout:
    """Verify ownership and transfer exactly the missing committed source."""
    assert worker.is_remote and worker.workspace is not None
    try:
        revision = exact_git_revision(revision)
        remote_origin = git_runner(
            root, "remote", "get-url", policy.remote, check=False
        ).stdout.strip()
        origin = release_worker_origin(root, remote_origin)
        identity_origin = release_worker_origin(
            root, remote_origin, include_ssh_user=True
        )
    except (OSError, ValueError) as exc:
        raise ProjectReleaseError(
            "release.worker_checkout_unsafe", "worker release provenance is invalid"
        ) from exc
    identity = canonical_identity(
        {
            "provider": policy.provider_kind,
            "repository": (policy.provider_repository or "").casefold(),
            "origin": identity_origin,
            "local_root": str(root.resolve()) if not origin else None,
        }
    ).digest
    checkout = ReleaseWorkerCheckout.create(worker.workspace, identity, windows=windows)
    if evidence_node is not None:
        evidence_node.add_pins(
            release_checkout=checkout.directory,
            checkout_identity=identity,
            checkout_reservation=checkout.token,
            checkout_state="uncertain",
        )
    timeout = min(_WORKER_SYNC_TIMEOUT_SECONDS, policy.gate_timeout_seconds)
    transcript: list[str] = []

    def remote(command: str, step: str) -> str:
        try:
            completed = runner.run(
                remote_execute_args_fn(
                    worker,
                    command,
                    timeout,
                    login_shell=not windows,
                ),
                cwd=root,
                timeout_seconds=timeout,
            )
        except SshTransportError as exc:
            transcript.append(f"{step}: {exc.message}")
            raise ProjectReleaseError(
                "release.worker_unreachable",
                f"worker {worker.worker_id!r} is unreachable: {exc.message}",
            ) from exc
        stdout = completed.stdout.decode("utf-8", errors="replace")
        stderr = completed.stderr.decode("utf-8", errors="replace")
        transcript.append(f"{step} exit={completed.returncode}\n{stdout}{stderr}")
        custody_error = {
            UNSAFE_CHECKOUT: "release.worker_checkout_unsafe",
            BUSY_CHECKOUT: "release.worker_checkout_busy",
            DIRTY_CHECKOUT: "release.worker_checkout_dirty",
        }.get(completed.returncode)
        if custody_error is not None:
            if step == "prepare" and evidence_node is not None:
                evidence_node.add_pins(checkout_state="refused")
            raise ProjectReleaseError(
                custody_error,
                f"worker {worker.worker_id!r} checkout custody requires review",
            )
        if completed.returncode:
            raise ProjectReleaseError(
                "release.worker_sync_failed",
                f"worker {worker.worker_id!r} could not {step} its release checkout",
            )
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        return lines[-1] if lines else ""

    try:
        known = remote(checkout.prepare(), "prepare")
        if known != revision:
            local_head = git_runner(root, "rev-parse", "HEAD").stdout.strip()
            if local_head != revision:
                raise ProjectReleaseError(
                    "release.check_dirty", "HEAD moved before worker sync"
                )
            exclusions = (
                (f"^{known}",)
                if re.fullmatch(r"[0-9a-f]{40,64}", known)
                and git_runner(
                    root, "cat-file", "-e", f"{known}^{{commit}}", check=False
                ).returncode
                == 0
                else ()
            )
            with tempfile.TemporaryDirectory(prefix="litai-release-sync-") as raw:
                bundle = Path(raw) / "sync.bundle"
                git_runner(
                    root, "bundle", "create", "-q", str(bundle), "HEAD", *exclusions
                )
                destination = f"{checkout.directory}/{checkout.bundle}"
                if destination.startswith(("~/", "~\\")):
                    destination = destination[2:]
                try:
                    uploaded = remote_transport_cls(worker).upload(
                        bundle,
                        destination,
                        cwd=root,
                        timeout_seconds=timeout,
                        runner=runner,
                    )
                except SshTransportError as exc:
                    raise ProjectReleaseError(
                        "release.worker_sync_failed",
                        f"worker {worker.worker_id!r} rejected the revision bundle",
                    ) from exc
                transcript.append(f"upload exit={uploaded.returncode}")
                if uploaded.returncode:
                    raise ProjectReleaseError(
                        "release.worker_sync_failed",
                        f"worker {worker.worker_id!r} rejected the revision bundle",
                    )
        observed = remote(
            checkout.apply(revision, origin, uploaded=known != revision), "check out"
        )
        if observed != revision:
            raise ProjectReleaseError(
                "release.worker_revision_mismatch",
                f"worker {worker.worker_id!r} release checkout is not at the "
                f"prepared revision {revision}",
            )
    finally:
        if evidence_node is not None:
            evidence_node.attach_text(
                "sync.log",
                _redact_worker_dialog("\n".join(transcript), worker.endpoint),
                role="sync",
            )
    if evidence_node is not None:
        evidence_node.add_pins(checkout_state="reserved")
    return checkout


def _run_release_gate_on_one_worker(
    root: Path,
    policy: ReleasePolicy,
    snapshot: dict[str, object],
    worker: ExecutionWorker,
    *,
    evidence_run: EvidenceRun | None = None,
    evidence_parent: str | None = None,
    argv: tuple[str, ...] | None = None,
    path: str | None = None,
    runner_cls: type[BoundedRemoteProcessRunner] = BoundedRemoteProcessRunner,
    remote_execute_args_fn: Callable[..., tuple[str, ...]] = remote_execute_arguments,
    live_gate_overlay_fn: Callable[[Path], dict[str, str]] = _remote_live_gate_overlay,
    sync_checkout_fn: Callable[..., ReleaseWorkerCheckout],
    failure_detail_fn: Callable[[subprocess.CompletedProcess[str]], str],
) -> dict[str, object]:
    """Run the declared gate on one POSIX worker; raise on any failure.

    Returns a per-worker record (worker id/endpoint, gate evidence, wall-clock
    duration) so a fan-out caller can aggregate several of these without
    re-running the probe/dispatch sequence per worker.
    """

    assert worker.is_remote and worker.workspace is not None
    argv = policy.gate_argv if argv is None else argv
    context = (
        evidence_run.node(
            path or f"release/target/local/{worker.worker_id}",
            operation="release.target.local.worker",
            parent=evidence_parent,
            host={"kind": "ssh", "worker_id": worker.worker_id},
            pins={
                "worker_id": worker.worker_id,
                **(
                    {"endpoint_digest": _digest_text(worker.endpoint)}
                    if worker.endpoint is not None
                    else {"worker_identity": worker.identity.uri}
                ),
                "workspace": worker.workspace,
            },
        )
        if evidence_run is not None
        else None
    )
    with context if context is not None else nullcontext() as evidence_node:
        runner = runner_cls()
        revision = str(snapshot["head"])
        # Windows OpenSSH workers have no POSIX shell; they run PowerShell.
        windows = worker.requirements.os_family == "windows"
        started = time.monotonic()
        overlay = live_gate_overlay_fn(root)
        checkout = sync_checkout_fn(
            root,
            policy,
            worker,
            revision,
            runner,
            windows=windows,
            evidence_node=(
                evidence_node if isinstance(evidence_node, EvidenceNode) else None
            ),
        )
        gate_command = checkout.gate(revision, argv, overlay)
        if isinstance(evidence_node, EvidenceNode):
            evidence_node.add_pins(checkout_state="uncertain")
        try:
            completed = runner.run(
                remote_execute_args_fn(
                    worker,
                    gate_command,
                    policy.gate_timeout_seconds,
                    login_shell=not windows,
                ),
                cwd=root,
                timeout_seconds=policy.gate_timeout_seconds,
            )
        except SshTransportError as exc:
            if isinstance(evidence_node, EvidenceNode):
                evidence_node.attach_text(
                    "gate-error.txt",
                    _redact_worker_dialog(exc.message, worker.endpoint),
                    role="gate-error",
                )
            # A gate that started and then hung or flooded its output failed;
            # only a gate that never started leaves the runner unavailable.
            gate_started = exc.code in {
                "execution.ssh_timed_out",
                "execution.ssh_output_too_large",
            }
            raise ProjectReleaseError(
                "release.gate_failed" if gate_started else "release.gate_unavailable",
                f"release gate dispatch to worker {worker.worker_id!r} failed: "
                f"{exc.message}",
            ) from exc
        stdout_text = completed.stdout.decode("utf-8", errors="replace")
        receipt = checkout.terminal_receipt
        released = completed.stderr.endswith(receipt)
        stderr = completed.stderr.removesuffix(receipt)
        stderr_text = stderr.decode("utf-8", errors="replace")
        if isinstance(evidence_node, EvidenceNode):
            evidence_node.attach_text(
                "gate-stdout.log",
                _redact_worker_dialog(stdout_text, worker.endpoint),
                role="stdout",
            )
            evidence_node.attach_text(
                "gate-stderr.log",
                _redact_worker_dialog(stderr_text, worker.endpoint),
                role="stderr",
            )
            evidence_node.add_pins(
                control_envelope_bytes=len(completed.stdout) + len(completed.stderr),
                checkout_state="released" if released else "uncertain",
            )
        if not released:
            raise ProjectReleaseError(
                "release.worker_checkout_uncertain",
                f"worker {worker.worker_id!r} did not confirm the reservation closed",
            )
        duration_ms = round((time.monotonic() - started) * 1000)
        if completed.returncode:
            raise ProjectReleaseError(
                "release.gate_failed",
                f"release gate on worker {worker.worker_id!r} failed with exit "
                f"status {completed.returncode}: "
                + failure_detail_fn(
                    subprocess.CompletedProcess(
                        gate_command, completed.returncode, stdout_text, stderr_text
                    )
                ),
            )
        return {
            "worker_id": worker.worker_id,
            "endpoint": worker.endpoint,
            "duration_ms": duration_ms,
            "evidence_node_id": (
                evidence_node.node_id
                if isinstance(evidence_node, EvidenceNode)
                else None
            ),
            "gate": {
                "argv": list(argv),
                "exit_status": completed.returncode,
                "stdout_digest": _digest_text(stdout_text),
                "stderr_digest": _digest_text(stderr_text),
            },
        }


def _run_release_gate_on_workers(
    root: Path,
    policy: ReleasePolicy,
    snapshot: dict[str, object],
    *,
    evidence_run: EvidenceRun | None = None,
    evidence_parent: str | None = None,
    select_workers_fn: Callable[
        [Path], tuple[tuple[ExecutionWorker, ...], tuple[dict[str, object], ...]]
    ] = _select_release_workers,
    run_one_worker_fn: Callable[..., dict[str, object]],
    perf_build_root_fn: Callable[[Path], Path],
) -> tuple[dict[str, object], dict[str, object]]:
    """Fan the declared gate out to every configured POSIX worker in parallel.

    Every dispatched worker must pass; the gate is only as strong as its
    weakest configured machine. Failures are reported deterministically by
    worker id so a flaky rerun always names the same first offender.
    """

    try:
        workers, excluded = select_workers_fn(root)
    except ProjectReleaseError as exc:
        if evidence_run is not None:
            context = evidence_run.node(
                "release/target/local",
                operation="release.target.local",
                parent=evidence_parent,
                pins={"target": "local"},
            )
            with context as unavailable:
                unavailable.mark_unavailable(exc.message)
        raise
    if evidence_run is not None:
        for item in excluded:
            context = evidence_run.node(
                f"release/target/local/{item['worker_id']}",
                operation="release.target.local.worker",
                parent=evidence_parent,
                host={"kind": "ssh", "worker_id": item["worker_id"]},
                pins={
                    "worker_id": item["worker_id"],
                    "endpoint_digest": _digest_text(str(item["endpoint"])),
                },
            )
            with context as evidence_node:
                evidence_node.skip(str(item["reason"]))
    recorder = PerformanceRecorder(
        build_root=perf_build_root_fn(root), project_root=root
    )

    def dispatch(worker: ExecutionWorker) -> dict[str, object]:
        with recorder.span(
            "release.check.worker",
            target_kind="worker",
            target_id=worker.worker_id,
        ):
            return run_one_worker_fn(
                root,
                policy,
                snapshot,
                worker,
                evidence_run=evidence_run,
                evidence_parent=evidence_parent,
            )

    outcomes: dict[str, dict[str, object] | ProjectReleaseError] = {}
    with ThreadPoolExecutor(max_workers=len(workers)) as executor:
        future_to_worker = {
            executor.submit(copy_context().run, dispatch, worker): worker
            for worker in workers
        }
        for future in as_completed(future_to_worker):
            worker = future_to_worker[future]
            try:
                outcomes[worker.worker_id] = future.result()
            except ProjectReleaseError as exc:
                outcomes[worker.worker_id] = exc
    failures = {
        worker_id: outcome
        for worker_id, outcome in outcomes.items()
        if isinstance(outcome, ProjectReleaseError)
    }
    if failures:
        first = failures[min(failures)]
        if evidence_run is None:
            raise first
        checkout_states = Counter(
            node.get("pins", {}).get("checkout_state", "unavailable")
            for node in evidence_run.reduced()["nodes"]
            if isinstance(node, dict)
            and node.get("operation") == "release.target.local.worker"
            and node.get("parent_id") == evidence_parent
            and node.get("state") != "skipped"
        )
        summary = ", ".join(
            f"{state}={count}" for state, count in sorted(checkout_states.items())
        )
        raise ProjectReleaseError(
            first.code,
            f"Worker evidence run {evidence_run.run_id} "
            f"records all checkout states ({summary}). {first.message}",
        ) from first
    per_worker = [outcomes[worker.worker_id] for worker in workers]
    gate = {
        "argv": list(policy.gate_argv),
        "exit_status": 0,
        "worker_count": len(per_worker),
    }
    target: dict[str, object] = {
        "kind": "local",
        "workers": per_worker,
        "excluded_workers": list(excluded),
    }
    return gate, target


def _host_platform() -> tuple[str | None, str | None] | None:
    """Probe the host running the coding CLI as a worker probe would."""

    from literate_ai.adapters.worker_capabilities import probe_worker_capabilities

    try:
        observed = probe_worker_capabilities(
            ExecutionWorker("release-host", ExecutionWorkerKind.LOCAL)
        )
    except Exception:  # noqa: BLE001 - an unprovable host is simply not a tier
        return None
    return observed.os_family, observed.cpu_architecture


def _qualification_workers(
    root: Path,
) -> tuple[tuple[ExecutionWorker, ...], tuple[dict[str, object], ...]]:
    """Every configured SSH worker, or none when no usable fleet is configured.

    Unlike the POSIX-only ``local`` target, Windows workers take part: the
    planner admits them only for actions that declare a ``windows_argv``.
    """

    try:
        catalog = load_execution_worker_catalog(
            resolve_worker_config_path(project_root=root)
        )
    except (ExecutionDispatchAdapterError, UserAssetPathError):
        return (), ()
    return (
        tuple(
            worker
            for worker in catalog.workers
            if worker.is_remote and worker.workspace is not None
        ),
        (),
    )


def _run_tiered_qualification(
    root: Path,
    policy: ReleasePolicy,
    snapshot: dict[str, object],
    *,
    evidence_run: EvidenceRun | None = None,
    evidence_parent: str | None = None,
    strict_ci_coverage_fn: Callable[[ReleasePolicy], bool],
    strict_ci_source_fn: Callable[[Path, ReleasePolicy, dict[str, object]], str],
    host_platform_fn: Callable[[], tuple[str | None, str | None] | None],
    qualification_workers_fn: Callable[
        [Path], tuple[tuple[ExecutionWorker, ...], tuple[dict[str, object], ...]]
    ],
    live_gate_overlay_fn: Callable[[Path], dict[str, str]],
    run_local_gate_fn: Callable[
        ..., tuple[subprocess.CompletedProcess[str], str | None]
    ],
    run_one_worker_fn: Callable[..., dict[str, object]],
    run_github_gate_fn: Callable[..., tuple[dict[str, object], dict[str, object]]],
    failure_detail_fn: Callable[[subprocess.CompletedProcess[str]], str],
) -> tuple[dict[str, object], dict[str, object]]:
    """Cover every required platform x action, preferring local, then workers.

    CI runs only when a platform has no left tier or the policy mandates it.
    """

    qualification = policy.qualification
    if strict_ci_coverage_fn(policy):
        strict_ci_source_fn(root, policy, snapshot)
    assert qualification is not None
    host = host_platform_fn()
    workers, excluded = qualification_workers_fn(root)
    by_id = {worker.worker_id: worker for worker in workers}
    runners = tuple(
        QualificationRunner(
            worker.worker_id,
            worker.requirements.os_family,
            worker.requirements.cpu_architecture,
        )
        for worker in workers
    )
    try:
        plan = plan_qualification(qualification, host=host, workers=runners)
    except ReleaseQualificationError as exc:
        raise ProjectReleaseError(exc.code, str(exc)) from exc
    if plan.workers:
        # Fail before any long host gate when no worker gate could start.
        live_gate_overlay_fn(root)
    covered: dict[str, dict[str, object]] = {}
    digests: list[str] = []
    runs: list[dict[str, object]] = []

    # One host run covers every required platform the host provides.
    def qualify_locally() -> tuple[list[str], list[dict[str, object]]]:
        assert host is not None
        local_digests: list[str] = []
        local_runs: list[dict[str, object]] = []
        for action in qualification.actions:
            argv = action.argv_for(host[0])
            assert argv is not None
            completed, node_id = run_local_gate_fn(
                root,
                policy,
                run=evidence_run,
                parent=evidence_parent,
                argv=argv,
                path=f"release/qualification/local/{action.name}",
            )
            if completed.returncode:
                raise ProjectReleaseError(
                    "release.gate_failed",
                    f"{action.name} failed locally with exit status "
                    f"{completed.returncode}: "
                    + failure_detail_fn(completed),
                )
            local_digests.extend(
                (_digest_text(completed.stdout), _digest_text(completed.stderr))
            )
            local_runs.append(
                {
                    "tier": "local",
                    "action": action.name,
                    "argv": list(argv),
                    "evidence_node_id": node_id,
                }
            )
        return local_digests, local_runs

    def qualify_on_workers(platform: str) -> dict[str, object] | None:
        for worker_id in plan.workers.get(platform, ()):
            worker = by_id[worker_id]
            results = []
            try:
                for action in qualification.actions:
                    results.append(
                        run_one_worker_fn(
                            root,
                            policy,
                            snapshot,
                            worker,
                            evidence_run=evidence_run,
                            evidence_parent=evidence_parent,
                            argv=action.argv_for(worker.requirements.os_family),
                            path=(
                                f"release/qualification/worker/{worker_id}/"
                                f"{action.name}"
                            ),
                        )
                    )
            except ProjectReleaseError as exc:
                if exc.code in _RUNNER_UNAVAILABLE:
                    continue
                raise
            return {"worker_id": worker_id, "results": results}
        return None

    # The host and every worker platform run concurrently; each is a separate
    # machine, so serializing them only adds wall-clock time. The host gate
    # stays on the calling thread: only the main thread receives
    # KeyboardInterrupt, which is what tears down the host gate's process tree.
    # A failure on any tier still fails the qualification, the host's first:
    # leaving the executor waits for the workers, then re-raises it.
    pending = [
        platform for platform in qualification.platforms if platform not in plan.local
    ]
    with ThreadPoolExecutor(max_workers=max(1, len(pending))) as executor:
        worker_futures = {
            platform: executor.submit(copy_context().run, qualify_on_workers, platform)
            for platform in pending
        }
        if plan.local:
            local_digests, local_runs = qualify_locally()
            digests.extend(local_digests)
            runs.extend(local_runs)
            for platform in plan.local:
                covered[platform] = {"tier": "local"}
    outcomes = {
        platform: future.result() for platform, future in worker_futures.items()
    }
    for platform in pending:
        outcome = outcomes[platform]
        if outcome is None:
            continue
        covered[platform] = {"tier": "worker", "worker_id": outcome["worker_id"]}
        for action, result in zip(
            qualification.actions, outcome["results"], strict=True
        ):
            gate = result["gate"]
            assert isinstance(gate, dict)
            digests.extend((str(gate["stdout_digest"]), str(gate["stderr_digest"])))
            runs.append(
                {
                    "tier": "worker",
                    "action": action.name,
                    "worker_id": outcome["worker_id"],
                    "argv": gate["argv"],
                    "evidence_node_id": result.get("evidence_node_id"),
                }
            )
    remaining = [
        platform for platform in qualification.platforms if platform not in covered
    ]
    ci_required = qualification.ci_mandatory or bool(remaining)
    ci: dict[str, object] | None = None
    if ci_required:
        missing = [item for item in remaining if item not in qualification.ci_platforms]
        if missing:
            raise ProjectReleaseError(
                "release.qualification_incomplete",
                "no available local host, worker or declared CI platform can "
                "provide " + ", ".join(missing),
            )
        _, ci = run_github_gate_fn(
            root,
            policy,
            snapshot,
            **(
                {"ci_platforms": tuple(remaining)}
                if strict_ci_coverage_fn(policy)
                else {}
            ),
        )
        if strict_ci_coverage_fn(policy):
            ci["coverage"] = ci.pop("ci")["coverage"]
        for platform in remaining:
            covered[platform] = {"tier": "ci", "run_id": ci.get("run_id")}
    try:
        cells = coverage_cells(qualification, covered)
    except ReleaseQualificationError as exc:
        raise ProjectReleaseError(exc.code, str(exc)) from exc
    gate = {
        "argv": list(policy.gate_argv),
        "exit_status": 0,
        # Aggregate of every left-tier run's output digests, in run order.
        "stdout_digest": canonical_identity(digests).uri,
        "stderr_digest": canonical_identity(
            [item["evidence_node_id"] for item in runs]
        ).uri,
    }
    target: dict[str, object] = {
        "kind": "tiered",
        "qualification_identity": qualification.identity,
        "host_platform": None if host is None else list(host),
        "ci_required": ci_required,
        "coverage": cells,
        "runs": runs,
        "excluded_workers": list(excluded),
        "ci": ci,
    }
    return gate, target


__all__ = [
    "WORKERS_CATALOG_FILE",
    "_RUNNER_UNAVAILABLE",
    "_WORKER_SYNC_TIMEOUT_SECONDS",
    "_host_platform",
    "_qualification_workers",
    "_redact_worker_dialog",
    "_remote_live_gate_overlay",
    "_run_release_gate_on_one_worker",
    "_run_release_gate_on_workers",
    "_run_tiered_qualification",
    "_select_release_workers",
    "_sync_worker_checkout",
]
