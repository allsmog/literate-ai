"""Stage real project/catalog authority without moving or qualifying source."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import project_initialization as initialization
from literate_ai.adapters import repository_catalogs
from literate_ai.adapters.harness_inventory import (
    HARNESS_WRAPPER_FILENAME,
    legacy_shim_authority,
    render_harness_wrapper,
)
from literate_ai.adapters.lifecycle_lock import _project_lifecycle_custody
from literate_ai.adapters.repository_catalogs import (
    InheritedCatalogFile,
    InheritedCatalogItem,
    InheritedCatalogPlan,
    catalog_imports_for_plan,
    materialize_inherited_catalogs,
    render_inherited_catalogs,
)
from literate_ai.adapters.repository_lineage import (
    FilesystemRepositoryLineageStore,
    RepositoryLineageStoreError,
)
from literate_ai.adapters.retained_layout import (
    RETAINED_LAYOUT_PATH,
    RetainedLayoutDeclaration,
    RetainedLayoutSelection,
    read_retained_layout_declaration,
)
from literate_ai.adapters.retained_layout_action import acquire_initial_metadata_action
from literate_ai.adapters.retained_layout_inventory import (
    observe_original_retained_namespace,
)
from literate_ai.adapters.retained_layout_metadata import render_initial_layout_metadata
from literate_ai.adapters.retained_layout_recovery import (
    RetainedLayoutMetadataIntent,
    prepare_initial_layout_recovery_intent,
)
from literate_ai.contracts import (
    CatalogImportsFile,
    ProjectDefinition,
    ProjectInitializationBaseline,
    ProjectInitializationOrigin,
    RepositoryLineage,
    RepositoryParentSelection,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits
from literate_ai.projects import (
    DEFAULT_MAXIMUM_PROJECT_CONFIGURATION_BYTES,
    ProjectConfigurationStore,
    ProjectError,
    serialize_project_configuration,
)
from tests.support.fixtures_test_repository_lineage import fixture

TIMESTAMP = "2026-11-08T12:00:00+00:00"


def inputs(implementation=".", wrapper="components/retained"):
    parent_selection, _, child, lineage = fixture()
    origin = ProjectInitializationOrigin(
        "https://example.test/framework.git", "a" * 40, "literate-ai", "0.2.0"
    )
    definition = ProjectDefinition(
        project_id="retained",
        version="1.0.0",
        profile="canonical",
        agent_skill="SKILL.md",
        component_roots=("components", "samples"),
        flavor_roots=("flavors",),
        skill_roots=("skills",),
        workflow_roots=("workflows",),
        routing_roots=("routing",),
        documentation_roots=("docs",),
        source_intelligence=initialization._source_intelligence_policy("none"),
        default_flavor_selectors=("+python", "+linux", "+make"),
    )
    catalogs = InheritedCatalogPlan(
        lineage,
        (
            InheritedCatalogItem(
                "skill",
                "agent/align-workers",
                child,
                (
                    InheritedCatalogFile(
                        "skills/agent/align-workers/SKILL.md",
                        b"parent authority \xc3\xa9\n",
                        False,
                    ),
                    InheritedCatalogFile(
                        "skills/agent/align-workers/tool.py",
                        b"print('parent tool')\n",
                        True,
                    ),
                ),
            ),
        ),
    )
    selection = RetainedLayoutSelection.from_values(wrapper, implementation)
    inventory, baseline = {"commands": {}}, {"phases": []}
    retained_metadata = tuple(
        RetainedLayoutMetadataIntent(path, text.encode("utf-8"))
        for path, text in legacy_shim_authority(
            inventory, baseline, wrapper_component=wrapper
        ).items()
    ) + (
        RetainedLayoutMetadataIntent(
            HARNESS_WRAPPER_FILENAME,
            render_harness_wrapper(inventory, legacy_directory=implementation).encode(
                "utf-8"
            ),
        ),
    )
    return dict(
        definition=definition,
        origin=origin,
        parent_selection=parent_selection,
        lineage=lineage,
        catalogs=catalogs,
        selection=selection,
        retained_metadata=retained_metadata,
        materialized_at=TIMESTAMP,
    )


class InitialLayoutMetadataTests(unittest.TestCase):
    def test_root_snapshot_has_exact_finite_partition_and_truthful_pending_baseline(
        self,
    ):
        values = inputs()
        with patch(
            "os.mkdir", side_effect=AssertionError("Rendering must not create paths")
        ):
            files = render_initial_layout_metadata(**values)
        by_path = {item.path: item for item in files}
        declaration = RetainedLayoutDeclaration.from_dict(
            json.loads(by_path[RETAINED_LAYOUT_PATH].content)
        )
        self.assertEqual(declaration.framework_owned_paths, tuple(sorted(by_path)))
        self.assertNotIn("docs", declaration.framework_owned_paths)
        self.assertNotIn("docs/local.md", declaration.framework_owned_paths)
        self.assertFalse(any(path.startswith(".litai-locks/") for path in by_path))
        self.assertEqual(
            by_path["literate.project.json"].content,
            serialize_project_configuration(values["definition"]),
        )
        baseline = ProjectInitializationBaseline.from_dict(
            json.loads(by_path[initialization.INITIALIZATION_BASELINE_FILE].content)
        )
        self.assertEqual(
            {item.path for item in baseline.files},
            set(by_path) - {initialization.INITIALIZATION_BASELINE_FILE},
        )
        for item in baseline.files:
            self.assertEqual(item.size, len(by_path[item.path].content))
            self.assertEqual(
                item.identity.digest,
                hashlib.sha256(by_path[item.path].content).hexdigest(),
            )
        self.assertIn(
            b"authority-review-pending",
            by_path["docs/architecture/design-traceability.md"].content,
        )
        self.assertNotIn("verification/current.json", by_path)
        self.assertNotIn(".literate/legacy-wrapper-parity.json", by_path)
        self.assertNotIn("components/retained/component.lock.json", by_path)

    def test_catalog_provenance_modes_and_payload_match_legacy_owners(self):
        values = inputs()
        plan = values["catalogs"]
        files = render_initial_layout_metadata(**values)
        by_path = {item.path: item for item in files}
        provenance = catalog_imports_for_plan(plan, materialized_at=TIMESTAMP)
        self.assertEqual(
            by_path[CatalogImportsFile.PATH].content, provenance.to_bytes()
        )
        self.assertEqual(
            by_path["skills/agent/align-workers/SKILL.md"].content,
            b"parent authority \xc3\xa9\n",
        )
        self.assertEqual(by_path["skills/agent/align-workers/tool.py"].mode, 0o755)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            provenance.save(root)
            provenance_path = root / CatalogImportsFile.PATH
            before = provenance_path.read_bytes()
            provenance_path.chmod(0o640)
            with patch.object(repository_catalogs, "datetime") as clock:
                clock.now.return_value = datetime.fromisoformat(TIMESTAMP)
                created = materialize_inherited_catalogs(root, plan)
            self.assertEqual(provenance_path.read_bytes(), before)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(provenance_path.stat().st_mode), 0o640)
            rendered = render_inherited_catalogs(plan, materialized_at=TIMESTAMP)
            self.assertEqual(set(created), {item.destination for item in rendered})
            for item in rendered:
                self.assertEqual((root / item.destination).read_bytes(), item.content)

    def test_parent_catalog_and_selected_wrapper_must_match(self):
        values = inputs()
        root_selection = RepositoryParentSelection.root()
        root_lineage = RepositoryLineage(root_selection, (), ())
        for changed in (
            {"parent_selection": root_selection},
            {"catalogs": InheritedCatalogPlan(root_lineage, ())},
            {"selection": RetainedLayoutSelection("components/retained", "../escape")},
            {"selection": RetainedLayoutSelection.from_values("components/other", ".")},
            {"materialized_at": ""},
        ):
            with (
                self.subTest(changed=tuple(changed)),
                self.assertRaises((ValueError, RepositoryLineageStoreError)),
            ):
                render_initial_layout_metadata(**(values | changed))

    def test_duplicate_alias_and_file_directory_overlaps_refuse(self):
        values = inputs()
        for path in (
            "literate.project.json",
            RETAINED_LAYOUT_PATH,
            initialization.INITIALIZATION_BASELINE_FILE,
            "DOCS/foreign.md",
            "docs",
            "components/retained/component.md",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                render_initial_layout_metadata(
                    **(
                        values
                        | {
                            "retained_metadata": values["retained_metadata"]
                            + (RetainedLayoutMetadataIntent(path, b"foreign"),)
                        }
                    )
                )

    def test_root_parent_preserves_absent_import_file(self):
        values = inputs()
        selection = RepositoryParentSelection.root()
        lineage = RepositoryLineage(selection, (), ())
        values.update(
            parent_selection=selection,
            lineage=lineage,
            catalogs=InheritedCatalogPlan(lineage, ()),
        )
        files = render_initial_layout_metadata(**values)
        self.assertNotIn(CatalogImportsFile.PATH, {item.path for item in files})

    def test_oversized_inherited_payload_refuses_before_staging(self):
        values = inputs()
        item = values["catalogs"].items[0]
        oversized = replace(
            item,
            files=(
                InheritedCatalogFile(
                    "skills/agent/align-workers/oversized",
                    b"x" * (16 * 1024 * 1024 + 1),
                    False,
                ),
            ),
        )
        values["catalogs"] = InheritedCatalogPlan(values["lineage"], (oversized,))
        with self.assertRaisesRegex(ValueError, "byte bound"):
            render_initial_layout_metadata(**values)

    def test_manifest_preserves_the_project_stores_smaller_byte_bound(self):
        values = inputs()
        values["definition"] = replace(
            values["definition"],
            component_flavor_selectors={
                f"components/unit-{index}": ("+python",) for index in range(30000)
            },
        )
        self.assertGreater(
            len(serialize_project_configuration(values["definition"])),
            DEFAULT_MAXIMUM_PROJECT_CONFIGURATION_BYTES,
        )
        with self.assertRaises(ProjectError) as raised:
            render_initial_layout_metadata(**values)
        self.assertEqual(raised.exception.code, "project.manifest_too_large")

    @unittest.skipIf(os.name == "nt", "Native symbolic-link control requires POSIX")
    def test_foreign_provenance_parent_refuses_before_legacy_payload_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            root, foreign = base / "project", base / "foreign"
            root.mkdir()
            foreign.mkdir()
            sentinel = foreign / "imports.json"
            sentinel.write_bytes(b"foreign provenance\n")
            (root / ".literate").symlink_to(foreign, target_is_directory=True)
            with self.assertRaises(repository_catalogs.RepositoryCatalogError):
                materialize_inherited_catalogs(root, inputs()["catalogs"])
            self.assertEqual(list(root.iterdir()), [root / ".literate"])
            self.assertEqual(sentinel.read_bytes(), b"foreign provenance\n")


@unittest.skipIf(
    os.name == "nt", "POSIX initial metadata publication remains unqualified"
)
class InitialLayoutMetadataPublicationTests(unittest.TestCase):
    def test_native_root_plain_and_custom_wrapper_metadata_preserve_originals(self):
        for implementation, wrapper in (
            (".", "components/legacy-project-wrapper"),
            ("retained", "components/custom"),
            ("components/custom/implementation", "components/custom"),
        ):
            with (
                self.subTest(implementation=implementation),
                tempfile.TemporaryDirectory() as directory,
            ):
                base = Path(directory).resolve()
                root, store = base / "project", base / "store"
                root.mkdir()
                store.mkdir(mode=0o700)
                (root / "docs").mkdir(mode=0o751)
                source = root / "docs/local.md"
                source.write_bytes(b"original retained source\0")
                source.chmod(0o751)
                os.link(source, root / "source-copy")
                (root / "alias").symlink_to("docs/local.md")
                (root / "empty").mkdir(mode=0o711)
                before = {
                    path: (path.lstat().st_ino, stat.S_IMODE(path.lstat().st_mode))
                    for path in root.rglob("*")
                }
                original = observe_original_retained_namespace(
                    root, RetainedProjectLimits(100, 4096, 32768)
                )
                values = inputs(implementation, wrapper)
                files = render_initial_layout_metadata(**values)
                plan = "sha256:" + "a" * 64
                with _project_lifecycle_custody(
                    root, operation="onboard-adopt", _require_new_primary=True
                ) as custody:
                    intent = prepare_initial_layout_recovery_intent(
                        root,
                        original,
                        custody,
                        recovery_root=store,
                        reviewed_plan_identity=plan,
                        metadata=files,
                    )
                    with acquire_initial_metadata_action(
                        root,
                        original,
                        custody,
                        intent,
                        expected_intent_identity=intent.identity,
                        expected_plan_identity=plan,
                        acknowledge=True,
                    ) as action:
                        self.assertEqual(
                            set(action.publish_all()), {item.path for item in files}
                        )
                for item in files:
                    self.assertEqual((root / item.path).read_bytes(), item.content)
                    self.assertEqual(
                        stat.S_IMODE((root / item.path).stat().st_mode), item.mode
                    )
                for path, expected in before.items():
                    self.assertEqual(
                        (path.lstat().st_ino, stat.S_IMODE(path.lstat().st_mode)),
                        expected,
                    )
                self.assertEqual(source.read_bytes(), b"original retained source\0")
                self.assertEqual(os.readlink(root / "alias"), "docs/local.md")
                self.assertTrue(os.path.samefile(source, root / "source-copy"))
                self.assertEqual(
                    ProjectConfigurationStore(root).read().definition,
                    values["definition"],
                )
                self.assertEqual(
                    FilesystemRepositoryLineageStore(root).load(),
                    (values["parent_selection"], values["lineage"]),
                )
                declaration = read_retained_layout_declaration(root)
                self.assertEqual(declaration.implementation_directory, implementation)
                self.assertEqual(declaration.wrapper_component, wrapper)
                baseline = initialization._initialization_baseline(
                    root,
                    values["origin"],
                    [
                        item.path
                        for item in files
                        if item.path != initialization.INITIALIZATION_BASELINE_FILE
                    ],
                )
                self.assertEqual(
                    json.loads(
                        (
                            root / initialization.INITIALIZATION_BASELINE_FILE
                        ).read_bytes()
                    ),
                    baseline.to_dict(),
                )
                if implementation != ".":
                    self.assertEqual(declaration.framework_owned_paths, ())
                    self.assertFalse((root / implementation).exists())
                self.assertFalse((root / "_legacy").exists())


if __name__ == "__main__":
    unittest.main()
