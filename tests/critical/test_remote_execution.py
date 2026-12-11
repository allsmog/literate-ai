from __future__ import annotations

import hashlib
import json
import os
import sys
import tarfile
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from literate_ai.adapters.execution_dispatch import (
    ExecutionDispatchAdapterError,
    SshExecutionDispatcher,
)
from literate_ai.adapters.remote_execution import (
    RemoteExecutionError,
    _persist_artifact,
    _redact_diagnostic,
    _write_deterministic_tar_gz,
    acknowledge_remote_evidence_cleanup,
    cleanup_acknowledgement_identity,
    import_remote_evidence_bundle,
    load_and_import_remote_evidence_bundle,
    materialize_and_execute,
    remote_control_summary,
)
from literate_ai.adapters.source_materialization import capture_source_archive
from literate_ai.contracts import (
    MAX_REMOTE_CONTROL_SUMMARY_BYTES,
    MAX_REMOTE_EVIDENCE_BUNDLE_BYTES,
    MAX_REMOTE_EVIDENCE_MANIFEST_BYTES,
    ContentIdentity,
    ContentReference,
    DispatchResultStatus,
    ExecutionDispatchRequest,
    ExecutionDispatchResult,
    ExecutionRequirements,
    ExecutionSourceMaterialization,
    ExecutionSourceMaterializationKind,
    ExecutionWorker,
    ExecutionWorkerKind,
    HashAlgorithm,
    LifecycleDispatchAction,
    NvidiaProbeStatus,
    ObservedExecutionEnvironment,
    ObservedGpuDevice,
    RemoteFailureDiagnostic,
    WorkerHardwareObservation,
    canonical_json_bytes,
)
from literate_ai.remote_source_guard import source_tree_identity


def identity(character: str) -> ContentIdentity:
    return ContentIdentity(HashAlgorithm.SHA256, character * 64)


def worker() -> ExecutionWorker:
    return ExecutionWorker(
        "ssh",
        ExecutionWorkerKind.SSH,
        target_profile="linux-host",
        requirements=ExecutionRequirements(os_family="linux"),
        endpoint="user@host",
        workspace="~/literate-ai",
    )


def request(
    action: LifecycleDispatchAction,
    *,
    artifact_reference=None,
    arguments: tuple[str, ...] = (),
    entrypoint: str | None = None,
) -> ExecutionDispatchRequest:
    selected = worker()
    return ExecutionDispatchRequest(
        action,
        "component://example/app",
        "components/app",
        selected.target_profile,
        ("+flavor://example/os-linux",),
        selected.identity,
        selected.requirements,
        (),
        arguments,
        identity("1"),
        identity("2"),
        identity("3"),
        identity("4"),
        identity("5"),
        identity("6"),
        identity("7"),
        artifact_reference,
        30,
        entrypoint=entrypoint,
    )


def materialization(
    dispatch_request: ExecutionDispatchRequest, project: Path
) -> ExecutionSourceMaterialization:
    return ExecutionSourceMaterialization(
        ExecutionSourceMaterializationKind.ARCHIVE,
        dispatch_request.identity,
        ContentIdentity.parse_uri(source_tree_identity(project)),
        archive_reference=ContentReference(
            "source-archive", "staged:source.tar.gz", identity("9")
        ),
    )


def observation() -> WorkerHardwareObservation:
    return WorkerHardwareObservation(
        "local-probe",
        "2026-08-12T00:00:00Z",
        "linux",
        "ubuntu",
        "24.04",
        "x86_64",
        4,
        8,
        16384,
        (
            ObservedGpuDevice(
                "nvidia",
                "NVIDIA RTX PRO 4500 Blackwell Generation",
                index=0,
                memory_mib=24564,
                compute_capability="12.0",
            ),
        ),
        NvidiaProbeStatus.OK,
    )


