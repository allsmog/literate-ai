"""Closed contracts joining ADR 0052 per-unit packages to ADR 0058 tree cards.

These pure structures bind one exact ``ComposedNativeTree`` to its verified
per-unit package graph, set plan, optional complete result closure, optional
link proof, and optional operator inspection/execution record. Decoding or
constructing these objects performs no I/O and grants no execution, admission,
or release authority. Legacy aggregate package plans are refused explicitly.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from .blobs import BlobRef
from .identity import ContentIdentity, canonical_identity, canonical_json_bytes
from .native_tree_shards import (
    MAX_DESCRIPTOR_TOTAL_BYTES,
    MAX_SHARD_MEMBERS,
    MAX_TREE_SHARDS,
    ComposedNativeTree,
    _integer,
)
from .retained_project import RetainedProjectLimits
from .retained_unit_graphs import RetainedUnitGraph
from .retained_unit_packages import (
    RetainedUnitPackagePlan,
    RetainedUnitPackageResult,
    RetainedUnitPackageSetPlan,
)
from .retained_unit_results import (
    RetainedUnitPackageResultShard,
    RetainedUnitPackageSetResult,
)

UNIT_JOIN_SELECTION_SCHEMA = "literate-ai/retained-tree-html-unit-join-selection@1"
UNIT_JOIN_DESCRIPTOR_SCHEMA = "literate-ai/retained-tree-html-unit-join@1"
UNIT_MEMBER_GROUP_SCHEMA = "literate-ai/retained-tree-html-unit-member-group@1"
UNIT_CARD_SCHEMA = "literate-ai/retained-tree-html-unit-card@1"
UNIT_SUMMARY_SCHEMA = "literate-ai/retained-tree-html-unit-summary@1"
LEGACY_AGGREGATE_PACKAGE_PLAN_SCHEMA = "literate-ai/retained-project-package-plan@1"
UNIT_PACKAGE_INSPECTION_SCHEMA = "literate-ai/retained-unit-package-inspection@1"
UNIT_LINK_PROOF_SCHEMA = "literate-ai/retained-unit-link-proof@1"
UNIT_PACKAGE_EXECUTION_SCHEMA = "literate-ai/retained-unit-package-execution@1"

UNIT_PACKAGE_STATUS_STATES = (
    "planned",
    "result-recorded",
    "inspected",
    "executed-verified",
)

_LINK_PROOF_KEYS = frozenset(
    {
        "schema",
        "authority_mode",
        "retained_plan_identity",
        "retained_receipt_identity",
        "completed_run_identity",
        "output_manifest_identity",
        "payload_manifest_identity",
        "graph_identity",
        "tree_identity",
        "set_plan_identity",
        "provider_policy_identity",
        "packager_identity",
        "tool_identity",
        "target_identity",
        "unit_count",
        "ownership_count",
        "dependency_count",
        "sdk_final_check_identity",
        "link_complete",
        "release_authorized",
    }
)

_INSPECTION_REQUIRED_KEYS = frozenset(
    {
        "schema",
        "operation",
        "authority_mode",
        "admitted",
        "native_verified",
        "release_authorized",
        "retained_receipt_identity",
        "policy_identity",
        "native_tool_observations_identity",
        "set_plan_identity",
        "set_plan",
        "tree_index",
        "graph_index",
    }
)
_INSPECTION_OPTIONAL_KEYS = frozenset(
    {"unit_plan", "result_index", "archive_bytes", "archive_bytes_verified"}
)

_EXECUTION_REQUIRED_KEYS = frozenset(
    {
        "schema",
        "authority_mode",
        "authorization_identity",
        "execution_request",
        "retained_plan_identity",
        "retained_receipt_identity",
        "planning_evidence",
        "link_proof",
        "set_plan_identity",
        "result_index",
        "archive_bytes",
        "unit_count",
        "custody_root",
        "workspace",
        "admitted",
        "native_verified",
        "release_authorized",
        "worker_health",
        "worker_health_polls",
    }
)
_EXECUTION_OPTIONAL_KEYS = frozenset({"accepted_run_evidence"})


def reject_legacy_aggregate_package_document(document: object) -> None:
    """Explicitly refuse legacy aggregate package plans; never fall back."""
    if (
        isinstance(document, dict)
        and document.get("schema") == LEGACY_AGGREGATE_PACKAGE_PLAN_SCHEMA
    ):
        raise ValueError("html.tree.unit.legacy-aggregate-plan-refused")


def _json_blob(value: object, code: str) -> BlobRef:
    if not isinstance(value, BlobRef) or value.media_type != "application/json":
        raise ValueError(code)
    if value.size <= 0:
        raise ValueError(code)
    return value


def _optional_json_blob(value: object, code: str) -> BlobRef | None:
    if value is None:
        return None
    return _json_blob(value, code)


def _require_sha256_uri(value: object, code: str) -> str:
    if type(value) is not str:
        raise ValueError(code)
    try:
        parsed = ContentIdentity.parse_uri(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(code) from exc
    if parsed.uri != value:
        raise ValueError(code)
    return value


def _clone_json_dict(value: object, code: str) -> dict[str, Any]:
    if type(value) is not dict:
        raise ValueError(code)
    reject_legacy_aggregate_package_document(value)
    try:
        raw = canonical_json_bytes(value)
        cloned = json.loads(raw)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(code) from exc
    if type(cloned) is not dict:
        raise ValueError(code)
    return cloned


@dataclass(frozen=True, slots=True)
class HtmlTreeUnitJoinSelection:
    """Closed selection binding explicit #235 CAS references for tree rendering."""

    SCHEMA = UNIT_JOIN_SELECTION_SCHEMA

    graph_index: BlobRef
    set_plan: BlobRef
    per_unit_limits: RetainedProjectLimits
    max_units: int
    max_dependencies: int
    max_metadata_bytes: int
    result_index: BlobRef | None = None
    link_proof: BlobRef | None = None
    operator_record: BlobRef | None = None

    def __post_init__(self) -> None:
        _json_blob(self.graph_index, "html.tree.unit.invalid-graph-index-ref")
        _json_blob(self.set_plan, "html.tree.unit.invalid-set-plan-ref")
        if not isinstance(self.per_unit_limits, RetainedProjectLimits):
            raise TypeError("html.tree.unit.typed-per-unit-limits-required")
        _integer(self.max_units, 1, 1_000_000, "html-unit-max-units")
        _integer(self.max_dependencies, 1, 4_000_000, "html-unit-max-dependencies")
        _integer(
            self.max_metadata_bytes,
            1,
            MAX_DESCRIPTOR_TOTAL_BYTES,
            "html-unit-max-metadata-bytes",
        )
        _optional_json_blob(
            self.result_index, "html.tree.unit.invalid-result-index-ref"
        )
        _optional_json_blob(self.link_proof, "html.tree.unit.invalid-link-proof-ref")
        _optional_json_blob(
            self.operator_record, "html.tree.unit.invalid-operator-record-ref"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.SCHEMA,
            "graph_index": self.graph_index.to_dict(),
            "set_plan": self.set_plan.to_dict(),
            "per_unit_limits": self.per_unit_limits.to_dict(),
            "max_units": self.max_units,
            "max_dependencies": self.max_dependencies,
            "max_metadata_bytes": self.max_metadata_bytes,
            "result_index": None
            if self.result_index is None
            else self.result_index.to_dict(),
            "link_proof": None
            if self.link_proof is None
            else self.link_proof.to_dict(),
            "operator_record": None
            if self.operator_record is None
            else self.operator_record.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> HtmlTreeUnitJoinSelection:
        reject_legacy_aggregate_package_document(value)
        if type(value) is not dict or set(value) != {
            "schema",
            "graph_index",
            "set_plan",
            "per_unit_limits",
            "max_units",
            "max_dependencies",
            "max_metadata_bytes",
            "result_index",
            "link_proof",
            "operator_record",
        }:
            raise ValueError("html.tree.unit.invalid-join-selection")
        if value["schema"] != cls.SCHEMA:
            raise ValueError("html.tree.unit.invalid-join-selection-schema")
        return cls(
            graph_index=BlobRef.from_dict(value["graph_index"]),
            set_plan=BlobRef.from_dict(value["set_plan"]),
            per_unit_limits=RetainedProjectLimits.from_dict(value["per_unit_limits"]),
            max_units=value["max_units"],
            max_dependencies=value["max_dependencies"],
            max_metadata_bytes=value["max_metadata_bytes"],
            result_index=None
            if value["result_index"] is None
            else BlobRef.from_dict(value["result_index"]),
            link_proof=None
            if value["link_proof"] is None
            else BlobRef.from_dict(value["link_proof"]),
            operator_record=None
            if value["operator_record"] is None
            else BlobRef.from_dict(value["operator_record"]),
        )

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.to_dict())


