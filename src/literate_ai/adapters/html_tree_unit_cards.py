"""Pure Component-card projection, emission, and CAS closure for #279 × #235.

This adapter joins verified ADR 0052 per-unit package artifacts onto ADR 0058
retained tree explorer pages without modifying legacy directory-only renders or
accepting legacy aggregate package plans. Every reference is bounded and
fail-closed before decoding or emitting HTML.
"""

from __future__ import annotations

import json
import math
from html import escape
from pathlib import PurePosixPath

from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.html_tree_unit_cards import (
    UNIT_CARD_SCHEMA,
    UNIT_JOIN_DESCRIPTOR_SCHEMA,
    UNIT_MEMBER_GROUP_SCHEMA,
    UNIT_SUMMARY_SCHEMA,
    HtmlTreeUnitJoinSelection,
    HtmlTreeUnitPackageJoin,
    HtmlTreeUnitPackageStatus,
    reject_legacy_aggregate_package_document,
)
from literate_ai.contracts.html_trees import HtmlTreeLimits, HtmlTreeRenderRequest
from literate_ai.contracts.identity import ContentIdentity, canonical_json_bytes
from literate_ai.contracts.native_tree_shards import ComposedNativeTree
from literate_ai.contracts.retained_project import RetainedProjectLimits
from literate_ai.contracts.retained_unit_packages import RetainedUnitPackageSetPlan
from literate_ai.contracts.retained_unit_results import (
    RetainedUnitPackageResultShard,
    RetainedUnitPackageSetResult,
)
from literate_ai.storage import FileSystemCAS

from .html_emitter import _STYLE, _definition
from .native_tree_shards import _document
from .retained_unit_graphs import read_retained_unit_graph

_UNIT_JOIN_DESCRIPTOR_KEYS = frozenset(
    {
        "schema",
        "tree_identity",
        "graph_index",
        "set_plan",
        "per_unit_limits",
        "max_units",
        "max_dependencies",
        "max_metadata_bytes",
        "result_index",
        "link_proof",
        "operator_record",
        "status",
    }
)


def unit_index_page_path(ordinal: int = 0) -> str:
    """Deterministic Component-cards index filename with no interpolated names."""
    if type(ordinal) is not int or ordinal < 0:
        raise ValueError("html.tree.invalid-page-ordinal")
    return f"u-index-{ordinal}.html"


def unit_card_page_path(unit_identity: str, ordinal: int = 0) -> str:
    """Deterministic Component-card filename keyed by canonical unit digest."""
    if type(unit_identity) is not str or type(ordinal) is not int or ordinal < 0:
        raise ValueError("html.tree.unit.invalid-unit-page-coordinate")
    parsed = ContentIdentity.parse_uri(unit_identity)
    if parsed.uri != unit_identity:
        raise ValueError("html.tree.unit.invalid-unit-page-coordinate")
    return f"u-{parsed.digest}-{ordinal}.html"


def _read_bounded_json(store: FileSystemCAS, reference: BlobRef, maximum: int) -> dict:
    if (
        not isinstance(reference, BlobRef)
        or reference.media_type != "application/json"
        or not 0 < reference.size <= maximum
    ):
        raise ValueError("html.tree.unit.bounded-json-reference-required")
    value = _document(store, reference, maximum)
    reject_legacy_aggregate_package_document(value)
    if type(value) is not dict:
        raise ValueError("html.tree.unit.json-object-required")
    return value


