"""Read-only native package batch planning CLI."""

from __future__ import annotations

import platform
import shutil
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from literate_ai.adapters.packaging import DirectoryPackageAdapter
from literate_ai.application.packaging import PackagingError
from literate_ai.cli.errors import CliFailure
from literate_ai.cli.package import (
    package_from_args,
)
from literate_ai.contracts.executable_components.packages import PackageKind
from literate_ai.contracts.execution_dispatch import ExecutionWorkerKind
from tests.support import fixtures_test_package_release_contracts as release_fixtures
from tests.support.fixtures_test_package_release_contracts import _identity


def _generation_plan(*, providers: tuple[str, ...]) -> dict[str, object]:
    return {
        "schema": "literate-ai/generation-plan@6",
        "component": {
            "coordinate": "component://example/hello",
            "version": "1.0.0",
            "identity": "sha256:" + "1" * 64,
            "revision_identity": "sha256:" + "2" * 64,
        },
        "resolution": {
            "component_lock_identity": "sha256:" + "3" * 64,
            "target_profile_identity": "sha256:" + "4" * 64,
            "root_revision_identity": "sha256:" + "2" * 64,
        },
        "specifications": [{"path": "component.md", "identity": "sha256:" + "5" * 64}],
        "input_closure": {
            "identity": "sha256:" + "6" * 64,
            "file_count": 4,
            "total_bytes": 1024,
        },
        "selected_flavors": [
            {
                "id": f"package.{provider}",
                "coordinate": f"flavor://literate-ai/package-{provider}",
                "axis": "packaging",
                "value": provider,
                "revision_identity": "sha256:" + str(index + 7) * 64,
                "slot_ids": ["package"],
            }
            for index, provider in enumerate(providers)
        ],
    }