@dataclass(frozen=True, slots=True)
class HtmlTreeUnitPackageStatus:
    """Truthful operator status derived strictly from verified #235 artifacts."""

    state: str
    operator_schema: str | None
    admitted: bool
    native_verified: bool
    archive_bytes_verified: bool
    link_complete: bool
    release_authorized: bool = False
    archive_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.state not in UNIT_PACKAGE_STATUS_STATES:
            raise ValueError("html.tree.unit.invalid-status-state")
        if self.operator_schema not in (
            None,
            UNIT_PACKAGE_INSPECTION_SCHEMA,
            UNIT_PACKAGE_EXECUTION_SCHEMA,
        ):
            raise ValueError("html.tree.unit.invalid-status-operator-schema")
        for flag in (
            self.admitted,
            self.native_verified,
            self.archive_bytes_verified,
            self.link_complete,
            self.release_authorized,
        ):
            if type(flag) is not bool:
                raise ValueError("html.tree.unit.invalid-status-flag")
        if self.release_authorized is not False:
            raise ValueError("html.tree.unit.release-authorization-forbidden")
        if self.archive_bytes is not None:
            _integer(self.archive_bytes, 1, 2**63 - 1, "html-unit-archive-bytes")
        if self.state == "executed-verified":
            if (
                self.operator_schema != UNIT_PACKAGE_EXECUTION_SCHEMA
                or not self.admitted
                or not self.native_verified
                or not self.archive_bytes_verified
                or not self.link_complete
                or self.archive_bytes is None
            ):
                raise ValueError("html.tree.unit.inconsistent-executed-status")
        elif self.state == "inspected":
            if (
                self.operator_schema != UNIT_PACKAGE_INSPECTION_SCHEMA
                or self.admitted
                or self.native_verified
                or not self.archive_bytes_verified
                or self.archive_bytes is None
            ):
                raise ValueError("html.tree.unit.inconsistent-inspected-status")
        elif self.state == "result-recorded":
            if (
                self.admitted
                or self.native_verified
                or self.archive_bytes_verified
                or self.archive_bytes is None
            ):
                raise ValueError("html.tree.unit.inconsistent-result-status")
        else:
            if (
                self.admitted
                or self.native_verified
                or self.archive_bytes_verified
                or self.archive_bytes is not None
            ):
                raise ValueError("html.tree.unit.inconsistent-planned-status")

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "operator_schema": self.operator_schema,
            "admitted": self.admitted,
            "native_verified": self.native_verified,
            "archive_bytes_verified": self.archive_bytes_verified,
            "link_complete": self.link_complete,
            "release_authorized": self.release_authorized,
            "archive_bytes": self.archive_bytes,
        }

    @classmethod
    def from_dict(cls, value: object) -> HtmlTreeUnitPackageStatus:
        if type(value) is not dict or set(value) != {
            "state",
            "operator_schema",
            "admitted",
            "native_verified",
            "archive_bytes_verified",
            "link_complete",
            "release_authorized",
            "archive_bytes",
        }:
            raise ValueError("html.tree.unit.invalid-status-record")
        return cls(
            state=value["state"],
            operator_schema=value["operator_schema"],
            admitted=value["admitted"],
            native_verified=value["native_verified"],
            archive_bytes_verified=value["archive_bytes_verified"],
            link_complete=value["link_complete"],
            release_authorized=value["release_authorized"],
            archive_bytes=value["archive_bytes"],
        )


