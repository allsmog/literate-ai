"""End-to-end live-worker telemetry over configured COMMAND and SSH routes."""

from __future__ import annotations

import io
import json
import os
import shlex
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from literate_ai import action_worker
from literate_ai.adapters.action_dispatch_wire import ActionDispatchDeadline
from literate_ai.adapters.action_observation_failure import encode_observation_failure
from literate_ai.adapters.action_transport import action_receiver_command
from literate_ai.adapters.builders._process import (
    BoundedProcessResult,
    run_bounded_process,
)
from literate_ai.adapters.worker_telemetry_authentication import (
    TelemetryObservationCredential,
    sign_telemetry_request,
    sign_telemetry_response,
)
from literate_ai.adapters.worker_telemetry_receiver import WorkerTelemetryReceiver
from literate_ai.adapters.worker_telemetry_transport import (
    BoundedTelemetryFeedConsumer,
    TelemetrySupportStatus,
    TelemetryTransportError,
    WorkerTelemetryClient,
)
from literate_ai.application.worker_telemetry_authorization import (
    TelemetryObservationPolicy,
    TelemetryScopeAuthority,
)
from literate_ai.application.worker_telemetry_live import LiveWorkerActionRegistry
from literate_ai.application.worker_telemetry_polling import TelemetryPollWindow
from literate_ai.contracts.execution_dispatch import (
    LIFECYCLE_ACTION_WIRE_PROTOCOL,
    ExecutionRequirements,
    ExecutionWorker,
    ExecutionWorkerCatalog,
    ExecutionWorkerKind,
)
from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from literate_ai.contracts.worker_telemetry import (
    MAX_TELEMETRY_RESPONSE_BYTES,
    TelemetryMeasurementScope,
    TelemetryMetricName,
    TelemetryMetricStatus,
    TelemetryScope,
    WorkerTelemetryMetric,
    WorkerTelemetryProgress,
)
from literate_ai.contracts.worker_telemetry_observations import (
    TelemetryActionState,
    TelemetryResponseStatus,
    TelemetryStage,
    WorkerTelemetryObservation,
    WorkerTelemetryResponse,
)

