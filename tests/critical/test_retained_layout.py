"""Legacy retained layout identity and physical path custody."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from literate_ai.adapters.harness_inventory import (
    legacy_shim_authority,
    render_lift_shift_adr,
)
from literate_ai.adapters.retained_layout import (
    LEGACY_WRAPPER_COMPONENT,
    RETAINED_LAYOUT_SCHEMA,
    RetainedLayoutDeclaration,
    RetainedLayoutError,
    RetainedLayoutSelection,
    read_retained_layout_declaration,
    resolve_legacy_implementation,
    resolve_legacy_layout,
    resolve_structural_layout,
)
from literate_ai.contracts import (
    ProjectInitializationBaseline,
    ProjectInitializationBaselineFile,
    canonical_identity,
    canonical_json_bytes,
)


class RetainedLayoutTests(unittest.TestCase):
    def test_lift_shift_adr_names_selected_retained_source(self) -> None:
        def rendered(implementation: str) -> str:
            return render_lift_shift_adr(
                implementation_directory=implementation,
                baseline_identity="sha256:" + "a" * 64,
                parity_identity="sha256:" + "b" * 64,
            )

        self.assertIn(
            "- `components/legacy-project-wrapper/implementation/` is "
            "intentionally load-bearing",
            rendered("components/legacy-project-wrapper/implementation"),
        )
        selected = rendered("scheduler")
        self.assertIn("- `scheduler/` is intentionally load-bearing", selected)
        self.assertNotIn("legacy-project-wrapper/implementation/", selected)
        root_adr = rendered(".")
        self.assertIn(
            "- the retained source partition at the repository root is "
            "intentionally load-bearing",
            root_adr,
        )
        self.assertIn("No root rename or quarantine move is claimed", root_adr)
        self.assertNotIn("Move the complete original tree", root_adr)

    def test_initial_selection_keeps_default_and_refuses_portable_overlap(self) -> None:
        self.assertEqual(
            RetainedLayoutSelection.from_values(
                "components/legacy-project-wrapper",
                "components/legacy-project-wrapper/implementation",
            ).implementation_directory,
            "components/legacy-project-wrapper/implementation",
        )
        for implementation in (
            "components",
            "COMPONENTS",
            "components/SCHEDULER-WRAPPER",
            "components/SCHEDULER-WRAPPER/implementation",
            "COMPONENTS/scheduler-wrapper/implementation",
            "../scheduler",
        ):
            with self.subTest(implementation=implementation):
                with self.assertRaises(RetainedLayoutError):
                    RetainedLayoutSelection.from_values(
                        "components/scheduler-wrapper", implementation
                    )

    def test_shim_authority_uses_selected_wrapper_component(self) -> None:
        inventory = {"commands": {}, "stages": []}
        baseline = {"phases": []}
        selected = legacy_shim_authority(
            inventory, baseline, wrapper_component="components/scheduler-wrapper"
        )
        self.assertIn("components/scheduler-wrapper/component.md", selected)
        self.assertNotIn("components/legacy-project-wrapper/component.md", selected)
        for invalid in ("components", "components/wrapper/child", "../wrapper"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                legacy_shim_authority(inventory, baseline, wrapper_component=invalid)

    def _declared_project(self, root: Path, document: dict) -> None:
        wrapper = root / document["wrapper_component"]
        wrapper.mkdir(parents=True)
        component = legacy_shim_authority(
            {"commands": {}, "stages": []}, {"phases": []}
        )["components/legacy-project-wrapper/component.md"]
        (wrapper / "component.md").write_text(component, encoding="utf-8")
        (root / ".literate").mkdir(exist_ok=True)
        (root / ".literate/retained-layout.json").write_bytes(
            canonical_json_bytes(document) + b"\n"
        )

    def test_structural_resolution_checks_wrapper_role_and_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "scheduler").mkdir()
            document = {
                "schema": RETAINED_LAYOUT_SCHEMA,
                "wrapper_component": "components/scheduler-wrapper",
                "implementation_directory": "scheduler",
                "framework_owned_paths": [],
                "lineage": {"kind": "initial"},
            }
            self._declared_project(root, document)
            lift_shift = {
                "implementation_directory": "scheduler",
                "wrapper_component": "components/scheduler-wrapper",
                "layout_identity": RetainedLayoutDeclaration.from_dict(
                    document
                ).identity,
            }
            layout = resolve_structural_layout(root, lift_shift)
            self.assertEqual(layout.implementation_root, root / "scheduler")
            self.assertEqual(layout.wrapper_root, root / "components/scheduler-wrapper")
            with self.assertRaises(RetainedLayoutError):
                resolve_structural_layout(
                    root, {**lift_shift, "layout_identity": "bad"}
                )
            (layout.wrapper_root / "component.md").write_text(
                (layout.wrapper_root / "component.md")
                .read_text(encoding="utf-8")
                .replace("  - adoption-shim\n", ""),
                encoding="utf-8",
            )
            with self.assertRaises(RetainedLayoutError):
                resolve_structural_layout(root, lift_shift)

    def test_root_layout_requires_current_framework_file_partition(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            previous_identity = canonical_identity({"previous_layout": "scheduler"}).uri
            document = {
                "schema": RETAINED_LAYOUT_SCHEMA,
                "wrapper_component": "components/scheduler-wrapper",
                "implementation_directory": ".",
                "framework_owned_paths": [
                    ".literate/initialization-baseline.json",
                    ".literate/retained-layout.json",
                    "components/scheduler-wrapper/component.md",
                    "docs/framework.md",
                    "literate.project.json",
                ],
                "lineage": {
                    "kind": "relocation",
                    "previous_layout_identity": previous_identity,
                },
            }
            self._declared_project(root, document)
            lift_shift = {
                "implementation_directory": ".",
                "wrapper_component": "components/scheduler-wrapper",
                "layout_identity": RetainedLayoutDeclaration.from_dict(
                    document
                ).identity,
                "previous_layout_identity": previous_identity,
            }
            with self.assertRaises(RetainedLayoutError):
                resolve_structural_layout(root, lift_shift)
            framework = root / "docs/framework.md"
            framework.parent.mkdir()
            framework.write_text("framework\n", encoding="utf-8")
            baseline = ProjectInitializationBaseline(
                origin_identity=canonical_identity({"origin": "test"}),
                template_protocol="literate-ai/project-template@1",
                files=(
                    ProjectInitializationBaselineFile(
                        path="docs/framework.md",
                        size=len(framework.read_bytes()),
                        identity=canonical_identity({"framework": "test"}),
                    ),
                ),
            )
            (root / ".literate/initialization-baseline.json").write_bytes(
                canonical_json_bytes(baseline.to_dict()) + b"\n"
            )
            (root / "literate.project.json").write_text("{}\n", encoding="utf-8")
            self.assertEqual(
                resolve_structural_layout(root, lift_shift).implementation_root, root
            )
            with self.assertRaises(RetainedLayoutError):
                resolve_structural_layout(
                    root, {**lift_shift, "previous_layout_identity": "bad"}
                )
            # Names below a shared ancestor do not establish framework ownership.
            for relative in (
                ".literate/new-framework-file.json",
                ".literate/native/original-source.py",
                "components/original-project/source.py",
                "docs/original-project.md",
            ):
                original = root / relative
                original.parent.mkdir(parents=True, exist_ok=True)
                original.write_text("original input\n", encoding="utf-8")
                resolved = resolve_structural_layout(root, lift_shift)
                self.assertEqual(resolved.implementation_root, root)
                self.assertEqual(
                    resolved.framework_owned_paths,
                    frozenset(document["framework_owned_paths"]),
                )
                self.assertFalse(resolved.is_framework_owned_file(relative))
                self.assertEqual(
                    original.read_text(encoding="utf-8"), "original input\n"
                )
            self.assertEqual(resolved.layout_identity, lift_shift["layout_identity"])
            for relative in document["framework_owned_paths"]:
                self.assertTrue(resolved.is_framework_owned_file(relative))
            for ancestor in (".", ".literate", "components", "docs"):
                self.assertFalse(resolved.is_framework_owned_file(ancestor))
            with self.assertRaises(RetainedLayoutError):
                resolve_legacy_layout(root, lift_shift)

    def test_direct_declaration_refuses_legacy_qualification(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / ".literate").mkdir()
            (root / "scheduler").mkdir()
            self.assertIsNone(read_retained_layout_declaration(root))
            document = {
                "schema": RETAINED_LAYOUT_SCHEMA,
                "wrapper_component": "components/scheduler-wrapper",
                "implementation_directory": "scheduler",
                "framework_owned_paths": [],
                "lineage": {"kind": "initial"},
            }
            path = root / ".literate/retained-layout.json"
            path.write_bytes(canonical_json_bytes(document) + b"\n")
            self.assertEqual(read_retained_layout_declaration(root).to_dict(), document)
            with self.assertRaises(RetainedLayoutError):
                resolve_legacy_implementation(
                    root, {"implementation_directory": "scheduler"}
                )
            path.write_text("{}\n", encoding="utf-8")
            with self.assertRaises(RetainedLayoutError):
                read_retained_layout_declaration(root)

    def test_short_read_cannot_hide_a_noncanonical_declaration_suffix(self) -> None:
        document = {
            "schema": RETAINED_LAYOUT_SCHEMA,
            "wrapper_component": "components/scheduler-wrapper",
            "implementation_directory": "scheduler",
            "framework_owned_paths": [],
            "lineage": {"kind": "initial"},
        }
        prefix = canonical_json_bytes(document) + b"\n"
        real_read = os.read
        for suffix in (b"  \n", b"unread invalid suffix"):
            with (
                self.subTest(suffix=suffix),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory).resolve()
                (root / ".literate").mkdir()
                path = root / ".literate/retained-layout.json"
                payload = prefix + suffix
                path.write_bytes(payload)
                before = path.stat()
                with self.assertRaises(RetainedLayoutError):
                    read_retained_layout_declaration(root)
                with mock.patch(
                    "literate_ai.adapters.retained_layout.os.read",
                    side_effect=lambda descriptor, size: real_read(
                        descriptor, min(size, len(prefix))
                    ),
                ):
                    with self.assertRaises(RetainedLayoutError):
                        read_retained_layout_declaration(root)
                self.assertEqual(path.read_bytes(), payload)
                after = path.stat()
                self.assertEqual(
                    (
                        after.st_dev,
                        after.st_ino,
                        after.st_mode,
                        after.st_size,
                        after.st_mtime_ns,
                    ),
                    (
                        before.st_dev,
                        before.st_ino,
                        before.st_mode,
                        before.st_size,
                        before.st_mtime_ns,
                    ),
                )
                path.write_bytes(prefix)
                self.assertEqual(
                    read_retained_layout_declaration(root).to_dict(), document
                )

    def _assert_changed_declaration_ancestry_refuses(self, level, kind, phase):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            outer = base / "holder"
            root = outer / "project"
            parent = root / ".literate"
            parent.mkdir(parents=True)
            path = parent / "retained-layout.json"
            document = {
                "schema": RETAINED_LAYOUT_SCHEMA,
                "wrapper_component": "components/scheduler-wrapper",
                "implementation_directory": "scheduler",
                "framework_owned_paths": [],
                "lineage": {"kind": "initial"},
            }
            payload = canonical_json_bytes(document) + b"\n"
            path.write_bytes(payload)
            self.assertEqual(read_retained_layout_declaration(root).to_dict(), document)
            before_file = path.stat()
            selected = {"metadata": parent, "project": root, "ancestor": outer}[level]
            before_directory = selected.lstat()
            saved = selected.with_name(selected.name + "-saved")
            changed = []

            def replace_ancestor():
                if changed:
                    return
                selected.rename(saved)
                if kind == "symlink":
                    try:
                        selected.symlink_to(saved, target_is_directory=True)
                    except (OSError, NotImplementedError) as exc:
                        self.skipTest(f"symlinks unavailable: {exc}")
                else:
                    selected.mkdir()
                    if level == "metadata":
                        os.link(saved / path.name, path)
                    elif level == "project":
                        (saved / ".literate").rename(parent)
                    else:
                        (saved / "project").rename(root)
                changed.append(True)

            real_open, real_encode = os.open, canonical_json_bytes

            def scheduled_open(selected_path, *args, **kwargs):
                if phase == "open" and selected_path in (path, path.name):
                    replace_ancestor()
                return real_open(selected_path, *args, **kwargs)

            def scheduled_encode(value):
                encoded = real_encode(value)
                if phase == "encode":
                    replace_ancestor()
                return encoded

            with (
                mock.patch(
                    "literate_ai.adapters.retained_layout.os.open",
                    side_effect=scheduled_open,
                ),
                mock.patch(
                    "literate_ai.adapters.retained_layout.canonical_json_bytes",
                    side_effect=scheduled_encode,
                ),
            ):
                with self.assertRaises(RetainedLayoutError):
                    read_retained_layout_declaration(root)
            self.assertTrue(changed)
            after_file, after_directory = path.stat(), selected.lstat()
            self.assertEqual(path.read_bytes(), payload)
            self.assertEqual(
                (
                    after_file.st_dev,
                    after_file.st_ino,
                    after_file.st_size,
                    after_file.st_mtime_ns,
                ),
                (
                    before_file.st_dev,
                    before_file.st_ino,
                    before_file.st_size,
                    before_file.st_mtime_ns,
                ),
            )
            self.assertNotEqual(
                (after_directory.st_dev, after_directory.st_ino),
                (before_directory.st_dev, before_directory.st_ino),
            )

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_declaration_reader_refuses_symlink_ancestry_changes(self) -> None:
        for level in ("metadata", "project", "ancestor"):
            for phase in ("open", "encode"):
                with self.subTest(level=level, phase=phase):
                    self._assert_changed_declaration_ancestry_refuses(
                        level, "symlink", phase
                    )

    def test_declaration_reader_refuses_direct_ancestry_replacement(self) -> None:
        for level in ("metadata", "project", "ancestor"):
            for phase in ("open", "encode"):
                with self.subTest(level=level, phase=phase):
                    self._assert_changed_declaration_ancestry_refuses(
                        level, "directory", phase
                    )

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_declaration_reader_refuses_redirected_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / ".literate").mkdir()
            target = root / "other.json"
            target.write_text("{}\n", encoding="utf-8")
            try:
                (root / ".literate/retained-layout.json").symlink_to(target)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlinks unavailable: {exc}")
            with self.assertRaises(RetainedLayoutError):
                read_retained_layout_declaration(root)

    def test_declared_plain_and_root_layouts_keep_distinct_ownership(self) -> None:
        plain = {
            "schema": RETAINED_LAYOUT_SCHEMA,
            "wrapper_component": "components/scheduler-wrapper",
            "implementation_directory": "scheduler",
            "framework_owned_paths": [],
            "lineage": {"kind": "initial"},
        }
        declared = RetainedLayoutDeclaration.from_dict(plain)
        self.assertEqual(declared.to_dict(), plain)
        root = {
            **plain,
            "implementation_directory": ".",
            "framework_owned_paths": [
                ".literate/initialization-baseline.json",
                ".literate/retained-layout.json",
                "components/scheduler-wrapper/component.md",
                "literate.project.json",
            ],
            "lineage": {
                "kind": "relocation",
                "previous_layout_identity": declared.identity,
            },
        }
        relocated = RetainedLayoutDeclaration.from_dict(root)
        self.assertEqual(relocated.previous_layout_identity, declared.identity)
        self.assertEqual(relocated.to_dict(), root)
        self.assertNotEqual(relocated.identity, declared.identity)

    def test_declaration_refuses_aliases_and_ambiguous_ownership(self) -> None:
        base = {
            "schema": RETAINED_LAYOUT_SCHEMA,
            "wrapper_component": "components/scheduler-wrapper",
            "implementation_directory": ".",
            "framework_owned_paths": [
                ".literate/initialization-baseline.json",
                ".literate/retained-layout.json",
                "components/scheduler-wrapper/component.md",
                "literate.project.json",
            ],
            "lineage": {"kind": "initial"},
        }
        variants = (
            {**base, "wrapper_component": "components/CON"},
            {**base, "wrapper_component": "components/scheduler-wrapper/child"},
            {**base, "implementation_directory": "components"},
            {**base, "implementation_directory": "components/scheduler-wrapper"},
            {**base, "framework_owned_paths": base["framework_owned_paths"][:-1]},
            {
                **base,
                "framework_owned_paths": [
                    *base["framework_owned_paths"],
                    "COMPONENTS/SCHEDULER-WRAPPER/component.md",
                ],
            },
            {
                **base,
                "lineage": {
                    "kind": "relocation",
                    "previous_layout_identity": "bad",
                },
            },
        )
        for variant in variants:
            with self.subTest(variant=variant), self.assertRaises(RetainedLayoutError):
                RetainedLayoutDeclaration.from_dict(variant)

    def test_preserves_legacy_coordinate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            coordinate = "components/legacy-project-wrapper/implementation"
            implementation = root.joinpath(*coordinate.split("/"))
            implementation.mkdir(parents=True)
            spelling, resolved = resolve_legacy_implementation(
                root,
                {"implementation_directory": coordinate},
            )
            self.assertEqual(spelling, coordinate)
            self.assertEqual(resolved, implementation)
            layout = resolve_legacy_layout(
                root, {"implementation_directory": coordinate}
            )
            self.assertEqual(layout.wrapper_component, LEGACY_WRAPPER_COMPONENT)
            self.assertEqual(layout.wrapper_root, implementation.parent)
            self.assertEqual(layout.implementation_root, implementation)

    def test_rejects_cross_host_aliases_and_root_without_declaration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "source").mkdir()
            for coordinate in (
                ".",
                "source",
                "source/../source",
                "source//",
                "C:/source",
                "source\\file",
                "CON",
            ):
                with (
                    self.subTest(coordinate=coordinate),
                    self.assertRaises(RetainedLayoutError),
                ):
                    resolve_legacy_implementation(
                        root, {"implementation_directory": coordinate}
                    )

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_rejects_redirected_ancestor_and_final_directory(self) -> None:
        coordinate = "components/legacy-project-wrapper/implementation"
        for redirected in ("root", "ancestor", "final"):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                selected_root = root
                try:
                    if redirected == "root":
                        (root / "real" / coordinate).mkdir(parents=True)
                        selected_root = root / "alias"
                        selected_root.symlink_to(
                            root / "real", target_is_directory=True
                        )
                    elif redirected == "ancestor":
                        (root / "real/legacy-project-wrapper/implementation").mkdir(
                            parents=True
                        )
                        (root / "components").symlink_to(
                            root / "real", target_is_directory=True
                        )
                    else:
                        (root / "real/implementation").mkdir(parents=True)
                        wrapper = root / LEGACY_WRAPPER_COMPONENT
                        wrapper.mkdir(parents=True)
                        (wrapper / "implementation").symlink_to(
                            root / "real/implementation", target_is_directory=True
                        )
                except (OSError, NotImplementedError) as exc:
                    self.skipTest(f"symlinks unavailable: {exc}")
                with (
                    self.subTest(redirected=redirected),
                    self.assertRaises(RetainedLayoutError),
                ):
                    resolve_legacy_implementation(
                        selected_root, {"implementation_directory": coordinate}
                    )

    def test_selection_rejects_reserved_framework_roots(self) -> None:
        for reserved in (
            ".git",
            ".literate",
            ".litai-locks",
            "literate.project.json",
            "litai.harness.mk",
            "flavors",
            "workflows",
            "routing",
            "skills",
            "mcps",
            ".LITERATE/sub",
        ):
            with (
                self.subTest(reserved=reserved),
                self.assertRaises(RetainedLayoutError),
            ):
                RetainedLayoutSelection.from_values(None, reserved)

    def test_structural_resolution_refuses_ambiguous_legacy_wrappers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            component_md = legacy_shim_authority(
                {"commands": {}, "stages": []}, {"phases": []}
            )["components/legacy-project-wrapper/component.md"]
            for name in ("legacy-project-wrapper", "second-wrapper"):
                wrapper = root / "components" / name
                wrapper.mkdir(parents=True)
                (wrapper / "component.md").write_text(component_md, encoding="utf-8")
            (root / "components/legacy-project-wrapper/implementation").mkdir()
            with self.assertRaises(RetainedLayoutError):
                resolve_structural_layout(
                    root,
                    {
                        "state": "passed",
                        "implementation_directory": (
                            "components/legacy-project-wrapper/implementation"
                        ),
                    },
                )

    def test_qualified_resolution_refuses_unqualified_and_overlapping_root_scope(
        self,
    ) -> None:
        from literate_ai.adapters.retained_layout import (
            RETAINED_LAYOUT_PATH,
            resolve_qualified_retained_layout,
        )
        from literate_ai.contracts import ProjectDefinition
        from literate_ai.projects import ProjectConfigurationStore, discover_project
        from tests.support.fixtures_test_source_cache import (
            _source_intelligence_policy,
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            ProjectConfigurationStore(root).create(
                ProjectDefinition(
                    project_id="qual-check",
                    version="1.0.0",
                    profile="canonical",
                    agent_skill="SKILL.md",
                    component_roots=("components",),
                    flavor_roots=("flavors",),
                    skill_roots=("skills",),
                    workflow_roots=("workflows",),
                    routing_roots=(),
                    documentation_roots=("docs",),
                    source_intelligence=_source_intelligence_policy(),
                )
            )
            wrapper = root / "components/root-wrapper"
            wrapper.mkdir(parents=True)
            component_md = legacy_shim_authority(
                {"commands": {}, "stages": []},
                {"phases": []},
                wrapper_component="components/root-wrapper",
            )["components/root-wrapper/component.md"]
            (wrapper / "component.md").write_text(component_md, encoding="utf-8")
            (root / ".literate").mkdir()
            (root / "app.py").write_text("print('ok')\n", encoding="utf-8")
            import hashlib

            from literate_ai.contracts import ContentIdentity

            manifest_bytes = (root / "literate.project.json").read_bytes()
            (root / ".literate/initialization-baseline.json").write_bytes(
                canonical_json_bytes(
                    ProjectInitializationBaseline(
                        origin_identity=ContentIdentity.parse_uri("sha256:" + "a" * 64),
                        template_protocol="literate-ai/project-template@1",
                        files=(
                            ProjectInitializationBaselineFile(
                                path="literate.project.json",
                                size=len(manifest_bytes),
                                identity=ContentIdentity.parse_uri(
                                    "sha256:"
                                    + hashlib.sha256(manifest_bytes).hexdigest()
                                ),
                            ),
                        ),
                    ).to_dict()
                )
                + b"\n"
            )
            owned = (
                ".literate/initialization-baseline.json",
                ".literate/legacy-lift-shift.json",
                ".literate/retained-layout.json",
                "components/root-wrapper/component.md",
                "literate.project.json",
            )
            decl = RetainedLayoutDeclaration(
                wrapper_component="components/root-wrapper",
                implementation_directory=".",
                framework_owned_paths=owned,
                previous_layout_identity=None,
            )
            (root / RETAINED_LAYOUT_PATH).write_bytes(
                canonical_json_bytes(decl.to_dict()) + b"\n"
            )
            lift_shift = {
                "schema": "literate-ai/legacy-lift-shift@1",
                "state": "relocated-unqualified",
                "implementation_directory": ".",
                "wrapper_component": "components/root-wrapper",
                "layout_identity": decl.identity,
            }
            (root / ".literate/legacy-lift-shift.json").write_bytes(
                canonical_json_bytes(lift_shift) + b"\n"
            )
            # Structural resolution accepts relocated-unqualified for readmission.
            structural = resolve_structural_layout(root, lift_shift)
            self.assertTrue(structural.is_root_placement)
            project = discover_project(root)
            self.assertIsNotNone(project)
            assert project is not None
            docs = {
                "lift_shift": {"value": lift_shift},
                "baseline": {"value": {"state": "passed"}},
                "parity": {
                    "value": {
                        "schema": "literate-ai/legacy-wrapper-parity@2",
                        "state": "passed",
                    }
                },
                "inventory": {
                    "value": {
                        "source_scope": {
                            "schema": "literate-ai/retained-source-scope@1",
                            "paths": ["app.py"],
                        }
                    }
                },
            }
            # Qualification MUST refuse relocated-unqualified!
            with self.assertRaises(RetainedLayoutError):
                resolve_qualified_retained_layout(project, docs)

            # Even when lift_shift is passed, overlapping source_scope MUST refuse!
            lift_shift_passed = {**lift_shift, "state": "passed"}
            (root / ".literate/legacy-lift-shift.json").write_bytes(
                canonical_json_bytes(lift_shift_passed) + b"\n"
            )
            docs["lift_shift"] = {"value": lift_shift_passed}
            docs["inventory"] = {
                "value": {
                    "source_scope": {
                        "schema": "literate-ai/retained-source-scope@1",
                        "paths": ["app.py", "literate.project.json"],
                    }
                }
            }
            with self.assertRaises(RetainedLayoutError):
                resolve_qualified_retained_layout(project, docs)

            # Disjoint source_scope with passed baseline/parity/lift_shift succeeds!
            from literate_ai.adapters.harness_tree import capture_retained_source_scope

            valid_scope = capture_retained_source_scope(
                root,
                excluded_files=structural.effective_excluded_files(project),
            )
            docs["inventory"] = {"value": {"source_scope": valid_scope}}
            qualified = resolve_qualified_retained_layout(project, docs)
            self.assertTrue(qualified.is_root_placement)
            self.assertEqual(qualified.wrapper_component, "components/root-wrapper")