def _validate_link_proof(
    document: dict[str, Any],
    graph: RetainedUnitGraph,
    set_plan: RetainedUnitPackageSetPlan,
) -> dict[str, Any]:
    if set(document) != _LINK_PROOF_KEYS:
        raise ValueError("html.tree.unit.invalid-link-proof-shape")
    first = graph.partition.definitions[0]
    if (
        document["schema"] != UNIT_LINK_PROOF_SCHEMA
        or document["authority_mode"] != "retained-project"
        or document["retained_plan_identity"] != first.retained_plan_identity.uri
        or document["retained_receipt_identity"] != first.receipt_identity.uri
        or document["graph_identity"] != graph.identity.uri
        or document["tree_identity"] != graph.tree.identity.uri
        or document["set_plan_identity"] != set_plan.identity.uri
        or document["provider_policy_identity"] != set_plan.provider_policy_identity.uri
        or document["packager_identity"] != set_plan.packager_identity.uri
        or document["tool_identity"] != set_plan.tool_identity.uri
        or document["target_identity"] != set_plan.target_identity.uri
        or document["unit_count"] != graph.index.unit_count
        or document["ownership_count"] != graph.index.ownership_count
        or document["dependency_count"] != graph.index.dependency_count
        or document["link_complete"] is not True
        or document["release_authorized"] is not False
    ):
        raise ValueError("html.tree.unit.link-proof-binding-mismatch")
    for field in (
        "completed_run_identity",
        "output_manifest_identity",
        "payload_manifest_identity",
    ):
        _require_sha256_uri(document[field], "html.tree.unit.link-proof-invalid-digest")
    if document["sdk_final_check_identity"] is not None:
        _require_sha256_uri(
            document["sdk_final_check_identity"],
            "html.tree.unit.link-proof-invalid-digest",
        )
    return document