def read_html_tree_unit_package_join(
    tree: ComposedNativeTree,
    store: FileSystemCAS,
    source: HtmlTreeUnitJoinSelection | BlobRef,
    *,
    limits: HtmlTreeLimits,
) -> HtmlTreeUnitPackageJoin:
    """Reopen and fail-closed validate a complete #235 package join from CAS."""
    if (
        not isinstance(tree, ComposedNativeTree)
        or not isinstance(store, FileSystemCAS)
        or not isinstance(limits, HtmlTreeLimits)
    ):
        raise TypeError("html.tree.unit.typed-join-read-context-required")

    expected_status: HtmlTreeUnitPackageStatus | None = None
    if isinstance(source, HtmlTreeUnitJoinSelection):
        graph_ref = source.graph_index
        set_plan_ref = source.set_plan
        per_unit_limits = source.per_unit_limits
        max_units = source.max_units
        max_dependencies = source.max_dependencies
        max_metadata_bytes = source.max_metadata_bytes
        result_ref = source.result_index
        link_proof_ref = source.link_proof
        operator_ref = source.operator_record
    elif isinstance(source, BlobRef):
        descriptor = _read_bounded_json(store, source, limits.max_index_bytes)
        if (
            set(descriptor) != _UNIT_JOIN_DESCRIPTOR_KEYS
            or descriptor.get("schema") != UNIT_JOIN_DESCRIPTOR_SCHEMA
            or descriptor.get("tree_identity") != tree.identity.uri
        ):
            raise ValueError("html.tree.unit.invalid-join-descriptor")
        graph_ref = BlobRef.from_dict(descriptor["graph_index"])
        set_plan_ref = BlobRef.from_dict(descriptor["set_plan"])
        per_unit_limits = RetainedProjectLimits.from_dict(descriptor["per_unit_limits"])
        max_units = descriptor["max_units"]
        max_dependencies = descriptor["max_dependencies"]
        max_metadata_bytes = descriptor["max_metadata_bytes"]
        result_ref = (
            None
            if descriptor["result_index"] is None
            else BlobRef.from_dict(descriptor["result_index"])
        )
        link_proof_ref = (
            None
            if descriptor["link_proof"] is None
            else BlobRef.from_dict(descriptor["link_proof"])
        )
        operator_ref = (
            None
            if descriptor["operator_record"] is None
            else BlobRef.from_dict(descriptor["operator_record"])
        )
        expected_status = HtmlTreeUnitPackageStatus.from_dict(descriptor["status"])
    else:
        raise TypeError("html.tree.unit.typed-join-selection-or-ref-required")

    try:
        graph = read_retained_unit_graph(
            graph_ref,
            store,
            expected_identity=ContentIdentity.parse_uri(graph_ref.identity),
            tree=tree,
            per_unit_limits=per_unit_limits,
            max_units=max_units,
            max_dependencies=max_dependencies,
            max_metadata_bytes=min(
                max_metadata_bytes, limits.max_descriptor_total_bytes
            ),
            max_descriptor_bytes=limits.max_descriptor_bytes,
            max_descriptor_total_bytes=limits.max_descriptor_total_bytes,
            max_index_bytes=limits.max_index_bytes,
            max_metadata_memory_bytes=limits.max_metadata_memory_bytes,
        )
    except ValueError as exc:
        code = str(exc)
        if code.startswith("retained.unit."):
            raise ValueError(
                "html.tree.unit." + code.removeprefix("retained.unit.")
            ) from exc
        raise
    set_plan_doc = _read_bounded_json(store, set_plan_ref, limits.max_index_bytes)
    set_plan = RetainedUnitPackageSetPlan.from_dict(set_plan_doc)
    if set_plan.identity.uri != set_plan_ref.identity:
        raise ValueError("html.tree.unit.set-plan-identity-mismatch")

    set_result: RetainedUnitPackageSetResult | None = None
    unit_results = ()
    result_shards = ()
    if result_ref is not None:
        set_result_doc = _read_bounded_json(store, result_ref, limits.max_index_bytes)
        set_result = RetainedUnitPackageSetResult.from_dict(set_result_doc)
        if set_result.identity.uri != result_ref.identity:
            raise ValueError("html.tree.unit.set-result-identity-mismatch")
        if (
            set_result.max_descriptor_bytes > limits.max_descriptor_bytes
            or set_result.max_descriptor_total_bytes > limits.max_descriptor_total_bytes
            or set_result.max_index_bytes > limits.max_index_bytes
            or set_result.max_metadata_memory_bytes > limits.max_metadata_memory_bytes
        ):
            raise ValueError("html.tree.unit.result-read-policy-exceeded")
        loaded_shards = []
        collected = []
        seen_definitions: set[str] = set()
        total_shard_bytes = 0
        for shard_ref in set_result.shards:
            total_shard_bytes += shard_ref.size
            if total_shard_bytes > limits.max_descriptor_total_bytes:
                raise ValueError("html.tree.unit.result-read-policy-exceeded")
            shard_doc = _read_bounded_json(
                store, shard_ref, set_result.max_descriptor_bytes
            )
            shard = RetainedUnitPackageResultShard.from_dict(shard_doc)
            loaded_shards.append(shard)
            for row in shard.results:
                key = row.definition_identity.uri
                if key in seen_definitions:
                    raise ValueError("html.tree.unit.duplicate-unit-result")
                seen_definitions.add(key)
                collected.append(row)
        if len(collected) != set_result.unit_count:
            raise ValueError("html.tree.unit.partial-package-results-refused")
        collected.sort(key=lambda item: item.definition_identity.uri)
        unit_results = tuple(collected)
        result_shards = tuple(loaded_shards)

    link_proof = (
        None
        if link_proof_ref is None
        else _read_bounded_json(store, link_proof_ref, limits.max_descriptor_bytes)
    )
    operator_record = (
        None
        if operator_ref is None
        else _read_bounded_json(store, operator_ref, limits.max_index_bytes)
    )

    join = HtmlTreeUnitPackageJoin(
        graph=graph,
        set_plan=set_plan,
        set_result=set_result,
        unit_results=unit_results,
        link_proof=link_proof,
        operator_record=operator_record,
        result_shards=result_shards,
    )
    join.require_tree(tree)
    if expected_status is not None and join.status != expected_status:
        raise ValueError("html.tree.unit.join-status-mismatch")
    return join


