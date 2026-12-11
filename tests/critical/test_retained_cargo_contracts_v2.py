"""Contract codec, provenance, and v1-default isolation tests for Cargo v2."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from literate_ai.adapters.retained_cargo_current import (
    read_retained_cargo_importer_authority,
)
from literate_ai.adapters.retained_cargo_files import read_retained_cargo_files
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.cargo_workspace import (
    CargoDependencyExpectation,
    CargoPackageExpectation,
    CargoTargetExpectation,
    CargoWorkspaceExpectation,
)
from literate_ai.contracts.identity import ContentIdentity, canonical_json_bytes
from literate_ai.contracts.repositories import (
    RepositoryBuildCommand,
    RepositoryBuildOutput,
)
from literate_ai.contracts.retained_cargo import (
    CargoManifestChange,
    RetainedCargoWorkspacePlan,
)
from literate_ai.contracts.retained_cargo_admission import (
    RetainedCargoAdmissionReceipt,
)
from literate_ai.contracts.retained_cargo_admission_v2 import (
    RetainedCargoAdmissionReceiptV2,
)
from literate_ai.contracts.retained_cargo_binding_v2 import RetainedCargoBindingV2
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
from literate_ai.contracts.retained_cargo_policy import RetainedLibraryGatePolicyV2
from literate_ai.contracts.retained_cargo_test_evidence import (
    RetainedCargoTargetEvidenceV2,
    require_retained_cargo_coverage,
)
from literate_ai.contracts.retained_cargo_test_protocol import (
    RetainedCargoCustomProtocol,
    RetainedCargoExcludedProtocol,
    RetainedCargoIgnoredCase,
    RetainedCargoLibtestProtocol,
    retained_cargo_protocol_from_dict,
)
from literate_ai.contracts.retained_cargo_tests import RetainedCargoTestInventory
from literate_ai.contracts.retained_cargo_tests_v2 import (
    RetainedCargoTestInventoryV2,
    RetainedCargoTestTargetV2,
)
from literate_ai.contracts.retained_cargo_workspace_v2 import (
    RetainedCargoScratchRoot,
    RetainedCargoWorkspacePlanV2,
)
from literate_ai.contracts.retained_libraries import (
    RetainedLibraryBinding,
    RetainedLibraryGatePolicy,
)
from tests.support.fixtures_retained_cargo_scratch import scratch_review_fixture


def _id(seed: str) -> ContentIdentity:
    return ContentIdentity.parse_uri(
        "sha256:" + hashlib.sha256(seed.encode()).hexdigest()
    )


def _blob(payload: bytes, media_type: str = "application/json") -> BlobRef:
    return BlobRef(
        hashlib.sha256(payload).hexdigest(), len(payload), media_type=media_type
    )


class RetainedCargoContractsV2Tests(unittest.TestCase):
    def _sample_custody(
        self, *, maximum_total_bytes: int = 128 * 1024**2
    ) -> RetainedCargoCustodyPolicy:
        ws = RetainedCargoInputBudget(500, 2000, 16 * 1024**2, maximum_total_bytes)
        home = RetainedCargoInputBudget(1000, 4000, 16 * 1024**2, maximum_total_bytes)
        agg = RetainedCargoInputBudget(
            2000, 8000, 32 * 1024**2, maximum_total_bytes * 2
        )
        return RetainedCargoCustodyPolicy(
            (
                RetainedCargoOwnerBudget("cargo-home", home),
                RetainedCargoOwnerBudget("workspace", ws),
            ),
            agg,
        )

    def _sample_common_graph(self) -> CargoWorkspaceExpectation:
        return CargoWorkspaceExpectation(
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
                        CargoTargetExpectation(
                            "custom_it",
                            ("test",),
                            ("bin",),
                            "tests/custom_it.rs",
                            "2021",
                            True,
                            False,
                        ),
                        CargoTargetExpectation(
                            "hardware_it",
                            ("test",),
                            ("bin",),
                            "tests/hardware_it.rs",
                            "2021",
                            True,
                            False,
                        ),
                    ),
                ),
                CargoPackageExpectation(
                    root="pkgs/dep",
                    name="dep",
                    version="0.1.0",
                    features=(),
                    targets=(
                        CargoTargetExpectation(
                            "dep",
                            ("lib",),
                            ("lib",),
                            "pkgs/dep/src/lib.rs",
                            "2021",
                            True,
                            True,
                        ),
                    ),
                ),
            ),
            dependencies=(
                CargoDependencyExpectation(
                    consumer=".",
                    provider="pkgs/dep",
                    alias="dep",
                    resolved_name="dep",
                    kind=None,
                    target=None,
                    features=(),
                    uses_default_features=True,
                    optional=False,
                    version_requirement="*",
                    resolved=True,
                ),
            ),
            members=(".", "pkgs/dep"),
            default_members=(".",),
            root_package=".",
            output_directory="cargo-output",
        )

    def test_custody_budget_ceilings_and_owner_validation(self):
        policy = self._sample_custody()
        self.assertEqual(RetainedCargoCustodyPolicy.from_dict(policy.to_dict()), policy)
        # Hard ceilings: 1M files, 4M entries, 256 MiB file, 4 GiB total.
        max_budget = RetainedCargoInputBudget(
            1_000_000, 4_000_000, 256 * 1024**2, 4 * 1024**3
        )
        self.assertEqual(
            RetainedCargoInputBudget.from_dict(max_budget.to_dict()), max_budget
        )
        with self.assertRaises(ValueError):
            RetainedCargoInputBudget(1_000_001, 4_000_000, 1024, 1024)
        with self.assertRaises(ValueError):
            RetainedCargoInputBudget(100, 4_000_001, 1024, 1024)
        with self.assertRaises(ValueError):
            RetainedCargoInputBudget(100, 200, 256 * 1024**2 + 1, 4 * 1024**3)
        with self.assertRaises(ValueError):
            RetainedCargoInputBudget(100, 200, 1024, 4 * 1024**3 + 1)
        # Consistency: files <= entries, file_bytes <= total_bytes, total <= files*file
        with self.assertRaises(ValueError):
            RetainedCargoInputBudget(10, 5, 1024, 1024)
        with self.assertRaises(ValueError):
            RetainedCargoInputBudget(10, 20, 4096, 2048)
        with self.assertRaises(ValueError):
            RetainedCargoInputBudget(2, 4, 1024, 4096)
        # External variable binding must match declared external owners exactly.
        policy.require_external_variables(())
        with self.assertRaises(ValueError):
            policy.require_external_variables(("EXTRA_ROOT",))
        with self.assertRaises(ValueError):
            RetainedCargoOwnerBudget("unknown-scope", max_budget)

    def test_patch_graph_v2_roundtrip_and_refusals(self):
        common = self._sample_common_graph()
        patch = CargoRegistryPatchExpectation(
            registry_key="crates-io",
            patch_name="dep",
            registry_source="registry+https://github.com/rust-lang/crates.io-index",
            package_name="dep",
            version="0.1.0",
            provider_root="pkgs/dep",
            edges=(
                CargoPatchedDependencyExpectation(
                    CargoExternalPatchConsumer(
                        "registry+https://github.com/rust-lang/crates.io-index",
                        "helper",
                        "0.1.0",
                    ),
                    "dep",
                    "dep",
                    None,
                    None,
                    (),
                    True,
                    False,
                    "^0.1",
                ),
                CargoPatchedDependencyExpectation(
                    CargoWorkspacePatchConsumer("."),
                    "dep_alt",
                    "dep",
                    "dev",
                    None,
                    ("extra",),
                    False,
                    False,
                    "^0.1",
                ),
            ),
        )
        graph = CargoWorkspaceExpectationV2(common, (patch,))
        self.assertEqual(CargoWorkspaceExpectationV2.from_dict(graph.to_dict()), graph)
        # Credentials embedded in source URIs must be refused.
        with self.assertRaises(ValueError):
            CargoExternalPatchConsumer(
                "https://user:secret@registry.example.invalid/index", "x", "0.1.0"
            )
        # Patch colliding with an existing direct path dependency must be refused.
        with self.assertRaises(ValueError):
            CargoWorkspaceExpectationV2(
                common,
                (
                    replace(
                        patch,
                        edges=(
                            CargoPatchedDependencyExpectation(
                                CargoWorkspacePatchConsumer("."),
                                "dep",
                                "dep",
                                None,
                                None,
                                (),
                                True,
                                False,
                                "^0.1",
                            ),
                        ),
                    ),
                ),
            )
        # Patch naming a nonexistent local provider package must be refused.
        with self.assertRaises(ValueError):
            CargoWorkspaceExpectationV2(
                common, (replace(patch, provider_root="pkgs/missing"),)
            )

    def test_protocols_evidence_and_receipt_v2_roundtrip_and_honesty(self):
        common = self._sample_common_graph()
        graph = CargoWorkspaceExpectationV2(common, ())
        perm = _id("exclusion-permission")
        custom_cmd = RepositoryBuildCommand(
            "custom-test",
            ("{target_executable}", "--check"),
            ".",
            (),
            network=False,
        )
        protocols = (
            RetainedCargoTestTargetV2(
                ".",
                "consumer",
                ("lib",),
                True,
                RetainedCargoLibtestProtocol(
                    ("case_a",),
                    (RetainedCargoIgnoredCase("case_ignored", "requires gpu"),),
                ),
            ),
            RetainedCargoTestTargetV2(
                ".",
                "custom_it",
                ("test",),
                False,
                RetainedCargoCustomProtocol(
                    custom_cmd,
                    _id("custom-exe"),
                    (RepositoryBuildOutput("tests/input.txt", _id("input-bytes")),),
                    30,
                    65536,
                ),
            ),
            RetainedCargoTestTargetV2(
                ".",
                "hardware_it",
                ("test",),
                True,
                RetainedCargoExcludedProtocol("requires physical hardware", perm),
            ),
            RetainedCargoTestTargetV2(
                "pkgs/dep",
                "dep",
                ("lib",),
                True,
                RetainedCargoLibtestProtocol(("dep_case",), ()),
            ),
        )
        for target in protocols:
            self.assertEqual(
                retained_cargo_protocol_from_dict(target.protocol.to_dict()),
                target.protocol,
            )
        inventory = RetainedCargoTestInventoryV2(
            "importer-proj", _id("plan"), _id("policy"), protocols
        )
        self.assertEqual(
            RetainedCargoTestInventoryV2.from_dict(inventory.to_dict()), inventory
        )
        inventory.require_graph(graph)

        # Custom harness cannot claim named libtest outcomes;
        # excluded targets cannot claim commands.
        with self.assertRaises(ValueError):
            RetainedCargoTargetEvidenceV2(
                ".",
                "custom_it",
                ("test",),
                "custom-harness",
                ("fake_case",),
                (),
                (_id("obs-custom"),),
                None,
            )
        with self.assertRaises(ValueError):
            RetainedCargoTargetEvidenceV2(
                ".",
                "hardware_it",
                ("test",),
                "excluded",
                (),
                (),
                (_id("obs-bad"),),
                perm,
            )

        obs_ids = (
            _id("obs-1"),
            _id("obs-2"),
            _id("obs-3"),
            _id("obs-4"),
            _id("obs-5"),
        )
        outcomes = (
            RetainedCargoTargetEvidenceV2(
                ".",
                "consumer",
                ("lib",),
                "libtest",
                ("case_a",),
                (RetainedCargoIgnoredCase("case_ignored", "requires gpu"),),
                (obs_ids[0], obs_ids[1]),
                None,
            ),
            RetainedCargoTargetEvidenceV2(
                ".",
                "custom_it",
                ("test",),
                "custom-harness",
                (),
                (),
                (obs_ids[2],),
                None,
            ),
            RetainedCargoTargetEvidenceV2(
                ".",
                "hardware_it",
                ("test",),
                "excluded",
                (),
                (),
                (),
                perm,
            ),
            RetainedCargoTargetEvidenceV2(
                "pkgs/dep",
                "dep",
                ("lib",),
                "libtest",
                ("dep_case",),
                (),
                (obs_ids[3], obs_ids[4]),
                None,
            ),
        )
        require_retained_cargo_coverage(outcomes, inventory)

        custody_a = self._sample_custody(maximum_total_bytes=64 * 1024**2)
        custody_b = self._sample_custody(maximum_total_bytes=128 * 1024**2)
        common_receipt = RetainedCargoAdmissionReceipt(
            binding_identity=_id("binding"),
            workspace_plan_identity=_id("plan"),
            gate_policy_identity=_id("policy"),
            test_inventory_identity=inventory.identity,
            source_retirement_identity=_id("retirement"),
            consumer_inputs_identity=_id("inputs"),
            qualification_identity=_id("qualification"),
            command_observation_identities=obs_ids,
        )
        receipt_a = RetainedCargoAdmissionReceiptV2(
            common_receipt, custody_a.identity, outcomes
        )
        receipt_b = RetainedCargoAdmissionReceiptV2(
            common_receipt, custody_b.identity, outcomes
        )
        self.assertEqual(
            RetainedCargoAdmissionReceiptV2.from_dict(receipt_a.to_dict()), receipt_a
        )
        self.assertEqual(
            receipt_a.coverage_counts,
            {
                "passed_cases": 2,
                "reviewed_ignored_cases": 1,
                "custom_commands": 1,
                "excluded_targets": 1,
            },
        )
        # Changing the custody budget must change custody and receipt identities.
        self.assertNotEqual(custody_a.identity, custody_b.identity)
        self.assertNotEqual(receipt_a.identity, receipt_b.identity)

        # All-excluded or zero-positive-coverage receipts must be refused.
        with self.assertRaises(ValueError):
            RetainedCargoAdmissionReceiptV2(
                common_receipt,
                custody_a.identity,
                (outcomes[2],),
            )

    def test_v2_documents_are_refused_by_v1_codecs_and_readers(self):
        with tempfile.TemporaryDirectory() as directory:
            with scratch_review_fixture(Path(directory).resolve()) as reviewed:
                # V1 codecs refuse every v2 schema directly.
                with self.assertRaises(ValueError):
                    RetainedLibraryBinding.from_dict(reviewed.binding.to_dict())
                with self.assertRaises(ValueError):
                    RetainedCargoWorkspacePlan.from_dict(reviewed.plan.to_dict())
                with self.assertRaises(ValueError):
                    RetainedLibraryGatePolicy.from_dict(reviewed.policy.to_dict())
                with self.assertRaises(ValueError):
                    RetainedCargoTestInventory.from_dict(reviewed.inventory.to_dict())

                # V2 codecs refuse v1 schemas directly.
                with self.assertRaises(ValueError):
                    RetainedCargoBindingV2.from_dict(reviewed.binding.common.to_dict())
                with self.assertRaises(ValueError):
                    RetainedCargoWorkspacePlanV2.from_dict(
                        reviewed.plan.common.to_dict()
                    )
                with self.assertRaises(ValueError):
                    RetainedLibraryGatePolicyV2.from_dict(
                        reviewed.policy.common.to_dict()
                    )

                # V1 filesystem readers refuse v2 binding and policy documents.
                binding_bytes = canonical_json_bytes(reviewed.binding.to_dict())
                policy_bytes = canonical_json_bytes(reviewed.policy.to_dict())
                with self.assertRaises(ValueError):
                    read_retained_cargo_files(
                        reviewed.project.root,
                        binding_path="review/binding.json",
                        reviewed_binding=_blob(binding_bytes),
                        plan_path="review/plan.json",
                        manifest_state="after",
                    )
                with self.assertRaises(ValueError):
                    read_retained_cargo_importer_authority(
                        reviewed.project.root,
                        reviewed_binding_identity=reviewed.binding.identity,
                        configured_store_id="reviewed-store",
                        gate_plan_path="review/policy.json",
                        reviewed_gate_plan=_blob(policy_bytes),
                    )

    def test_scratch_roots_reject_metadata_overlap_and_wrong_output_path(self):
        common = self._sample_common_graph()
        graph = CargoWorkspaceExpectationV2(common, ())
        custody = self._sample_custody()
        manifest_blob = _blob(b"[workspace]\n", "text/plain")
        plan_common = RetainedCargoWorkspacePlan(
            workspace_root=".",
            graph=common,
            manifests=(
                CargoManifestChange("Cargo.lock", manifest_blob, manifest_blob),
                CargoManifestChange("Cargo.toml", manifest_blob, manifest_blob),
                CargoManifestChange(
                    "pkgs/dep/Cargo.toml", manifest_blob, manifest_blob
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
                    "cargo-test", ("cargo", "test", "--offline"), ".", (), network=False
                ),
            ),
        )
        valid = RetainedCargoWorkspacePlanV2(
            plan_common,
            graph,
            (
                RetainedCargoScratchRoot("cargo-output", "cargo-output"),
                RetainedCargoScratchRoot("pkgs", "member-packages"),
            ),
            custody,
        )
        self.assertEqual(RetainedCargoWorkspacePlanV2.from_dict(valid.to_dict()), valid)
        with self.assertRaises(ValueError):
            RetainedCargoScratchRoot(".git/scratch", "cargo-output")
        with self.assertRaises(ValueError):
            RetainedCargoScratchRoot(".literate/scratch", "member-packages")
        with self.assertRaises(ValueError):
            RetainedCargoWorkspacePlanV2(
                plan_common,
                graph,
                (
                    RetainedCargoScratchRoot("wrong-output", "cargo-output"),
                    RetainedCargoScratchRoot("pkgs", "member-packages"),
                ),
                custody,
            )


if __name__ == "__main__":
    unittest.main()
