"""Authenticated read-only telemetry client over existing command and SSH transport.

Reuses the configured action transport without opening a listener, discovering
credentials, bypassing configured routes or launching jobs. Enforces controller
authentication, sequence/epoch monotonicity, bounded payloads and explicit
unsupported-worker negotiation, plus a downstream-shaped bounded consumer.
"""

from __future__ import annotations

import os
import secrets
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path

from literate_ai.adapters.action_command_dispatch import command_worker_environment
from literate_ai.adapters.action_dispatch_wire import (
    ActionDispatchDeadline,
    ActionWireError,
)
from literate_ai.adapters.action_observation_failure import observation_failure_message
from literate_ai.adapters.action_transport import (
    action_receiver_command,
    supports_action_transport,
)
from literate_ai.adapters.builders._errors import BuildError
from literate_ai.adapters.builders._process import run_bounded_process
from literate_ai.adapters.worker_telemetry_authentication import (
    TelemetryAuthenticationError,
    TelemetryObservationCredential,
    authenticate_telemetry_response,
    sign_telemetry_request,
)
from literate_ai.adapters.worker_telemetry_wire import TelemetryWireError
from literate_ai.contracts._validation import int_value
from literate_ai.contracts.execution_dispatch import (
    ExecutionWorker,
    ExecutionWorkerCatalog,
)
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.worker_telemetry import (
    MAX_TELEMETRY_ACTIONS,
    MAX_TELEMETRY_REQUEST_MS,
    MAX_TELEMETRY_RESPONSE_BYTES,
    MAX_TELEMETRY_SAMPLE_BYTES,
    TelemetryMeasurementScope,
    TelemetryMetricName,
    TelemetryMetricStatus,
    TelemetryScope,
    WorkerTelemetryProgress,
    WorkerTelemetryRequest,
)
from literate_ai.contracts.worker_telemetry_observations import (
    TelemetryActionState,
    TelemetryResponseStatus,
    TelemetryStage,
    WorkerTelemetryResponse,
)

TELEMETRY_OBSERVATION_PROTOCOL = "literate-ai/worker-telemetry@1"
_MAX_CONSUMER_FRAMES = 64