class PackageCliTests(unittest.TestCase):
    def _args(self) -> Namespace:
        return Namespace(
            package_command="plan",
            component="samples/hello-component",
            project=".",
            target="host",
            flavor=[],
            model="pipeline-model",
        )

    def test_build_requires_explicit_host_execution_acknowledgement(self):
        args = self._args()
        args.package_command = "build"
        args.allow_host_execution = False
        generation = _generation_plan(providers=("pip",))
        with (
            mock.patch(
                "literate_ai.cli.package.discover_project",
                return_value=SimpleNamespace(root=Path("/project")),
            ),
            mock.patch(
                "literate_ai.cli.generation.plan_from_args", return_value=generation
            ),
            self.assertRaises(CliFailure) as raised,
        ):
            package_from_args(args)

        self.assertEqual(
            raised.exception.code, "package.host_execution_not_acknowledged"
        )

    def _build_args(self) -> Namespace:
        args = self._args()
        args.package_command = "build"
        args.allow_host_execution = True
        args.jobs = 1
        args.force_regeneration = False
        args.worker = None
        args.worker_param = []
        args.worker_config = None
        args.worker_timeout_seconds = 3600
        return args

    def test_npm_public_plan_build_verify_and_stale_input_refusal(self) -> None:
        self._public_archive_lifecycle("npm")

    def test_zip_public_plan_build_verify_and_stale_input_refusal(self) -> None:
        self._public_archive_lifecycle("zip")

    @unittest.skipUnless(
        platform.system().casefold() == "freebsd" and shutil.which("pkg-static"),
        "requires native FreeBSD pkg-static",
    )
    def test_native_pkg_public_batch_plumbing_with_injected_lifecycle(self):
        self._public_archive_lifecycle("pkg")

    def test_pkg_read_only_plan_does_not_discover_or_execute_native_tools(self):
        args = self._args()
        generation = _generation_plan(providers=("pkg",))
        with (
            mock.patch(
                "literate_ai.cli.package.discover_project",
                return_value=SimpleNamespace(root=Path("/project")),
            ),
            mock.patch(
                "literate_ai.cli.generation.plan_from_args", return_value=generation
            ),
            mock.patch(
                "literate_ai.cli.package.FreeBsdPkgToolBinding.discover"
            ) as discover,
        ):
            result, status = package_from_args(args)
        self.assertEqual(status, 0)
        self.assertEqual(result["providers"][0]["value"], "pkg")
        self.assertFalse(result["execution_authorized"])
        discover.assert_not_called()

    def test_pkg_rejects_foreign_os_remote_and_unqualified_target_before_native_tools(
        self,
    ):
        for operating_system, kind, target, code in (
            ("linux", ExecutionWorkerKind.LOCAL, "host", "package.worker_os_mismatch"),
            (
                "freebsd",
                ExecutionWorkerKind.SSH,
                "host",
                "package.remote_freebsd_dispatch_unavailable",
            ),
            (
                "freebsd",
                ExecutionWorkerKind.LOCAL,
                "cross",
                "package.freebsd_target_unqualified",
            ),
        ):
            args = self._build_args()
            args.target = target
            worker = SimpleNamespace(
                worker=SimpleNamespace(
                    kind=kind,
                    worker_id="fixture-worker",
                    requirements=SimpleNamespace(os_family=operating_system),
                )
            )
            with (
                self.subTest(os=operating_system, kind=kind, target=target),
                mock.patch(
                    "literate_ai.cli.package.discover_project",
                    return_value=SimpleNamespace(root=Path("/project")),
                ),
                mock.patch(
                    "literate_ai.cli.generation.plan_from_args",
                    return_value=_generation_plan(providers=("pkg",)),
                ),
                mock.patch(
                    "literate_ai.cli.execution_workers.select_execution_worker",
                    return_value=worker,
                ),
                mock.patch(
                    "literate_ai.cli.package.FreeBsdPkgToolBinding.discover"
                ) as discover,
                self.assertRaises(CliFailure) as raised,
            ):
                package_from_args(args)
            self.assertEqual(raised.exception.code, code)
            discover.assert_not_called()

    def test_pkg_missing_native_tool_refuses_before_the_accepted_lifecycle_runs(self):
        worker = SimpleNamespace(
            worker=SimpleNamespace(
                kind=ExecutionWorkerKind.LOCAL,
                worker_id="fixture-worker",
                requirements=SimpleNamespace(os_family="freebsd"),
            )
        )
        with (
            mock.patch(
                "literate_ai.cli.package.discover_project",
                return_value=SimpleNamespace(root=Path("/project")),
            ),
            mock.patch(
                "literate_ai.cli.generation.plan_from_args",
                return_value=_generation_plan(providers=("pkg",)),
            ),
            mock.patch(
                "literate_ai.cli.execution_workers.select_execution_worker",
                return_value=worker,
            ),
            mock.patch(
                "literate_ai.cli.package.FreeBsdPkgToolBinding.discover",
                side_effect=PackagingError("missing native tool"),
            ),
            mock.patch("literate_ai.cli.rebuild.rebuild_from_args") as rebuild,
            self.assertRaises(CliFailure) as raised,
        ):
            package_from_args(self._build_args())
        self.assertEqual(raised.exception.code, "package.execution_failed")
        rebuild.assert_not_called()

    def _public_archive_lifecycle(self, provider: str) -> None:
        generation = _generation_plan(providers=(provider,))
        release = release_fixtures.PackageReleaseContractTests()
        release.setUp()
        base_plan = release.plan(PackageKind.DIRECTORY, ())
        contents = {
            item.blob.identity: item.export_id.encode()
            for manifest in release.graph.manifests
            for item in manifest.exports
        }
        base_result = DirectoryPackageAdapter().package(
            base_plan, read_blob=lambda reference: contents[reference.identity]
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            specification = root / "components" / "javascript" / "component.md"
            specification.parent.mkdir(parents=True)
            specification.write_text("# Synthetic JavaScript\n", encoding="utf-8")
            custody_root = root / "accepted-package"
            for item in base_plan.inputs:
                path = custody_root.joinpath(*Path(item.path).parts)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(contents[item.blob.identity])
            object_root = root / "obj"
            object_root.mkdir()
            source_sbom = (
                b'{"bomFormat":"CycloneDX","lifecycle":"source","components":[]}'
            )
            resolved_sbom = (
                b'{"bomFormat":"CycloneDX","lifecycle":"resolved","components":[]}'
            )
            build_evidence = SimpleNamespace(
                identity=_identity("npm-build-evidence"),
                source_sbom=SimpleNamespace(bom_identity=_identity("npm-source-sbom")),
            )
            lifecycle = SimpleNamespace(
                identity=_identity("npm-lifecycle"),
                root_integration=SimpleNamespace(
                    package_plan=base_plan,
                    package_result=base_result,
                ),
                node_results=(
                    SimpleNamespace(
                        component_revision=base_plan.root_component_revision,
                        build_evidence=build_evidence,
                    ),
                ),
            )
            rebuilt = SimpleNamespace(execution=SimpleNamespace(lifecycle=lifecycle))
            ports = SimpleNamespace(
                project_package_custody=lambda *_args: SimpleNamespace(
                    root=custody_root
                ),
                source_sbom_content=lambda _evidence: source_sbom,
                resolved_sbom_content=lambda _evidence: resolved_sbom,
            )
            adapter = SimpleNamespace(runtime=SimpleNamespace(lifecycle_ports=ports))
            directories = SimpleNamespace(obj_dir=object_root)

            def rebuild(_args, *, standard_observer):
                standard_observer(rebuilt, adapter, None, directories)

            plan_args = self._args()
            plan_args.project = str(root)
            plan_args.component = "components/javascript"
            project = SimpleNamespace(root=root)
            with (
                mock.patch(
                    "literate_ai.cli.package.discover_project", return_value=project
                ),
                mock.patch(
                    "literate_ai.cli.generation.plan_from_args",
                    return_value=generation,
                ),
            ):
                declaration, status = package_from_args(plan_args)
            self.assertEqual(status, 0)
            self.assertEqual(declaration["providers"][0]["value"], provider)
            self.assertFalse(declaration["execution_authorized"])

            args = self._build_args()
            args.project = str(root)
            args.component = "components/javascript"
            with (
                mock.patch(
                    "literate_ai.cli.package.discover_project", return_value=project
                ),
                mock.patch(
                    "literate_ai.cli.generation.plan_from_args",
                    return_value=generation,
                ),
                mock.patch(
                    "literate_ai.cli.rebuild.rebuild_from_args", side_effect=rebuild
                ),
            ):
                built, status = package_from_args(args)
            self.assertEqual(status, 0)
            self.assertEqual(built["packages"][0]["provider"], provider)
            self.assertTrue(Path(built["packages"][0]["artifact"]).is_file())
            self.assertFalse(built["publication_authorized"])

            args.package_command = "verify"
            with (
                mock.patch(
                    "literate_ai.cli.package.discover_project", return_value=project
                ),
                mock.patch(
                    "literate_ai.cli.generation.plan_from_args",
                    return_value=generation,
                ),
                mock.patch(
                    "literate_ai.cli.package.resolve_cache_directories",
                    return_value=directories,
                ),
            ):
                verified, status = package_from_args(args)
            self.assertEqual(status, 0)
            self.assertEqual(verified["verified"][0]["provider"], provider)
            self.assertFalse(verified["publication_authorized"])
            if provider == "pkg":
                self.assertFalse(verified["verified"][0]["lifecycle_admitted"])

            stale = {**generation, "input_closure": {"identity": "sha256:" + "f" * 64}}
            with (
                mock.patch(
                    "literate_ai.cli.package.discover_project", return_value=project
                ),
                mock.patch(
                    "literate_ai.cli.generation.plan_from_args", return_value=stale
                ),
                mock.patch(
                    "literate_ai.cli.package.resolve_cache_directories",
                    return_value=directories,
                ),
                self.assertRaises(CliFailure) as raised,
            ):
                package_from_args(args)
            self.assertEqual(raised.exception.code, "package.declaration_changed")

    def test_locked_requires_python_projects_python_toolchain_constraint(self) -> None:
        from literate_ai.cli.package import _locked_requires_python
        from literate_ai.contracts.flavors import ToolchainConstraint

        prepared = Namespace(
            toolchain_constraints=(
                Namespace(
                    constraint=ToolchainConstraint(
                        toolchain="python", minimum_version=(3, 11)
                    )
                ),
                Namespace(
                    constraint=ToolchainConstraint(
                        toolchain="node", minimum_version=(20,)
                    )
                ),
            )
        )
        self.assertEqual(_locked_requires_python(prepared), ">=3.11")
        self.assertIsNone(_locked_requires_python(Namespace(toolchain_constraints=())))

    def test_public_pip_lifecycle_projects_portable_application_and_verifies(
        self,
    ) -> None:
        import hashlib
        import json
        import subprocess
        import sys
        from dataclasses import replace as dc_replace

        from literate_ai.application.packaging import PackagingError
        from literate_ai.contracts.blobs import BlobRef
        from literate_ai.contracts.executable_components.packages import (
            PackageEntrypoint,
            PackageFileKind,
            PackageInput,
        )
        from literate_ai.contracts.flavors import ToolchainConstraint

        generation = _generation_plan(providers=("pip",))
        generation["component"]["coordinate"] = "component://samples/hello"
        hello_source = (
            b"import json\n"
            b"import sys\n"
            b"\n"
            b'def greet(name="world"):\n'
            b'    return f"Hello, {name}!"\n'
            b"\n"
            b'if __name__ == "__main__":\n'
            b"    args = json.loads(sys.argv[1])\n"
            b"    print(json.dumps(greet(*args)))\n"
        )

        release = release_fixtures.PackageReleaseContractTests()
        release.setUp()
        template_plan = release.plan(PackageKind.DIRECTORY, ())
        export_blob = BlobRef(
            hashlib.sha256(hello_source).hexdigest(), len(hello_source)
        )
        base_plan = dc_replace(
            template_plan,
            inputs=(
                PackageInput(
                    "root/artifact-hello",
                    "application",
                    PackageFileKind.ARTIFACT,
                    template_plan.root_artifact_identity,
                    template_plan.target_identity,
                    export_blob,
                    True,
                ),
            ),
            entrypoints=(
                PackageEntrypoint(
                    "run",
                    "portable-application",
                    "root/artifact-hello",
                    template_plan.root_artifact_identity,
                ),
            ),
            runtime_requirements=(),
        )
        base_result = DirectoryPackageAdapter().package(
            base_plan, read_blob=lambda _ref: hello_source
        )
        prepared = Namespace(
            toolchain_constraints=(
                Namespace(
                    constraint=ToolchainConstraint(
                        toolchain="python", minimum_version=(3, 11)
                    )
                ),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            specification = root / "components" / "hello" / "component.md"
            specification.parent.mkdir(parents=True)
            specification.write_text("# Hello portable application\n", encoding="utf-8")
            custody_root = root / "accepted-package"
            artifact_file = custody_root / "root" / "artifact-hello"
            artifact_file.parent.mkdir(parents=True)
            artifact_file.write_bytes(hello_source)
            object_root = root / "obj"
            object_root.mkdir()
            source_sbom = (
                b'{"bomFormat":"CycloneDX","lifecycle":"source","components":[]}'
            )
            resolved_sbom = (
                b'{"bomFormat":"CycloneDX","lifecycle":"resolved","components":[]}'
            )
            build_evidence = SimpleNamespace(
                identity=_identity("pip-build-evidence"),
                source_sbom=SimpleNamespace(bom_identity=_identity("pip-source-sbom")),
            )
            lifecycle = SimpleNamespace(
                identity=_identity("pip-lifecycle"),
                root_integration=SimpleNamespace(
                    package_plan=base_plan,
                    package_result=base_result,
                ),
                node_results=(
                    SimpleNamespace(
                        component_revision=base_plan.root_component_revision,
                        build_evidence=build_evidence,
                    ),
                ),
            )
            rebuilt = SimpleNamespace(execution=SimpleNamespace(lifecycle=lifecycle))
            ports = SimpleNamespace(
                project_package_custody=lambda *_args: SimpleNamespace(
                    root=custody_root
                ),
                source_sbom_content=lambda _evidence: source_sbom,
                resolved_sbom_content=lambda _evidence: resolved_sbom,
            )
            adapter = SimpleNamespace(runtime=SimpleNamespace(lifecycle_ports=ports))
            directories = SimpleNamespace(obj_dir=object_root)

            def rebuild(_args, *, standard_observer):
                standard_observer(rebuilt, adapter, prepared, directories)

            project = SimpleNamespace(root=root)
            build_args = self._build_args()
            build_args.project = str(root)
            build_args.component = "components/hello"
            with (
                mock.patch(
                    "literate_ai.cli.package.discover_project", return_value=project
                ),
                mock.patch(
                    "literate_ai.cli.generation.plan_from_args",
                    return_value=generation,
                ),
                mock.patch(
                    "literate_ai.cli.rebuild.rebuild_from_args", side_effect=rebuild
                ),
            ):
                built, status = package_from_args(build_args)
            self.assertEqual(status, 0)
            wheel_path = Path(built["packages"][0]["artifact"])
            self.assertTrue(wheel_path.is_file())

            batch_manifest = Path(built["manifest"])
            evidence = json.loads(batch_manifest.read_text(encoding="utf-8"))
            self.assertEqual(evidence["providers"][0]["requires_python"], ">=3.11")
            self.assertEqual(
                [
                    item["wheel_path"]
                    for item in evidence["providers"][0]["import_files"]
                ],
                ["hello.py"],
            )

            verify_args = self._build_args()
            verify_args.package_command = "verify"
            verify_args.project = str(root)
            verify_args.component = "components/hello"
            with (
                mock.patch(
                    "literate_ai.cli.package.discover_project", return_value=project
                ),
                mock.patch(
                    "literate_ai.cli.generation.plan_from_args",
                    return_value=generation,
                ),
                mock.patch(
                    "literate_ai.cli.package.resolve_cache_directories",
                    return_value=directories,
                ),
            ):
                verified, status = package_from_args(verify_args)
            self.assertEqual(status, 0)
            self.assertEqual(verified["verified"][0]["provider"], "pip")

            # Install into an isolated site dir and verify import + data artifact.
            site_dir = root / "installed-site"
            site_dir.mkdir()
            install = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "--no-deps",
                    "--no-index",
                    "--target",
                    str(site_dir),
                    str(wheel_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(install.returncode, 0, install.stdout + install.stderr)
            imported = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    f"import sys; sys.path.insert(0, {str(site_dir)!r}); "
                    "from hello import greet; print(greet('x'))",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(imported.returncode, 0, imported.stdout + imported.stderr)
            self.assertEqual(imported.stdout.strip(), "Hello, x!")

            # Tampering with recorded import_files must fail verification closed.
            original_manifest = batch_manifest.read_bytes()
            tampered = json.loads(original_manifest)
            del tampered["providers"][0]["import_files"]
            batch_manifest.write_text(json.dumps(tampered), encoding="utf-8")
            try:
                with (
                    mock.patch(
                        "literate_ai.cli.package.discover_project",
                        return_value=project,
                    ),
                    mock.patch(
                        "literate_ai.cli.generation.plan_from_args",
                        return_value=generation,
                    ),
                    mock.patch(
                        "literate_ai.cli.package.resolve_cache_directories",
                        return_value=directories,
                    ),
                    self.assertRaises((CliFailure, PackagingError)),
                ):
                    package_from_args(verify_args)
            finally:
                batch_manifest.write_bytes(original_manifest)


if __name__ == "__main__":
    unittest.main()
