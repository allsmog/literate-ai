"""Process-local live action owner registry with strictly read-only observation views.

Only the actual operation owner can register, transition or retire a live action.
Telemetry observers receive a read-only view that cannot dispatch, cancel, signal,
renew leases, alter clocks or publish job results, and never takes a job lock.
Parsing a historical record never creates a live owner.
"""

from __future__ import annotations

import secrets
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass

from literate_ai.application.worker_telemetry_reservations import (
    ActionReservationObservation,
    ReservationObservationError,
)
from literate_ai.contracts._validation import int_value
from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from literate_ai.contracts.worker_telemetry import (
    MAX_TELEMETRY_ACTIONS,
    TelemetryProgressReason,
    WorkerTelemetryProgress,
)
from literate_ai.contracts.worker_telemetry_observations import (
    TelemetryActionState,
    TelemetryStage,
)

_OWNER_ISSUER = object()
_VIEW_ISSUER = object()


class LiveActionTelemetryError(ValueError):
    """Fixed safe failure category without untrusted metadata or paths."""


def _fail(reason: str) -> None:
    raise LiveActionTelemetryError("worker.telemetry_live_" + reason)


def _require_identity(value: object) -> ContentIdentity:
    if not isinstance(value, ContentIdentity):
        _fail("identity_invalid")
    return value


def _validate_lifecycle_state(
    stage: TelemetryStage,
    state: TelemetryActionState,
    progress: WorkerTelemetryProgress,
    terminal_result_identity: ContentIdentity | None,
) -> None:
    if not isinstance(stage, TelemetryStage) or not isinstance(
        state, TelemetryActionState
    ):
        _fail("state_invalid")
    if not isinstance(progress, WorkerTelemetryProgress):
        _fail("progress_invalid")
    if terminal_result_identity is not None:
        _require_identity(terminal_result_identity)
    if (state is TelemetryActionState.FINISHED) != (
        terminal_result_identity is not None
    ):
        _fail("terminal_evidence_invalid")


@dataclass(frozen=True, slots=True)
class LiveActionStateSnapshot:
    """Immutable owner-supplied lifecycle metadata; closed vocabulary only."""

    action_identity: ContentIdentity
    reservation_identity: ContentIdentity
    worker_identity: ContentIdentity
    registration_identity: ContentIdentity
    owner_epoch: ContentIdentity
    fallback_process_start_identity: ContentIdentity
    stage: TelemetryStage
    state: TelemetryActionState
    progress: WorkerTelemetryProgress
    terminal_result_identity: ContentIdentity | None
    updated_at_ms: int


@dataclass(frozen=True, slots=True)
class LiveActionObservationTarget:
    """Read-only observation target detached from owner mutation handles."""

    snapshot: LiveActionStateSnapshot
    process_observations: object | None
    reservation_view: ActionReservationObservation | None


class _ActionEntry:
    __slots__ = (
        "snapshot",
        "process_observations",
        "reservation_view",
        "retired",
    )

    def __init__(
        self,
        snapshot: LiveActionStateSnapshot,
        process_observations: object | None,
        reservation_view: ActionReservationObservation | None,
    ) -> None:
        self.snapshot = snapshot
        self.process_observations = process_observations
        self.reservation_view = reservation_view
        self.retired = False


