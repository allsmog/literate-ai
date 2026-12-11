from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from literate_ai.adapters.authority import FileAuthorityProjectionStore
from literate_ai.adapters.component_markdown import parse_component_markdown
from literate_ai.adapters.generation_preparation import (
    LockedComponentModelSelectionAdapter,
    LockedComponentNodePreparationAdapter,
)
from literate_ai.adapters.locked_generation_authority import (
    FilesystemLockedGenerationAuthorityReader,
)
from literate_ai.adapters.standard_project import (
    FilesystemStandardProjectPlanningAdapter,
    admit_locked_authored_assets,
)
from literate_ai.application.component_generation_context import (
    prepare_component_generation_context,
)
from literate_ai.cli import main
from literate_ai.cli._wire import (
    component_graph_from_wire,
    component_graph_to_wire,
    review_from_wire,
    review_to_wire,
)
from literate_ai.contracts import ContentIdentity
from literate_ai.contracts.authority import ComponentAuthorityState
from literate_ai.contracts.component_locking import ComponentLock
from literate_ai.contracts.component_locking.authoring import ComponentAssetSelector
from literate_ai.contracts.executable_components.assets import AssetAssemblyMode
from literate_ai.contracts.executable_components.context import (
    ContextAuthorityKind,
    GenerationComplexityBudget,
)
from literate_ai.contracts.library_imports import AuthoredLibraryImport
from literate_ai.source_to_specification import canonical_digest
from literate_ai.source_to_specification.errors import SourceToSpecificationError
from literate_ai.source_to_specification.inventory import (
    SourceFileClassification,
    inventory_source,
)
from literate_ai.source_to_specification.promotion_materialization import (
    PromotionInputKind,
    SourcePromotionError,
    assess_source_exclusion,
    verify_source_promotion_evidence,
)
from literate_ai.source_to_specification.reviewed_assets import (
    validate_reviewed_asset_inventory,
)
from literate_ai.storage.cas import FileSystemCAS
from tests.support.fixtures_test_schema_catalog import SchemaCatalog

DATA = b'["alpha","beta"]\n'
CODE = (
    "import words from './words.json' with {type: 'json'};\n"
    "export function containsWord(word) { return words.includes(word); }\n"
)


def asset(**changes):
    selector = ComponentAssetSelector(
        asset_id="words",
        source="words.json",
        path="source/word_fixture/words.json",
        role="runtime-data",
        media_type="application/json",
        pin=ContentIdentity.parse_uri("sha256:" + hashlib.sha256(DATA).hexdigest()),
    )
    return replace(selector, **changes)


def graph_value():
    return {
        "source_snapshot_id": "sha256:" + "a" * 64,
        "root_coordinate": "fixture/data",
        "nodes": [
            {
                "coordinate": "fixture/data",
                "title": "Data",
                "kind": "library",
                "profiles": ["default"],
                "provided_capabilities": ["fixture.lookup"],
                "capability_contracts": [
                    {
                        "name": "fixture.lookup",
                        "contract": "Expose containsWord against the pinned word list.",
                        "evidence_ids": ["source:lookup"],
                    }
                ],
                "entrypoints": [],
                "build_needs": ["implementation.language-ecosystem"],
                "source_paths": ["lookup.mjs", "words.json"],
                "observation_ids": ["observation:lookup"],
                "evidence_ids": ["source:lookup"],
            }
        ],
        "edges": [],
    }


