"""Real child-provider tests for managed lease reconciliation, expiry, and reaping."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from literate_ai._cache_lock import exclusive_cache_lock
from literate_ai.adapters import worker_lease_management as leases
from literate_ai.adapters import worker_provisioning as provisioner
from literate_ai.adapters.execution_dispatch import (
    ExecutionDispatchAdapterError,
    SshExecutionDispatcher,
)
from literate_ai.adapters.worker_registry import change_registry, read_registry
from literate_ai.cli.dispatch import main
from literate_ai.contracts import (
    ContentIdentity,
    ContentReference,
    DispatchResultStatus,
    ExecutionDispatchRequest,
    ExecutionDispatchResult,
    ExecutionRequirements,
    ExecutionWorker,
    ExecutionWorkerCatalog,
    ExecutionWorkerKind,
    LifecycleDispatchAction,
    ObservedExecutionEnvironment,
    RemoteEvidenceCustodyReceipt,
    RemoteLifecycleEvidenceManifest,
    canonical_identity,
)
from literate_ai.contracts.worker_provisioning import WorkerProvisioner
from tests.support.symlinks import symlinks_followable


class WorkerLeaseReconciliationTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.config_dir = self.root / "config"
        self.state_dir = self.root / "state"
        self.config = self.config_dir / "worker-provisioner.json"
        self.state = self.state_dir / "worker-provisioning"
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.state.mkdir(parents=True, exist_ok=True)
        self.catalog = self.root / "workers.json"
        self.modes = self.root / "modes"
        self.modes.mkdir(parents=True, exist_ok=True)
        self.script = (
            Path(__file__).resolve().parents[1]
            / "support/fixtures_worker_lease_reconcile_peer.py"
        )
        base_worker = ExecutionWorker(
            "placeholder-worker",
            ExecutionWorkerKind.SSH,
            endpoint="user@example.invalid",
            workspace="~/litai",
        )
        (self.root / "worker.json").write_text(
            json.dumps(base_worker.to_dict()), encoding="utf-8"
        )
        self.settings = WorkerProvisioner(
            (sys.executable, str(self.script), str(self.root), "allocate"),
            enabled=True,
            timeout_seconds=2,
            management_command=(
                sys.executable,
                str(self.script),
                str(self.root),
                "manage",
            ),
        )
        provisioner.configure(self.config, self.settings)
        self.env = {
            **os.environ,
            "LITAI_CONFIG_DIR": str(self.config_dir),
            "LITAI_STATE_DIR": str(self.state_dir),
        }

    def set_mode(self, worker_id: str, mode: str) -> None:
        (self.modes / f"{worker_id}.txt").write_text(mode, encoding="utf-8")

    def launch(self, worker_id: str, request_id: str | None = None) -> dict:
        return provisioner.provision(
            self.config,
            self.state,
            self.catalog,
            worker_id,
            request_id or f"req-{worker_id}",
            ExecutionRequirements(),
            "host",
            {},
            self.env,
        )

    def calls(self) -> list:
        path = self.root / "calls"
        if not path.exists():
            return []
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line
        ]

    def released(self) -> dict[str, list[str]]:
        path = self.root / "released.json"
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def record(self, worker_id: str) -> dict:
        return provisioner.read_record(
            provisioner.operation_path(self.state, worker_id)
        )

    def _entry_by_id(self, report: dict, worker_id: str) -> dict:
        for item in report["entries"]:
            if item["worker_id"] == worker_id:
                return item
        raise AssertionError(
            f"worker_id {worker_id!r} missing from {report['entries']}"
        )

    def _make_request(
        self, worker: ExecutionWorker, *, timeout_seconds: int = 30
    ) -> ExecutionDispatchRequest:
        digest = ContentIdentity.parse_uri("sha256:" + "1" * 64)
        return ExecutionDispatchRequest(
            LifecycleDispatchAction.BUILD,
            "component://fixture/app",
            "components/app",
            worker.target_profile,
            (),
            worker.identity,
            worker.requirements,
            (),
            (),
            digest,
            digest,
            digest,
            digest,
            digest,
            digest,
            digest,
            None,
            timeout_seconds,
        )

    def _evidence_result(
        self,
        worker: ExecutionWorker,
        request: ExecutionDispatchRequest,
        *,
        with_receipt: bool,
    ) -> ExecutionDispatchResult:
        digest = ContentIdentity.parse_uri("sha256:" + "1" * 64)
        environment = ObservedExecutionEnvironment(
            "linux",
            "fixture",
            "x86_64",
            1,
            1024,
            toolchain_identities=(request.toolchain_identity,),
        )
        manifest = RemoteLifecycleEvidenceManifest(
            request.identity,
            request.authority_identity,
            worker.identity,
            ContentIdentity.parse_uri("sha256:" + "2" * 64),
            request.source_identity,
            request.specification_identity,
            request.flavor_identity,
            request.toolchain_identity,
            request.source_index_identity,
            request.model_scope_identity,
            request.action.value,
            DispatchResultStatus.PASSED.value,
            digest,
            canonical_identity(environment.to_dict()),
            digest,
            False,
            (),
            (),
            None,
            "0" * 32,
        )
        bundle_id = ContentIdentity.parse_uri("sha256:" + "3" * 64)
        receipt = (
            RemoteEvidenceCustodyReceipt(
                request.identity,
                worker.identity,
                manifest.identity,
                bundle_id,
                ContentIdentity.parse_uri("sha256:" + "4" * 64),
                (),
                digest,
                ContentIdentity.parse_uri("sha256:" + "5" * 64),
            )
            if with_receipt
            else None
        )
        return ExecutionDispatchResult(
            request.identity,
            worker.identity,
            None,
            DispatchResultStatus.PASSED,
            environment,
            0,
            ContentReference("artifact-export", "cas:artifact", digest),
            digest,
            evidence_manifest=manifest,
            evidence_reference=ContentReference(
                "remote-lifecycle-evidence",
                "staged:remote-evidence.tar.gz",
                bundle_id,
            ),
            custody_receipt=receipt,
        )

    def test_reconcile_enforces_expiry_without_active_job_and_reaps_idempotently(
        self,
    ) -> None:
        self.launch("expired-worker")
        self.launch("live-worker")
        self.set_mode("expired-worker", "expired")
        self.set_mode("live-worker", "ok")

        observed = leases.reconcile_leases(
            self.config, self.state, self.env, reap=False
        )
        self.assertTrue(observed["ok"])
        self.assertEqual(observed["schema"], leases.RECONCILIATION_SCHEMA)
        self.assertEqual(observed["scanned"], 2)
        exp = self._entry_by_id(observed, "expired-worker")
        live = self._entry_by_id(observed, "live-worker")
        self.assertEqual(exp["action"], "expired")
        self.assertTrue(exp["reap_eligible"])
        self.assertTrue(exp["unregistered"])
        self.assertEqual(live["action"], "active")
        self.assertFalse(live["reap_eligible"])
        self.assertEqual(
            [w.worker_id for w in read_registry(self.catalog).workers],
            ["live-worker"],
        )
        self.assertEqual(self.released(), {})

        reaped = leases.reconcile_leases(self.config, self.state, self.env, reap=True)
        self.assertTrue(reaped["ok"])
        self.assertEqual(
            self._entry_by_id(reaped, "expired-worker")["action"], "reaped"
        )
        self.assertEqual(
            self._entry_by_id(reaped, "expired-worker")["status_after"], "released"
        )
        self.assertEqual(self._entry_by_id(reaped, "live-worker")["action"], "active")
        self.assertEqual(len(self.released()["expired-worker"]), 1)
        self.assertNotIn("live-worker", self.released())

        calls_before_repeat = len(self.calls())
        repeated = leases.reconcile_leases(self.config, self.state, self.env, reap=True)
        self.assertTrue(repeated["ok"])
        repeat_exp = self._entry_by_id(repeated, "expired-worker")
        self.assertEqual(repeat_exp["action"], "already_released")
        self.assertFalse(repeat_exp["provider_invoked"])
        self.assertEqual(len(self.released()["expired-worker"]), 1)
        # Only live-worker should have triggered an observe call on repeat.
        self.assertEqual(len(self.calls()), calls_before_repeat + 1)
        self.assertEqual(
            [w.worker_id for w in read_registry(self.catalog).workers],
            ["live-worker"],
        )

    def test_active_in_flight_lease_with_valid_headroom_is_protected_and_unmutated(
        self,
    ) -> None:
        self.launch("active-worker")
        self.launch("expired-worker")
        self.set_mode("active-worker", "ok")
        self.set_mode("expired-worker", "expired")

        active = next(
            w
            for w in read_registry(self.catalog).workers
            if w.worker_id == "active-worker"
        )
        request = self._make_request(active)
        result = self._evidence_result(active, request, with_receipt=True)
        entered, finish = Event(), Event()

        def execute(*_args, **_kwargs):
            entered.set()
            if not finish.wait(5):
                raise AssertionError("active dispatch fixture was not released")
            return result

        dispatcher = SshExecutionDispatcher(
            SimpleNamespace(execute=execute),
            environment=self.env,
        )
        active_path = provisioner.operation_path(self.state, "active-worker")
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(dispatcher.dispatch, active, request, cwd=self.root)
            try:
                self.assertTrue(entered.wait(5))
                before_bytes = active_path.read_bytes()
                active_calls_before = sum(
                    1 for _, req in self.calls() if req["worker_id"] == "active-worker"
                )
                report = leases.reconcile_leases(
                    self.config, self.state, self.env, reap=True
                )
                self.assertTrue(report["ok"])
                active_entry = self._entry_by_id(report, "active-worker")
                self.assertEqual(active_entry["action"], "protected")
                self.assertEqual(active_entry["reason"], "active_dispatch")
                self.assertFalse(active_entry["provider_invoked"])
                self.assertFalse(active_entry["unregistered"])
                self.assertEqual(active_path.read_bytes(), before_bytes)
                active_calls_after = sum(
                    1 for _, req in self.calls() if req["worker_id"] == "active-worker"
                )
                self.assertEqual(active_calls_after, active_calls_before)
                self.assertEqual(
                    self._entry_by_id(report, "expired-worker")["action"], "reaped"
                )
                self.assertEqual(
                    [w.worker_id for w in read_registry(self.catalog).workers],
                    ["active-worker"],
                )
            finally:
                finish.set()
            completed = running.result(timeout=5)
        self.assertEqual(completed.status, DispatchResultStatus.PASSED)
        self.assertEqual(self.record("active-worker")["dispatch"]["state"], "complete")

    def test_past_deadline_active_dispatch_unregisters_but_retains_cleanup_authority(
        self,
    ) -> None:
        self.launch("draining-worker")
        self.set_mode("draining-worker", "ok")
        worker = read_registry(self.catalog).workers[0]
        request = self._make_request(worker)
        path = provisioner.operation_path(self.state, "draining-worker")
        record = self.record("draining-worker")
        past = (
            (datetime.now(UTC) - timedelta(minutes=10))
            .isoformat()
            .replace("+00:00", "Z")
        )
        attempt = "a" * 64
        record["dispatch"] = {
            "schema": "literate-ai/worker-lease-dispatch@1",
            "attempt": attempt,
            "request_identity": request.identity.uri,
            "worker_identity": worker.identity.uri,
            "deadline_at": past,
            "state": "active",
            "cancellation_requested": False,
        }
        provisioner.write_private(path, record, limit=leases.MAX_RECORD_BYTES)
        self.set_mode("draining-worker", "expired")

        report = leases.reconcile_leases(self.config, self.state, self.env, reap=True)
        self.assertTrue(report["ok"])
        entry = self._entry_by_id(report, "draining-worker")
        self.assertEqual(entry["action"], "retained")
        self.assertEqual(entry["reason"], "active_dispatch_draining")
        self.assertTrue(entry["unregistered"])
        self.assertEqual(entry["attempt"], attempt)
        self.assertEqual(read_registry(self.catalog).workers, ())
        self.assertEqual(self.released(), {})
        self.assertEqual(self.record("draining-worker")["status"], "registered")

    def test_uncertain_and_unverified_custody_dispatches_are_retained_fail_closed(
        self,
    ) -> None:
        self.launch("uncertain-worker")
        self.set_mode("uncertain-worker", "ok")
        worker = read_registry(self.catalog).workers[0]
        request = self._make_request(worker)
        unverified = self._evidence_result(worker, request, with_receipt=False)
        dispatcher = SshExecutionDispatcher(
            SimpleNamespace(execute=lambda *_a, **_k: unverified),
            environment=self.env,
        )
        with self.assertRaises(ExecutionDispatchAdapterError) as raised:
            dispatcher.dispatch(worker, request, cwd=self.root)
        self.assertEqual(
            raised.exception.code, "execution.managed_custody_receipt_missing"
        )
        attempt = self.record("uncertain-worker")["dispatch"]["attempt"]

        # Even after provider expiry, reaping must retain cleanup authority fail-closed.
        self.set_mode("uncertain-worker", "expired")
        report = leases.reconcile_leases(self.config, self.state, self.env, reap=True)
        self.assertTrue(report["ok"])
        entry = self._entry_by_id(report, "uncertain-worker")
        self.assertEqual(entry["action"], "retained")
        self.assertEqual(entry["reason"], "uncertain_dispatch_custody")
        self.assertEqual(entry["attempt"], attempt)
        self.assertTrue(entry["unregistered"])
        self.assertEqual(self.released(), {})
        self.assertEqual(read_registry(self.catalog).workers, ())

        # Explicit operator cancellation with lost release reply becomes reapable
        # via the saved idempotency key on reconciliation.
        self.set_mode("uncertain-worker", "lost-release")
        with self.assertRaises(ExecutionDispatchAdapterError):
            leases.manage_lease(
                self.config,
                self.state,
                "uncertain-worker",
                self.env,
                operation="release",
                cancel_attempt=attempt,
            )
        saved_nonce = self.record("uncertain-worker")["management"]["release_request"][
            "nonce"
        ]
        self.set_mode("uncertain-worker", "ok")
        completed = leases.reconcile_leases(
            self.config, self.state, self.env, reap=True
        )
        self.assertTrue(completed["ok"])
        reaped = self._entry_by_id(completed, "uncertain-worker")
        self.assertEqual(reaped["action"], "reaped")
        self.assertEqual(reaped["reason"], "release_completed")
        self.assertEqual(
            self.record("uncertain-worker")["management"]["release_request"]["nonce"],
            saved_nonce,
        )
        self.assertEqual(len(self.released()["uncertain-worker"]), 1)

    def test_completed_dispatch_with_missing_custody_receipt_is_retained_fail_closed(
        self,
    ) -> None:
        self.launch("tampered-custody")
        self.set_mode("tampered-custody", "ok")
        worker = read_registry(self.catalog).workers[0]
        request = self._make_request(worker)
        digest = ContentIdentity.parse_uri("sha256:" + "1" * 64)
        path = provisioner.operation_path(self.state, "tampered-custody")
        record = self.record("tampered-custody")
        record["dispatch"] = {
            "schema": "literate-ai/worker-lease-dispatch@1",
            "attempt": "b" * 64,
            "request_identity": request.identity.uri,
            "worker_identity": worker.identity.uri,
            "deadline_at": (datetime.now(UTC) - timedelta(minutes=1))
            .isoformat()
            .replace("+00:00", "Z"),
            "state": "complete",
            "cancellation_requested": False,
            "terminal_outcome": {
                "result_identity": digest.uri,
                "status": "passed",
                "exit_status": 0,
                "custody_receipt_identity": None,
                "evidence_manifest_identity": digest.uri,
                "evidence_reference_identity": digest.uri,
            },
        }
        provisioner.write_private(path, record, limit=leases.MAX_RECORD_BYTES)
        self.set_mode("tampered-custody", "expired")

        report = leases.reconcile_leases(self.config, self.state, self.env, reap=True)
        self.assertTrue(report["ok"])
        entry = self._entry_by_id(report, "tampered-custody")
        self.assertEqual(entry["action"], "retained")
        self.assertEqual(entry["reason"], "uncertain_dispatch_custody")
        self.assertEqual(self.released(), {})

    def test_orphaned_uncertain_allocations_and_pending_releases_reap_idempotently(
        self,
    ) -> None:
        for wid in ("orphan-absent", "orphan-pending", "orphan-recovered"):
            self.set_mode(wid, "lost-allocation")
            with self.assertRaises(ExecutionDispatchAdapterError):
                self.launch(wid)
            self.assertEqual(self.record(wid)["status"], "uncertain")

        self.launch("provider-gone")
        self.set_mode("orphan-absent", "absent")
        self.set_mode("orphan-pending", "pending")
        self.set_mode("orphan-recovered", "ok")
        self.set_mode("provider-gone", "already-released")

        dry = leases.reconcile_leases(self.config, self.state, self.env, reap=False)
        self.assertTrue(dry["ok"])
        self.assertEqual(self._entry_by_id(dry, "orphan-absent")["action"], "orphaned")
        self.assertTrue(self._entry_by_id(dry, "orphan-absent")["reap_eligible"])
        self.assertEqual(self._entry_by_id(dry, "orphan-pending")["action"], "orphaned")
        self.assertEqual(
            self._entry_by_id(dry, "orphan-recovered")["reason"], "recovered_ready"
        )
        self.assertEqual(
            self._entry_by_id(dry, "provider-gone")["action"], "already_released"
        )
        self.assertEqual(
            self._entry_by_id(dry, "provider-gone")["reason"], "provider_released"
        )
        self.assertEqual(self.released(), {})

        reap_pass = leases.reconcile_leases(
            self.config, self.state, self.env, reap=True
        )
        self.assertTrue(reap_pass["ok"])
        self.assertEqual(
            self._entry_by_id(reap_pass, "orphan-absent")["action"], "reaped"
        )
        self.assertEqual(
            self._entry_by_id(reap_pass, "orphan-pending")["action"], "releasing"
        )
        self.assertEqual(
            self._entry_by_id(reap_pass, "orphan-recovered")["action"], "active"
        )
        pending_nonce = self.record("orphan-pending")["management"]["release_request"][
            "nonce"
        ]

        # Disabling allocation still allows bounded reaping to finish pending release.
        provisioner.configure(self.config, enabled=False)
        self.set_mode("orphan-pending", "ok")
        final = leases.reconcile_leases(self.config, self.state, self.env, reap=True)
        self.assertTrue(final["ok"])
        self.assertEqual(self._entry_by_id(final, "orphan-pending")["action"], "reaped")
        self.assertEqual(
            self._entry_by_id(final, "orphan-pending")["reason"], "release_completed"
        )
        self.assertEqual(
            self.record("orphan-pending")["management"]["release_request"]["nonce"],
            pending_nonce,
        )
        self.assertEqual(len(self.released()["orphan-pending"]), 1)

    def test_concurrent_lock_contention_and_parallel_reconcile_serialization(
        self,
    ) -> None:
        self.launch("contended-worker")
        self.launch("free-worker")
        self.set_mode("contended-worker", "expired")
        self.set_mode("free-worker", "expired")

        lock_path = provisioner.operation_path(
            self.state, "contended-worker"
        ).with_suffix(".lock")
        with exclusive_cache_lock(lock_path):
            report = leases.reconcile_leases(
                self.config,
                self.state,
                self.env,
                reap=True,
                lock_timeout_seconds=0.1,
            )
        self.assertFalse(report["ok"])
        self.assertEqual(
            self._entry_by_id(report, "contended-worker")["action"], "contended"
        )
        self.assertEqual(self._entry_by_id(report, "free-worker")["action"], "reaped")
        self.assertNotIn("contended-worker", self.released())

        # Concurrent reconciliation of the same expired lease serializes on _lease_lock.
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    leases.reconcile_leases,
                    self.config,
                    self.state,
                    self.env,
                    reap=True,
                )
                for _ in range(2)
            ]
            results = [future.result(timeout=10) for future in futures]
        self.assertTrue(all(item["ok"] for item in results))
        actions = sorted(
            self._entry_by_id(item, "contended-worker")["action"] for item in results
        )
        self.assertEqual(actions, ["already_released", "reaped"])
        self.assertEqual(len(self.released()["contended-worker"]), 1)

    def test_static_workers_are_completely_independent_and_never_mutated(self) -> None:
        static_ssh = ExecutionWorker(
            "static-ssh",
            ExecutionWorkerKind.SSH,
            endpoint="static@example.invalid",
            workspace="~/static",
        )
        local_worker = ExecutionWorker("local-host", ExecutionWorkerKind.LOCAL)
        static_cmd = ExecutionWorker(
            "static-cmd",
            ExecutionWorkerKind.COMMAND,
            command=(sys.executable, "-c", "print('ok')"),
        )
        change_registry(
            self.catalog,
            lambda _: ExecutionWorkerCatalog((local_worker, static_cmd, static_ssh)),
        )

        # Static-only catalog with absent state directory returns cleanly with 0 calls.
        missing_state = self.root / "no-state-yet"
        empty_report = leases.reconcile_leases(
            self.config, missing_state, self.env, reap=True
        )
        self.assertTrue(empty_report["ok"])
        self.assertEqual(empty_report["scanned"], 0)
        self.assertEqual(self.calls(), [])

        self.launch("expired-worker")
        self.launch("hijacked-worker")
        self.set_mode("expired-worker", "expired")
        self.set_mode("hijacked-worker", "expired")

        # Replace hijacked-worker in workers.json with a static SSH worker
        # (same connection details, NO provisioning_identity).
        static_replacement = ExecutionWorker(
            "hijacked-worker",
            ExecutionWorkerKind.SSH,
            endpoint="user@example.invalid",
            workspace="~/litai",
        )

        def replace_hijacked(catalog: ExecutionWorkerCatalog) -> ExecutionWorkerCatalog:
            workers = [
                static_replacement if w.worker_id == "hijacked-worker" else w
                for w in catalog.workers
            ]
            return ExecutionWorkerCatalog(tuple(workers))

        change_registry(self.catalog, replace_hijacked)

        report = leases.reconcile_leases(self.config, self.state, self.env, reap=True)
        self.assertFalse(report["ok"])
        self.assertEqual(
            self._entry_by_id(report, "expired-worker")["action"], "reaped"
        )
        conflict = self._entry_by_id(report, "hijacked-worker")
        self.assertEqual(conflict["action"], "conflict")
        self.assertEqual(
            conflict["error_code"], "worker.provisioner_registration_conflict"
        )
        self.assertNotIn("hijacked-worker", self.released())

        remaining = {w.worker_id: w for w in read_registry(self.catalog).workers}
        self.assertEqual(
            set(remaining),
            {"local-host", "static-cmd", "static-ssh", "hijacked-worker"},
        )
        self.assertEqual(remaining["static-ssh"], static_ssh)
        self.assertEqual(remaining["local-host"], local_worker)
        self.assertEqual(remaining["static-cmd"], static_cmd)
        self.assertEqual(remaining["hijacked-worker"], static_replacement)

        # Naming a static worker directly refuses fail-closed without touching catalog.
        calls_before = len(self.calls())
        with self.assertRaises(ExecutionDispatchAdapterError) as err:
            leases.reconcile_leases(
                self.config,
                self.state,
                self.env,
                reap=True,
                worker_ids=("static-ssh",),
            )
        self.assertEqual(err.exception.code, "worker.provisioner_invalid_file")
        self.assertEqual(len(self.calls()), calls_before)
        self.assertIn(static_ssh, read_registry(self.catalog).workers)

    def test_symlink_oversize_containment_and_file_bound_fail_closed(self) -> None:
        self.launch("expired-worker")
        self.set_mode("expired-worker", "expired")
        outside = self.root / "outside.json"
        outside.write_text("{}", encoding="utf-8")

        def assert_refused(expected_code: str, **kwargs) -> None:
            calls_before = len(self.calls())
            with self.assertRaises(ExecutionDispatchAdapterError) as err:
                leases.reconcile_leases(
                    self.config,
                    kwargs.pop("state", self.state),
                    self.env,
                    reap=True,
                    **kwargs,
                )
            self.assertEqual(err.exception.code, expected_code)
            self.assertEqual(len(self.calls()), calls_before)
            self.assertEqual(self.record("expired-worker")["status"], "registered")

        if symlinks_followable(self.root):
            # 1. Symlink .json entry inside state
            symlink_json = self.state / "evil-link.json"
            symlink_json.symlink_to(outside)
            try:
                assert_refused("worker.provisioner_invalid_file")
            finally:
                symlink_json.unlink()

            # 2. Dangling symlink inside state
            dangling = self.state / "dangling.json"
            dangling.symlink_to(self.root / "does-not-exist.json")
            try:
                assert_refused("worker.provisioner_invalid_file")
            finally:
                dangling.unlink()

            # 3. Symlink state directory itself
            state_alias = self.root / "state-alias"
            state_alias.symlink_to(self.state, target_is_directory=True)
            try:
                assert_refused("worker.provisioner_invalid_file", state=state_alias)
            finally:
                state_alias.unlink()

        # 4. Subdirectory inside state
        subdir = self.state / "nested"
        subdir.mkdir()
        try:
            assert_refused("worker.provisioner_invalid_file")
        finally:
            subdir.rmdir()

        # 5. Unexpected non-JSON file inside state
        stray = self.state / "notes.txt"
        stray.write_text("unexpected", encoding="utf-8")
        try:
            assert_refused("worker.provisioner_invalid_file")
        finally:
            stray.unlink()

        # 6. Invalid worker identifier filename
        bad_name = self.state / "BAD_UPPER.json"
        bad_name.write_text("{}", encoding="utf-8")
        try:
            assert_refused("worker.provisioner_invalid_file")
        finally:
            bad_name.unlink()

        # 7. Oversize .json record (> 3 * LIMIT)
        oversize = self.state / "oversize-worker.json"
        oversize.write_bytes(b" " * (leases.MAX_RECORD_BYTES + 1))
        try:
            assert_refused("worker.provisioner_too_large")
        finally:
            oversize.unlink()

        # 8. Exceeding max_files bound
        self.launch("second-worker")
        self.set_mode("second-worker", "ok")
        assert_refused("worker.provisioner_too_many_leases", max_files=1)

        # 9. Invalid max_files bounds raise ValueError
        for bad_limit in (0, -1, leases.MAX_RECONCILE_FILES + 1, True):
            with self.subTest(bad_limit=bad_limit):
                with self.assertRaises(ValueError):
                    leases.reconcile_leases(
                        self.config, self.state, self.env, max_files=bad_limit
                    )

    def test_overall_deadline_truncates_cleanly_without_partial_corruption(
        self,
    ) -> None:
        self.launch("worker-a")
        self.set_mode("worker-a", "expired")
        report = leases.reconcile_leases(
            self.config,
            self.state,
            self.env,
            reap=True,
            deadline_monotonic=time.monotonic() - 1.0,
        )
        self.assertFalse(report["ok"])
        self.assertTrue(report["truncated"])
        self.assertEqual(report["scanned"], 0)
        self.assertEqual(self.record("worker-a")["status"], "registered")

    def test_public_cli_reconcile_flags_acknowledgement_and_exit_codes(self) -> None:
        self.launch("expired-worker")
        self.launch("live-worker")
        self.set_mode("expired-worker", "expired")
        self.set_mode("live-worker", "ok")

        def run_cli(*args: str) -> tuple[int, dict]:
            output = io.StringIO()
            with patch.dict(os.environ, self.env):
                status = main(
                    ["worker", "provisioner", "reconcile", *args, "--json"],
                    stdout=output,
                    stderr=output,
                )
            return status, json.loads(output.getvalue())

        # --reap without --acknowledge refuses before any provider call.
        calls_before = len(self.calls())
        status, payload = run_cli("--reap")
        self.assertNotEqual(status, 0)
        self.assertEqual(
            payload["error"]["code"], "worker.provisioner_acknowledgement_required"
        )
        self.assertEqual(len(self.calls()), calls_before)

        # Invalid bounds refuse with cli.usage.
        status, payload = run_cli("--max-leases", "0")
        self.assertNotEqual(status, 0)
        self.assertEqual(payload["error"]["code"], "cli.usage")
        status, payload = run_cli("--timeout-seconds", "0")
        self.assertNotEqual(status, 0)
        self.assertEqual(payload["error"]["code"], "cli.usage")

        # Read-only reconcile enforces expiry and unregisters without provider release.
        status, payload = run_cli("--timeout-seconds", "30")
        self.assertEqual(status, 0, payload)
        reconciliation = payload["result"]["reconciliation"]
        self.assertTrue(reconciliation["ok"])
        self.assertEqual(reconciliation["counts"]["expired"], 1)
        self.assertEqual(reconciliation["counts"]["active"], 1)
        self.assertEqual(self.released(), {})

        # Reconcile with --reap --acknowledge reaps only expired-worker.
        status, payload = run_cli(
            "--reap",
            "--acknowledge",
            "--worker-id",
            "expired-worker",
            "--max-leases",
            "1",
        )
        self.assertEqual(status, 0, payload)
        reconciliation = payload["result"]["reconciliation"]
        self.assertEqual(reconciliation["counts"]["reaped"], 1)
        self.assertEqual(len(self.released()["expired-worker"]), 1)
        self.assertEqual(
            [w.worker_id for w in read_registry(self.catalog).workers],
            ["live-worker"],
        )


if __name__ == "__main__":
    unittest.main()
