from __future__ import annotations

import json
import unittest

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from literate_ai.contracts import (
    PROJECT_TEST_RECEIPT_FULL_MATRIX_PATTERNS,
    PROJECT_TEST_RUNNER_EVIDENCE_KIND,
    ContentIdentity,
    ContractValidationError,
    ProjectTestEvidence,
    ProjectTestReceipt,
    ProjectTestReceiptPolicy,
    ProjectTestReceiptScope,
    ProjectTestSummary,
    VersionedContentRef,
)
from literate_ai.schema_catalog import (
    schema_catalog_root,
    schema_path,
    verify_schema_catalog,
)
from literate_ai.test_receipts import _policy_mismatch
from tests.conformance.support.sample_runner_cli import _resolve_executed_receipt_scope
from tests.conformance.support.sample_runner_diagnostics import SampleFailure


def _identity(ch: str) -> ContentIdentity:
    return ContentIdentity.parse_uri(f"sha256:{ch * 64}")


def _policy(
    *, receipt_scope: ProjectTestReceiptScope | None = None
) -> ProjectTestReceiptPolicy:
    return ProjectTestReceiptPolicy(
        suite_id="framework-conformance",
        suite_version="1.5.0",
        runner_identity=_identity("1"),
        required_evidence_kinds=("test-report", PROJECT_TEST_RUNNER_EVIDENCE_KIND),
        minimum_test_count=1,
        receipt_scope=receipt_scope,
    )


def _receipt(
    *, receipt_scope: ProjectTestReceiptScope | None = None
) -> ProjectTestReceipt:
    return ProjectTestReceipt(
        project_id="scoped-demo",
        project_revision_identity=_identity("2"),
        subject_identity=_identity("3"),
        suite=VersionedContentRef(
            "test-suite",
            "framework-conformance",
            "1.5.0",
            _identity("4"),
        ),
        outcome="passed",
        summary=ProjectTestSummary(total=4, passed=4, failed=0, skipped=0),
        result_identity=_identity("5"),
        evidence=(
            ProjectTestEvidence("test-report", _identity("6")),
            ProjectTestEvidence(PROJECT_TEST_RUNNER_EVIDENCE_KIND, _identity("1")),
        ),
        receipt_scope=receipt_scope,
    )


def _v2_registry() -> Registry:
    resources = []
    for version in ("v1", "v2"):
        for path in sorted(schema_catalog_root(version).glob("*.json")):
            document = json.loads(path.read_text())
            if isinstance(document, dict) and "$id" in document:
                resources.append((document["$id"], Resource.from_contents(document)))
    return Registry().with_resources(resources)


