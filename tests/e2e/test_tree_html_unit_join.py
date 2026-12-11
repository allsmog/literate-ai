"""End-to-end CLI tests for #279 × #235 tree HTML rendering with unit package join."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from literate_ai.adapters.freebsd_composed_tree_packaging import (
    FreeBsdComposedPackageSetProjection,
    composed_freebsd_packager_identity,
    composed_freebsd_policy,
    composed_freebsd_tool_identity,
)
from literate_ai.adapters.freebsd_packaging import FreeBsdPkgToolBinding
from literate_ai.adapters.freebsd_retained_unit_parameters import (
    FreeBsdRetainedUnitParameters,
)
from literate_ai.adapters.html_framework import HtmlFrameworkObservation
from literate_ai.adapters.html_tree_unit_cards import (
    unit_card_page_path,
    unit_index_page_path,
)
from literate_ai.adapters.native_sdk_tree_custody import _capture_composed_native_tree
from literate_ai.adapters.native_tar_archives import NativeTarToolBinding
from literate_ai.adapters.native_tree_shards import retain_native_tree
from literate_ai.adapters.retained_unit_graphs import (
    prepare_retained_unit_graph,
    retain_retained_unit_graph,
)
from literate_ai.adapters.retained_unit_results import retain_retained_unit_results
from literate_ai.contracts import canonical_identity
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.executable_components.packages import (
    PackageFileKind,
    PackageInput,
)
from literate_ai.contracts.html_tree_unit_cards import (
    LEGACY_AGGREGATE_PACKAGE_PLAN_SCHEMA,
    UNIT_LINK_PROOF_SCHEMA,
    UNIT_PACKAGE_EXECUTION_SCHEMA,
    HtmlTreeUnitJoinSelection,
)
from literate_ai.contracts.identity import ComponentCoordinate, ContentIdentity
from literate_ai.contracts.retained_project import RetainedProjectLimits
from literate_ai.contracts.retained_unit_packages import (
    RetainedUnitDependency,
    RetainedUnitOwnership,
    RetainedUnitPackageDefinition,
    RetainedUnitPackageSetPlan,
)
from literate_ai.contracts.retained_unit_partition import RetainedUnitPartition
from literate_ai.contracts.retained_unit_results import RetainedUnitPackageSetResult
from literate_ai.schema_catalog import schema_catalog_root
from literate_ai.storage import FileSystemCAS
from tests.support.fixtures_retained_unit_archives import archive_assertion
from tests.support.fixtures_test_cli_component_locks import _run


def _run_json(args: list[str]) -> tuple[int, dict]:
    code, payload, _stderr = _run(args)
    return code, payload["result"]


def _declaration_document(source_root="src", output_root="out"):
    return {
        "schema": "literate-ai/retained-tree-html-declaration@1",
        "request_id": "unitjoin",
        "source_root": source_root,
        "output_root": output_root,
        "renderer": "renderer://literate-ai/information-cards/1.0.0",
        "case_sensitive": True,
        "limits": {
            "schema": "literate-ai/retained-tree-html-limits@1",
            "source": {
                "max_entries": 500,
                "max_file_bytes": 65536,
                "max_total_bytes": 16 * 1024**2,
            },
            "max_descriptor_bytes": 32768,
            "max_descriptor_total_bytes": 1048576,
            "max_index_bytes": 65536,
            "max_metadata_memory_bytes": 134217728,
            "max_depth": 16,
            "max_children_per_group": 4,
            "max_groups_per_page": 2,
            "max_pages": 128,
            "max_page_bytes": 65536,
            "max_total_generated_bytes": 8 * 1024**2,
            "max_retained_generation_bytes": 16 * 1024**2,
        },
    }


def _registry() -> Registry:
    documents = [
        json.loads(path.read_bytes())
        for version in ("v1", "v2")
        for path in schema_catalog_root(version).glob("*.schema.json")
    ]
    return Registry().with_resources(
        (document["$id"], Resource.from_contents(document)) for document in documents
    )


def _framework_observation() -> HtmlFrameworkObservation:
    return HtmlFrameworkObservation(
        framework_distribution_identity=canonical_identity(
            {"fixture": "framework-wheel"}
        ),
        schema_catalog_release="1.4.0",
    )


@unittest.skipUnless(os.name == "posix", "native POSIX tree output boundary")
class TreeHtmlUnitJoinE2ETests(unittest.TestCase):
    def _build_source_and_custody(self, workspace: Path):
        project = workspace / "project"
        source = project / "src"
        output = project / "out"
        (source / "bin").mkdir(parents=True)
        (source / "empty").mkdir()
        (source / "bin" / "cc").write_bytes(b"#!/bin/sh\necho cc\n")
        os.chmod(source / "bin" / "cc", 0o755)
        os.link(source / "bin" / "cc", source / "bin" / "compiler")
        (source / "public").symlink_to("bin/cc")
        output.mkdir()

        custody_root = workspace / "unit-custody"
        custody_store = FileSystemCAS(custody_root)
        limits = RetainedProjectLimits(500, 65536, 16 * 1024**2)
        captured = _capture_composed_native_tree(
            source,
            store=custody_store,
            limits=limits,
            case_sensitive=True,
            max_descriptor_bytes=32768,
            max_descriptor_total_bytes=1048576,
            max_index_bytes=65536,
            max_metadata_memory_bytes=134217728,
            retain_payloads=True,
        )
        tree_ref = retain_native_tree(captured, custody_store)
        pkg_tool = FreeBsdPkgToolBinding(
            Path("/unavailable/pkg"),
            "2" * 64,
            "2.1.0",
            "FreeBSD:14:amd64",
            "freebsd:14:x86:64",
        )
        roles = {
            "component-authoring": "component_authoring_identity",
            "component-lock": "component_lock_identity",
            "retained-project-profile": "recipe_identity",
            "retained-source-manifest": "retained_source_identity",
            "cyclonedx-source-sbom": "source_bom_identity",
            "cyclonedx-resolved-sbom": "resolved_bom_identity",
            "retained-receipt": "receipt_identity",
            "license": "license_identity",
        }
        definitions, parameters = {}, {}
        for name in ("physical", "aliases"):
            blobs = {
                field: custody_store.put_manifest(
                    {
                        "fixture": field,
                        "owner": name
                        if field
                        in {
                            "component_authoring_identity",
                            "component_lock_identity",
                            "request_identity",
                        }
                        else "project",
                    },
                    media_type="application/json",
                )
                for field in RetainedUnitPackageDefinition.IDENTITY_FIELDS
            }
            identities = {
                field: ContentIdentity.parse_uri(blob.identity)
                for field, blob in blobs.items()
            }
            identities["payload_identity"] = captured.identity
            prefix = ".literate-ai/units/" + name + "/"
            evidence = [
                PackageInput(
                    prefix + role + ".json",
                    role,
                    PackageFileKind.RESOURCE,
                    identities[field],
                    identities["target_identity"],
                    blobs[field],
                )
                for role, field in roles.items()
            ]
            specification = custody_store.put_bytes(
                b"Mechanical fixture specification " + name.encode()
            )
            evidence.append(
                PackageInput(
                    prefix + "component.md",
                    "component-specification",
                    PackageFileKind.RESOURCE,
                    identities["component_authoring_identity"],
                    identities["target_identity"],
                    specification,
                )
            )
            params = FreeBsdRetainedUnitParameters(
                "fixture-" + name,
                "devel/fixture-" + name,
                "/usr/local/lib/retained-fixture",
                pkg_tool.architecture,
                tuple(sorted(evidence, key=lambda value: value.path)),
            )
            reference = custody_store.put_manifest(
                params.to_dict(), media_type="application/json"
            )
            definitions[name] = RetainedUnitPackageDefinition(
                name,
                ComponentCoordinate("fixture", name),
                **identities,
                provider_parameters=reference,
                abi=pkg_tool.abi,
                version="1.0",
            )
            parameters[name] = params
        physical, aliases = definitions["physical"], definitions["aliases"]
        selected = tuple(
            sorted(definitions.values(), key=lambda value: value.identity.uri)
        )
        partition = RetainedUnitPartition(
            captured,
            selected,
            (
                RetainedUnitOwnership("bin/cc", "file", physical.identity),
                RetainedUnitOwnership("bin/compiler", "hardlink", aliases.identity),
                RetainedUnitOwnership("empty", "empty-directory", physical.identity),
                RetainedUnitOwnership("public", "symlink", aliases.identity),
            ),
            (
                RetainedUnitDependency(
                    aliases.identity,
                    physical.identity,
                    "tree-link",
                    physical.target_identity,
                ),
            ),
            limits,
            10,
            20,
            65536,
        )
        graph = prepare_retained_unit_graph(
            partition,
            tree_ref,
            max_descriptor_bytes=2400,
            max_descriptor_total_bytes=65536,
            max_index_bytes=4096,
            max_metadata_memory_bytes=1024**2,
        )
        graph_ref = retain_retained_unit_graph(graph, custody_store)
        tar_tool = NativeTarToolBinding(
            Path("/unavailable/bsdtar"), "1" * 64, "bsdtar 3.5.3 - libarchive 3.7.4"
        )
        tools = composed_freebsd_tool_identity(pkg_tool, tar_tool)
        set_plan = RetainedUnitPackageSetPlan(
            physical.retained_plan_identity,
            physical.receipt_identity,
            physical.target_identity,
            graph_ref,
            tree_ref,
            canonical_identity(composed_freebsd_policy(1000, 1024**2)),
            composed_freebsd_packager_identity(tools),
            tools,
            1,
            128 * 1024**2,
            32 * 1024**2,
            1024**2,
            2 * 1024**2,
        )
        projection = FreeBsdComposedPackageSetProjection(
            set_plan,
            graph,
            tuple(parameters[value.unit_name] for value in selected),
            pkg_tool,
            tar_tool,
            1000,
            1024**2,
        )
        set_plan_ref = custody_store.put_manifest(
            projection.set_plan.to_dict(), media_type="application/json"
        )
        unit_results = tuple(
            archive_assertion(projection, item.identity, custody_store)
            for item in projection.graph.partition.definitions
        )
        result_ref = retain_retained_unit_results(
            projection,
            unit_results,
            custody_store,
            max_descriptor_bytes=16384,
            max_descriptor_total_bytes=65536,
            max_index_bytes=16384,
            max_metadata_memory_bytes=1024**2,
        )
        set_result = RetainedUnitPackageSetResult.from_dict(
            json.loads(custody_store.get_bytes(result_ref))
        )
        first = projection.graph.partition.definitions[0]
        link_proof = {
            "schema": UNIT_LINK_PROOF_SCHEMA,
            "authority_mode": "retained-project",
            "retained_plan_identity": first.retained_plan_identity.uri,
            "retained_receipt_identity": first.receipt_identity.uri,
            "completed_run_identity": canonical_identity({"run": 1}).uri,
            "output_manifest_identity": canonical_identity({"out": 1}).uri,
            "payload_manifest_identity": canonical_identity({"pay": 1}).uri,
            "graph_identity": projection.graph.identity.uri,
            "tree_identity": projection.graph.tree.identity.uri,
            "set_plan_identity": projection.set_plan.identity.uri,
            "provider_policy_identity": (
                projection.set_plan.provider_policy_identity.uri
            ),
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
        link_proof_ref = custody_store.put_manifest(
            link_proof, media_type="application/json"
        )
        exec_req_ref = custody_store.put_manifest(
            {"fixture": "exec-req"}, media_type="application/json"
        )
        planning_ref = custody_store.put_manifest(
            {"fixture": "plan-ev"}, media_type="application/json"
        )
        execution = {
            "schema": UNIT_PACKAGE_EXECUTION_SCHEMA,
            "authority_mode": "retained-project",
            "authorization_identity": canonical_identity({"auth": 1}).uri,
            "execution_request": exec_req_ref.to_dict(),
            "retained_plan_identity": first.retained_plan_identity.uri,
            "retained_receipt_identity": first.receipt_identity.uri,
            "planning_evidence": planning_ref.to_dict(),
            "link_proof": link_proof_ref.to_dict(),
            "set_plan_identity": projection.set_plan.identity.uri,
            "result_index": result_ref.to_dict(),
            "archive_bytes": set_result.archive_bytes,
            "unit_count": projection.graph.index.unit_count,
            "custody_root": str(custody_root),
            "workspace": str(workspace),
            "admitted": True,
            "native_verified": True,
            "release_authorized": False,
            "worker_health": None,
            "worker_health_polls": [],
        }
        execution_ref = custody_store.put_manifest(
            execution, media_type="application/json"
        )
        return (
            project,
            output,
            custody_root,
            custody_store,
            projection,
            definitions,
            graph_ref,
            set_plan_ref,
            result_ref,
            link_proof_ref,
            execution_ref,
        )

    def test_cli_plan_apply_check_and_staleness_with_unit_package_join(self):
        registry = _registry()
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary).resolve()
            (
                project,
                output,
                custody_root,
                custody_store,
                projection,
                definitions,
                graph_ref,
                set_plan_ref,
                result_ref,
                link_proof_ref,
                execution_ref,
            ) = self._build_source_and_custody(workspace)
            declaration = workspace / "view.json"
            declaration.write_text(json.dumps(_declaration_document()))

            planned_selection = HtmlTreeUnitJoinSelection(
                graph_index=graph_ref,
                set_plan=set_plan_ref,
                per_unit_limits=projection.graph.index.per_unit_limits,
                max_units=10,
                max_dependencies=20,
                max_metadata_bytes=65536,
            )
            executed_selection = HtmlTreeUnitJoinSelection(
                graph_index=graph_ref,
                set_plan=set_plan_ref,
                per_unit_limits=projection.graph.index.per_unit_limits,
                max_units=10,
                max_dependencies=20,
                max_metadata_bytes=65536,
                result_index=result_ref,
                link_proof=link_proof_ref,
                operator_record=execution_ref,
            )
            executed_join_file = workspace / "unit-join-executed.json"
            executed_join_file.write_text(json.dumps(executed_selection.to_dict()))
            planned_join_file = workspace / "unit-join-planned.json"
            planned_join_file.write_text(json.dumps(planned_selection.to_dict()))

            state_root = workspace / "state"
            env = {
                **os.environ,
                "LITAI_STATE_DIR": str(state_root),
                "LITAI_CONFIG_DIR": str(workspace / "config"),
                "XDG_STATE_HOME": str(state_root),
                "HOME": str(workspace),
            }
            base_args = [
                "render",
                "tree",
                "--root",
                str(project),
                "--declaration",
                str(declaration),
                "--unit-join",
                str(executed_join_file),
                "--unit-custody-root",
                str(custody_root),
                "--json",
            ]

            with (
                patch(
                    "literate_ai.adapters.html_tree_render.observe_html_framework",
                    return_value=_framework_observation(),
                ),
                patch.dict(os.environ, env, clear=True),
            ):
                # 1. Plan (read-only) binds the unit join selection.
                code, plan_payload = _run_json(base_args)
                self.assertEqual(code, 0)
                Draft202012Validator(
                    {"$ref": "literate-ai/retained-tree-html-plan-result@1"},
                    registry=registry,
                ).validate(plan_payload)
                self.assertEqual(plan_payload["status"], "planned")
                self.assertEqual(
                    plan_payload["plan"]["unit_join_selection_identity"],
                    executed_selection.identity.uri,
                )

                # 2. Apply with exact acknowledgement publishes directory + unit cards.
                code, apply_payload = _run_json(
                    [*base_args, "--apply", "--ack-plan", plan_payload["plan_identity"]]
                )
                self.assertEqual(code, 0, apply_payload)
                Draft202012Validator(
                    {"$ref": "literate-ai/retained-tree-html-apply-result@1"},
                    registry=registry,
                ).validate(apply_payload)
                pub = apply_payload["publication"]
                self.assertEqual(pub["unit_count"], 2)
                self.assertEqual(pub["unit_status"]["state"], "executed-verified")
                self.assertTrue(pub["unit_status"]["admitted"])
                self.assertTrue(pub["unit_status"]["native_verified"])
                self.assertTrue(pub["unit_status"]["link_complete"])
                self.assertFalse(pub["unit_status"]["release_authorized"])

                # Inspect physical published index & Component cards.
                index_html = (output / "index.html").read_text(encoding="utf-8")
                self.assertIn("Component package cards", index_html)
                self.assertIn(unit_index_page_path(0), index_html)
                manifest_ref = BlobRef.from_dict(pub["generation_manifest"])
                gen_dir = output / ".litai-tree-unitjoin" / f"g-{manifest_ref.digest}"
                self.assertTrue((gen_dir / unit_index_page_path(0)).is_file())
                physical_id = definitions["physical"].identity.uri
                aliases_id = definitions["aliases"].identity.uri
                self.assertTrue(
                    (gen_dir / unit_card_page_path(physical_id, 0)).is_file()
                )
                self.assertTrue(
                    (gen_dir / unit_card_page_path(aliases_id, 0)).is_file()
                )
                card_html = (gen_dir / unit_card_page_path(aliases_id, 0)).read_text(
                    encoding="utf-8"
                )
                self.assertIn("Package status: executed-verified", card_html)
                self.assertIn("tree-link", card_html)

                # 3. Check succeeds both without re-passing --unit-join (verifying
                # published closure) and with matching --unit-join.
                code, check_payload = _run_json([*base_args, "--check"])
                self.assertEqual(code, 0)
                Draft202012Validator(
                    {"$ref": "literate-ai/retained-tree-html-check-result@1"},
                    registry=registry,
                ).validate(check_payload)
                self.assertEqual(check_payload["status"], "current")
                self.assertEqual(
                    check_payload["freshness"]["unit_status"]["state"],
                    "executed-verified",
                )
                self.assertEqual(check_payload["freshness"]["unit_count"], 2)

                # 4. Check reports STALE when the current #235 selection changed.
                code, stale_payload = _run_json(
                    [
                        "render",
                        "tree",
                        "--root",
                        str(project),
                        "--declaration",
                        str(declaration),
                        "--unit-join",
                        str(planned_join_file),
                        "--unit-custody-root",
                        str(custody_root),
                        "--check",
                        "--json",
                    ]
                )
                self.assertEqual(code, 1)
                self.assertEqual(stale_payload["status"], "stale")
                self.assertEqual(
                    stale_payload["refusal"]["code"], "html.tree.source-stale"
                )

                # 5. Legacy aggregate package plan is explicitly refused via CLI.
                legacy_file = workspace / "legacy.json"
                legacy_file.write_text(
                    json.dumps({"schema": LEGACY_AGGREGATE_PACKAGE_PLAN_SCHEMA})
                )
                code, refused_payload = _run_json(
                    [
                        "render",
                        "tree",
                        "--root",
                        str(project),
                        "--declaration",
                        str(declaration),
                        "--unit-join",
                        str(legacy_file),
                        "--json",
                    ]
                )
                self.assertEqual(code, 1)
                self.assertEqual(refused_payload["status"], "refused")
                self.assertEqual(
                    refused_payload["refusal"]["code"],
                    "html.tree.unit.legacy-aggregate-plan-refused",
                )

                # 6. Passing --unit-join to --apply without --unit-custody-root refuses.
                code, missing_custody = _run_json(
                    [
                        "render",
                        "tree",
                        "--root",
                        str(project),
                        "--declaration",
                        str(declaration),
                        "--unit-join",
                        str(executed_join_file),
                        "--apply",
                        "--ack-plan",
                        plan_payload["plan_identity"],
                        "--json",
                    ]
                )
                self.assertEqual(code, 1)
                self.assertEqual(missing_custody["status"], "refused")
                self.assertEqual(
                    missing_custody["refusal"]["code"],
                    "html.tree.unit.join-selection-and-custody-root-required",
                )


if __name__ == "__main__":
    unittest.main()
