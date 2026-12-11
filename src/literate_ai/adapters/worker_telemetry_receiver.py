"""Authenticated, authorized, bounded read-only worker telemetry receiver.

Composes message authentication, current-scope authorization with atomic replay
refusal, bounded polling/coalescing, read-only live action views and native
Linux metric collection. Cannot dispatch, cancel, signal, renew leases or
modify any job's files, reservation, deadline or result.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import BinaryIO

from literate_ai.adapters.worker_telemetry_authentication import (
    TelemetryObservationCredential,
    authenticate_telemetry_request,
    read_telemetry_envelope,
    sign_telemetry_response,
)
from literate_ai.adapters.worker_telemetry_collector import (
    LinuxTelemetryCollector,
    TelemetryCollectionCancelled,
)
from literate_ai.application.worker_telemetry_authorization import (
    TelemetryScopeAuthority,
)
from literate_ai.application.worker_telemetry_live import ReadOnlyLiveActionView
from literate_ai.application.worker_telemetry_polling import TelemetryPollWindow
from literate_ai.contracts._validation import int_value
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.worker_telemetry import (
    TelemetryProgressReason,
    TelemetryScope,
    WorkerTelemetryProgress,
)
from literate_ai.contracts.worker_telemetry_observations import (
    TelemetryActionState,
    TelemetryResponseStatus,
    TelemetryStage,
    WorkerTelemetryObservation,
    WorkerTelemetryResponse,
)


class TelemetryReceiverError(ValueError):
    """Fixed safe receiver failure code without private details or paths."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _fail(reason: str) -> None:
    raise TelemetryReceiverError("worker.telemetry_receiver_" + reason)


@dataclass(slots=True)
class _InflightCollection:
    done: threading.Event = field(default_factory=threading.Event)
    status: TelemetryResponseStatus | None = None
    samples: tuple[WorkerTelemetryObservation, ...] = ()
    observed_at_ms: int = 0
    error_code: str | None = None