def _validate_inspection(
    document: dict[str, Any],
    graph: RetainedUnitGraph,
    set_plan: RetainedUnitPackageSetPlan,
    set_result: RetainedUnitPackageSetResult | None,
) -> dict[str, Any]:
    keys = set(document)
    if not _INSPECTION_REQUIRED_KEYS.issubset(keys) or not keys.issubset(
        _INSPECTION_REQUIRED_KEYS | _INSPECTION_OPTIONAL_KEYS
    ):
        raise ValueError("html.tree.unit.invalid-inspection-shape")
    first = graph.partition.definitions[0]
    operation = document["operation"]
    if (
        document["schema"] != UNIT_PACKAGE_INSPECTION_SCHEMA
        or operation not in ("plan", "inspect")
        or document["authority_mode"] != "retained-project"
        or document["admitted"] is not False
        or document["native_verified"] is not False
        or document["release_authorized"] is not False
        or document["retained_receipt_identity"] != first.receipt_identity.uri
        or document["set_plan_identity"] != set_plan.identity.uri
        or document["set_plan"] != set_plan.to_dict()
        or document["tree_index"] != graph.tree.index.to_dict()
        or document["graph_index"] != graph.index.to_dict()
    ):
        raise ValueError("html.tree.unit.inspection-binding-mismatch")
    _require_sha256_uri(
        document["policy_identity"], "html.tree.unit.inspection-invalid-digest"
    )
    _require_sha256_uri(
        document["native_tool_observations_identity"],
        "html.tree.unit.inspection-invalid-digest",
    )
    if "unit_plan" in document:
        unit_plan = RetainedUnitPackagePlan.from_dict(document["unit_plan"])
        definitions = {item.identity for item in graph.partition.definitions}
        if (
            unit_plan.definition_identity not in definitions
            or unit_plan.tree_index != set_plan.tree_index
            or unit_plan.graph_index != set_plan.graph_index
            or unit_plan.packager_identity != set_plan.packager_identity
            or unit_plan.tool_identity != set_plan.tool_identity
            or unit_plan.provider_policy_identity != set_plan.provider_policy_identity
        ):
            raise ValueError("html.tree.unit.inspection-unit-plan-mismatch")
    if operation == "inspect":
        if (
            set_result is None
            or not {"result_index", "archive_bytes", "archive_bytes_verified"}.issubset(
                keys
            )
            or document["archive_bytes_verified"] is not True
            or document["archive_bytes"] != set_result.archive_bytes
        ):
            raise ValueError("html.tree.unit.inspection-result-mismatch")
        result_ref = BlobRef.from_dict(document["result_index"])
        if (
            result_ref.media_type != "application/json"
            or result_ref.identity != set_result.identity.uri
            or result_ref.size != len(canonical_json_bytes(set_result.to_dict()))
        ):
            raise ValueError("html.tree.unit.inspection-result-mismatch")
    else:
        if keys & {"result_index", "archive_bytes", "archive_bytes_verified"}:
            raise ValueError("html.tree.unit.plan-inspection-unexpected-result-fields")
    return document


