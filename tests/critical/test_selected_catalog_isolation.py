"""Native retained source must not become framework catalog authority."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters.component_lock_planning import (
    component_catalog_manifest_paths,
)
from literate_ai.adapters.project_validation import FilesystemProjectValidationAdapter
from literate_ai.adapters.retained_catalog import selected_catalog_namespace
from literate_ai.adapters.retained_layout import RetainedLayoutDeclaration
from literate_ai.adapters.selected_harness_source import capture_selected_harness_source
from literate_ai.application.agent_skill_catalog import AgentSkillCatalog
from literate_ai.contracts import canonical_json_bytes
from literate_ai.project_authority_graph import project_authority_graph
from literate_ai.projects import ProjectError, discover_project, project_skill_catalog
from tests.critical import test_complete_harness_source as fixtures


def original_catalog_source(root):
    for relative in (
        "components/external/component.md",
        "flavors/external/flavor.md",
        "skills/agent/external/SKILL.md",
        "skills/specification-to-source/external/SKILL.md",
        "skills/agent/align-workers/skill.json",
        "workflows/external/workflow.md",
        "routing/external.json",
        "mcps/external/mcp.md",
        "docs/external.md",
    ):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"original retained bytes, not framework authoring\n")
        (path.parent / "original-link").symlink_to(
            os.path.relpath(root / "main.py", path.parent)
        )


@unittest.skipIf(os.name == "nt", "requires native POSIX selected source placement")
class SelectedCatalogIsolationTests(unittest.TestCase):
    def fixture(self, implementation="."):
        fixture = fixtures.CompleteHarnessSourceTests("runTest")
        self.addCleanup(fixture.doCleanups)
        return fixture.fixture(implementation, prepare_source=original_catalog_source)

    def validate(self, root):
        return FilesystemProjectValidationAdapter().validate(
            root,
            require_authority_review=False,
            include_test_receipt=False,
            synchronize_source_intelligence=False,
        )

    def assert_source_separate(self, implementation):
        case, source, expected = self.fixture(implementation)
        self.assertEqual(source.tree, expected)
        excluded = (
            (source.implementation_root,)
            if implementation != "."
            else tuple(
                case.root / relative
                for relative in (
                    "components/external",
                    "flavors/external",
                    "skills/agent/external",
                    "skills/specification-to-source/external",
                    "workflows/external",
                    "mcps/external",
                )
            )
        )
        scandir = os.scandir

        def authority_scandir(path):
            if isinstance(path, (str, Path)) and any(
                Path(path).is_relative_to(root) for root in excluded
            ):
                raise AssertionError("catalog discovery entered retained source")
            return scandir(path)

        with patch("os.scandir", side_effect=authority_scandir):
            self.validate(case.root)
            graph = project_authority_graph(case.root)
        project = discover_project(case.root)
        manifests = component_catalog_manifest_paths(
            project.roots("component"), boundary=case.root
        )
        self.assertEqual(manifests, (case.root / "components/chosen/component.md",))
        self.assertFalse(
            any(
                "external" in str(item.logical_manifest)
                for item in project_skill_catalog(project).skills
            )
        )
        self.assertEqual(
            dict(
                next(
                    node for node in graph.nodes if node.node_id == "repository:project"
                ).properties
            )["retained_catalog_coordinates"],
            selected_catalog_namespace(case.root).coordinate_identity,
        )
        future = source.implementation_root / "skills/agent/future/SKILL.md"
        future.parent.mkdir(parents=True)
        future.write_bytes(b"future retained input\n")
        current = capture_selected_harness_source(
            case.root, runtime_origin=source.runtime_origin
        )
        self.assertIn(
            "skills/agent/future/SKILL.md", {row.path for row in current.tree.members}
        )
        self.assertNotEqual(current.tree, source.tree)
        self.validate(case.root)
        self.assertEqual(project_authority_graph(case.root).identity, graph.identity)
        self.assertFalse((source.implementation_root / "MUST-NOT-RUN").exists())

    def test_root_and_standard_directory_layouts_keep_original_taxonomy_as_source(self):
        for implementation in (
            ".",
            "retained",
            "nested/source",
            "components/chosen/implementation",
        ):
            with self.subTest(implementation=implementation):
                self.assert_source_separate(implementation)

    def test_implementation_inside_each_catalog_is_pruned_by_coordinate(self):
        for catalog in ("skills", "flavors", "docs", "workflows", "routing", "mcps"):
            with self.subTest(catalog=catalog):
                self.assert_source_separate(catalog + "/retained")

    def test_missing_layout_inputs_and_redirected_authority_refuse(self):
        for relative in (
            ".literate/retained-layout.json",
            ".literate/legacy-lift-shift.json",
            ".literate/initialization-baseline.json",
            "components/chosen/component.md",
            "skills/agent/align-workers/SKILL.md",
        ):
            with self.subTest(relative=relative):
                case, source, _ = self.fixture()
                path = case.root / relative
                path.unlink()
                if not relative.startswith(".literate/"):
                    path.symlink_to(source.implementation_root / "main.py")
                with self.assertRaises(ProjectError):
                    project_skill_catalog(discover_project(case.root))

    def test_layout_currentness_uses_bytes_and_accepts_restoration(self):
        case, _, _ = self.fixture()
        namespace = selected_catalog_namespace(case.root)
        path = case.root / ".literate/legacy-lift-shift.json"
        original = path.read_bytes()
        before = path.stat()
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
        namespace.require_current()
        path.write_bytes(original.replace(b"placed-awaiting", b"edited-awaiting"))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaises(ProjectError):
            namespace.require_current()
        path.write_bytes(original)
        namespace.require_current()

    def test_closing_skill_capture_refuses_changed_layout_bytes(self):
        case, _, _ = self.fixture()
        project = discover_project(case.root)
        original = AgentSkillCatalog.discover
        path = case.root / ".literate/legacy-lift-shift.json"

        def mutate(*args, **kwargs):
            result = original(*args, **kwargs)
            path.write_bytes(
                path.read_bytes().replace(b"placed-awaiting", b"edited-awaiting")
            )
            return result

        with patch.object(AgentSkillCatalog, "discover", side_effect=mutate):
            with self.assertRaises(ProjectError):
                project_skill_catalog(project)

    def test_generated_metadata_ownership_does_not_feed_back_into_graph_hash(self):
        case, _, _ = self.fixture()
        before = project_authority_graph(case.root)
        declaration_path = case.root / ".literate/retained-layout.json"
        value = json.loads(declaration_path.read_bytes())
        generated = ".literate/generated-authority.json"
        (case.root / generated).write_bytes(
            canonical_json_bytes({"authority_identity": before.identity})
        )
        value["framework_owned_paths"] = sorted(
            [*value["framework_owned_paths"], generated]
        )
        declaration = RetainedLayoutDeclaration.from_dict(value)
        declaration_path.write_bytes(
            canonical_json_bytes(declaration.to_dict()) + b"\n"
        )
        lift_path = case.root / ".literate/legacy-lift-shift.json"
        lift = json.loads(lift_path.read_bytes())
        lift["layout_identity"] = declaration.identity
        lift_path.write_bytes(canonical_json_bytes(lift) + b"\n")
        self.assertEqual(project_authority_graph(case.root).identity, before.identity)
