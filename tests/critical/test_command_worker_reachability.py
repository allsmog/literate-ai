"""Contract, transport, CLI and caller coverage for command-addressed remote workers."""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from literate_ai.adapters.remote_transport import (
    BoundedRemoteProcessRunner,
    RemoteWorkerTransport,
)
from literate_ai.adapters.ssh_transport import SshTransportError
from literate_ai.adapters.worker_capabilities import probe_worker_capabilities
from literate_ai.adapters.worker_cleanup import investigate_worker_cleanup
from literate_ai.adapters.worker_connectivity import (
    test_worker_connection as probe_worker_connection,
)
from literate_ai.adapters.worker_pressure import observe_worker_pressure
from literate_ai.adapters.worker_storage import (
    WorkerStorageBindings,
    observe_worker_storage,
)
from literate_ai.application.worker_cleanup import CleanupRoot, CleanupScanPolicy
from literate_ai.application.worker_pressure import PressurePolicy
from literate_ai.cli.dispatch import main
from literate_ai.contracts import (
    ContractValidationError,
    ExecutionRequirements,
    ExecutionWorker,
    ExecutionWorkerKind,
    StorageRoleCapacityPolicy,
    WorkerCapacityPolicy,
    WorkerReachability,
    canonical_identity,
)
from literate_ai.contracts.worker_capacity import CapacityProbeStatus


def _host_os_family() -> str:
    return {"Darwin": "macos", "FreeBSD": "freebsd", "Windows": "windows"}.get(
        platform.system(), "linux"
    )


def _write_local_posix_connector(directory: Path) -> tuple[Path, Path]:
    adapter = directory / "connector route.py"
    log = directory / "connector-log.jsonl"
    adapter.write_text(
        "import json, pathlib, shutil, subprocess, sys\n"
        f"log = pathlib.Path({str(log)!r})\n"
        "with log.open('a', encoding='utf-8') as handle:\n"
        "    handle.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "op = sys.argv[1]\n"
        "if op == 'execute':\n"
        "    result = subprocess.run(['/bin/sh', '-c', sys.argv[2]])\n"
        "    raise SystemExit(result.returncode)\n"
        "if op in ('upload', 'download'):\n"
        "    shutil.copyfile(sys.argv[2], sys.argv[3])\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(2)\n",
        encoding="utf-8",
    )
    return adapter, log


def _remote_worker(
    worker_id: str,
    adapter: Path,
    workspace: Path,
    *,
    execute_prefix: tuple[str, ...] = (),
    upload_executable: str | None = None,
    download_executable: str | None = None,
) -> ExecutionWorker:
    return ExecutionWorker(
        worker_id,
        ExecutionWorkerKind.REMOTE,
        requirements=ExecutionRequirements(os_family=_host_os_family()),
        workspace=str(workspace),
        lifecycle_executable=sys.executable,
        reachability=WorkerReachability(
            (
                sys.executable,
                str(adapter),
                *execute_prefix,
                "execute",
                "{remote_command}",
            ),
            (
                upload_executable or sys.executable,
                str(adapter),
                "upload",
                "{local_file}",
                "{remote_file}",
            ),
            (
                download_executable or sys.executable,
                str(adapter),
                "download",
                "{remote_file}",
                "{local_file}",
            ),
        ),
    )