class RemoteExecutionTests(unittest.TestCase):
    def test_nonzero_worker_process_retains_redacted_failure_evidence(self) -> None:
        """A real failed process must not bypass diagnostic redaction or custody."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            project.mkdir()
            (project / "component.md").write_text("# app\n", encoding="utf-8")
            staging = root / "staging"
            staging.mkdir()
            program = root / "program.py"
            executed = root / "executed"
            program.write_text(
                "import sys\n"
                f"with open({str(executed)!r}, 'ab') as marker: marker.write(b'x')\n"
                "print('token=hunter2')\n"
                "sys.stderr.write('failed at /Users/worker/private/build.log\\n')\n"
                "raise SystemExit(7)\n",
                encoding="utf-8",
            )
            cas = root / "worker-cas"
            reference = _persist_artifact(
                program,
                {"argv": [sys.executable, str(program)], "environment": {}},
                cas,
                (identity("5"),),
            )
            run_request = request(
                LifecycleDispatchAction.RUN, artifact_reference=reference
            )
            captured = capture_source_archive(project, run_request, directory=staging)
            bundle = staging / "remote-evidence.tar.gz"

            def never_rebuild(**_values):
                raise AssertionError("running an admitted artifact must not rebuild")

            class ActualReceiver:
                def __init__(self, source, workspace, output, ticket):
                    self.source = source
                    self.workspace = workspace
                    self.output = output
                    self.ticket = ticket

                def execute(self, selected, incoming, *, cwd):
                    return materialize_and_execute(
                        selected,
                        incoming,
                        self.source.materialization,
                        archive=self.source.path,
                        workspace=self.workspace,
                        cas_root=cas,
                        rebuild=never_rebuild,
                        evidence_output=self.output,
                        cleanup_ticket=self.ticket,
                    )

            with patch(
                "literate_ai.adapters.remote_execution.probe_worker_capabilities",
                return_value=observation(),
            ):
                result = SshExecutionDispatcher(
                    ActualReceiver(
                        captured,
                        root / "workspace",
                        bundle,
                        staging / "cleanup-ticket.json",
                    )
                ).dispatch(worker(), run_request, cwd=project)
            self.assertEqual(result.status, DispatchResultStatus.FAILED)
            self.assertEqual(result.exit_status, 7)
            manifest = result.evidence_manifest
            self.assertIsNotNone(manifest)
            self.assertIsNotNone(manifest.failure)
            self.assertEqual(manifest.failure.code, "execution.remote_process_failed")
            self.assertEqual(result.diagnostic_digest, manifest.failure.identity.uri)
            self.assertIn("status 7", manifest.failure.message)
            self.assertNotIn("hunter2", manifest.failure.stdout)
            self.assertNotIn("/Users/worker", manifest.failure.stderr)
            with tarfile.open(bundle, mode="r:gz") as archive:
                failure = json.load(archive.extractfile("diagnostic/failure.json"))
                self.assertEqual(failure, manifest.failure.to_dict())
                self.assertIn(
                    "<redacted>",
                    archive.extractfile("log/stdout.txt").read().decode(),
                )
                self.assertIn(
                    "<private-path>",
                    archive.extractfile("log/stderr.txt").read().decode(),
                )
            store, imported = import_remote_evidence_bundle(
                bundle,
                manifest,
                expected_bundle_identity=result.evidence_reference.identity,
                store_root=root / "coordinator-cas",
            )
            self.assertTrue(imported)
            self.assertTrue(store.uri.startswith("sha256:"))
            self.assertEqual(executed.read_bytes(), b"x")

            # A genuine deferred receiver error before Popen has no returned
            # artifact. Preserve its actual diagnostic rather than requiring a
            # reference that the failed receiver could not validate.
            pre_request = replace(run_request, entrypoint="unsupported")
            pre_stage = root / "preexecution-staging"
            pre_stage.mkdir()
            pre_source = capture_source_archive(
                project, pre_request, directory=pre_stage
            )
            pre_bundle = pre_stage / "remote-evidence.tar.gz"
            with patch(
                "literate_ai.adapters.remote_execution.probe_worker_capabilities",
                return_value=observation(),
            ):
                pre_result = SshExecutionDispatcher(
                    ActualReceiver(
                        pre_source,
                        root / "preexecution-workspace",
                        pre_bundle,
                        pre_stage / "cleanup-ticket.json",
                    )
                ).dispatch(worker(), pre_request, cwd=project)
            self.assertEqual(pre_result.status, DispatchResultStatus.FAILED)
            self.assertIsNone(pre_result.artifact_reference)
            self.assertEqual(executed.read_bytes(), b"x")
            pre_manifest = pre_result.evidence_manifest
            self.assertIsNotNone(pre_manifest)
            self.assertIsNotNone(pre_manifest.failure)
            self.assertEqual(
                pre_manifest.failure.code, "execution.remote_entrypoint_unsupported"
            )
            self.assertEqual(pre_manifest.request_identity, pre_request.identity)
            _pre_store, pre_imported = import_remote_evidence_bundle(
                pre_bundle,
                pre_manifest,
                expected_bundle_identity=pre_result.evidence_reference.identity,
                store_root=root / "preexecution-coordinator-cas",
            )
            self.assertTrue(pre_imported)

            # The canonical dispatcher must preserve a real nonzero product
            # outcome and its original input artifact, not mistake it for a
            # newly accepted build export after importing failure evidence.
            self.assertEqual(result.artifact_reference, reference)

            class ReturnedFailure:
                def __init__(self, value):
                    self.value = value

                def execute(self, selected, incoming, *, cwd):
                    return self.value

            substituted = ContentReference(
                "artifact-export", "cas:sha256:" + "a" * 64, identity("a")
            )
            wrong_run = replace(result, artifact_reference=substituted)
            with self.assertRaises(ExecutionDispatchAdapterError) as refused:
                SshExecutionDispatcher(ReturnedFailure(wrong_run)).dispatch(
                    worker(), run_request, cwd=project
                )
            self.assertEqual(
                refused.exception.code, "execution.dispatcher_artifact_mismatch"
            )

            for action in (
                LifecycleDispatchAction.BUILD,
                LifecycleDispatchAction.TEST,
            ):
                with self.subTest(untrusted_failed_export=action):
                    failed_request = replace(
                        run_request, action=action, artifact_reference=None
                    )
                    failed_export = replace(
                        result,
                        request_identity=failed_request.identity,
                        evidence_manifest=None,
                        evidence_reference=None,
                    )
                    with self.assertRaises(ExecutionDispatchAdapterError) as refused:
                        SshExecutionDispatcher(ReturnedFailure(failed_export)).dispatch(
                            worker(), failed_request, cwd=project
                        )
                    self.assertEqual(
                        refused.exception.code,
                        "execution.dispatcher_artifact_untrusted",
                    )

    def test_control_summary_is_redacted(self) -> None:
        failure = RemoteFailureDiagnostic(
            "lifecycle.failed",
            "password=<redacted> at <private-path>",
            stderr="diagnostic detail",
        )
        result = ExecutionDispatchResult(
            identity("1"),
            identity("2"),
            "task",
            DispatchResultStatus.FAILED,
            ObservedExecutionEnvironment(
                "linux",
                "24.04",
                "x86_64",
                8,
                16384,
                toolchain_identities=(identity("5"),),
            ),
            1,
            None,
            identity("3"),
            "",
            "token=hunter2 at /Users/worker/private/build.log",
            failure.identity.uri,
        )
        summary = remote_control_summary(result)
        self.assertNotIn("hunter2", summary)
        self.assertNotIn("/Users/worker", summary)
        self.assertIn("<redacted>", summary)
        self.assertIn("<private-path>", summary)

    def test_materialize_and_execute_fails_closed_on_cache_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            staging = root / "staging"
            project.mkdir()
            staging.mkdir()
            (project / "component.md").write_text("# app\n", encoding="utf-8")
            cache_root = project / "generated" / "accepted-source-cache"
            cache_root.mkdir(parents=True)
            (cache_root / "format.json").write_text("{}", encoding="utf-8")

            build_request = replace(
                request(LifecycleDispatchAction.BUILD), accepted_source_only=True
            )
            with patch.dict(os.environ, {"BUILD_DIR": str(project / "generated")}):
                captured = capture_source_archive(
                    project, build_request, directory=staging
                )
            self.assertIsNotNone(captured.accepted_source_cache_path)
            captured.accepted_source_cache_path.write_bytes(b"tampered")

            with self.assertRaises(RemoteExecutionError) as raised:
                materialize_and_execute(
                    worker(),
                    build_request,
                    captured.materialization,
                    archive=captured.path,
                    workspace=root / "workspace",
                    cas_root=root / "cas",
                    rebuild=Mock(),
                    accepted_source_cache_archive=captured.accepted_source_cache_path,
                )
            self.assertEqual(
                raised.exception.code,
                "execution.remote_accepted_source_cache_mismatch",
            )

    def test_remote_evidence_import_rejects_tampered_and_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            staging = root / "staging"
            project.mkdir()
            staging.mkdir()
            (project / "component.md").write_text("# app\n", encoding="utf-8")
            build_request = replace(
                request(LifecycleDispatchAction.BUILD),
                accepted_source_only=True,
                accepted_source_provider_id="reviewed-provider",
                accepted_source_provider_identity=identity("7"),
                source_cache_entry_identities=(identity("8"),),
            )
            from tests.support.fixtures_test_schema_catalog import SchemaCatalog

            SchemaCatalog().validate(build_request.SCHEMA, build_request.to_dict())
            build_request = type(build_request).from_dict(build_request.to_dict())
            changed = replace(
                build_request, source_cache_entry_identities=(identity("9"),)
            )
            self.assertNotEqual(
                changed.authority_identity, build_request.authority_identity
            )
            captured = capture_source_archive(project, build_request, directory=staging)

            def rebuild(**values):
                self.assertEqual(
                    values["source_cache_entry_identities"], (identity("8"),)
                )
                custody = values["custody"]
                custody.runtime_root.mkdir()
                artifact = custody.runtime_root / "app.bin"
                artifact.write_bytes(b"binary")
                return {
                    "artifact": str(artifact),
                    "execution_command": {
                        "argv": [__import__("sys").executable, str(artifact)],
                        "environment": {},
                    },
                    "observed_toolchain_identities": [identity("5").uri],
                    "runtime_root": str(custody.runtime_root),
                }

            with self.assertRaises(RemoteExecutionError) as wrong_selection:
                materialize_and_execute(
                    worker(),
                    changed,
                    captured.materialization,
                    archive=captured.path,
                    workspace=root / "changed-selection",
                    cas_root=root / "rejected-cas",
                    rebuild=rebuild,
                )
            self.assertEqual(
                wrong_selection.exception.code,
                "execution.remote_materialization_mismatch",
            )
            bundle = staging / "remote-evidence.tar.gz"
            with patch(
                "literate_ai.adapters.remote_execution.probe_worker_capabilities",
                return_value=observation(),
            ):
                result = materialize_and_execute(
                    worker(),
                    build_request,
                    captured.materialization,
                    archive=captured.path,
                    workspace=root
                    / (build_request.identity.digest[:24] + "-tamper-attempt"),
                    cas_root=root / "worker-cas",
                    rebuild=rebuild,
                    evidence_output=bundle,
                    cleanup_ticket=staging / "cleanup-ticket.json",
                )
            assert result.evidence_manifest is not None
            assert result.evidence_reference is not None

            tampered = staging / "tampered.tar.gz"
            tampered.write_bytes(bundle.read_bytes() + b"tampered")
            with self.assertRaises(RemoteExecutionError) as raised:
                import_remote_evidence_bundle(
                    tampered,
                    result.evidence_manifest,
                    expected_bundle_identity=result.evidence_reference.identity,
                    store_root=root / "coordinator-cas",
                )
            self.assertEqual(
                raised.exception.code, "execution.remote_evidence_bundle_mismatch"
            )

            extracted = staging / "extracted"
            extracted.mkdir()
            with tarfile.open(bundle, mode="r:gz") as archive:
                archive.extractall(extracted, filter="data")
            artifact_path = next(extracted.glob("artifact/*"))
            artifact_path.unlink()
            missing = staging / "missing.tar.gz"
            missing_identity = _write_deterministic_tar_gz(extracted, missing)
            with self.assertRaises(RemoteExecutionError) as raised:
                import_remote_evidence_bundle(
                    missing,
                    result.evidence_manifest,
                    expected_bundle_identity=missing_identity,
                    store_root=root / "coordinator-cas",
                )
            self.assertEqual(
                raised.exception.code, "execution.remote_evidence_file_mismatch"
            )

            duplicate = staging / "duplicate.tar.gz"
            duplicate_source = next(
                item for item in extracted.rglob("*") if item.is_file()
            )
            with tarfile.open(duplicate, mode="w:gz") as archive:
                for item in sorted(extracted.rglob("*")):
                    if item.is_file():
                        archive.add(
                            item, arcname=item.relative_to(extracted).as_posix()
                        )
                archive.add(
                    duplicate_source,
                    arcname=duplicate_source.relative_to(extracted).as_posix(),
                )
            duplicate_identity = ContentIdentity(
                HashAlgorithm.SHA256,
                hashlib.sha256(duplicate.read_bytes()).hexdigest(),
            )
            with self.assertRaises(RemoteExecutionError) as raised:
                import_remote_evidence_bundle(
                    duplicate,
                    result.evidence_manifest,
                    expected_bundle_identity=duplicate_identity,
                    store_root=root / "coordinator-cas",
                )
            self.assertEqual(
                raised.exception.code, "execution.remote_evidence_bundle_invalid"
            )

    def test_redaction_covers_bearer_api_key_url_credentials_and_utf8_byte_bounds(
        self,
    ) -> None:
        raw = (
            "Authorization: Bearer topsecretbearer123 "
            "Basic dXNlcjpwYXNz "
            "api_key=sk-secret-value "
            "https://alice:hunter2@git.example.invalid/org/repo.git "
            "C:\\Users\\alice\\private\\build.log "
            "/home/alice/private/worker.log"
        )
        redacted = _redact_diagnostic(raw)
        for leaked in (
            "topsecretbearer123",
            "dXNlcjpwYXNz",
            "sk-secret-value",
            "hunter2",
            "C:\\Users\\alice",
            "/home/alice",
        ):
            self.assertNotIn(leaked, redacted)
        self.assertIn("<redacted>", redacted)
        self.assertIn("<private-path>", redacted)

        multibyte_result = ExecutionDispatchResult(
            identity("1"),
            identity("2"),
            "task",
            DispatchResultStatus.PASSED,
            ObservedExecutionEnvironment(
                "linux",
                "24.04",
                "x86_64",
                8,
                16384,
                toolchain_identities=(identity("5"),),
            ),
            0,
            ContentReference(
                "artifact-export",
                "litai-worker-cas:sha256:" + "8" * 64,
                identity("8"),
            ),
            identity("3"),
            "\u2603" * MAX_REMOTE_CONTROL_SUMMARY_BYTES,
            "",
        )
        summary = remote_control_summary(multibyte_result)
        self.assertLessEqual(
            len(summary.encode("utf-8")), MAX_REMOTE_CONTROL_SUMMARY_BYTES
        )

    def test_load_and_import_remote_evidence_bundle_verifies_sizes_and_identities(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            staging = root / "staging"
            project.mkdir()
            staging.mkdir()
            (project / "component.md").write_text("# app\n", encoding="utf-8")
            build_request = request(LifecycleDispatchAction.BUILD)
            captured = capture_source_archive(project, build_request, directory=staging)

            def rebuild(**values):
                custody = values["custody"]
                custody.runtime_root.mkdir()
                artifact = custody.runtime_root / "app.bin"
                artifact.write_bytes(b"binary-payload")
                return {
                    "artifact": str(artifact),
                    "execution_command": {
                        "argv": [sys.executable, str(artifact)],
                        "environment": {},
                    },
                    "observed_toolchain_identities": [identity("5").uri],
                    "runtime_root": str(custody.runtime_root),
                }

            bundle = staging / "remote-evidence.tar.gz"
            ticket = staging / "cleanup-ticket.json"
            with patch(
                "literate_ai.adapters.remote_execution.probe_worker_capabilities",
                return_value=observation(),
            ):
                result = materialize_and_execute(
                    worker(),
                    build_request,
                    captured.materialization,
                    archive=captured.path,
                    workspace=root
                    / (build_request.identity.digest[:24] + "-load-import"),
                    cas_root=root / "worker-cas",
                    rebuild=rebuild,
                    evidence_output=bundle,
                    cleanup_ticket=ticket,
                )
            assert result.evidence_manifest is not None
            assert result.evidence_reference is not None
            manifest_bytes = canonical_json_bytes(result.evidence_manifest.to_dict())
            bundle_size = bundle.stat().st_size

            for bad_bundle_size in (0, -1, True, MAX_REMOTE_EVIDENCE_BUNDLE_BYTES + 1):
                with self.assertRaises(RemoteExecutionError) as raised:
                    load_and_import_remote_evidence_bundle(
                        bundle,
                        expected_manifest_identity=result.evidence_manifest.identity,
                        expected_manifest_size=len(manifest_bytes),
                        expected_bundle_identity=result.evidence_reference.identity,
                        expected_bundle_size=bad_bundle_size,
                        store_root=root / "cas-bad-bundle-size",
                    )
                self.assertEqual(
                    raised.exception.code,
                    "execution.remote_evidence_bundle_size_invalid",
                )

            for bad_manifest_size in (
                0,
                -1,
                True,
                MAX_REMOTE_EVIDENCE_MANIFEST_BYTES + 1,
            ):
                with self.assertRaises(RemoteExecutionError) as raised:
                    load_and_import_remote_evidence_bundle(
                        bundle,
                        expected_manifest_identity=result.evidence_manifest.identity,
                        expected_manifest_size=bad_manifest_size,
                        expected_bundle_identity=result.evidence_reference.identity,
                        expected_bundle_size=bundle_size,
                        store_root=root / "cas-bad-manifest-size",
                    )
                self.assertEqual(
                    raised.exception.code,
                    "execution.remote_evidence_manifest_size_invalid",
                )

            with self.assertRaises(RemoteExecutionError) as raised:
                load_and_import_remote_evidence_bundle(
                    bundle,
                    expected_manifest_identity=result.evidence_manifest.identity,
                    expected_manifest_size=len(manifest_bytes),
                    expected_bundle_identity=result.evidence_reference.identity,
                    expected_bundle_size=bundle_size + 1,
                    store_root=root / "cas-wrong-bundle-size",
                )
            self.assertEqual(
                raised.exception.code,
                "execution.remote_evidence_bundle_size_mismatch",
            )

            with self.assertRaises(RemoteExecutionError) as raised:
                load_and_import_remote_evidence_bundle(
                    bundle,
                    expected_manifest_identity=result.evidence_manifest.identity,
                    expected_manifest_size=len(manifest_bytes),
                    expected_bundle_identity=identity("f"),
                    expected_bundle_size=bundle_size,
                    store_root=root / "cas-wrong-bundle-digest",
                )
            self.assertEqual(
                raised.exception.code,
                "execution.remote_evidence_bundle_mismatch",
            )

            with self.assertRaises(RemoteExecutionError) as raised:
                load_and_import_remote_evidence_bundle(
                    bundle,
                    expected_manifest_identity=result.evidence_manifest.identity,
                    expected_manifest_size=len(manifest_bytes) + 1,
                    expected_bundle_identity=result.evidence_reference.identity,
                    expected_bundle_size=bundle_size,
                    store_root=root / "cas-wrong-manifest-size",
                )
            self.assertEqual(
                raised.exception.code,
                "execution.remote_evidence_manifest_size_mismatch",
            )

            with self.assertRaises(RemoteExecutionError) as raised:
                load_and_import_remote_evidence_bundle(
                    bundle,
                    expected_manifest_identity=identity("e"),
                    expected_manifest_size=len(manifest_bytes),
                    expected_bundle_identity=result.evidence_reference.identity,
                    expected_bundle_size=bundle_size,
                    store_root=root / "cas-wrong-manifest-digest",
                )
            self.assertEqual(
                raised.exception.code,
                "execution.remote_evidence_manifest_mismatch",
            )

            noncanonical_dir = staging / "noncanonical"
            noncanonical_dir.mkdir()
            with tarfile.open(bundle, mode="r:gz") as archive:
                archive.extractall(noncanonical_dir, filter="data")
            pretty_manifest = (
                json.dumps(result.evidence_manifest.to_dict(), indent=2) + "\n"
            ).encode("utf-8")
            (noncanonical_dir / "remote-evidence-manifest.json").write_bytes(
                pretty_manifest
            )
            noncanonical_bundle = staging / "noncanonical.tar.gz"
            noncanonical_bundle_id = _write_deterministic_tar_gz(
                noncanonical_dir, noncanonical_bundle
            )
            pretty_id = ContentIdentity(
                HashAlgorithm.SHA256,
                hashlib.sha256(pretty_manifest).hexdigest(),
            )
            with self.assertRaises(RemoteExecutionError) as raised:
                load_and_import_remote_evidence_bundle(
                    noncanonical_bundle,
                    expected_manifest_identity=pretty_id,
                    expected_manifest_size=len(pretty_manifest),
                    expected_bundle_identity=noncanonical_bundle_id,
                    expected_bundle_size=noncanonical_bundle.stat().st_size,
                    store_root=root / "cas-noncanonical",
                )
            self.assertEqual(
                raised.exception.code,
                "execution.remote_evidence_manifest_mismatch",
            )

            imported_manifest, store_id, imported_files = (
                load_and_import_remote_evidence_bundle(
                    bundle,
                    expected_manifest_identity=result.evidence_manifest.identity,
                    expected_manifest_size=len(manifest_bytes),
                    expected_bundle_identity=result.evidence_reference.identity,
                    expected_bundle_size=bundle_size,
                    store_root=root / "cas-valid",
                )
            )
            self.assertEqual(imported_manifest, result.evidence_manifest)
            self.assertTrue(store_id.uri.startswith("sha256:"))
            self.assertTrue(imported_files)

    def test_acknowledge_remote_evidence_cleanup_is_idempotent_and_safe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            req_id = identity("1")
            manifest_id = identity("2")
            bundle_id = identity("3")
            token = "a" * 32
            attempt_root = root / (req_id.digest[:24] + "-attempt1")
            attempt_root.mkdir()
            (attempt_root / "file.txt").write_text("evidence", encoding="utf-8")
            ticket = root / "ticket.json"
            ack_root = root / "acks"
            ticket_payload = {
                "schema": "literate-ai/remote-evidence-cleanup-ticket@1",
                "cleanup_token": token,
                "request_identity": req_id.uri,
                "manifest_identity": manifest_id.uri,
                "bundle_identity": bundle_id.uri,
                "roots": [str(attempt_root)],
            }
            ticket.write_bytes(canonical_json_bytes(ticket_payload))

            with self.assertRaises(RemoteExecutionError) as raised:
                acknowledge_remote_evidence_cleanup(
                    ticket,
                    manifest_identity=identity("9"),
                    bundle_identity=bundle_id,
                    acknowledgement_root=ack_root,
                )
            self.assertEqual(
                raised.exception.code, "execution.remote_cleanup_ticket_mismatch"
            )
            self.assertTrue(attempt_root.exists())

            unsafe_root = root / "not-an-attempt-dir"
            unsafe_root.mkdir()
            unsafe_ticket = root / "unsafe-ticket.json"
            unsafe_ticket.write_bytes(
                canonical_json_bytes({**ticket_payload, "roots": [str(unsafe_root)]})
            )
            with self.assertRaises(RemoteExecutionError) as raised:
                acknowledge_remote_evidence_cleanup(
                    unsafe_ticket,
                    manifest_identity=manifest_id,
                    bundle_identity=bundle_id,
                    acknowledgement_root=ack_root,
                )
            self.assertEqual(
                raised.exception.code, "execution.remote_cleanup_root_unsafe"
            )
            self.assertTrue(unsafe_root.exists())

            if os.name == "posix":
                symlink_ticket = root / "symlink-ticket.json"
                symlink_ticket.symlink_to(ticket)
                with self.assertRaises(RemoteExecutionError) as raised:
                    acknowledge_remote_evidence_cleanup(
                        symlink_ticket,
                        manifest_identity=manifest_id,
                        bundle_identity=bundle_id,
                        acknowledgement_root=ack_root,
                    )
                self.assertEqual(
                    raised.exception.code, "execution.remote_cleanup_ticket_invalid"
                )

                symlink_root = root / (req_id.digest[:24] + "-link")
                symlink_root.symlink_to(unsafe_root)
                symlink_root_ticket = root / "symlink-root-ticket.json"
                symlink_root_ticket.write_bytes(
                    canonical_json_bytes(
                        {**ticket_payload, "roots": [str(symlink_root)]}
                    )
                )
                with self.assertRaises(RemoteExecutionError) as raised:
                    acknowledge_remote_evidence_cleanup(
                        symlink_root_ticket,
                        manifest_identity=manifest_id,
                        bundle_identity=bundle_id,
                        acknowledgement_root=ack_root,
                    )
                self.assertEqual(
                    raised.exception.code, "execution.remote_cleanup_root_unsafe"
                )
                self.assertTrue(unsafe_root.exists())

            calls = [0]
            real_rmtree = __import__("shutil").rmtree

            def flaky_rmtree(target):
                calls[0] += 1
                if calls[0] == 1:
                    raise OSError("transient busy /Users/worker/secret token=hunter2")
                return real_rmtree(target)

            with patch(
                "literate_ai.adapters.remote_execution.shutil.rmtree",
                side_effect=flaky_rmtree,
            ):
                ack_id = acknowledge_remote_evidence_cleanup(
                    ticket,
                    manifest_identity=manifest_id,
                    bundle_identity=bundle_id,
                    acknowledgement_root=ack_root,
                )
            expected_ack = cleanup_acknowledgement_identity(
                request_identity=req_id,
                manifest_identity=manifest_id,
                bundle_identity=bundle_id,
                cleanup_token=token,
            )
            self.assertEqual(ack_id, expected_ack)
            self.assertFalse(attempt_root.exists())
            self.assertFalse(ticket.exists())

            # Simulate leftover ticket from crash after ack publication: replay stays
            # idempotent and removes the stale ticket.
            ticket.write_bytes(canonical_json_bytes(ticket_payload))
            replayed = acknowledge_remote_evidence_cleanup(
                ticket,
                manifest_identity=manifest_id,
                bundle_identity=bundle_id,
                acknowledgement_root=ack_root,
            )
            self.assertEqual(replayed, expected_ack)
            self.assertFalse(ticket.exists())

            with self.assertRaises(RemoteExecutionError) as raised:
                acknowledge_remote_evidence_cleanup(
                    ticket,
                    manifest_identity=manifest_id,
                    bundle_identity=identity("8"),
                    acknowledgement_root=ack_root,
                )
            self.assertEqual(
                raised.exception.code,
                "execution.remote_cleanup_acknowledgement_mismatch",
            )

            # Exhausted cleanup retries fail closed with redacted diagnostic.
            stuck_root = root / (req_id.digest[:24] + "-stuck")
            stuck_root.mkdir()
            stuck_manifest = identity("4")
            stuck_ticket = root / "stuck-ticket.json"
            stuck_ticket.write_bytes(
                canonical_json_bytes(
                    {
                        **ticket_payload,
                        "manifest_identity": stuck_manifest.uri,
                        "roots": [str(stuck_root)],
                    }
                )
            )
            with (
                patch(
                    "literate_ai.adapters.remote_execution.shutil.rmtree",
                    side_effect=OSError(
                        "locked /Users/worker/private token=supersecret99"
                    ),
                ),
                self.assertRaises(RemoteExecutionError) as raised,
            ):
                acknowledge_remote_evidence_cleanup(
                    stuck_ticket,
                    manifest_identity=stuck_manifest,
                    bundle_identity=bundle_id,
                    acknowledgement_root=ack_root,
                    retries=2,
                )
            self.assertEqual(raised.exception.code, "execution.remote_cleanup_failed")
            self.assertNotIn("supersecret99", raised.exception.message)
            self.assertNotIn("/Users/worker", raised.exception.message)

    def test_nonzero_worker_process_bounds_oversized_and_control_char_output(
        self,
    ) -> None:
        """Oversized or ANSI/control-char output on nonzero RUN must keep real exit."""
        from literate_ai.contracts import RemoteExecutionControlResult

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            project.mkdir()
            (project / "component.md").write_text("# app\n", encoding="utf-8")
            staging = root / "staging"
            staging.mkdir()
            program = root / "noisy.py"
            program.write_text(
                "import sys\n"
                "sys.stdout.write('\\x1b[33mtoken=topsecret42 ' + 'O' * 70000)\n"
                "sys.stderr.write(\n"
                "    '\\x1b[31m\\x07failed at /Users/worker/secret.py ' + 'E' * 70000\n"
                ")\n"
                "raise SystemExit(9)\n",
                encoding="utf-8",
            )
            cas = root / "worker-cas"
            reference = _persist_artifact(
                program,
                {"argv": [sys.executable, str(program)], "environment": {}},
                cas,
                (identity("5"),),
            )
            run_request = request(
                LifecycleDispatchAction.RUN, artifact_reference=reference
            )
            captured = capture_source_archive(project, run_request, directory=staging)
            bundle = staging / "remote-evidence.tar.gz"

            with patch(
                "literate_ai.adapters.remote_execution.probe_worker_capabilities",
                return_value=observation(),
            ):
                result = materialize_and_execute(
                    worker(),
                    run_request,
                    captured.materialization,
                    archive=captured.path,
                    workspace=root / "workspace",
                    cas_root=cas,
                    rebuild=lambda **_values: (_ for _ in ()).throw(
                        AssertionError("RUN must not rebuild")
                    ),
                    evidence_output=bundle,
                    cleanup_ticket=staging / "cleanup-ticket.json",
                )
            self.assertEqual(result.status, DispatchResultStatus.FAILED)
            self.assertEqual(result.exit_status, 9)
            manifest = result.evidence_manifest
            self.assertIsNotNone(manifest)
            self.assertIsNotNone(manifest.failure)
            self.assertEqual(manifest.failure.code, "execution.remote_process_failed")
            self.assertIn("status 9", manifest.failure.message)
            self.assertLessEqual(len(manifest.failure.stdout), 65536)
            self.assertLessEqual(len(manifest.failure.stderr), 65536)
            self.assertNotIn("topsecret42", manifest.failure.stdout)
            self.assertNotIn("/Users/worker", manifest.failure.stderr)
            self.assertNotIn("\x1b", manifest.failure.stdout)
            self.assertNotIn("\x1b", manifest.failure.stderr)
            self.assertNotIn("\x07", manifest.failure.stderr)

            control = RemoteExecutionControlResult.from_dispatch_result(
                result,
                manifest_size=len(canonical_json_bytes(manifest.to_dict())),
                bundle_size=bundle.stat().st_size,
                redacted_summary=remote_control_summary(result),
            )
            loaded_manifest, store_id, imported = (
                load_and_import_remote_evidence_bundle(
                    bundle,
                    expected_manifest_identity=control.manifest_identity,
                    expected_manifest_size=control.manifest_size,
                    expected_bundle_identity=control.evidence_reference.identity,
                    expected_bundle_size=control.bundle_size,
                    store_root=root / "coordinator-cas",
                )
            )
            self.assertTrue(imported)
            self.assertTrue(store_id.uri.startswith("sha256:"))
            rebound = control.bind_imported_manifest(loaded_manifest)
            self.assertEqual(rebound.status, DispatchResultStatus.FAILED)
            self.assertEqual(rebound.exit_status, 9)
            self.assertNotIn("\x1b", rebound.stderr)
            self.assertNotIn("/Users/worker", rebound.stderr)

    def test_failed_control_summary_falls_back_to_redacted_stdout_when_stderr_empty(
        self,
    ) -> None:
        failure = RemoteFailureDiagnostic(
            "execution.remote_process_failed",
            "worker run exited with status 3",
            stdout="token=secret99 at /Users/worker/private/out.log",
            stderr="",
        )
        failed = ExecutionDispatchResult(
            identity("1"),
            identity("2"),
            "task",
            DispatchResultStatus.FAILED,
            ObservedExecutionEnvironment(
                "linux",
                "24.04",
                "x86_64",
                8,
                16384,
                toolchain_identities=(identity("5"),),
            ),
            3,
            None,
            identity("3"),
            "token=secret99 at /Users/worker/private/out.log",
            "",
            failure.identity.uri,
        )
        summary = remote_control_summary(failed)
        self.assertIn("<redacted>", summary)
        self.assertIn("<private-path>", summary)
        self.assertNotIn("secret99", summary)
        self.assertNotIn("/Users/worker", summary)

    def test_demonstration_arguments_resolve_nested_and_component_file_paths(
        self,
    ) -> None:
        from literate_ai.cli.build_run import _demonstration_arguments

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "greeting-root"
            acceptance = root / "verification" / "acceptance"
            acceptance.mkdir(parents=True)
            oracle = {
                "schema": "literate-ai/component-acceptance-oracle@1",
                "component": "hello-component",
                "specification_set_identity": "sha256:" + "a" * 64,
                "cases": [
                    {
                        "case_id": "primary",
                        "arguments": ["World"],
                        "expected_result": "Hello, World!",
                    }
                ],
            }
            (acceptance / "hello-component.json").write_text(
                json.dumps(oracle), encoding="utf-8"
            )
            root_oracle = {**oracle, "component": "greeting-root"}
            (acceptance / "greeting-root.json").write_text(
                json.dumps(root_oracle), encoding="utf-8"
            )
            for coordinate in (
                "hello-component",
                "samples/hello-component",
                "samples/hello-component/",
                "samples/hello-component/component.md",
                "components/nested/hello-component/component.md",
                ".",
                "component.md",
            ):
                args, source = _demonstration_arguments(root, coordinate)
                self.assertEqual(args, ['["World"]'], coordinate)
                self.assertEqual(source, "acceptance case 'primary'", coordinate)


if __name__ == "__main__":
    unittest.main()
