"""Critical tests for #279 x #235 Retained Tree Explorer x Per-Unit Package join."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from literate_ai.adapters.freebsd_packaging import FreeBsdPkgToolBinding
from literate_ai.adapters.html_tree_emitter import (
    directory_page_path,
    emit_html_tree_pages,
)
from literate_ai.adapters.html_tree_generation import stage_html_tree_generation
from literate_ai.adapters.html_tree_generation_check import (
    verify_staged_html_tree_generation,
)
from literate_ai.adapters.html_tree_projection import project_html_tree
from literate_ai.adapters.html_tree_unit_cards import (
    read_html_tree_unit_package_join,
    unit_card_page_path,
    unit_index_page_path,
)
from literate_ai.adapters.native_tree_shards import (
    prepare_native_tree,
    retain_native_tree,
)
from literate_ai.adapters.retained_unit_graphs import (
    prepare_retained_unit_graph,
    retain_retained_unit_graph,
)
from literate_ai.adapters.retained_unit_results import retain_retained_unit_results
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.html_tree_unit_cards import (
    LEGACY_AGGREGATE_PACKAGE_PLAN_SCHEMA,
    UNIT_LINK_PROOF_SCHEMA,
    UNIT_PACKAGE_EXECUTION_SCHEMA,
    UNIT_PACKAGE_INSPECTION_SCHEMA,
    HtmlTreeUnitJoinSelection,
    HtmlTreeUnitPackageJoin,
    HtmlTreeUnitPackageStatus,
)
from literate_ai.contracts.html_trees import (
    HtmlTreeRenderRequest,
    HtmlTreeViewDeclaration,
)
from literate_ai.contracts.identity import (
    ComponentCoordinate,
    canonical_identity,
)
from literate_ai.contracts.native_sdk_trees import NativeSdkAlias, NativeSdkTree
from literate_ai.contracts.native_sdks import NativeSdkFile
from literate_ai.contracts.retained_project import RetainedProjectLimits
from literate_ai.contracts.retained_unit_packages import (
    RetainedUnitDependency,
    RetainedUnitOwnership,
    RetainedUnitPackageDefinition,
    RetainedUnitPackageSetPlan,
)
from literate_ai.contracts.retained_unit_partition import RetainedUnitPartition
from literate_ai.schema_catalog import schema_catalog_root
from literate_ai.storage import FileSystemCAS, StorageError
from tests.support.fixtures_retained_unit_archives import (
    archive_assertion,
    composed_fixture,
)


def _v2_registry() -> Registry:
    documents = [
        json.loads(path.read_bytes())
        for version in ("v1", "v2")
        for path in schema_catalog_root(version).glob("*.schema.json")
    ]
    return Registry().with_resources(
        (document["$id"], Resource.from_contents(document)) for document in documents
    )


def _request(
    *,
    max_pages: int = 128,
    max_children_per_group: int = 4,
    max_groups_per_page: int = 2,
) -> HtmlTreeRenderRequest:
    return HtmlTreeViewDeclaration.from_dict(
        {
            "schema": "literate-ai/retained-tree-html-declaration@1",
            "request_id": "join-test",
            "source_root": ".",
            "output_root": "out",
            "renderer": "renderer://literate-ai/information-cards/1.0.0",
            "case_sensitive": False,
            "limits": {
                "schema": "literate-ai/retained-tree-html-limits@1",
                "source": {
                    "max_entries": 500,
                    "max_file_bytes": 65536,
                    "max_total_bytes": 16 * 1024**2,
                },
                "max_descriptor_bytes": 8 * 1024**2,
                "max_descriptor_total_bytes": 512 * 1024**2,
                "max_index_bytes": 2 * 1024**2,
                "max_metadata_memory_bytes": 1024**3,
                "max_depth": 16,
                "max_children_per_group": max_children_per_group,
                "max_groups_per_page": max_groups_per_page,
                "max_pages": max_pages,
                "max_page_bytes": 65536,
                "max_total_generated_bytes": 8 * 1024**2,
                "max_retained_generation_bytes": 16 * 1024**2,
            },
        }
    ).resolve(canonical_identity({"fixture": "renderer"}))


def _make_sample_fixture(store: FileSystemCAS):
    blob = store.put_bytes(b"#!/bin/sh\necho cc\n")
    raw_tree = NativeSdkTree(
        directories=("bin", "empty"),
        files=(NativeSdkFile("bin/cc", blob, True),),
        aliases=(
            NativeSdkAlias("bin/compiler", "bin/cc", "hardlink"),
            NativeSdkAlias("public", "bin/cc", "symlink"),
        ),
    )
    pkg_tool = FreeBsdPkgToolBinding(
        Path("/unavailable/pkg"),
        "2" * 64,
        "2.1.0",
        "FreeBSD:14:amd64",
        "freebsd:14:x86:64",
    )
    projection, definitions = composed_fixture(raw_tree, store, pkg_tool)
    return projection, definitions


def _make_link_proof(projection) -> dict:
    first = projection.graph.partition.definitions[0]
    return {
        "schema": UNIT_LINK_PROOF_SCHEMA,
        "authority_mode": "retained-project",
        "retained_plan_identity": first.retained_plan_identity.uri,
        "retained_receipt_identity": first.receipt_identity.uri,
        "completed_run_identity": canonical_identity({"fixture": "completed-run"}).uri,
        "output_manifest_identity": canonical_identity(
            {"fixture": "output-manifest"}
        ).uri,
        "payload_manifest_identity": canonical_identity(
            {"fixture": "payload-manifest"}
        ).uri,
        "graph_identity": projection.graph.identity.uri,
        "tree_identity": projection.graph.tree.identity.uri,
        "set_plan_identity": projection.set_plan.identity.uri,
        "provider_policy_identity": projection.set_plan.provider_policy_identity.uri,
        "packager_identity": projection.set_plan.packager_identity.uri,
        "tool_identity": projection.set_plan.tool_identity.uri,
        "target_identity": projection.set_plan.target_identity.uri,
        "unit_count": projection.graph.index.unit_count,
        "ownership_count": projection.graph.index.ownership_count,
        "dependency_count": projection.graph.index.dependency_count,
        "sdk_final_check_identity": None,
        "link_complete": True,
        "release_authorized": False,
    }


def _make_results(projection, store: FileSystemCAS):
    unit_results = tuple(
        archive_assertion(projection, definition.identity, store)
        for definition in projection.graph.partition.definitions
    )
    result_index_ref = retain_retained_unit_results(
        projection,
        unit_results,
        store,
        max_descriptor_bytes=16384,
        max_descriptor_total_bytes=65536,
        max_index_bytes=16384,
        max_metadata_memory_bytes=1024**2,
    )
    from literate_ai.contracts.retained_unit_results import (
        RetainedUnitPackageSetResult,
    )

    set_result = RetainedUnitPackageSetResult.from_dict(
        json.loads(store.get_bytes(result_index_ref))
    )
    return set_result, result_index_ref, unit_results


def _make_inspection(
    projection,
    *,
    operation: str,
    result_index_ref: BlobRef | None = None,
    archive_bytes: int | None = None,
) -> dict:
    first = projection.graph.partition.definitions[0]
    record = {
        "schema": UNIT_PACKAGE_INSPECTION_SCHEMA,
        "operation": operation,
        "authority_mode": "retained-project",
        "admitted": False,
        "native_verified": False,
        "release_authorized": False,
        "retained_receipt_identity": first.receipt_identity.uri,
        "policy_identity": canonical_identity({"fixture": "policy"}).uri,
        "native_tool_observations_identity": canonical_identity(
            {"fixture": "tools"}
        ).uri,
        "set_plan_identity": projection.set_plan.identity.uri,
        "set_plan": projection.set_plan.to_dict(),
        "tree_index": projection.graph.tree.index.to_dict(),
        "graph_index": projection.graph.index.to_dict(),
    }
    if operation == "inspect":
        assert result_index_ref is not None and archive_bytes is not None
        record["result_index"] = result_index_ref.to_dict()
        record["archive_bytes"] = archive_bytes
        record["archive_bytes_verified"] = True
    return record


def _make_execution(
    projection,
    store: FileSystemCAS,
    *,
    result_index_ref: BlobRef,
    archive_bytes: int,
    link_proof: dict,
) -> tuple[dict, BlobRef]:
    first = projection.graph.partition.definitions[0]
    link_proof_ref = store.put_manifest(link_proof, media_type="application/json")
    exec_req_ref = store.put_manifest(
        {"fixture": "execution-request"}, media_type="application/json"
    )
    planning_ref = store.put_manifest(
        {"fixture": "planning-evidence"}, media_type="application/json"
    )
    record = {
        "schema": UNIT_PACKAGE_EXECUTION_SCHEMA,
        "authority_mode": "retained-project",
        "authorization_identity": canonical_identity({"fixture": "auth"}).uri,
        "execution_request": exec_req_ref.to_dict(),
        "retained_plan_identity": first.retained_plan_identity.uri,
        "retained_receipt_identity": first.receipt_identity.uri,
        "planning_evidence": planning_ref.to_dict(),
        "link_proof": link_proof_ref.to_dict(),
        "set_plan_identity": projection.set_plan.identity.uri,
        "result_index": result_index_ref.to_dict(),
        "archive_bytes": archive_bytes,
        "unit_count": projection.graph.index.unit_count,
        "custody_root": "/var/db/litai-custody",
        "workspace": "/var/db/litai-workspace",
        "admitted": True,
        "native_verified": True,
        "release_authorized": False,
        "worker_health": None,
        "worker_health_polls": [],
    }
    return record, link_proof_ref


class HtmlTreeUnitCardsTests(unittest.TestCase):
    def test_valid_joins_cover_all_status_states_and_validate_schemas(self):
        registry = _v2_registry()
        with tempfile.TemporaryDirectory() as temporary:
            store = FileSystemCAS(Path(temporary) / "cas")
            projection, definitions = _make_sample_fixture(store)
            set_result, result_ref, unit_results = _make_results(projection, store)
            link_proof = _make_link_proof(projection)
            plan_inspection = _make_inspection(projection, operation="plan")
            archive_inspection = _make_inspection(
                projection,
                operation="inspect",
                result_index_ref=result_ref,
                archive_bytes=set_result.archive_bytes,
            )
            execution, _link_ref = _make_execution(
                projection,
                store,
                result_index_ref=result_ref,
                archive_bytes=set_result.archive_bytes,
                link_proof=link_proof,
            )

            cases = [
                (
                    "planned",
                    HtmlTreeUnitPackageJoin(
                        projection.graph,
                        projection.set_plan,
                        operator_record=plan_inspection,
                    ),
                    HtmlTreeUnitPackageStatus(
                        state="planned",
                        operator_schema=UNIT_PACKAGE_INSPECTION_SCHEMA,
                        admitted=False,
                        native_verified=False,
                        archive_bytes_verified=False,
                        link_complete=False,
                        release_authorized=False,
                        archive_bytes=None,
                    ),
                ),
                (
                    "result-recorded",
                    HtmlTreeUnitPackageJoin(
                        projection.graph,
                        projection.set_plan,
                        set_result=set_result,
                        unit_results=unit_results,
                    ),
                    HtmlTreeUnitPackageStatus(
                        state="result-recorded",
                        operator_schema=None,
                        admitted=False,
                        native_verified=False,
                        archive_bytes_verified=False,
                        link_complete=False,
                        release_authorized=False,
                        archive_bytes=set_result.archive_bytes,
                    ),
                ),
                (
                    "inspected",
                    HtmlTreeUnitPackageJoin(
                        projection.graph,
                        projection.set_plan,
                        set_result=set_result,
                        unit_results=unit_results,
                        operator_record=archive_inspection,
                    ),
                    HtmlTreeUnitPackageStatus(
                        state="inspected",
                        operator_schema=UNIT_PACKAGE_INSPECTION_SCHEMA,
                        admitted=False,
                        native_verified=False,
                        archive_bytes_verified=True,
                        link_complete=False,
                        release_authorized=False,
                        archive_bytes=set_result.archive_bytes,
                    ),
                ),
                (
                    "executed-verified",
                    HtmlTreeUnitPackageJoin(
                        projection.graph,
                        projection.set_plan,
                        set_result=set_result,
                        unit_results=unit_results,
                        link_proof=link_proof,
                        operator_record=execution,
                    ),
                    HtmlTreeUnitPackageStatus(
                        state="executed-verified",
                        operator_schema=UNIT_PACKAGE_EXECUTION_SCHEMA,
                        admitted=True,
                        native_verified=True,
                        archive_bytes_verified=True,
                        link_complete=True,
                        release_authorized=False,
                        archive_bytes=set_result.archive_bytes,
                    ),
                ),
            ]

            request = _request()
            tree = projection.graph.tree
            for label, join, expected_status in cases:
                with self.subTest(state=label):
                    self.assertEqual(join.status, expected_status)
                    projected = project_html_tree(tree, request, unit_join=join)
                    self.assertIsNotNone(projected.unit_summary)
                    self.assertEqual(projected.unit_count, 2)
                    self.assertGreaterEqual(projected.unit_page_count, 3)

                    # Validate every projected JSON record against v2 JSON schemas.
                    for _ref, raw in projected.records:
                        document = json.loads(raw)
                        Draft202012Validator(
                            {"$ref": document["schema"]}, registry=registry
                        ).validate(document)

                    # Deterministic byte-for-byte HTML output.
                    first_pages = list(
                        emit_html_tree_pages(tree, request, unit_join=join)
                    )
                    second_pages = list(
                        emit_html_tree_pages(tree, request, unit_join=join)
                    )
                    self.assertEqual(first_pages, second_pages)
                    self.assertEqual(len(first_pages), projected.page_count)

                    by_path = {page.path: page for page in first_pages}
                    self.assertIn(unit_index_page_path(0), by_path)
                    physical_id = definitions["physical"].identity.uri
                    aliases_id = definitions["aliases"].identity.uri
                    self.assertIn(unit_card_page_path(physical_id, 0), by_path)
                    self.assertIn(unit_card_page_path(aliases_id, 0), by_path)

                    index_html = by_path[unit_index_page_path(0)].content.decode()
                    self.assertIn(f"Package status: {label}", index_html)
                    self.assertIn("fixture::physical", index_html)
                    self.assertIn("fixture::aliases", index_html)
                    self.assertIn(physical_id, index_html)
                    self.assertIn(aliases_id, index_html)

                    aliases_html = by_path[
                        unit_card_page_path(aliases_id, 0)
                    ].content.decode()
                    self.assertIn("tree-link", aliases_html)
                    self.assertIn(unit_card_page_path(physical_id, 0), aliases_html)
                    self.assertIn("bin/compiler", aliases_html)
                    self.assertIn("public", aliases_html)

                    physical_html = by_path[
                        unit_card_page_path(physical_id, 0)
                    ].content.decode()
                    self.assertIn("bin/cc", physical_html)
                    self.assertIn("empty", physical_html)
                    self.assertIn(unit_card_page_path(aliases_id, 0), physical_html)

                    # Directory page links to Component cards index & owning unit.
                    bin_html = by_path[directory_page_path("bin")].content.decode()
                    self.assertIn(unit_index_page_path(0), bin_html)
                    self.assertIn(unit_card_page_path(physical_id, 0), bin_html)
                    self.assertIn(unit_card_page_path(aliases_id, 0), bin_html)

                    # Stage and replay-verify the complete CAS closure.
                    gen_store = FileSystemCAS(Path(temporary) / f"gen-{label}")
                    staged = stage_html_tree_generation(
                        tree, request, gen_store, unit_join=join
                    )
                    self.assertEqual(staged.unit_summary, projected.unit_summary)
                    self.assertEqual(staged.unit_count, 2)
                    self.assertEqual(staged.unit_status, expected_status)
                    manifest = json.loads(gen_store.get_bytes(staged.manifest))
                    Draft202012Validator(
                        {"$ref": "literate-ai/retained-tree-html-generation@1"},
                        registry=registry,
                    ).validate(manifest)
                    join_descriptor = json.loads(
                        gen_store.get_bytes(BlobRef.from_dict(manifest["unit_join"]))
                    )
                    Draft202012Validator(
                        {"$ref": "literate-ai/retained-tree-html-unit-join@1"},
                        registry=registry,
                    ).validate(join_descriptor)
                    verified = verify_staged_html_tree_generation(
                        staged.manifest, request, gen_store
                    )
                    self.assertEqual(verified, staged)

    def test_multi_edge_dependency_types_build_input_and_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = FileSystemCAS(Path(temporary) / "cas")
            b1 = store.put_bytes(b"libcore\n")
            b2 = store.put_bytes(b"libmid\n")
            b3 = store.put_bytes(b"appbin\n")
            limits = RetainedProjectLimits(500, 65536, 16 * 1024**2)
            tree = prepare_native_tree(
                ("bin", "lib"),
                (
                    NativeSdkFile("bin/app", b3, True),
                    NativeSdkFile("lib/libcore.a", b1, False),
                    NativeSdkFile("lib/libmid.so", b2, True),
                ),
                (),
                limits=limits,
            )
            tree_ref = retain_native_tree(tree, store)
            shared_ids = {
                field: canonical_identity({"shared": field})
                for field in RetainedUnitPackageDefinition.IDENTITY_FIELDS
            }
            shared_ids["payload_identity"] = tree.identity
            defs = {}
            for name in ("core", "mid", "app"):
                params = store.put_manifest(
                    {"unit": name}, media_type="application/json"
                )
                ids = {
                    **shared_ids,
                    "component_authoring_identity": canonical_identity({"auth": name}),
                    "component_lock_identity": canonical_identity({"lock": name}),
                    "request_identity": canonical_identity({"req": name}),
                }
                defs[name] = RetainedUnitPackageDefinition(
                    name,
                    ComponentCoordinate("demo", name),
                    **ids,
                    provider_parameters=params,
                    abi="FreeBSD:14:amd64",
                    version="2.0",
                )
            selected = tuple(sorted(defs.values(), key=lambda d: d.identity.uri))
            partition = RetainedUnitPartition(
                tree,
                selected,
                (
                    RetainedUnitOwnership("bin/app", "file", defs["app"].identity),
                    RetainedUnitOwnership(
                        "lib/libcore.a", "file", defs["core"].identity
                    ),
                    RetainedUnitOwnership(
                        "lib/libmid.so", "file", defs["mid"].identity
                    ),
                ),
                tuple(
                    sorted(
                        (
                            RetainedUnitDependency(
                                defs["mid"].identity,
                                defs["core"].identity,
                                "build-input",
                                defs["core"].target_identity,
                                required_abi="FreeBSD:14:amd64",
                                required_version="2.0",
                            ),
                            RetainedUnitDependency(
                                defs["app"].identity,
                                defs["mid"].identity,
                                "runtime",
                                defs["mid"].target_identity,
                                required_abi="FreeBSD:14:amd64",
                                required_version="2.0",
                            ),
                        ),
                        key=lambda edge: (
                            edge.source_unit_identity.uri,
                            edge.target_unit_identity.uri,
                            edge.kind,
                        ),
                    )
                ),
                limits,
                10,
                20,
                65536,
            )
            graph = prepare_retained_unit_graph(partition, tree_ref)
            graph_ref = retain_retained_unit_graph(graph, store)
            first = selected[0]
            set_plan = RetainedUnitPackageSetPlan(
                first.retained_plan_identity,
                first.receipt_identity,
                first.target_identity,
                graph_ref,
                tree_ref,
                canonical_identity({"policy": 1}),
                canonical_identity({"packager": 1}),
                canonical_identity({"tools": 1}),
                1,
                1024**2,
                1024**2,
                1024**2,
                2 * 1024**2,
            )
            join = HtmlTreeUnitPackageJoin(graph, set_plan)
            pages = {
                page.path: page.content.decode()
                for page in emit_html_tree_pages(tree, _request(), unit_join=join)
            }
            mid_html = pages[unit_card_page_path(defs["mid"].identity.uri, 0)]
            app_html = pages[unit_card_page_path(defs["app"].identity.uri, 0)]
            core_html = pages[unit_card_page_path(defs["core"].identity.uri, 0)]
            self.assertIn("build-input", mid_html)
            self.assertIn("version 2.0", mid_html)
            self.assertIn("runtime", app_html)
            self.assertIn("runtime", mid_html)
            self.assertIn("build-input", core_html)

    def test_fail_closed_rejects_legacy_aggregate_partial_and_mismatched_artifacts(
        self,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            store = FileSystemCAS(Path(temporary) / "cas")
            projection, definitions = _make_sample_fixture(store)
            set_result, result_ref, unit_results = _make_results(projection, store)
            link_proof = _make_link_proof(projection)
            execution, _ = _make_execution(
                projection,
                store,
                result_index_ref=result_ref,
                archive_bytes=set_result.archive_bytes,
                link_proof=link_proof,
            )
            tree = projection.graph.tree

            # 1. Explicit refusal of legacy aggregate package plans.
            legacy = {"schema": LEGACY_AGGREGATE_PACKAGE_PLAN_SCHEMA, "units": []}
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.legacy-aggregate-plan-refused"
            ):
                HtmlTreeUnitPackageJoin(projection.graph, legacy)
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.legacy-aggregate-plan-refused"
            ):
                HtmlTreeUnitPackageJoin(
                    projection.graph, projection.set_plan, operator_record=legacy
                )
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.legacy-aggregate-plan-refused"
            ):
                HtmlTreeUnitJoinSelection.from_dict(legacy)
            legacy_ref = store.put_manifest(legacy, media_type="application/json")
            graph_ref = retain_retained_unit_graph(projection.graph, store)
            selection_with_legacy = HtmlTreeUnitJoinSelection(
                graph_index=graph_ref,
                set_plan=legacy_ref,
                per_unit_limits=projection.graph.index.per_unit_limits,
                max_units=10,
                max_dependencies=20,
                max_metadata_bytes=65536,
            )
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.legacy-aggregate-plan-refused"
            ):
                read_html_tree_unit_package_join(
                    tree, store, selection_with_legacy, limits=_request().limits
                )

            # 2. Partial package results refused.
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.partial-package-results-refused"
            ):
                HtmlTreeUnitPackageJoin(
                    projection.graph,
                    projection.set_plan,
                    set_result=set_result,
                    unit_results=unit_results[:1],
                )
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.partial-package-results-refused"
            ):
                HtmlTreeUnitPackageJoin(
                    projection.graph,
                    projection.set_plan,
                    set_result=None,
                    unit_results=unit_results,
                )

            # 3. Execution without link proof or with tampered archive bytes refused.
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.execution-requires-results-and-link-proof"
            ):
                HtmlTreeUnitPackageJoin(
                    projection.graph,
                    projection.set_plan,
                    set_result=set_result,
                    unit_results=unit_results,
                    link_proof=None,
                    operator_record=execution,
                )
            bad_exec = dict(execution, archive_bytes=set_result.archive_bytes + 1)
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.execution-binding-mismatch"
            ):
                HtmlTreeUnitPackageJoin(
                    projection.graph,
                    projection.set_plan,
                    set_result=set_result,
                    unit_results=unit_results,
                    link_proof=link_proof,
                    operator_record=bad_exec,
                )

            # 4. Plan inspection with result fields or release_authorized=True refused.
            bad_plan_insp = _make_inspection(projection, operation="plan")
            bad_plan_insp["archive_bytes"] = 12
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.plan-inspection-unexpected-result-fields"
            ):
                HtmlTreeUnitPackageJoin(
                    projection.graph,
                    projection.set_plan,
                    operator_record=bad_plan_insp,
                )
            bad_link = dict(link_proof, release_authorized=True)
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.link-proof-binding-mismatch"
            ):
                HtmlTreeUnitPackageJoin(
                    projection.graph, projection.set_plan, link_proof=bad_link
                )

            # 5. Mismatched explored tree refused.
            other_blob = store.put_bytes(b"different content\n")
            other_tree = prepare_native_tree(
                (),
                (NativeSdkFile("other.txt", other_blob, False),),
                (),
                limits=RetainedProjectLimits(500, 65536, 16 * 1024**2),
            )
            valid_join = HtmlTreeUnitPackageJoin(projection.graph, projection.set_plan)
            with self.assertRaisesRegex(
                ValueError, "html.tree.unit.tree-identity-mismatch"
            ):
                project_html_tree(other_tree, _request(), unit_join=valid_join)

            # 6. Tampered staged metadata in CAS fails replay check.
            gen_store = FileSystemCAS(Path(temporary) / "tamper-gen")
            staged = stage_html_tree_generation(
                tree, _request(), gen_store, unit_join=valid_join
            )
            manifest = json.loads(gen_store.get_bytes(staged.manifest))
            unit_join_ref = BlobRef.from_dict(manifest["unit_join"])
            blob_path = (
                gen_store.blob_root / unit_join_ref.digest[:2] / unit_join_ref.digest
            )
            blob_path.chmod(0o600)
            blob_path.write_bytes(b"{}")
            with self.assertRaises((ValueError, StorageError)):
                verify_staged_html_tree_generation(
                    staged.manifest, _request(), gen_store
                )

            # 7. Tight max_pages budget refuses rather than truncating Component cards.
            with self.assertRaisesRegex(
                ValueError, "html.tree.page-count-policy-exceeded"
            ):
                project_html_tree(tree, _request(max_pages=2), unit_join=valid_join)

    def test_backward_compatibility_without_unit_join_is_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = FileSystemCAS(Path(temporary) / "cas")
            projection, _ = _make_sample_fixture(store)
            tree = projection.graph.tree
            request = _request()

            projected = project_html_tree(tree, request)
            self.assertIsNone(projected.unit_summary)
            self.assertEqual(projected.unit_count, 0)
            self.assertEqual(projected.unit_page_count, 0)
            for _ref, raw in projected.records:
                doc = json.loads(raw)
                self.assertNotIn("unit_summary", doc)
                self.assertNotIn("owning_units", doc)
                if doc["schema"] == "literate-ai/retained-tree-html-child-group@1":
                    for child in doc["children"]:
                        self.assertNotIn("owner_unit_identity", child)

            pages = list(emit_html_tree_pages(tree, request))
            self.assertTrue(all(page.page_kind == "directory" for page in pages))
            for page in pages:
                html_text = page.content.decode()
                self.assertNotIn("u-index-0.html", html_text)
                self.assertIn(
                    "A directory is not an admitted Component or package.", html_text
                )

            gen_store = FileSystemCAS(Path(temporary) / "gen-legacy")
            staged = stage_html_tree_generation(tree, request, gen_store)
            self.assertIsNone(staged.unit_summary)
            self.assertEqual(staged.unit_count, 0)
            manifest = json.loads(gen_store.get_bytes(staged.manifest))
            self.assertNotIn("unit_join", manifest)
            self.assertNotIn("unit_summary", manifest)
            self.assertEqual(
                verify_staged_html_tree_generation(staged.manifest, request, gen_store),
                staged,
            )


if __name__ == "__main__":
    unittest.main()
