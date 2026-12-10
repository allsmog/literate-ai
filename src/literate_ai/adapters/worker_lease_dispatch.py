"""Durable, single-attempt admission for an exact managed SSH registration."""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from literate_ai.contracts import (
    DispatchResultStatus,
    ExecutionDispatchResult,
    ExecutionWorkerKind,
    LifecycleDispatchAction,
)
from literate_ai.contracts._validation import contract_fields
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.remote_evidence import RemoteEvidenceCustodyReceipt

from .builders._process import bounded_process_cleanup_wait_seconds
from .execution_dispatch import ExecutionDispatchAdapterError
from .ssh_execution import SshLifecycleRequestHandler
from .worker_lease_management import (
    JOURNAL_SCHEMA,
    REQUEST_SCHEMA,
    _configuration,
    _expiry,
    _lease_lock,
    _unregister_owned,
    manage_lease,
)
from .worker_provisioning import (
    LIMIT,
    operation_path,
    read_record,
    refuse,
    registered_worker,
    write_private,
)
from .worker_registry import read_registry

SCHEMA = "literate-ai/worker-lease-dispatch@1"
_TERMINAL_STATUSES = frozenset(status.value for status in DispatchResultStatus)


def _validate_terminal_outcome(value: object, dispatch: dict) -> None:
    if not isinstance(value, dict):
        refuse("dispatch_invalid", "Terminal outcome must be a JSON object.")
    expected_keys = {
        "result_identity",
        "status",
        "exit_status",
        "custody_receipt_identity",
        "evidence_manifest_identity",
        "evidence_reference_identity",
    }
    if set(value) != expected_keys:
        refuse("dispatch_invalid", "Terminal outcome has unexpected fields.")
    if dispatch["state"] not in ("complete", "released"):
        refuse(
            "dispatch_invalid",
            "Terminal outcome requires a completed or released dispatch.",
        )
    ContentIdentity.parse_uri(value["result_identity"])
    if value["status"] not in _TERMINAL_STATUSES:
        refuse("dispatch_invalid", "Terminal outcome status is invalid.")
    exit_status = value["exit_status"]
    if exit_status is not None and (type(exit_status) is not int):
        refuse(
            "dispatch_invalid", "Terminal outcome exit_status must be an int or null."
        )
    for field in (
        "custody_receipt_identity",
        "evidence_manifest_identity",
        "evidence_reference_identity",
    ):
        item = value[field]
        if item is not None:
            ContentIdentity.parse_uri(item)
    if (
        "custody_receipt_identity" in dispatch
        and value["custody_receipt_identity"] != dispatch["custody_receipt_identity"]
    ):
        refuse(
            "dispatch_invalid",
            "Terminal outcome custody receipt disagrees with dispatch custody.",
        )


class AdmittedLeaseDispatch:
    """Active lease-bound dispatch handle carrying its monotonic deadline."""

    __slots__ = (
        "deadline_monotonic",
        "_request_identity",
        "_worker_identity",
        "custody_receipt_identity",
        "terminal_outcome",
        "_release_callback",
        "attempt",
    )

    def __init__(
        self,
        *,
        deadline_monotonic: float,
        request_identity: ContentIdentity,
        worker_identity: ContentIdentity,
        attempt: str,
        release_callback: Callable[[], dict] | None = None,
    ) -> None:
        self.deadline_monotonic = deadline_monotonic
        self._request_identity = request_identity
        self._worker_identity = worker_identity
        self.attempt = attempt
        self.custody_receipt_identity: str | None = None
        self.terminal_outcome: dict[str, object] | None = None
        self._release_callback = release_callback

    def record_custody_receipt(self, receipt: RemoteEvidenceCustodyReceipt) -> None:
        if (
            not isinstance(receipt, RemoteEvidenceCustodyReceipt)
            or receipt.request_identity != self._request_identity
            or receipt.worker_identity != self._worker_identity
        ):
            refuse(
                "custody_invalid",
                "Verified custody receipt must bind the admitted worker and request.",
            )
        self.custody_receipt_identity = receipt.identity.uri

    def record_terminal_outcome(self, result: ExecutionDispatchResult) -> None:
        if (
            not isinstance(result, ExecutionDispatchResult)
            or result.request_identity != self._request_identity
            or result.worker_identity != self._worker_identity
        ):
            refuse(
                "custody_invalid",
                "Terminal dispatch outcome must bind the admitted worker and request.",
            )
        if result.custody_receipt is not None:
            self.record_custody_receipt(result.custody_receipt)
        self.terminal_outcome = {
            "result_identity": result.identity.uri,
            "status": result.status.value,
            "exit_status": result.exit_status,
            "custody_receipt_identity": (
                None
                if result.custody_receipt is None
                else result.custody_receipt.identity.uri
            ),
            "evidence_manifest_identity": (
                None
                if result.evidence_manifest is None
                else result.evidence_manifest.identity.uri
            ),
            "evidence_reference_identity": (
                None
                if result.evidence_reference is None
                else result.evidence_reference.identity.uri
            ),
        }

    def complete_release(self) -> dict:
        if self._release_callback is None:
            refuse(
                "release_not_requested",
                "Terminal release was not opted into for this dispatch.",
            )
        return self._release_callback()


