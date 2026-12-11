"""Native offline Cargo patch-graph verification and v1 refusal tests (#223)."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from literate_ai.adapters.cargo_workspace_graph import verify_cargo_workspace_graph
from literate_ai.adapters.cargo_workspace_patches_v2 import (
    verify_cargo_workspace_patches_v2,
)
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.cargo_workspace import (
    CargoPackageExpectation,
    CargoTargetExpectation,
    CargoWorkspaceExpectation,
)
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.repositories import RepositoryBuildCommand
from literate_ai.contracts.retained_cargo import (
    CargoManifestChange,
    RetainedCargoWorkspacePlan,
)
from literate_ai.contracts.retained_cargo_custody import (
    RetainedCargoCustodyPolicy,
    RetainedCargoInputBudget,
    RetainedCargoOwnerBudget,
)
from literate_ai.contracts.retained_cargo_patches import (
    CargoExternalPatchConsumer,
    CargoPatchedDependencyExpectation,
    CargoRegistryPatchExpectation,
    CargoWorkspaceExpectationV2,
    CargoWorkspacePatchConsumer,
)
from literate_ai.contracts.retained_cargo_workspace_v2 import (
    RetainedCargoScratchRoot,
    RetainedCargoWorkspacePlanV2,
)

_CRATES_IO = "registry+https://github.com/rust-lang/crates.io-index"


def _id(seed: str) -> ContentIdentity:
    return ContentIdentity.parse_uri(
        "sha256:" + hashlib.sha256(seed.encode()).hexdigest()
    )


def _blob(content: bytes) -> BlobRef:
    return BlobRef(
        hashlib.sha256(content).hexdigest(), len(content), media_type="text/plain"
    )


def _write_vendored_crate(
    vendor_root: Path, name: str, version: str, cargo_toml: str, lib_rs: str
) -> None:
    crate_dir = vendor_root / f"{name}-{version}"
    (crate_dir / "src").mkdir(parents=True, exist_ok=True)
    manifest = cargo_toml.encode("utf-8")
    source = lib_rs.encode("utf-8")
    (crate_dir / "Cargo.toml").write_bytes(manifest)
    (crate_dir / "src" / "lib.rs").write_bytes(source)
    checksums = {
        "files": {
            "Cargo.toml": hashlib.sha256(manifest).hexdigest(),
            "src/lib.rs": hashlib.sha256(source).hexdigest(),
        },
        "package": hashlib.sha256(f"{name}-{version}".encode()).hexdigest(),
    }
    (crate_dir / ".cargo-checksum.json").write_text(
        json.dumps(checksums), encoding="utf-8"
    )


@unittest.skipUnless(shutil.which("cargo"), "requires native cargo toolchain")
class CargoWorkspacePatchesV2Tests(unittest.TestCase):
    def _build_offline_patched_workspace(
        self,
        root: Path,
        *,
        registry_key: str,
        registry_source: str,
        registry_name_for_config: str | None = None,
    ) -> tuple[dict, RetainedCargoWorkspacePlanV2, bytes, bytes]:
        vendor = root / "vendor"
        _write_vendored_crate(
            vendor,
            "leaf",
            "0.1.0",
            '[package]\nname = "leaf"\nversion = "0.1.0"\nedition = "2021"\n',
            "pub fn value() -> u32 { 1 }\n",
        )
        reg = registry_name_for_config
        helper_dep = (
            'leaf = { version = "0.1.0" }\n'
            if reg is None
            else f'leaf = {{ version = "0.1.0", registry = "{reg}" }}\n'
        )
        _write_vendored_crate(
            vendor,
            "mid",
            "0.1.0",
            '[package]\nname = "mid"\nversion = "0.1.0"\nedition = "2021"\n\n'
            "[dependencies]\n" + helper_dep,
            "pub fn doubled() -> u32 { leaf::value() * 2 }\n",
        )

        # Local patched replacement package inside member-packages scratch.
        patched = root / "pkgs" / "leaf"
        (patched / "src").mkdir(parents=True, exist_ok=True)
        (patched / "Cargo.toml").write_text(
            '[package]\nname = "leaf"\nversion = "0.1.0"\nedition = "2021"\n',
            encoding="utf-8",
        )
        (patched / "src" / "lib.rs").write_text(
            "pub fn value() -> u32 { 21 }\n", encoding="utf-8"
        )

        # Consumer member depends on BOTH `mid` (external) and `leaf` (local patched).
        (root / "src").mkdir(parents=True, exist_ok=True)
        (root / "src" / "lib.rs").write_text(
            "pub fn answer() -> u32 { mid::doubled() + leaf::value() }\n",
            encoding="utf-8",
        )

        if registry_name_for_config is None:
            deps_block = 'mid = "0.1.0"\nleaf = "0.1.0"\n'
            patch_header = f"[patch.{registry_key}]"
            config_toml = (
                "[build]\n"
                'target-dir = "cargo-output"\n\n'
                "[source.crates-io]\n"
                'replace-with = "vendored"\n\n'
                "[source.vendored]\n"
                'directory = "vendor"\n'
            )
        else:
            deps_block = (
                f'mid = {{ version = "0.1.0", registry = "{reg}" }}\n'
                f'leaf = {{ version = "0.1.0", registry = "{reg}" }}\n'
            )
            patch_header = f'[patch."{registry_key}"]'
            config_toml = (
                "[build]\n"
                'target-dir = "cargo-output"\n\n'
                f"[registries.{registry_name_for_config}]\n"
                f'index = "{registry_source}"\n\n'
                f"[source.{registry_name_for_config}]\n"
                f'registry = "{registry_source}"\n'
                'replace-with = "vendored"\n\n'
                "[source.vendored]\n"
                'directory = "vendor"\n'
            )

        (root / ".cargo").mkdir(parents=True, exist_ok=True)
        (root / ".cargo" / "config.toml").write_text(config_toml, encoding="utf-8")

        manifest_text = (
            "[workspace]\n"
            'members = [".", "pkgs/leaf"]\n'
            'resolver = "2"\n\n'
            "[package]\n"
            'name = "consumer"\n'
            'version = "0.1.0"\n'
            'edition = "2021"\n\n'
            "[dependencies]\n"
            + deps_block
            + "\n"
            + patch_header
            + '\nleaf = { path = "pkgs/leaf" }\n'
        )
        (root / "Cargo.toml").write_text(manifest_text, encoding="utf-8")

        # Generate exact Cargo.lock offline using real native cargo.
        env = dict(subprocess.os.environ)
        env.setdefault("RUSTUP_HOME", str(Path.home() / ".rustup"))
        env.update(
            {
                "HOME": str(root / ".home"),
                "CARGO_HOME": str(root / ".cargo-home"),
            }
        )
        (root / ".home").mkdir(exist_ok=True)
        (root / ".cargo-home").mkdir(exist_ok=True)
        lock_res = subprocess.run(
            ["cargo", "generate-lockfile", "--offline"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            lock_res.returncode,
            0,
            f"cargo generate-lockfile failed: {lock_res.stderr}",
        )
        meta_res = subprocess.run(
            ["cargo", "metadata", "--format-version", "1", "--locked", "--offline"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            meta_res.returncode, 0, f"cargo metadata failed: {meta_res.stderr}"
        )
        metadata = json.loads(meta_res.stdout)
        manifest_bytes = (root / "Cargo.toml").read_bytes()
        lock_bytes = (root / "Cargo.lock").read_bytes()

        common_graph = CargoWorkspaceExpectation(
            packages=(
                CargoPackageExpectation(
                    root=".",
                    name="consumer",
                    version="0.1.0",
                    features=(),
                    targets=(
                        CargoTargetExpectation(
                            "consumer",
                            ("lib",),
                            ("lib",),
                            "src/lib.rs",
                            "2021",
                            True,
                            True,
                        ),
                    ),
                ),
                CargoPackageExpectation(
                    root="pkgs/leaf",
                    name="leaf",
                    version="0.1.0",
                    features=(),
                    targets=(
                        CargoTargetExpectation(
                            "leaf",
                            ("lib",),
                            ("lib",),
                            "pkgs/leaf/src/lib.rs",
                            "2021",
                            True,
                            True,
                        ),
                    ),
                ),
            ),
            dependencies=(),
            members=(".", "pkgs/leaf"),
            default_members=(".",),
            root_package=".",
            output_directory="cargo-output",
        )
        patch = CargoRegistryPatchExpectation(
            registry_key=registry_key,
            patch_name="leaf",
            registry_source=registry_source,
            package_name="leaf",
            version="0.1.0",
            provider_root="pkgs/leaf",
            edges=(
                CargoPatchedDependencyExpectation(
                    CargoExternalPatchConsumer(registry_source, "mid", "0.1.0"),
                    "leaf",
                    "leaf",
                    None,
                    None,
                    (),
                    True,
                    False,
                    "^0.1.0",
                ),
                CargoPatchedDependencyExpectation(
                    CargoWorkspacePatchConsumer("."),
                    "leaf",
                    "leaf",
                    None,
                    None,
                    (),
                    True,
                    False,
                    "^0.1.0",
                ),
            ),
        )
        graph_v2 = CargoWorkspaceExpectationV2(common_graph, (patch,))
        budget = RetainedCargoInputBudget(1000, 4000, 16 * 1024**2, 128 * 1024**2)
        custody = RetainedCargoCustodyPolicy(
            (
                RetainedCargoOwnerBudget("cargo-home", budget),
                RetainedCargoOwnerBudget("workspace", budget),
            ),
            RetainedCargoInputBudget(2000, 8000, 32 * 1024**2, 256 * 1024**2),
        )
        leaf_manifest_bytes = (root / "pkgs" / "leaf" / "Cargo.toml").read_bytes()
        plan_common = RetainedCargoWorkspacePlan(
            workspace_root=".",
            graph=common_graph,
            manifests=(
                CargoManifestChange("Cargo.lock", _blob(lock_bytes), _blob(lock_bytes)),
                CargoManifestChange(
                    "Cargo.toml", _blob(manifest_bytes), _blob(manifest_bytes)
                ),
                CargoManifestChange(
                    "pkgs/leaf/Cargo.toml",
                    _blob(leaf_manifest_bytes),
                    _blob(leaf_manifest_bytes),
                ),
            ),
            cargo_identity=_id("cargo"),
            rustc_identity=_id("rustc"),
            target="x86_64-unknown-linux-gnu",
            features=(),
            all_features=False,
            no_default_features=False,
            gates=(
                RepositoryBuildCommand(
                    "cargo-check",
                    ("cargo", "check", "--offline"),
                    ".",
                    (),
                    network=False,
                ),
            ),
        )
        plan_v2 = RetainedCargoWorkspacePlanV2(
            plan_common,
            graph_v2,
            (
                RetainedCargoScratchRoot("cargo-output", "cargo-output"),
                RetainedCargoScratchRoot("pkgs", "member-packages"),
            ),
            custody,
        )
        return metadata, plan_v2, manifest_bytes, lock_bytes

    def test_real_offline_crates_io_patch_with_external_and_local_consumers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            metadata, plan, manifest_bytes, lock_bytes = (
                self._build_offline_patched_workspace(
                    root,
                    registry_key="crates-io",
                    registry_source=_CRATES_IO,
                )
            )
            verify_cargo_workspace_patches_v2(
                metadata,
                workspace_root=root,
                plan=plan,
                workspace_manifest=manifest_bytes,
                lockfile=lock_bytes,
            )

            # V1 workspace graph verification must continue to refuse patched edges.
            with self.assertRaises(ValueError):
                verify_cargo_workspace_graph(
                    metadata, workspace_root=root, expected=plan.common.graph
                )

            # Omitting the external consumer edge from the reviewed patch must refuse.
            local_only_patch = replace(
                plan.graph.registry_patches[0],
                edges=(plan.graph.registry_patches[0].edges[1],),
            )
            bad_plan = replace(
                plan,
                graph=CargoWorkspaceExpectationV2(
                    plan.common.graph, (local_only_patch,)
                ),
            )
            with self.assertRaises(ValueError):
                verify_cargo_workspace_patches_v2(
                    metadata,
                    workspace_root=root,
                    plan=bad_plan,
                    workspace_manifest=manifest_bytes,
                    lockfile=lock_bytes,
                )

            # Tampered Cargo.lock bytes must fail custody check.
            with self.assertRaises(ValueError):
                verify_cargo_workspace_patches_v2(
                    metadata,
                    workspace_root=root,
                    plan=plan,
                    workspace_manifest=manifest_bytes,
                    lockfile=lock_bytes + b"\n# drift\n",
                )

    def test_real_offline_custom_sparse_registry_patch_and_binding_refusal(self):
        sparse_url = "sparse+https://registry.example.invalid/index/"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            metadata, plan, manifest_bytes, lock_bytes = (
                self._build_offline_patched_workspace(
                    root,
                    registry_key="corp",
                    registry_source=sparse_url,
                    registry_name_for_config="corp",
                )
            )
            # Without explicit registry_sources binding, named registry refuses.
            with self.assertRaises(ValueError):
                verify_cargo_workspace_patches_v2(
                    metadata,
                    workspace_root=root,
                    plan=plan,
                    workspace_manifest=manifest_bytes,
                    lockfile=lock_bytes,
                )
            # Wrong registry URL refuses.
            with self.assertRaises(ValueError):
                verify_cargo_workspace_patches_v2(
                    metadata,
                    workspace_root=root,
                    plan=plan,
                    workspace_manifest=manifest_bytes,
                    lockfile=lock_bytes,
                    registry_sources={"corp": "sparse+https://other.invalid/index/"},
                )
            # Exact operator registry_sources binding passes.
            verify_cargo_workspace_patches_v2(
                metadata,
                workspace_root=root,
                plan=plan,
                workspace_manifest=manifest_bytes,
                lockfile=lock_bytes,
                registry_sources={"corp": sparse_url},
            )


if __name__ == "__main__":
    unittest.main()
