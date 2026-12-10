from __future__ import annotations

import unittest

from literate_ai.contracts import (
    MAX_REMOTE_CONTROL_SUMMARY_BYTES,
    ContentIdentity,
    ContentReference,
    ContractValidationError,
    DispatchResultStatus,
    ExecutionDispatchRequest,
    ExecutionRequirements,
    ExecutionSourceMaterialization,
    ExecutionSourceMaterializationKind,
    ExecutionWorker,
    ExecutionWorkerCatalog,
    ExecutionWorkerEnvironment,
    ExecutionWorkerKind,
    ExecutionWorkerParameter,
    HashAlgorithm,
    LifecycleDispatchAction,
    ObservedExecutionEnvironment,
    RemoteExecutionControlResult,
    RemoteFailureDiagnostic,
    RemoteLifecycleEvidenceManifest,
    canonical_identity,
    canonical_json_bytes,
)
from tests.support.fixtures_test_schema_catalog import SchemaCatalog


def identity(character: str) -> ContentIdentity:
    return ContentIdentity(HashAlgorithm.SHA256, character * 64)


def artifact_reference(character: str = "7") -> ContentReference:
    return ContentReference(
        "artifact-export",
        f"cas:sha256:{character * 64}",
        identity(character),
    )


def source_archive_reference(character: str = "8") -> ContentReference:
    return ContentReference(
        "source-archive",
        "staged:source.tar.gz",
        identity(character),
    )


def workers() -> ExecutionWorkerCatalog:
    return ExecutionWorkerCatalog(
        (
            ExecutionWorker(
                "fleet",
                ExecutionWorkerKind.COMMAND,
                target_profile="linux-host",
                requirements=ExecutionRequirements(
                    os_family="linux",
                    minimum_cpu_cores=16,
                    minimum_memory_mib=32768,
                ),
                parameters=(
                    ExecutionWorkerParameter(
                        "queue", ("batch", "interactive"), default="batch"
                    ),
                ),
                command=("mac", "dispatch", "submit", "{request_file}"),
                environment=(
                    ExecutionWorkerEnvironment("MAC_TOKEN", "LITAI_MAC_TOKEN"),
                ),
            ),
            ExecutionWorker("local", ExecutionWorkerKind.LOCAL),
            ExecutionWorker(
                "ubuntu",
                ExecutionWorkerKind.SSH,
                target_profile="linux-host",
                requirements=ExecutionRequirements(
                    os_family="linux", cpu_architecture="x86_64"
                ),
                endpoint="user@ubuntu.example.invalid",
                workspace="~/literate-ai",
            ),
        )
    )


