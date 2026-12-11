"""Critical contract, schema, archive, wheel, and isolation tests for ADR 0061."""

from __future__ import annotations

import base64
import hashlib
import io
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters.directory_artifacts import (
    DirectoryExportFile,
    encode_directory_export,
)
from literate_ai.adapters.retained_python_authority import (
    RetainedPythonBridgeError,
    reopen_retained_python_bridge,
)
from literate_ai.adapters.retained_python_runtime import current_interpreter_spec
from literate_ai.application.artifact_graph import create_artifact_build_graph
from literate_ai.contracts import (
    BlobRef,
    ContentIdentity,
    LibraryArtifactProduct,
    LibraryImportSurface,
    RepositoryBuildCommand,
    RepositoryBuildEnvironment,
    canonical_identity,
)
from literate_ai.contracts.executable_components.commands import (
    LibraryCapabilityImport,
)
from literate_ai.contracts.retained_libraries import RetainedLibraryExportSet
from literate_ai.contracts.retained_python import (
    FORBIDDEN_AMBIENT_PYTHON_ENV_VARS,
    RetainedPythonBridgeBinding,
    RetainedPythonBridgeReceipt,
    RetainedPythonBudget,
    RetainedPythonFileDelta,
    RetainedPythonImportOriginObservation,
    RetainedPythonProviderBinding,
    RetainedPythonSourceRetirement,
    RetainedPythonWorkspacePlan,
)
from literate_ai.storage import canonical_json_bytes
from tests.support import fixtures_test_artifact_graph_contracts as graph_fixtures
from tests.support.fixtures_test_schema_catalog import SchemaCatalog


def _id(seed: str) -> ContentIdentity:
    return canonical_identity({"seed": seed})


def _blob(data: bytes, media_type: str = "application/octet-stream") -> BlobRef:
    return BlobRef(
        digest=hashlib.sha256(data).hexdigest(),
        size=len(data),
        media_type=media_type,
    )


def _py_surface(
    package: str = "mathlib",
    module: str = "mathlib.algebra",
    symbols: tuple[str, ...] = ("affine_scale",),
) -> LibraryImportSurface:
    return LibraryImportSurface(
        language="python",
        package=package,
        capabilities=(
            LibraryCapabilityImport(
                capability=f"{package}-cap",
                interface_identity=_id(f"iface:{module}"),
                module=module,
                symbols=symbols,
            ),
        ),
    )