class CommandWorkerReachabilityContractTests(unittest.TestCase):
    def test_v2_descriptor_roundtrip_and_v1_compatibility(self) -> None:
        v1_ssh = ExecutionWorker(
            "ssh-node",
            ExecutionWorkerKind.SSH,
            requirements=ExecutionRequirements(os_family="linux"),
            endpoint="user@host.example",
            workspace="~/litai",
        )
        v1_wire = v1_ssh.to_dict()
        self.assertEqual(v1_wire["schema"], ExecutionWorker.SCHEMA)
        self.assertNotIn("reachability", v1_wire)
        self.assertEqual(ExecutionWorker.from_dict(v1_wire), v1_ssh)

        reachability = WorkerReachability(
            ("srun", "--jobid=42", "--", "sh", "-c", "{remote_command}"),
            ("connector", "cp-in", "--scope=ext", "{local_file}", "{remote_file}"),
            ("connector", "cp-out", "--scope=ext", "{remote_file}", "{local_file}"),
        )
        v2_remote = ExecutionWorker(
            "sched-node",
            ExecutionWorkerKind.REMOTE,
            requirements=ExecutionRequirements(os_family="linux"),
            workspace="/scratch/litai",
            lifecycle_executable="/opt/litai/bin/litai",
            slots=4,
            reachability=reachability,
        )
        v2_wire = v2_remote.to_dict()
        self.assertEqual(
            v2_wire["schema"], "urn:literate-ai:schema:v2:execution-worker"
        )
        self.assertNotIn("endpoint", v2_wire)
        self.assertNotIn("transport", v2_wire)
        decoded = ExecutionWorker.from_dict(v2_wire)
        self.assertEqual(decoded, v2_remote)
        self.assertEqual(decoded.identity, v2_remote.identity)

    def test_reachability_rejects_invalid_budgets_characters_and_placeholders(
        self,
    ) -> None:
        valid_upload = ("tool", "up", "{local_file}", "{remote_file}")
        valid_download = ("tool", "down", "{remote_file}", "{local_file}")
        valid_execute = ("tool", "exec", "{remote_command}")

        # Boundary positives: 128 args and 4096-char arg are accepted.
        max_exec = ("tool", *("a",) * 126, "{remote_command}")
        self.assertEqual(len(max_exec), 128)
        WorkerReachability(max_exec, valid_upload, valid_download)
        WorkerReachability(
            ("tool", "x" * 4096, "{remote_command}"), valid_upload, valid_download
        )

        bad_execute_vectors = [
            (),
            ("tool", *("a",) * 127, "{remote_command}"),  # 129 args
            ("tool", "x" * 4097, "{remote_command}"),  # >4096 chars
            ("tool", "", "{remote_command}"),
            ("tool", "bad\x00arg", "{remote_command}"),
            ("tool", "bad\narg", "{remote_command}"),
            ("tool", "bad\rarg", "{remote_command}"),
            ("{remote_command}",),  # executable substitution
            ("tool", "exec"),  # missing placeholder
            ("tool", "{remote_command}", "{remote_command}"),  # duplicate
            ("tool", "prefix-{remote_command}"),  # partial
            ("tool", "{unknown}", "{remote_command}"),  # unknown placeholder
            ("tool", "{local_file}", "{remote_command}"),  # cross-op placeholder
        ]
        for vector in bad_execute_vectors:
            with self.subTest(execute=vector[:3], length=len(vector)):
                with self.assertRaises(ContractValidationError):
                    WorkerReachability(vector, valid_upload, valid_download)

        bad_upload_vectors = [
            ("{local_file}", "{remote_file}"),  # executable substitution
            ("tool", "{local_file}"),  # missing remote_file
            ("tool", "{local_file}", "{remote_file}", "{local_file}"),  # duplicate
            ("tool", "x:{local_file}", "{remote_file}"),  # partial
            ("tool", "{local_file}", "{remote_command}"),  # wrong placeholder
        ]
        for vector in bad_upload_vectors:
            with self.subTest(upload=vector):
                with self.assertRaises(ContractValidationError):
                    WorkerReachability(valid_execute, vector, valid_download)

    def test_v2_remote_worker_rejects_ssh_fields_and_missing_requirements(self) -> None:
        routes = WorkerReachability(
            ("tool", "exec", "{remote_command}"),
            ("tool", "up", "{local_file}", "{remote_file}"),
            ("tool", "down", "{remote_file}", "{local_file}"),
        )
        with self.assertRaises(ContractValidationError):
            ExecutionWorker(
                "bad-ssh",
                ExecutionWorkerKind.SSH,
                endpoint="user@host.example",
                workspace="~/litai",
                reachability=routes,
            )
        with self.assertRaises(ContractValidationError):
            ExecutionWorker(
                "bad-remote-endpoint",
                ExecutionWorkerKind.REMOTE,
                requirements=ExecutionRequirements(os_family="linux"),
                endpoint="user@host.example",
                workspace="/tmp/litai",
                lifecycle_executable="/usr/bin/litai",
                reachability=routes,
            )
        with self.assertRaises(ContractValidationError):
            ExecutionWorker(
                "bad-remote-os",
                ExecutionWorkerKind.REMOTE,
                requirements=ExecutionRequirements(),
                workspace="/tmp/litai",
                lifecycle_executable="/usr/bin/litai",
                reachability=routes,
            )
        with self.assertRaises(ContractValidationError):
            ExecutionWorker(
                "bad-remote-launcher",
                ExecutionWorkerKind.REMOTE,
                requirements=ExecutionRequirements(os_family="linux"),
                workspace="/tmp/litai",
                lifecycle_executable=None,
                reachability=routes,
            )

    def test_jump_and_scheduler_arguments_preserve_literal_quoting(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            worker = ExecutionWorker(
                "jump-sched",
                ExecutionWorkerKind.REMOTE,
                requirements=ExecutionRequirements(os_family="linux"),
                workspace="/scratch/litai",
                lifecycle_executable="/opt/litai/bin/litai",
                reachability=WorkerReachability(
                    (
                        sys.executable,
                        "-J",
                        "bastion.internal",
                        "srun",
                        "--partition=gpu",
                        "{remote_command}",
                    ),
                    (sys.executable, "upload", "{local_file}", "{remote_file}"),
                    (sys.executable, "download", "{remote_file}", "{local_file}"),
                ),
            )
            transport = RemoteWorkerTransport(worker)
            tricky_cmd = "echo 'a b' \"$HOME\" $(uname) ; true"
            argv = transport.execute_arguments(tricky_cmd, 15, login_shell=True)
            self.assertEqual(argv[-1], tricky_cmd)
            self.assertEqual(
                argv[1:5], ("-J", "bastion.internal", "srun", "--partition=gpu")
            )

            local_file = root / "staged $(file) ; name.bin"
            local_file.write_bytes(b"payload")
            up_argv = transport.upload_arguments(
                local_file, "/remote/dir ; $(x)/staged.bin", 15
            )
            self.assertEqual(up_argv[2], str(local_file))
            self.assertEqual(up_argv[3], "/remote/dir ; $(x)/staged.bin")

            # Download requires the exact evidence archive path suffix.
            with self.assertRaises(SshTransportError) as bad_dl:
                transport.download_arguments(
                    "/remote/other.tar.gz", root / "out.tar.gz", 15
                )
            self.assertEqual(bad_dl.exception.code, "execution.remote_source_invalid")


@unittest.skipUnless(os.name == "posix", "POSIX command-addressed worker tests")
class CommandWorkerReachabilityPosixTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="cmd-worker-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.adapter, self.log = _write_local_posix_connector(self.root)
        self.worker = _remote_worker("route-1", self.adapter, self.root)

    def _run_cli(
        self, *args: str, config: Path, interactive: bool = False
    ) -> tuple[int, str, str]:
        class _TtyStringIO(io.StringIO):
            def isatty(self) -> bool:
                return interactive

        stdout = _TtyStringIO()
        stderr = io.StringIO()
        status = main(
            ["worker", *args, "--worker-config", str(config)],
            stdout=stdout,
            stderr=stderr,
        )
        return status, stdout.getvalue(), stderr.getvalue()

    def test_cli_human_list_show_update_and_missing_transfer_diagnostics(self) -> None:
        config = self.root / "workers.json"
        descriptor = self.root / "route-1.json"
        descriptor.write_text(json.dumps(self.worker.to_dict()), encoding="utf-8")

        status, out, err = self._run_cli(
            "add", "route-1", "--file", str(descriptor), config=config, interactive=True
        )
        self.assertEqual(status, 0, err)
        self.assertIn("add: route-1", out)

        # Human output for list/show must handle v2 remote workers without endpoint.
        status, listed, err = self._run_cli("list", config=config, interactive=True)
        self.assertEqual(status, 0, err)
        self.assertIn("route-1", listed)
        self.assertIn("remote", listed)
        self.assertIn("reachability", listed)

        status, shown, err = self._run_cli(
            "show", "route-1", config=config, interactive=True
        )
        self.assertEqual(status, 0, err)
        self.assertIn("route-1", shown)
        self.assertIn("reachability", shown)

        # Updating slots preserves the v2 reachability routes.
        status, _, err = self._run_cli(
            "update", "route-1", "--slots", "3", config=config
        )
        self.assertEqual(status, 0, err)
        status, shown_json, err = self._run_cli(
            "show", "route-1", "--json", config=config
        )
        self.assertEqual(status, 0, err)
        parsed = json.loads(shown_json)["result"]["workers"][0]
        self.assertEqual(parsed["slots"], 3)
        self.assertEqual(
            parsed["reachability"]["schema"],
            "urn:literate-ai:schema:v2:worker-reachability",
        )

        # Execute-only registration with an unavailable upload binary must fail
        # connectivity with cause="client-unavailable", not qualify the worker.
        broken = _remote_worker(
            "broken-transfer",
            self.adapter,
            self.root,
            upload_executable="/nonexistent-litai-upload-binary",
        )
        broken_file = self.root / "broken.json"
        broken_file.write_text(json.dumps(broken.to_dict()), encoding="utf-8")
        status, _, err = self._run_cli(
            "add", "broken-transfer", "--file", str(broken_file), config=config
        )
        self.assertEqual(status, 0, err)
        status, tested_json, err = self._run_cli(
            "test", "--worker-id", "broken-transfer", "--json", config=config
        )
        self.assertEqual(status, 1)
        row = json.loads(tested_json)["result"]["workers"][0]
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["cause"], "client-unavailable")
        self.assertIn("upload", row["diagnostic"])

    def test_connectivity_distinguishes_auth_failure_and_handshake_failure(
        self,
    ) -> None:
        auth_adapter = self.root / "auth-fail.py"
        auth_adapter.write_text(
            "import sys\n"
            "sys.stderr.write('Permission denied (publickey).\\n')\n"
            "raise SystemExit(255)\n",
            encoding="utf-8",
        )
        auth_worker = _remote_worker("auth-fail", auth_adapter, self.root)
        auth_result = probe_worker_connection(auth_worker, timeout_seconds=10)
        self.assertEqual(auth_result["status"], "failed")
        self.assertEqual(auth_result["cause"], "authentication")

        silent_adapter = self.root / "silent.py"
        silent_adapter.write_text("raise SystemExit(0)\n", encoding="utf-8")
        silent_worker = _remote_worker("silent", silent_adapter, self.root)
        handshake_result = probe_worker_connection(silent_worker, timeout_seconds=10)
        self.assertEqual(handshake_result["status"], "failed")
        self.assertEqual(handshake_result["cause"], "handshake")

    def test_all_worker_probes_share_the_command_addressed_route(self) -> None:
        # 1. Connectivity nonce handshake
        conn = probe_worker_connection(self.worker, timeout_seconds=10)
        self.assertEqual(conn["status"], "passed", conn)

        # 2. Native hardware capability observation
        observation = probe_worker_capabilities(self.worker, timeout_seconds=15)
        self.assertEqual(observation.worker_id, self.worker.worker_id)
        self.assertEqual(observation.os_family, _host_os_family())
        self.assertGreaterEqual(observation.logical_cpu_cores, 1)
        self.assertGreater(observation.memory_mib, 0)

        # 3. Storage probe through the same command route
        storage_bindings = WorkerStorageBindings(
            self.worker,
            _host_os_family(),
            (
                ("cache", str(self.root)),
                ("output", str(self.root)),
                ("temp", str(self.root)),
                ("workspace", str(self.root)),
            ),
            sys.executable,
            None,
        )
        storage_policy = WorkerCapacityPolicy(
            tuple(
                StorageRoleCapacityPolicy(role, role, 0, 1, 0, 0, 0, False, False)
                for role in ("cache", "output", "temp", "workspace")
            ),
            write_heavy=False,
            maximum_age_ms=60_000,
            probe_timeout_ms=10_000,
            maximum_retries=0,
            warning_headroom_bytes=1,
            storage_bindings_identity=storage_bindings.identity,
        )
        storage_obs = observe_worker_storage(
            storage_bindings, storage_policy, job_identity=None
        )
        self.assertEqual(
            storage_obs.samples[0].available_bytes.status,
            CapacityProbeStatus.MEASURED,
        )
        self.assertGreater(storage_obs.samples[0].available_bytes.value, 0)

        # 4. Pressure probe through the same command route
        pressure_policy = PressurePolicy(2, 9900, 1, 10**12, 0, 10)
        pressure_samples = observe_worker_pressure(storage_bindings, pressure_policy)
        self.assertEqual(len(pressure_samples), 2)
        self.assertTrue(
            all(
                sample.available_memory_bytes.status is CapacityProbeStatus.MEASURED
                for sample in pressure_samples
            )
        )

        # 5. Cleanup investigation through the same command route
        candidate_dir = self.root / "stale-build"
        candidate_dir.mkdir()
        (candidate_dir / "artifact.bin").write_bytes(b"z" * 64)
        cleanup_policy = CleanupScanPolicy(
            (
                CleanupRoot(
                    "workspace-cache",
                    str(self.root),
                    "task-owned",
                    "rebuild from source",
                    (".active",),
                    (".done",),
                    ("rm", "-rf", "{target}"),
                ),
            ),
            deadline_ms=10_000,
            maximum_entries=500,
            maximum_depth=3,
            minimum_candidate_bytes=1,
        )
        investigation = investigate_worker_cleanup(storage_bindings, cleanup_policy)
        self.assertEqual(investigation.status, "complete")
        self.assertGreaterEqual(investigation.scanned_entries, 1)

        # All five callers invoked the declared connector route.
        calls = [
            json.loads(line)
            for line in self.log.read_text(encoding="utf-8").splitlines()
        ]
        self.assertGreaterEqual(len(calls), 5)
        self.assertTrue(all(call[0] == "execute" for call in calls))

    def test_pressure_and_cleanup_handle_missing_transfer_binary_gracefully(
        self,
    ) -> None:
        broken = _remote_worker(
            "broken-route",
            self.adapter,
            self.root,
            download_executable="/nonexistent-litai-download-binary",
        )
        bindings = SimpleNamespace(
            worker=broken,
            os_family=_host_os_family(),
            python_executable=sys.executable,
            health_command=None,
        )
        pressure_policy = PressurePolicy(2, 9900, 1, 10**12, 0, 0)
        samples = observe_worker_pressure(bindings, pressure_policy)
        self.assertEqual(len(samples), 2)
        self.assertTrue(
            all(
                sample.available_memory_bytes.status is CapacityProbeStatus.UNSUPPORTED
                for sample in samples
            )
        )

        cleanup_policy = CleanupScanPolicy(
            (
                CleanupRoot(
                    "workspace-cache",
                    str(self.root),
                    "task-owned",
                    "rebuild",
                    (),
                    (),
                    ("rm", "-rf", "{target}"),
                ),
            ),
            deadline_ms=5_000,
            maximum_entries=100,
            maximum_depth=2,
            minimum_candidate_bytes=1,
        )
        investigation = investigate_worker_cleanup(bindings, cleanup_policy)
        self.assertEqual(investigation.status, "unsupported")

    def test_upload_refuses_source_mutation_and_runner_enforces_stdout_limit(
        self,
    ) -> None:
        mutating_adapter = self.root / "mutating.py"
        mutating_adapter.write_text(
            "import pathlib, shutil, sys\n"
            "op = sys.argv[1]\n"
            "if op == 'upload':\n"
            "    src = pathlib.Path(sys.argv[2])\n"
            "    shutil.copyfile(src, sys.argv[3])\n"
            "    src.write_bytes(b'MUTATED!' + src.read_bytes()[8:])\n"
            "raise SystemExit(0)\n",
            encoding="utf-8",
        )
        mutating_worker = _remote_worker("mutating", mutating_adapter, self.root)
        transport = RemoteWorkerTransport(mutating_worker)
        source = self.root / "source.bin"
        source.write_bytes(b"ORIGINAL" + b"0" * 1024)
        with self.assertRaises(SshTransportError) as caught:
            transport.upload(
                source,
                str(self.root / "uploaded.bin"),
                cwd=self.root,
                timeout_seconds=10,
            )
        self.assertEqual(caught.exception.code, "execution.remote_source_changed")

        # Stdout overflow is bounded and terminated cleanly.
        runner = BoundedRemoteProcessRunner()
        with self.assertRaises(SshTransportError) as overflow:
            runner.run(
                (
                    sys.executable,
                    "-c",
                    "import sys; sys.stdout.buffer.write(b'A' * (3 * 1024 * 1024))",
                ),
                cwd=self.root,
                timeout_seconds=10,
            )
        self.assertEqual(overflow.exception.code, "execution.ssh_output_too_large")

    def test_upload_and_download_roundtrip_preserves_exact_bytes_and_identity(
        self,
    ) -> None:
        transport = RemoteWorkerTransport(self.worker)
        payload = os.urandom(131072)
        expected_digest = hashlib.sha256(payload).hexdigest()
        source = self.root / "bundle.bin"
        source.write_bytes(payload)
        remote_dir = self.root / "remote-stage"
        remote_dir.mkdir()
        remote_archive = remote_dir / "remote-evidence.tar.gz"

        up = transport.upload(
            source, str(remote_archive), cwd=self.root, timeout_seconds=10
        )
        self.assertEqual(up.returncode, 0)
        self.assertEqual(remote_archive.read_bytes(), payload)

        downloaded = self.root / "downloaded-evidence.tar.gz"
        dl = transport.download(
            str(remote_archive),
            downloaded,
            cwd=self.root,
            timeout_seconds=10,
            maximum_bytes=len(payload),
            expected_digest=expected_digest,
        )
        self.assertEqual(dl.returncode, 0)
        self.assertEqual(downloaded.read_bytes(), payload)
        self.assertEqual(downloaded.stat().st_mode & 0o777, 0o600)
        self.assertEqual(downloaded.stat().st_nlink, 1)
        self.assertEqual(
            canonical_identity(self.worker.to_dict()), self.worker.identity
        )


if __name__ == "__main__":
    unittest.main()
