"""Provenance-checked retained wrapper coordinates across catalog layouts."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from literate_ai.adapters.retained_harness_receipts import (
    RetainedHarnessReceiptError,
    retained_wrapper_path,
)
from literate_ai.adapters.retained_layout import resolve_legacy_layout
from literate_ai.adapters.retained_scope_refresh import _metadata_coordinate
from literate_ai.contracts import (
    ContentIdentity,
    ProjectInitializationBaseline,
    ProjectInitializationBaselineFile,
    ProjectInitializationOrigin,
    canonical_json_bytes,
)
from literate_ai.projects import ProjectConfigurationStore, load_project
from tests.support import fixtures_test_project_configuration


class RetainedWrapperCoordinateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.wrapper = "components/legacy-project-wrapper"
        self.origin = ProjectInitializationOrigin(
            "https://example.test/framework.git", "a" * 40, "literate-ai", "1.3.1"
        )
        historical = b"historical initializer bytes; not a current-byte pin\n"
        identity = ContentIdentity.parse_uri(
            "sha256:" + hashlib.sha256(historical).hexdigest()
        )
        self.placed_paths = (
            f"litai/{self.wrapper}/component.md",
            "litai/litai.harness.mk",
        )
        self.baseline = ProjectInitializationBaseline(
            self.origin.identity,
            "literate-ai/project-template@1",
            tuple(
                ProjectInitializationBaselineFile(name, len(historical), identity)
                for name in self.placed_paths
            ),
        )

    def _create_project(self, *, contained: bool, mixed: bool = False):
        definition = fixtures_test_project_configuration._definition()
        if contained:
            definition = replace(
                definition,
                framework_directory="litai",
                component_roots=(
                    ("components", "litai/components", "samples", "litai/samples")
                    if mixed
                    else ("litai/components", "litai/samples")
                ),
                skill_roots=("litai/skills",),
                workflow_roots=("litai/workflows",),
                routing_roots=("litai/routing",),
            )
        ProjectConfigurationStore(self.root).create(definition)
        return load_project(self.root)

    def _write_pair(self, baseline: ProjectInitializationBaseline | None = None):
        directory = self.root / "litai/.literate"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "initialization-origin.json").write_bytes(
            canonical_json_bytes(self.origin.to_dict()) + b"\n"
        )
        (directory / "initialization-baseline.json").write_bytes(
            canonical_json_bytes((baseline or self.baseline).to_dict()) + b"\n"
        )

    def _write_placed_bundle(self):
        for relative in self.placed_paths:
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"placed wrapper\n")

    def test_original_root_control_selects_root_wrapper(self):
        project = self._create_project(contained=False)
        root_wrapper = self.root / "litai.harness.mk"
        root_wrapper.write_bytes(b"root wrapper\n")
        self.assertEqual(retained_wrapper_path(project), root_wrapper)
        self.assertEqual(
            _metadata_coordinate(self.root, "litai.harness.mk"), "litai.harness.mk"
        )

    def test_contained_only_control_selects_contained_wrapper(self):
        project = self._create_project(contained=True, mixed=False)
        placed = self.root / "litai" / "litai.harness.mk"
        placed.write_bytes(b"placed wrapper\n")
        self.assertEqual(retained_wrapper_path(project), placed)
        self.assertEqual(
            _metadata_coordinate(self.root, "litai.harness.mk"),
            "litai/litai.harness.mk",
        )

    def test_mixed_unmigrated_control_keeps_root_wrapper_and_rejects_unrecorded_copy(
        self,
    ):
        project = self._create_project(contained=True, mixed=True)
        (self.root / "litai" / "litai.harness.mk").write_bytes(b"unrecorded copy\n")
        with self.assertRaises(RetainedHarnessReceiptError) as caught:
            retained_wrapper_path(project)
        self.assertEqual(caught.exception.code, "retained_receipt.wrapper_invalid")
        root_wrapper = self.root / "litai.harness.mk"
        root_wrapper.write_bytes(b"root wrapper\n")
        self.assertEqual(retained_wrapper_path(project), root_wrapper)

    def test_mixed_recorded_placement_selects_placed_wrapper_and_component_consistently(
        self,
    ):
        project = self._create_project(contained=True, mixed=True)
        self._write_pair()
        self._write_placed_bundle()
        implementation = self.root / self.wrapper / "implementation"
        implementation.mkdir(parents=True)
        source = implementation / "main.py"
        source.write_bytes(b"print('retained source')\n")
        before = source.read_bytes(), source.stat().st_ino

        placed = self.root / "litai" / "litai.harness.mk"
        self.assertEqual(retained_wrapper_path(project), placed)
        self.assertEqual(
            _metadata_coordinate(self.root, "litai.harness.mk"),
            "litai/litai.harness.mk",
        )
        layout = resolve_legacy_layout(
            self.root, {"implementation_directory": f"{self.wrapper}/implementation"}
        )
        self.assertEqual(layout.wrapper_component, f"litai/{self.wrapper}")
        self.assertEqual(layout.wrapper_root, self.root / "litai" / self.wrapper)
        self.assertEqual(layout.implementation_root, implementation)
        self.assertEqual((source.read_bytes(), source.stat().st_ino), before)

    def test_shadowing_root_wrapper_and_partial_provenance_refuse_as_ambiguous(self):
        project = self._create_project(contained=True, mixed=True)
        self._write_pair()
        self._write_placed_bundle()
        (self.root / "litai.harness.mk").write_bytes(b"placed wrapper\n")
        with self.assertRaises(RetainedHarnessReceiptError) as caught:
            retained_wrapper_path(project)
        self.assertEqual(caught.exception.code, "retained_receipt.wrapper_ambiguous")

        (self.root / "litai.harness.mk").unlink()
        self._write_pair(replace(self.baseline, files=(self.baseline.files[1],)))
        with self.assertRaises(RetainedHarnessReceiptError) as caught:
            retained_wrapper_path(project)
        self.assertEqual(caught.exception.code, "retained_receipt.wrapper_ambiguous")

    def test_corrupt_provenance_missing_and_symlink_wrapper_refuse_as_invalid(self):
        project = self._create_project(contained=True, mixed=True)
        self._write_pair()
        with self.assertRaises(RetainedHarnessReceiptError) as caught:
            retained_wrapper_path(project)
        self.assertEqual(caught.exception.code, "retained_receipt.wrapper_invalid")

        self._write_placed_bundle()
        wrong = replace(self.origin, git_revision="b" * 40)
        self._write_pair(replace(self.baseline, origin_identity=wrong.identity))
        with self.assertRaises(RetainedHarnessReceiptError) as caught:
            retained_wrapper_path(project)
        self.assertEqual(caught.exception.code, "retained_receipt.wrapper_invalid")

        if hasattr(os, "symlink"):
            self._write_pair()
            placed = self.root / "litai" / "litai.harness.mk"
            target = self.root / "outside.mk"
            target.write_bytes(b"outside\n")
            placed.unlink()
            try:
                placed.symlink_to(target)
            except (OSError, NotImplementedError):
                return
            with self.assertRaises(RetainedHarnessReceiptError) as caught:
                retained_wrapper_path(project)
            self.assertEqual(caught.exception.code, "retained_receipt.wrapper_invalid")
