"""Real Python library import projection (#516) and materialization (#517) tests."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from dataclasses import fields, replace
from pathlib import Path
from types import SimpleNamespace

from literate_ai.adapters.component_acceptance import (
    DeclaredLibraryAcceptanceCase,
    LibraryAcceptance,
)
from literate_ai.adapters.dependencies import (
    CycloneDxBomError,
    CycloneDxLifecycleResolver,
    DependencyObservationError,
    HostDependencyObservation,
    build_cyclonedx_bom,
    validate_cyclonedx_bom,
    validate_resolved_cyclonedx_bom,
)
from literate_ai.adapters.dependencies.admission import (
    reconcile_generated_dependencies,
)
from literate_ai.adapters.directory_artifacts import (
    DirectoryExportFile,
    encode_directory_export,
)
from literate_ai.adapters.lifecycle import (
    LocalComponentToolBinding,
    LocalSourceTreeRegistry,
    LocalStandardLifecyclePorts,
    local_tree_identity,
)
from literate_ai.adapters.lifecycle.python_libraries import (
    IMPORTS_MANIFEST_FILE,
    IMPORTS_ROOT_DIR,
    IMPORTS_SITE_DIR,
    materialize_python_library_imports,
    prepare_python_library_imports,
    require_python_library_source_bom,
    verify_materialized_python_library_imports,
)
from literate_ai.adapters.lifecycle.standard_local import LocalStandardLifecycleError
from literate_ai.adapters.models.coding_cli import (
    CodingCliError,
    RecipeLibraryDependency,
    _reconcile_authoritative_source_sbom,
    _require_recipe_authority_sbom,
)
from literate_ai.adapters.standard_project import (
    _STANDARD_BUILD_DRIVER,
    _STANDARD_LIBRARY_IMPORT_DRIVER,
    _STANDARD_LIBRARY_TEST_DRIVER,
    _encoded_library_import_surface,
    _encoded_toolchain_environment,
    project_locked_standard_toolchain_closure,
)
from literate_ai.application.library_artifacts import python_library_managed_properties
from literate_ai.contracts import (
    CYCLONEDX_SOURCE_SBOM_PATH,
    ArtifactExport,
    BlobRef,
    ComponentArtifactExportShape,
    ComponentCommandContract,
    ComponentCommandPhase,
    ComponentCommandToolBinding,
    ComponentLifecycleCommand,
    ContentIdentity,
    CycloneDxLifecycle,
    LibraryCapabilityImport,
    LibraryImportSurface,
    canonical_identity,
    component_bom_ref,
)
from literate_ai.contracts.executable_components.commands import LibraryConsumerBinding
from literate_ai.contracts.sbom import (
    LITERATE_LIBRARY_IMPORT_SURFACE_PROPERTY,
    LITERATE_PYTHON_TOP_LEVEL_IMPORT_PROPERTY,
    project_component_lock_managed_graph,
)
from tests.support.fixtures_test_coding_cli_generation import flavor, recipe
from tests.support.fixtures_test_component_node_generation_preparation import _fixture
from tests.support.fixtures_test_standard_command_projection import (
    _locked_snapshot,
    _observation,
    _tool,
)
from tests.support.standard_source_evidence_fixture import register_strict_source

_ACCEPTANCE_HARNESS = b"""import importlib,json,pathlib,sys
assert sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode
export=pathlib.Path(sys.argv[1]).resolve()
surface=json.loads(sys.argv[2])
cases=json.loads(sys.argv[3])
sys.path.insert(0,str(export/'source'))
observed=[]
for case in cases:
    capability=next(
        item for item in surface['capabilities']
        if item['capability']==case['capability']
    )
    module=importlib.import_module(capability['module'])
    assert pathlib.Path(module.__file__).resolve().is_relative_to(export / 'source')
    fn=getattr(module,capability['symbols'][0])
    observed.append({
        'case_id':case['case_id'],
        'capability':case['capability'],
        'result':fn(*case['arguments']),
    })