def _make_wheel_bytes(
    name: str,
    version: str,
    files: dict[str, bytes],
    *,
    tag: str = "py3-none-any",
    tamper_record: bool = False,
) -> bytes:
    dist_info = f"{name}-{version}.dist-info"
    all_files: dict[str, bytes] = dict(files)
    all_files[f"{dist_info}/METADATA"] = (
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n".encode()
    )
    all_files[f"{dist_info}/WHEEL"] = (
        "Wheel-Version: 1.0\nGenerator: litai-test\n"
        f"Root-Is-Purelib: true\nTag: {tag}\n"
    ).encode()
    record_lines: list[str] = []
    for rel, content in sorted(all_files.items()):
        digest = (
            base64.urlsafe_b64encode(hashlib.sha256(content).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        if tamper_record and rel.endswith(".py"):
            digest = "A" * 43
        record_lines.append(f"{rel},sha256={digest},{len(content)}")
    record_lines.append(f"{dist_info}/RECORD,,")
    all_files[f"{dist_info}/RECORD"] = ("\n".join(record_lines) + "\n").encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in sorted(all_files.items()):
            zf.writestr(rel, content)
    return buf.getvalue()


class RetainedPythonContractsTests(unittest.TestCase):
    def _sample_provider(self, **overrides) -> RetainedPythonProviderBinding:
        kwargs = {
            "provider_project_id": "mathlib",
            "provider_path": ".literate/native-projects/mathlib",
            "component_revision": _id("comp-rev"),
            "import_surface": _py_surface(),
            "public_interface_identities": (_id("iface:mathlib.algebra"),),
            "artifact_kind": "committed-cache",
            "package_root": ".litai-py-pkgs/mathlib",
            "source_prefix": "source",
            "qualification_identity": _id("qual"),
            "verifier_identity": _id("verifier"),
            "policy_identity": _id("policy"),
            "authority_projection_identity": _id("projection"),
            "cache_entry_identity": _id("cache-entry"),
            "source_tree_identity": _id("source-tree"),
        }
        kwargs.update(overrides)
        return RetainedPythonProviderBinding(**kwargs)

    def _sample_plan(self, **overrides) -> RetainedPythonWorkspacePlan:
        kwargs = {
            "importer_project_id": "calcapp",
            "implementation_root": "implementation",
            "wrapper_component": "components/legacy-project-wrapper",
            "harness_inventory_identity": _id("inventory"),
            "source_scope_identity": _id("source-scope"),
            "artifact_source_mode": "committed-cache",
            "offline": True,
            "interpreter": current_interpreter_spec(),
            "providers": (self._sample_provider(),),
            "gates": (
                RepositoryBuildCommand(
                    step_id="test",
                    argv=("python3", "-m", "unittest", "discover", "-s", "tests"),
                ),
            ),
            "prospective_retired_paths": ("calcapp/legacy_math.py",),
            "prospective_file_deltas": (
                RetainedPythonFileDelta(
                    path="calcapp/engine.py",
                    before=_blob(b"old\n"),
                    after=_blob(b"new\n"),
                ),
            ),
            "budgets": RetainedPythonBudget(),
            "minimum_test_count": 2,
        }
        kwargs.update(overrides)
        return RetainedPythonWorkspacePlan(**kwargs)

    def test_all_four_contracts_roundtrip_and_validate_against_v2_schema(self) -> None:
        catalog = SchemaCatalog()
        plan = self._sample_plan()
        plan_dict = plan.to_dict()
        self.assertEqual(RetainedPythonWorkspacePlan.from_dict(plan_dict), plan)
        catalog.validate("literate-ai/retained-python-workspace-plan@1", plan_dict)

        plan_bytes = canonical_json_bytes(plan_dict) + b"\n"
        binding = RetainedPythonBridgeBinding(
            importer_project_id="calcapp",
            workspace_plan_path=".literate/retained-python-workspace-plan.json",
            workspace_plan=_blob(plan_bytes, "application/json"),
            workspace_plan_identity=plan.identity,
        )
        binding_dict = binding.to_dict()
        self.assertEqual(RetainedPythonBridgeBinding.from_dict(binding_dict), binding)
        catalog.validate("literate-ai/retained-python-bridge-binding@1", binding_dict)

        origin = RetainedPythonImportOriginObservation(
            provider_project_id="mathlib",
            package_root=".litai-py-pkgs/mathlib",
            module="mathlib.algebra",
            resolved_origin=".litai-py-pkgs/mathlib/mathlib/algebra.py",
            origin_sha256="a" * 64,
        )
        receipt = RetainedPythonBridgeReceipt(
            importer_project_id="calcapp",
            binding_identity=binding.identity,
            workspace_plan_identity=plan.identity,
            consumer_source_tree_identity=_id("consumer-tree"),
            provider_materialization_identity=_id("mat"),
            interpreter_observation_identity=_id("interp"),
            import_origins=(origin,),
            executed_stages=("test",),
            test_count=3,
            prospective=True,
        )
        receipt_dict = receipt.to_dict()
        self.assertEqual(RetainedPythonBridgeReceipt.from_dict(receipt_dict), receipt)
        catalog.validate("literate-ai/retained-python-bridge-receipt@1", receipt_dict)

        retirement = RetainedPythonSourceRetirement(
            importer_project_id="calcapp",
            binding_identity=binding.identity,
            workspace_plan_identity=plan.identity,
            prospective_receipt_identity=receipt.identity,
            retired_paths=plan.prospective_retired_paths,
            file_deltas=plan.prospective_file_deltas,
        )
        retirement_dict = retirement.to_dict()
        self.assertEqual(
            RetainedPythonSourceRetirement.from_dict(retirement_dict), retirement
        )
        catalog.validate(
            "literate-ai/retained-python-source-retirement@1", retirement_dict
        )

    def test_contracts_refuse_trust_flags_non_python_ambient_env_and_collisions(
        self,
    ) -> None:
        plan_dict = self._sample_plan().to_dict()
        for bad_field in ("accepted", "trusted", "verified"):
            mutated = dict(plan_dict, **{bad_field: True})
            with self.assertRaises(ValueError):
                RetainedPythonWorkspacePlan.from_dict(mutated)

        # Reject non-Python import surface.
        rust_surface = LibraryImportSurface(
            language="rust",
            package="mathlib",
            capabilities=(
                LibraryCapabilityImport(
                    capability="rust-cap",
                    interface_identity=_id("iface:rust"),
                    module="mathlib::algebra",
                    symbols=("scale",),
                ),
            ),
        )
        with self.assertRaises(ValueError):
            self._sample_provider(import_surface=rust_surface)

        # Reject forbidden ambient Python env vars in runtime_environment and gate env.
        for env_name in (
            "PYTHONPATH",
            "PYTHONUSERBASE",
            "PIP_INDEX_URL",
            "VIRTUAL_ENV",
        ):
            self.assertIn(env_name, FORBIDDEN_AMBIENT_PYTHON_ENV_VARS)
            with self.assertRaises(ValueError):
                self._sample_plan(
                    runtime_environment=(
                        RepositoryBuildEnvironment(env_name, "/tmp/x"),
                    )
                )
            with self.assertRaises(ValueError):
                self._sample_plan(
                    gates=(
                        RepositoryBuildCommand(
                            step_id="test",
                            argv=("python3", "-m", "unittest"),
                            environment=(
                                RepositoryBuildEnvironment(env_name, "/tmp/x"),
                            ),
                        ),
                    )
                )

        # Reject network-enabled gate in offline plan.
        with self.assertRaises(ValueError):
            self._sample_plan(
                offline=True,
                gates=(
                    RepositoryBuildCommand(
                        step_id="test",
                        argv=("python3", "-m", "unittest"),
                        network=True,
                    ),
                ),
            )

        # Reject package_root overlapping implementation_root.
        with self.assertRaises(ValueError):
            self._sample_plan(
                providers=(self._sample_provider(package_root="implementation/pkgs"),)
            )

        # Reject overlapping top-level packages without explicit namespace_packages.
        p1 = self._sample_provider(
            provider_project_id="acme-one",
            provider_path=".literate/native-projects/acme-one",
            package_root=".litai-py-pkgs/acme-one",
            import_surface=_py_surface("acme", "acme.one", ("fn_one",)),
        )
        p2 = self._sample_provider(
            provider_project_id="acme-two",
            provider_path=".literate/native-projects/acme-two",
            package_root=".litai-py-pkgs/acme-two",
            import_surface=_py_surface("acme", "acme.two", ("fn_two",)),
        )
        with self.assertRaises(ValueError):
            self._sample_plan(providers=(p1, p2))

        # Explicitly declaring namespace_packages=("acme",) succeeds!
        p1_ns = self._sample_provider(
            provider_project_id="acme-one",
            provider_path=".literate/native-projects/acme-one",
            package_root=".litai-py-pkgs/acme-one",
            import_surface=_py_surface("acme", "acme.one", ("fn_one",)),
            namespace_packages=("acme",),
        )
        p2_ns = self._sample_provider(
            provider_project_id="acme-two",
            provider_path=".literate/native-projects/acme-two",
            package_root=".litai-py-pkgs/acme-two",
            import_surface=_py_surface("acme", "acme.two", ("fn_two",)),
            namespace_packages=("acme",),
        )
        ns_plan = self._sample_plan(providers=(p1_ns, p2_ns))
        self.assertEqual(len(ns_plan.providers), 2)

        # Reject origin escaping package_root.
        with self.assertRaises(ValueError):
            RetainedPythonImportOriginObservation(
                provider_project_id="mathlib",
                package_root=".litai-py-pkgs/mathlib",
                module="mathlib.algebra",
                resolved_origin="implementation/mathlib/algebra.py",
                origin_sha256="a" * 64,
            )

        # Reject prospective receipt with source_retirement_identity.
        with self.assertRaises(ValueError):
            RetainedPythonBridgeReceipt(
                importer_project_id="calcapp",
                binding_identity=_id("b"),
                workspace_plan_identity=_id("p"),
                consumer_source_tree_identity=_id("s"),
                provider_materialization_identity=_id("m"),
                interpreter_observation_identity=_id("i"),
                import_origins=(
                    RetainedPythonImportOriginObservation(
                        provider_project_id="mathlib",
                        package_root=".litai-py-pkgs/mathlib",
                        module="mathlib.algebra",
                        resolved_origin=".litai-py-pkgs/mathlib/mathlib/algebra.py",
                        origin_sha256="a" * 64,
                    ),
                ),
                executed_stages=("test",),
                test_count=1,
                prospective=True,
                source_retirement_identity=_id("retire"),
            )


class QualificationArchivePythonProfilesTests(unittest.TestCase):
    """Exercise source/wheel qualification-archive profiles and refusals."""

    def _make_consumer_project(self, root: Path):

        raise NotImplementedError

    def _scaffold_minimal_retained_project(self, root: Path):
        from literate_ai.adapters.harness_inventory import (
            inspect_harness,
        )
        from literate_ai.projects import ProjectConfigurationStore, load_project
        from tests.support.fixtures_test_project_agent_development_workflow import (
            _definition,
        )

        ProjectConfigurationStore(root).create(_definition(project_id="consumer-app"))
        impl_rel = "components/legacy-project-wrapper/implementation"
        impl = root / impl_rel
        (impl / "tests").mkdir(parents=True)
        (impl / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        (impl / "tests" / "test_app.py").write_text(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )
        inventory = inspect_harness(impl)
        inv_path = root / ".literate" / "harness-inventory.json"
        inv_path.parent.mkdir(parents=True, exist_ok=True)
        inv_path.write_bytes(canonical_json_bytes(inventory) + b"\n")
        (root / ".literate" / "legacy-lift-shift.json").write_bytes(
            canonical_json_bytes(
                {
                    "schema": "literate-ai/legacy-lift-shift@1",
                    "state": "passed",
                    "implementation_directory": impl_rel,
                }
            )
            + b"\n"
        )
        return load_project(root), inventory

    def _build_archive_binding(
        self,
        project_root: Path,
        inventory: dict[str, object],
        *,
        artifact_kind: str,
        package_bytes: bytes,
        package_media_type: str,
        surface: LibraryImportSurface,
        source_prefix: str = "",
        offline: bool = True,
    ) -> tuple[Path, Path, Path]:
        pkg_blob = _blob(package_bytes, package_media_type)
        fixture = graph_fixtures.ArtifactGraphTests()
        export = replace(
            fixture.export("mathlib"),
            role="library",
            media_type=package_media_type,
            blob=pkg_blob,
        )
        comp_rev = export.component_revision
        manifest = fixture.manifest(export)
        graph = create_artifact_build_graph(
            build_system_driver_identity=fixture.driver,
            manifests=(manifest,),
            link_roots=(export.identity,),
        )
        product = LibraryArtifactProduct(
            artifact_export=export,
            import_surface=surface,
        )
        export_set = RetainedLibraryExportSet(
            graph=graph,
            link_plan_identity=graph.link_plans[0].identity,
            libraries=(product,),
        )

        # Build qualification archive containing blobs/sha256/<digest>.
        archive_buf = io.BytesIO()
        with zipfile.ZipFile(archive_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"blobs/sha256/{pkg_blob.digest}", package_bytes)
        archive_bytes = archive_buf.getvalue()
        archive_path = project_root.parent / "qualification.zip"
        archive_path.write_bytes(archive_bytes)

        provider = RetainedPythonProviderBinding(
            provider_project_id="mathlib",
            provider_path="providers/mathlib",
            component_revision=comp_rev,
            import_surface=surface,
            public_interface_identities=(surface.capabilities[0].interface_identity,),
            artifact_kind=artifact_kind,
            package_root=".litai-py-pkgs/mathlib",
            source_prefix=source_prefix,
            qualification_identity=_id("qual"),
            verifier_identity=_id("verifier"),
            policy_identity=_id("policy"),
            export_identity=export.identity,
            export_blob=pkg_blob,
        )
        plan = RetainedPythonWorkspacePlan(
            importer_project_id="consumer-app",
            implementation_root="components/legacy-project-wrapper/implementation",
            wrapper_component="components/legacy-project-wrapper",
            harness_inventory_identity=canonical_identity(inventory),
            source_scope_identity=canonical_identity(inventory["source_scope"]),
            artifact_source_mode="qualification-archive",
            offline=offline,
            interpreter=current_interpreter_spec(),
            providers=(provider,),
            gates=(
                RepositoryBuildCommand(
                    step_id="test",
                    argv=("python3", "-m", "unittest", "discover", "-s", "tests"),
                ),
            ),
        )
        plan_bytes = canonical_json_bytes(plan.to_dict()) + b"\n"
        plan_path = project_root / ".literate" / "retained-python-workspace-plan.json"
        plan_path.write_bytes(plan_bytes)

        binding = RetainedPythonBridgeBinding(
            importer_project_id="consumer-app",
            workspace_plan_path=".literate/retained-python-workspace-plan.json",
            workspace_plan=_blob(plan_bytes, "application/json"),
            workspace_plan_identity=plan.identity,
            source_store_id="provider-cas",
            qualification_archive=_blob(archive_bytes, "application/zip"),
            run_identity=_id("run"),
            export_set=export_set,
        )
        binding_path = project_root / ".literate" / "retained-python-bridge.json"
        binding_path.write_bytes(canonical_json_bytes(binding.to_dict()) + b"\n")
        return binding_path, plan_path, archive_path

    def test_source_export_and_wheel_profiles_verify_and_refuse_tamper_and_bad_abi(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            proj_dir = base / "proj"
            proj_dir.mkdir()
            project, inventory = self._scaffold_minimal_retained_project(proj_dir)

            # 1. Source directory export succeeds cleanly.
            src_zip = encode_directory_export(
                (
                    DirectoryExportFile("source/mathlib/__init__.py", b"", 0o644),
                    DirectoryExportFile(
                        "source/mathlib/algebra.py",
                        b"def affine_scale(x, a, b):\n    return x * a + b\n",
                        0o644,
                    ),
                ),
                max_bytes=1024 * 1024,
                max_entries=64,
            )
            _bp, _pp, archive_path = self._build_archive_binding(
                proj_dir,
                inventory,
                artifact_kind="source",
                package_bytes=src_zip,
                package_media_type="application/zip",
                surface=_py_surface(),
                source_prefix="source",
            )
            verified = reopen_retained_python_bridge(
                project, qualification_archive_path=archive_path, offline=True
            )
            self.assertEqual(len(verified.providers), 1)
            self.assertEqual(verified.providers[0].top_level_packages, ("mathlib",))

            # 2. Offline mode refuses HTTPS archive fetch BEFORE transport.
            with (
                patch(
                    "literate_ai.adapters.retained_python_authority.HttpsEvidenceStore",
                    side_effect=AssertionError("network must not be constructed"),
                ),
                self.assertRaises(RetainedPythonBridgeError) as ctx,
            ):
                reopen_retained_python_bridge(
                    project,
                    https_base_url="https://example.invalid/cas",
                    offline=True,
                )
            self.assertEqual(
                ctx.exception.code, "retained_python.offline_network_forbidden"
            )

            # 3. Pure-Python wheel succeeds cleanly.
            wheel_bytes = _make_wheel_bytes(
                "mathlib",
                "1.0.0",
                {
                    "mathlib/__init__.py": b"",
                    "mathlib/algebra.py": (
                        b"def affine_scale(x, a, b):\n    return x * a + b\n"
                    ),
                },
            )
            _bp, _pp, archive_path = self._build_archive_binding(
                proj_dir,
                inventory,
                artifact_kind="wheel",
                package_bytes=wheel_bytes,
                package_media_type="application/zip",
                surface=_py_surface(),
            )
            verified_wheel = reopen_retained_python_bridge(
                project, qualification_archive_path=archive_path, offline=True
            )
            self.assertEqual(verified_wheel.providers[0].binding.artifact_kind, "wheel")

            # 4. Tampered wheel RECORD fails closed.
            bad_record_wheel = _make_wheel_bytes(
                "mathlib",
                "1.0.0",
                {
                    "mathlib/__init__.py": b"",
                    "mathlib/algebra.py": b"def affine_scale(x, a, b):\n    return 0\n",
                },
                tamper_record=True,
            )
            _bp, _pp, archive_path = self._build_archive_binding(
                proj_dir,
                inventory,
                artifact_kind="wheel",
                package_bytes=bad_record_wheel,
                package_media_type="application/zip",
                surface=_py_surface(),
            )
            with self.assertRaises(RetainedPythonBridgeError) as ctx:
                reopen_retained_python_bridge(
                    project, qualification_archive_path=archive_path, offline=True
                )
            self.assertEqual(ctx.exception.code, "retained_python.wheel_invalid")

            # 5. Platform-specific ABI wheel without matching target fails closed.
            abi_wheel = _make_wheel_bytes(
                "mathlib",
                "1.0.0",
                {
                    "mathlib/__init__.py": b"",
                    "mathlib/algebra.py": b"def affine_scale(x, a, b):\n    return x\n",
                },
                tag="cp312-cp312-manylinux_2_17_x86_64",
            )
            _bp, _pp, archive_path = self._build_archive_binding(
                proj_dir,
                inventory,
                artifact_kind="wheel",
                package_bytes=abi_wheel,
                package_media_type="application/zip",
                surface=_py_surface(),
            )
            with self.assertRaises(RetainedPythonBridgeError) as ctx:
                reopen_retained_python_bridge(
                    project, qualification_archive_path=archive_path, offline=True
                )
            self.assertEqual(
                ctx.exception.code, "retained_python.wheel_abi_unsupported"
            )

            # 6. Native binary (.so), .pth file, and stdlib shadowing (json) all refuse!
            for label, files, expected_code in (
                (
                    "native-so",
                    {
                        "mathlib/__init__.py": b"",
                        "mathlib/algebra.py": (
                            b"def affine_scale(x, a, b):\n    return x\n"
                        ),
                        "mathlib/_fast.so": b"\x7fELF",
                    },
                    "retained_python.native_extension_unsupported",
                ),
                (
                    "pth-file",
                    {
                        "mathlib/__init__.py": b"",
                        "mathlib/algebra.py": (
                            b"def affine_scale(x, a, b):\n    return x\n"
                        ),
                        "evil.pth": b"/tmp/ambient\n",
                    },
                    "retained_python.pth_forbidden",
                ),
                (
                    "stdlib-shadow",
                    {
                        "mathlib/__init__.py": b"",
                        "mathlib/algebra.py": (
                            b"def affine_scale(x, a, b):\n    return x\n"
                        ),
                        "json.py": b"loads = None\n",
                    },
                    "retained_python.stdlib_shadowing",
                ),
            ):
                with self.subTest(case=label):
                    w = _make_wheel_bytes("mathlib", "1.0.0", files)
                    _bp, _pp, archive_path = self._build_archive_binding(
                        proj_dir,
                        inventory,
                        artifact_kind="wheel",
                        package_bytes=w,
                        package_media_type="application/zip",
                        surface=_py_surface(),
                    )
                    with self.assertRaises(RetainedPythonBridgeError) as ctx:
                        reopen_retained_python_bridge(
                            project,
                            qualification_archive_path=archive_path,
                            offline=True,
                        )
                    self.assertEqual(ctx.exception.code, expected_code)