class LiveActionOwnerHandle:
    """Owner-only transition handle; never exposed to telemetry consumers."""

    __slots__ = ("_registry", "_action_identity", "_owner_epoch", "_issuer")

    def __init__(
        self,
        registry: LiveWorkerActionRegistry,
        action_identity: ContentIdentity,
        owner_epoch: ContentIdentity,
        *,
        _issuer: object,
    ) -> None:
        if _issuer is not _OWNER_ISSUER:
            _fail("owner_required")
        object.__setattr__(self, "_registry", registry)
        object.__setattr__(self, "_action_identity", action_identity)
        object.__setattr__(self, "_owner_epoch", owner_epoch)
        object.__setattr__(self, "_issuer", _issuer)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("worker.telemetry_live_owner_immutable")

    def __reduce_ex__(self, protocol: object) -> object:
        raise TypeError("worker.telemetry_live_owner_not_serializable")

    @property
    def action_identity(self) -> ContentIdentity:
        return self._action_identity

    @property
    def owner_epoch(self) -> ContentIdentity:
        return self._owner_epoch

    def transition(
        self,
        *,
        stage: TelemetryStage | None = None,
        state: TelemetryActionState | None = None,
        progress: WorkerTelemetryProgress | None = None,
        terminal_result_identity: ContentIdentity | None = None,
    ) -> LiveActionStateSnapshot:
        return self._registry._transition(
            self,
            stage=stage,
            state=state,
            progress=progress,
            terminal_result_identity=terminal_result_identity,
        )

    def mark_finished(
        self, terminal_result_identity: ContentIdentity
    ) -> LiveActionStateSnapshot:
        """Record authenticated final-result identity from the result owner."""
        _require_identity(terminal_result_identity)
        return self.transition(
            state=TelemetryActionState.FINISHED,
            terminal_result_identity=terminal_result_identity,
        )

    def mark_ended_without_terminal_evidence(self) -> LiveActionStateSnapshot:
        """Missing or stale terminal evidence remains unknown, never success."""
        return self.transition(
            state=TelemetryActionState.UNKNOWN,
            terminal_result_identity=None,
        )

    def retire(self) -> None:
        self._registry._retire(self)


class ReadOnlyLiveActionView:
    """Strictly read-only observer facade; zero mutation or job-control methods."""

    __slots__ = ("_registry", "_issuer")

    def __init__(self, registry: LiveWorkerActionRegistry, *, _issuer: object) -> None:
        if (
            _issuer is not _VIEW_ISSUER
            or type(registry) is not LiveWorkerActionRegistry
        ):
            _fail("view_invalid")
        object.__setattr__(self, "_registry", registry)
        object.__setattr__(self, "_issuer", _issuer)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("worker.telemetry_live_view_immutable")

    def __reduce_ex__(self, protocol: object) -> object:
        raise TypeError("worker.telemetry_live_view_not_serializable")

    @property
    def observer_epoch(self) -> ContentIdentity:
        return self._registry.observer_epoch

    def lookup_action(
        self,
        action_identity: ContentIdentity,
        *,
        worker_identity: ContentIdentity,
        registration_identity: ContentIdentity,
    ) -> tuple[str, LiveActionObservationTarget | None]:
        """Join an authorized selector to its live owner without job locks."""
        return self._registry._lookup_action(
            action_identity,
            worker_identity=worker_identity,
            registration_identity=registration_identity,
        )