def validate_saved_dispatch(record):
    dispatch = contract_fields(
        record["dispatch"],
        path="WorkerLeaseDispatch",
        schema_uri=SCHEMA,
        required=frozenset(
            {
                "attempt",
                "request_identity",
                "worker_identity",
                "deadline_at",
                "state",
                "cancellation_requested",
            }
        ),
        optional=frozenset({"custody_receipt_identity", "terminal_outcome"}),
    )
    attempt = dispatch["attempt"]
    if (
        record.get("managed") is not True
        or type(attempt) is not str
        or len(attempt) != 64
        or any(c not in "0123456789abcdef" for c in attempt)
        or dispatch["state"]
        not in ("active", "not-started", "complete", "uncertain", "released")
        or type(dispatch["cancellation_requested"]) is not bool
        or dispatch["worker_identity"] != registered_worker(record).identity.uri
        or (dispatch["state"] == "released" and record["status"] != "released")
    ):
        refuse("dispatch_invalid", "Managed dispatch does not bind its allocation.")
    ContentIdentity.parse_uri(dispatch["request_identity"])
    if "custody_receipt_identity" in dispatch:
        if dispatch["state"] not in ("complete", "released"):
            refuse(
                "dispatch_invalid",
                "Custody receipt identity requires a completed or released dispatch.",
            )
        ContentIdentity.parse_uri(dispatch["custody_receipt_identity"])
    if "terminal_outcome" in dispatch:
        _validate_terminal_outcome(dispatch["terminal_outcome"], dispatch)
    _expiry(dispatch["deadline_at"])


def release_dispatch(record, cancel_attempt):
    """Drain by default; cancellation must name the actual outstanding attempt."""
    dispatch = record.get("dispatch")
    if record["status"] == "released":
        if cancel_attempt is not None and (
            dispatch is None
            or not dispatch["cancellation_requested"]
            or cancel_attempt != dispatch["attempt"]
        ):
            refuse("dispatch_changed", "Cancellation must name the cancelled attempt.")
        return False
    outstanding = dispatch is not None and dispatch["state"] in (
        "active",
        "uncertain",
    )
    if cancel_attempt is not None:
        if not outstanding or cancel_attempt != dispatch["attempt"]:
            refuse("dispatch_changed", "Cancellation must name the current attempt.")
        dispatch["cancellation_requested"] = True
    return outstanding and not dispatch["cancellation_requested"]


def _available(record, worker):
    if record["status"] != "registered" or registered_worker(record) != worker:
        refuse("lease_unavailable", "Dispatch requires its exact registered lease.")
    dispatch = record.get("dispatch")
    if dispatch is not None and dispatch["state"] in ("active", "uncertain"):
        refuse(
            "dispatch_outstanding",
            "An active or interrupted attempt remains; inspect status and drain "
            "or explicitly cancel that attempt before releasing its lease.",
        )
    if worker not in read_registry(Path(record["catalog_path"])).workers:
        refuse("registration_changed", "Managed worker registration changed.")


def _release_request(record: dict) -> dict:
    previous = record.get("management")
    existing = previous["release_request"] if previous else None
    if existing is not None:
        return existing
    return {
        "schema": REQUEST_SCHEMA,
        "operation": "release",
        "nonce": secrets.token_hex(32),
        "provision_request_identity": record["request_identity"],
        "request_id": record["request"]["request_id"],
        "worker_id": record["request"]["worker_id"],
        "lease_id": record["response"]["lease_id"] if record["response"] else None,
    }


def _require_terminal_release_eligibility(worker, request) -> None:
    if request.action is not LifecycleDispatchAction.RUN:
        raise ExecutionDispatchAdapterError(
            "execution.release_requires_run",
            "terminal worker release is only supported for RUN dispatches",
        )
    if (
        worker.kind is not ExecutionWorkerKind.SSH
        or worker.provisioning_identity is None
    ):
        raise ExecutionDispatchAdapterError(
            "execution.release_requires_managed_ssh",
            "terminal worker release requires a selected managed SSH worker allocation",
        )


