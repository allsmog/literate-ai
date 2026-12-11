"""Live action registry, Linux native collector, and authenticated receiver tests."""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import os
import pickle
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from unittest import mock

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from literate_ai.adapters import worker_telemetry_processes as native
from literate_ai.adapters.action_slots import CommandActionSlots
from literate_ai.adapters.builders import run_bounded_process
from literate_ai.adapters.worker_telemetry_authentication import (
    AUTHENTICATED_TELEMETRY_REQUEST,
    AUTHENTICATED_TELEMETRY_RESPONSE,
    TelemetryAuthenticationError,
    TelemetryObservationCredential,
    authenticate_telemetry_response,
    sign_telemetry_request,
)
from literate_ai.adapters.worker_telemetry_collector import (
    LinuxTelemetryCollector,
    TelemetryCollectionCancelled,
)
from literate_ai.adapters.worker_telemetry_receiver import (
    TelemetryReceiverError,
    WorkerTelemetryReceiver,
)
from literate_ai.application import worker_telemetry_reservations as reservations
from literate_ai.application.worker_telemetry_authorization import (
    TelemetryAuthorizationError,
    TelemetryObservationPolicy,
    TelemetryScopeAuthority,
)
from literate_ai.application.worker_telemetry_live import (
    LiveActionOwnerHandle,
    LiveActionTelemetryError,
    LiveWorkerActionRegistry,
    ReadOnlyLiveActionView,
)
from literate_ai.application.worker_telemetry_polling import (
    TelemetryPollingError,
    TelemetryPollWindow,
)
from literate_ai.contracts.identity import canonical_identity
from literate_ai.contracts.worker_telemetry import (
    MAX_TELEMETRY_RESPONSE_BYTES,
    TelemetryMeasurementScope,
    TelemetryMetricName,
    TelemetryMetricStatus,
    TelemetryProgressReason,
    TelemetryScope,
    WorkerTelemetryProgress,
    WorkerTelemetryRequest,
)
from literate_ai.contracts.worker_telemetry_observations import (
    TelemetryActionState,
    TelemetryResponseStatus,
    TelemetryStage,
    WorkerTelemetryObservation,
    WorkerTelemetryResponse,
)
from tests.e2e import test_action_dispatch_wire as dispatch_fixtures

_SUBTREE_CHILD = r"""
import ctypes, os, subprocess, sys, time

ctypes.CDLL(None).prctl(15, b"SECRET_COMM)\n", 0, 0, 0)
child_code = r'''
import os, sys, time
payload = bytearray(2 * 1024 * 1024)
for offset in range(0, len(payload), 4096):
    payload[offset] = 31
with open(sys.argv[2], "wb") as out:
    out.write(payload)
    out.flush()
    os.fsync(out.fileno())
until = time.process_time() + 0.05
while time.process_time() < until:
    sum(range(1000))
print("child-ready", flush=True)
os.read(int(sys.argv[1]), 1)
'''
child_read, child_write = os.pipe()
child = subprocess.Popen(
    [sys.executable, "-c", child_code, str(child_read), sys.argv[3]],
    stdout=subprocess.PIPE,
    pass_fds=(child_read,),
)
os.close(child_read)
assert child.stdout is not None
line = child.stdout.readline()
assert line == b"child-ready\n", line

payload = bytearray(4 * 1024 * 1024)
for offset in range(0, len(payload), 4096):
    payload[offset] = 19
with open(sys.argv[2], "wb") as out:
    out.write(payload)
    out.flush()
    os.fsync(out.fileno())
until = time.process_time() + 0.05
while time.process_time() < until:
    sum(range(1000))
print("ready", flush=True)
os.read(int(sys.argv[1]), 1)
os.write(child_write, b"G")
os.close(child_write)
child.wait(timeout=10)
assert child.returncode == 0
print("complete", flush=True)
"""


class _ReadySink:
    def __init__(self):
        self.ready = threading.Event()
        self.data = bytearray()

    def writable(self):
        return True

    def write(self, value):
        self.data.extend(value)
        if b"ready\n" in self.data:
            self.ready.set()
        return len(value)