def _validate_execution(
    document: dict[str, Any],
    graph: RetainedUnitGraph,
    set_plan: RetainedUnitPackageSetPlan,
    set_result: RetainedUnitPackageSetResult | None,
    link_proof: dict[str, Any] | None,
) -> dict[str, Any]:
    keys = set(document)
    if not _EXECUTION_REQUIRED_KEYS.issubset(keys) or not keys.issubset(
        _EXECUTION_REQUIRED_KEYS | _EXECUTION_OPTIONAL_KEYS
    ):
        raise ValueError("html.tree.unit.invalid-execution-shape")
    if set_result is None or link_proof is None:
        raise ValueError("html.tree.unit.execution-requires-results-and-link-proof")
    first = graph.partition.definitions[0]
    _require_sha256_uri(
        document["authorization_identity"], "html.tree.unit.execution-invalid-digest"
    )
    if (
        document["schema"] != UNIT_PACKAGE_EXECUTION_SCHEMA
        or document["authority_mode"] != "retained-project"
        or document["retained_plan_identity"] != first.retained_plan_identity.uri
        or document["retained_receipt_identity"] != first.receipt_identity.uri
        or document["set_plan_identity"] != set_plan.identity.uri
        or document["unit_count"] != graph.index.unit_count
        or document["archive_bytes"] != set_result.archive_bytes
        or document["admitted"] is not True
        or document["native_verified"] is not True
        or document["release_authorized"] is not False
        or type(document["custody_root"]) is not str
        or not document["custody_root"]
        or type(document["workspace"]) is not str
        or not document["workspace"]
        or (
            document["worker_health"] is not None
            and type(document["worker_health"]) is not dict
        )
        or type(document["worker_health_polls"]) is not list
        or any(type(item) is not dict for item in document["worker_health_polls"])
    ):
        raise ValueError("html.tree.unit.execution-binding-mismatch")
    for blob_field in ("execution_request", "planning_evidence"):
        BlobRef.from_dict(document[blob_field])
    if "accepted_run_evidence" in document:
        BlobRef.from_dict(document["accepted_run_evidence"])
    result_ref = BlobRef.from_dict(document["result_index"])
    if (
        result_ref.media_type != "application/json"
        or result_ref.identity != set_result.identity.uri
        or result_ref.size != len(canonical_json_bytes(set_result.to_dict()))
    ):
        raise ValueError("html.tree.unit.execution-result-mismatch")
    link_proof_bytes = canonical_json_bytes(link_proof)
    link_ref = BlobRef.from_dict(document["link_proof"])
    if (
        link_ref.media_type != "application/json"
        or link_ref.identity != canonical_identity(link_proof).uri
        or link_ref.size != len(link_proof_bytes)
    ):
        raise ValueError("html.tree.unit.execution-link-proof-mismatch")
    return document


