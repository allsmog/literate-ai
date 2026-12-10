"""Provider-neutral package adapter and runtime-closure tests."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from literate_ai.adapters.conan_packaging import (
    ConanPackageAdapter,
    ConanToolBinding,
)
from literate_ai.adapters.packaging import (
    DirectoryPackageAdapter,
    WheelImportFile,
    WheelPackageAdapter,
    materialized_package_input_bytes,
    native_archive_package_plan,
    project_wheel_import_files,
)
from literate_ai.application.packaging import PackagingError, verify_package_result
from literate_ai.contracts import BlobRef
from literate_ai.contracts.executable_components.packages import (
    PackageFileKind,
    PackageInput,
    PackageKind,
)
from tests.support import fixtures_test_package_release_contracts as release_fixtures
from tests.support.fixtures_test_package_release_contracts import _identity


class PackageAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = release_fixtures.PackageReleaseContractTests()
        self.fixture.setUp()
        self.contents = {
            item.blob.identity: item.export_id.encode()
            for manifest in self.fixture.graph.manifests
            for item in manifest.exports
        }

    def read(self, reference):
        return self.contents[reference.identity]

    def native_plan(self, packager_identity):
        plan = self.fixture.plan(PackageKind.ARCHIVE, ())
        resources = []
        for path, role, content, media_type in (
            (
                "specification/component.md",
                "component-specification",
                b"# Exact sample Component\n",
                "text/markdown",
            ),
            (
                "sbom/resolved.cdx.json",
                "cyclonedx-sbom",
                b'{"bomFormat":"CycloneDX","specVersion":"1.7"}',
                "application/vnd.cyclonedx+json",
            ),
        ):
            blob = BlobRef(
                hashlib.sha256(content).hexdigest(),
                len(content),
                media_type=media_type,
            )
            self.contents[blob.identity] = content
            resources.append(
                PackageInput(
                    path,
                    role,
                    PackageFileKind.RESOURCE,
                    _identity(role),
                    plan.target_identity,
                    blob,
                )
            )
        return replace(
            plan,
            packager_identity=packager_identity,
            inputs=tuple(
                sorted((*plan.inputs, *resources), key=lambda item: item.path)
            ),
        )

    def test_verification_rejects_wrong_package_bytes(self) -> None:
        plan = self.fixture.plan(PackageKind.RUNTIME_BUNDLE, ())
        result = DirectoryPackageAdapter().package(plan, read_blob=self.read)
        with self.assertRaisesRegex(PackagingError, "digest mismatch"):
            verify_package_result(
                plan,
                result,
                read_blob=lambda reference: b"x" * reference.size,
            )

    def test_native_wheel_is_deterministic_and_pip_installable(self) -> None:
        adapter = WheelPackageAdapter("sample_component", "1.0.0")
        plan = self.native_plan(adapter.packager_identity)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package-root"
            for item in plan.inputs:
                path = root.joinpath(*Path(item.path).parts)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(self.read(item.blob))

            first = adapter.package(plan, materialized_root=root)
            second_adapter = WheelPackageAdapter("sample_component", "1.0.0")
            second = second_adapter.package(plan, materialized_root=root)
            self.assertEqual(first, second)
            wheel = Path(temporary) / first.artifacts[0].path
            wheel_bytes = adapter.read_created_blob(first.artifacts[0].blob)
            wheel.write_bytes(wheel_bytes)
            WheelPackageAdapter("sample_component", "1.0.0").verify_bytes(
                first, wheel.read_bytes()
            )
            installed = Path(temporary) / "installed"
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "--no-deps",
                    "--no-index",
                    "--target",
                    str(installed),
                    str(wheel),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            for item in plan.inputs:
                self.assertTrue((installed / "literate-ai" / Path(item.path)).is_file())

    def test_native_conan_archive_restores_in_a_fresh_cache(self) -> None:
        conan = Path(sys.executable).parent / "conan"
        if not conan.is_file():
            self.skipTest("Conan is not installed beside the test interpreter")
        tool = ConanToolBinding.discover((str(conan),))
        adapter = ConanPackageAdapter("sample_component", "1.0.0", tool)
        plan = self.native_plan(adapter.packager_identity)
        with tempfile.TemporaryDirectory() as temporary:
            object_root = Path(temporary) / "_build"
            object_root.mkdir()
            root = Path(temporary) / "package-root"
            for item in plan.inputs:
                path = root.joinpath(*Path(item.path).parts)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(self.read(item.blob))

            result = adapter.package(
                plan,
                materialized_root=root,
                object_root=object_root,
            )
            archive = adapter.read_created_blob(result.artifacts[0].blob)
            ConanPackageAdapter("sample_component", "1.0.0", tool).verify_bytes(
                result,
                archive,
                object_root=object_root,
            )
            self.assertTrue(result.artifacts[0].path.endswith(".conan.tgz"))
            self.assertEqual(
                {item.path for item in result.files},
                {item.path for item in plan.inputs},
            )
            original = result.files[0]
            forged = replace(original, blob=BlobRef("0" * 64, original.blob.size))
            with self.assertRaisesRegex(PackagingError, "payload differs"):
                adapter.verify_bytes(
                    replace(result, files=(forged, *result.files[1:])),
                    archive,
                    object_root=object_root,
                )
            reserved = replace(plan.inputs[-1], path="conaninfo.txt")
            collision = replace(
                plan,
                inputs=tuple(
                    sorted((*plan.inputs, reserved), key=lambda item: item.path)
                ),
            )
            with self.assertRaisesRegex(PackagingError, "collides"):
                adapter.package(
                    collision, materialized_root=root, object_root=object_root
                )

    def test_native_wheel_emits_and_verifies_requires_python_from_toolchain_floor(
        self,
    ) -> None:
        import io
        import zipfile

        from literate_ai.adapters.packaging import requires_python_specifier
        from literate_ai.contracts.flavors import ToolchainConstraint

        self.assertEqual(
            requires_python_specifier(
                ToolchainConstraint(toolchain="python", minimum_version=(3, 11))
            ),
            ">=3.11",
        )
        self.assertEqual(
            requires_python_specifier(
                ToolchainConstraint(
                    toolchain="python",
                    minimum_version=(3, 11),
                    maximum_exclusive_version=(4, 0),
                )
            ),
            ">=3.11,<4.0",
        )
        self.assertEqual(
            requires_python_specifier(
                ToolchainConstraint(toolchain="python", required_version=(3, 12))
            ),
            "==3.12.*",
        )
        self.assertIsNone(
            requires_python_specifier(
                ToolchainConstraint(toolchain="node", minimum_version=(20,))
            )
        )
        with self.assertRaises(ValueError):
            WheelPackageAdapter(
                "sample_component", "1.0.0", requires_python="not valid"
            )

        baseline = WheelPackageAdapter("sample_component", "1.0.0")
        adapter = WheelPackageAdapter(
            "sample_component", "1.0.0", requires_python=">=3.11"
        )
        self.assertNotEqual(baseline.packager_identity, adapter.packager_identity)

        plan = self.native_plan(adapter.packager_identity)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package-root"
            for item in plan.inputs:
                path = root.joinpath(*Path(item.path).parts)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(self.read(item.blob))

            result = adapter.package(plan, materialized_root=root)
            wheel_bytes = adapter.read_created_blob(result.artifacts[0].blob)
            with zipfile.ZipFile(io.BytesIO(wheel_bytes)) as archive:
                metadata = archive.read(
                    "sample_component-1.0.0.dist-info/METADATA"
                ).decode("utf-8")
            self.assertIn("Requires-Python: >=3.11\n", metadata)
            WheelPackageAdapter(
                "sample_component", "1.0.0", requires_python=">=3.11"
            ).verify_bytes(result, wheel_bytes)
            with self.assertRaises(PackagingError):
                WheelPackageAdapter(
                    "sample_component", "1.0.0", requires_python=">=3.12"
                ).verify_bytes(result, wheel_bytes)

    def _plan_with_root_export(
        self, root: Path, export_rel: str, *, entrypoints: tuple | None = None
    ):
        from literate_ai.contracts.executable_components.packages import (
            PackageEntrypoint,
        )

        base = self.fixture.plan(PackageKind.DIRECTORY, ())
        export_path = root.joinpath(*Path(export_rel).parts)
        export_bytes = materialized_package_input_bytes(export_path)
        export_input = PackageInput(
            export_rel,
            "application" if entrypoints is None or entrypoints else "library",
            PackageFileKind.ARTIFACT,
            base.root_artifact_identity,
            base.target_identity,
            BlobRef(hashlib.sha256(export_bytes).hexdigest(), len(export_bytes)),
            bool(entrypoints is None or entrypoints),
        )
        resolved_entrypoints = (
            (
                PackageEntrypoint(
                    "run",
                    "portable-application",
                    export_rel,
                    base.root_artifact_identity,
                ),
            )
            if entrypoints is None
            else entrypoints
        )
        return replace(
            base,
            inputs=(export_input,),
            entrypoints=resolved_entrypoints,
            runtime_requirements=(),
        )

    def _pip_install_and_import(
        self, wheel_bytes: bytes, wheel_name: str, check_code: str
    ) -> str:
        with tempfile.TemporaryDirectory() as temporary:
            temp_root = Path(temporary)
            wheel_path = temp_root / wheel_name
            wheel_path.write_bytes(wheel_bytes)
            site_dir = temp_root / "site"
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
            self.assertEqual(
                install.returncode,
                0,
                f"pip install failed:\n{install.stdout}\n{install.stderr}",
            )
            run = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    f"import sys; sys.path.insert(0, {str(site_dir)!r}); {check_code}",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                run.returncode,
                0,
                f"import check failed:\n{run.stdout}\n{run.stderr}",
            )
            return run.stdout.strip()

    def test_native_wheel_projects_portable_application_single_file_and_pip_installs(
        self,
    ) -> None:
        import io
        import zipfile

        hello_source = (
            b"import json\n"
            b"import sys\n"
            b"\n"
            b'def greet(name="world"):\n'
            b'    return f"Hello, {name}!"\n'
            b"\n"
            b"def main(name='world'):\n"
            b"    return greet(name)\n"
            b"\n"
            b'if __name__ == "__main__":\n'
            b"    args = json.loads(sys.argv[1])\n"
            b"    print(json.dumps(main(*args)))\n"
        )
        spec_bytes = b"# Hello portable application\n"
        sbom_bytes = b'{"bomFormat":"CycloneDX","specVersion":"1.7"}'

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "input-root"
            artifact = root / "root" / "artifact-hello"
            artifact.parent.mkdir(parents=True)
            artifact.write_bytes(hello_source)
            (root / "specification").mkdir()
            (root / "specification" / "component.md").write_bytes(spec_bytes)
            (root / "sbom").mkdir()
            (root / "sbom" / "resolved.cdx.json").write_bytes(sbom_bytes)

            base_plan = self._plan_with_root_export(root, "root/artifact-hello")
            import_files = project_wheel_import_files(
                base_plan,
                materialized_root=root,
                distribution="hello",
            )
            self.assertEqual(
                tuple(item.wheel_path for item in import_files), ("hello.py",)
            )

            adapter = WheelPackageAdapter(
                "hello",
                "1.0.0",
                requires_python=">=3.11",
                import_files=import_files,
            )
            plan = native_archive_package_plan(
                base_plan,
                packager_identity=adapter.packager_identity,
                specification=spec_bytes,
                resolved_sbom=sbom_bytes,
                resolved_sbom_source_identity=_identity("hello-build-evidence"),
            )
            result = adapter.package(plan, materialized_root=root)
            wheel_bytes = adapter.read_created_blob(result.artifacts[0].blob)

            with zipfile.ZipFile(io.BytesIO(wheel_bytes)) as archive:
                names = set(archive.namelist())
                self.assertIn("hello.py", names)
                self.assertIn(
                    "hello-1.0.0.data/data/literate-ai/root/artifact-hello", names
                )
                self.assertIn(
                    "hello-1.0.0.data/data/literate-ai/PACKAGE_PLAN.json", names
                )
                self.assertIn(
                    "Root-Is-Purelib: true\n",
                    archive.read("hello-1.0.0.dist-info/WHEEL").decode("utf-8"),
                )
                self.assertEqual(archive.read("hello.py"), hello_source)

            WheelPackageAdapter(
                "hello",
                "1.0.0",
                requires_python=">=3.11",
                import_files=import_files,
            ).verify_bytes(result, wheel_bytes)
            with self.assertRaises(PackagingError):
                WheelPackageAdapter(
                    "hello", "1.0.0", requires_python=">=3.11"
                ).verify_bytes(result, wheel_bytes)
            forged = (
                WheelImportFile(
                    "hello.py",
                    "root/artifact-hello",
                    BlobRef("0" * 64, len(hello_source)),
                ),
            )
            with self.assertRaises(PackagingError):
                WheelPackageAdapter(
                    "hello",
                    "1.0.0",
                    requires_python=">=3.11",
                    import_files=forged,
                ).verify_bytes(result, wheel_bytes)

            output = self._pip_install_and_import(
                wheel_bytes,
                result.artifacts[0].path,
                "from hello import greet; print(greet('x'))",
            )
            self.assertEqual(output, "Hello, x!")

    def test_native_wheel_projects_tree_zipapp_and_library_import_surfaces(
        self,
    ) -> None:
        import zipfile

        from literate_ai.contracts.executable_components.commands import (
            LibraryCapabilityImport,
            LibraryImportSurface,
        )

        spec_bytes = b"# Component specification\n"
        sbom_bytes = b'{"bomFormat":"CycloneDX","specVersion":"1.7"}'

        # 1. Tree layout with explicit package + main.py + tests/ (tests/ excluded).
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "tree-pkg"
            src = root / "root" / "artifact-tree" / "source"
            (src / "hello").mkdir(parents=True)
            (src / "hello" / "__init__.py").write_text(
                "from .api import greet\n__all__ = ['greet']\n", encoding="utf-8"
            )
            (src / "hello" / "api.py").write_text(
                'def greet(name="world"):\n    return f"Hi, {name}!"\n',
                encoding="utf-8",
            )
            (src / "main.py").write_text(
                "from hello import greet\n"
                "def main(name='world'):\n"
                "    return greet(name)\n",
                encoding="utf-8",
            )
            (src / "tests").mkdir()
            (src / "tests" / "litai_test.py").write_text(
                "def test_ok():\n    assert True\n", encoding="utf-8"
            )
            (root / "specification").mkdir()
            (root / "specification" / "component.md").write_bytes(spec_bytes)
            (root / "sbom").mkdir()
            (root / "sbom" / "resolved.cdx.json").write_bytes(sbom_bytes)

            base_plan = self._plan_with_root_export(root, "root/artifact-tree")
            import_files = project_wheel_import_files(
                base_plan, materialized_root=root, distribution="hello"
            )
            self.assertEqual(
                tuple(item.wheel_path for item in import_files),
                ("hello/__init__.py", "hello/api.py"),
            )
            adapter = WheelPackageAdapter("hello", "1.0.0", import_files=import_files)
            plan = native_archive_package_plan(
                base_plan,
                packager_identity=adapter.packager_identity,
                specification=spec_bytes,
                resolved_sbom=sbom_bytes,
                resolved_sbom_source_identity=_identity("tree-build"),
            )
            result = adapter.package(plan, materialized_root=root)
            output = self._pip_install_and_import(
                adapter.read_created_blob(result.artifacts[0].blob),
                result.artifacts[0].path,
                "from hello import greet; print(greet('tree'))",
            )
            self.assertEqual(output, "Hi, tree!")

        # 2. Tree layout with main.py + helper module (main.py projected as <dist>.py).
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "tree-main"
            src = root / "root" / "artifact-main" / "source"
            src.mkdir(parents=True)
            (src / "helpers.py").write_text(
                'def fmt(name):\n    return f"Hello, {name}!"\n', encoding="utf-8"
            )
            (src / "main.py").write_text(
                "from helpers import fmt\n"
                "def greet(name='world'):\n"
                "    return fmt(name)\n",
                encoding="utf-8",
            )
            (root / "specification").mkdir()
            (root / "specification" / "component.md").write_bytes(spec_bytes)
            (root / "sbom").mkdir()
            (root / "sbom" / "resolved.cdx.json").write_bytes(sbom_bytes)

            base_plan = self._plan_with_root_export(root, "root/artifact-main")
            import_files = project_wheel_import_files(
                base_plan, materialized_root=root, distribution="hello"
            )
            self.assertEqual(
                tuple(item.wheel_path for item in import_files),
                ("hello.py", "helpers.py"),
            )
            adapter = WheelPackageAdapter("hello", "1.0.0", import_files=import_files)
            plan = native_archive_package_plan(
                base_plan,
                packager_identity=adapter.packager_identity,
                specification=spec_bytes,
                resolved_sbom=sbom_bytes,
                resolved_sbom_source_identity=_identity("main-build"),
            )
            result = adapter.package(plan, materialized_root=root)
            output = self._pip_install_and_import(
                adapter.read_created_blob(result.artifacts[0].blob),
                result.artifacts[0].path,
                "from hello import greet; print(greet('helper'))",
            )
            self.assertEqual(output, "Hello, helper!")

        # 3. Single-file zipapp export containing package + __main__.py.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "zipapp-root"
            zipapp_path = root / "root" / "artifact-zipapp"
            zipapp_path.parent.mkdir(parents=True)
            with zipfile.ZipFile(zipapp_path, "w") as archive:
                archive.writestr(
                    "hello/__init__.py",
                    'def greet(name="world"):\n    return f"Zip, {name}!"\n',
                )
                archive.writestr("__main__.py", "from hello import greet\n")
            (root / "specification").mkdir()
            (root / "specification" / "component.md").write_bytes(spec_bytes)
            (root / "sbom").mkdir()
            (root / "sbom" / "resolved.cdx.json").write_bytes(sbom_bytes)

            base_plan = self._plan_with_root_export(root, "root/artifact-zipapp")
            import_files = project_wheel_import_files(
                base_plan, materialized_root=root, distribution="hello"
            )
            self.assertEqual(
                tuple(item.wheel_path for item in import_files),
                ("hello/__init__.py",),
            )
            adapter = WheelPackageAdapter("hello", "1.0.0", import_files=import_files)
            plan = native_archive_package_plan(
                base_plan,
                packager_identity=adapter.packager_identity,
                specification=spec_bytes,
                resolved_sbom=sbom_bytes,
                resolved_sbom_source_identity=_identity("zipapp-build"),
            )
            result = adapter.package(plan, materialized_root=root)
            output = self._pip_install_and_import(
                adapter.read_created_blob(result.artifacts[0].blob),
                result.artifacts[0].path,
                "from hello import greet; print(greet('app'))",
            )
            self.assertEqual(output, "Zip, app!")

        # 4. Python library Component with LibraryImportSurface + transitive dep.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "lib-root"
            export_dir = root / "root" / "artifact-lib"
            (export_dir / "source" / "greeter").mkdir(parents=True)
            (export_dir / "source" / "greeter" / "__init__.py").write_text(
                "from dep_fmt import wrap\n"
                "def greet(name='world'):\n"
                "    return wrap(name)\n",
                encoding="utf-8",
            )
            (export_dir / ".litai-python-imports" / "site").mkdir(parents=True)
            (export_dir / ".litai-python-imports" / "site" / "dep_fmt.py").write_text(
                'def wrap(name):\n    return f"Lib, {name}!"\n', encoding="utf-8"
            )
            (root / "specification").mkdir()
            (root / "specification" / "component.md").write_bytes(spec_bytes)
            (root / "sbom").mkdir()
            (root / "sbom" / "resolved.cdx.json").write_bytes(sbom_bytes)

            surface = LibraryImportSurface(
                "python",
                "greeter",
                (
                    LibraryCapabilityImport(
                        "greeter.greet",
                        _identity("greeter-iface"),
                        "greeter",
                        ("greet",),
                    ),
                ),
            )
            base_plan = self._plan_with_root_export(
                root, "root/artifact-lib", entrypoints=()
            )
            import_files = project_wheel_import_files(
                base_plan,
                materialized_root=root,
                distribution="greeter",
                library_import_surface=surface,
            )
            self.assertEqual(
                tuple(item.wheel_path for item in import_files),
                ("dep_fmt.py", "greeter/__init__.py"),
            )
            adapter = WheelPackageAdapter("greeter", "1.0.0", import_files=import_files)
            plan = native_archive_package_plan(
                base_plan,
                packager_identity=adapter.packager_identity,
                specification=spec_bytes,
                resolved_sbom=sbom_bytes,
                resolved_sbom_source_identity=_identity("lib-build"),
            )
            result = adapter.package(plan, materialized_root=root)
            output = self._pip_install_and_import(
                adapter.read_created_blob(result.artifacts[0].blob),
                result.artifacts[0].path,
                "from greeter import greet; print(greet('world'))",
            )
            self.assertEqual(output, "Lib, world!")

            missing_surface = LibraryImportSurface(
                "python",
                "greeter",
                (
                    LibraryCapabilityImport(
                        "greeter.missing",
                        _identity("greeter-missing"),
                        "greeter.missing",
                        ("missing",),
                    ),
                ),
            )
            with self.assertRaises(PackagingError):
                project_wheel_import_files(
                    base_plan,
                    materialized_root=root,
                    distribution="greeter",
                    library_import_surface=missing_surface,
                )


if __name__ == "__main__":
    unittest.main()
