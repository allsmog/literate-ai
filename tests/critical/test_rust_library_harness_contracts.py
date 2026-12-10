"""Bounded Rust v2 harness contracts, v1/v2 oracle boundaries and reopen checks.

These are fast, deterministic protocol and contract controls without Cargo
execution. Native Cargo execution and installed-wheel proof live separately.
"""

from __future__ import annotations

import copy
import hashlib
import json
import unittest
from dataclasses import replace
from pathlib import Path

from literate_ai.adapters.component_acceptance import (
    LIBRARY_SCHEMA,
    ComponentAcceptanceError,
    LibraryAcceptance,
    load_library_acceptance,
    load_versioned_library_acceptance,
)
from literate_ai.adapters.qualification_capture import (
    QualificationEvidenceReader,
    QualificationEvidenceRecorder,
)
from literate_ai.adapters.retained_cargo_input_owners_v2 import (
    RetainedCargoInputRootV2,
    capture_retained_cargo_input_owners_v2,
)
from literate_ai.adapters.rust_library_acceptance import (
    RUST_LIBRARY_SCHEMA,
    RustLibraryAcceptance,
    capture_loaded_rust_library_verifier_inputs,
)
from literate_ai.adapters.rust_library_harness_execution import (
    _manifest,
    _require_results,
    _result_values_differ,
    observe_rust_harness_resolution,
    verify_rust_harness_execution,
)
from literate_ai.contracts import (
    ContentIdentity,
    LibraryCapabilityImport,
    LibraryImportSurface,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from literate_ai.contracts.product_json import product_json_bytes
from literate_ai.contracts.retained_cargo_custody import (
    RetainedCargoCustodyPolicy,
    RetainedCargoInputBudget,
    RetainedCargoOwnerBudget,
)
from literate_ai.contracts.rust_library_harness import (
    MAX_DIRECT_DEPENDENCIES,
    MAX_LOCKFILE_BYTES,
    MAX_SELECTED_FEATURES,
    RustHarnessInputSources,
    RustHarnessLockfile,
    RustHarnessRegistryDependency,
    RustHarnessResolution,
    RustHarnessResolvedDependency,
    RustHarnessResolvedPackage,
    RustLibraryHarnessDependencies,
    rust_registry_source,
)
from tests.support.rust_fixture_root import owned_rust_fixture_root

REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"


def _digest(content: bytes) -> ContentIdentity:
    return ContentIdentity.parse_uri("sha256:" + hashlib.sha256(content).hexdigest())


class RustLibraryHarnessContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = owned_rust_fixture_root(self, prefix="rust contracts ")
        for name in ("cargo-home", "vendor/serde_json-1.0.151", "workspace"):
            (self.root / name).mkdir(parents=True)
        (self.root / "cargo-home/marker").write_bytes(b"home\n")
        (self.root / "workspace/Cargo.toml").write_bytes(b"[workspace]\n")
        (self.root / "vendor/serde_json-1.0.151/Cargo.toml").write_bytes(
            b'[package]\nname="serde_json"\nversion="1.0.151"\n'
        )
        self.lock = b"version = 4\n"
        (self.root / "Cargo.lock").write_bytes(self.lock)
        self.harness = b"fn main() {}\n"
        (self.root / "harness.rs").write_bytes(self.harness)
        self.interface = canonical_identity("rust contract interface")
        self.specification = canonical_identity("rust contract specification")
        self.surface = LibraryImportSurface(
            "rust",
            "qualified_fixture",
            (
                LibraryCapabilityImport(
                    "qualified.answer",
                    self.interface,
                    "qualified_fixture",
                    ("answer",),
                ),
            ),
        )
        self.roots = (
            ("cargo-home", "cargo-home"),
            ("external:VERIFIER_VENDOR", "vendor"),
            ("workspace", "workspace"),
        )
        budget = RetainedCargoInputBudget(32, 64, 16384, 65536)
        self.policy = RetainedCargoCustodyPolicy(
            tuple(RetainedCargoOwnerBudget(scope, budget) for scope, _ in self.roots),
            RetainedCargoInputBudget(96, 192, 16384, 196608),
        )
        self.owners = capture_retained_cargo_input_owners_v2(
            tuple(
                RetainedCargoInputRootV2(scope, self.root / path)
                for scope, path in self.roots
            ),
            policy=self.policy,
            maximum_metadata_bytes=64 * 1024**2,
        )
        self.serde = RustHarnessResolvedPackage(
            "input:external:VERIFIER_VENDOR",
            "serde_json-1.0.151/Cargo.toml",
            "serde_json",
            "1.0.151",
            REGISTRY,
            ("default", "std"),
            (),
        )
        self.library = RustHarnessResolvedPackage(
            "library",
            "Cargo.toml",
            "qualified-fixture",
            "1.0.0",
            None,
            ("checked",),
            (),
        )
        self.verifier = RustHarnessResolvedPackage(
            "harness",
            "Cargo.toml",
            "litai-library-acceptance",
            "0.0.0",
            None,
            (),
            (
                RustHarnessResolvedDependency(
                    "qualified_fixture", self.library.identity, None, None
                ),
                RustHarnessResolvedDependency(
                    "serde_json", self.serde.identity, None, None
                ),
            ),
        )
        self.resolution = RustHarnessResolution(
            self.verifier.identity,
            self.library.identity,
            tuple(
                sorted(
                    (self.serde, self.library, self.verifier),
                    key=lambda row: row.identity.uri,
                )
            ),
        )
        self.cargo_identity = canonical_identity("cargo-tool")
        self.rust_identity = canonical_identity("rust-tool")
        self.declaration = RustLibraryHarnessDependencies(
            (
                RustHarnessRegistryDependency(
                    "serde_json",
                    "serde_json",
                    "1.0.151",
                    "crates-io",
                    REGISTRY,
                    True,
                    (),
                ),
            ),
            RustHarnessLockfile("Cargo.lock", _digest(self.lock), len(self.lock)),
            RustHarnessInputSources(
                self.roots, self.policy, self.owners.identity, 64 * 1024**2
            ),
            self.resolution,
            self.cargo_identity,
            self.rust_identity,
            60,
            65536,
            65536,
        )

    def _base_v1_document(self) -> dict:
        return {
            "schema": LIBRARY_SCHEMA,
            "component": "qualified-fixture",
            "specification_set_identity": self.specification.uri,
            "public_interface_identities": [self.interface.uri],
            "import_surface_identity": self.surface.identity.uri,
            "language": "rust",
            "harness": "harness.rs",
            "harness_identity": _digest(self.harness).uri,
            "cases": [
                {
                    "case_id": "actual",
                    "capability": "qualified.answer",
                    "arguments": [{"value": 1}],
                    "expected_result": {"answer": 42},
                }
            ],
        }

    def _v2_document(self, declaration=None) -> dict:
        return {
            **self._base_v1_document(),
            "schema": RUST_LIBRARY_SCHEMA,
            "rust_harness": (declaration or self.declaration).to_dict(),
        }

    def test_v1_oracle_preserves_closed_fields_and_identities(self) -> None:
        v1_path = self.root / "v1.json"
        v1_doc = self._base_v1_document()
        v1_path.write_text(json.dumps(v1_doc, sort_keys=True), encoding="utf-8")
        direct = load_library_acceptance(v1_path, "qualified-fixture")
        dispatched = load_versioned_library_acceptance(v1_path, "qualified-fixture")
        self.assertIs(type(direct), LibraryAcceptance)
        self.assertIs(type(dispatched), LibraryAcceptance)
        self.assertEqual(direct.identity, dispatched.identity)

        # Unknown fields (including rust_harness) remain refused in v1.
        for extra in ("rust_harness", "unexpected"):
            with self.subTest(extra=extra):
                bad = self.root / f"v1-{extra}.json"
                bad.write_text(
                    json.dumps(
                        {**v1_doc, extra: self.declaration.to_dict()}, sort_keys=True
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(ComponentAcceptanceError):
                    load_versioned_library_acceptance(bad, "qualified-fixture")

    def test_v2_oracle_rejects_non_rust_unknown_fields_and_forged_instances(
        self,
    ) -> None:
        v2_path = self.root / "v2.json"
        v2_doc = self._v2_document()
        v2_path.write_text(json.dumps(v2_doc, sort_keys=True), encoding="utf-8")
        loaded = load_versioned_library_acceptance(v2_path, "qualified-fixture")
        self.assertIs(type(loaded), RustLibraryAcceptance)
        self.assertEqual(loaded.identity_document()["schema"], RUST_LIBRARY_SCHEMA)

        # Copying or reconstructing cannot enter live verifier input capture.
        for forged in (copy.copy(loaded), replace(loaded)):
            with self.assertRaises(ComponentAcceptanceError):
                with capture_loaded_rust_library_verifier_inputs(forged):
                    self.fail("forged oracle entered verifier capture")

        # Non-Rust v2, missing rust_harness, unknown field, duplicate key, NaN refuse.
        invalid_payloads = {
            "python-v2": json.dumps({**v2_doc, "language": "python"}).encode(),
            "missing-rust-harness": json.dumps(
                {k: v for k, v in v2_doc.items() if k != "rust_harness"}
            ).encode(),
            "unknown-field": json.dumps({**v2_doc, "extra": 1}).encode(),
            "duplicate-key": (json.dumps(v2_doc)[:-1] + ',"language":"rust"}').encode(),
            "nonfinite": (json.dumps(v2_doc).replace("42", "NaN")).encode(),
        }
        for name, raw in invalid_payloads.items():
            with self.subTest(invalid=name):
                path = self.root / f"bad-{name}.json"
                path.write_bytes(raw)
                with self.assertRaises(ComponentAcceptanceError):
                    load_versioned_library_acceptance(path, "qualified-fixture")

    def test_declaration_rejects_ranges_floating_sources_collisions_and_bad_budgets(
        self,
    ) -> None:
        for bad_version in ("^1.0.151", ">=1.0.0", "1.0.*", "*"):
            with self.subTest(version=bad_version):
                with self.assertRaises(ValueError):
                    RustHarnessRegistryDependency(
                        "serde_json",
                        "serde_json",
                        bad_version,
                        "crates-io",
                        REGISTRY,
                        True,
                        (),
                    )
        for bad_source in (
            "git+https://example.invalid/repo.git#deadbeef",
            "path+/tmp/local",
            "registry+https://user:pass@example.invalid/index",
            "registry+https://example.invalid/index?q=1",
            "registry+https://example.invalid/index#frag",
        ):
            with self.subTest(source=bad_source):
                with self.assertRaises(ValueError):
                    rust_registry_source(bad_source, "source")

        # Canonical Rust alias collision (`-` vs `_`) with library or peer dep.
        with self.assertRaises(ValueError):
            self.declaration.require_library_alias("serde-json")
        dep_a = RustHarnessRegistryDependency(
            "foo-bar", "foo-bar", "1.0.0", "crates-io", REGISTRY, False, ()
        )
        dep_b = RustHarnessRegistryDependency(
            "foo_bar", "foo-bar", "1.0.0", "crates-io", REGISTRY, False, ()
        )
        with self.assertRaises(ValueError):
            replace(self.declaration, dependencies=(dep_a, dep_b))

        # Competing source identities for the same registry name refuse.
        dep_other = RustHarnessRegistryDependency(
            "other_crate",
            "other-crate",
            "1.0.0",
            "crates-io",
            "registry+https://other.invalid/index",
            False,
            (),
        )
        with self.assertRaises(ValueError):
            replace(
                self.declaration,
                dependencies=(dep_other, *self.declaration.dependencies),
            )

        # Lockfile sibling and 16 MiB cap checks.
        with self.assertRaises(ValueError):
            RustHarnessLockfile("sub/Cargo.lock", _digest(self.lock), len(self.lock))
        with self.assertRaises(ValueError):
            RustHarnessLockfile("Cargo.lock", _digest(self.lock), 0)
        with self.assertRaises(ValueError):
            RustHarnessLockfile(
                "Cargo.lock", _digest(self.lock), MAX_LOCKFILE_BYTES + 1
            )
        with self.assertRaises(ValueError):
            RustHarnessLockfile("Cargo.lock", _digest(self.lock), True)  # type: ignore[arg-type]

        # Timeout and stdout/stderr zero, boolean, and over-ceiling caps.
        for field_name, bad_values in (
            ("timeout_seconds", (0, -1, True, 301)),
            ("stdout_limit_bytes", (0, -1, False, 16 * 1024**2 + 1)),
            ("stderr_limit_bytes", (0, -1, True, 16 * 1024**2 + 1)),
        ):
            for bad in bad_values:
                with self.subTest(field=field_name, bad=bad):
                    with self.assertRaises(ValueError):
                        replace(self.declaration, **{field_name: bad})

        # Direct dependency count > 128 and aggregate features > 4096 refuse.
        self.assertEqual(MAX_DIRECT_DEPENDENCIES, 128)
        self.assertEqual(MAX_SELECTED_FEATURES, 4096)
        too_many_deps = tuple(
            RustHarnessRegistryDependency(
                f"dep_{i:03}", f"dep-{i:03}", "1.0.0", "crates-io", REGISTRY, False, ()
            )
            for i in range(MAX_DIRECT_DEPENDENCIES + 1)
        )
        with self.assertRaises(ValueError):
            replace(self.declaration, dependencies=too_many_deps)

    def test_result_values_differ_keeps_inventory_and_capability_terminal(
        self,
    ) -> None:
        v2_path = self.root / "v2-results.json"
        v2_path.write_text(
            json.dumps(self._v2_document(), sort_keys=True), encoding="utf-8"
        )
        oracle = load_versioned_library_acceptance(v2_path, "qualified-fixture")
        matching = json.dumps(
            {
                "schema": "literate-ai/library-acceptance-results@1",
                "cases": [
                    {
                        "case_id": "actual",
                        "capability": "qualified.answer",
                        "result": {"answer": 42},
                    }
                ],
            }
        ).encode()
        self.assertIs(_result_values_differ(matching, oracle), False)
        _require_results(matching, oracle)

        wrong_value = json.dumps(
            {
                "schema": "literate-ai/library-acceptance-results@1",
                "cases": [
                    {
                        "case_id": "actual",
                        "capability": "qualified.answer",
                        "result": {"answer": 41},
                    }
                ],
            }
        ).encode()
        self.assertIs(_result_values_differ(wrong_value, oracle), True)
        with self.assertRaises(ComponentAcceptanceError) as refused:
            _require_results(wrong_value, oracle)
        self.assertEqual(
            refused.exception.code, "component_acceptance.rust_harness_result_mismatch"
        )

        # Wrong case_id or wrong capability raises directly in _result_values_differ.
        for label, case_id, capability in (
            ("wrong-case-id", "substituted", "qualified.answer"),
            ("wrong-capability", "actual", "other.capability"),
        ):
            with self.subTest(case=label):
                payload = json.dumps(
                    {
                        "schema": "literate-ai/library-acceptance-results@1",
                        "cases": [
                            {
                                "case_id": case_id,
                                "capability": capability,
                                "result": {"answer": 42},
                            }
                        ],
                    }
                ).encode()
                with self.assertRaises(ComponentAcceptanceError) as caught:
                    _result_values_differ(payload, oracle)
                self.assertEqual(
                    caught.exception.code,
                    "component_acceptance.rust_harness_result_mismatch",
                )

    def test_resolution_observer_refuses_unexpected_missing_feature_and_registry_drift(
        self,
    ) -> None:
        harness = Path("/tmp/litai-harness-stage")
        export = Path("/tmp/litai-library-export")
        roots = tuple((scope, self.root / path) for scope, path in self.roots)

        def metadata_document(
            *,
            extra_package: bool = False,
            drop_serde: bool = False,
            serde_features: list[str] | None = None,
            serde_source: str = REGISTRY,
            escape_manifest: bool = False,
        ) -> bytes:
            by_id = {row.identity: row for row in self.resolution.packages}
            owners = {
                "harness": harness,
                "library": export,
                **{"input:" + scope: path for scope, path in roots},
            }
            pkgs = []
            nodes = []
            for row in self.resolution.packages:
                if drop_serde and row.name == "serde_json":
                    continue
                manifest_path = str(owners[row.scope] / row.manifest)
                if escape_manifest and row.name == "serde_json":
                    manifest_path = "/outside/unreviewed/Cargo.toml"
                pkgs.append(
                    {
                        "id": row.identity.uri,
                        "name": row.name,
                        "version": row.version,
                        "source": serde_source
                        if row.name == "serde_json"
                        else row.source,
                        "manifest_path": manifest_path,
                    }
                )
                nodes.append(
                    {
                        "id": row.identity.uri,
                        "features": (
                            serde_features
                            if row.name == "serde_json" and serde_features is not None
                            else list(row.features)
                        ),
                        "deps": [
                            {
                                "name": edge.alias,
                                "pkg": by_id[edge.provider].identity.uri,
                                "dep_kinds": [
                                    {"kind": edge.kind, "target": edge.target}
                                ],
                            }
                            for edge in row.dependencies
                        ],
                    }
                )
            if extra_package:
                pkgs.append(
                    {
                        "id": "unexpected-pkg",
                        "name": "unexpected",
                        "version": "0.1.0",
                        "source": REGISTRY,
                        "manifest_path": str(
                            self.root / "vendor/unexpected-0.1.0/Cargo.toml"
                        ),
                    }
                )
                nodes.append({"id": "unexpected-pkg", "features": [], "deps": []})
            return json.dumps(
                {
                    "version": 1,
                    "workspace_root": str(harness),
                    "target_directory": str(harness / "target"),
                    "packages": pkgs,
                    "resolve": {"root": self.resolution.root.uri, "nodes": nodes},
                }
            ).encode()

        observed = observe_rust_harness_resolution(
            metadata_document(),
            declaration=self.declaration,
            harness=harness,
            export=export,
            roots=roots,
            current_paths=False,
        )
        self.assertEqual(observed, self.resolution)

        for label, kwargs, expected_code in (
            (
                "unexpected-dependency",
                {"extra_package": True},
                "component_acceptance.rust_harness_metadata_membership",
            ),
            (
                "missing-dependency",
                {"drop_serde": True},
                "component_acceptance.rust_harness_metadata_membership",
            ),
            (
                "feature-drift",
                {"serde_features": ["default"]},
                "component_acceptance.rust_harness_resolution_drift",
            ),
            (
                "registry-drift",
                {"serde_source": "registry+https://evil.invalid/index"},
                "component_acceptance.rust_harness_resolution_drift",
            ),
            (
                "escaping-manifest",
                {"escape_manifest": True},
                "component_acceptance.rust_harness_metadata_owner",
            ),
        ):
            with self.subTest(drift=label):
                with self.assertRaises(ComponentAcceptanceError) as refused:
                    observe_rust_harness_resolution(
                        metadata_document(**kwargs),
                        declaration=self.declaration,
                        harness=harness,
                        export=export,
                        roots=roots,
                        current_paths=False,
                    )
                self.assertEqual(refused.exception.code, expected_code)

    def test_verify_execution_and_qualification_capture_reopen_and_refuse_tampering(
        self,
    ) -> None:
        from literate_ai.adapters.builders.cargo import (
            _identity as cargo_identity,
        )
        from literate_ai.adapters.builders.rust import _rust_toolchain_identity

        cargo_cmd = ("/opt/rust/bin/cargo",)
        rustc_cmd = ("/opt/rust/bin/rustc",)
        launcher_digest = "sha256:" + "1" * 64
        compiler_digest = "sha256:" + "2" * 64
        cargo_id = ContentIdentity.parse_uri(
            cargo_identity(
                command=cargo_cmd,
                launcher_executable=cargo_cmd[0],
                launcher_digest=launcher_digest,
                version="cargo 1.83.0",
                version_info=(1, 83, 0),
            )
        )
        rust_id = ContentIdentity.parse_uri(
            _rust_toolchain_identity(
                rustc_cmd,
                rustc_cmd[0],
                launcher_digest,
                rustc_cmd[0],
                compiler_digest,
                "rustc 1.83.0",
            )
        )
        declaration = replace(
            self.declaration, cargo_toolchain=cargo_id, rust_toolchain=rust_id
        )
        v2_path = self.root / "v2-reopen.json"
        v2_path.write_text(
            json.dumps(self._v2_document(declaration), sort_keys=True),
            encoding="utf-8",
        )
        oracle = load_versioned_library_acceptance(v2_path, "qualified-fixture")
        harness = Path("/tmp/litai-reopen-harness")
        export = Path("/tmp/litai-reopen-export")
        roots = tuple((scope, self.root / path) for scope, path in self.roots)
        manifest = _manifest(
            oracle, library_alias=self.surface.package, library_directory=export
        )
        by_id = {row.identity: row for row in declaration.resolution.packages}
        owners = {
            "harness": harness,
            "library": export,
            **{"input:" + scope: path for scope, path in roots},
        }
        metadata_stdout = json.dumps(
            {
                "version": 1,
                "workspace_root": str(harness),
                "target_directory": str(harness / "target"),
                "packages": [
                    {
                        "id": row.identity.uri,
                        "name": row.name,
                        "version": row.version,
                        "source": row.source,
                        "manifest_path": str(owners[row.scope] / row.manifest),
                    }
                    for row in declaration.resolution.packages
                ],
                "resolve": {
                    "root": declaration.resolution.root.uri,
                    "nodes": [
                        {
                            "id": row.identity.uri,
                            "features": list(row.features),
                            "deps": [
                                {
                                    "name": edge.alias,
                                    "pkg": by_id[edge.provider].identity.uri,
                                    "dep_kinds": [
                                        {"kind": edge.kind, "target": edge.target}
                                    ],
                                }
                                for edge in row.dependencies
                            ],
                        }
                        for row in declaration.resolution.packages
                    ],
                },
            }
        ).encode()
        execute_stdout = json.dumps(
            {
                "schema": "literate-ai/library-acceptance-results@1",
                "cases": [
                    {
                        "case_id": "actual",
                        "capability": "qualified.answer",
                        "result": {"answer": 42},
                    }
                ],
            }
        ).encode()
        recorder = QualificationEvidenceRecorder(max_bytes=16 * 1024**2, max_records=64)
        with capture_loaded_rust_library_verifier_inputs(oracle) as current:
            verifier_inputs_id = current.identity.uri
        env_id = canonical_identity({"CARGO_NET_OFFLINE": "true"}).uri
        common = [
            "--offline",
            "--locked",
            "--manifest-path",
            str(harness / "Cargo.toml"),
        ]
        cases_doc = product_json_bytes(
            [
                {
                    "case_id": row.case_id,
                    "capability": row.capability,
                    "arguments": row.arguments,
                }
                for row in oracle.cases
            ]
        ).decode()
        surface_doc = canonical_json_bytes(self.surface.to_dict()).decode()
        observation = {
            "schema": "literate-ai/rust-library-harness-execution@1",
            "oracle_identity": oracle.identity.uri,
            "declaration_identity": canonical_identity(declaration.to_dict()).uri,
            "verifier_inputs_identity": verifier_inputs_id,
            "input_owners_identity": declaration.inputs.owners_identity.uri,
            "lockfile_identity": recorder.remember_bytes(self.lock).uri,
            "manifest_identity": recorder.remember_bytes(manifest).uri,
            "resolution": declaration.resolution.to_dict(),
            "cargo_toolchain_identity": cargo_id.uri,
            "rust_toolchain_identity": rust_id.uri,
            "native_verifier_identity": recorder.remember_bytes(b"ELF-fixture").uri,
            "execution_roots": {
                "harness": str(harness),
                "library": str(export),
                "inputs": [
                    {"scope": scope, "root": str(path)} for scope, path in roots
                ],
            },
            "cargo_command": list(cargo_cmd),
            "rustc_command": list(rustc_cmd),
            "cargo_observation": {
                "command": list(cargo_cmd),
                "launcher_executable": cargo_cmd[0],
                "launcher_digest": launcher_digest,
                "version": "cargo 1.83.0",
                "version_info": [1, 83, 0],
                "identity": cargo_id.uri,
            },
            "rust_observation": {
                "command": list(rustc_cmd),
                "launcher_executable": rustc_cmd[0],
                "launcher_digest": launcher_digest,
                "compiler_executable": rustc_cmd[0],
                "compiler_digest": compiler_digest,
                "version": "rustc 1.83.0",
                "identity": rust_id.uri,
            },
            "commands": [
                {
                    "phase": "metadata_before",
                    "argv": [*cargo_cmd, "metadata", "--format-version", "1", *common],
                    "environment_identity": env_id,
                    "exit_code": 0,
                    "stdout_identity": recorder.remember_bytes(metadata_stdout).uri,
                    "stderr_identity": recorder.remember_bytes(b"").uri,
                },
                {
                    "phase": "build",
                    "argv": [
                        *cargo_cmd,
                        "build",
                        "--quiet",
                        *common,
                        "--target-dir",
                        str(harness / "target"),
                    ],
                    "environment_identity": env_id,
                    "exit_code": 0,
                    "stdout_identity": recorder.remember_bytes(b"").uri,
                    "stderr_identity": recorder.remember_bytes(b"").uri,
                },
                {
                    "phase": "metadata_after",
                    "argv": [*cargo_cmd, "metadata", "--format-version", "1", *common],
                    "environment_identity": env_id,
                    "exit_code": 0,
                    "stdout_identity": recorder.remember_bytes(metadata_stdout).uri,
                    "stderr_identity": recorder.remember_bytes(b"").uri,
                },
                {
                    "phase": "execute",
                    "argv": [
                        str(harness / "target/debug/litai-library-acceptance"),
                        str(export),
                        surface_doc,
                        cases_doc,
                    ],
                    "environment_identity": env_id,
                    "exit_code": 0,
                    "stdout_identity": recorder.remember_bytes(execute_stdout).uri,
                    "stderr_identity": recorder.remember_bytes(b"").uri,
                },
            ],
        }
        exec_id = recorder.remember_json(observation)
        reader = QualificationEvidenceReader(
            recorder.entries, max_bytes=16 * 1024**2, max_records=64
        )
        verify_rust_harness_execution(
            reader,
            exec_id,
            oracle=oracle,
            library_alias=self.surface.package,
            surface=self.surface,
        )

        # Tampered manifest, lockfile, tool observation, or command exit refuse.
        for label, mutate in (
            (
                "manifest-tamper",
                lambda doc: doc.__setitem__(
                    "manifest_identity",
                    recorder.remember_bytes(manifest + b"# tampered\n").uri,
                ),
            ),
            (
                "lockfile-tamper",
                lambda doc: doc.__setitem__(
                    "lockfile_identity",
                    recorder.remember_bytes(self.lock + b"# tampered\n").uri,
                ),
            ),
            (
                "tool-tamper",
                lambda doc: doc["cargo_observation"].__setitem__(
                    "version", "cargo 1.84.0"
                ),
            ),
            (
                "command-exit-tamper",
                lambda doc: doc["commands"][1].__setitem__("exit_code", 1),
            ),
            (
                "execute-result-tamper",
                lambda doc: doc["commands"][3].__setitem__(
                    "stdout_identity",
                    recorder.remember_bytes(execute_stdout.replace(b"42", b"99")).uri,
                ),
            ),
            (
                "oracle-schema-v1-mismatch",
                lambda doc: doc.__setitem__(
                    "schema", "literate-ai/local-independent-library-acceptance@1"
                ),
            ),
        ):
            with self.subTest(tamper=label):
                bad = json.loads(json.dumps(observation))
                mutate(bad)
                bad_id = recorder.remember_json(bad)
                reader = QualificationEvidenceReader(
                    recorder.entries, max_bytes=16 * 1024**2, max_records=64
                )
                with self.assertRaises(ComponentAcceptanceError):
                    verify_rust_harness_execution(
                        reader,
                        bad_id,
                        oracle=oracle,
                        library_alias=self.surface.package,
                        surface=self.surface,
                    )

        # A v1 oracle cannot enter verify_rust_harness_execution.
        v1_path = self.root / "v1-reopen.json"
        v1_path.write_text(
            json.dumps(self._base_v1_document(), sort_keys=True), encoding="utf-8"
        )
        v1_oracle = load_versioned_library_acceptance(v1_path, "qualified-fixture")
        reader = QualificationEvidenceReader(
            recorder.entries, max_bytes=16 * 1024**2, max_records=64
        )
        with self.assertRaises(ComponentAcceptanceError):
            verify_rust_harness_execution(
                reader,
                exec_id,
                oracle=v1_oracle,
                library_alias=self.surface.package,
                surface=self.surface,
            )


if __name__ == "__main__":
    unittest.main()