print(json.dumps({'schema':'literate-ai/library-acceptance-results@1','cases':observed}))
"""


class _EmptyObserver:
    def observe(self, _build, *, root_ref):
        return HostDependencyObservation((), ())


class PythonLibraryImportUnitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        probe = self.root / "mode-probe.py"
        probe.write_bytes(b"")
        probe.chmod(0o644)
        self.file_mode = stat.S_IMODE(probe.stat().st_mode)
        probe.unlink()
        _, snapshot, execution = _locked_snapshot(
            self.root, language="python", no_entrypoint=True
        )
        self.contract = project_locked_standard_toolchain_closure(
            snapshot,
            execution,
            host_platform="macos",
            toolchain_discoverer=lambda name, constraint, environment: _tool(name),
            dependency_observer=_observation,
        ).contracts[0]
        self.consumer = replace(
            self.contract, component_revision=canonical_identity("consumer")
        )
        self.surface = self.contract.library_import_surface
        self.capability = self.surface.capabilities[0]
        self.stdlib_modules = frozenset(sys.stdlib_module_names)
        self.blobs: dict[str, bytes] = {}
        self.contracts = {self.contract.component_revision.uri: self.contract}
        self.artifact, self.binding = self.provider(
            self.contract,
            f"def {self.capability.symbols[0]}(a, b):\n    return a + b\n",
            extra=(
                DirectoryExportFile(
                    "source/main.py",
                    b"SECRET = 999\n",
                    self.file_mode,
                ),
            ),
        )

    def provider(self, contract, body, extra=(), dependencies=()):
        surface = contract.library_import_surface
        cap = surface.capabilities[0]
        parts = cap.module.split(".")
        files = []
        if len(parts) > 1:
            files.append(
                DirectoryExportFile(
                    f"source/{parts[0]}/__init__.py", b"", self.file_mode
                )
            )
        files.append(
            DirectoryExportFile(
                "source/" + "/".join(parts) + ".py",
                body.encode("utf-8"),
                self.file_mode,
            )
        )
        files.extend(extra)
        content = encode_directory_export(
            tuple(files),
            max_bytes=1048576,
            max_entries=1000,
        )
        declaration = contract.artifact_export
        artifact = ArtifactExport(
            **{f.name: getattr(declaration, f.name) for f in fields(declaration)},
            component_revision=contract.component_revision,
            source_tree_identity=canonical_identity("source"),
            toolchain_identity=contract.language_compiler_identity,
            authorization_identity=canonical_identity("auth"),
            dependency_artifact_identities=dependencies,
            blob=BlobRef(
                hashlib.sha256(content).hexdigest(),
                len(content),
                media_type=declaration.media_type,
            ),
        )
        self.blobs[artifact.blob.digest] = content
        binding = LibraryConsumerBinding(
            consumer_component_revision=self.consumer.component_revision,
            provider_component_revision=contract.component_revision,
            capability=cap.capability,
            interface_identity=cap.interface_identity,
            artifact_identity=artifact.identity,
            import_surface_identity=surface.identity,
            target_identity=artifact.target_identity,
            dependency_artifact_identities=dependencies,
        )
        return artifact, binding

    def prepare(self, *, providers=None, bindings=None, contracts=None, stdlib=None):
        return prepare_python_library_imports(
            self.consumer,
            (self.artifact,) if providers is None else providers,
            (self.binding,) if bindings is None else bindings,
            self.contracts if contracts is None else contracts,
            lambda blob: self.blobs[blob.digest],
            stdlib_modules=self.stdlib_modules if stdlib is None else stdlib,
        )

    def test_stdlib_and_reserved_package_names_are_rejected_before_blob_reads(self):
        reads = []
        for bad_name in ("json", "sys", "main", "site", "tests"):
            with self.subTest(name=bad_name):
                bad_surface = replace(
                    self.surface,
                    package=bad_name,
                    capabilities=(replace(self.capability, module=f"{bad_name}.ops"),),
                )
                bad_contract = replace(
                    self.contract, library_import_surface=bad_surface
                )
                bad_binding = replace(
                    self.binding, import_surface_identity=bad_surface.identity
                )
                with self.assertRaises(ValueError):
                    prepare_python_library_imports(
                        self.consumer,
                        (self.artifact,),
                        (bad_binding,),
                        {bad_contract.component_revision.uri: bad_contract},
                        lambda blob: reads.append(blob.digest) or b"",
                        stdlib_modules=self.stdlib_modules,
                    )
        self.assertEqual(reads, [])

    def test_foreign_missing_duplicate_wrong_target_and_interface_bindings_refused(
        self,
    ):
        with self.assertRaises(ValueError):
            self.prepare(
                bindings=(
                    replace(
                        self.binding,
                        consumer_component_revision=canonical_identity("foreign"),
                    ),
                )
            )
        with self.assertRaises(ValueError):
            self.prepare(bindings=())
        with self.assertRaises(ValueError):
            self.prepare(bindings=(self.binding, self.binding))
        with self.assertRaises(ValueError):
            self.prepare(
                bindings=(
                    replace(
                        self.binding,
                        target_identity=canonical_identity("wrong-target"),
                    ),
                )
            )
        with self.assertRaises(ValueError):
            self.prepare(
                bindings=(
                    replace(
                        self.binding,
                        interface_identity=canonical_identity("wrong-interface"),
                    ),
                )
            )
        with self.assertRaises(ValueError):
            self.prepare(
                bindings=(
                    replace(
                        self.binding,
                        import_surface_identity=canonical_identity("wrong-surface"),
                    ),
                )
            )
        with self.assertRaises(ValueError):
            self.prepare(
                bindings=(
                    replace(
                        self.binding,
                        dependency_artifact_identities=(canonical_identity("dep"),),
                    ),
                )
            )

    def test_missing_module_ambiguous_layout_and_bytecode_rejected(self):
        pkg = self.surface.package
        # Missing capability module
        content = encode_directory_export(
            (DirectoryExportFile(f"source/{pkg}/__init__.py", b"", self.file_mode),),
            max_bytes=1048576,
            max_entries=1000,
        )
        missing_art = replace(
            self.artifact,
            blob=BlobRef(
                hashlib.sha256(content).hexdigest(),
                len(content),
                media_type=self.artifact.media_type,
            ),
        )
        self.blobs[missing_art.blob.digest] = content
        with self.assertRaises(ValueError):
            self.prepare(
                providers=(missing_art,),
                bindings=(
                    replace(self.binding, artifact_identity=missing_art.identity),
                ),
            )

        # Bytecode inside provider package
        pyc_art, pyc_bind = self.provider(
            self.contract,
            f"def {self.capability.symbols[0]}(a, b):\n    return a + b\n",
            extra=(
                DirectoryExportFile(
                    f"source/{pkg}/__pycache__/mod.pyc", b"\x00", self.file_mode
                ),
            ),
        )
        with self.assertRaises(ValueError):
            self.prepare(providers=(pyc_art,), bindings=(pyc_bind,))

        # Ambiguous package + module layout
        ambig_art, ambig_bind = self.provider(
            self.contract,
            f"def {self.capability.symbols[0]}(a, b):\n    return a + b\n",
            extra=(
                DirectoryExportFile(f"source/{pkg}.py", b"x = 1\n", self.file_mode),
            ),
        )
        with self.assertRaises(ValueError):
            self.prepare(providers=(ambig_art,), bindings=(ambig_bind,))

    def test_provider_byte_drift_and_oversize_claim_rejected(self):
        drifted = replace(self.artifact)
        self.blobs[drifted.blob.digest] = self.blobs[drifted.blob.digest] + b"x"
        with self.assertRaises(ValueError):
            self.prepare(providers=(drifted,))

        reads = []
        oversize = replace(
            self.artifact,
            blob=BlobRef(
                "0" * 64,
                512 * 1024 * 1024,
                media_type=self.artifact.media_type,
            ),
        )
        with self.assertRaises(ValueError):
            prepare_python_library_imports(
                self.consumer,
                (oversize,),
                (replace(self.binding, artifact_identity=oversize.identity),),
                self.contracts,
                lambda blob: reads.append(blob.digest) or b"",
                stdlib_modules=self.stdlib_modules,
            )
        self.assertEqual(reads, [])

    def test_consumer_shadowing_collision_and_post_write_tampering_refused(self):
        imports = self.prepare()
        pkg = self.surface.package

        # Consumer source directory shadows provider package
        shadow_dir = self.root / "shadow-dir"
        (shadow_dir / "source" / pkg).mkdir(parents=True)
        with self.assertRaises(ValueError):
            materialize_python_library_imports(imports, shadow_dir)

        # Consumer source .py module shadows provider package
        shadow_file = self.root / "shadow-file"
        (shadow_file / "source").mkdir(parents=True)
        (shadow_file / "source" / f"{pkg}.py").write_text("x = 1\n")
        with self.assertRaises(ValueError):
            materialize_python_library_imports(imports, shadow_file)

        # Clean materialization succeeds and excludes unrelated provider files.
        export = self.root / "clean-export"
        (export / "source").mkdir(parents=True)
        materialize_python_library_imports(imports, export)
        self.assertTrue(verify_materialized_python_library_imports(export))
        self.assertFalse(
            (export / IMPORTS_ROOT_DIR / IMPORTS_SITE_DIR / "main.py").exists()
        )

        # Second materialization is refused
        with self.assertRaises(ValueError):
            materialize_python_library_imports(imports, export)

        # Tampering with one byte in site/ is detected immediately
        target_py = (
            export
            / IMPORTS_ROOT_DIR
            / IMPORTS_SITE_DIR
            / Path(*self.capability.module.split(".")).with_suffix(".py")
        )
        original_bytes = target_py.read_bytes()
        target_py.write_bytes(original_bytes + b"# tampered\n")
        with self.assertRaises(ValueError):
            verify_materialized_python_library_imports(export)
        target_py.write_bytes(original_bytes)
        self.assertTrue(verify_materialized_python_library_imports(export))

        # Foreign file in site/ is detected immediately
        foreign = export / IMPORTS_ROOT_DIR / IMPORTS_SITE_DIR / "injected.py"
        foreign.write_text("x = 1\n")
        with self.assertRaises(ValueError):
            verify_materialized_python_library_imports(export)
        foreign.unlink()
        self.assertTrue(verify_materialized_python_library_imports(export))

        # Corrupting manifest is detected immediately
        manifest = export / IMPORTS_ROOT_DIR / IMPORTS_MANIFEST_FILE
        manifest.write_bytes(b"{}")
        with self.assertRaises(ValueError):
            verify_materialized_python_library_imports(export)


class PythonSbomProjectionAndLifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def _two_library_graph(self, *, package_aliases=None):
        """Build a 3-node chain lock where coordinate != Python import alias."""
        snapshot, execution = _fixture(
            root_name="application",
            library_names=frozenset({"storage", "service"}),
        )
        by_name = {
            node.revision.coordinate.name: node
            for node in snapshot.authority.lock.nodes
        }
        return snapshot, execution, by_name

    def test_reconcile_projects_managed_python_alias_and_admits_imports(
        self,
    ):
        """#516: derive alias from typed RecipeLibraryDependency, not basename."""
        snapshot, _execution, by_name = self._two_library_graph()
        service_node = by_name["service"]
        storage_node = by_name["storage"]
        managed_graph = project_component_lock_managed_graph(
            snapshot.authority.lock, service_node.revision.identity
        )
        # Choose a Python import package name distinct from coordinate "storage".
        provider_surface = LibraryImportSurface(
            "python",
            "vault_ops",
            (
                LibraryCapabilityImport(
                    "storage-api",
                    storage_node.revision.public_interfaces[0].identity,
                    "vault_ops.store",
                    ("compute",),
                ),
            ),
        )
        dependency = RecipeLibraryDependency(
            storage_node.revision.identity,
            "storage-api",
            storage_node.revision.public_interfaces[0].identity,
            provider_surface,
        )
        base_recipe = replace(
            recipe(flavor("python")),
            component_lock_identity=managed_graph.resolved_graph_identity,
            managed_sbom_graph=managed_graph,
            library_dependencies=(dependency,),
        )
        # Model writes a source BOM attempting to forge properties on the managed
        # provider and omitting the real alias.
        storage_ref = component_bom_ref(storage_node.revision.identity)
        raw_bytes, _ = build_cyclonedx_bom(
            lifecycle=CycloneDxLifecycle.SOURCE,
            managed_graph=managed_graph,
        )
        model_doc = json.loads(raw_bytes)
        for comp in model_doc["components"]:
            if comp["bom-ref"] == storage_ref:
                comp["properties"].append(
                    {"name": "model:untrusted", "value": "forged"}
                )
                comp["properties"].append(
                    {
                        "name": LITERATE_PYTHON_TOP_LEVEL_IMPORT_PROPERTY,
                        "value": "forged_alias",
                    }
                )
        files = {
            CYCLONEDX_SOURCE_SBOM_PATH: json.dumps(model_doc),
            "source/service_pkg/ops.py": (
                "from vault_ops.store import compute\n"
                "def run(x):\n    return compute(x)\n"
            ),
        }
        workspace = self.root / "ws"
        (workspace / "source" / ".literate").mkdir(parents=True)
        _reconcile_authoritative_source_sbom(base_recipe, workspace, files)
        reconciled_bytes = files[CYCLONEDX_SOURCE_SBOM_PATH].encode("utf-8")
        reconciled_doc = json.loads(reconciled_bytes)

        # Managed component carries exact framework properties and no model claims.
        managed_entry = next(
            c for c in reconciled_doc["components"] if c["bom-ref"] == storage_ref
        )
        props = [(p["name"], p["value"]) for p in managed_entry["properties"]]
        self.assertIn(
            (LITERATE_LIBRARY_IMPORT_SURFACE_PROPERTY, provider_surface.identity.uri),
            props,
        )
        self.assertIn((LITERATE_PYTHON_TOP_LEVEL_IMPORT_PROPERTY, "vault_ops"), props)
        self.assertNotIn(("model:untrusted", "forged"), props)
        self.assertNotIn(
            (LITERATE_PYTHON_TOP_LEVEL_IMPORT_PROPERTY, "forged_alias"), props
        )
        # No fake unmanaged pip/package component was invented.
        self.assertFalse(
            any(
                not c["bom-ref"].startswith("urn:literate-ai:")
                for c in reconciled_doc["components"]
            )
        )

        # Canonical SBOM passes validation, recipe authority, and import admission.
        expected_managed = {
            storage_ref: python_library_managed_properties(
                storage_node.revision.identity, provider_surface
            )
        }
        validate_cyclonedx_bom(
            reconciled_bytes,
            lifecycle=CycloneDxLifecycle.SOURCE,
            managed_graph=managed_graph,
            managed_component_properties=expected_managed,
        )
        _require_recipe_authority_sbom(reconciled_bytes, base_recipe)
        reconcile_generated_dependencies(files, reconciled_bytes)

        # Third-party undeclared imports are STILL refused!
        with_third_party = {
            **files,
            "source/service_pkg/ops.py": (
                "import requests\nfrom vault_ops.store import compute\n"
            ),
        }
        with self.assertRaises(DependencyObservationError) as ctx:
            reconcile_generated_dependencies(with_third_party, reconciled_bytes)
        self.assertEqual(ctx.exception.code, "dependencies.import-bom-mismatch")

        # Separate pip payload check still refuses unobserved third-party imports.
        with self.assertRaises(DependencyObservationError) as ctx:
            reconcile_generated_dependencies(
                with_third_party,
                reconciled_bytes,
                observed_python_imports=frozenset({"vault_ops"}),
            )
        self.assertEqual(ctx.exception.code, "dependencies.python-import-unobserved")

        # Prompt's minimal source BOM also projects the exact managed alias.
        self.assertIn("vault_ops", base_recipe.prompt())

        # Resolved BOM preserves managed aliases ONLY when verified custody is supplied.
        resolver_ok = CycloneDxLifecycleResolver(
            managed_graph=managed_graph,
            observer=_EmptyObserver(),
            evidence_path=self.root / "resolved-ok.cdx.json",
            managed_component_properties=expected_managed,
        )
        resolved = resolver_ok.resolve(
            {
                "effective_revision_digest": service_node.revision.identity.uri,
                "source_bundle_digest": canonical_identity("src").uri,
                "files": files,
            },
            {
                "artifact_path": str(workspace),
                "artifact_digest": canonical_identity("art").uri,
                "source_bundle_digest": canonical_identity("src").uri,
                "toolchain_identity": canonical_identity("tc").uri,
            },
        )
        resolved_bytes = (self.root / "resolved-ok.cdx.json").read_bytes()
        validate_resolved_cyclonedx_bom(
            resolved_bytes,
            source_content=reconciled_bytes,
            source_managed_graph=managed_graph,
            managed_component_properties=expected_managed,
        )
        self.assertIn("resolved_bom", resolved)

        # Without verified custody (empty managed properties), resolver refuses.
        resolver_unverified = CycloneDxLifecycleResolver(
            managed_graph=managed_graph,
            observer=_EmptyObserver(),
            evidence_path=self.root / "resolved-bad.cdx.json",
        )
        with self.assertRaises(CycloneDxBomError):
            resolver_unverified.validate_source(
                {
                    "effective_revision_digest": service_node.revision.identity.uri,
                    "source_bundle_digest": canonical_identity("src").uri,
                    "files": files,
                }
            )

        # Changed provider surface identity is refused at recipe and resolver checks.
        changed_surface = LibraryImportSurface(
            "python",
            "vault_ops",
            (
                LibraryCapabilityImport(
                    "storage-api",
                    storage_node.revision.public_interfaces[0].identity,
                    "vault_ops.store",
                    ("different_symbol",),
                ),
            ),
        )
        changed_recipe = replace(
            base_recipe,
            library_dependencies=(replace(dependency, import_surface=changed_surface),),
        )
        with self.assertRaises(CycloneDxBomError):
            _require_recipe_authority_sbom(reconciled_bytes, changed_recipe)

    def test_reconcile_refuses_third_party_shadowing_or_surface_claim(self):
        snapshot, _execution, by_name = self._two_library_graph()
        service_node = by_name["service"]
        storage_node = by_name["storage"]
        managed_graph = project_component_lock_managed_graph(
            snapshot.authority.lock, service_node.revision.identity
        )
        provider_surface = LibraryImportSurface(
            "python",
            "vault_ops",
            (
                LibraryCapabilityImport(
                    "storage-api",
                    storage_node.revision.public_interfaces[0].identity,
                    "vault_ops.store",
                    ("compute",),
                ),
            ),
        )
        dependency = RecipeLibraryDependency(
            storage_node.revision.identity,
            "storage-api",
            storage_node.revision.public_interfaces[0].identity,
            provider_surface,
        )
        base_recipe = replace(
            recipe(flavor("python")),
            component_lock_identity=managed_graph.resolved_graph_identity,
            managed_sbom_graph=managed_graph,
            library_dependencies=(dependency,),
        )
        fake_pip = {
            "type": "library",
            "bom-ref": "pkg:pypi/vault-ops@1.0.0",
            "name": "vault-ops",
            "version": "1.0.0",
            "purl": "pkg:pypi/vault-ops@1.0.0",
            "properties": [
                {"name": "literate-ai:dependency-kind", "value": "package"},
                {"name": "literate-ai:dependency-scope", "value": "runtime"},
                {
                    "name": LITERATE_PYTHON_TOP_LEVEL_IMPORT_PROPERTY,
                    "value": "vault_ops",
                },
            ],
        }
        raw_bytes, _ = build_cyclonedx_bom(
            lifecycle=CycloneDxLifecycle.SOURCE,
            managed_graph=managed_graph,
            additional_components=(fake_pip,),
            additional_edges=((managed_graph.root_ref, fake_pip["bom-ref"]),),
        )
        files = {CYCLONEDX_SOURCE_SBOM_PATH: raw_bytes.decode("utf-8")}
        workspace = self.root / "ws-shadow"
        workspace.mkdir()
        with self.assertRaises(CodingCliError):
            _reconcile_authoritative_source_sbom(base_recipe, workspace, files)

    def _run_python_chain_build(
        self,
        *,
        work_root: Path,
        transitive: bool,
        ambient_shadow_dir: Path | None = None,
    ):
        """Run a multi-node Python build, isolated test, import check, and oracle."""
        python_exe = sys.executable
        python_tool = LocalComponentToolBinding(python_exe)
        snapshot, execution = _fixture(
            root_name="application" if transitive else "service",
            library_names=frozenset({"storage", "service"})
            if transitive
            else frozenset({"storage"}),
        )
        names = {
            n.revision.identity.uri: n.revision.coordinate.name
            for n in snapshot.authority.lock.nodes
        }
        packages = {
            "storage": "vault_base",
            "service": "ledger_mid",
            "application": "runner_root",
        }
        contracts = []
        for plan in execution.generation_plans:
            name = names[plan.component_revision.uri]
            is_lib = (
                plan.component_revision != snapshot.authority.lock.root_revision
                if transitive
                else name in {"storage", "service"}
            )
            public = next(
                n
                for n in snapshot.authority.lock.nodes
                if n.revision.identity == plan.component_revision
            ).revision.public_interfaces
            package = packages[name]
            surface = (
                LibraryImportSurface(
                    "python",
                    package,
                    (
                        LibraryCapabilityImport(
                            name + "-api",
                            public[0].identity,
                            f"{package}.ops",
                            ("compute",),
                        ),
                    ),
                )
                if is_lib
                else None
            )
            export_id = name + "-tree"
            build_argv = (
                "{tool}",
                "-c",
                _STANDARD_BUILD_DRIVER,
                "python-tree",
                json.dumps([python_exe], separators=(",", ":")),
                _encoded_toolchain_environment(()),
                "{source_root}",
                "." if is_lib else "source/main.py",
                "{object_root}",
                "{export_path}",
            )
            if is_lib:
                test_argv = (
                    "{tool}",
                    "-c",
                    _STANDARD_LIBRARY_TEST_DRIVER,
                    "python",
                    json.dumps([python_exe], separators=(",", ":")),
                    "{export_path}",
                    "-",
                    "-",
                    "{artifact_root}",
                )
                execute_argv = (
                    "{tool}",
                    "-I",
                    "-S",
                    "-B",
                    "-c",
                    _STANDARD_LIBRARY_IMPORT_DRIVER,
                    "python",
                    json.dumps([python_exe], separators=(",", ":")),
                    _encoded_library_import_surface(surface),
                    "{export_path}",
                    "-",
                    "{artifact_root}",
                )
            else:
                from literate_ai.adapters.lifecycle.standard_runtime import (
                    STANDARD_PYTHON_RUNTIME_DRIVER,
                )

                test_argv = (
                    "{tool}",
                    "-c",
                    STANDARD_PYTHON_RUNTIME_DRIVER,
                    "{artifact_root}",
                    "{export_path}",
                    "tree",
                    "source/main.py",
                    "--litai-test",
                )
                execute_argv = (
                    "{tool}",
                    "-c",
                    STANDARD_PYTHON_RUNTIME_DRIVER,
                    "{artifact_root}",
                    "{export_path}",
                    "tree",
                    "source/main.py",
                    "--litai-smoke",
                )
            contracts.append(
                ComponentCommandContract(
                    plan.component_revision,
                    canonical_identity("authority"),
                    canonical_identity("resolver"),
                    python_tool.toolchain_identity,
                    python_tool.toolchain_identity,
                    python_tool.toolchain_identity,
                    (
                        ComponentLifecycleCommand(
                            ComponentCommandPhase.BUILD, build_argv
                        ),
                        ComponentLifecycleCommand(
                            ComponentCommandPhase.TEST, test_argv
                        ),
                        ComponentLifecycleCommand(
                            ComponentCommandPhase.EXECUTE, execute_argv
                        ),
                    ),
                    tuple(
                        ComponentCommandToolBinding(p, python_tool.toolchain_identity)
                        for p in ComponentCommandPhase
                    ),
                    ComponentArtifactExportShape(
                        export_id,
                        "library" if is_lib else "executable",
                        canonical_identity("abi"),
                        canonical_identity("target"),
                        "application/vnd.literate-ai.python-package-tree"
                        if is_lib
                        else "text/x-python",
                        canonical_identity("producer"),
                    ),
                    library_import_surface=surface,
                )
            )
        registry = LocalSourceTreeRegistry()
        ports = LocalStandardLifecyclePorts(
            source_trees=registry,
            object_root=work_root / "objects",
            contracts=tuple(contracts),
            tool_bindings=(python_tool,),
            provider_environment={
                c.artifact_export.export_id: (
                    "LITAI_PROVIDER_" + c.component_revision.digest[:16].upper(),
                    c.artifact_export.export_id,
                )
                for c in contracts
                if c.is_library
            },
        )
        by_revision = {c.component_revision.uri: c for c in contracts}
        ordered = sorted(
            execution.generation_plans,
            key=lambda p: {"storage": 0, "service": 1, "application": 2}[
                names[p.component_revision.uri]
            ],
        )
        exports = ()
        previous_contract = None
        built_by_name = {}
        export_paths_by_name = {}
        resolved_sboms_by_name = {}

        old_pythonpath = os.environ.get("PYTHONPATH")
        if ambient_shadow_dir is not None:
            os.environ["PYTHONPATH"] = str(ambient_shadow_dir)
        try:
            for plan in ordered:
                name = names[plan.component_revision.uri]
                contract = by_revision[plan.component_revision.uri]
                source = work_root / f"{name}-source"
                (source / "source").mkdir(parents=True)
                pkg = packages[name]
                if contract.is_library:
                    (source / "source" / pkg).mkdir()
                    (source / "source" / pkg / "__init__.py").write_text("")
                    if previous_contract is None:
                        (source / "source" / pkg / "ops.py").write_text(
                            "import math\n"
                            "def compute(a, b):\n"
                            "    return int(math.fsum([a, b])) * 10\n"
                        )
                    else:
                        prev_mod = (
                            previous_contract.library_import_surface.capabilities[
                                0
                            ].module
                        )
                        (source / "source" / pkg / "ops.py").write_text(
                            f"from {prev_mod} import compute as base_compute\n"
                            "def compute(a, b):\n"
                            "    return base_compute(a, b) + 3\n"
                        )
                    (source / "source" / "main.py").write_text(
                        "import importlib, json, sys\n"
                        f"from {pkg}.ops import compute\n"
                        "assert (\n"
                        "    sys.flags.isolated\n"
                        "    and sys.flags.no_site\n"
                        "    and sys.flags.dont_write_bytecode\n"
                        ")\n"
                        "try:\n"
                        "    importlib.import_module('ambient_poison_pkg')\n"
                        "    raise AssertionError('ambient PYTHONPATH leaked!')\n"
                        "except ModuleNotFoundError:\n"
                        "    pass\n"
                        "expected = 50 if "
                        + repr(previous_contract is None)
                        + " else 53\n"
                        "assert compute(2, 3) == expected, f'got {compute(2, 3)}'\n"
                        "if '--litai-test' in sys.argv:\n"
                        "    cases = [\n"
                        "        {'case_id': 'fixture-' + x, 'outcome': 'passed'}\n"
                        "        for x in ('example', 'boundary', 'invariant')\n"
                        "    ]\n"
                        "    print(json.dumps({\n"
                        "        'schema': 'literate-ai/generated-test-results@1',\n"
                        "        'cases': cases,\n"
                        "    }))\n"
                        "else:\n"
                        "    print(json.dumps({'result': compute(2, 3)}))\n"
                    )
                else:
                    prev_mod = previous_contract.library_import_surface.capabilities[
                        0
                    ].module
                    (source / "source" / "main.py").write_text(
                        "import json, sys\n"
                        f"from {prev_mod} import compute\n"
                        "assert compute(2, 3) == 53, f'got {compute(2, 3)}'\n"
                        "if '--litai-test' in sys.argv:\n"
                        "    cases = [\n"
                        "        {'case_id': 'fixture-' + x, 'outcome': 'passed'}\n"
                        "        for x in ('example', 'boundary', 'invariant')\n"
                        "    ]\n"
                        "    print(json.dumps({\n"
                        "        'schema': 'literate-ai/generated-test-results@1',\n"
                        "        'cases': cases,\n"
                        "    }))\n"
                        "else:\n"
                        "    print(json.dumps({'result': compute(2, 3)}))\n"
                    )

                managed_props = None
                if previous_contract is not None:
                    prev_ref = component_bom_ref(previous_contract.component_revision)
                    managed_props = {
                        prev_ref: python_library_managed_properties(
                            previous_contract.component_revision,
                            previous_contract.library_import_surface,
                        )
                    }
                candidate = register_strict_source(
                    registry,
                    source,
                    snapshot=snapshot,
                    generation_plan=plan,
                    identity_namespace=f"python-import-fixture-{name}",
                    managed_component_properties=managed_props,
                )
                intent = ports.create(execution, plan, candidate, exports, ())
                index = ports.index(
                    candidate.component_revision, candidate.tree_identity
                )
                build_plan = ports.finalize(intent, ports.authorize(intent, index))
                built = ports.build(build_plan, exports)
                self.assertEqual(ports.test(build_plan, built.exports).passed_count, 3)
                ports.execute(build_plan, built.exports)
                # Cache reuse produces identical export
                reused = ports.build(build_plan, exports)
                self.assertEqual(reused.exports, built.exports)

                export_path = ports.artifact_path(built.exports[0])
                built_by_name[name] = built.exports[0]
                export_paths_by_name[name] = export_path
                resolved_sbom_path = (
                    export_path.parent / ".literate" / "resolved-sbom.cdx.json"
                )
                resolved_sboms_by_name[name] = resolved_sbom_path.read_bytes()

                if previous_contract is not None:
                    self.assertTrue(
                        verify_materialized_python_library_imports(export_path)
                    )
                    source_bom_bytes = (
                        source / CYCLONEDX_SOURCE_SBOM_PATH
                    ).read_bytes()
                    managed_graph = project_component_lock_managed_graph(
                        snapshot.authority.lock, plan.component_revision
                    )
                    validate_resolved_cyclonedx_bom(
                        resolved_sboms_by_name[name],
                        source_content=source_bom_bytes,
                        source_managed_graph=managed_graph,
                        managed_component_properties=managed_props,
                    )

                exports = built.exports
                previous_contract = contract
        finally:
            if old_pythonpath is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = old_pythonpath

        return {
            "snapshot": snapshot,
            "ports": ports,
            "contracts": by_revision,
            "names": names,
            "built": built_by_name,
            "export_paths": export_paths_by_name,
            "resolved_sboms": resolved_sboms_by_name,
        }

    def test_end_to_end_python_library_consumer_acceptance_and_relocated_replay(self):
        """#516 + #517: real 3-node Python chain with ambient PYTHONPATH poison,
        isolated stdlib + provider calls, independent LibraryAcceptance oracle,
        and relocated archive/replay without producer workspaces."""
        ambient_poison = self.root / "ambient-poison"
        ambient_poison.mkdir()
        (ambient_poison / "ambient_poison_pkg.py").write_text("POISON = True\n")
        (ambient_poison / "vault_base.py").write_text(
            "def compute(a, b):\n    return -999999\n"
        )

        run1_root = self.root / "run-1"
        run1_root.mkdir()
        run1 = self._run_python_chain_build(
            work_root=run1_root, transitive=True, ambient_shadow_dir=ambient_poison
        )

        # Verify transitive closure inside application export: ledger_mid + vault_base.
        app_export = run1["export_paths"]["application"]
        self.assertTrue(
            (
                app_export
                / IMPORTS_ROOT_DIR
                / IMPORTS_SITE_DIR
                / "ledger_mid"
                / "ops.py"
            ).is_file()
        )
        self.assertTrue(
            (
                app_export
                / IMPORTS_ROOT_DIR
                / IMPORTS_SITE_DIR
                / "vault_base"
                / "ops.py"
            ).is_file()
        )

        # Run independent LibraryAcceptance oracle on `service` after relocating
        # only `service`'s sealed export and removing producer workspaces.
        service_export = run1["export_paths"]["service"]
        service_node = next(
            n
            for n in run1["snapshot"].authority.lock.nodes
            if n.revision.coordinate.name == "service"
        )
        service_contract = run1["contracts"][service_node.revision.identity.uri]
        service_surface = service_contract.library_import_surface

        relocated_root = self.root / "relocated-replay"
        relocated_export = relocated_root / service_contract.artifact_export.export_id
        shutil.copytree(service_export, relocated_export)

        # Remove original producer source workspaces completely before replay!
        shutil.rmtree(run1_root / "storage-source")
        shutil.rmtree(run1_root / "service-source")

        oracle = LibraryAcceptance(
            service_node.revision.coordinate.name,
            service_node.revision.specification_set_identity,
            tuple(
                sorted(
                    (ref.identity for ref in service_node.revision.public_interfaces),
                    key=lambda item: item.uri,
                )
            ),
            service_surface.identity,
            "python",
            ContentIdentity.parse_uri(
                "sha256:" + hashlib.sha256(_ACCEPTANCE_HARNESS).hexdigest()
            ),
            _ACCEPTANCE_HARNESS,
            (
                DeclaredLibraryAcceptanceCase("case-add", "service-api", [2, 3], 53),
                DeclaredLibraryAcceptanceCase("case-zero", "service-api", [0, 7], 73),
            ),
        )
        ports = run1["ports"]
        export_id = canonical_identity({"relocated": "service"})
        ports._planned_exports[service_node.revision.identity.uri] = SimpleNamespace(
            identity=export_id
        )
        custody = SimpleNamespace(
            root=relocated_root,
            artifact_paths={export_id.uri: relocated_export},
            tree_identity=local_tree_identity(relocated_root),
        )
        acceptance_id = canonical_identity({"relocated": "acceptance"})
        acceptance = ports._accept_library(
            run1["snapshot"].authority.lock,
            custody,
            SimpleNamespace(identity=acceptance_id),
            SimpleNamespace(identity=acceptance_id),
            oracle,
            acceptance_id,
            acceptance_id,
            component_revision=service_node.revision.identity,
        )
        self.assertTrue(acceptance.uri.startswith("sha256:"))

        # Tamper with 1 byte of the relocated provider closure -> must refuse.
        tampered_provider = (
            relocated_export
            / IMPORTS_ROOT_DIR
            / IMPORTS_SITE_DIR
            / "vault_base"
            / "ops.py"
        )
        tampered_provider.write_text("def compute(a, b):\n    return 50\n")
        tampered_custody = SimpleNamespace(
            root=relocated_root,
            artifact_paths={export_id.uri: relocated_export},
            tree_identity=local_tree_identity(relocated_root),
        )
        with self.assertRaises(LocalStandardLifecycleError):
            ports._accept_library(
                run1["snapshot"].authority.lock,
                tampered_custody,
                SimpleNamespace(identity=acceptance_id),
                SimpleNamespace(identity=acceptance_id),
                oracle,
                acceptance_id,
                acceptance_id,
                component_revision=service_node.revision.identity,
            )

        # Two clean runs in separate directories produce identical artifacts & SBOMs.
        run2_root = self.root / "run-2"
        run2_root.mkdir()
        run2 = self._run_python_chain_build(
            work_root=run2_root, transitive=True, ambient_shadow_dir=ambient_poison
        )
        for node_name in ("storage", "service", "application"):
            self.assertEqual(
                run1["built"][node_name].blob,
                run2["built"][node_name].blob,
                f"clean runs diverged for {node_name}",
            )
            self.assertEqual(
                run1["resolved_sboms"][node_name],
                run2["resolved_sboms"][node_name],
                f"resolved SBOM diverged for {node_name}",
            )

    def test_require_python_library_source_bom_rejects_missing_and_competing_aliases(
        self,
    ):
        snapshot, _execution, by_name = self._two_library_graph()
        service_node = by_name["service"]
        storage_node = by_name["storage"]
        managed_graph = project_component_lock_managed_graph(
            snapshot.authority.lock, service_node.revision.identity
        )
        storage_ref = component_bom_ref(storage_node.revision.identity)
        provider_surface = LibraryImportSurface(
            "python",
            "vault_ops",
            (
                LibraryCapabilityImport(
                    "storage-api",
                    storage_node.revision.public_interfaces[0].identity,
                    "vault_ops.store",
                    ("compute",),
                ),
            ),
        )
        # Missing alias on managed component -> refused
        missing_bom, _ = build_cyclonedx_bom(
            lifecycle=CycloneDxLifecycle.SOURCE,
            managed_graph=managed_graph,
        )
        # Valid alias on managed component -> accepted
        valid_props = {
            storage_ref: python_library_managed_properties(
                storage_node.revision.identity, provider_surface
            )
        }
        valid_bom, _ = build_cyclonedx_bom(
            lifecycle=CycloneDxLifecycle.SOURCE,
            managed_graph=managed_graph,
            managed_component_properties=valid_props,
        )
        # Build a minimal PythonLibraryImports matching storage_node
        from literate_ai.adapters.lifecycle.python_libraries import (
            PythonLibraryImports,
            PythonLibraryPackage,
        )

        dummy_art = ArtifactExport(
            "storage-tree",
            storage_node.revision.identity,
            "library",
            canonical_identity("abi"),
            canonical_identity("target"),
            "application/vnd.literate-ai.python-package-tree",
            canonical_identity("producer"),
            canonical_identity("src"),
            canonical_identity("tc"),
            canonical_identity("auth"),
            (),
            BlobRef(
                "0" * 64,
                1,
                media_type="application/vnd.literate-ai.python-package-tree",
            ),
        )
        dummy_binding = LibraryConsumerBinding(
            consumer_component_revision=service_node.revision.identity,
            provider_component_revision=storage_node.revision.identity,
            capability="storage-api",
            interface_identity=storage_node.revision.public_interfaces[0].identity,
            artifact_identity=dummy_art.identity,
            import_surface_identity=provider_surface.identity,
            target_identity=dummy_art.target_identity,
            dependency_artifact_identities=(),
        )
        imports = PythonLibraryImports(
            service_node.revision.identity,
            (
                PythonLibraryPackage(
                    "vault_ops",
                    dummy_art,
                    provider_surface,
                    (dummy_binding,),
                    (),
                    (("vault_ops.store", "vault_ops/store.py"),),
                ),
            ),
            tuple(sorted(sys.stdlib_module_names)),
        )
        require_python_library_source_bom(imports, valid_bom)
        with self.assertRaises(ValueError):
            require_python_library_source_bom(imports, missing_bom)


if __name__ == "__main__":
    unittest.main()