def _deterministic_result_shards(
    set_result: RetainedUnitPackageSetResult,
    unit_results: tuple[RetainedUnitPackageResult, ...],
) -> tuple[RetainedUnitPackageResultShard, ...]:
    base = len(
        canonical_json_bytes(
            {"schema": RetainedUnitPackageResultShard.SCHEMA, "results": []}
        )
    )
    chunks: list[tuple[BlobRef, RetainedUnitPackageResultShard]] = []
    current: list[RetainedUnitPackageResult] = []
    size = base
    for result in unit_results:
        row_size = len(canonical_json_bytes(result.to_dict()))
        if base + row_size > set_result.max_descriptor_bytes:
            raise ValueError("html.tree.unit.result-shard-bound-exceeded")
        if current and (
            len(current) == MAX_SHARD_MEMBERS
            or size + row_size + 1 > set_result.max_descriptor_bytes
        ):
            shard = RetainedUnitPackageResultShard(tuple(current))
            content = canonical_json_bytes(shard.to_dict())
            chunks.append(
                (
                    BlobRef(
                        hashlib.sha256(content).hexdigest(),
                        len(content),
                        media_type="application/json",
                    ),
                    shard,
                )
            )
            current, size = [], base
        size += row_size + bool(current)
        current.append(result)
    if current:
        shard = RetainedUnitPackageResultShard(tuple(current))
        content = canonical_json_bytes(shard.to_dict())
        chunks.append(
            (
                BlobRef(
                    hashlib.sha256(content).hexdigest(),
                    len(content),
                    media_type="application/json",
                ),
                shard,
            )
        )
    if len(chunks) > MAX_TREE_SHARDS:
        raise ValueError("html.tree.unit.result-shard-bound-exceeded")
    chunks.sort(key=lambda pair: pair[0].digest)
    if tuple(ref for ref, _ in chunks) != set_result.shards:
        raise ValueError("html.tree.unit.result-shards-mismatch")
    return tuple(shard for _, shard in chunks)