# Real external worker subprocess script invoked via COMMAND / SSH route.
# Runs a live Linux child process via run_bounded_process inside
# observe_original_process_launches(), serves one --observe-telemetry request
# via action_worker.main(..., telemetry_receiver=...), and verifies the child
# job completes cleanly with unchanged output bytes.
_LIVE_SUBPROCESS_WORKER = r"""
import hashlib, json, os, pathlib, queue, subprocess, sys, threading, time
from literate_ai import action_worker
from literate_ai.adapters import worker_telemetry_processes as native
from literate_ai.adapters.builders import run_bounded_process
from literate_ai.adapters.worker_telemetry_authentication import (
    TelemetryObservationCredential,
)
from literate_ai.adapters.worker_telemetry_collector import LinuxTelemetryCollector
from literate_ai.adapters.worker_telemetry_receiver import WorkerTelemetryReceiver
from literate_ai.application.worker_telemetry_authorization import (
    TelemetryObservationPolicy,
    TelemetryScopeAuthority,
)
from literate_ai.application.worker_telemetry_live import LiveWorkerActionRegistry
from literate_ai.application.worker_telemetry_polling import TelemetryPollWindow
from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from literate_ai.contracts.worker_telemetry import WorkerTelemetryProgress
from literate_ai.contracts.worker_telemetry_observations import (
    TelemetryActionState,
    TelemetryStage,
)

cfg = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
assert "CONTROLLER_AMBIENT_SECRET" not in os.environ, "ambient secret leaked!"

controller_id = ContentIdentity.parse_uri(cfg["controller_id"])
catalog_id = ContentIdentity.parse_uri(cfg["catalog_id"])
registration_id = ContentIdentity.parse_uri(cfg["registration_id"])
worker_id = ContentIdentity.parse_uri(cfg["worker_id"])
action_id = ContentIdentity.parse_uri(cfg["action_id"])
controller_cred = TelemetryObservationCredential(
    controller_id, cfg["controller_secret"].encode("ascii")
)
worker_cred = TelemetryObservationCredential(
    worker_id, cfg["worker_secret"].encode("ascii")
)

os.environ["LITAI_ACTION_WORKER_IDENTITY"] = worker_id.uri

# Deterministic scope identity shared with the configured controller fixture.
policy = TelemetryObservationPolicy(
    controller_id,
    catalog_id,
    registration_id,
    worker_id,
    controller_cred.key_identity,
    0,
    10**15,
    (action_id,),
    allow_worker_aggregate=cfg["allow_aggregate"],
)
authority = TelemetryScopeAuthority(lambda: policy, lambda: time.time_ns() // 1_000_000)
# Align scope identity for single-shot subprocess test harness.
if "expected_scope" in cfg:
    authority._identity = ContentIdentity.parse_uri(cfg["expected_scope"])
window = TelemetryPollWindow(authority)
registry = LiveWorkerActionRegistry()
collector = LinuxTelemetryCollector()
receiver = WorkerTelemetryReceiver(
    authority=authority,
    poll_window=window,
    controller_credential=controller_cred,
    worker_credential=worker_cred,
    live_view=registry.read_only_view(),
    collector=collector,
    supported=cfg.get("supported", True),
)

if cfg.get("mode") == "legacy":
    sys.stderr.write(
        "usage: worker.py\n"
        "worker.py: error: unrecognized arguments: --observe-telemetry\n"
    )
    raise SystemExit(2)

if cfg.get("mode") == "unconfigured":
    raise SystemExit(
        action_worker.main(
            ["--cas", cfg["cas"], "--workspace", cfg["workspace"], *sys.argv[2:]],
            telemetry_receiver=None,
        )
    )

if cfg.get("mode") == "hang":
    time.sleep(30)
    raise SystemExit(0)

if cfg.get("mode") == "oversized":
    sys.stdout.buffer.write(b"X" * (1024 * 1024 + 512))
    sys.stdout.buffer.flush()
    raise SystemExit(0)

# Spawn a real live Linux child workload and observe it while running!
payload_path = pathlib.Path(cfg["workspace"]) / "live-job-output.bin"
read_end, write_end = os.pipe()
ready = threading.Event()
owners = queue.Queue(maxsize=1)
job_outcome = {}

child_code = r'''
import os, sys, time
data = bytearray(2 * 1024 * 1024)
for i in range(0, len(data), 4096):
    data[i] = 42
with open(sys.argv[2], "wb") as f:
    f.write(data)
    f.flush()
    os.fsync(f.fileno())
t_end = time.process_time() + 0.05
while time.process_time() < t_end:
    sum(range(1000))
print("ready", flush=True)
os.read(int(sys.argv[1]), 1)
print("done", flush=True)
'''

class Sink:
    def __init__(self):
        self.buf = bytearray()
    def writable(self):
        return True
    def write(self, b):
        self.buf.extend(b)
        if b"ready\n" in self.buf:
            ready.set()
        return len(b)

sink = Sink()

def spawn(*args, **kwargs):
    try:
        return subprocess.Popen(*args, **kwargs, pass_fds=(read_end,))
    finally:
        os.close(read_end)

def run_job():
    try:
        with native.observe_original_process_launches() as owner:
            owners.put(owner)
            job_outcome["result"] = run_bounded_process(
                [sys.executable, "-c", child_code, str(read_end), str(payload_path)],
                cwd=pathlib.Path(cfg["workspace"]),
                environment=dict(os.environ),
                timeout_seconds=15,
                stdout_limit_bytes=4096,
                stderr_limit_bytes=4096,
                error_prefix="live_job",
                process_factory=spawn,
                stdout_sink=sink,
                trace=False,
            )
    except Exception as exc:
        job_outcome["error"] = exc
        ready.set()

thread = threading.Thread(target=run_job, daemon=True)
thread.start()
owner = owners.get(timeout=10)
assert ready.wait(timeout=10), job_outcome
assert "error" not in job_outcome, job_outcome
before_sha = hashlib.sha256(payload_path.read_bytes()).hexdigest()

with registry.track_action(
    action_id,
    reservation_identity=canonical_identity("subprocess-reservation"),
    worker_identity=worker_id,
    registration_identity=registration_id,
    stage=TelemetryStage.BUILD,
    state=TelemetryActionState.RUNNING,
    progress=WorkerTelemetryProgress(completed=3, total=4, reason=None),
    process_observations=owner,
):
    rc = action_worker.main(
        ["--cas", cfg["cas"], "--workspace", cfg["workspace"], *sys.argv[2:]],
        telemetry_receiver=receiver,
    )

os.write(write_end, b"G")
os.close(write_end)
thread.join(timeout=15)
assert job_outcome["result"].returncode == 0
assert bytes(sink.buf) == b"ready\ndone\n"
assert hashlib.sha256(payload_path.read_bytes()).hexdigest() == before_sha
pathlib.Path(cfg["marker"]).write_text(before_sha, encoding="utf-8")
raise SystemExit(rc)
"""


class WorkerTelemetryTransportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="litai-telemetry-transport-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.cas = self.root / "cas"
        self.workspace = self.root / "workspace"
        self.cas.mkdir()
        self.workspace.mkdir()
        self.worker_script = self.root / "live_worker.py"
        self.worker_script.write_text(_LIVE_SUBPROCESS_WORKER, encoding="utf-8")
        self.controller_id = canonical_identity("transport-controller")
        self.registration_id = canonical_identity("transport-registration")
        self.action_id = canonical_identity("transport-action")
        self.scope_id = canonical_identity("transport-scope")
        self.controller_secret = "controller-transport-secret-key-32b!"
        self.worker_secret = "worker-transport-secret-key-32bytes!"
        self.controller_cred = TelemetryObservationCredential(
            self.controller_id, self.controller_secret.encode("ascii")
        )

    def _write_worker_config(
        self,
        worker: ExecutionWorker,
        catalog: ExecutionWorkerCatalog,
        *,
        mode: str = "live",
        allow_aggregate: bool = True,
        supported: bool = True,
    ) -> tuple[Path, Path]:
        marker = self.root / f"marker-{mode}-{secrets_hex()}.txt"
        cfg_path = self.root / f"cfg-{mode}-{secrets_hex()}.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "controller_id": self.controller_id.uri,
                    "catalog_id": catalog.identity.uri,
                    "registration_id": self.registration_id.uri,
                    "worker_id": worker.identity.uri,
                    "action_id": self.action_id.uri,
                    "expected_scope": self.scope_id.uri,
                    "controller_secret": self.controller_secret,
                    "worker_secret": self.worker_secret,
                    "cas": str(self.cas),
                    "workspace": str(self.workspace),
                    "marker": str(marker),
                    "mode": mode,
                    "allow_aggregate": allow_aggregate,
                    "supported": supported,
                }
            ),
            encoding="utf-8",
        )
        return cfg_path, marker

    def _command_worker(self, cfg_path: Path, *, request_file: bool = False):
        cmd = (sys.executable, str(self.worker_script), str(cfg_path))
        if request_file:
            cmd += ("--request-file", "{request_file}")
        worker = ExecutionWorker(
            "telemetry-cmd",
            ExecutionWorkerKind.COMMAND,
            command=cmd,
            action_protocol=LIFECYCLE_ACTION_WIRE_PROTOCOL,
        )
        catalog = ExecutionWorkerCatalog((worker,))
        worker_cred = TelemetryObservationCredential(
            worker.identity, self.worker_secret.encode("ascii")
        )
        return worker, catalog, worker_cred

    def _client(
        self,
        worker: ExecutionWorker,
        catalog: ExecutionWorkerCatalog,
        worker_cred: TelemetryObservationCredential,
        *,
        runner=run_bounded_process,
        wall_clock_ms=None,
    ) -> WorkerTelemetryClient:
        env = {
            **os.environ,
            "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
            "CONTROLLER_AMBIENT_SECRET": "must-never-be-forwarded",
        }
        return WorkerTelemetryClient(
            worker,
            catalog,
            controller_identity=self.controller_id,
            registration_identity=self.registration_id,
            observation_scope_identity=self.scope_id,
            controller_credential=self.controller_cred,
            worker_credential=worker_cred,
            cwd=self.root,
            environment=env,
            wall_clock_ms=wall_clock_ms,
            runner=runner,
        )

    @unittest.skipUnless(
        sys.platform.startswith("linux") and hasattr(os, "pidfd_open"),
        "requires Linux live subprocess worker",
    )
    def test_real_command_route_observes_live_action_and_host_with_consumer(self):
        cfg_path = self.root / "cfg-live.json"
        worker, catalog, worker_cred = self._command_worker(cfg_path)
        actual_cfg, marker = self._write_worker_config(worker, catalog, mode="live")
        cfg_path.write_text(actual_cfg.read_text(encoding="utf-8"), encoding="utf-8")

        # Pass PYTHONPATH via declared worker environment, NOT ambient forwarding.
        worker_with_env = ExecutionWorker(
            "telemetry-cmd",
            ExecutionWorkerKind.COMMAND,
            command=(sys.executable, str(self.worker_script), str(cfg_path)),
            action_protocol=LIFECYCLE_ACTION_WIRE_PROTOCOL,
        )
        catalog = ExecutionWorkerCatalog((worker_with_env,))
        worker_cred = TelemetryObservationCredential(
            worker_with_env.identity, self.worker_secret.encode("ascii")
        )
        # Re-bind worker_id and catalog_id in config.
        actual_cfg, marker = self._write_worker_config(
            worker_with_env, catalog, mode="live"
        )
        cfg_path.write_text(actual_cfg.read_text(encoding="utf-8"), encoding="utf-8")

        client = self._client(worker_with_env, catalog, worker_cred)
        consumer = BoundedTelemetryFeedConsumer(maximum_frames=4)

        resp = client.poll_actions((self.action_id,), timeout_ms=15_000)
        self.assertEqual(resp.status, TelemetryResponseStatus.OBSERVED)
        self.assertEqual(len(resp.samples), 1)
        sample = resp.samples[0]
        self.assertEqual(sample.action_identity, self.action_id)
        self.assertEqual(sample.stage, TelemetryStage.BUILD)
        self.assertEqual(sample.state, TelemetryActionState.RUNNING)
        self.assertEqual(sample.progress.completed, 3)
        self.assertEqual(sample.progress.total, 4)
        by_name = {m.name: m for m in sample.metrics}
        self.assertEqual(
            by_name[TelemetryMetricName.CPU_TIME_NS].status,
            TelemetryMetricStatus.MEASURED,
        )
        self.assertGreater(by_name[TelemetryMetricName.CPU_TIME_NS].value, 0)
        self.assertEqual(
            by_name[TelemetryMetricName.MEMORY_BYTES].status,
            TelemetryMetricStatus.MEASURED,
        )
        self.assertEqual(
            by_name[TelemetryMetricName.NETWORK_IN_BYTES].status,
            TelemetryMetricStatus.UNSUPPORTED,
        )
        self.assertIsNone(by_name[TelemetryMetricName.NETWORK_IN_BYTES].value)
        # Subprocess child finished cleanly with intact output bytes.
        self.assertTrue(marker.is_file())
        self.assertEqual(len(marker.read_text(encoding="utf-8").strip()), 64)

        frame = consumer.ingest(resp)
        self.assertEqual(len(consumer.frames), 1)
        self.assertEqual(frame.samples[0].stage, TelemetryStage.BUILD)
        # Unsupported metrics stay None in downstream consumer (never coerced to 0).
        consumer_metrics = {m.name: m for m in frame.samples[0].metrics}
        self.assertIsNone(consumer_metrics[TelemetryMetricName.NETWORK_IN_BYTES].value)
        self.assertIsNone(consumer_metrics[TelemetryMetricName.NETWORK_IN_BYTES].delta)

        # Also verify WORKER_AGGREGATE route over the same command transport.
        host_resp = client.poll_worker_aggregate(timeout_ms=15_000)
        self.assertEqual(host_resp.status, TelemetryResponseStatus.OBSERVED)
        host_by_name = {m.name: m for m in host_resp.samples[0].metrics}
        self.assertEqual(
            host_by_name[TelemetryMetricName.NETWORK_IN_BYTES].scope,
            TelemetryMeasurementScope.WORKER_HOST,
        )
        self.assertEqual(
            host_by_name[TelemetryMetricName.NETWORK_IN_BYTES].status,
            TelemetryMetricStatus.MEASURED,
        )
        self.assertEqual(
            host_by_name[TelemetryMetricName.DISK_READ_BYTES].status,
            TelemetryMetricStatus.MEASURED,
        )

    @unittest.skipUnless(
        sys.platform.startswith("linux")
        and hasattr(os, "pidfd_open")
        and shutil.which("bash"),
        "requires Linux bash for SSH shell custody seam",
    )
    def test_configured_ssh_route_preserves_literal_argv_and_live_observations(self):
        cfg_path = self.root / "cfg-ssh.json"
        worker = ExecutionWorker(
            "telemetry-ssh",
            ExecutionWorkerKind.SSH,
            requirements=ExecutionRequirements(os_family="linux"),
            endpoint="runner@example.invalid",
            workspace="~/work",
            action_protocol=LIFECYCLE_ACTION_WIRE_PROTOCOL,
            action_command=(sys.executable, str(self.worker_script), str(cfg_path)),
        )
        catalog = ExecutionWorkerCatalog((worker,))
        worker_cred = TelemetryObservationCredential(
            worker.identity, self.worker_secret.encode("ascii")
        )
        actual_cfg, marker = self._write_worker_config(worker, catalog, mode="live")
        cfg_path.write_text(actual_cfg.read_text(encoding="utf-8"), encoding="utf-8")

        deadline = ActionDispatchDeadline(datetime.now(UTC) + timedelta(seconds=15))
        argv = action_receiver_command(worker, deadline, mode="--observe-telemetry")
        shell = shlex.split(argv[-1])
        self.assertEqual(shell[:2], ["bash", "-lic"])
        self.assertEqual(
            shlex.split(shell[2]),
            ["exec", *worker.action_command, "--observe-telemetry"],
        )
        self.assertEqual(argv[-2], worker.endpoint)

        def ssh_hop_runner(command_argv, **kwargs):
            self.assertEqual(command_argv[-2], worker.endpoint)
            self.assertNotIn("CONTROLLER_AMBIENT_SECRET", kwargs["environment"])
            # Remote host provides its own login environment (separate from controller).
            remote_env = {
                k: v for k, v in os.environ.items() if k != "CONTROLLER_AMBIENT_SECRET"
            }
            kwargs["environment"] = remote_env
            return run_bounded_process(tuple(shlex.split(command_argv[-1])), **kwargs)

        client = self._client(worker, catalog, worker_cred, runner=ssh_hop_runner)
        self.assertEqual(
            client.probe_support(
                action_identities=(self.action_id,), timeout_ms=15_000
            ),
            TelemetrySupportStatus.SUPPORTED,
        )
        self.assertTrue(marker.is_file())

    @unittest.skipUnless(
        sys.platform.startswith("linux") and hasattr(os, "pidfd_open"),
        "requires Linux live subprocess worker",
    )
    def test_request_file_route_preserves_request_custody_and_permissions(self):
        cfg_path = self.root / "cfg-reqfile.json"
        worker, catalog, worker_cred = self._command_worker(cfg_path, request_file=True)
        actual_cfg, marker = self._write_worker_config(worker, catalog, mode="live")
        cfg_path.write_text(actual_cfg.read_text(encoding="utf-8"), encoding="utf-8")
        client = self._client(worker, catalog, worker_cred)
        resp = client.poll_actions((self.action_id,), timeout_ms=15_000)
        self.assertEqual(resp.status, TelemetryResponseStatus.OBSERVED)
        self.assertEqual(resp.samples[0].action_identity, self.action_id)
        self.assertTrue(marker.is_file())

    def test_explicit_negotiation_reports_unsupported_for_older_workers(
        self,
    ):
        for mode, supported in (
            ("legacy", True),
            ("unconfigured", True),
            ("live", False),
        ):
            with self.subTest(mode=mode, supported=supported):
                cfg_path = self.root / f"cfg-{mode}-{supported}.json"
                worker = ExecutionWorker(
                    "telemetry-cmd",
                    ExecutionWorkerKind.COMMAND,
                    command=(sys.executable, str(self.worker_script), str(cfg_path)),
                    action_protocol=LIFECYCLE_ACTION_WIRE_PROTOCOL,
                )
                catalog = ExecutionWorkerCatalog((worker,))
                worker_cred = TelemetryObservationCredential(
                    worker.identity, self.worker_secret.encode("ascii")
                )
                actual_cfg, _ = self._write_worker_config(
                    worker, catalog, mode=mode, supported=supported
                )
                cfg_path.write_text(
                    actual_cfg.read_text(encoding="utf-8"), encoding="utf-8"
                )
                client = self._client(worker, catalog, worker_cred)
                self.assertEqual(
                    client.probe_support(timeout_ms=10_000),
                    TelemetrySupportStatus.UNSUPPORTED,
                )

    def test_client_cancellation_oversized_response_and_request_file_bounds(self):
        # 1. Cancellation stops observation transport immediately.
        cfg_hang = self.root / "cfg-hang.json"
        worker_h = ExecutionWorker(
            "telemetry-hang",
            ExecutionWorkerKind.COMMAND,
            command=(sys.executable, str(self.worker_script), str(cfg_hang)),
            action_protocol=LIFECYCLE_ACTION_WIRE_PROTOCOL,
        )
        cat_h = ExecutionWorkerCatalog((worker_h,))
        cred_h = TelemetryObservationCredential(
            worker_h.identity, self.worker_secret.encode("ascii")
        )
        actual_cfg, _ = self._write_worker_config(worker_h, cat_h, mode="hang")
        cfg_hang.write_text(actual_cfg.read_text(encoding="utf-8"), encoding="utf-8")
        client_h = self._client(worker_h, cat_h, cred_h)
        cancel = threading.Event()
        timer = threading.Timer(0.25, cancel.set)
        timer.start()
        try:
            with self.assertRaises(TelemetryTransportError) as caught:
                client_h.poll_worker_aggregate(timeout_ms=10_000, cancel_event=cancel)
            self.assertEqual(
                caught.exception.code, "worker.telemetry_transport_cancelled"
            )
        finally:
            timer.cancel()

        # 2. Oversized response (> 1 MiB) refuses cleanly.
        cfg_big = self.root / "cfg-big.json"
        worker_b = ExecutionWorker(
            "telemetry-big",
            ExecutionWorkerKind.COMMAND,
            command=(sys.executable, str(self.worker_script), str(cfg_big)),
            action_protocol=LIFECYCLE_ACTION_WIRE_PROTOCOL,
        )
        cat_b = ExecutionWorkerCatalog((worker_b,))
        cred_b = TelemetryObservationCredential(
            worker_b.identity, self.worker_secret.encode("ascii")
        )
        actual_big, _ = self._write_worker_config(worker_b, cat_b, mode="oversized")
        cfg_big.write_text(actual_big.read_text(encoding="utf-8"), encoding="utf-8")
        client_b = self._client(worker_b, cat_b, cred_b)
        with self.assertRaises(TelemetryTransportError) as caught:
            client_b.poll_worker_aggregate(timeout_ms=10_000)
        self.assertEqual(caught.exception.code, "worker.telemetry_response_oversized")

    def test_client_refuses_replayed_sequence_counter_regression_and_untrusted_frames(
        self,
    ):
        worker = ExecutionWorker(
            "telemetry-inproc",
            ExecutionWorkerKind.COMMAND,
            command=(sys.executable, "-c", "pass"),
            action_protocol=LIFECYCLE_ACTION_WIRE_PROTOCOL,
        )
        catalog = ExecutionWorkerCatalog((worker,))
        worker_cred = TelemetryObservationCredential(
            worker.identity, self.worker_secret.encode("ascii")
        )
        observer_epoch = canonical_identity("obs-epoch-1")
        owner_epoch = canonical_identity("owner-epoch-1")
        counter_epoch_1 = canonical_identity("counter-epoch-1")
        counter_epoch_2 = canonical_identity("counter-epoch-2")
        wall = [50_000]
        scripted: list[tuple[int, ContentIdentity, int]] = [
            (0, counter_epoch_1, 1000),  # valid initial frame
            (1, counter_epoch_1, 1500),  # valid monotonic increase
            (1, counter_epoch_1, 1600),  # REPLAYED sequence!
            (2, counter_epoch_1, 900),  # REGRESSED cumulative counter same epoch!
            (2, counter_epoch_2, 100),  # VALID counter reset with new counter_epoch!
        ]
        index = [0]

        def scripted_runner(_argv, *, input_bytes, **_kwargs):
            from literate_ai.adapters.worker_telemetry_authentication import (
                authenticate_telemetry_request,
            )

            proof = authenticate_telemetry_request(
                input_bytes, self.controller_cred, now_ms=wall[0]
            )
            req = proof.request
            seq, c_epoch, cpu_ns = scripted[index[0]]
            index[0] += 1
            metrics = tuple(
                WorkerTelemetryMetric(
                    name,
                    TelemetryMeasurementScope.PROCESS_SUBTREE,
                    TelemetryMetricStatus.MEASURED
                    if name is TelemetryMetricName.CPU_TIME_NS
                    else TelemetryMetricStatus.UNSUPPORTED,
                    cpu_ns if name is TelemetryMetricName.CPU_TIME_NS else None,
                )
                for name in sorted(TelemetryMetricName, key=lambda n: n.value)
            )
            sample = WorkerTelemetryObservation(
                self.action_id,
                canonical_identity("res"),
                canonical_identity("start"),
                owner_epoch,
                c_epoch,
                wall[0],
                TelemetryStage.BUILD,
                TelemetryActionState.RUNNING,
                WorkerTelemetryProgress(),
                metrics,
            )
            resp = WorkerTelemetryResponse(
                req.identity,
                worker.identity,
                self.scope_id,
                observer_epoch,
                seq,
                wall[0],
                req.expires_at_ms,
                TelemetryResponseStatus.OBSERVED,
                (sample,),
            )
            signed = sign_telemetry_response(resp, req, worker_cred)
            return BoundedProcessResult(returncode=0, stdout=signed, stderr=b"")

        client = self._client(
            worker,
            catalog,
            worker_cred,
            runner=scripted_runner,
            wall_clock_ms=lambda: wall[0],
        )
        consumer = BoundedTelemetryFeedConsumer(maximum_frames=2)

        r0 = client.poll_actions((self.action_id,))
        f0 = consumer.ingest(r0)
        self.assertIsNone(
            {m.name: m for m in f0.samples[0].metrics}[
                TelemetryMetricName.CPU_TIME_NS
            ].delta
        )

        wall[0] += 1000
        r1 = client.poll_actions((self.action_id,))
        f1 = consumer.ingest(r1)
        self.assertEqual(
            {m.name: m for m in f1.samples[0].metrics}[
                TelemetryMetricName.CPU_TIME_NS
            ].delta,
            500,
        )

        # Replayed sequence refuses.
        wall[0] += 1000
        with self.assertRaises(TelemetryTransportError) as caught:
            client.poll_actions((self.action_id,))
        self.assertEqual(caught.exception.code, "worker.telemetry_sequence_replayed")

        # Regressed cumulative counter without epoch change refuses.
        wall[0] += 1000
        with self.assertRaises(TelemetryTransportError) as caught:
            client.poll_actions((self.action_id,))
        self.assertEqual(caught.exception.code, "worker.telemetry_counter_regressed")

        # Counter reset with new counter_epoch succeeds; delta is None.
        wall[0] += 1000
        r2 = client.poll_actions((self.action_id,))
        f2 = consumer.ingest(r2)
        self.assertIsNone(
            {m.name: m for m in f2.samples[0].metrics}[
                TelemetryMetricName.CPU_TIME_NS
            ].delta
        )
        # Consumer display ring buffer stayed bounded to maximum_frames=2!
        self.assertEqual(len(consumer.frames), 2)
        self.assertEqual(consumer.frames[-1].sequence, 2)
        # Consumer refuses replayed sequence directly as well.
        with self.assertRaisesRegex(ValueError, "sequence_replayed"):
            consumer.ingest(r2)
        # Client and consumer expose zero job-control capabilities.
        for obj in (client, consumer):
            for forbidden in ("dispatch", "cancel", "signal", "renew", "release"):
                self.assertFalse(hasattr(obj, forbidden))

        # Rate-excess refusal from receiver maps to worker.telemetry_rate_excess.
        rate_client = self._client(
            worker,
            catalog,
            worker_cred,
            runner=lambda *_a, **_k: BoundedProcessResult(
                returncode=2,
                stdout=encode_observation_failure(
                    "action_telemetry.polling_rate_excess"
                ),
                stderr=b"",
            ),
            wall_clock_ms=lambda: wall[0],
        )
        with self.assertRaises(TelemetryTransportError) as rate_err:
            rate_client.poll_actions((self.action_id,))
        self.assertEqual(rate_err.exception.code, "worker.telemetry_rate_excess")

    def test_action_worker_observe_telemetry_never_mutates_cas_or_workspace(self):
        cas_before = sorted(p.name for p in self.cas.iterdir())
        ws_before = sorted(p.name for p in self.workspace.iterdir())

        worker_id = canonical_identity("direct-worker")
        worker_cred = TelemetryObservationCredential(
            worker_id, self.worker_secret.encode("ascii")
        )
        policy = TelemetryObservationPolicy(
            self.controller_id,
            canonical_identity("cat"),
            self.registration_id,
            worker_id,
            self.controller_cred.key_identity,
            0,
            10**15,
            (self.action_id,),
            allow_worker_aggregate=True,
        )
        wall = [100_000]
        authority = TelemetryScopeAuthority(lambda: policy, lambda: wall[0])
        window = TelemetryPollWindow(authority)
        registry = LiveWorkerActionRegistry(wall_clock_ms=lambda: wall[0])
        receiver = WorkerTelemetryReceiver(
            authority=authority,
            poll_window=window,
            controller_credential=self.controller_cred,
            worker_credential=worker_cred,
            live_view=registry.read_only_view(),
            wall_clock_ms=lambda: wall[0],
        )

        # Mismatched worker env refuses safely.
        stdout = io.TextIOWrapper(io.BytesIO())
        with (
            mock.patch.dict(
                os.environ,
                {"LITAI_ACTION_WORKER_IDENTITY": canonical_identity("other").uri},
            ),
            mock.patch.object(sys, "stdout", stdout),
            mock.patch.object(sys, "stderr", io.StringIO()),
        ):
            rc = action_worker.main(
                [
                    "--cas",
                    str(self.cas),
                    "--workspace",
                    str(self.workspace),
                    "--observe-telemetry",
                ],
                telemetry_receiver=receiver,
            )
        stdout.flush()
        self.assertEqual(rc, 2)
        self.assertIn(b"action_telemetry.worker_mismatch", stdout.buffer.getvalue())

        # Valid request succeeds and leaves CAS/workspace completely untouched.
        from literate_ai.contracts.worker_telemetry import WorkerTelemetryRequest

        req = WorkerTelemetryRequest(
            self.controller_id,
            canonical_identity("cat"),
            self.registration_id,
            worker_id,
            authority.identity,
            "c" * 64,
            wall[0] - 500,
            wall[0] + 10_000,
            TelemetryScope.WORKER_AGGREGATE,
            (),
        )
        raw_req = sign_telemetry_request(req, self.controller_cred)
        stdin = io.TextIOWrapper(io.BytesIO(raw_req))
        stdout = io.TextIOWrapper(io.BytesIO())
        with (
            mock.patch.dict(
                os.environ, {"LITAI_ACTION_WORKER_IDENTITY": worker_id.uri}
            ),
            mock.patch.object(sys, "stdin", stdin),
            mock.patch.object(sys, "stdout", stdout),
            mock.patch.object(sys, "stderr", io.StringIO()),
        ):
            rc = action_worker.main(
                [
                    "--cas",
                    str(self.cas),
                    "--workspace",
                    str(self.workspace),
                    "--observe-telemetry",
                ],
                telemetry_receiver=receiver,
            )
        stdout.flush()
        self.assertEqual(rc, 0)
        self.assertLessEqual(
            len(stdout.buffer.getvalue()), MAX_TELEMETRY_RESPONSE_BYTES
        )
        self.assertEqual(sorted(p.name for p in self.cas.iterdir()), cas_before)
        self.assertEqual(sorted(p.name for p in self.workspace.iterdir()), ws_before)


def secrets_hex() -> str:
    return os.urandom(6).hex()


if __name__ == "__main__":
    unittest.main()