class TelemetryTransportError(ValueError):
    """Fixed safe controller-side transport error code without private details."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class TelemetrySupportStatus(StrEnum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"


def _fail(code: str) -> None:
    raise TelemetryTransportError(code)


def _classify_refusal(stdout: bytes, stderr: bytes) -> str:
    message = observation_failure_message(stdout)
    if message is not None:
        if "action_telemetry.unsupported" in message:
            return "worker.telemetry_unsupported"
        if "action_telemetry.polling_rate_excess" in message:
            return "worker.telemetry_rate_excess"
        if "action_telemetry.auth_failed" in message:
            return "worker.telemetry_auth_failed"
        if "action_telemetry.authorization_denied" in message:
            return "worker.telemetry_authorization_denied"
        if "action_telemetry.worker_mismatch" in message:
            return "worker.telemetry_worker_mismatch"
        if "action_telemetry.polling_refused" in message:
            return "worker.telemetry_polling_refused"
        if "action_telemetry.unavailable" in message:
            return "worker.telemetry_unavailable"
    # Legacy receivers that predate --observe-telemetry exit with argparse error.
    if b"--observe-telemetry" in stderr and (
        b"unrecognized arguments" in stderr or b"invalid choice" in stderr
    ):
        return "worker.telemetry_unsupported"
    return "worker.telemetry_transport_failed"


class WorkerTelemetryClient:
    """Controller-side authenticated polling client over existing worker transport."""

    def __init__(
        self,
        worker: ExecutionWorker,
        catalog: ExecutionWorkerCatalog,
        *,
        controller_identity: ContentIdentity,
        registration_identity: ContentIdentity,
        observation_scope_identity: ContentIdentity,
        controller_credential: TelemetryObservationCredential,
        worker_credential: TelemetryObservationCredential,
        cwd: Path,
        environment: Mapping[str, str] | None = None,
        wall_clock_ms: Callable[[], int] | None = None,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
        runner=run_bounded_process,
    ) -> None:
        if not isinstance(worker, ExecutionWorker) or not isinstance(
            catalog, ExecutionWorkerCatalog
        ):
            _fail("worker.telemetry_transport_config_invalid")
        if (
            not supports_action_transport(worker)
            or catalog.worker(worker.worker_id).identity != worker.identity
        ):
            _fail("worker.telemetry_transport_not_declared")
        for identity in (
            controller_identity,
            registration_identity,
            observation_scope_identity,
        ):
            if not isinstance(identity, ContentIdentity):
                _fail("worker.telemetry_transport_identity_invalid")
        if (
            type(controller_credential) is not TelemetryObservationCredential
            or type(worker_credential) is not TelemetryObservationCredential
            or controller_credential.principal_identity != controller_identity
            or worker_credential.principal_identity != worker.identity
        ):
            _fail("worker.telemetry_transport_credential_invalid")
        path = Path(cwd)
        if path.is_symlink() or not path.is_dir():
            _fail("worker.telemetry_transport_cwd_invalid")
        if wall_clock_ms is not None and not callable(wall_clock_ms):
            _fail("worker.telemetry_transport_clock_invalid")
        if not callable(monotonic_ns) or not callable(runner):
            _fail("worker.telemetry_transport_runner_invalid")
        self._worker = worker
        self._catalog = catalog
        self._controller_identity = controller_identity
        self._registration_identity = registration_identity
        self._observation_scope_identity = observation_scope_identity
        self._controller_credential = controller_credential
        self._worker_credential = worker_credential
        self._cwd = path.resolve(strict=True)
        self._environment = dict(os.environ if environment is None else environment)
        self._wall_clock = (
            (lambda: time.time_ns() // 1_000_000)
            if wall_clock_ms is None
            else wall_clock_ms
        )
        self._monotonic_ns = monotonic_ns
        self._runner = runner
        self._lock = threading.Lock()
        self._last_observer_epoch: ContentIdentity | None = None
        self._last_sequence: int | None = None
        self._action_baselines: dict[
            ContentIdentity,
            tuple[ContentIdentity, ContentIdentity, dict[TelemetryMetricName, int]],
        ] = {}
        self._host_baseline: (
            tuple[ContentIdentity, ContentIdentity, dict[TelemetryMetricName, int]]
            | None
        ) = None

    def _now_ms(self) -> int:
        try:
            now = self._wall_clock()
            int_value(now, "telemetry.client_now")
            return now
        except Exception:
            raise TelemetryTransportError(
                "worker.telemetry_clock_unavailable"
            ) from None

    def _verify_monotonicity(self, response: WorkerTelemetryResponse) -> None:
        with self._lock:
            if (
                self._last_observer_epoch == response.observer_epoch
                and self._last_sequence is not None
                and response.sequence <= self._last_sequence
            ):
                _fail("worker.telemetry_sequence_replayed")

            pending_actions: dict[
                ContentIdentity,
                tuple[ContentIdentity, ContentIdentity, dict[TelemetryMetricName, int]],
            ] = {}
            pending_host = self._host_baseline

            for sample in response.samples:
                measured = {
                    m.name: m.value
                    for m in sample.metrics
                    if m.cumulative
                    and m.status is TelemetryMetricStatus.MEASURED
                    and m.value is not None
                }
                if sample.action_identity is None:
                    if pending_host is not None and (
                        pending_host[0] == sample.owner_epoch
                        and pending_host[1] == sample.counter_epoch
                    ):
                        for name, value in measured.items():
                            prior = pending_host[2].get(name)
                            if prior is not None and value < prior:
                                _fail("worker.telemetry_counter_regressed")
                        merged = dict(pending_host[2])
                        merged.update(measured)
                        pending_host = (
                            sample.owner_epoch,
                            sample.counter_epoch,
                            merged,
                        )
                    else:
                        pending_host = (
                            sample.owner_epoch,
                            sample.counter_epoch,
                            measured,
                        )
                else:
                    existing = self._action_baselines.get(sample.action_identity)
                    if existing is not None and (
                        existing[0] == sample.owner_epoch
                        and existing[1] == sample.counter_epoch
                    ):
                        for name, value in measured.items():
                            prior = existing[2].get(name)
                            if prior is not None and value < prior:
                                _fail("worker.telemetry_counter_regressed")
                        merged = dict(existing[2])
                        merged.update(measured)
                        pending_actions[sample.action_identity] = (
                            sample.owner_epoch,
                            sample.counter_epoch,
                            merged,
                        )
                    else:
                        pending_actions[sample.action_identity] = (
                            sample.owner_epoch,
                            sample.counter_epoch,
                            measured,
                        )

            # Commit only after the entire batch passes monotonicity checks.
            self._last_observer_epoch = response.observer_epoch
            self._last_sequence = response.sequence
            self._host_baseline = pending_host
            for action_id, baseline in pending_actions.items():
                if (
                    action_id not in self._action_baselines
                    and len(self._action_baselines) >= MAX_TELEMETRY_ACTIONS
                ):
                    oldest = next(iter(self._action_baselines))
                    del self._action_baselines[oldest]
                self._action_baselines[action_id] = baseline

    def _exchange(
        self,
        scope: TelemetryScope,
        action_identities: tuple[ContentIdentity, ...],
        *,
        timeout_ms: int = 5_000,
        cancel_event: threading.Event | None = None,
    ) -> WorkerTelemetryResponse:
        int_value(
            timeout_ms,
            "telemetry.client_timeout_ms",
            minimum=1,
            maximum=MAX_TELEMETRY_REQUEST_MS,
        )
        if cancel_event is not None and cancel_event.is_set():
            _fail("worker.telemetry_transport_cancelled")

        issued_at_ms = self._now_ms()
        request = WorkerTelemetryRequest(
            controller_identity=self._controller_identity,
            catalog_identity=self._catalog.identity,
            registration_identity=self._registration_identity,
            worker_identity=self._worker.identity,
            observation_scope_identity=self._observation_scope_identity,
            nonce=secrets.token_hex(32),
            issued_at_ms=issued_at_ms,
            expires_at_ms=issued_at_ms + timeout_ms,
            scope=scope,
            action_identities=action_identities,
        )
        signed_request = sign_telemetry_request(request, self._controller_credential)
        deadline = ActionDispatchDeadline(
            datetime.now(UTC) + timedelta(milliseconds=timeout_ms)
        )
        deadline_ns = self._monotonic_ns() + timeout_ms * 1_000_000

        def interrupt() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise TelemetryTransportError("worker.telemetry_transport_cancelled")
            if self._monotonic_ns() >= deadline_ns:
                raise TelemetryTransportError("worker.telemetry_transport_expired")
            deadline.remaining()

        try:
            bindings = command_worker_environment(
                self._worker,
                self._environment,
                protocol=TELEMETRY_OBSERVATION_PROTOCOL,
            )
            with tempfile.TemporaryDirectory(prefix="litai-telemetry-") as directory:
                argv = action_receiver_command(
                    self._worker, deadline, mode="--observe-telemetry"
                )
                stdin: bytes | None = signed_request
                if "{request_file}" in argv:
                    request_file = Path(directory) / "telemetry-request.bin"
                    request_file.write_bytes(signed_request)
                    request_file.chmod(0o600)
                    argv = tuple(
                        str(request_file) if item == "{request_file}" else item
                        for item in argv
                    )
                    stdin = None
                completed = self._runner(
                    argv,
                    cwd=self._cwd,
                    environment=bindings,
                    timeout_seconds=max(0.05, timeout_ms / 1000.0),
                    input_bytes=stdin,
                    input_limit_bytes=MAX_TELEMETRY_SAMPLE_BYTES,
                    stdout_limit_bytes=MAX_TELEMETRY_RESPONSE_BYTES,
                    stderr_limit_bytes=4096,
                    interrupt_guard=interrupt,
                    terminate_descendants=True,
                    poll_interval_seconds=0.05,
                    error_prefix="worker_telemetry",
                    trace=False,
                )
        except TelemetryTransportError:
            raise
        except ActionWireError as exc:
            raise TelemetryTransportError(
                "worker.telemetry_transport_expired"
                if "expired" in exc.code
                else "worker.telemetry_transport_failed"
            ) from None
        except BuildError as exc:
            code = {
                "worker_telemetry_timeout": "worker.telemetry_transport_expired",
                "worker_telemetry_output_limit": "worker.telemetry_response_oversized",
            }.get(exc.code, "worker.telemetry_transport_failed")
            raise TelemetryTransportError(code) from None
        except OSError:
            raise TelemetryTransportError("worker.telemetry_transport_failed") from None

        if cancel_event is not None and cancel_event.is_set():
            _fail("worker.telemetry_transport_cancelled")

        if completed.returncode != 0:
            _fail(_classify_refusal(completed.stdout, completed.stderr))

        try:
            response = authenticate_telemetry_response(
                completed.stdout,
                request,
                self._worker_credential,
                now_ms=self._now_ms(),
            )
        except (TelemetryAuthenticationError, TelemetryWireError, ValueError):
            raise TelemetryTransportError(
                "worker.telemetry_response_untrusted"
            ) from None

        self._verify_monotonicity(response)
        return response

    def poll_actions(
        self,
        action_identities: Sequence[ContentIdentity],
        *,
        timeout_ms: int = 5_000,
        cancel_event: threading.Event | None = None,
    ) -> WorkerTelemetryResponse:
        if not action_identities or len(action_identities) > MAX_TELEMETRY_ACTIONS:
            _fail("worker.telemetry_actions_invalid")
        if any(not isinstance(item, ContentIdentity) for item in action_identities):
            _fail("worker.telemetry_actions_invalid")
        ordered = tuple(sorted(set(action_identities), key=lambda item: item.uri))
        if len(ordered) != len(action_identities):
            _fail("worker.telemetry_actions_invalid")
        return self._exchange(
            TelemetryScope.ACTIONS,
            ordered,
            timeout_ms=timeout_ms,
            cancel_event=cancel_event,
        )

    def poll_worker_aggregate(
        self,
        *,
        timeout_ms: int = 5_000,
        cancel_event: threading.Event | None = None,
    ) -> WorkerTelemetryResponse:
        return self._exchange(
            TelemetryScope.WORKER_AGGREGATE,
            (),
            timeout_ms=timeout_ms,
            cancel_event=cancel_event,
        )

    def probe_support(
        self,
        *,
        action_identities: Sequence[ContentIdentity] = (),
        timeout_ms: int = 5_000,
        cancel_event: threading.Event | None = None,
    ) -> TelemetrySupportStatus:
        """Explicitly negotiate telemetry support without fabricating zero activity."""
        try:
            response = (
                self.poll_actions(
                    action_identities, timeout_ms=timeout_ms, cancel_event=cancel_event
                )
                if action_identities
                else self.poll_worker_aggregate(
                    timeout_ms=timeout_ms, cancel_event=cancel_event
                )
            )
        except TelemetryTransportError as exc:
            if exc.code == "worker.telemetry_unsupported":
                return TelemetrySupportStatus.UNSUPPORTED
            if exc.code == "worker.telemetry_authorization_denied":
                return TelemetrySupportStatus.SUPPORTED
            raise
        if response.status is TelemetryResponseStatus.UNSUPPORTED:
            return TelemetrySupportStatus.UNSUPPORTED
        return TelemetrySupportStatus.SUPPORTED


@dataclass(frozen=True, slots=True)
class TelemetryMetricDelta:
    name: TelemetryMetricName
    scope: TelemetryMeasurementScope
    status: TelemetryMetricStatus
    value: int | None
    delta: int | None
    unit: str
    cumulative: bool


@dataclass(frozen=True, slots=True)
class TelemetryConsumerSample:
    action_identity: ContentIdentity | None
    reservation_identity: ContentIdentity | None
    process_start_identity: ContentIdentity | None
    owner_epoch: ContentIdentity
    counter_epoch: ContentIdentity
    observed_at_ms: int
    stage: TelemetryStage
    state: TelemetryActionState
    progress: WorkerTelemetryProgress
    terminal_result_identity: ContentIdentity | None
    metrics: tuple[TelemetryMetricDelta, ...]


@dataclass(frozen=True, slots=True)
class TelemetryConsumerFrame:
    worker_identity: ContentIdentity
    observer_epoch: ContentIdentity
    sequence: int
    observed_at_ms: int
    status: TelemetryResponseStatus
    samples: tuple[TelemetryConsumerSample, ...]


class BoundedTelemetryFeedConsumer:
    """Downstream-shaped strictly read-only consumer with bounded display history."""

    def __init__(self, *, maximum_frames: int = 16) -> None:
        int_value(
            maximum_frames,
            "telemetry.consumer_frames",
            minimum=1,
            maximum=_MAX_CONSUMER_FRAMES,
        )
        self._frames: deque[TelemetryConsumerFrame] = deque(maxlen=maximum_frames)
        self._last_observer_epoch: ContentIdentity | None = None
        self._last_sequence: int | None = None
        self._previous_samples: dict[
            ContentIdentity | None,
            tuple[ContentIdentity, ContentIdentity, dict[TelemetryMetricName, int]],
        ] = {}

    @property
    def frames(self) -> tuple[TelemetryConsumerFrame, ...]:
        return tuple(self._frames)

    def latest(
        self, action_identity: ContentIdentity | None = None
    ) -> TelemetryConsumerSample | None:
        for frame in reversed(self._frames):
            for sample in frame.samples:
                if sample.action_identity == action_identity:
                    return sample
        return None

    def ingest(self, response: WorkerTelemetryResponse) -> TelemetryConsumerFrame:
        if not isinstance(response, WorkerTelemetryResponse):
            raise ValueError("worker.telemetry_consumer_response_invalid")
        if (
            self._last_observer_epoch == response.observer_epoch
            and self._last_sequence is not None
            and response.sequence <= self._last_sequence
        ):
            raise ValueError("worker.telemetry_consumer_sequence_replayed")

        consumer_samples: list[TelemetryConsumerSample] = []
        for sample in response.samples:
            key = sample.action_identity
            prior = self._previous_samples.get(key)
            same_epoch = (
                prior is not None
                and prior[0] == sample.owner_epoch
                and prior[1] == sample.counter_epoch
            )
            deltas: list[TelemetryMetricDelta] = []
            current_cumulative: dict[TelemetryMetricName, int] = (
                dict(prior[2]) if same_epoch and prior is not None else {}
            )
            for metric in sample.metrics:
                delta: int | None = None
                if (
                    metric.cumulative
                    and metric.status is TelemetryMetricStatus.MEASURED
                    and metric.value is not None
                ):
                    if same_epoch and prior is not None and metric.name in prior[2]:
                        diff = metric.value - prior[2][metric.name]
                        if diff >= 0:
                            delta = diff
                    current_cumulative[metric.name] = metric.value
                deltas.append(
                    TelemetryMetricDelta(
                        name=metric.name,
                        scope=metric.scope,
                        status=metric.status,
                        value=metric.value,
                        delta=delta,
                        unit=metric.unit,
                        cumulative=metric.cumulative,
                    )
                )
            if (
                key not in self._previous_samples
                and len(self._previous_samples) >= MAX_TELEMETRY_ACTIONS + 1
            ):
                oldest = next(iter(self._previous_samples))
                del self._previous_samples[oldest]
            self._previous_samples[key] = (
                sample.owner_epoch,
                sample.counter_epoch,
                current_cumulative,
            )
            consumer_samples.append(
                TelemetryConsumerSample(
                    action_identity=sample.action_identity,
                    reservation_identity=sample.reservation_identity,
                    process_start_identity=sample.process_start_identity,
                    owner_epoch=sample.owner_epoch,
                    counter_epoch=sample.counter_epoch,
                    observed_at_ms=sample.observed_at_ms,
                    stage=sample.stage,
                    state=sample.state,
                    progress=sample.progress,
                    terminal_result_identity=sample.terminal_result_identity,
                    metrics=tuple(deltas),
                )
            )

        self._last_observer_epoch = response.observer_epoch
        self._last_sequence = response.sequence
        frame = TelemetryConsumerFrame(
            worker_identity=response.worker_identity,
            observer_epoch=response.observer_epoch,
            sequence=response.sequence,
            observed_at_ms=response.observed_at_ms,
            status=response.status,
            samples=tuple(consumer_samples),
        )
        self._frames.append(frame)
        return frame