class ScopedTestReceiptPolicyTests(unittest.TestCase):
    def test_scope_validation_rejects_malformed_and_weakened_tier3_scopes(self) -> None:
        with self.assertRaises(ContractValidationError):
            ProjectTestReceiptScope(tier="tier-99")
        with self.assertRaises(ContractValidationError):
            ProjectTestReceiptScope(tier="tier-3", sample_patterns=("python-*",))
        with self.assertRaises(ContractValidationError):
            ProjectTestReceiptScope(tier="tier-2", sample_patterns=())
        with self.assertRaises(ContractValidationError):
            ProjectTestReceiptScope(tier="tier-2", sample_patterns=("*", "cpp-*"))
        with self.assertRaises(ContractValidationError):
            ProjectTestReceiptScope(tier="tier-2", sample_patterns=("z-*", "a-*"))
        with self.assertRaises(ContractValidationError):
            ProjectTestReceiptScope(tier="tier-2", sample_patterns=("a-*", "a-*"))
        with self.assertRaises(ContractValidationError):
            ProjectTestReceiptScope(
                tier="tier-1",
                sample_patterns=("python-*",),
                flavor_selectors=("lang-rust", "lang-cpp"),
            )
        with self.assertRaises(ContractValidationError):
            ProjectTestReceiptScope(
                tier="tier-1",
                sample_patterns=("python-*",),
                shards=("slow-integration", "fast-core"),
            )

    def test_scope_satisfaction_fails_closed_against_release_and_missing_coverage(
        self,
    ) -> None:
        tier3 = ProjectTestReceiptScope(
            tier="tier-3",
            sample_patterns=PROJECT_TEST_RECEIPT_FULL_MATRIX_PATTERNS,
        )
        tier2_cpp = ProjectTestReceiptScope(
            tier="tier-2",
            sample_patterns=("cpp-*",),
            flavor_selectors=("lang-cpp",),
            shards=("cpp-native-ubuntu", "cpp-native-windows"),
        )
        tier1_core = ProjectTestReceiptScope(
            tier="tier-1",
            sample_patterns=("python-*",),
            shards=("fast-core",),
        )

        # Tier 1 / Tier 2 scoped receipts NEVER satisfy Tier 3 full-matrix policy.
        self.assertFalse(tier1_core.satisfies(tier3))
        self.assertFalse(tier2_cpp.satisfies(tier3))
        self.assertTrue(tier3.satisfies(tier3))

        # Tier 1 cannot satisfy Tier 2.
        self.assertFalse(tier1_core.satisfies(tier2_cpp))

        # Exact scoped Tier 2 satisfies its own policy, while missing shard or
        # narrower flavor/pattern fails closed.
        self.assertTrue(tier2_cpp.satisfies(tier2_cpp))
        self.assertFalse(
            ProjectTestReceiptScope(
                tier="tier-2",
                sample_patterns=("cpp-*",),
                flavor_selectors=("lang-cpp",),
                shards=("cpp-native-ubuntu",),
            ).satisfies(tier2_cpp)
        )
        self.assertFalse(
            ProjectTestReceiptScope(
                tier="tier-2",
                sample_patterns=("elixir-*",),
                flavor_selectors=("lang-cpp",),
                shards=("cpp-native-ubuntu", "cpp-native-windows"),
            ).satisfies(tier2_cpp)
        )
        # Unscoped flavor requirement cannot be satisfied by narrowed flavor receipt.
        tier2_all_flavors = ProjectTestReceiptScope(
            tier="tier-2", sample_patterns=("cpp-*",)
        )
        self.assertFalse(tier2_cpp.satisfies(tier2_all_flavors))

        # Tier 3 wildcard satisfies scoped Tier 2 when required shards are satisfied.
        tier3_with_shards = ProjectTestReceiptScope(
            tier="tier-3",
            sample_patterns=("*",),
            shards=("cpp-native-ubuntu", "cpp-native-windows"),
        )
        self.assertTrue(tier3_with_shards.satisfies(tier2_cpp))

    def test_wire_roundtrip_preserves_legacy_shape_and_validates_against_schema(
        self,
    ) -> None:
        verify_schema_catalog("v2")
        testing_schema = json.loads(
            schema_path("testing.schema.json", catalog_version="v2").read_text()
        )
        registry = _v2_registry()
        testing_id = testing_schema["$id"]
        receipt_validator = Draft202012Validator(
            {"$ref": f"{testing_id}#/$defs/receipt"}, registry=registry
        )
        policy_validator = Draft202012Validator(
            {"$ref": f"{testing_id}#/$defs/receiptPolicy"}, registry=registry
        )

        # Legacy policy and receipt omit receipt_scope when None.
        legacy_policy = _policy()
        self.assertNotIn("receipt_scope", legacy_policy.to_dict())
        self.assertEqual(legacy_policy.effective_receipt_scope.tier, "tier-3")
        self.assertEqual(legacy_policy.effective_receipt_scope.sample_patterns, ("*",))
        policy_validator.validate(legacy_policy.to_dict())

        legacy_receipt = _receipt()
        self.assertNotIn("receipt_scope", legacy_receipt.to_dict())
        receipt_validator.validate(legacy_receipt.to_dict())

        # Scoped policy and receipt round-trip and pass JSON schema validation.
        scope = ProjectTestReceiptScope(
            tier="tier-2",
            sample_patterns=("cpp-*", "rust-*"),
            flavor_selectors=("lang-cpp", "lang-rust"),
            shards=("cpp-native", "fast-core", "rust-native"),
        )
        scoped_policy = _policy(receipt_scope=scope)
        reloaded_policy = ProjectTestReceiptPolicy.from_dict(scoped_policy.to_dict())
        self.assertEqual(reloaded_policy, scoped_policy)
        policy_validator.validate(scoped_policy.to_dict())

        scoped_receipt = _receipt(receipt_scope=scope)
        reloaded_receipt = ProjectTestReceipt.from_dict(scoped_receipt.to_dict())
        self.assertEqual(reloaded_receipt, scoped_receipt)
        receipt_validator.validate(scoped_receipt.to_dict())

        # Invalid tier fails schema validation.
        bad_receipt = scoped_receipt.to_dict()
        bad_receipt["receipt_scope"]["tier"] = "tier-invalid"
        self.assertTrue(list(receipt_validator.iter_errors(bad_receipt)))

    def test_policy_mismatch_enforces_scope_fail_closed(self) -> None:
        tier1_scope = ProjectTestReceiptScope(
            tier="tier-1",
            sample_patterns=("python-*",),
            shards=("fast-core",),
        )
        tier2_scope = ProjectTestReceiptScope(
            tier="tier-2",
            sample_patterns=("cpp-*",),
            flavor_selectors=("lang-cpp",),
            shards=("cpp-native-ubuntu", "cpp-native-windows"),
        )

        # Default (Tier 3) policy refuses Tier 1 and Tier 2 scoped receipts.
        default_policy = _policy()
        self.assertIsNotNone(
            _policy_mismatch(default_policy, _receipt(receipt_scope=tier1_scope))
        )
        self.assertIsNotNone(
            _policy_mismatch(default_policy, _receipt(receipt_scope=tier2_scope))
        )
        self.assertIsNone(_policy_mismatch(default_policy, _receipt()))

        # Explicit scoped policy accepts exact matching receipt and rejects mismatch.
        scoped_policy = _policy(receipt_scope=tier1_scope)
        self.assertIsNone(
            _policy_mismatch(scoped_policy, _receipt(receipt_scope=tier1_scope))
        )
        self.assertIsNotNone(
            _policy_mismatch(scoped_policy, _receipt(receipt_scope=tier2_scope))
        )

    def test_conformance_runner_receipt_scope_resolution_enforces_policy(self) -> None:
        default_tier3_scope = ProjectTestReceiptScope()
        tier1_scope = ProjectTestReceiptScope(
            tier="tier-1",
            sample_patterns=("python-*",),
            shards=("fast-core",),
        )

        # Default/Tier 3 policy rejects non-wildcard sample pattern or flavor narrowing.
        with self.assertRaises(SampleFailure):
            _resolve_executed_receipt_scope(
                sample_patterns=("python-*",),
                flavor_selectors=(),
                receipt_tier=None,
                receipt_shards=(),
                policy_scope=default_tier3_scope,
            )
        with self.assertRaises(SampleFailure):
            _resolve_executed_receipt_scope(
                sample_patterns=("*",),
                flavor_selectors=("lang-cpp",),
                receipt_tier="tier-2",
                receipt_shards=(),
                policy_scope=default_tier3_scope,
            )

        # Default/Tier 3 full-matrix run returns None (legacy wire-compatible receipt).
        self.assertIsNone(
            _resolve_executed_receipt_scope(
                sample_patterns=("*",),
                flavor_selectors=(),
                receipt_tier=None,
                receipt_shards=(),
                policy_scope=default_tier3_scope,
            )
        )

        # Explicit scoped policy accepts matching scoped runs and records exact scope.
        resolved = _resolve_executed_receipt_scope(
            sample_patterns=("python-*",),
            flavor_selectors=(),
            receipt_tier="tier-1",
            receipt_shards=("fast-core",),
            policy_scope=tier1_scope,
        )
        self.assertEqual(resolved, tier1_scope)

        # Explicit scoped policy rejects mismatched pattern or missing required shard.
        with self.assertRaises(SampleFailure):
            _resolve_executed_receipt_scope(
                sample_patterns=("cpp-*",),
                flavor_selectors=(),
                receipt_tier="tier-1",
                receipt_shards=("fast-core",),
                policy_scope=tier1_scope,
            )
        with self.assertRaises(SampleFailure):
            _resolve_executed_receipt_scope(
                sample_patterns=("python-*",),
                flavor_selectors=(),
                receipt_tier="tier-1",
                receipt_shards=(),
                policy_scope=tier1_scope,
            )


if __name__ == "__main__":
    unittest.main()