@dataclass(frozen=True, slots=True)
class HtmlTreeUnitPackageJoin:
    """Verified, fail-closed #279 × #235 join bound to one ComposedNativeTree."""

    graph: RetainedUnitGraph
    set_plan: RetainedUnitPackageSetPlan
    set_result: RetainedUnitPackageSetResult | None = None
    unit_results: tuple[RetainedUnitPackageResult, ...] = ()
    link_proof: dict[str, Any] | None = None
    operator_record: dict[str, Any] | None = None
    result_shards: tuple[RetainedUnitPackageResultShard, ...] = ()

    def __post_init__(self) -> None:
        reject_legacy_aggregate_package_document(self.set_plan)
        reject_legacy_aggregate_package_document(self.link_proof)
        reject_legacy_aggregate_package_document(self.operator_record)
        if not isinstance(self.graph, RetainedUnitGraph) or not isinstance(
            self.set_plan, RetainedUnitPackageSetPlan
        ):
            raise TypeError("html.tree.unit.typed-graph-and-set-plan-required")
        tree_index_bytes = canonical_json_bytes(self.graph.tree.index.to_dict())
        graph_index_bytes = canonical_json_bytes(self.graph.index.to_dict())
        if (
            self.set_plan.tree_index.identity != self.graph.tree.identity.uri
            or self.set_plan.tree_index.size != len(tree_index_bytes)
            or self.set_plan.graph_index.identity != self.graph.identity.uri
            or self.set_plan.graph_index.size != len(graph_index_bytes)
        ):
            raise ValueError("html.tree.unit.set-plan-graph-binding-mismatch")
        first = self.graph.partition.definitions[0]
        if (
            self.set_plan.retained_plan_identity != first.retained_plan_identity
            or self.set_plan.receipt_identity != first.receipt_identity
            or self.set_plan.target_identity != first.target_identity
        ):
            raise ValueError("html.tree.unit.set-plan-provenance-mismatch")
        if self.set_result is None:
            if self.unit_results != () or self.result_shards != ():
                raise ValueError("html.tree.unit.partial-package-results-refused")
        else:
            if not isinstance(self.set_result, RetainedUnitPackageSetResult):
                raise TypeError("html.tree.unit.typed-set-result-required")
            if (
                type(self.unit_results) is not tuple
                or len(self.unit_results) != self.graph.index.unit_count
            ):
                raise ValueError("html.tree.unit.partial-package-results-refused")
            if (
                self.set_result.package_set_plan_identity != self.set_plan.identity
                or self.set_result.graph_identity != self.graph.identity
                or self.set_result.packager_identity != self.set_plan.packager_identity
                or self.set_result.tool_identity != self.set_plan.tool_identity
                or self.set_result.unit_count != self.graph.index.unit_count
                or self.set_result.archive_bytes > self.set_plan.max_total_archive_bytes
            ):
                raise ValueError("html.tree.unit.set-result-binding-mismatch")
            expected_ids = tuple(
                item.identity.uri for item in self.graph.partition.definitions
            )
            seen_ids = []
            archive_total = 0
            for item in self.unit_results:
                if not isinstance(item, RetainedUnitPackageResult):
                    raise TypeError("html.tree.unit.typed-unit-result-required")
                if (
                    item.package_set_plan_identity != self.set_plan.identity
                    or item.graph_identity != self.graph.identity
                    or item.packager_identity != self.set_plan.packager_identity
                    or item.tool_identity != self.set_plan.tool_identity
                    or item.archive.size > self.set_plan.max_archive_bytes
                ):
                    raise ValueError("html.tree.unit.unit-result-binding-mismatch")
                seen_ids.append(item.definition_identity.uri)
                archive_total += item.archive.size
            if tuple(seen_ids) != expected_ids:
                raise ValueError("html.tree.unit.unit-results-membership-mismatch")
            if archive_total != self.set_result.archive_bytes:
                raise ValueError("html.tree.unit.archive-bytes-total-mismatch")
            if self.result_shards == ():
                resolved_shards = _deterministic_result_shards(
                    self.set_result, self.unit_results
                )
            else:
                if type(self.result_shards) is not tuple or len(
                    self.result_shards
                ) != len(self.set_result.shards):
                    raise ValueError("html.tree.unit.result-shards-mismatch")
                by_ref = []
                collected = []
                for shard in self.result_shards:
                    if not isinstance(shard, RetainedUnitPackageResultShard):
                        raise TypeError("html.tree.unit.typed-result-shard-required")
                    content = canonical_json_bytes(shard.to_dict())
                    ref = BlobRef(
                        hashlib.sha256(content).hexdigest(),
                        len(content),
                        media_type="application/json",
                    )
                    by_ref.append((ref, shard))
                    collected.extend(shard.results)
                by_ref.sort(key=lambda pair: pair[0].digest)
                if tuple(ref for ref, _ in by_ref) != self.set_result.shards:
                    raise ValueError("html.tree.unit.result-shards-mismatch")
                collected.sort(key=lambda row: row.definition_identity.uri)
                if tuple(collected) != self.unit_results:
                    raise ValueError("html.tree.unit.result-shards-membership-mismatch")
                resolved_shards = tuple(shard for _, shard in by_ref)
            object.__setattr__(self, "result_shards", resolved_shards)

        cloned_link_proof = None
        if self.link_proof is not None:
            cloned_link_proof = _validate_link_proof(
                _clone_json_dict(
                    self.link_proof, "html.tree.unit.invalid-link-proof-shape"
                ),
                self.graph,
                self.set_plan,
            )
        object.__setattr__(self, "link_proof", cloned_link_proof)

        cloned_operator = None
        if self.operator_record is not None:
            raw_operator = _clone_json_dict(
                self.operator_record, "html.tree.unit.unsupported-operator-record"
            )
            schema = raw_operator.get("schema")
            if schema == UNIT_PACKAGE_INSPECTION_SCHEMA:
                cloned_operator = _validate_inspection(
                    raw_operator, self.graph, self.set_plan, self.set_result
                )
            elif schema == UNIT_PACKAGE_EXECUTION_SCHEMA:
                cloned_operator = _validate_execution(
                    raw_operator,
                    self.graph,
                    self.set_plan,
                    self.set_result,
                    cloned_link_proof,
                )
            else:
                raise ValueError("html.tree.unit.unsupported-operator-record")
        object.__setattr__(self, "operator_record", cloned_operator)

    def require_tree(self, tree: ComposedNativeTree) -> None:
        """Fail closed if the explored tree does not match the package graph."""
        if not isinstance(tree, ComposedNativeTree):
            raise TypeError("html.tree.unit.typed-tree-required")
        if (
            self.graph.tree.identity != tree.identity
            or self.graph.index.tree_index.identity != tree.identity.uri
            or self.set_plan.tree_index.identity != tree.identity.uri
        ):
            raise ValueError("html.tree.unit.tree-identity-mismatch")

    @property
    def status(self) -> HtmlTreeUnitPackageStatus:
        if self.operator_record is not None:
            schema = self.operator_record["schema"]
            if schema == UNIT_PACKAGE_EXECUTION_SCHEMA:
                assert self.set_result is not None
                return HtmlTreeUnitPackageStatus(
                    state="executed-verified",
                    operator_schema=UNIT_PACKAGE_EXECUTION_SCHEMA,
                    admitted=True,
                    native_verified=True,
                    archive_bytes_verified=True,
                    link_complete=True,
                    release_authorized=False,
                    archive_bytes=self.set_result.archive_bytes,
                )
            if (
                schema == UNIT_PACKAGE_INSPECTION_SCHEMA
                and self.operator_record["operation"] == "inspect"
            ):
                assert self.set_result is not None
                return HtmlTreeUnitPackageStatus(
                    state="inspected",
                    operator_schema=UNIT_PACKAGE_INSPECTION_SCHEMA,
                    admitted=False,
                    native_verified=False,
                    archive_bytes_verified=True,
                    link_complete=self.link_proof is not None,
                    release_authorized=False,
                    archive_bytes=self.set_result.archive_bytes,
                )
        if self.set_result is not None:
            return HtmlTreeUnitPackageStatus(
                state="result-recorded",
                operator_schema=None
                if self.operator_record is None
                else self.operator_record["schema"],
                admitted=False,
                native_verified=False,
                archive_bytes_verified=False,
                link_complete=self.link_proof is not None,
                release_authorized=False,
                archive_bytes=self.set_result.archive_bytes,
            )
        return HtmlTreeUnitPackageStatus(
            state="planned",
            operator_schema=None
            if self.operator_record is None
            else self.operator_record["schema"],
            admitted=False,
            native_verified=False,
            archive_bytes_verified=False,
            link_complete=self.link_proof is not None,
            release_authorized=False,
            archive_bytes=None,
        )

    def unit_result_map(self) -> dict[str, RetainedUnitPackageResult]:
        return {item.definition_identity.uri: item for item in self.unit_results}

    def descriptor(
        self,
        *,
        graph_index: BlobRef,
        set_plan: BlobRef,
        result_index: BlobRef | None = None,
        link_proof: BlobRef | None = None,
        operator_record: BlobRef | None = None,
    ) -> dict[str, Any]:
        return {
            "schema": UNIT_JOIN_DESCRIPTOR_SCHEMA,
            "tree_identity": self.graph.tree.identity.uri,
            "graph_index": graph_index.to_dict(),
            "set_plan": set_plan.to_dict(),
            "per_unit_limits": self.graph.index.per_unit_limits.to_dict(),
            "max_units": self.graph.index.max_units,
            "max_dependencies": self.graph.index.max_dependencies,
            "max_metadata_bytes": self.graph.index.max_metadata_bytes,
            "result_index": None if result_index is None else result_index.to_dict(),
            "link_proof": None if link_proof is None else link_proof.to_dict(),
            "operator_record": None
            if operator_record is None
            else operator_record.to_dict(),
            "status": self.status.to_dict(),
        }


__all__ = [
    "HtmlTreeUnitJoinSelection",
    "HtmlTreeUnitPackageJoin",
    "HtmlTreeUnitPackageStatus",
    "LEGACY_AGGREGATE_PACKAGE_PLAN_SCHEMA",
    "UNIT_CARD_SCHEMA",
    "UNIT_JOIN_DESCRIPTOR_SCHEMA",
    "UNIT_JOIN_SELECTION_SCHEMA",
    "UNIT_LINK_PROOF_SCHEMA",
    "UNIT_MEMBER_GROUP_SCHEMA",
    "UNIT_PACKAGE_EXECUTION_SCHEMA",
    "UNIT_PACKAGE_INSPECTION_SCHEMA",
    "UNIT_PACKAGE_STATUS_STATES",
    "UNIT_SUMMARY_SCHEMA",
    "reject_legacy_aggregate_package_document",
]