class WorkerTelemetryReceiver:
    """Strictly read-only worker-side telemetry request handler."""

    def __init__(
        self,
        *,
        authority: TelemetryScopeAuthority,
        poll_window: TelemetryPollWindow,
        controller_credential: TelemetryObservationCredential,
        worker_credential: TelemetryObservationCredential,
        live_view: ReadOnlyLiveActionView,
        collector: LinuxTelemetryCollector | None = None,
        wall_clock_ms=None,
        monotonic_ns=time.monotonic_ns,
        supported: bool = True,
    ) -> None:
        if type(authority) is not TelemetryScopeAuthority:
            _fail("authority_required")
        if (
            type(poll_window) is not TelemetryPollWindow
            or getattr(poll_window, "_authority", None) is not authority
        ):
            _fail("poll_window_required")
        if (
            type(controller_credential) is not TelemetryObservationCredential
            or type(worker_credential) is not TelemetryObservationCredential
        ):
            _fail("credential_required")
        if type(live_view) is not ReadOnlyLiveActionView:
            _fail("readonly_view_required")
        if type(supported) is not bool:
            _fail("supported_flag_invalid")
        if wall_clock_ms is not None and not callable(wall_clock_ms):
            _fail("clock_required")
        if not callable(monotonic_ns):
            _fail("clock_required")
        self._authority = authority
        self._poll_window = poll_window
        self._controller_credential = controller_credential
        self._worker_credential = worker_credential
        self._live_view = live_view
        self._collector = (
            LinuxTelemetryCollector(monotonic_ns=monotonic_ns)
            if collector is None
            else collector
        )
        self._wall_clock = (
            (lambda: time.time_ns() // 1_000_000)
            if wall_clock_ms is None
            else wall_clock_ms
        )
        self._monotonic_ns = monotonic_ns
        self._supported = supported
        self._seq_lock = threading.Lock()
        self._sequence = 0
        self._inflight_lock = threading.Lock()
        self._inflight: dict[int, _InflightCollection] = {}

    def __reduce_ex__(self, protocol: object) -> object:
        raise TypeError("worker.telemetry_receiver_not_serializable")

    @property
    def worker_identity(self) -> ContentIdentity:
        return self._worker_credential.principal_identity

    @property
    def observer_epoch(self) -> ContentIdentity:
        return self._live_view.observer_epoch

    @property
    def supported(self) -> bool:
        return self._supported

    def _now_ms(self) -> int:
        try:
            now = self._wall_clock()
            int_value(now, "telemetry.receiver_now")
            return now
        except Exception:
            raise TelemetryReceiverError(
                "worker.telemetry_receiver_clock_unavailable"
            ) from None

    def _next_sequence(self) -> int:
        with self._seq_lock:
            seq = self._sequence
            self._sequence += 1
            return seq

    def _get_inflight(self, collection: object) -> _InflightCollection:
        key = id(collection)
        with self._inflight_lock:
            state = self._inflight.get(key)
            if state is None:
                state = _InflightCollection()
                self._inflight[key] = state
            return state

    def _drop_inflight(self, collection: object) -> None:
        with self._inflight_lock:
            self._inflight.pop(id(collection), None)

    def _collect_samples(
        self,
        request,
        *,
        ticket,
        is_cancelled,
    ) -> tuple[TelemetryResponseStatus, tuple[WorkerTelemetryObservation, ...], int]:
        def cancelled() -> bool:
            return bool(is_cancelled()) or ticket.cancellation_requested

        if not self._supported:
            return TelemetryResponseStatus.UNSUPPORTED, (), self._now_ms()

        deadline_ns = ticket.deadline_ns
        if cancelled() or self._monotonic_ns() >= deadline_ns:
            _fail("cancelled")

        if request.scope is TelemetryScope.WORKER_AGGREGATE:
            try:
                host = self._collector.collect_host(
                    is_cancelled=cancelled, deadline_ns=deadline_ns
                )
            except TelemetryCollectionCancelled:
                _fail("cancelled")
            observed_at_ms = self._now_ms()
            sample = WorkerTelemetryObservation(
                action_identity=None,
                reservation_identity=None,
                process_start_identity=None,
                owner_epoch=self._live_view.observer_epoch,
                counter_epoch=host.counter_epoch,
                observed_at_ms=observed_at_ms,
                stage=TelemetryStage.UNKNOWN,
                state=TelemetryActionState.UNKNOWN,
                progress=WorkerTelemetryProgress(
                    reason=TelemetryProgressReason.UNSUPPORTED
                ),
                metrics=host.metrics,
                terminal_result_identity=None,
            )
            return TelemetryResponseStatus.OBSERVED, (sample,), observed_at_ms

        samples: list[WorkerTelemetryObservation] = []
        for action_identity in request.action_identities:
            if cancelled() or self._monotonic_ns() >= deadline_ns:
                _fail("cancelled")
            lookup_status, target = self._live_view.lookup_action(
                action_identity,
                worker_identity=request.worker_identity,
                registration_identity=request.registration_identity,
            )
            if lookup_status == "foreign":
                return TelemetryResponseStatus.DENIED, (), self._now_ms()
            if lookup_status != "live" or target is None:
                return TelemetryResponseStatus.UNAVAILABLE, (), self._now_ms()
            try:
                collected = self._collector.collect_action(
                    target, is_cancelled=cancelled, deadline_ns=deadline_ns
                )
            except TelemetryCollectionCancelled:
                _fail("cancelled")
            snap = target.snapshot
            # Re-verify action owner remained live and unchanged after sampling.
            recheck_status, recheck_target = self._live_view.lookup_action(
                action_identity,
                worker_identity=request.worker_identity,
                registration_identity=request.registration_identity,
            )
            if (
                recheck_status != "live"
                or recheck_target is None
                or recheck_target.snapshot.owner_epoch != snap.owner_epoch
            ):
                return TelemetryResponseStatus.UNAVAILABLE, (), self._now_ms()
            sample_observed_ms = self._now_ms()
            samples.append(
                WorkerTelemetryObservation(
                    action_identity=snap.action_identity,
                    reservation_identity=snap.reservation_identity,
                    process_start_identity=collected.process_start_identity,
                    owner_epoch=snap.owner_epoch,
                    counter_epoch=collected.counter_epoch,
                    observed_at_ms=sample_observed_ms,
                    stage=snap.stage,
                    state=snap.state,
                    progress=snap.progress,
                    metrics=collected.metrics,
                    terminal_result_identity=snap.terminal_result_identity,
                )
            )
        response_observed_ms = max(
            self._now_ms(), max((s.observed_at_ms for s in samples), default=0)
        )
        return TelemetryResponseStatus.OBSERVED, tuple(samples), response_observed_ms

    def handle_request_bytes(self, raw: bytes, *, is_cancelled=lambda: False) -> bytes:
        now_ms = self._now_ms()
        proof = authenticate_telemetry_request(
            raw, self._controller_credential, now_ms=now_ms
        )
        ticket = self._poll_window.begin(proof)
        request = proof.request
        inflight = self._get_inflight(ticket._collection)

        if ticket.is_leader:
            try:
                status, samples, observed_at_ms = self._collect_samples(
                    request, ticket=ticket, is_cancelled=is_cancelled
                )
                ticket.require_current()
                inflight.status = status
                inflight.samples = samples
                inflight.observed_at_ms = observed_at_ms
            except TelemetryReceiverError as exc:
                inflight.error_code = exc.code
                raise
            except Exception:
                inflight.error_code = "worker.telemetry_receiver_collection_failed"
                raise TelemetryReceiverError(inflight.error_code) from None
            finally:
                inflight.done.set()
                ticket.finish()
                self._drop_inflight(ticket._collection)
            return self._build_signed_response(
                request,
                status=inflight.status,
                samples=inflight.samples,
                observed_at_ms=inflight.observed_at_ms,
            )

        # Coalesced waiter: wait bounded by own deadline and cancellation only.
        while not inflight.done.is_set():
            if is_cancelled() or self._monotonic_ns() >= ticket.deadline_ns:
                ticket.release()
                _fail("cancelled")
            if ticket.cancellation_requested:
                ticket.release()
                _fail("cancelled")
            inflight.done.wait(timeout=0.01)

        if is_cancelled() or self._monotonic_ns() >= ticket.deadline_ns:
            _fail("cancelled")
        # Revalidate this participant's own current authority permit.
        self._authority.require_permit(ticket._permit)
        if inflight.error_code is not None:
            raise TelemetryReceiverError(inflight.error_code)
        assert inflight.status is not None
        return self._build_signed_response(
            request,
            status=inflight.status,
            samples=inflight.samples,
            observed_at_ms=inflight.observed_at_ms,
        )

    def _build_signed_response(
        self,
        request,
        *,
        status: TelemetryResponseStatus,
        samples: tuple[WorkerTelemetryObservation, ...],
        observed_at_ms: int,
    ) -> bytes:
        now_ms = self._now_ms()
        if not request.issued_at_ms <= now_ms < request.expires_at_ms:
            _fail("expired")
        effective_observed_ms = max(observed_at_ms, request.issued_at_ms)
        if effective_observed_ms >= request.expires_at_ms:
            _fail("expired")
        # If a coalesced sample predates this participant's request window,
        # never backdate or forge its timestamp; report UNAVAILABLE honestly.
        if status is TelemetryResponseStatus.OBSERVED and any(
            s.observed_at_ms < request.issued_at_ms for s in samples
        ):
            status = TelemetryResponseStatus.UNAVAILABLE
            samples = ()
            effective_observed_ms = now_ms
        if status is TelemetryResponseStatus.OBSERVED and any(
            s.observed_at_ms > effective_observed_ms for s in samples
        ):
            effective_observed_ms = max(s.observed_at_ms for s in samples)
            if effective_observed_ms >= request.expires_at_ms:
                _fail("expired")
        response = WorkerTelemetryResponse(
            request_identity=request.identity,
            worker_identity=request.worker_identity,
            observation_scope_identity=request.observation_scope_identity,
            observer_epoch=self._live_view.observer_epoch,
            sequence=self._next_sequence(),
            observed_at_ms=effective_observed_ms,
            expires_at_ms=request.expires_at_ms,
            status=status,
            samples=samples,
        )
        return sign_telemetry_response(response, request, self._worker_credential)

    def handle_stream(
        self,
        input_stream: BinaryIO,
        output_stream: BinaryIO,
        *,
        is_cancelled=lambda: False,
    ) -> None:
        raw = read_telemetry_envelope(input_stream, response=False)
        signed = self.handle_request_bytes(raw, is_cancelled=is_cancelled)
        output_stream.write(signed)
        output_stream.flush()
