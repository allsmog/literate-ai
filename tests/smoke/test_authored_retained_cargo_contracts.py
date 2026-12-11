"""Contract, schema, and origin-separation tests for authored retained-Cargo values."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from literate_ai.contracts._validation import ContractValidationError
from literate_ai.contracts.authored_qualification_reference import (
    AuthoredQualificationReference,
)
from literate_ai.contracts.authored_retained_cargo import (
    AuthoredRetainedCargoAdmissionReceipt,
    AuthoredRetainedCargoBinding,
)
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from literate_ai.contracts.qualification_origins import (
    AuthoredQualificationOrigin,
    SourceDerivedQualificationOrigin,
)
from literate_ai.contracts.retained_cargo_binding_v2 import RetainedCargoBindingV2
from literate_ai.contracts.retained_cargo_test_evidence import (
    RetainedCargoTargetEvidenceV2,
)
from tests.smoke.test_schema_catalog import SchemaCatalog
from tests.support.fixtures_retained_cargo_scratch import scratch_review_fixture

REPO_ROOT = Path(__file__).resolve().parents[2]
V2_SCHEMA_ROOT = REPO_ROOT / "schemas" / "v2"


def _cid(label: str) -> ContentIdentity:
    return canonical_identity({"authored-retained-cargo-test": label})


def _blob(payload: bytes, media_type: str = "application/json") -> BlobRef:
    return BlobRef(
        hashlib.sha256(payload).hexdigest(), len(payload), media_type=media_type
    )


def _sample_authored_reference() -> AuthoredQualificationReference:
    origin = AuthoredQualificationOrigin(
        project_configuration_identity=_cid("proj-cfg"),
        locked_generation_authority_identity=_cid("locked-gen"),
        component_lock_identity=_cid("lock"),
        authored_input_closure_identity=_cid("closure"),
    )
    return AuthoredQualificationReference(
        origin=origin,
        plan_identity=_cid("plan"),
        qualification_identity=_cid("qualification"),
        products_identity=_cid("products"),
        intent_identity=_cid("intent"),
        stage_identity=_cid("stage"),
        archive=_blob(b"archive-bytes", "application/zip"),
        attempt="a" * 32,
    )


class AuthoredRetainedCargoContractTests(unittest.TestCase):
    def test_binding_receipt_schemas_and_origin_separation(self) -> None:
        catalog = SchemaCatalog(V2_SCHEMA_ROOT)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            with scratch_review_fixture(base) as fx:
                reference = _sample_authored_reference()
                exports = fx.binding.common.exports
                destinations = fx.binding.common.destinations
                binding = AuthoredRetainedCargoBinding(
                    importer_project_id=fx.binding.common.importer_project_id,
                    source_store_id="diamond-store",
                    provider_reference=reference,
                    selected_run_identity=_cid("run-0"),
                    exports=exports,
                    workspace_plan=fx.binding.common.workspace_plan,
                    gate_policy=fx.binding.gate_policy,
                    test_inventory=fx.binding.test_inventory,
                    destinations=destinations,
                )
                encoded = binding.to_dict()
                self.assertEqual(encoded["schema"], AuthoredRetainedCargoBinding.SCHEMA)
                self.assertEqual(
                    AuthoredRetainedCargoBinding.from_dict(encoded), binding
                )
                self.assertEqual(
                    AuthoredRetainedCargoBinding.from_dict(encoded).identity,
                    binding.identity,
                )
                binding.require_declarations(fx.plan, fx.policy, fx.inventory)
                self.assertIn(
                    "authored-retained-cargo-binding.schema.json", catalog.documents
                )

                # Source-derived v2 binding decoder MUST refuse authored binding.
                with self.assertRaises(ContractValidationError):
                    RetainedCargoBindingV2.from_dict(encoded)

                # Authored binding decoder MUST refuse source-derived origin.
                tampered_origin = json.loads(json.dumps(encoded))
                tampered_origin["provider_reference"]["origin"] = (
                    SourceDerivedQualificationOrigin(
                        authority_projection_identity=_cid("auth-proj"),
                        source_snapshot_identity=_cid("src-snap"),
                        generation_input_audit_identity=_cid("gen-audit"),
                        promotion_tree_identity=_cid("promo-tree"),
                        promotion_audit_identity=_cid("promo-audit"),
                    ).to_dict()
                )
                with self.assertRaises(ContractValidationError):
                    AuthoredRetainedCargoBinding.from_dict(tampered_origin)

                # Authored binding decoder MUST refuse source-promotion fields.
                with_source_field = json.loads(json.dumps(encoded))
                with_source_field["promotion_reference"] = _cid("promo").to_dict()
                with self.assertRaises(ContractValidationError):
                    AuthoredRetainedCargoBinding.from_dict(with_source_field)

                # Receipt round-trip, declaration check, and schema presence.
                cmd_obs = tuple(
                    _cid(f"obs-{index}-{phase}")
                    for index in range(len(fx.inventory.targets))
                    for phase in ("list", "run")
                )
                evidence = tuple(
                    RetainedCargoTargetEvidenceV2(
                        package_root=target.package_root,
                        target_name=target.target_name,
                        target_kinds=target.target_kinds,
                        kind="libtest",
                        passed_cases=target.protocol.must_run,
                        ignored_cases=target.protocol.ignored,
                        command_observation_identities=(
                            cmd_obs[2 * index],
                            cmd_obs[2 * index + 1],
                        ),
                        permission_identity=None,
                    )
                    for index, target in enumerate(fx.inventory.targets)
                )
                receipt = AuthoredRetainedCargoAdmissionReceipt(
                    binding_identity=binding.identity,
                    provider_reference_identity=reference.identity,
                    provider_origin_identity=reference.origin.identity,
                    qualification_identity=reference.qualification_identity,
                    products_identity=reference.products_identity,
                    selected_run_identity=_cid("run-0"),
                    workspace_plan_identity=fx.plan.identity,
                    gate_policy_identity=fx.policy.identity,
                    test_inventory_identity=fx.inventory.identity,
                    source_retirement_identity=_cid("retire"),
                    consumer_inputs_identity=_cid("consumer-inputs"),
                    input_custody_policy_identity=fx.policy.input_custody.identity,
                    command_observation_identities=cmd_obs,
                    target_outcomes=evidence,
                )
                receipt_encoded = receipt.to_dict()
                self.assertEqual(
                    receipt_encoded["schema"],
                    AuthoredRetainedCargoAdmissionReceipt.SCHEMA,
                )
                self.assertEqual(
                    AuthoredRetainedCargoAdmissionReceipt.from_dict(receipt_encoded),
                    receipt,
                )
                self.assertEqual(
                    receipt.coverage_counts["passed_cases"],
                    sum(len(t.protocol.must_run) for t in fx.inventory.targets),
                )
                self.assertEqual(receipt.coverage_counts["reviewed_ignored_cases"], 0)
                receipt.require_declarations(binding, fx.plan, fx.policy, fx.inventory)
                self.assertIn(
                    "authored-retained-cargo-admission-receipt.schema.json",
                    catalog.documents,
                )


if __name__ == "__main__":
    unittest.main()
