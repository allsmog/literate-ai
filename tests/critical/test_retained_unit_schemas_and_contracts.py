"""Comprehensive ADR 0052 schema, codec, partition, DAG, projection and shard tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from literate_ai.adapters.freebsd_composed_tree_packaging import (
    composed_freebsd_policy,
)
from literate_ai.adapters.freebsd_packaging import FreeBsdPkgToolBinding
from literate_ai.adapters.native_tar_archives import NativeTarToolBinding
from literate_ai.adapters.native_tree_shards import (
    prepare_native_tree,
    retain_native_tree,
)
from literate_ai.adapters.retained_unit_graphs import (
    prepare_retained_unit_graph,
    read_retained_unit_graph,
    retain_retained_unit_graph,
)
from literate_ai.adapters.retained_unit_results import (
    read_retained_unit_results,
    retain_retained_unit_results,
)
from literate_ai.adapters.retained_unit_tool_observations import (
    parse_retained_unit_tool_observations,
    retained_unit_tool_observations,
)
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.composed_tree_packages import ComposedTreePackageProjection
from literate_ai.contracts.executable_components.packages import (
    PackagedFile,
    PackageFileKind,
    PackageInput,
)
from literate_ai.contracts.identity import (
    ComponentCoordinate,
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.contracts.native_sdk_trees import NativeSdkAlias, NativeSdkTree
from literate_ai.contracts.native_sdks import NativeSdkFile
from literate_ai.contracts.retained_project import RetainedProjectLimits
from literate_ai.contracts.retained_project_package import (
    RetainedProjectPackagePlan,
    RetainedProjectPackageResult,
)
from literate_ai.contracts.retained_unit_graphs import (
    RetainedUnitGraphIndex,
    RetainedUnitGraphShard,
)
from literate_ai.contracts.retained_unit_packages import (
    RetainedUnitDependency,
    RetainedUnitOwnership,
    RetainedUnitPackageDefinition,
    RetainedUnitPackagePlan,
    RetainedUnitPackageResult,
    RetainedUnitPackageSetPlan,
)
from literate_ai.contracts.retained_unit_partition import RetainedUnitPartition
from literate_ai.contracts.retained_unit_policy import RetainedUnitPackagePolicy
from literate_ai.contracts.retained_unit_requests import (
    RetainedUnitDependencyRequest,
    RetainedUnitPackageRequest,
)
from literate_ai.contracts.retained_unit_results import (
    RetainedUnitPackageResultShard,
    RetainedUnitPackageSetResult,
)
from literate_ai.contracts.tree_packages import PackageTreeInput, TreePackagePlan
from literate_ai.storage.cas import BlobIntegrityError, FileSystemCAS
from tests.support.fixtures_retained_unit_archives import (
    archive_assertion,
    composed_fixture,
)

SCHEMAS_ROOT = Path(__file__).resolve().parents[2] / "schemas"


def _load_schema_registry() -> tuple[Registry, dict[str, dict]]:
    registry = Registry()
    by_id: dict[str, dict] = {}

    def collect(doc, reg):
        if isinstance(doc, dict):
            if "$id" in doc:
                by_id[doc["$id"]] = doc
                reg = reg.with_resource(
                    doc["$id"],
                    Resource.from_contents(doc, default_specification=DRAFT202012),
                )
            for value in doc.values():
                reg = collect(value, reg)
        elif isinstance(doc, list):
            for value in doc:
                reg = collect(value, reg)
        return reg

    for version in ("v1", "v2"):
        for path in sorted((SCHEMAS_ROOT / version).glob("*.schema.json")):
            registry = collect(json.loads(path.read_text(encoding="utf-8")), registry)
    return registry, by_id


def _sha(label: str) -> ContentIdentity:
    return canonical_identity({"fixture": label})


def _make_definition(
    name: str,
    payload_identity: ContentIdentity,
    store: FileSystemCAS,
    *,
    abi: str = "FreeBSD:14:amd64",
    version: str = "1.0",
    target_identity: ContentIdentity | None = None,
    retained_plan_identity: ContentIdentity | None = None,
) -> RetainedUnitPackageDefinition:
    params_ref = store.put_manifest(
        {"fixture_params": name}, media_type="application/json"
    )
    return RetainedUnitPackageDefinition(
        unit_name=name,
        component=ComponentCoordinate("fixture", name),
        request_identity=_sha(f"request:{name}"),
        retained_plan_identity=retained_plan_identity or _sha("retained-plan"),
        receipt_identity=_sha("receipt"),
        retained_source_identity=_sha("retained-source"),
        payload_identity=payload_identity,
        component_authoring_identity=_sha(f"authoring:{name}"),
        component_lock_identity=_sha(f"lock:{name}"),
        recipe_identity=_sha("recipe"),
        target_identity=target_identity or _sha("target"),
        source_bom_identity=_sha("source-bom"),
        resolved_bom_identity=_sha("resolved-bom"),
        license_identity=_sha(f"license:{name}"),
        provider_revision=_sha("provider-pkg"),
        provider_parameters=params_ref,
        abi=abi,
        version=version,
    )


class RetainedUnitSchemaAndCodecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.registry, cls.schemas = _load_schema_registry()

    def _assert_schema_valid(self, schema_id: str, instance: dict) -> None:
        self.assertIn(schema_id, self.schemas)
        validator = Draft202012Validator(
            self.schemas[schema_id], registry=self.registry
        )
        errors = list(validator.iter_errors(instance))
        self.assertEqual(
            errors,
            [],
            f"{schema_id} validation failed: {[e.message for e in errors[:5]]}",
        )

    def _assert_schema_invalid(self, schema_id: str, instance: dict) -> None:
        validator = Draft202012Validator(
            self.schemas[schema_id], registry=self.registry
        )
        self.assertTrue(
            list(validator.iter_errors(instance)),
            f"{schema_id} unexpectedly accepted invalid payload",
        )

    def test_all_registered_adr0052_schemas_validate_and_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = FileSystemCAS(Path(tmp) / "cas")
            pkg_tool = FreeBsdPkgToolBinding(
                Path("/unavailable/pkg"),
                "a" * 64,
                "2.1.0",
                "FreeBSD:14:amd64",
                "freebsd:14:x86:64",
            )
            tar_tool = NativeTarToolBinding(
                Path("/unavailable/bsdtar"),
                "1" * 64,
                "bsdtar 3.5.3 - libarchive 3.7.4",
            )
            cc_blob = store.put_bytes(b"#!/bin/sh\necho cc\n")
            tree = prepare_native_tree(
                ("bin", "empty"),
                (NativeSdkFile("bin/cc", cc_blob, True),),
                (
                    NativeSdkAlias("bin/compiler", "bin/cc", "hardlink"),
                    NativeSdkAlias("public", "bin/cc", "symlink"),
                ),
                limits=RetainedProjectLimits(500, 65536, 16 * 1024**2),
            )
            projection, definitions = composed_fixture(tree, store, pkg_tool)
            physical = definitions["physical"]
            aliases = definitions["aliases"]

            # 1. Definition
            def_doc = physical.to_dict()
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-definition@1", def_doc
            )
            self.assertEqual(RetainedUnitPackageDefinition.from_dict(def_doc), physical)
            self.assertEqual(
                RetainedUnitPackageDefinition.from_dict(def_doc).identity,
                physical.identity,
            )
            self._assert_schema_invalid(
                "literate-ai/retained-unit-package-definition@1",
                {**def_doc, "release_authorized": True},
            )
            with self.assertRaisesRegex(ValueError, "original-authority-required"):
                RetainedUnitPackageDefinition.from_dict(
                    {**def_doc, "release_authorized": True}
                )

            # 2. Graph shards (definitions, ownership, dependencies) & 3. Graph index
            for ref in (
                *projection.graph.index.definitions,
                *projection.graph.index.ownership,
                *projection.graph.index.dependencies,
            ):
                shard_doc = json.loads(store.get_bytes(ref))
                self._assert_schema_valid(
                    "literate-ai/retained-unit-package-graph-shard@1", shard_doc
                )
                roundtripped = RetainedUnitGraphShard.from_dict(shard_doc)
                self.assertEqual(roundtripped.to_dict(), shard_doc)
            index_doc = projection.graph.index.to_dict()
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-graph-index@1", index_doc
            )
            self.assertEqual(
                RetainedUnitGraphIndex.from_dict(index_doc), projection.graph.index
            )

            # 4. Unit plan & 5. Set plan
            unit_plan = projection.unit_plan(physical.identity)
            unit_plan_doc = unit_plan.to_dict()
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-plan@1", unit_plan_doc
            )
            self.assertEqual(
                RetainedUnitPackagePlan.from_dict(unit_plan_doc), unit_plan
            )
            self.assertEqual(
                RetainedUnitPackagePlan.from_dict(unit_plan_doc).identity,
                unit_plan.identity,
            )
            set_plan_doc = projection.set_plan.to_dict()
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-set-plan@1", set_plan_doc
            )
            self.assertEqual(
                RetainedUnitPackageSetPlan.from_dict(set_plan_doc), projection.set_plan
            )
            self.assertEqual(
                RetainedUnitPackageSetPlan.from_dict(set_plan_doc).identity,
                projection.set_plan.identity,
            )

            # 6. Request
            request = RetainedUnitPackageRequest(
                unit_name="aliases",
                package="fixture-aliases",
                origin="devel/fixture-aliases",
                version="1.0",
                prefix="/usr/local/lib/retained-fixture",
                license_path="LICENSE",
                whole_payload=False,
                output_prefixes=("bin/compiler", "public"),
                dependencies=(
                    RetainedUnitDependencyRequest(
                        "physical",
                        "runtime",
                        required_abi="FreeBSD:14:amd64",
                        required_version="1.0",
                    ),
                    RetainedUnitDependencyRequest("physical", "tree-link"),
                ),
            )
            req_doc = request.to_dict()
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-request@1", req_doc
            )
            self.assertEqual(RetainedUnitPackageRequest.from_dict(req_doc), request)

            # 7. Unit result, 8. Result shard, 9. Set result
            res_phys = archive_assertion(projection, physical.identity, store)
            res_alias = archive_assertion(projection, aliases.identity, store)
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-result@1", res_phys.to_dict()
            )
            self.assertEqual(
                RetainedUnitPackageResult.from_dict(res_phys.to_dict()), res_phys
            )
            ordered = tuple(
                res_phys if u == physical.identity else res_alias
                for u in projection.graph.partition.verification_order()
            )
            set_result_ref = retain_retained_unit_results(projection, ordered, store)
            set_result_doc = json.loads(store.get_bytes(set_result_ref))
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-set-result@1", set_result_doc
            )
            set_result = RetainedUnitPackageSetResult.from_dict(set_result_doc)
            self.assertEqual(set_result.to_dict(), set_result_doc)
            shard_doc = json.loads(store.get_bytes(set_result.shards[0]))
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-result-shard@1", shard_doc
            )
            self.assertEqual(
                RetainedUnitPackageResultShard.from_dict(shard_doc).to_dict(),
                shard_doc,
            )

            # 10-12. FreeBSD composed tree schemas
            self._assert_schema_valid(
                "literate-ai/freebsd-retained-unit-parameters@1",
                projection._parameters[physical.identity].to_dict(),
            )
            self._assert_schema_valid(
                "literate-ai/freebsd-composed-tree-policy@1",
                composed_freebsd_policy(1000, 1024**2),
            )
            self._assert_schema_valid(
                "literate-ai/freebsd-composed-tree-pkg-projection@1",
                projection.to_dict(),
            )

            # 13-14. Operator policy & native tool observations
            policy = RetainedUnitPackagePolicy(
                limits=RetainedProjectLimits(500, 65536, 16 * 1024**2),
                per_unit_limits=RetainedProjectLimits(500, 65536, 16 * 1024**2),
                max_units=10,
                max_dependencies=20,
                max_metadata_bytes=65536,
                max_staging_bytes=128 * 1024**2,
                max_transport_bytes=32 * 1024**2,
                max_archive_bytes=1024**2,
                max_total_archive_bytes=2 * 1024**2,
            )
            policy_doc = policy.to_dict()
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-policy@1", policy_doc
            )
            self.assertEqual(RetainedUnitPackagePolicy.from_dict(policy_doc), policy)
            tool_obs = retained_unit_tool_observations(pkg_tool, tar_tool)
            self._assert_schema_valid(
                "literate-ai/retained-unit-native-tool-observations@1", tool_obs
            )
            parsed_pkg, parsed_tar = parse_retained_unit_tool_observations(tool_obs)
            self.assertEqual(parsed_pkg.abi, pkg_tool.abi)
            self.assertEqual(parsed_tar.version, tar_tool.version)

            # 15-19. Operator evidence, inspection, link proof, and execution contracts.
            planning_ev = {
                "schema": "literate-ai/retained-unit-package-planning-evidence@1",
                "retained_receipt_identity": _sha("rcpt").uri,
                "source_observation": {
                    "schema": "literate-ai/retained-source-bom-observation@1",
                    "plan_identity": _sha("plan").uri,
                    "input_manifest_identity": _sha("in").uri,
                    "managed_graph_identity": _sha("mg").uri,
                    "source_bom_identity": _sha("sbom").uri,
                    "sdk_admitted": False,
                    "lifecycle_receipt": False,
                },
                "resolved_observation": {
                    "schema": "literate-ai/retained-resolved-bom-observation@1",
                    "source_observation_identity": _sha("so").uri,
                    "output_manifest_identity": _sha("out").uri,
                    "resolved_bom_identity": _sha("rbom").uri,
                    "tool_observation_identity": _sha("tool").uri,
                    "export_observation_identity": _sha("exp").uri,
                    "sdk_admitted": False,
                    "lifecycle_receipt": False,
                },
                "admitted": False,
                "release_authorized": False,
            }
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-planning-evidence@1", planning_ev
            )
            plan_inspection = {
                "schema": "literate-ai/retained-unit-package-inspection@1",
                "operation": "plan",
                "authority_mode": "retained-project",
                "admitted": False,
                "native_verified": False,
                "release_authorized": False,
                "retained_receipt_identity": _sha("rcpt").uri,
                "policy_identity": policy.identity.uri,
                "native_tool_observations_identity": canonical_identity(tool_obs).uri,
                "set_plan_identity": projection.set_plan.identity.uri,
                "set_plan": set_plan_doc,
                "tree_index": projection.graph.tree.index.to_dict(),
                "graph_index": index_doc,
                "unit_plan": unit_plan_doc,
            }
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-inspection@1", plan_inspection
            )
            inspect_output = {
                **plan_inspection,
                "operation": "inspect",
                "result_index": set_result_ref.to_dict(),
                "archive_bytes": set_result.archive_bytes,
                "archive_bytes_verified": True,
            }
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-inspection@1", inspect_output
            )
            # Plan operation MUST NOT carry archive_bytes_verified
            self._assert_schema_invalid(
                "literate-ai/retained-unit-package-inspection@1",
                {**plan_inspection, "archive_bytes_verified": True},
            )
            link_proof = {
                "schema": "literate-ai/retained-unit-link-proof@1",
                "authority_mode": "retained-project",
                "retained_plan_identity": _sha("plan").uri,
                "retained_receipt_identity": _sha("rcpt").uri,
                "completed_run_identity": _sha("run").uri,
                "output_manifest_identity": _sha("out").uri,
                "payload_manifest_identity": _sha("pay").uri,
                "graph_identity": projection.graph.identity.uri,
                "tree_identity": projection.graph.tree.identity.uri,
                "set_plan_identity": projection.set_plan.identity.uri,
                "provider_policy_identity": (
                    projection.set_plan.provider_policy_identity.uri
                ),
                "packager_identity": projection.set_plan.packager_identity.uri,
                "tool_identity": projection.set_plan.tool_identity.uri,
                "target_identity": projection.set_plan.target_identity.uri,
                "unit_count": 2,
                "ownership_count": 4,
                "dependency_count": 1,
                "sdk_final_check_identity": None,
                "link_complete": True,
                "release_authorized": False,
            }
            self._assert_schema_valid(
                "literate-ai/retained-unit-link-proof@1", link_proof
            )
            exec_plan = {
                "schema": "literate-ai/retained-unit-package-execution-plan@1",
                "request": {
                    "authority_mode": "retained-project",
                    "operation": "execute",
                    "retained_plan_identity": _sha("plan").uri,
                    "worker_selection_identity": _sha("worker").uri,
                    "policy_identity": policy.identity.uri,
                    "native_tool_observations_identity": canonical_identity(
                        tool_obs
                    ).uri,
                    "requires_host_execution_authorization": True,
                    "release_authorized": False,
                },
                "authorization_identity": _sha("auth").uri,
                "executed": False,
                "release_authorized": False,
            }
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-execution-plan@1", exec_plan
            )
            blob_ref = store.put_manifest({"ok": True}, media_type="application/json")
            execution_doc = {
                "schema": "literate-ai/retained-unit-package-execution@1",
                "authority_mode": "retained-project",
                "authorization_identity": _sha("auth").uri,
                "execution_request": blob_ref.to_dict(),
                "retained_plan_identity": _sha("plan").uri,
                "retained_receipt_identity": _sha("rcpt").uri,
                "planning_evidence": blob_ref.to_dict(),
                "link_proof": blob_ref.to_dict(),
                "set_plan_identity": projection.set_plan.identity.uri,
                "result_index": set_result_ref.to_dict(),
                "archive_bytes": set_result.archive_bytes,
                "unit_count": 2,
                "custody_root": "/tmp/cas",
                "workspace": "/tmp/ws",
                "admitted": True,
                "native_verified": True,
                "release_authorized": False,
                "worker_health": None,
                "worker_health_polls": [],
            }
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-execution@1", execution_doc
            )
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-execution@1",
                {**execution_doc, "accepted_run_evidence": blob_ref.to_dict()},
            )

    def test_frozen_aggregate_retained_project_package_identities_unchanged(
        self,
    ) -> None:
        blob = BlobRef("a" * 64, 12, media_type="application/octet-stream")
        item = PackageInput(
            "bin/app",
            "payload",
            PackageFileKind.RESOURCE,
            _sha("prov"),
            _sha("target"),
            blob,
        )
        plan = RetainedProjectPackagePlan(
            retained_plan_identity=_sha("plan"),
            receipt_identity=_sha("receipt"),
            provider_lock_identity=_sha("lock"),
            provider_revision=_sha("provider-zip"),
            target_identity=_sha("target"),
            packager_identity=_sha("packager"),
            inputs=(item,),
            provider="zip",
        )
        plan_bytes = canonical_json_bytes(plan.to_dict())
        self.assertEqual(plan.SCHEMA, "literate-ai/retained-project-package-plan@1")
        self.assertEqual(RetainedProjectPackagePlan.from_dict(plan.to_dict()), plan)
        self.assertEqual(
            canonical_json_bytes(
                RetainedProjectPackagePlan.from_dict(plan.to_dict()).to_dict()
            ),
            plan_bytes,
        )
        # Distinct codec boundaries: aggregate plan cannot decode as unit plan/set plan.
        with self.assertRaises(ValueError):
            RetainedUnitPackagePlan.from_dict(plan.to_dict())
        with self.assertRaises(ValueError):
            RetainedUnitPackageSetPlan.from_dict(plan.to_dict())
        # Aggregate plan still enforces frozen <=100,000 inputs ceiling.
        with self.assertRaisesRegex(ValueError, "original-archive-authority-required"):
            RetainedProjectPackagePlan.from_dict(
                {**plan.to_dict(), "inputs": [item.to_dict()] * 100_001}
            )
        packaged_file = PackagedFile(
            "bin/app",
            "payload",
            PackageFileKind.RESOURCE,
            _sha("prov"),
            _sha("target"),
            blob,
            executable=False,
        )
        archive_file = PackagedFile(
            "package.zip",
            "archive",
            PackageFileKind.RESOURCE,
            plan.identity,
            plan.target_identity,
            BlobRef("b" * 64, 64, media_type="application/zip"),
            executable=False,
        )
        result = RetainedProjectPackageResult(
            plan=plan,
            files=(packaged_file,),
            artifacts=(archive_file,),
        )
        self.assertEqual(result.SCHEMA, "literate-ai/retained-project-package-result@1")
        self.assertEqual(
            RetainedProjectPackageResult.from_dict(result.to_dict()), result
        )
        with self.assertRaises(ValueError):
            RetainedUnitPackageResult.from_dict(result.to_dict())


class RetainedUnitPartitionAndDagTests(unittest.TestCase):
    def _build_tree_and_defs(self, store: FileSystemCAS):
        limits = RetainedProjectLimits(500, 65536, 16 * 1024**2)
        b_core = store.put_bytes(b"core-binary")
        b_lib = store.put_bytes(b"lib-binary")
        tree = prepare_native_tree(
            ("bin", "empty", "lib", "share", "share/links"),
            (
                NativeSdkFile("bin/tool", b_core, True),
                NativeSdkFile("lib/liba.so", b_lib, False),
            ),
            (
                NativeSdkAlias("bin/tool-hard", "bin/tool", "hardlink"),
                NativeSdkAlias("bin/tool-sym", "tool", "symlink"),
                NativeSdkAlias("share/links/lib-dir", "../../lib", "symlink"),
            ),
            limits=limits,
        )
        u_core = _make_definition("core", tree.identity, store)
        u_lib = _make_definition("lib", tree.identity, store)
        u_alias = _make_definition("alias-only", tree.identity, store)
        defs = tuple(sorted((u_core, u_lib, u_alias), key=lambda d: d.identity.uri))
        ownership = tuple(
            sorted(
                (
                    RetainedUnitOwnership("bin/tool", "file", u_core.identity),
                    RetainedUnitOwnership("empty", "empty-directory", u_core.identity),
                    RetainedUnitOwnership("lib/liba.so", "file", u_lib.identity),
                    RetainedUnitOwnership(
                        "bin/tool-hard", "hardlink", u_alias.identity
                    ),
                    RetainedUnitOwnership("bin/tool-sym", "symlink", u_alias.identity),
                    RetainedUnitOwnership(
                        "share/links/lib-dir", "symlink", u_alias.identity
                    ),
                ),
                key=lambda row: row.path,
            )
        )
        return limits, tree, defs, ownership, u_core, u_lib, u_alias

    def test_partition_typed_dag_build_vs_verification_order_and_cycles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = FileSystemCAS(Path(tmp) / "cas")
            limits, tree, defs, ownership, u_core, u_lib, u_alias = (
                self._build_tree_and_defs(store)
            )
            deps = tuple(
                sorted(
                    (
                        RetainedUnitDependency(
                            u_core.identity,
                            u_lib.identity,
                            "build-input",
                            u_lib.target_identity,
                            u_lib.abi,
                            u_lib.version,
                        ),
                        RetainedUnitDependency(
                            u_alias.identity,
                            u_core.identity,
                            "tree-link",
                            u_core.target_identity,
                        ),
                        RetainedUnitDependency(
                            u_alias.identity,
                            u_lib.identity,
                            "tree-link",
                            u_lib.target_identity,
                        ),
                        RetainedUnitDependency(
                            u_alias.identity,
                            u_core.identity,
                            "runtime",
                            u_core.target_identity,
                            u_core.abi,
                            u_core.version,
                        ),
                    ),
                    key=lambda e: (
                        e.source_unit_identity.uri,
                        e.target_unit_identity.uri,
                        e.kind,
                    ),
                )
            )
            partition = RetainedUnitPartition(
                tree, defs, ownership, deps, limits, 10, 20, 65536
            )
            build_ord = partition.build_order()
            verify_ord = partition.verification_order()
            # build_order only enforces build-input: lib must precede core,
            # while runtime/tree-link edges do NOT impose build barriers on alias-only.
            self.assertLess(
                build_ord.index(u_lib.identity), build_ord.index(u_core.identity)
            )
            self.assertEqual(
                set(build_ord), {u_core.identity, u_lib.identity, u_alias.identity}
            )
            # verification_order enforces ALL edge kinds: lib -> core -> alias-only.
            self.assertEqual(
                verify_ord, (u_lib.identity, u_core.identity, u_alias.identity)
            )

            # Self-dependency refused immediately.
            with self.assertRaisesRegex(ValueError, "self-dependency-refused"):
                RetainedUnitDependency(
                    u_core.identity,
                    u_core.identity,
                    "tree-link",
                    u_core.target_identity,
                )

            # 2-node and 3-node cycles across any edge kinds refuse per ADR 0044.
            for cycle_edges in (
                (
                    RetainedUnitDependency(
                        u_core.identity,
                        u_lib.identity,
                        "build-input",
                        u_lib.target_identity,
                        u_lib.abi,
                        u_lib.version,
                    ),
                    RetainedUnitDependency(
                        u_lib.identity,
                        u_core.identity,
                        "runtime",
                        u_core.target_identity,
                        u_core.abi,
                        u_core.version,
                    ),
                ),
                (
                    RetainedUnitDependency(
                        u_core.identity,
                        u_lib.identity,
                        "build-input",
                        u_lib.target_identity,
                        u_lib.abi,
                        u_lib.version,
                    ),
                    RetainedUnitDependency(
                        u_lib.identity,
                        u_alias.identity,
                        "runtime",
                        u_alias.target_identity,
                        u_alias.abi,
                        u_alias.version,
                    ),
                    RetainedUnitDependency(
                        u_alias.identity,
                        u_core.identity,
                        "tree-link",
                        u_core.target_identity,
                    ),
                ),
            ):
                ordered_edges = tuple(
                    sorted(
                        cycle_edges,
                        key=lambda e: (
                            e.source_unit_identity.uri,
                            e.target_unit_identity.uri,
                            e.kind,
                        ),
                    )
                )
                with self.assertRaisesRegex(ValueError, "dependency-cycle"):
                    RetainedUnitPartition(
                        tree, defs, ownership, ordered_edges, limits, 10, 20, 65536
                    )

    def test_partition_refuses_all_ownership_context_dependency_and_budget_violations(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = FileSystemCAS(Path(tmp) / "cas")
            limits, tree, defs, ownership, u_core, u_lib, u_alias = (
                self._build_tree_and_defs(store)
            )
            # Missing payload owner
            with self.assertRaisesRegex(ValueError, "exact-output-partition-required"):
                RetainedUnitPartition(
                    tree, defs, ownership[:-1], (), limits, 10, 20, 65536
                )
            # Non-empty structural ancestor claimed as payload ownership
            with self.assertRaisesRegex(ValueError, "exact-output-partition-required"):
                RetainedUnitPartition(
                    tree,
                    defs,
                    tuple(
                        sorted(
                            (
                                *ownership,
                                RetainedUnitOwnership(
                                    "bin", "empty-directory", u_core.identity
                                ),
                            ),
                            key=lambda row: row.path,
                        )
                    ),
                    (),
                    limits,
                    10,
                    20,
                    65536,
                )
            # Unregistered owner
            stranger = _make_definition("stranger", tree.identity, store)
            bad_owner = tuple(
                replace(row, unit_identity=stranger.identity)
                if row.path == "bin/tool"
                else row
                for row in ownership
            )
            with self.assertRaisesRegex(ValueError, "unregistered-owner"):
                RetainedUnitPartition(tree, defs, bad_owner, (), limits, 10, 20, 65536)
            # Kind mismatch (claiming regular file as symlink)
            bad_kind = tuple(
                replace(row, kind="symlink") if row.path == "bin/tool" else row
                for row in ownership
            )
            with self.assertRaisesRegex(ValueError, "output-kind-mismatch"):
                RetainedUnitPartition(tree, defs, bad_kind, (), limits, 10, 20, 65536)
            # Unused unit definition
            unused = _make_definition("unused", tree.identity, store)
            with self.assertRaisesRegex(ValueError, "unused-definition"):
                RetainedUnitPartition(
                    tree,
                    tuple(sorted((*defs, unused), key=lambda d: d.identity.uri)),
                    ownership,
                    (),
                    limits,
                    10,
                    20,
                    65536,
                )
            # Duplicate unit name
            dup_name = _make_definition("core", tree.identity, store, version="2.0")
            with self.assertRaisesRegex(ValueError, "duplicate-name"):
                RetainedUnitPartition(
                    tree,
                    tuple(sorted((*defs, dup_name), key=lambda d: d.identity.uri)),
                    ownership,
                    (),
                    limits,
                    10,
                    20,
                    65536,
                )
            # Inconsistent retained context across units
            other_plan = _make_definition(
                "lib",
                tree.identity,
                store,
                retained_plan_identity=_sha("other-plan"),
            )
            with self.assertRaisesRegex(ValueError, "inconsistent-retained-context"):
                RetainedUnitPartition(
                    tree,
                    tuple(
                        sorted(
                            (u_core, other_plan, u_alias), key=lambda d: d.identity.uri
                        )
                    ),
                    ownership,
                    (),
                    limits,
                    10,
                    20,
                    65536,
                )
            # Payload tree binding mismatch
            wrong_tree_def = _make_definition("only", _sha("wrong-tree"), store)
            with self.assertRaisesRegex(ValueError, "payload-tree-binding-mismatch"):
                RetainedUnitPartition(
                    tree,
                    (wrong_tree_def,),
                    tuple(
                        replace(row, unit_identity=wrong_tree_def.identity)
                        for row in ownership
                    ),
                    (),
                    limits,
                    10,
                    20,
                    65536,
                )
            # Unselected dependency
            with self.assertRaisesRegex(ValueError, "unselected-dependency"):
                RetainedUnitPartition(
                    tree,
                    defs,
                    ownership,
                    (
                        RetainedUnitDependency(
                            u_alias.identity,
                            stranger.identity,
                            "tree-link",
                            stranger.target_identity,
                        ),
                    ),
                    limits,
                    10,
                    20,
                    65536,
                )
            # Dependency target mismatch
            with self.assertRaisesRegex(ValueError, "dependency-target-mismatch"):
                RetainedUnitPartition(
                    tree,
                    defs,
                    ownership,
                    (
                        RetainedUnitDependency(
                            u_alias.identity,
                            u_core.identity,
                            "tree-link",
                            _sha("wrong-target"),
                        ),
                    ),
                    limits,
                    10,
                    20,
                    65536,
                )
            # Dependency ABI/version mismatch
            with self.assertRaisesRegex(ValueError, "dependency-abi-version-mismatch"):
                RetainedUnitPartition(
                    tree,
                    defs,
                    ownership,
                    (
                        RetainedUnitDependency(
                            u_alias.identity,
                            u_core.identity,
                            "runtime",
                            u_core.target_identity,
                            "FreeBSD:15:amd64",
                            u_core.version,
                        ),
                    ),
                    limits,
                    10,
                    20,
                    65536,
                )
            # Per-unit entry / byte limits refused
            with self.assertRaisesRegex(ValueError, "per-unit-payload-bound-exceeded"):
                RetainedUnitPartition(
                    tree,
                    defs,
                    ownership,
                    (),
                    RetainedProjectLimits(1, 65536, 16 * 1024**2),
                    10,
                    20,
                    65536,
                )
            with self.assertRaisesRegex(ValueError, "per-unit-payload-bound-exceeded"):
                RetainedUnitPartition(
                    tree,
                    defs,
                    ownership,
                    (),
                    RetainedProjectLimits(500, 4, 16 * 1024**2),
                    10,
                    20,
                    65536,
                )
            # Hard ceiling bounds (>1M units, >4M deps, tiny metadata bytes).
            with self.assertRaisesRegex(ValueError, "partition-policy-out-of-bounds"):
                RetainedUnitPartition(
                    tree, defs, ownership, (), limits, 1_000_001, 20, 65536
                )
            with self.assertRaisesRegex(ValueError, "partition-policy-out-of-bounds"):
                RetainedUnitPartition(
                    tree, defs, ownership, (), limits, 10, 4_000_001, 65536
                )
            with self.assertRaisesRegex(
                ValueError, "partition-metadata-bound-exceeded"
            ):
                RetainedUnitPartition(tree, defs, ownership, (), limits, 10, 20, 64)


class ComposedTreeProjectionAndShardTests(unittest.TestCase):
    def test_composed_projection_directory_closure_ancestors_and_budgets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = FileSystemCAS(Path(tmp) / "cas")
            limits = RetainedProjectLimits(500, 65536, 16 * 1024**2)
            b1 = store.put_bytes(b"alpha-data")
            b2 = store.put_bytes(b"beta-data")
            tree = prepare_native_tree(
                ("dir", "dir/sub", "empty", "links"),
                (
                    NativeSdkFile("dir/a.txt", b1, False),
                    NativeSdkFile("dir/sub/b.txt", b2, True),
                ),
                (
                    NativeSdkAlias("links/hard-a", "dir/a.txt", "hardlink"),
                    NativeSdkAlias("links/to-dir", "../dir", "symlink"),
                    NativeSdkAlias("links/to-empty", "../empty", "symlink"),
                ),
                limits=limits,
            )
            u_a = _make_definition("unit-a", tree.identity, store)
            u_b = _make_definition("unit-b", tree.identity, store)
            u_links = _make_definition("unit-links", tree.identity, store)
            defs = tuple(sorted((u_a, u_b, u_links), key=lambda d: d.identity.uri))
            ownership = tuple(
                sorted(
                    (
                        RetainedUnitOwnership("dir/a.txt", "file", u_a.identity),
                        RetainedUnitOwnership("empty", "empty-directory", u_a.identity),
                        RetainedUnitOwnership("dir/sub/b.txt", "file", u_b.identity),
                        RetainedUnitOwnership(
                            "links/to-dir", "symlink", u_links.identity
                        ),
                        RetainedUnitOwnership(
                            "links/to-empty", "symlink", u_links.identity
                        ),
                        RetainedUnitOwnership(
                            "links/hard-a", "hardlink", u_links.identity
                        ),
                    ),
                    key=lambda row: row.path,
                )
            )
            # Only linking u_links -> u_a misses u_b inside symlinked directory "dir"!
            partial_deps = (
                RetainedUnitDependency(
                    u_links.identity,
                    u_a.identity,
                    "tree-link",
                    u_a.target_identity,
                ),
            )
            partial_partition = RetainedUnitPartition(
                tree, defs, ownership, partial_deps, limits, 10, 20, 65536
            )
            with self.assertRaisesRegex(
                ValueError, "explicit-directory-closure-required"
            ):
                ComposedTreePackageProjection(partial_partition, 1000, 1024**2)

            # Complete directory closure (both u_a and u_b) succeeds!
            full_deps = tuple(
                sorted(
                    (
                        *partial_deps,
                        RetainedUnitDependency(
                            u_links.identity,
                            u_b.identity,
                            "tree-link",
                            u_b.target_identity,
                        ),
                    ),
                    key=lambda e: (
                        e.source_unit_identity.uri,
                        e.target_unit_identity.uri,
                        e.kind,
                    ),
                )
            )
            full_partition = RetainedUnitPartition(
                tree, defs, ownership, full_deps, limits, 10, 20, 65536
            )
            projection = ComposedTreePackageProjection(full_partition, 1000, 1024**2)

            # Alias-only unit projects its own aliases + shared ancestor "links",
            # NEVER copying dependency physical file bytes!
            alias_members = {
                m.path: m for m in projection.members_for(u_links.identity)
            }
            self.assertEqual(
                set(alias_members),
                {"links", "links/hard-a", "links/to-dir", "links/to-empty"},
            )
            self.assertEqual(alias_members["links"].kind, "directory")
            self.assertEqual(alias_members["links/hard-a"].kind, "hardlink")
            self.assertEqual(alias_members["links/hard-a"].target, "dir/a.txt")
            self.assertEqual(alias_members["links/to-dir"].target, "../dir")
            self.assertEqual(alias_members["links/to-empty"].target, "../empty")

            # Unit B gets shared structural ancestors "dir" and "dir/sub" + its file.
            b_members = {m.path: m for m in projection.members_for(u_b.identity)}
            self.assertEqual(set(b_members), {"dir", "dir/sub", "dir/sub/b.txt"})
            self.assertEqual(b_members["dir"].kind, "directory")
            self.assertEqual(b_members["dir/sub/b.txt"].mode, 0o755)

            # Closure step budget & memory budget refusals.
            with self.assertRaisesRegex(ValueError, "closure-work-policy-exceeded"):
                ComposedTreePackageProjection(full_partition, 2, 1024**2)
            with self.assertRaisesRegex(ValueError, "closure-memory-policy-exceeded"):
                ComposedTreePackageProjection(full_partition, 1000, 128)
            # Structural entry bound refusal when ancestors push unit past max_entries.
            tight_partition = RetainedUnitPartition(
                tree,
                defs,
                ownership,
                full_deps,
                RetainedProjectLimits(3, 65536, 16 * 1024**2),
                10,
                20,
                65536,
            )
            tight_proj = ComposedTreePackageProjection(tight_partition, 1000, 1024**2)
            with self.assertRaisesRegex(ValueError, "structural-entry-bound-exceeded"):
                tight_proj.members_for(u_links.identity)

    def test_native_tree_geometry_and_standalone_refusals_remain_unweakened(
        self,
    ) -> None:
        blob = BlobRef("c" * 64, 8)
        # Escape via ".."
        with self.assertRaisesRegex(ValueError, "escapes"):
            NativeSdkTree(
                ("bin",),
                (NativeSdkFile("bin/a", blob, False),),
                (NativeSdkAlias("bin/esc", "../../outside/file", "symlink"),),
            )
        # Alias resolution cycle
        with self.assertRaisesRegex(ValueError, "cycle"):
            NativeSdkTree(
                ("bin",),
                (NativeSdkFile("bin/a", blob, False),),
                (
                    NativeSdkAlias("bin/l1", "l2", "symlink"),
                    NativeSdkAlias("bin/l2", "l1", "symlink"),
                ),
            )
        # Absent target
        with self.assertRaisesRegex(ValueError, "absent"):
            NativeSdkTree(
                ("bin",),
                (NativeSdkFile("bin/a", blob, False),),
                (NativeSdkAlias("bin/dangling", "missing", "symlink"),),
            )
        # Case collision refused when case_sensitive=False, allowed when True
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            NativeSdkTree(
                ("bin",),
                (
                    NativeSdkFile("bin/App", blob, False),
                    NativeSdkFile("bin/app", blob, False),
                ),
                (),
                case_sensitive=False,
            )
        cs_tree = NativeSdkTree(
            ("bin",),
            (
                NativeSdkFile("bin/App", blob, False),
                NativeSdkFile("bin/app", blob, False),
            ),
            (),
            case_sensitive=True,
        )
        self.assertEqual(len(cs_tree.files), 2)
        # Standalone PackageTreeInput / TreePackagePlan refuses dangling subset!
        with self.assertRaisesRegex(ValueError, "absent"):
            PackageTreeInput(
                prefix="opt",
                tree=NativeSdkTree(
                    ("links",),
                    (NativeSdkFile("links/ok", blob, False),),
                    (NativeSdkAlias("links/ext", "../other/file", "symlink"),),
                ),
                provenance_identity=_sha("p"),
                target_identity=_sha("t"),
            )
        self.assertEqual(
            TreePackagePlan.SCHEMA, "urn:literate-ai:schema:v2:tree-package-plan@1"
        )

    def test_multishard_graph_and_result_roundtrip_and_tampered_shard_refusal(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = FileSystemCAS(Path(tmp) / "cas")
            pkg_tool = FreeBsdPkgToolBinding(
                Path("/unavailable/pkg"),
                "a" * 64,
                "2.1.0",
                "FreeBSD:14:amd64",
                "freebsd:14:x86:64",
            )
            cc_blob = store.put_bytes(b"#!/bin/sh\necho cc\n")
            tree = prepare_native_tree(
                ("bin", "empty"),
                (NativeSdkFile("bin/cc", cc_blob, True),),
                (
                    NativeSdkAlias("bin/compiler", "bin/cc", "hardlink"),
                    NativeSdkAlias("public", "bin/cc", "symlink"),
                ),
                limits=RetainedProjectLimits(500, 65536, 16 * 1024**2),
            )
            projection, definitions = composed_fixture(tree, store, pkg_tool)

            # Descriptor budget smaller than a single record refuses cleanly.
            with self.assertRaisesRegex(
                ValueError, "single-graph-record-bound-exceeded"
            ):
                prepare_retained_unit_graph(
                    projection.graph.partition,
                    retain_native_tree(projection.graph.tree, store),
                    max_descriptor_bytes=1200,
                    max_descriptor_total_bytes=65536,
                    max_index_bytes=4096,
                    max_metadata_memory_bytes=1024**2,
                )

            # Force small descriptor shards so definitions split across 2 shards!
            multi = prepare_retained_unit_graph(
                projection.graph.partition,
                retain_native_tree(projection.graph.tree, store),
                max_descriptor_bytes=2200,
                max_descriptor_total_bytes=65536,
                max_index_bytes=4096,
                max_metadata_memory_bytes=1024**2,
            )
            self.assertGreaterEqual(len(multi.index.definitions), 2)
            graph_ref = retain_retained_unit_graph(multi, store)
            reopened = read_retained_unit_graph(
                graph_ref,
                store,
                expected_identity=multi.identity,
                tree=projection.graph.tree,
                per_unit_limits=projection.graph.partition.per_unit_limits,
                max_units=10,
                max_dependencies=20,
                max_metadata_bytes=65536,
                max_descriptor_bytes=2200,
                max_descriptor_total_bytes=65536,
                max_index_bytes=4096,
                max_metadata_memory_bytes=1024**2,
            )
            self.assertEqual(reopened.identity, multi.identity)
            self.assertEqual(reopened.partition, multi.partition)

            # Corrupt a graph shard on disk -> CAS rehashing refuses before decode!
            shard_ref = multi.index.definitions[0]
            shard_path = store.path_for(shard_ref)
            original_shard_bytes = shard_path.read_bytes()
            shard_path.write_bytes(b"{}" + b" " * (len(original_shard_bytes) - 2))
            try:
                with self.assertRaises(BlobIntegrityError):
                    read_retained_unit_graph(
                        graph_ref,
                        store,
                        expected_identity=multi.identity,
                        tree=projection.graph.tree,
                        per_unit_limits=projection.graph.partition.per_unit_limits,
                        max_units=10,
                        max_dependencies=20,
                        max_metadata_bytes=65536,
                        max_descriptor_bytes=2200,
                        max_descriptor_total_bytes=65536,
                        max_index_bytes=4096,
                        max_metadata_memory_bytes=1024**2,
                    )
            finally:
                shard_path.write_bytes(original_shard_bytes)

            # Rehashed forged graph index swapping expected identity refuses!
            with self.assertRaisesRegex(
                ValueError, "exact-graph-read-context-required"
            ):
                read_retained_unit_graph(
                    graph_ref,
                    store,
                    expected_identity=_sha("forged-graph"),
                    tree=projection.graph.tree,
                    per_unit_limits=projection.graph.partition.per_unit_limits,
                    max_units=10,
                    max_dependencies=20,
                    max_metadata_bytes=65536,
                    max_descriptor_bytes=2200,
                    max_descriptor_total_bytes=65536,
                    max_index_bytes=4096,
                    max_metadata_memory_bytes=1024**2,
                )

            # Multi-shard results round-trip + forged result shard refusal!
            res_phys = archive_assertion(
                projection, definitions["physical"].identity, store
            )
            res_alias = archive_assertion(
                projection, definitions["aliases"].identity, store
            )
            ordered = tuple(
                res_phys if u == definitions["physical"].identity else res_alias
                for u in projection.graph.partition.verification_order()
            )
            res_ref = retain_retained_unit_results(
                projection,
                ordered,
                store,
                max_descriptor_bytes=1000,
                max_descriptor_total_bytes=65536,
                max_index_bytes=4096,
                max_metadata_memory_bytes=1024**2,
            )
            res_index, loaded = read_retained_unit_results(
                projection,
                res_ref,
                store,
                max_descriptor_bytes=1000,
                max_descriptor_total_bytes=65536,
                max_index_bytes=4096,
                max_metadata_memory_bytes=1024**2,
            )
            self.assertGreaterEqual(len(res_index.shards), 2)
            self.assertEqual(loaded, ordered)

            # Tamper result shard bytes -> rehash catches corruption!
            rshard = res_index.shards[0]
            rshard_path = store.path_for(rshard)
            rshard_orig = rshard_path.read_bytes()
            rshard_path.write_bytes(b" " * len(rshard_orig))
            try:
                with self.assertRaises(BlobIntegrityError):
                    read_retained_unit_results(
                        projection,
                        res_ref,
                        store,
                        max_descriptor_bytes=1000,
                        max_descriptor_total_bytes=65536,
                        max_index_bytes=4096,
                        max_metadata_memory_bytes=1024**2,
                    )
            finally:
                rshard_path.write_bytes(rshard_orig)

            # Forged rehashed set-result missing a dependency unit refuses!
            forged_shard_ref = store.put_manifest(
                RetainedUnitPackageResultShard((res_phys,)).to_dict(),
                media_type="application/json",
            )
            forged_set_ref = store.put_manifest(
                RetainedUnitPackageSetResult(
                    projection.set_plan.identity,
                    projection.graph.identity,
                    projection.set_plan.packager_identity,
                    projection.set_plan.tool_identity,
                    (forged_shard_ref,),
                    1,
                    res_phys.archive.size,
                    4096,
                    65536,
                    4096,
                    1024**2,
                ).to_dict(),
                media_type="application/json",
            )
            with self.assertRaisesRegex(ValueError, "result"):
                read_retained_unit_results(
                    projection,
                    forged_set_ref,
                    store,
                    max_descriptor_bytes=4096,
                    max_descriptor_total_bytes=65536,
                    max_index_bytes=4096,
                    max_metadata_memory_bytes=1024**2,
                )


if __name__ == "__main__":
    unittest.main()