@contextmanager
def admitted_lease_dispatch(
    config_path,
    state,
    worker,
    request,
    environment,
    *,
    release_after_run: bool = False,
    deadline_monotonic: float | None = None,
):
    """No timeout or controller crash silently forgets a possibly running job."""
    if release_after_run:
        _require_terminal_release_eligibility(worker, request)
    path = operation_path(state, worker.worker_id)
    lock = path.with_suffix(".lock")
    started, observed_at = time.monotonic(), datetime.now(UTC)
    ssh_cleanup_seconds = SshLifecycleRequestHandler.cleanup_wait_seconds()
    provider_cleanup_seconds = bounded_process_cleanup_wait_seconds(has_stdin=True)
    reserved_seconds = request.timeout_seconds + ssh_cleanup_seconds
    effective_deadline = deadline_monotonic

    def current_time():
        # A backward wall-clock step during lookup/execution cannot extend TTL.
        return max(
            datetime.now(UTC),
            observed_at + timedelta(seconds=time.monotonic() - started),
        )

    with _lease_lock(lock, effective_deadline):
        initial_record = read_record(path)
        _available(initial_record, worker)
        if release_after_run:
            config, _child = _configuration(config_path, environment, initial_record)
            if effective_deadline is None:
                # One absolute opt-in deadline covering observation, execution,
                # cleanup waits, locks, and terminal provider release.
                effective_deadline = (
                    started
                    + reserved_seconds
                    + 2 * (config.timeout_seconds + provider_cleanup_seconds)
                )
    # This is lookup only, never allocation. A second locked admission checks
    # concurrent observation, release or dispatch after the provider reply.
    manage_lease(
        config_path,
        state,
        worker.worker_id,
        environment,
        operation="observe",
        deadline_monotonic=effective_deadline,
    )
    with _lease_lock(lock, effective_deadline):
        record = read_record(path)
        _available(record, worker)
        _configuration(config_path, environment, record)
        management = record.get("management")
        response = management["response"] if management else None
        deadline = current_time() + timedelta(seconds=reserved_seconds)
        if (
            management is None
            or management["state"] != "complete"
            or response["status"] != "ready"
            or management["release_request"] is not None
            or _expiry(response["expires_at"]) <= deadline
        ):
            refuse(
                "lease_deadline_insufficient",
                "An observed ready lease must cover the whole job and termination.",
            )
        attempt = secrets.token_hex(32)
        record["dispatch"] = dict(
            schema=SCHEMA,
            attempt=attempt,
            request_identity=request.identity.uri,
            worker_identity=worker.identity.uri,
            deadline_at=response["expires_at"],
            state="active",
            cancellation_requested=False,
        )
        write_private(path, record, limit=3 * LIMIT)
        expires_at = _expiry(response["expires_at"])
        # fsync/publication is outside the handler's execution deadline. Never
        # start its fresh whole timeout if that work consumed the lease headroom.
        now_monotonic = time.monotonic()
        execution_deadline = now_monotonic + request.timeout_seconds
        if effective_deadline is not None:
            if effective_deadline <= now_monotonic:
                record["dispatch"]["state"] = "not-started"
                write_private(path, record, limit=3 * LIMIT)
                refuse(
                    "deadline_exceeded",
                    "Opt-in release deadline expired before launch.",
                )
            execution_deadline = min(execution_deadline, effective_deadline)
        deadline = current_time() + timedelta(seconds=reserved_seconds)
        if deadline >= expires_at:
            record["dispatch"]["state"] = "not-started"
            write_private(path, record, limit=3 * LIMIT)
            refuse(
                "lease_deadline_insufficient",
                "Lease headroom was consumed before launch.",
            )

    def _complete_terminal_release() -> dict:
        released = manage_lease(
            config_path,
            state,
            worker.worker_id,
            environment,
            operation="release",
            deadline_monotonic=effective_deadline,
            expected_attempt=attempt,
        )
        if released["status"] != "released":
            refuse(
                "release_incomplete",
                "Provider did not confirm terminal release; release intent and "
                "custody references remain saved for explicit recovery.",
            )
        return released

    lease = AdmittedLeaseDispatch(
        deadline_monotonic=execution_deadline,
        request_identity=request.identity,
        worker_identity=worker.identity,
        attempt=attempt,
        release_callback=_complete_terminal_release if release_after_run else None,
    )
    complete = False
    try:
        yield lease
        if current_time() >= min(deadline, expires_at):
            refuse(
                "dispatch_deadline_exceeded",
                "Managed dispatch exceeded its lease deadline.",
            )
        if effective_deadline is not None and time.monotonic() >= effective_deadline:
            refuse(
                "deadline_exceeded",
                "Opt-in release deadline expired before committing release intent.",
            )
        complete = True
    finally:
        with _lease_lock(lock, effective_deadline if complete else None):
            record = read_record(path)
            dispatch = record.get("dispatch")
            if dispatch is None or dispatch["attempt"] != attempt:
                refuse("dispatch_changed", "Admitted dispatch record changed.")
            if record["status"] == "released" or dispatch["cancellation_requested"]:
                if complete:
                    refuse(
                        "dispatch_cancelled",
                        "Lease cancellation invalidated this attempt.",
                    )
            else:
                dispatch["state"] = "complete" if complete else "uncertain"
                if complete and lease.custody_receipt_identity is not None:
                    dispatch["custody_receipt_identity"] = (
                        lease.custody_receipt_identity
                    )
                if complete and release_after_run:
                    if lease.terminal_outcome is not None:
                        dispatch["terminal_outcome"] = lease.terminal_outcome
                    release_request = _release_request(record)
                    record["status"] = "releasing"
                    record["management"] = {
                        "schema": JOURNAL_SCHEMA,
                        "state": "pending",
                        "request": release_request,
                        "response": None,
                        "release_request": release_request,
                    }
                    write_private(path, record, limit=3 * LIMIT)
                    _unregister_owned(record)
                else:
                    write_private(path, record, limit=3 * LIMIT)