class ExecutionDispatchContractTests(unittest.TestCase):
    def test_freebsd_worker_catalog_satisfies_schema_and_roundtrips(self):
        catalog = ExecutionWorkerCatalog(
            (
                ExecutionWorker(
                    "bsd",
                    ExecutionWorkerKind.SSH,
                    requirements=ExecutionRequirements(
                        os_family="freebsd", cpu_architecture="x86_64"
                    ),
                    endpoint="user@bsd.invalid",
                    workspace="~/litai",
                ),
            )
        )
        SchemaCatalog().validate(catalog.SCHEMA, catalog.to_dict())
        self.assertEqual(ExecutionWorkerCatalog.from_dict(catalog.to_dict()), catalog)

    def test_source_materialization_rejects_ambiguous_or_credentialed_authority(
        self,
    ) -> None:
        invalid = (
            {
                "kind": ExecutionSourceMaterializationKind.GIT,
                "repository_url": "https://token@example.invalid/project.git",
                "revision": "a" * 40,
                "archive_reference": None,
            },
            {
                "kind": ExecutionSourceMaterializationKind.GIT,
                "repository_url": "https://example.invalid/project.git",
                "revision": "main",
                "archive_reference": None,
            },
            {
                "kind": ExecutionSourceMaterializationKind.ARCHIVE,
                "repository_url": "https://example.invalid/project.git",
                "revision": None,
                "archive_reference": source_archive_reference(),
            },
            {
                "kind": ExecutionSourceMaterializationKind.ARCHIVE,
                "repository_url": None,
                "revision": None,
                "archive_reference": ContentReference(
                    "source-archive",
                    "file:///tmp/source.tar.gz",
                    identity("8"),
                ),
            },
        )
        for fields in invalid:
            with (
                self.subTest(fields=fields),
                self.assertRaises(ContractValidationError),
            ):
                ExecutionSourceMaterialization(
                    fields["kind"],
                    identity("1"),
                    identity("2"),
                    repository_url=fields["repository_url"],
                    revision=fields["revision"],
                    archive_reference=fields["archive_reference"],
                )

    def setUp(self) -> None:
        self.schemas = SchemaCatalog()

    def test_artifact_references_are_immutable_credential_free_uris(self) -> None:
        worker = workers().worker("fleet")
        for uri in (
            "relative/path",
            "https://user:secret@example.invalid/artifact",
            "https://example.invalid/artifact?token=secret",
            "https://example.invalid/artifact#mutable",
        ):
            with self.subTest(uri=uri):
                with self.assertRaises(ContractValidationError):
                    ExecutionDispatchRequest(
                        LifecycleDispatchAction.RUN,
                        "component://example/service",
                        "components/service",
                        worker.target_profile,
                        (),
                        worker.identity,
                        worker.requirements,
                        (("queue", "batch"),),
                        (),
                        identity("1"),
                        identity("2"),
                        identity("3"),
                        identity("4"),
                        identity("5"),
                        identity("6"),
                        identity("7"),
                        ContentReference("artifact-export", uri, identity("7")),
                        600,
                    )

        run_request = ExecutionDispatchRequest(
            LifecycleDispatchAction.RUN,
            "component://example/service",
            "components/service",
            worker.target_profile,
            (),
            worker.identity,
            worker.requirements,
            (("queue", "batch"),),
            ("hello world", "--format=json"),
            identity("1"),
            identity("2"),
            identity("3"),
            identity("4"),
            identity("5"),
            identity("6"),
            identity("7"),
            artifact_reference(),
            600,
        )
        self.assertEqual(run_request.artifact_reference, artifact_reference())

    def test_remote_execution_control_result_schema_bounds_and_manifest_binding(
        self,
    ) -> None:
        observed = ObservedExecutionEnvironment(
            "linux",
            "24.04",
            "x86_64",
            8,
            16384,
            toolchain_identities=(identity("5"),),
        )
        observed_id = canonical_identity(observed.to_dict())
        manifest = RemoteLifecycleEvidenceManifest(
            identity("1"),
            identity("2"),
            identity("3"),
            identity("4"),
            identity("5"),
            identity("6"),
            identity("7"),
            identity("8"),
            identity("9"),
            identity("a"),
            "build",
            "passed",
            identity("b"),
            observed_id,
            artifact_reference().identity,
            False,
            (),
            (),
            None,
            "0" * 32,
        )
        manifest_size = len(canonical_json_bytes(manifest.to_dict()))
        control = RemoteExecutionControlResult(
            identity("1"),
            identity("3"),
            "task-1",
            DispatchResultStatus.PASSED,
            observed,
            0,
            artifact_reference(),
            identity("b"),
            None,
            manifest.identity,
            manifest_size,
            ContentReference(
                "remote-lifecycle-evidence",
                "staged:remote-evidence.tar.gz",
                identity("c"),
            ),
            4096,
            "completed",
        )
        self.schemas.validate(control.SCHEMA, control.to_dict())
        self.assertEqual(
            RemoteExecutionControlResult.from_dict(control.to_dict()), control
        )
        bound = control.bind_imported_manifest(manifest)
        self.assertEqual(bound.evidence_manifest, manifest)

        for field_name in ("manifest_size", "bundle_size"):
            with self.subTest(zero_field=field_name):
                payload = dict(control.to_dict(), **{field_name: 0})
                with self.assertRaises(ContractValidationError):
                    RemoteExecutionControlResult.from_dict(payload)

        with self.assertRaises(ContractValidationError):
            RemoteExecutionControlResult.from_dict(
                dict(
                    control.to_dict(),
                    redacted_summary="\u2603" * (MAX_REMOTE_CONTROL_SUMMARY_BYTES // 2),
                )
            )

        wrong_observed_manifest = RemoteLifecycleEvidenceManifest(
            identity("1"),
            identity("2"),
            identity("3"),
            identity("4"),
            identity("5"),
            identity("6"),
            identity("7"),
            identity("8"),
            identity("9"),
            identity("a"),
            "build",
            "passed",
            identity("b"),
            identity("f"),
            artifact_reference().identity,
            False,
            (),
            (),
            None,
            "0" * 32,
        )
        wrong_observed_control = RemoteExecutionControlResult.from_dict(
            dict(
                control.to_dict(),
                manifest_identity=wrong_observed_manifest.identity.to_dict(),
                manifest_size=len(
                    canonical_json_bytes(wrong_observed_manifest.to_dict())
                ),
            )
        )
        with self.assertRaises(ContractValidationError):
            wrong_observed_control.bind_imported_manifest(wrong_observed_manifest)

        failure = RemoteFailureDiagnostic("execution.failed", "boom")
        failed_manifest = RemoteLifecycleEvidenceManifest(
            identity("1"),
            identity("2"),
            identity("3"),
            identity("4"),
            identity("5"),
            identity("6"),
            identity("7"),
            identity("8"),
            identity("9"),
            identity("a"),
            "build",
            "failed",
            identity("b"),
            observed_id,
            None,
            None,
            (),
            (),
            failure,
            "0" * 32,
        )
        wrong_diag_control = RemoteExecutionControlResult(
            identity("1"),
            identity("3"),
            "task-1",
            DispatchResultStatus.FAILED,
            observed,
            1,
            None,
            identity("b"),
            identity("e").uri,
            failed_manifest.identity,
            len(canonical_json_bytes(failed_manifest.to_dict())),
            ContentReference(
                "remote-lifecycle-evidence",
                "staged:remote-evidence.tar.gz",
                identity("c"),
            ),
            4096,
            "failed",
        )
        with self.assertRaises(ContractValidationError):
            wrong_diag_control.bind_imported_manifest(failed_manifest)
        good_diag_control = RemoteExecutionControlResult.from_dict(
            dict(
                wrong_diag_control.to_dict(),
                diagnostic_digest=failure.identity.uri,
            )
        )
        bound_failed = good_diag_control.bind_imported_manifest(failed_manifest)
        self.assertEqual(bound_failed.diagnostic_digest, failure.identity.uri)


if __name__ == "__main__":
    unittest.main()