def reopen_staged_html_tree_unit_join(
    manifest_ref: BlobRef,
    tree: ComposedNativeTree,
    request: HtmlTreeRenderRequest,
    store: FileSystemCAS,
) -> HtmlTreeUnitPackageJoin | None:
    """Reopen the verified unit join from a staged generation manifest, if present."""
    manifest = _read_bounded_json(store, manifest_ref, request.limits.max_index_bytes)
    if "unit_join" not in manifest:
        return None
    join_ref = BlobRef.from_dict(manifest["unit_join"])
    return read_html_tree_unit_package_join(
        tree, store, join_ref, limits=request.limits
    )


def retain_html_tree_unit_package_join(
    unit_join: HtmlTreeUnitPackageJoin,
    retain_metadata,
) -> BlobRef:
    """Persist the complete #235 metadata closure through a bounded metadata writer."""
    if not isinstance(unit_join, HtmlTreeUnitPackageJoin):
        raise TypeError("html.tree.unit.typed-unit-join-required")
    graph = unit_join.graph
    expected_graph_shards = tuple(
        ref for kind in graph.index.COUNT_FIELDS for ref in getattr(graph.index, kind)
    )
    for shard, expected in zip(graph.shards, expected_graph_shards, strict=True):
        if retain_metadata(canonical_json_bytes(shard.to_dict())) != expected:
            raise ValueError("html.tree.unit.retained-graph-shard-mismatch")
    graph_index_ref = retain_metadata(
        canonical_json_bytes(graph.index.to_dict()), index=True
    )
    if graph_index_ref.identity != graph.identity.uri:
        raise ValueError("html.tree.unit.retained-graph-index-mismatch")
    set_plan_ref = retain_metadata(
        canonical_json_bytes(unit_join.set_plan.to_dict()), index=True
    )
    if set_plan_ref.identity != unit_join.set_plan.identity.uri:
        raise ValueError("html.tree.unit.retained-set-plan-mismatch")

    result_index_ref = None
    if unit_join.set_result is not None:
        for shard, expected in zip(
            unit_join.result_shards, unit_join.set_result.shards, strict=True
        ):
            if retain_metadata(canonical_json_bytes(shard.to_dict())) != expected:
                raise ValueError("html.tree.unit.retained-result-shard-mismatch")
        result_index_ref = retain_metadata(
            canonical_json_bytes(unit_join.set_result.to_dict()), index=True
        )
        if result_index_ref.identity != unit_join.set_result.identity.uri:
            raise ValueError("html.tree.unit.retained-set-result-mismatch")

    link_proof_ref = (
        None
        if unit_join.link_proof is None
        else retain_metadata(canonical_json_bytes(unit_join.link_proof))
    )
    operator_ref = (
        None
        if unit_join.operator_record is None
        else retain_metadata(
            canonical_json_bytes(unit_join.operator_record), index=True
        )
    )
    descriptor = unit_join.descriptor(
        graph_index=graph_index_ref,
        set_plan=set_plan_ref,
        result_index=result_index_ref,
        link_proof=link_proof_ref,
        operator_record=operator_ref,
    )
    return retain_metadata(canonical_json_bytes(descriptor), index=True)


