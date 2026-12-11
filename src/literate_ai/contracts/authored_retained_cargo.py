"""Versioned authored retained-Cargo binding and admission receipt contracts.

Authored retained-Cargo bindings point to an explicit authored qualification
reference (`AuthoredQualificationReference`) rather than a source-derived
promotion chain. Parsing a binding or receipt performs no I/O and grants no
provider trust, materialization, execution, exclusion, or admission authority.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, ClassVar

from ._validation import contract_fields, fail, fields, list_value, string_value
from .authored_qualification_reference import AuthoredQualificationReference
from .blobs import BlobRef
from .identity import ContentIdentity, canonical_identity
from .paths import canonical_relative_posix_paths
from .retained_cargo_policy import RetainedLibraryGatePolicyV2
from .retained_cargo_test_evidence import (
    RetainedCargoTargetEvidenceV2,
    require_retained_cargo_coverage,
)
from .retained_cargo_tests_v2 import RetainedCargoTestInventoryV2
from .retained_cargo_workspace_v2 import RetainedCargoWorkspacePlanV2
from .retained_libraries import RetainedLibraryExportSet


@dataclass(frozen=True, slots=True)
class AuthoredRetainedCargoBinding:
    """Reviewed importer intent for an authored qualified Cargo library graph.

    Receivers must reopen current authored provider authority, all-node private
    oracles, and every clean run in the closed qualification archive before
    materializing or admitting the selected run's exports.
    """

    importer_project_id: str
    source_store_id: str
    provider_reference: AuthoredQualificationReference
    selected_run_identity: ContentIdentity
    exports: RetainedLibraryExportSet
    workspace_plan: BlobRef
    gate_policy: BlobRef
    test_inventory: BlobRef
    destinations: tuple[tuple[ContentIdentity, str], ...]

    SCHEMA: ClassVar[str] = "literate-ai/authored-retained-cargo-binding@1"
    MAX_DESTINATIONS: ClassVar[int] = 4096
    _FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            "importer_project_id",
            "source_store_id",
            "provider_reference",
            "selected_run_identity",
            "exports",
            "workspace_plan",
            "gate_policy",
            "test_inventory",
            "destinations",
        }
    )

    def __post_init__(self) -> None:
        label = self.__class__.__name__
        string_value(
            self.importer_project_id,
            f"{label}.importer_project_id",
            max_length=256,
        )
        if any(ord(char) < 32 for char in self.importer_project_id):
            fail(
                f"{label}.importer_project_id",
                "requires a printable project identifier",
            )
        if (
            not isinstance(self.source_store_id, str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", self.source_store_id)
            is None
        ):
            fail(
                f"{label}.source_store_id",
                "requires a configured store name, not a URL or path",
            )
        if type(self.provider_reference) is not AuthoredQualificationReference:
            fail(
                f"{label}.provider_reference",
                "requires a typed authored qualification reference",
            )
        if not isinstance(self.selected_run_identity, ContentIdentity):
            fail(f"{label}.selected_run_identity", "requires a content identity")
        if type(self.exports) is not RetainedLibraryExportSet:
            fail(f"{label}.exports", "requires a typed closed export set")
        for value in (self.workspace_plan, self.gate_policy, self.test_inventory):
            if (
                type(value) is not BlobRef
                or value.media_type != "application/json"
                or not 0 < value.size <= 256 * 1024 * 1024
            ):
                fail(label, "requires finite nonempty reviewed JSON blobs")
        if (
            not isinstance(self.destinations, tuple)
            or not 1 <= len(self.destinations) <= self.MAX_DESTINATIONS
            or any(
                not isinstance(row, tuple)
                or len(row) != 2
                or not isinstance(row[0], ContentIdentity)
                or not isinstance(row[1], str)
                or len(row[1]) > 128
                for row in self.destinations
            )
        ):
            fail(f"{label}.destinations", "requires bounded typed export/path pairs")
        identities = tuple(identity.uri for identity, _ in self.destinations)
        expected = {
            export.identity.uri
            for manifest in self.exports.graph.manifests
            for export in manifest.exports
        }
        if identities != tuple(sorted(expected)):
            fail(
                f"{label}.destinations",
                "must name every graph export exactly once in identity order",
            )
        try:
            canonical_relative_posix_paths(
                (path for _, path in self.destinations), label="destinations"
            )
        except (ValueError, TypeError):
            fail(
                f"{label}.destinations",
                "requires portable nonoverlapping project-relative paths",
            )

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.to_dict())

    def require_declarations(
        self,
        plan: RetainedCargoWorkspacePlanV2,
        policy: RetainedLibraryGatePolicyV2,
        inventory: RetainedCargoTestInventoryV2,
    ) -> None:
        if (
            type(plan) is not RetainedCargoWorkspacePlanV2
            or type(policy) is not RetainedLibraryGatePolicyV2
            or type(inventory) is not RetainedCargoTestInventoryV2
        ):
            fail(
                self.__class__.__name__,
                "requires matching v2 plan, policy and inventory",
            )
        plan.require_gate_policy(policy)
        inventory.require_graph(plan.graph)
        if (
            policy.common.importer_project_id != self.importer_project_id
            or inventory.importer_project_id != self.importer_project_id
            or inventory.workspace_plan_identity != plan.identity
            or inventory.gate_policy_identity != policy.identity
        ):
            fail(self.__class__.__name__, "reviewed declaration identities differ")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "importer_project_id": self.importer_project_id,
            "source_store_id": self.source_store_id,
            "provider_reference": self.provider_reference.to_dict(),
            "selected_run_identity": self.selected_run_identity.to_dict(),
            "exports": self.exports.to_dict(),
            "workspace_plan": self.workspace_plan.to_dict(),
            "gate_policy": self.gate_policy.to_dict(),
            "test_inventory": self.test_inventory.to_dict(),
            "destinations": [
                {"export_identity": identity.to_dict(), "path": path}
                for identity, path in self.destinations
            ],
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "AuthoredRetainedCargoBinding"
    ) -> AuthoredRetainedCargoBinding:
        data = contract_fields(
            value, path=path, schema_uri=cls.SCHEMA, required=cls._FIELDS
        )
        rows = list_value(data["destinations"], f"{path}.destinations")
        if not 1 <= len(rows) <= cls.MAX_DESTINATIONS:
            fail(f"{path}.destinations", "requires a bounded nonempty destination list")
        destinations = []
        for index, row in enumerate(rows):
            prefix = f"{path}.destinations[{index}]"
            item = fields(
                row, path=prefix, required=frozenset({"export_identity", "path"})
            )
            destinations.append(
                (
                    ContentIdentity.from_dict(
                        item["export_identity"], path=f"{prefix}.export_identity"
                    ),
                    item["path"],
                )
            )
        return cls(
            data["importer_project_id"],
            data["source_store_id"],
            AuthoredQualificationReference.from_dict(data["provider_reference"]),
            ContentIdentity.from_dict(
                data["selected_run_identity"], path=f"{path}.selected_run_identity"
            ),
            RetainedLibraryExportSet.from_dict(data["exports"], path=f"{path}.exports"),
            BlobRef.from_dict(data["workspace_plan"]),
            BlobRef.from_dict(data["gate_policy"]),
            BlobRef.from_dict(data["test_inventory"]),
            tuple(destinations),
        )


@dataclass(frozen=True, slots=True)
class AuthoredRetainedCargoAdmissionReceipt:
    """Truthful admission receipt for an authored retained Cargo consumer."""

    binding_identity: ContentIdentity
    provider_reference_identity: ContentIdentity
    provider_origin_identity: ContentIdentity
    qualification_identity: ContentIdentity
    products_identity: ContentIdentity
    selected_run_identity: ContentIdentity
    workspace_plan_identity: ContentIdentity
    gate_policy_identity: ContentIdentity
    test_inventory_identity: ContentIdentity
    source_retirement_identity: ContentIdentity
    consumer_inputs_identity: ContentIdentity
    input_custody_policy_identity: ContentIdentity
    command_observation_identities: tuple[ContentIdentity, ...]
    target_outcomes: tuple[RetainedCargoTargetEvidenceV2, ...]

    SCHEMA: ClassVar[str] = "literate-ai/authored-retained-cargo-admission-receipt@1"
    _IDENTITY_FIELDS: ClassVar[tuple[str, ...]] = (
        "binding_identity",
        "provider_reference_identity",
        "provider_origin_identity",
        "qualification_identity",
        "products_identity",
        "selected_run_identity",
        "workspace_plan_identity",
        "gate_policy_identity",
        "test_inventory_identity",
        "source_retirement_identity",
        "consumer_inputs_identity",
        "input_custody_policy_identity",
    )

    def __post_init__(self) -> None:
        label = self.__class__.__name__
        for name in self._IDENTITY_FIELDS:
            if not isinstance(getattr(self, name), ContentIdentity):
                fail(f"{label}.{name}", "requires a content identity")
        if (
            not isinstance(self.command_observation_identities, tuple)
            or not 1 <= len(self.command_observation_identities) <= 100000
            or any(
                not isinstance(item, ContentIdentity)
                for item in self.command_observation_identities
            )
        ):
            fail(
                f"{label}.command_observation_identities",
                "requires bounded command observations",
            )
        if (
            not isinstance(self.target_outcomes, tuple)
            or not 1 <= len(self.target_outcomes) <= 4096
            or any(
                type(item) is not RetainedCargoTargetEvidenceV2
                for item in self.target_outcomes
            )
        ):
            fail(f"{label}.target_outcomes", "requires bounded typed target outcomes")
        keys = tuple(item.key for item in self.target_outcomes)
        if keys != tuple(sorted(set(keys))):
            fail(
                f"{label}.target_outcomes", "requires unique targets in canonical order"
            )
        count = sum(
            len(item.passed_cases) + len(item.ignored_cases)
            for item in self.target_outcomes
        )
        if count > 100000:
            fail(label, "aggregate case allowance exceeded")
        if not any(
            item.passed_cases or item.kind == "custom-harness"
            for item in self.target_outcomes
        ):
            fail(label, "requires positive execution coverage")
        phases = tuple(
            identity
            for item in self.target_outcomes
            for identity in item.command_observation_identities
        )
        if len(set(phases)) != len(phases) or not set(phases) <= set(
            self.command_observation_identities
        ):
            fail(label, "requires distinct bound target phase observations")

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.to_dict())

    @property
    def coverage_counts(self) -> dict[str, int]:
        return {
            "passed_cases": sum(
                len(item.passed_cases) for item in self.target_outcomes
            ),
            "reviewed_ignored_cases": sum(
                len(item.ignored_cases) for item in self.target_outcomes
            ),
            "custom_commands": sum(
                item.kind == "custom-harness" for item in self.target_outcomes
            ),
            "excluded_targets": sum(
                item.kind == "excluded" for item in self.target_outcomes
            ),
        }

    def require_declarations(
        self,
        binding: AuthoredRetainedCargoBinding,
        plan: RetainedCargoWorkspacePlanV2,
        policy: RetainedLibraryGatePolicyV2,
        inventory: RetainedCargoTestInventoryV2,
    ) -> None:
        if type(binding) is not AuthoredRetainedCargoBinding:
            fail(self.__class__.__name__, "requires the matching authored binding")
        binding.require_declarations(plan, policy, inventory)
        if (
            self.binding_identity != binding.identity
            or self.provider_reference_identity != binding.provider_reference.identity
            or self.provider_origin_identity
            != binding.provider_reference.origin.identity
            or self.qualification_identity
            != binding.provider_reference.qualification_identity
            or self.products_identity != binding.provider_reference.products_identity
            or self.selected_run_identity != binding.selected_run_identity
            or self.workspace_plan_identity != plan.identity
            or self.gate_policy_identity != policy.identity
            or self.test_inventory_identity != inventory.identity
            or self.input_custody_policy_identity != policy.input_custody.identity
        ):
            fail(self.__class__.__name__, "receipt declaration identities differ")
        require_retained_cargo_coverage(self.target_outcomes, inventory)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            **{name: getattr(self, name).to_dict() for name in self._IDENTITY_FIELDS},
            "command_observation_identities": [
                item.to_dict() for item in self.command_observation_identities
            ],
            "target_outcomes": [item.to_dict() for item in self.target_outcomes],
            "coverage_counts": self.coverage_counts,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "AuthoredRetainedCargoAdmissionReceipt"
    ) -> AuthoredRetainedCargoAdmissionReceipt:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    *cls._IDENTITY_FIELDS,
                    "command_observation_identities",
                    "target_outcomes",
                    "coverage_counts",
                }
            ),
        )
        outcomes = list_value(data["target_outcomes"], f"{path}.target_outcomes")
        observations = list_value(
            data["command_observation_identities"],
            f"{path}.command_observation_identities",
        )
        if not 1 <= len(outcomes) <= 4096 or not 1 <= len(observations) <= 100000:
            fail(path, "receipt record allowance exceeded")
        count = 0
        for outcome in outcomes:
            if not isinstance(outcome, dict):
                fail(path, "requires target outcome records")
            count += len(list_value(outcome.get("passed_cases"), path))
            count += len(list_value(outcome.get("ignored_cases"), path))
            if count > 100000:
                fail(path, "aggregate case allowance exceeded")
        result = cls(
            *(
                ContentIdentity.from_dict(data[name], path=f"{path}.{name}")
                for name in cls._IDENTITY_FIELDS
            ),
            tuple(
                ContentIdentity.from_dict(
                    item, path=f"{path}.command_observation_identities[{index}]"
                )
                for index, item in enumerate(observations)
            ),
            tuple(RetainedCargoTargetEvidenceV2.from_dict(item) for item in outcomes),
        )
        counts = data["coverage_counts"]
        if (
            not isinstance(counts, dict)
            or counts.keys() != result.coverage_counts.keys()
            or any(type(item) is not int for item in counts.values())
            or counts != result.coverage_counts
        ):
            fail(path, "coverage counts differ from explicit target outcomes")
        return result