def invoke(*args):
    out, err = io.StringIO(), io.StringIO()
    code = main(args, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


class ReviewedSourceAssetTests(unittest.TestCase):
    def test_asset_free_identity_and_legacy_wire_are_unchanged(self):
        value = graph_value()
        graph = component_graph_from_wire(value)
        self.assertEqual(graph.identity, canonical_digest(value))
        self.assertEqual(component_graph_to_wire(graph), value)
        value["nodes"][0]["assets"] = []
        self.assertEqual(component_graph_from_wire(value).identity, graph.identity)

        legacy = {
            "source_snapshot_id": "sha256:" + "a" * 64,
            "root_coordinate": "fixture/legacy",
            "nodes": [
                {
                    "coordinate": "fixture/legacy",
                    "title": "Legacy",
                    "provided_capabilities": ["fixture.lookup"],
                    "source_paths": ["lookup.mjs"],
                    "observation_ids": ["observation:lookup"],
                    "evidence_ids": ["source:lookup"],
                }
            ],
            "edges": [],
        }
        legacy_graph = component_graph_from_wire(legacy)
        self.assertEqual(legacy_graph.nodes[0].assets, ())
        legacy_with_assets = copy.deepcopy(legacy)
        legacy_with_assets["nodes"][0]["assets"] = [asset().to_dict()]
        with self.assertRaises(SourceToSpecificationError) as raised:
            component_graph_from_wire(legacy_with_assets)
        self.assertEqual(
            raised.exception.code, "component_graph.legacy_semantics_invalid"
        )

    def test_asset_roundtrip_and_every_selector_field_bind_identity(self):
        value = graph_value()
        value["nodes"][0]["assets"] = [asset().to_dict()]
        graph = component_graph_from_wire(value)
        self.assertEqual(component_graph_to_wire(graph), value)
        self.assertNotEqual(
            graph.identity, component_graph_from_wire(graph_value()).identity
        )
        for changes in [
            {"asset_id": "other"},
            {"source": "other.json"},
            {"path": "source/word_fixture/other.json"},
            {"role": "test-fixture"},
            {"media_type": "application/octet-stream"},
            {"pin": ContentIdentity.parse_uri("sha256:" + "0" * 64)},
        ]:
            with self.subTest(changes=changes):
                changed = copy.deepcopy(value)
                changed["nodes"][0]["assets"] = [asset(**changes).to_dict()]
                self.assertNotEqual(
                    component_graph_from_wire(changed).identity, graph.identity
                )

    def test_unknown_fields_missing_pins_unsafe_sources_and_collisions_fail(self):
        value = graph_value()
        value["nodes"][0]["unexpected_asset_field"] = []
        with self.assertRaises(ValueError):
            component_graph_from_wire(value)

        top_unknown = graph_value()
        top_unknown["unexpected_graph_field"] = True
        with self.assertRaises(ValueError):
            component_graph_from_wire(top_unknown)

        malformed_selector = graph_value()
        bad_asset = asset().to_dict()
        bad_asset["extra_unsupported_field"] = "nope"
        malformed_selector["nodes"][0]["assets"] = [bad_asset]
        with self.assertRaises(ValueError):
            component_graph_from_wire(malformed_selector)

        for selectors in [
            [asset(pin=None)],
            [asset(source="https://example.invalid/words.json")],
            [asset(source="project:///words.json")],
            [asset(source=".git/words.json")],
            [asset(path="source/.git/data.json")],
            [asset(path="source/.literate/data.json")],
            [asset(path="provenance/data.json")],
            [asset(), asset(asset_id="z")],
            [
                asset(),
                asset(asset_id="z", path="source/word_fixture/other.json"),
            ],
            [
                asset(),
                asset(
                    asset_id="z",
                    source="other.json",
                    path="source/word_fixture/words.json/child",
                ),
            ],
            [
                asset(),
                asset(
                    asset_id="z",
                    source="other.json",
                    path="source/word_fixture/WORDS.json",
                ),
            ],
        ]:
            with self.subTest(selectors=selectors):
                value = graph_value()
                value["nodes"][0]["assets"] = [item.to_dict() for item in selectors]
                with self.assertRaises(SourceToSpecificationError):
                    component_graph_from_wire(value)

        cli_collision = graph_value()
        cli_collision["nodes"][0]["kind"] = "cli"
        cli_collision["nodes"][0]["entrypoints"] = [
            {
                "name": "run",
                "kind": "cli",
                "path": "source/word_fixture/words.json",
                "evidence_ids": ["source:lookup"],
            }
        ]
        cli_collision["nodes"][0]["assets"] = [asset().to_dict()]
        with self.assertRaises(SourceToSpecificationError) as raised:
            component_graph_from_wire(cli_collision)
        self.assertEqual(raised.exception.code, "component_graph.asset_path_collision")

    def test_inventory_binding_rejects_unknown_changed_and_sensitive_assets(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "lookup.mjs").write_text(CODE)
            (root / "words.json").write_bytes(DATA)
            inventory = inventory_source(root)
            value = graph_value()
            value["source_snapshot_id"] = inventory.identity
            value["nodes"][0]["assets"] = [asset().to_dict()]
            graph = component_graph_from_wire(value)
            validate_reviewed_asset_inventory(graph, inventory)
            for selector, expected in [
                (asset(source="missing.json"), "component_graph.asset_source_unknown"),
                (
                    asset(pin=ContentIdentity.parse_uri("sha256:" + "0" * 64)),
                    "component_graph.asset_pin_mismatch",
                ),
            ]:
                changed = copy.deepcopy(value)
                changed["nodes"][0]["assets"] = [selector.to_dict()]
                with self.assertRaises(SourceToSpecificationError) as raised:
                    validate_reviewed_asset_inventory(
                        component_graph_from_wire(changed), inventory
                    )
                self.assertEqual(raised.exception.code, expected)
            sensitive = replace(
                inventory,
                entries=tuple(
                    replace(entry, classification=SourceFileClassification.SENSITIVE)
                    if entry.path == "words.json"
                    else entry
                    for entry in inventory.entries
                ),
            )
            with self.assertRaises(SourceToSpecificationError) as raised:
                validate_reviewed_asset_inventory(
                    replace(graph, source_snapshot_id=sensitive.identity), sensitive
                )
            self.assertEqual(
                raised.exception.code, "component_graph.asset_source_sensitive"
            )

    def test_public_review_promotion_and_provenance_keep_exact_asset(self):
        self.promote_fixture(DATA, check_overlay_and_cache=True)

    def test_large_json_asset_remains_exact(self):
        self.promote_fixture(
            json.dumps([f"word-{index:06d}" for index in range(16000)]).encode()
        )

    def test_binary_asset_remains_exact(self):
        self.promote_fixture(bytes(range(256)) * 4)

    def promote_fixture(self, data: bytes, *, check_overlay_and_cache: bool = False):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "lookup.mjs").write_text(CODE)
            (source / "words.json").write_bytes(data)
            key = root / "trust.key"
            key.write_bytes(b"fixture-only-reviewed-asset-key-32-bytes")
            paths = {
                name: root / (name + ".json")
                for name in ["attestation", "bundle", "review", "graph", "tampered"]
            }
            status, text, errors = invoke(
                "spec",
                "attest",
                str(source),
                "--signer",
                "fixture-reviewer",
                "--machine",
                "fixture",
                "--key",
                str(key),
            )
            self.assertEqual((status, errors), (0, ""))
            paths["attestation"].write_text(text)
            status, text, errors = invoke(
                "spec",
                "derive",
                str(source),
                "--skills",
                str(
                    Path(__file__).resolve().parents[2]
                    / "skills/source-to-specification"
                ),
                "--attestation",
                str(paths["attestation"]),
                "--trust-key",
                str(key),
                "--translator",
                "static",
            )
            self.assertEqual((status, errors), (0, ""))
            paths["bundle"].write_text(text)
            result = json.loads(text)["result"]["result"]
            definition = result["component_definition_draft"]
            references = sorted(
                {
                    ref["evidence_id"]
                    for obs in result["observations"]
                    for ref in obs["evidence"]
                }
            )
            base_graph = graph_value()
            base_graph["source_snapshot_id"] = result["request"]["source_snapshot_id"]
            base_graph["root_coordinate"] = definition["coordinate"]
            node = base_graph["nodes"][0]
            node.update(
                coordinate=definition["coordinate"],
                title=definition["title"],
                library_imports=[
                    AuthoredLibraryImport(
                        language="javascript",
                        package="word-fixture",
                        capability="fixture.lookup",
                        module="word-fixture/lookup",
                        symbols=("containsWord",),
                    ).to_dict()
                ],
                source_paths=sorted(
                    {
                        ref["path"]
                        for obs in result["observations"]
                        for ref in obs["evidence"]
                        if ref["path"]
                    }
                ),
                observation_ids=sorted(
                    obs["observation_id"] for obs in result["observations"]
                ),
                evidence_ids=references,
            )
            node["capability_contracts"][0]["evidence_ids"] = references

            review_args = [
                "spec",
                "review",
                str(paths["bundle"]),
                "--actor",
                "fixture-reviewer",
                "--reason",
                "Accept the fixture word-list contract.",
                "--key",
                str(key),
                "--component-graph",
                str(paths["graph"]),
            ]
            for item in result["uncertainty"]["items"]:
                review_args.extend(["--resolve", item["uncertainty_id"]])

            # 1) Asset-free review baseline for identity comparison
            paths["graph"].write_text(json.dumps(base_graph))
            status, asset_free_review_text, errors = invoke(*review_args)
            self.assertEqual((status, errors), (0, ""))
            asset_free_review = json.loads(asset_free_review_text)["result"]["review"]
            self.assertNotIn(
                "assets", asset_free_review["component_graph_draft"]["nodes"][0]
            )

            # 2) Valid reviewed asset changes review identity and round-trips wire.
            value = copy.deepcopy(base_graph)
            value["nodes"][0]["assets"] = [
                asset(
                    pin=ContentIdentity.parse_uri(
                        "sha256:" + hashlib.sha256(data).hexdigest()
                    )
                ).to_dict()
            ]
            paths["graph"].write_text(json.dumps(value))
            status, text, errors = invoke(*review_args)
            self.assertEqual((status, errors), (0, ""))
            paths["review"].write_text(text)
            reviewed_payload = json.loads(text)
            reviewed_decision = reviewed_payload["result"]["review"]
            self.assertNotEqual(
                reviewed_decision["review_id"], asset_free_review["review_id"]
            )
            self.assertEqual(
                reviewed_decision["component_graph_draft"]["nodes"][0]["assets"],
                value["nodes"][0]["assets"],
            )
            self.assertEqual(
                review_to_wire(review_from_wire(reviewed_decision)),
                reviewed_decision,
            )

            # 3) Changed SHA-256 pin fails spec review visibly
            bad = copy.deepcopy(value)
            bad["nodes"][0]["assets"] = [
                asset(pin=ContentIdentity.parse_uri("sha256:" + "0" * 64)).to_dict()
            ]
            paths["graph"].write_text(json.dumps(bad))
            status, _, errors = invoke(*review_args)
            self.assertNotEqual(status, 0)
            self.assertIn("component_graph.asset_pin_mismatch", errors)

            project, accepted = root / "project", root / "accepted"
            accept_args = [
                "spec",
                "accept",
                str(source),
                str(paths["bundle"]),
                "--review",
                str(paths["review"]),
                "--target",
                str(accepted),
                "--trust-key",
                str(key),
                "--project-target",
                str(project),
                "--qualification-target",
                "asset-host",
                "--flavor=-flavor://literate-ai/build-bazel",
                "--flavor=+flavor://literate-ai/lang-javascript",
                "--flavor=+flavor://literate-ai/os-macos",
            ]

            # 4) Dropping or altering an asset in a signed review invalidates acceptance
            for tamper_name, mutator in [
                (
                    "drop_assets",
                    lambda doc: doc["result"]["review"]["component_graph_draft"][
                        "nodes"
                    ][0].pop("assets"),
                ),
                (
                    "mutate_pin",
                    lambda doc: doc["result"]["review"]["component_graph_draft"][
                        "nodes"
                    ][0]["assets"][0]["pin"].__setitem__("digest", "0" * 64),
                ),
            ]:
                with self.subTest(review_tamper=tamper_name):
                    tampered = copy.deepcopy(reviewed_payload)
                    mutator(tampered)
                    paths["tampered"].write_text(json.dumps(tampered))
                    tampered_args = [
                        str(paths["tampered"]) if item == str(paths["review"]) else item
                        for item in accept_args
                    ]
                    status, _, errors = invoke(*tampered_args)
                    self.assertNotEqual(status, 0, errors)
                    self.assertFalse(project.exists())
                    self.assertFalse(accepted.exists())

            # 5) Missing, changed, or symlinked source refuses before writing output.
            for mutation in ["changed", "missing", "symlink"]:
                with self.subTest(mutation=mutation):
                    original = source / "words.json"
                    original.unlink()
                    if mutation == "changed":
                        original.write_bytes(data + b"changed")
                    elif mutation == "symlink":
                        outside = root / "outside.json"
                        outside.write_bytes(data)
                        original.symlink_to(outside)
                    status, _, errors = invoke(*accept_args)
                    self.assertNotEqual(status, 0, errors)
                    self.assertFalse(project.exists())
                    self.assertFalse(accepted.exists())
                    if original.exists() or original.is_symlink():
                        original.unlink()
                    original.write_bytes(data)

            # 6) Ordinary spec accept succeeds and binds custody, lock, and plan.
            status, _, errors = invoke(*accept_args)
            self.assertEqual((status, errors), (0, ""))
            component = next((project / "litai" / "components").glob("*/component.md"))
            self.assertEqual((component.parent / "assets/words").read_bytes(), data)
            self.assertIn("source/word_fixture/words.json", component.read_text())

            # Release implementation authority remains with source baseline
            projection = FileAuthorityProjectionStore(project).current(
                "component://" + definition["coordinate"]
            )
            self.assertEqual(
                projection.state, ComponentAuthorityState.DERIVED_SOURCE_RETAINED
            )

            status, text, errors = invoke(
                "lock", str(component.parent), "--target", "asset-host", "--check"
            )
            self.assertEqual((status, errors), (0, ""))
            authoring = parse_component_markdown(
                component, component.read_text(), project_root=project
            )
            lock = ComponentLock.from_dict(
                json.loads((component.parent / "component.lock.json").read_text()),
                authorings=(authoring,),
            )
            root_node = next(
                item
                for item in lock.nodes
                if item.revision.identity == lock.root_revision
            )
            self.assertEqual(len(root_node.revision.assets), 1)
            resolved = root_node.revision.assets[0]
            self.assertEqual(resolved.selector.source, "assets/words")
            self.assertEqual(resolved.selector.path, "source/word_fixture/words.json")
            self.assertEqual(resolved.blob.size, len(data))
            self.assertEqual(resolved.blob.digest, hashlib.sha256(data).hexdigest())
            self.assertEqual(resolved.blob.media_type, "application/json")

            status, text, errors = invoke(
                "plan", str(component.parent), "--target", "asset-host"
            )
            self.assertEqual((status, errors), (0, ""))
            self.assertNotIn(base64.b64encode(data).decode(), text)

            if check_overlay_and_cache:
                # Verify CAS admission, immutable overlay binding, metadata-only prompt
                # projection, and deterministic generation-key cache reuse.
                snapshot = FilesystemLockedGenerationAuthorityReader().read(
                    component.parent, target_name="asset-host"
                )
                cas = FileSystemCAS(root / "cas")
                admitted_assets = admit_locked_authored_assets(snapshot, cas=cas)
                self.assertEqual(len(admitted_assets), 1)
                overlay_asset = admitted_assets[0]
                self.assertEqual(
                    overlay_asset.assembly_mode,
                    AssetAssemblyMode.AUTHORED_IMMUTABLE_OVERLAY,
                )
                self.assertFalse(overlay_asset.model_writable)
                self.assertEqual(overlay_asset.path, "source/word_fixture/words.json")
                self.assertEqual(cas.get_bytes(overlay_asset.blob), data)

                model_selector = LockedComponentModelSelectionAdapter()
                planning = FilesystemStandardProjectPlanningAdapter(
                    model_selector=model_selector,
                )
                planned_first = planning.plan_for_coding_cli(
                    snapshot, coding_cli="codex", assets=admitted_assets
                )
                planned_second = planning.plan_for_coding_cli(
                    snapshot, coding_cli="codex", assets=admitted_assets
                )
                node_plan = planned_first.generation_plans[0]
                self.assertEqual(
                    node_plan.generation_key.asset_identities,
                    (overlay_asset.identity,),
                )
                self.assertEqual(
                    node_plan.generation_key.identity,
                    planned_second.generation_plans[0].generation_key.identity,
                )
                node_adapter = LockedComponentNodePreparationAdapter(
                    model_selector=model_selector,
                    coding_cli="codex",
                )
                projected = node_adapter.project(snapshot, node_plan)
                asset_segments = [
                    segment
                    for segment in projected.authority_segments
                    if segment.authority_kind
                    is ContextAuthorityKind.LOCAL_ASSET_METADATA
                ]
                self.assertEqual(len(asset_segments), 1)
                self.assertNotIn(data, asset_segments[0].content)
                self.assertIn(
                    b"source/word_fixture/words.json", asset_segments[0].content
                )
                context = prepare_component_generation_context(
                    node_plan,
                    authority_segments=projected.authority_segments,
                    framework_envelope=b"envelope",
                    budget=GenerationComplexityBudget(
                        max_prompt_bytes=1_000_000,
                        max_estimated_tokens=250_000,
                        max_document_count=100,
                        max_direct_interface_bytes=100_000,
                        max_dependency_fan_in=20,
                        max_model_attempts=3,
                        max_wall_time_ms=600_000,
                        max_model_tokens=100_000,
                        max_cost_microunits=50_000_000,
                    ),
                )
                self.assertNotIn(data, context.prompt)
                self.assertIn(b"source/word_fixture/words.json", context.prompt)

            verified = verify_source_promotion_evidence(project, projection)
            self.assertEqual(len(verified.authored_asset_bindings), 1)
            records = [
                value
                for path in (project / "provenance/source-promotion").rglob("*.json")
                for value in (json.loads(path.read_text()),)
                if value.get("schema")
                == "urn:literate-ai:schema:v4:source-promotion-provenance"
            ]
            self.assertEqual(len(records), 1)
            SchemaCatalog(Path(__file__).resolve().parents[2] / "schemas/v2").validate(
                records[0]["schema"], records[0]
            )
            audit = next(
                item
                for item in verified.promotion_input_audits
                if any(
                    entry.kind is PromotionInputKind.AUTHORED_ASSET
                    for entry in item.entries
                )
            )
            with self.assertRaises(SourcePromotionError):
                assess_source_exclusion(audit, inventory_source(source))
            assessment = assess_source_exclusion(
                audit,
                inventory_source(source),
                authored_asset_bindings=verified.authored_asset_bindings,
            )
            self.assertTrue(assessment.source_excluded)
            self.assertEqual(
                assessment.reviewed_asset_paths,
                (verified.authored_asset_bindings[0].project_path,),
            )
            for changes in [
                {"byte_count": len(data) + 1},
                {"source_path": "missing.json"},
                {"content_identity": "sha256:" + "0" * 64},
            ]:
                with self.subTest(binding_tamper=changes):
                    with self.assertRaises(SourcePromotionError):
                        assess_source_exclusion(
                            audit,
                            inventory_source(source),
                            authored_asset_bindings=(
                                replace(verified.authored_asset_bindings[0], **changes),
                            ),
                        )
            self.assertEqual((source / "lookup.mjs").read_text(), CODE)
            self.assertEqual((source / "words.json").read_bytes(), data)