def project_html_tree_unit_cards(
    tree: ComposedNativeTree,
    request: HtmlTreeRenderRequest,
    unit_join: HtmlTreeUnitPackageJoin,
    *,
    retain,
    used_pages: int,
):
    """Project #235 unit ownership, dependency edges, and status into pure records."""
    unit_join.require_tree(tree)
    policy = request.limits
    partition = unit_join.graph.partition
    source_identity = tree.identity.uri
    request_identity = request.identity.uri

    definitions = {item.identity.uri: item for item in partition.definitions}
    unit_name_by_id = {uri: item.unit_name for uri, item in definitions.items()}
    result_by_unit = unit_join.unit_result_map()

    alias_targets = {item.path: item.target for item in tree.aliases}
    owner_by_path: dict[str, str] = {}
    members_by_unit: dict[str, list[dict[str, object]]] = {
        uri: [] for uri in definitions
    }
    directories_by_unit: dict[str, set[str]] = {uri: set() for uri in definitions}
    units_by_directory: dict[str, set[str]] = {".": set()}
    for directory in tree.directories:
        units_by_directory[directory] = set()

    for ownership in partition.ownership:
        unit_uri = ownership.unit_identity.uri
        owner_by_path[ownership.path] = unit_uri
        directory = (
            ownership.path
            if ownership.kind == "empty-directory"
            else PurePosixPath(ownership.path).parent.as_posix()
        )
        directories_by_unit[unit_uri].add(directory)
        units_by_directory[directory].add(unit_uri)
        members_by_unit[unit_uri].append(
            {
                "coordinate": ownership.path,
                "kind": ownership.kind,
                "directory": directory,
                "target": alias_targets.get(ownership.path),
            }
        )

    outbound: dict[str, list[dict[str, object]]] = {uri: [] for uri in definitions}
    inbound: dict[str, list[dict[str, object]]] = {uri: [] for uri in definitions}
    for dep in partition.dependencies:
        src = dep.source_unit_identity.uri
        dst = dep.target_unit_identity.uri
        outbound[src].append(
            {
                "unit_identity": dst,
                "unit_name": unit_name_by_id[dst],
                "kind": dep.kind,
                "target_identity": dep.target_identity.uri,
                "required_abi": dep.required_abi,
                "required_version": dep.required_version,
            }
        )
        inbound[dst].append(
            {
                "unit_identity": src,
                "unit_name": unit_name_by_id[src],
                "kind": dep.kind,
                "target_identity": dep.target_identity.uri,
                "required_abi": dep.required_abi,
                "required_version": dep.required_version,
            }
        )

    status_dict = unit_join.status.to_dict()
    unit_entries: list[dict[str, object]] = []
    unit_card_pages = 0

    for definition in partition.definitions:
        uri = definition.identity.uri
        member_rows = sorted(
            members_by_unit[uri], key=lambda item: str(item["coordinate"])
        )
        owned_dirs = sorted(directories_by_unit[uri])
        group_count = math.ceil(len(member_rows) / policy.max_children_per_group)
        card_page_count = max(1, math.ceil(group_count / policy.max_groups_per_page))
        if used_pages + unit_card_pages + card_page_count > policy.max_pages:
            raise ValueError("html.tree.page-count-policy-exceeded")
        unit_card_pages += card_page_count

        member_groups = []
        for start in range(0, len(member_rows), policy.max_children_per_group):
            member_groups.append(
                retain(
                    {
                        "schema": UNIT_MEMBER_GROUP_SCHEMA,
                        "unit_identity": uri,
                        "ordinal": len(member_groups),
                        "members": member_rows[
                            start : start + policy.max_children_per_group
                        ],
                    }
                )
            )

        unit_result = result_by_unit.get(uri)
        archive_info = (
            None
            if unit_result is None
            else {
                "unit_plan_identity": unit_result.unit_plan_identity.uri,
                "archive": unit_result.archive.to_dict(),
            }
        )
        card_record = {
            "schema": UNIT_CARD_SCHEMA,
            "unit_identity": uri,
            "unit_name": definition.unit_name,
            "component": definition.component.to_dict(),
            "provider": definition.provider,
            "abi": definition.abi,
            "version": definition.version,
            "source_identity": source_identity,
            "request_identity": request_identity,
            "graph_identity": unit_join.graph.identity.uri,
            "set_plan_identity": unit_join.set_plan.identity.uri,
            "provenance": {
                "retained_plan_identity": definition.retained_plan_identity.uri,
                "receipt_identity": definition.receipt_identity.uri,
                "component_lock_identity": definition.component_lock_identity.uri,
                "recipe_identity": definition.recipe_identity.uri,
                "target_identity": definition.target_identity.uri,
                "source_bom_identity": definition.source_bom_identity.uri,
                "resolved_bom_identity": definition.resolved_bom_identity.uri,
                "license_identity": definition.license_identity.uri,
                "payload_identity": definition.payload_identity.uri,
            },
            "owned_directories": owned_dirs,
            "member_count": len(member_rows),
            "page_count": card_page_count,
            "member_groups": [ref.to_dict() for ref in member_groups],
            "dependencies": sorted(
                outbound[uri],
                key=lambda row: (
                    str(row["unit_identity"]),
                    str(row["kind"]),
                    str(row["target_identity"]),
                ),
            ),
            "dependents": sorted(
                inbound[uri],
                key=lambda row: (
                    str(row["unit_identity"]),
                    str(row["kind"]),
                    str(row["target_identity"]),
                ),
            ),
            "status": status_dict,
            "result": archive_info,
        }
        card_ref = retain(card_record, index=True)
        unit_entries.append(
            {
                "unit_identity": uri,
                "unit_name": definition.unit_name,
                "component": definition.component.to_dict(),
                "provider": definition.provider,
                "abi": definition.abi,
                "version": definition.version,
                "member_count": len(member_rows),
                "dependency_count": len(outbound[uri]),
                "dependent_count": len(inbound[uri]),
                "page_count": card_page_count,
                "card": card_ref.to_dict(),
                "card_page_path": unit_card_page_path(uri, 0),
                "archive_bytes": None
                if unit_result is None
                else unit_result.archive.size,
                "archive_identity": None
                if unit_result is None
                else unit_result.archive.identity,
            }
        )

    units_per_index_page = policy.max_children_per_group * policy.max_groups_per_page
    index_page_count = max(1, math.ceil(len(unit_entries) / units_per_index_page))
    total_unit_pages = index_page_count + unit_card_pages
    if used_pages + total_unit_pages > policy.max_pages:
        raise ValueError("html.tree.page-count-policy-exceeded")

    summary_record = {
        "schema": UNIT_SUMMARY_SCHEMA,
        "source_identity": source_identity,
        "request_identity": request_identity,
        "graph_identity": unit_join.graph.identity.uri,
        "set_plan_identity": unit_join.set_plan.identity.uri,
        "set_result_identity": None
        if unit_join.set_result is None
        else unit_join.set_result.identity.uri,
        "unit_count": len(unit_entries),
        "ownership_count": unit_join.graph.index.ownership_count,
        "dependency_count": unit_join.graph.index.dependency_count,
        "index_page_count": index_page_count,
        "unit_page_count": total_unit_pages,
        "build_order": [item.uri for item in partition.build_order()],
        "verification_order": [item.uri for item in partition.verification_order()],
        "status": status_dict,
        "units": unit_entries,
    }
    summary_ref = retain(summary_record, index=True)
    sorted_units_by_dir = {
        directory: sorted(units) for directory, units in units_by_directory.items()
    }
    return (
        summary_ref,
        len(unit_entries),
        total_unit_pages,
        owner_by_path,
        sorted_units_by_dir,
        unit_name_by_id,
    )