class _LiveSubtreeJob:
    def __init__(self, root: Path, *, secret_env_value: str = "ENV_SECRET_SENTINEL"):
        self.root = root
        self.parent_payload = root / "SECRET_PATH_SENTINEL_parent.bin"
        self.child_payload = root / "SECRET_PATH_SENTINEL_child.bin"
        self.sink = _ReadySink()
        self.result: dict[str, object] = {}
        owners: queue.Queue[native.OriginalProcessObservations] = queue.Queue(maxsize=1)
        read_end, self.write_end = os.pipe()

        def spawn(*args, **kwargs):
            try:
                self.process = subprocess.Popen(*args, **kwargs, pass_fds=(read_end,))
                return self.process
            finally:
                os.close(read_end)

        def execute():
            try:
                env = dict(os.environ)
                env["LITAI_TEST_SECRET_TOKEN"] = secret_env_value
                with native.observe_original_process_launches() as owner:
                    owners.put(owner)
                    self.result["value"] = run_bounded_process(
                        [
                            sys.executable,
                            "-c",
                            _SUBTREE_CHILD,
                            str(read_end),
                            str(self.parent_payload),
                            str(self.child_payload),
                            "--secret-arg=ARGV_SECRET_SENTINEL",
                        ],
                        cwd=root,
                        environment=env,
                        timeout_seconds=20,
                        stdout_limit_bytes=4096,
                        stderr_limit_bytes=4096,
                        error_prefix="live_telemetry_fixture",
                        process_factory=spawn,
                        stdout_sink=self.sink,
                        trace=False,
                    )
            except Exception as error:
                self.result["error"] = error
                self.sink.ready.set()

        self.thread = threading.Thread(target=execute, daemon=True)
        self.thread.start()
        self.owner = owners.get(timeout=10)

    def ready(self):
        if not self.sink.ready.wait(timeout=15):
            raise AssertionError("live subtree fixture did not reach ready")
        if "error" in self.result:
            raise AssertionError("live subtree fixture failed") from self.result[
                "error"
            ]

    def finish(self):
        if self.write_end is not None:
            with suppress(OSError):
                os.write(self.write_end, b"G")
            os.close(self.write_end)
            self.write_end = None
        self.thread.join(timeout=20)
        if self.thread.is_alive():
            raise AssertionError("live subtree job did not finish")


class WorkerTelemetryLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[2]
        document = json.loads(
            (root / "schemas/v2/worker-telemetry.schema.json").read_text()
        )
        cls.schema_registry = (
            Registry()
            .with_resource(document["$id"], Resource.from_contents(document))
            .crawl()
        )

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="litai-live-telemetry-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.wall_ms = [10_000]
        self.mono_ns = [50_000_000_000]
        self.controller_id = canonical_identity("controller")
        self.catalog_id = canonical_identity("catalog")
        self.registration_id = canonical_identity("registration")
        self.worker_id = canonical_identity("worker")
        self.action_a = canonical_identity("action-a")
        self.action_b = canonical_identity("action-b")
        self.actions = tuple(
            sorted((self.action_a, self.action_b), key=lambda i: i.uri)
        )
        self.controller_cred = TelemetryObservationCredential(
            self.controller_id, b"controller-live-test-key-material-32bytes!"
        )
        self.worker_cred = TelemetryObservationCredential(
            self.worker_id, b"worker-live-test-key-material-32bytes!!!!!"
        )
        self.nonce = 0

    def advance(self, ms: int):
        self.wall_ms[0] += ms
        self.mono_ns[0] += ms * 1_000_000

    def build_stack(
        self,
        *,
        allow_aggregate: bool = True,
        actions=None,
        supported: bool = True,
        platform_name: str | None = None,
    ):
        selected = self.actions if actions is None else actions
        policy = [
            TelemetryObservationPolicy(
                self.controller_id,
                self.catalog_id,
                self.registration_id,
                self.worker_id,
                self.controller_cred.key_identity,
                0,
                10_000_000,
                selected,
                allow_worker_aggregate=allow_aggregate,
            )
        ]
        authority = TelemetryScopeAuthority(lambda: policy[0], lambda: self.wall_ms[0])
        window = TelemetryPollWindow(authority, monotonic_ns=lambda: self.mono_ns[0])
        registry = LiveWorkerActionRegistry(wall_clock_ms=lambda: self.wall_ms[0])
        collector = LinuxTelemetryCollector(
            monotonic_ns=lambda: self.mono_ns[0],
            platform_name=platform_name,
        )
        receiver = WorkerTelemetryReceiver(
            authority=authority,
            poll_window=window,
            controller_credential=self.controller_cred,
            worker_credential=self.worker_cred,
            live_view=registry.read_only_view(),
            collector=collector,
            wall_clock_ms=lambda: self.wall_ms[0],
            monotonic_ns=lambda: self.mono_ns[0],
            supported=supported,
        )
        return policy, authority, window, registry, collector, receiver

    def make_request(
        self,
        authority: TelemetryScopeAuthority,
        *,
        scope: TelemetryScope = TelemetryScope.ACTIONS,
        action_identities=None,
        **overrides,
    ) -> WorkerTelemetryRequest:
        self.nonce += 1
        if scope is TelemetryScope.WORKER_AGGREGATE:
            selected = ()
        else:
            selected = (
                (self.action_a,)
                if action_identities is None
                else tuple(sorted(action_identities, key=lambda i: i.uri))
            )
        base = WorkerTelemetryRequest(
            self.controller_id,
            self.catalog_id,
            self.registration_id,
            self.worker_id,
            authority.identity,
            f"{self.nonce:064x}",
            self.wall_ms[0] - 500,
            self.wall_ms[0] + 10_000,
            scope,
            selected,
        )
        return replace(base, **overrides) if overrides else base

    def validate_schema(self, schema_uri: str, value: dict):
        Draft202012Validator(
            {"$ref": schema_uri}, registry=self.schema_registry
        ).validate(value)

    def test_live_action_registry_enforces_read_only_boundary_and_terminal_rules(self):
        registry = LiveWorkerActionRegistry(wall_clock_ms=lambda: self.wall_ms[0])
        view = registry.read_only_view()
        for forbidden in (
            "register_action",
            "transition",
            "retire",
            "cancel",
            "dispatch",
            "signal",
            "release",
            "close",
        ):
            self.assertFalse(hasattr(view, forbidden))

        handle = registry.register_action(
            self.action_a,
            reservation_identity=canonical_identity("res-1"),
            worker_identity=self.worker_id,
            registration_identity=self.registration_id,
        )
        # Non-serializable and immutable handles/views.
        for obj in (registry, view, handle):
            with self.assertRaises(TypeError):
                pickle.dumps(obj)
        with self.assertRaises(AttributeError):
            view._registry = registry
        with self.assertRaises(AttributeError):
            handle._registry = registry
        with self.assertRaises(LiveActionTelemetryError):
            LiveActionOwnerHandle(
                registry, self.action_a, handle.owner_epoch, _issuer=object()
            )
        with self.assertRaises(LiveActionTelemetryError):
            ReadOnlyLiveActionView(registry, _issuer=object())

        # Closed enums and honest terminal evidence enforcement.
        with self.assertRaisesRegex(LiveActionTelemetryError, "state_invalid"):
            handle.transition(stage="arbitrary log line")
        with self.assertRaisesRegex(
            LiveActionTelemetryError, "terminal_evidence_invalid"
        ):
            handle.transition(state=TelemetryActionState.FINISHED)
        with self.assertRaisesRegex(
            LiveActionTelemetryError, "terminal_evidence_invalid"
        ):
            handle.transition(
                state=TelemetryActionState.RUNNING,
                terminal_result_identity=canonical_identity("premature"),
            )

        handle.transition(
            stage=TelemetryStage.BUILD,
            state=TelemetryActionState.RUNNING,
            progress=WorkerTelemetryProgress(completed=2, total=5, reason=None),
        )
        status, target = view.lookup_action(
            self.action_a,
            worker_identity=self.worker_id,
            registration_identity=self.registration_id,
        )
        self.assertEqual(status, "live")
        assert target is not None
        self.assertEqual(target.snapshot.stage, TelemetryStage.BUILD)
        self.assertEqual(target.snapshot.progress.completed, 2)
        self.assertEqual(target.snapshot.progress.total, 5)

        # Foreign worker or registration cannot select this action.
        self.assertEqual(
            view.lookup_action(
                self.action_a,
                worker_identity=canonical_identity("other-worker"),
                registration_identity=self.registration_id,
            )[0],
            "foreign",
        )
        self.assertEqual(
            view.lookup_action(
                self.action_a,
                worker_identity=self.worker_id,
                registration_identity=canonical_identity("other-reg"),
            )[0],
            "foreign",
        )

        # Ending without authenticated terminal evidence stays UNKNOWN, never FINISHED.
        unknown_snap = handle.mark_ended_without_terminal_evidence()
        self.assertEqual(unknown_snap.state, TelemetryActionState.UNKNOWN)
        self.assertIsNone(unknown_snap.terminal_result_identity)

        # Authenticated terminal result identity required for FINISHED.
        result_id = canonical_identity("final-result")
        finished_snap = handle.mark_finished(result_id)
        self.assertEqual(finished_snap.state, TelemetryActionState.FINISHED)
        self.assertEqual(finished_snap.terminal_result_identity, result_id)

        handle.retire()
        self.assertEqual(registry.active_count, 0)
        self.assertEqual(
            view.lookup_action(
                self.action_a,
                worker_identity=self.worker_id,
                registration_identity=self.registration_id,
            )[0],
            "missing",
        )

    def test_reservation_view_join_never_takes_slot_lock_and_retires_cleanly(self):
        dispatch_req, deadline, _ = dispatch_fixtures.request_fixture()
        slots = CommandActionSlots(
            (dispatch_req.worker,), deadline, observe_reservations=True
        )
        registry = LiveWorkerActionRegistry(wall_clock_ms=lambda: self.wall_ms[0])
        view = registry.read_only_view()

        with slots.acquire():
            res_view = reservations.bind_current_action_reservation(dispatch_req)
            assert res_view is not None
            snap = res_view.require_current(dispatch_req)
            handle = registry.register_action(
                dispatch_req.action.identity,
                reservation_identity=snap.reservation_identity,
                worker_identity=dispatch_req.worker.worker_identity,
                registration_identity=self.registration_id,
                reservation_view=res_view,
            )
            with slots.condition:
                # Observation lookup works even while capacity condition is locked.
                with ThreadPoolExecutor(max_workers=1) as pool:
                    status, target = pool.submit(
                        view.lookup_action,
                        dispatch_req.action.identity,
                        worker_identity=dispatch_req.worker.worker_identity,
                        registration_identity=self.registration_id,
                    ).result(timeout=2)
                self.assertEqual(status, "live")
                assert target is not None
                self.assertEqual(
                    target.snapshot.reservation_identity, snap.reservation_identity
                )
            # Quarantining slot invalidates observation without mutating job.
            slots.quarantine(dispatch_req)
            self.assertEqual(
                view.lookup_action(
                    dispatch_req.action.identity,
                    worker_identity=dispatch_req.worker.worker_identity,
                    registration_identity=self.registration_id,
                )[0],
                "inactive",
            )
            handle.retire()

    @unittest.skipUnless(
        sys.platform.startswith("linux") and hasattr(os, "pidfd_open"),
        "requires Linux pidfd and /proc subtree telemetry",
    )
    def test_live_linux_action_subtree_and_host_observations_with_redaction_and_schema(
        self,
    ):
        job = _LiveSubtreeJob(self.root)
        self.addCleanup(job.finish)
        job.ready()

        parent_sha_before = hashlib.sha256(job.parent_payload.read_bytes()).hexdigest()
        child_sha_before = hashlib.sha256(job.child_payload.read_bytes()).hexdigest()

        _, authority, _, registry, _, receiver = self.build_stack(allow_aggregate=True)
        res_id = canonical_identity("live-reservation")
        with registry.track_action(
            self.action_a,
            reservation_identity=res_id,
            worker_identity=self.worker_id,
            registration_identity=self.registration_id,
            stage=TelemetryStage.BUILD,
            state=TelemetryActionState.RUNNING,
            progress=WorkerTelemetryProgress(),
            process_observations=job.owner,
        ) as handle:
            # Verify receiver never opens any listening socket.
            with mock.patch.object(
                socket.socket,
                "listen",
                side_effect=AssertionError("telemetry must never open a listener"),
            ):
                # Poll 1: action subtree observation
                req1 = self.make_request(authority, action_identities=(self.action_a,))
                signed_req1 = sign_telemetry_request(req1, self.controller_cred)
                self.validate_schema(
                    AUTHENTICATED_TELEMETRY_REQUEST,
                    json.loads(signed_req1.split(b"\n", 1)[0]),
                )
                signed_resp1 = receiver.handle_request_bytes(signed_req1)
                self.validate_schema(
                    AUTHENTICATED_TELEMETRY_RESPONSE,
                    json.loads(signed_resp1.split(b"\n", 1)[0]),
                )
                resp1 = authenticate_telemetry_response(
                    signed_resp1, req1, self.worker_cred, now_ms=self.wall_ms[0]
                )
                self.validate_schema(WorkerTelemetryResponse.SCHEMA, resp1.header())
                self.validate_schema(
                    WorkerTelemetryObservation.SCHEMA, resp1.samples[0].to_dict()
                )
                self.assertEqual(resp1.status, TelemetryResponseStatus.OBSERVED)
                self.assertEqual(resp1.sequence, 0)
                sample1 = resp1.samples[0]
                self.assertEqual(sample1.stage, TelemetryStage.BUILD)
                self.assertEqual(sample1.state, TelemetryActionState.RUNNING)
                self.assertEqual(
                    sample1.progress.reason, TelemetryProgressReason.OPAQUE_WORK
                )
                metrics1 = {m.name: m for m in sample1.metrics}
                # Subtree CPU/memory/disk measured; action network is UNSUPPORTED.
                self.assertEqual(
                    metrics1[TelemetryMetricName.CPU_TIME_NS].status,
                    TelemetryMetricStatus.MEASURED,
                )
                self.assertGreater(metrics1[TelemetryMetricName.CPU_TIME_NS].value, 0)
                self.assertEqual(
                    metrics1[TelemetryMetricName.MEMORY_BYTES].status,
                    TelemetryMetricStatus.MEASURED,
                )
                self.assertGreater(
                    metrics1[TelemetryMetricName.MEMORY_BYTES].value, 6 * 1024 * 1024
                )
                self.assertEqual(
                    metrics1[TelemetryMetricName.DISK_READ_BYTES].status,
                    TelemetryMetricStatus.MEASURED,
                )
                self.assertEqual(
                    metrics1[TelemetryMetricName.DISK_WRITTEN_BYTES].status,
                    TelemetryMetricStatus.MEASURED,
                )
                self.assertEqual(
                    metrics1[TelemetryMetricName.CPU_UTILIZATION_BASIS_POINTS].status,
                    TelemetryMetricStatus.UNAVAILABLE,
                )
                self.assertIsNone(
                    metrics1[TelemetryMetricName.CPU_UTILIZATION_BASIS_POINTS].value
                )
                for net_name in (
                    TelemetryMetricName.NETWORK_IN_BYTES,
                    TelemetryMetricName.NETWORK_OUT_BYTES,
                ):
                    self.assertEqual(
                        metrics1[net_name].scope,
                        TelemetryMeasurementScope.PROCESS_SUBTREE,
                    )
                    self.assertEqual(
                        metrics1[net_name].status, TelemetryMetricStatus.UNSUPPORTED
                    )
                    self.assertIsNone(metrics1[net_name].value)

                # Strict redaction: zero sentinel bytes in signed wire payload!
                for sentinel in (
                    b"SECRET_COMM",
                    b"ENV_SECRET_SENTINEL",
                    b"ARGV_SECRET_SENTINEL",
                    b"SECRET_PATH_SENTINEL",
                    self.controller_cred._secret,
                    self.worker_cred._secret,
                ):
                    self.assertNotIn(sentinel, signed_resp1)

                # Advance 1s, transition stage/progress, and poll 2 for CPU delta.
                self.advance(1_000)
                handle.transition(
                    stage=TelemetryStage.TEST,
                    progress=WorkerTelemetryProgress(completed=1, total=2, reason=None),
                )
                req2 = self.make_request(authority, action_identities=(self.action_a,))
                signed_resp2 = receiver.handle_request_bytes(
                    sign_telemetry_request(req2, self.controller_cred)
                )
                resp2 = authenticate_telemetry_response(
                    signed_resp2, req2, self.worker_cred, now_ms=self.wall_ms[0]
                )
                self.assertEqual(resp2.sequence, 1)
                sample2 = resp2.samples[0]
                self.assertEqual(sample2.stage, TelemetryStage.TEST)
                self.assertEqual(sample2.progress.completed, 1)
                self.assertEqual(sample2.progress.total, 2)
                self.assertEqual(sample2.counter_epoch, sample1.counter_epoch)
                metrics2 = {m.name: m for m in sample2.metrics}
                self.assertEqual(
                    metrics2[TelemetryMetricName.CPU_UTILIZATION_BASIS_POINTS].status,
                    TelemetryMetricStatus.MEASURED,
                )
                self.assertGreaterEqual(
                    metrics2[TelemetryMetricName.CPU_TIME_NS].value,
                    metrics1[TelemetryMetricName.CPU_TIME_NS].value,
                )

                # Advance 1s and poll worker-host aggregate (separate scope).
                self.advance(1_000)
                req_host = self.make_request(
                    authority, scope=TelemetryScope.WORKER_AGGREGATE
                )
                signed_host = receiver.handle_request_bytes(
                    sign_telemetry_request(req_host, self.controller_cred)
                )
                resp_host = authenticate_telemetry_response(
                    signed_host, req_host, self.worker_cred, now_ms=self.wall_ms[0]
                )
                self.validate_schema(
                    WorkerTelemetryObservation.SCHEMA, resp_host.samples[0].to_dict()
                )
                host_sample = resp_host.samples[0]
                self.assertIsNone(host_sample.action_identity)
                host_metrics = {m.name: m for m in host_sample.metrics}
                self.assertTrue(
                    all(
                        m.scope is TelemetryMeasurementScope.WORKER_HOST
                        for m in host_sample.metrics
                    )
                )
                self.assertEqual(
                    host_metrics[TelemetryMetricName.CPU_TIME_NS].status,
                    TelemetryMetricStatus.MEASURED,
                )
                self.assertEqual(
                    host_metrics[TelemetryMetricName.MEMORY_BYTES].status,
                    TelemetryMetricStatus.MEASURED,
                )
                self.assertEqual(
                    host_metrics[TelemetryMetricName.DISK_READ_BYTES].status,
                    TelemetryMetricStatus.MEASURED,
                )
                self.assertEqual(
                    host_metrics[TelemetryMetricName.NETWORK_IN_BYTES].status,
                    TelemetryMetricStatus.MEASURED,
                )
                self.assertEqual(
                    host_metrics[TelemetryMetricName.NETWORK_OUT_BYTES].status,
                    TelemetryMetricStatus.MEASURED,
                )

                # Advance 1s and poll host aggregate again for CPU utilization.
                self.advance(1_000)
                req_host2 = self.make_request(
                    authority, scope=TelemetryScope.WORKER_AGGREGATE
                )
                resp_host2 = authenticate_telemetry_response(
                    receiver.handle_request_bytes(
                        sign_telemetry_request(req_host2, self.controller_cred)
                    ),
                    req_host2,
                    self.worker_cred,
                    now_ms=self.wall_ms[0],
                )
                host_metrics2 = {m.name: m for m in resp_host2.samples[0].metrics}
                self.assertIn(
                    host_metrics2[
                        TelemetryMetricName.CPU_UTILIZATION_BASIS_POINTS
                    ].status,
                    {TelemetryMetricStatus.MEASURED, TelemetryMetricStatus.UNAVAILABLE},
                )

        # Job files, output, and completion remain completely untouched by observation!
        job.finish()
        self.assertEqual(job.result["value"].returncode, 0)
        self.assertEqual(bytes(job.sink.data), b"ready\ncomplete\n")
        self.assertEqual(
            hashlib.sha256(job.parent_payload.read_bytes()).hexdigest(),
            parent_sha_before,
        )
        self.assertEqual(
            hashlib.sha256(job.child_payload.read_bytes()).hexdigest(), child_sha_before
        )

    def test_non_linux_collector_declares_unsupported_instead_of_fabricating_zeros(
        self,
    ):
        _, authority, _, registry, _, receiver = self.build_stack(
            allow_aggregate=True, platform_name="darwin"
        )
        with registry.track_action(
            self.action_a,
            reservation_identity=canonical_identity("res"),
            worker_identity=self.worker_id,
            registration_identity=self.registration_id,
            stage=TelemetryStage.BUILD,
            state=TelemetryActionState.RUNNING,
        ):
            req = self.make_request(authority, action_identities=(self.action_a,))
            resp = authenticate_telemetry_response(
                receiver.handle_request_bytes(
                    sign_telemetry_request(req, self.controller_cred)
                ),
                req,
                self.worker_cred,
                now_ms=self.wall_ms[0],
            )
            self.assertTrue(
                all(
                    m.status is TelemetryMetricStatus.UNSUPPORTED and m.value is None
                    for m in resp.samples[0].metrics
                )
            )
            self.advance(1_000)
            req_host = self.make_request(
                authority, scope=TelemetryScope.WORKER_AGGREGATE
            )
            resp_host = authenticate_telemetry_response(
                receiver.handle_request_bytes(
                    sign_telemetry_request(req_host, self.controller_cred)
                ),
                req_host,
                self.worker_cred,
                now_ms=self.wall_ms[0],
            )
            self.assertTrue(
                all(
                    m.status is TelemetryMetricStatus.UNSUPPORTED and m.value is None
                    for m in resp_host.samples[0].metrics
                )
            )

    def test_counter_reset_or_owner_replacement_rotates_counter_epoch(self):
        collector = LinuxTelemetryCollector(
            monotonic_ns=lambda: self.mono_ns[0], platform_name="linux"
        )
        action_id = self.action_a
        owner1 = canonical_identity("owner-1")
        start1 = canonical_identity("start-1")
        epoch1, util1 = collector._next_action_tracker(
            action_id,
            owner1,
            start1,
            1_000_000_000,
            {TelemetryMetricName.CPU_TIME_NS: 500_000_000},
        )
        self.assertIsNone(util1)
        # Normal monotonic increase keeps same epoch and computes utilization.
        epoch2, util2 = collector._next_action_tracker(
            action_id,
            owner1,
            start1,
            2_000_000_000,
            {TelemetryMetricName.CPU_TIME_NS: 700_000_000},
        )
        self.assertEqual(epoch2, epoch1)
        self.assertIsNotNone(util2)
        # Counter regression rotates epoch and clears delta utilization.
        epoch3, util3 = collector._next_action_tracker(
            action_id,
            owner1,
            start1,
            3_000_000_000,
            {TelemetryMetricName.CPU_TIME_NS: 100_000_000},
        )
        self.assertNotEqual(epoch3, epoch2)
        self.assertIsNone(util3)
        # Process start identity replacement also rotates epoch.
        epoch4, util4 = collector._next_action_tracker(
            action_id,
            owner1,
            canonical_identity("start-2"),
            4_000_000_000,
            {TelemetryMetricName.CPU_TIME_NS: 900_000_000},
        )
        self.assertNotEqual(epoch4, epoch3)
        self.assertIsNone(util4)

    def test_receiver_refuses_auth_scope_cross_owner_replay_and_silent_omission(self):
        _, authority, _, registry, _, receiver = self.build_stack(
            allow_aggregate=False, actions=self.actions
        )
        # 1. Wrong signing key fails closed.
        wrong_cred = TelemetryObservationCredential(self.controller_id, b"w" * 32)
        req = self.make_request(authority, action_identities=(self.action_a,))
        with self.assertRaises(TelemetryAuthenticationError):
            receiver.handle_request_bytes(sign_telemetry_request(req, wrong_cred))

        # 2. Aggregate denied when policy disallows it.
        req_agg = self.make_request(authority, scope=TelemetryScope.WORKER_AGGREGATE)
        with self.assertRaisesRegex(TelemetryAuthorizationError, "aggregate_denied"):
            receiver.handle_request_bytes(
                sign_telemetry_request(req_agg, self.controller_cred)
            )

        # 3. Unknown action in a 2-action batch returns UNAVAILABLE (never omits).
        with registry.track_action(
            self.action_a,
            reservation_identity=canonical_identity("res-a"),
            worker_identity=self.worker_id,
            registration_identity=self.registration_id,
            stage=TelemetryStage.BUILD,
            state=TelemetryActionState.RUNNING,
        ):
            req_both = self.make_request(authority, action_identities=self.actions)
            raw_both = sign_telemetry_request(req_both, self.controller_cred)
            resp_both = authenticate_telemetry_response(
                receiver.handle_request_bytes(raw_both),
                req_both,
                self.worker_cred,
                now_ms=self.wall_ms[0],
            )
            self.assertEqual(resp_both.status, TelemetryResponseStatus.UNAVAILABLE)
            self.assertEqual(resp_both.samples, ())

            # 4. Exact nonce replay refuses.
            with self.assertRaisesRegex(TelemetryAuthorizationError, "replayed"):
                receiver.handle_request_bytes(raw_both)

            # 5. Rate excess within 1 second refuses.
            self.advance(500)
            req_fast = self.make_request(authority, action_identities=(self.action_a,))
            with self.assertRaisesRegex(TelemetryPollingError, "rate_excess"):
                receiver.handle_request_bytes(
                    sign_telemetry_request(req_fast, self.controller_cred)
                )

        # 6. Cross-owner / foreign registration action returns DENIED.
        self.advance(1_000)
        with registry.track_action(
            self.action_a,
            reservation_identity=canonical_identity("res-foreign"),
            worker_identity=self.worker_id,
            registration_identity=canonical_identity("different-registration"),
            stage=TelemetryStage.BUILD,
            state=TelemetryActionState.RUNNING,
        ):
            req_foreign = self.make_request(
                authority, action_identities=(self.action_a,)
            )
            resp_foreign = authenticate_telemetry_response(
                receiver.handle_request_bytes(
                    sign_telemetry_request(req_foreign, self.controller_cred)
                ),
                req_foreign,
                self.worker_cred,
                now_ms=self.wall_ms[0],
            )
            self.assertEqual(resp_foreign.status, TelemetryResponseStatus.DENIED)
            self.assertEqual(resp_foreign.samples, ())

    def test_simultaneous_queries_coalesce_and_waiter_cancel_never_cancels_leader(self):
        _, authority, _, registry, collector, receiver = self.build_stack(
            allow_aggregate=True
        )
        entered = threading.Event()
        release = threading.Event()
        calls = []
        original_collect = collector.collect_action

        def gated_collect(target, *, is_cancelled, deadline_ns):
            calls.append(1)
            entered.set()
            if not release.wait(timeout=10):
                raise RuntimeError("fixture timeout")
            return original_collect(
                target, is_cancelled=is_cancelled, deadline_ns=deadline_ns
            )

        collector.collect_action = gated_collect

        with registry.track_action(
            self.action_a,
            reservation_identity=canonical_identity("res-c"),
            worker_identity=self.worker_id,
            registration_identity=self.registration_id,
            stage=TelemetryStage.BUILD,
            state=TelemetryActionState.RUNNING,
        ):
            req1 = self.make_request(authority, action_identities=(self.action_a,))
            req2 = self.make_request(authority, action_identities=(self.action_a,))
            req3 = self.make_request(authority, action_identities=(self.action_a,))
            raw1 = sign_telemetry_request(req1, self.controller_cred)
            raw2 = sign_telemetry_request(req2, self.controller_cred)
            raw3 = sign_telemetry_request(req3, self.controller_cred)
            cancel_waiter3 = threading.Event()

            with ThreadPoolExecutor(max_workers=3) as pool:
                f1 = pool.submit(receiver.handle_request_bytes, raw1)
                self.assertTrue(entered.wait(timeout=5))
                f2 = pool.submit(receiver.handle_request_bytes, raw2)
                f3 = pool.submit(
                    receiver.handle_request_bytes,
                    raw3,
                    is_cancelled=cancel_waiter3.is_set,
                )
                # Give waiters a moment to join the active collection.
                deadline = time.monotonic() + 5
                while receiver._poll_window.retained_counts[1] < 3:
                    if time.monotonic() > deadline:
                        raise AssertionError("waiters did not join collection")
                    time.sleep(0.01)
                # Cancel waiter 3 only; leader and waiter 2 must still succeed!
                cancel_waiter3.set()
                with self.assertRaisesRegex(TelemetryReceiverError, "cancelled"):
                    f3.result(timeout=5)
                release.set()
                out1 = authenticate_telemetry_response(
                    f1.result(timeout=5), req1, self.worker_cred, now_ms=self.wall_ms[0]
                )
                out2 = authenticate_telemetry_response(
                    f2.result(timeout=5), req2, self.worker_cred, now_ms=self.wall_ms[0]
                )
            self.assertEqual(len(calls), 1)
            self.assertEqual(out1.status, TelemetryResponseStatus.OBSERVED)
            self.assertEqual(out2.status, TelemetryResponseStatus.OBSERVED)
            self.assertNotEqual(out1.sequence, out2.sequence)
            self.assertEqual(receiver._poll_window.retained_counts, (0, 0))

    def test_collector_cancellation_stops_observation_only_and_stream_handler_works(
        self,
    ):
        _, authority, _, registry, collector, receiver = self.build_stack()
        with registry.track_action(
            self.action_a,
            reservation_identity=canonical_identity("res-cancel"),
            worker_identity=self.worker_id,
            registration_identity=self.registration_id,
            stage=TelemetryStage.BUILD,
            state=TelemetryActionState.RUNNING,
        ):
            req = self.make_request(authority, action_identities=(self.action_a,))
            raw = sign_telemetry_request(req, self.controller_cred)
            with self.assertRaisesRegex(TelemetryReceiverError, "cancelled"):
                receiver.handle_request_bytes(raw, is_cancelled=lambda: True)
            self.assertEqual(receiver._poll_window.retained_counts, (0, 0))
            # Action owner stays live and unaffected!
            self.assertEqual(registry.active_count, 1)

            self.advance(1_000)
            req2 = self.make_request(authority, action_identities=(self.action_a,))
            inp = io.BytesIO(sign_telemetry_request(req2, self.controller_cred))
            out = io.BytesIO()
            receiver.handle_stream(inp, out)
            resp2 = authenticate_telemetry_response(
                out.getvalue(), req2, self.worker_cred, now_ms=self.wall_ms[0]
            )
            self.assertEqual(resp2.status, TelemetryResponseStatus.OBSERVED)
            self.assertLessEqual(len(out.getvalue()), MAX_TELEMETRY_RESPONSE_BYTES)

        # Direct collector cancellation check.
        with self.assertRaises(TelemetryCollectionCancelled):
            collector.collect_host(
                is_cancelled=lambda: True, deadline_ns=self.mono_ns[0] + 10
            )
        # Non-serializable receiver.
        with self.assertRaises(TypeError):
            pickle.dumps(receiver)
        self.assertNotIn("secret", repr(dataclasses.asdict(resp2)))

    def test_maximum_64_action_batch_fits_bounds_and_oversized_batch_refuses(self):
        actions_64 = tuple(
            sorted(
                (canonical_identity(f"batch-{i}") for i in range(64)),
                key=lambda x: x.uri,
            )
        )
        _, authority, _, registry, _, receiver = self.build_stack(
            allow_aggregate=False, actions=actions_64, platform_name="darwin"
        )
        handles = [
            registry.register_action(
                aid,
                reservation_identity=canonical_identity(f"res-{i}"),
                worker_identity=self.worker_id,
                registration_identity=self.registration_id,
                stage=TelemetryStage.BUILD,
                state=TelemetryActionState.RUNNING,
            )
            for i, aid in enumerate(actions_64)
        ]
        try:
            req = self.make_request(authority, action_identities=actions_64)
            signed = receiver.handle_request_bytes(
                sign_telemetry_request(req, self.controller_cred)
            )
            self.assertLessEqual(len(signed), MAX_TELEMETRY_RESPONSE_BYTES)
            resp = authenticate_telemetry_response(
                signed, req, self.worker_cred, now_ms=self.wall_ms[0]
            )
            self.assertEqual(resp.status, TelemetryResponseStatus.OBSERVED)
            self.assertEqual(len(resp.samples), 64)
            self.assertEqual(tuple(s.action_identity for s in resp.samples), actions_64)
            # Batch exceeding limit refuses rather than silently omitting actions.
            self.advance(1_000)
            req2 = self.make_request(authority, action_identities=actions_64)
            with (
                mock.patch(
                    "literate_ai.adapters.worker_telemetry_wire.MAX_TELEMETRY_RESPONSE_BYTES",
                    1024,
                ),
                self.assertRaises(ValueError),
            ):
                receiver.handle_request_bytes(
                    sign_telemetry_request(req2, self.controller_cred)
                )
        finally:
            for handle in handles:
                handle.retire()

    @unittest.skipUnless(
        sys.platform.startswith("linux") and hasattr(os, "pidfd_open"),
        "requires Linux live job isolation",
    )
    def test_slow_stream_consumer_never_blocks_live_job_completion_or_cleanup(self):
        job = _LiveSubtreeJob(self.root)
        self.addCleanup(job.finish)
        job.ready()
        before_sha = hashlib.sha256(job.parent_payload.read_bytes()).hexdigest()

        _, authority, _, registry, _, receiver = self.build_stack()
        write_started = threading.Event()
        release_reader = threading.Event()

        class SlowOutputStream:
            def __init__(self):
                self.data = bytearray()

            def write(self, chunk: bytes) -> int:
                write_started.set()
                release_reader.wait(timeout=10)
                self.data.extend(chunk)
                return len(chunk)

            def flush(self) -> None:
                return None

        slow_out = SlowOutputStream()
        req = self.make_request(authority, action_identities=(self.action_a,))
        raw_req = sign_telemetry_request(req, self.controller_cred)

        with registry.track_action(
            self.action_a,
            reservation_identity=canonical_identity("slow-res"),
            worker_identity=self.worker_id,
            registration_identity=self.registration_id,
            stage=TelemetryStage.EXECUTE,
            state=TelemetryActionState.RUNNING,
            process_observations=job.owner,
        ):
            reader_thread = threading.Thread(
                target=receiver.handle_stream,
                args=(io.BytesIO(raw_req), slow_out),
                daemon=True,
            )
            reader_thread.start()
            self.assertTrue(write_started.wait(timeout=5))
            # While the consumer stream is blocked, the live job finishes cleanly.
            job.finish()
            self.assertEqual(job.result["value"].returncode, 0)
            self.assertEqual(bytes(job.sink.data), b"ready\ncomplete\n")
            self.assertEqual(
                hashlib.sha256(job.parent_payload.read_bytes()).hexdigest(), before_sha
            )
            release_reader.set()
            reader_thread.join(timeout=5)
            self.assertFalse(reader_thread.is_alive())
            resp = authenticate_telemetry_response(
                bytes(slow_out.data), req, self.worker_cred, now_ms=self.wall_ms[0]
            )
            self.assertEqual(resp.status, TelemetryResponseStatus.OBSERVED)


if __name__ == "__main__":
    unittest.main()