class LiveWorkerActionRegistry:
    """Bounded process-local owner of currently executing logical actions."""

    def __init__(
        self,
        *,
        maximum_actions: int = MAX_TELEMETRY_ACTIONS,
        wall_clock_ms=None,
    ) -> None:
        int_value(
            maximum_actions,
            "telemetry.live_actions",
            minimum=1,
            maximum=MAX_TELEMETRY_ACTIONS,
        )
        if wall_clock_ms is not None and not callable(wall_clock_ms):
            _fail("clock_required")
        self._maximum = maximum_actions
        self._clock = (
            (lambda: time.time_ns() // 1_000_000)
            if wall_clock_ms is None
            else wall_clock_ms
        )
        self._lock = threading.Lock()
        self._active: dict[ContentIdentity, _ActionEntry] = {}
        self._closed = False
        self._observer_epoch = canonical_identity(
            {"original_live_observer": secrets.token_hex(32)}
        )

    def __reduce_ex__(self, protocol: object) -> object:
        raise TypeError("worker.telemetry_live_registry_not_serializable")

    @property
    def observer_epoch(self) -> ContentIdentity:
        return self._observer_epoch

    @property
    def active_count(self) -> int:
        with self._lock:
            return len(self._active)

    def read_only_view(self) -> ReadOnlyLiveActionView:
        return ReadOnlyLiveActionView(self, _issuer=_VIEW_ISSUER)

    def close(self) -> None:
        """Retire observation registry only; never stops or signals any job."""
        with self._lock:
            self._closed = True
            for entry in self._active.values():
                entry.retired = True
            self._active.clear()

    def _now_ms(self) -> int:
        try:
            now = self._clock()
            int_value(now, "telemetry.live_now")
            return now
        except Exception:
            raise LiveActionTelemetryError(
                "worker.telemetry_live_clock_unavailable"
            ) from None

    def register_action(
        self,
        action_identity: ContentIdentity,
        *,
        reservation_identity: ContentIdentity,
        worker_identity: ContentIdentity,
        registration_identity: ContentIdentity,
        stage: TelemetryStage = TelemetryStage.QUEUED,
        state: TelemetryActionState = TelemetryActionState.QUEUED,
        progress: WorkerTelemetryProgress | None = None,
        process_observations: object | None = None,
        reservation_view: ActionReservationObservation | None = None,
    ) -> LiveActionOwnerHandle:
        _require_identity(action_identity)
        _require_identity(reservation_identity)
        _require_identity(worker_identity)
        _require_identity(registration_identity)
        effective_progress = (
            WorkerTelemetryProgress(reason=TelemetryProgressReason.NOT_STARTED)
            if progress is None
            else progress
        )
        _validate_lifecycle_state(stage, state, effective_progress, None)
        if reservation_view is not None:
            if type(reservation_view) is not ActionReservationObservation:
                _fail("reservation_view_invalid")
            try:
                bound = reservation_view.require_current()
            except ReservationObservationError:
                _fail("reservation_inactive")
            if (
                bound.action_identity != action_identity
                or bound.worker_identity != worker_identity
                or bound.reservation_identity != reservation_identity
            ):
                _fail("reservation_mismatch")
        owner_epoch = canonical_identity(
            {
                "live_action_owner": secrets.token_hex(32),
                "action_identity": action_identity.uri,
            }
        )
        fallback_start = canonical_identity(
            {
                "live_action_owner_start": owner_epoch.uri,
                "reservation_identity": reservation_identity.uri,
            }
        )
        snapshot = LiveActionStateSnapshot(
            action_identity=action_identity,
            reservation_identity=reservation_identity,
            worker_identity=worker_identity,
            registration_identity=registration_identity,
            owner_epoch=owner_epoch,
            fallback_process_start_identity=fallback_start,
            stage=stage,
            state=state,
            progress=effective_progress,
            terminal_result_identity=None,
            updated_at_ms=self._now_ms(),
        )
        entry = _ActionEntry(snapshot, process_observations, reservation_view)
        with self._lock:
            if self._closed:
                _fail("closed")
            if action_identity in self._active:
                _fail("duplicate_action")
            if len(self._active) >= self._maximum:
                _fail("capacity_exceeded")
            self._active[action_identity] = entry
        return LiveActionOwnerHandle(
            self, action_identity, owner_epoch, _issuer=_OWNER_ISSUER
        )

    @contextmanager
    def track_action(
        self,
        action_identity: ContentIdentity,
        *,
        reservation_identity: ContentIdentity,
        worker_identity: ContentIdentity,
        registration_identity: ContentIdentity,
        stage: TelemetryStage = TelemetryStage.QUEUED,
        state: TelemetryActionState = TelemetryActionState.QUEUED,
        progress: WorkerTelemetryProgress | None = None,
        process_observations: object | None = None,
        reservation_view: ActionReservationObservation | None = None,
    ):
        handle = self.register_action(
            action_identity,
            reservation_identity=reservation_identity,
            worker_identity=worker_identity,
            registration_identity=registration_identity,
            stage=stage,
            state=state,
            progress=progress,
            process_observations=process_observations,
            reservation_view=reservation_view,
        )
        try:
            yield handle
        finally:
            handle.retire()

    def _transition(
        self,
        handle: LiveActionOwnerHandle,
        *,
        stage: TelemetryStage | None,
        state: TelemetryActionState | None,
        progress: WorkerTelemetryProgress | None,
        terminal_result_identity: ContentIdentity | None,
    ) -> LiveActionStateSnapshot:
        if (
            type(handle) is not LiveActionOwnerHandle
            or getattr(handle, "_issuer", None) is not _OWNER_ISSUER
            or getattr(handle, "_registry", None) is not self
        ):
            _fail("foreign_owner")
        now = self._now_ms()
        with self._lock:
            if self._closed:
                _fail("closed")
            entry = self._active.get(handle._action_identity)
            if (
                entry is None
                or entry.retired
                or entry.snapshot.owner_epoch != handle._owner_epoch
            ):
                _fail("owner_retired")
            current = entry.snapshot
            next_stage = current.stage if stage is None else stage
            next_state = current.state if state is None else state
            next_progress = current.progress if progress is None else progress
            if terminal_result_identity is not None:
                next_terminal = terminal_result_identity
            elif state is not None and state is not TelemetryActionState.FINISHED:
                next_terminal = None
            else:
                next_terminal = current.terminal_result_identity
            _validate_lifecycle_state(
                next_stage, next_state, next_progress, next_terminal
            )
            updated = LiveActionStateSnapshot(
                action_identity=current.action_identity,
                reservation_identity=current.reservation_identity,
                worker_identity=current.worker_identity,
                registration_identity=current.registration_identity,
                owner_epoch=current.owner_epoch,
                fallback_process_start_identity=current.fallback_process_start_identity,
                stage=next_stage,
                state=next_state,
                progress=next_progress,
                terminal_result_identity=next_terminal,
                updated_at_ms=now,
            )
            entry.snapshot = updated
            return updated

    def _retire(self, handle: LiveActionOwnerHandle) -> None:
        if (
            type(handle) is not LiveActionOwnerHandle
            or getattr(handle, "_issuer", None) is not _OWNER_ISSUER
            or getattr(handle, "_registry", None) is not self
        ):
            _fail("foreign_owner")
        with self._lock:
            entry = self._active.get(handle._action_identity)
            if entry is not None and entry.snapshot.owner_epoch == handle._owner_epoch:
                entry.retired = True
                del self._active[handle._action_identity]

    def _lookup_action(
        self,
        action_identity: ContentIdentity,
        *,
        worker_identity: ContentIdentity,
        registration_identity: ContentIdentity,
    ) -> tuple[str, LiveActionObservationTarget | None]:
        _require_identity(action_identity)
        _require_identity(worker_identity)
        _require_identity(registration_identity)
        with self._lock:
            if self._closed:
                return "closed", None
            entry = self._active.get(action_identity)
            if entry is None or entry.retired:
                return "missing", None
            snapshot = entry.snapshot
            process_observations = entry.process_observations
            reservation_view = entry.reservation_view
        if (
            snapshot.worker_identity != worker_identity
            or snapshot.registration_identity != registration_identity
        ):
            return "foreign", None
        # Validate any live reservation view outside the registry lock.
        if reservation_view is not None:
            try:
                bound = reservation_view.require_current()
            except ReservationObservationError:
                return "inactive", None
            if (
                bound.action_identity != action_identity
                or bound.worker_identity != worker_identity
                or bound.reservation_identity != snapshot.reservation_identity
            ):
                return "foreign", None
        return (
            "live",
            LiveActionObservationTarget(
                snapshot=snapshot,
                process_observations=process_observations,
                reservation_view=reservation_view,
            ),
        )