def _format_bool(value: bool) -> str:
    return "yes" if value else "no"


def _status_summary_line(status: dict) -> str:
    archive_text = (
        "none"
        if status["archive_bytes"] is None
        else f"{status['archive_bytes']} bytes"
    )
    return (
        f"Package status: {status['state']} — "
        f"admitted: {_format_bool(status['admitted'])}, "
        f"native verified: {_format_bool(status['native_verified'])}, "
        f"archive bytes verified: {_format_bool(status['archive_bytes_verified'])}, "
        f"link complete: {_format_bool(status['link_complete'])}, "
        f"release authorized: {_format_bool(status['release_authorized'])}, "
        f"archive bytes: {archive_text}."
    )


def _format_component(component: dict) -> str:
    return f"{component['namespace']}::{component['name']}"


def emit_html_tree_unit_pages(
    projection,
    records: dict[str, bytes],
    limits: HtmlTreeLimits,
    generated_bytes: int,
    *,
    directory_page_path_fn,
    page_buffer_cls,
    inspect_cls,
    page_cls,
):
    """Yield Component-cards index and per-unit Component-card HTML pages."""
    summary_ref = projection.unit_summary
    if summary_ref is None:
        return
    summary = json.loads(records[summary_ref.identity])
    status = summary["status"]
    units = summary["units"]
    units_per_index_page = limits.max_children_per_group * limits.max_groups_per_page
    index_page_count = summary["index_page_count"]
    unit_name_by_id = {row["unit_identity"]: row["unit_name"] for row in units}

    for ordinal in range(index_page_count):
        path = unit_index_page_path(ordinal)
        buffer = page_buffer_cls(limits, generated_bytes)
        append = buffer.append
        link = buffer.link

        append(
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            "<title>Component package cards — Retained unit index</title>"
            f"<style>{_STYLE}</style></head><body><main><header>"
            "<h1>Component package cards</h1>"
            "<p>ADR 0052 per-unit package membership, dependency edges, and status</p>"
            "</header>"
            '<nav aria-label="Directory navigation">'
        )
        append(link(directory_page_path_fn("."), "Tree root"))
        if ordinal:
            append(link(unit_index_page_path(ordinal - 1), "Previous page"))
        if ordinal + 1 < index_page_count:
            append(link(unit_index_page_path(ordinal + 1), "Next page"))
        append(
            "</nav><p>"
            + escape(_status_summary_line(status))
            + "</p><dl>"
            + _definition("Units", str(summary["unit_count"]))
            + _definition("Owned paths", str(summary["ownership_count"]))
            + _definition("Dependency edges", str(summary["dependency_count"]))
            + _definition("Page", f"{ordinal + 1} of {index_page_count}")
            + _definition("Observed tree", summary["source_identity"])
            + _definition("Package graph", summary["graph_identity"])
            + _definition("Package set plan", summary["set_plan_identity"])
            + _definition(
                "Package set result",
                "not recorded"
                if summary["set_result_identity"] is None
                else summary["set_result_identity"],
            )
            + _definition(
                "Operator record",
                "none"
                if status["operator_schema"] is None
                else status["operator_schema"],
            )
            + _definition("Unit summary commitment", summary_ref.identity)
            + "</dl><section><h2>Component cards</h2><ul>"
        )
        start = ordinal * units_per_index_page
        for row in units[start : start + units_per_index_page]:
            card_link = link(row["card_page_path"], row["unit_name"])
            component_label = _format_component(row["component"])
            archive_detail = (
                "archive: not produced"
                if row["archive_identity"] is None
                else (
                    f"archive: {row['archive_bytes']} bytes ({row['archive_identity']})"
                )
            )
            append(
                f"<li><strong>{card_link}</strong> · "
                f"{escape(component_label)} · "
                f"{escape(row['provider'])} {escape(row['abi'])} "
                f"{escape(row['version'])}"
                f"<p>Members: {row['member_count']} · "
                f"Dependencies: {row['dependency_count']} · "
                f"Dependents: {row['dependent_count']} · "
                f"{escape(archive_detail)}</p>"
                f"<p><code>{escape(row['unit_identity'])}</code></p></li>"
            )
        append("</ul></section><section><h2>Build order</h2><ul>")
        for step, unit_uri in enumerate(summary["build_order"], start=1):
            append(
                f"<li><strong>{step}. "
                + link(unit_card_page_path(unit_uri, 0), unit_name_by_id[unit_uri])
                + f"</strong> · <code>{escape(unit_uri)}</code></li>"
            )
        append(
            "</ul></section><footer>Regenerable metadata view. "
            "This page grants no source, execution, admission or release authority."
            "</footer></main></body></html>\n"
        )
        content = b"".join(buffer.parts)
        parser = inspect_cls(buffer.links)
        parser.feed(content.decode("utf-8"))
        parser.close()
        if parser.doctypes != 1 or parser.stack or parser.styles != [_STYLE]:
            raise ValueError("html.tree.incomplete-or-foreign-page")
        generated_bytes += len(content)
        yield page_cls(
            path,
            ".",
            ordinal,
            summary_ref,
            content,
            page_kind="unit-index",
            unit_identity=None,
        )

    for row in units:
        card_ref = BlobRef.from_dict(row["card"])
        card = json.loads(records[card_ref.identity])
        unit_uri = card["unit_identity"]
        component_label = _format_component(card["component"])
        card_status = card["status"]
        groups = card["member_groups"]
        provenance = card["provenance"]
        result_info = card["result"]

        for ordinal in range(card["page_count"]):
            path = unit_card_page_path(unit_uri, ordinal)
            buffer = page_buffer_cls(limits, generated_bytes)
            append = buffer.append
            link = buffer.link

            append(
                '<!doctype html><html lang="en"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                f"<title>{escape(card['unit_name'])} — Component package card</title>"
                f"<style>{_STYLE}</style></head><body><main><header>"
                f"<h1>{escape(card['unit_name'])}</h1>"
                f"<p>Component package card · {escape(component_label)}</p></header>"
                '<nav aria-label="Directory navigation">'
            )
            append(link(directory_page_path_fn("."), "Tree root"))
            append(link(unit_index_page_path(0), "Component cards"))
            if ordinal:
                append(
                    link(unit_card_page_path(unit_uri, ordinal - 1), "Previous page")
                )
            if ordinal + 1 < card["page_count"]:
                append(link(unit_card_page_path(unit_uri, ordinal + 1), "Next page"))
            archive_summary = (
                "not produced"
                if result_info is None
                else (
                    f"{BlobRef.from_dict(result_info['archive']).identity} "
                    f"({result_info['archive']['size']} bytes, "
                    f"{result_info['archive']['media_type']})"
                )
            )
            append(
                "</nav><p>"
                + escape(_status_summary_line(card_status))
                + "</p><dl>"
                + _definition("Unit identity", unit_uri)
                + _definition("Component", component_label)
                + _definition("Provider", card["provider"])
                + _definition("ABI", card["abi"])
                + _definition("Version", card["version"])
                + _definition("Owned members", str(card["member_count"]))
                + _definition("Page", f"{ordinal + 1} of {card['page_count']}")
                + _definition("Package state", card_status["state"])
                + _definition("Admitted", _format_bool(card_status["admitted"]))
                + _definition(
                    "Native verified", _format_bool(card_status["native_verified"])
                )
                + _definition(
                    "Archive bytes verified",
                    _format_bool(card_status["archive_bytes_verified"]),
                )
                + _definition(
                    "Link complete", _format_bool(card_status["link_complete"])
                )
                + _definition(
                    "Release authorized",
                    _format_bool(card_status["release_authorized"]),
                )
                + _definition("Archive", archive_summary)
                + _definition("Observed tree", card["source_identity"])
                + _definition("Package graph", card["graph_identity"])
                + _definition("Package set plan", card["set_plan_identity"])
                + _definition("Retained plan", provenance["retained_plan_identity"])
                + _definition("Retained receipt", provenance["receipt_identity"])
                + _definition("Payload identity", provenance["payload_identity"])
                + _definition("Card commitment", card_ref.identity)
                + "</dl><section><h2>Owned directories</h2><ul>"
            )
            for directory in card["owned_directories"]:
                append(
                    "<li><strong>"
                    + link(directory_page_path_fn(directory), directory)
                    + "</strong></li>"
                )
            append("</ul></section><section><h2>Dependencies</h2><ul>")
            if card["dependencies"]:
                for edge in card["dependencies"]:
                    abi_label = edge["required_abi"] or "any"
                    ver_label = edge["required_version"] or "any"
                    append(
                        "<li><strong>"
                        + link(
                            unit_card_page_path(edge["unit_identity"], 0),
                            edge["unit_name"],
                        )
                        + f"</strong> · {escape(edge['kind'])} · "
                        f"ABI {escape(abi_label)} · "
                        f"version {escape(ver_label)}"
                        f"<p><code>{escape(edge['unit_identity'])}</code></p></li>"
                    )
            else:
                append("<li>No outbound package dependencies.</li>")
            append("</ul></section><section><h2>Dependents</h2><ul>")
            if card["dependents"]:
                for edge in card["dependents"]:
                    abi_label = edge["required_abi"] or "any"
                    ver_label = edge["required_version"] or "any"
                    append(
                        "<li><strong>"
                        + link(
                            unit_card_page_path(edge["unit_identity"], 0),
                            edge["unit_name"],
                        )
                        + f"</strong> · {escape(edge['kind'])} · "
                        f"ABI {escape(abi_label)} · "
                        f"version {escape(ver_label)}"
                        f"<p><code>{escape(edge['unit_identity'])}</code></p></li>"
                    )
            else:
                append("<li>No dependent units.</li>")
            append("</ul></section><section><h2>Owned members</h2><ul>")
            start = ordinal * limits.max_groups_per_page
            for group_value in groups[start : start + limits.max_groups_per_page]:
                group_ref = BlobRef.from_dict(group_value)
                group = json.loads(records[group_ref.identity])
                for member in group["members"]:
                    dir_link = link(
                        directory_page_path_fn(member["directory"]), member["directory"]
                    )
                    target = (
                        ""
                        if member["target"] is None
                        else "<p>Target: <code>"
                        + escape(member["target"])
                        + "</code></p>"
                    )
                    append(
                        f"<li><strong><code>{escape(member['coordinate'])}</code></strong>"
                        f" · {escape(member['kind'])} · directory {dir_link}"
                        + target
                        + "</li>"
                    )
            append(
                "</ul></section><footer>Regenerable metadata view. "
                "This page grants no source, execution, admission or release authority."
                "</footer></main></body></html>\n"
            )
            content = b"".join(buffer.parts)
            parser = inspect_cls(buffer.links)
            parser.feed(content.decode("utf-8"))
            parser.close()
            if parser.doctypes != 1 or parser.stack or parser.styles != [_STYLE]:
                raise ValueError("html.tree.incomplete-or-foreign-page")
            generated_bytes += len(content)
            yield page_cls(
                path,
                ".",
                ordinal,
                card_ref,
                content,
                page_kind="unit-card",
                unit_identity=unit_uri,
            )


__all__ = [
    "emit_html_tree_unit_pages",
    "project_html_tree_unit_cards",
    "read_html_tree_unit_package_join",
    "reopen_staged_html_tree_unit_join",
    "retain_html_tree_unit_package_join",
    "unit_card_page_path",
    "unit_index_page_path",
]
