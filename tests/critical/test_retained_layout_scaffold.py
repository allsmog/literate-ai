"""Publish real packaged scaffold bytes without quarantining retained source."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from literate_ai.adapters import project_initialization as initialization
from literate_ai.adapters.lifecycle_lock import _project_lifecycle_custody
from literate_ai.adapters.project_scaffold_placement import ScaffoldLayout
from literate_ai.adapters.retained_layout_action import acquire_initial_metadata_action
from literate_ai.adapters.retained_layout_inventory import (
    observe_original_retained_namespace,
)
from literate_ai.adapters.retained_layout_recovery import (
    prepare_initial_layout_recovery_intent,
)
from literate_ai.contracts import ProjectInitializationOrigin, RepositoryParentSelection
from literate_ai.contracts.retained_project import RetainedProjectLimits


class ScaffoldRenderingTests(unittest.TestCase):
    def test_selected_flavors_and_documents_are_passive_immutable_bytes(self):
        files = initialization.render_initialization_template_files(
            frozenset({"lang-python", "build-make", "os-linux"})
        )
        by_path = {item.path: item.content for item in files}
        self.assertIn("flavors/lang-python/flavor.md", by_path)
        self.assertIn("flavors/os-base/flavor.md", by_path)
        self.assertNotIn("flavors/lang-rust/flavor.md", by_path)
        self.assertNotIn("components/document-pair/component.md", by_path)
        self.assertNotIn("samples/hello-component/component.md", by_path)
        self.assertNotIn("literate.project.json", by_path)
        self.assertFalse(any("current.json" in path for path in by_path))
        self.assertEqual(len(by_path), len(files))
        with self.assertRaises(AttributeError):
            files[0].content = b"changed"
        normal = {
            item.path: item.content
            for item in initialization.render_initialization_document_files(
                converted=False
            )
        }
        adopted = {
            item.path: item.content
            for item in initialization.render_initialization_document_files(
                converted=True
            )
        }
        self.assertNotEqual(normal["docs/README.md"], adopted["docs/README.md"])
        self.assertIn(
            b"0001-legacy-project-lift-and-shift.md", adopted["docs/README.md"]
        )
        self.assertEqual(
            set(path for path in normal if normal[path] != adopted[path]),
            {"docs/README.md"},
        )

    def test_legacy_initialization_matches_rendered_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory).resolve() / "project"
            initialization.FilesystemProjectInitializationAdapter(
                standard_binding_provider=lambda: None,
                initialization_origin_provider=lambda: ProjectInitializationOrigin(
                    repository_url="https://example.test/framework.git",
                    git_revision="a" * 40,
                    distribution_name="literate-ai",
                    distribution_version="0.2.0",
                ),
            ).initialize(
                target,
                flavor_selectors=("+linux", "+python", "+make"),
                bootstrap_tools=False,
                parent_selection=RepositoryParentSelection.root(),
                layout=ScaffoldLayout.LEGACY_ROOT_FIXTURE,
            )
            review = initialization.FilesystemProjectValidationAdapter().validate(
                target, require_authority_review=True
            )["authority_review"]
            self.assertEqual(review["state"], "current")
            files = (
                initialization.render_initialization_template_files(
                    frozenset({"os-linux", "lang-python", "build-make"})
                )
                + initialization.render_initialization_template_files(
                    frozenset(), starter=True
                )
                + initialization.render_initialization_document_files(converted=False)
            )
            for item in files:
                with self.subTest(path=item.path):
                    expected = item.content
                    if item.path == review["document"]:
                        pending = b"<!-- literate-ai:authority-review-pending -->"
                        self.assertEqual(expected.count(pending), 1)
                        expected = expected.replace(
                            pending, review["expected_marker"].encode("utf-8"), 1
                        )
                    self.assertEqual((target / item.path).read_bytes(), expected)


@unittest.skipIf(os.name == "nt", "POSIX metadata publication remains unqualified")
class ScaffoldPublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root, self.store = self.base / "project", self.base / "store"
        self.root.mkdir()
        self.store.mkdir(mode=0o700)
        (self.root / "docs").mkdir(mode=0o751)
        (self.root / ".literate").mkdir(mode=0o750)
        (self.root / "docs/local.md").write_bytes(b"retained local documentation\n")
        (self.root / ".literate/operator.dat").write_bytes(b"retained private input\0")
        source = self.root / "source.bin"
        source.write_bytes(b"retained bytes\0")
        source.chmod(0o751)
        os.link(source, self.root / "source-copy.bin")
        (self.root / "source-alias.bin").symlink_to("source.bin")
        (self.root / "empty").mkdir(mode=0o711)
        self.original = observe_original_retained_namespace(
            self.root, RetainedProjectLimits(100, 4096, 32768)
        )
        self.plan = "sha256:" + "a" * 64
        # Exercise every packaged Flavor, not just the small default scaffold.
        self.metadata = initialization.render_initialization_template_files(
            frozenset(initialization._FLAVOR_DIRECTORY_BY_CANONICAL.values())
        ) + initialization.render_initialization_document_files(converted=True)

    def prepare(self, custody):
        return prepare_initial_layout_recovery_intent(
            self.root,
            self.original,
            custody,
            recovery_root=self.store,
            reviewed_plan_identity=self.plan,
            metadata=self.metadata,
        )

    def acquire(self, custody, intent):
        return acquire_initial_metadata_action(
            self.root,
            self.original,
            custody,
            intent,
            expected_intent_identity=intent.identity,
            expected_plan_identity=self.plan,
            acknowledge=True,
        )

    def test_actual_complete_packaged_scaffold_preserves_source_and_shared_parents(
        self,
    ):
        before = {
            path: (path.lstat().st_ino, stat.S_IMODE(path.lstat().st_mode))
            for path in self.root.rglob("*")
        }
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            intent = self.prepare(custody)
            with self.acquire(custody, intent) as action:
                published = action.publish_all()
                self.assertEqual(set(published), {item.path for item in self.metadata})
                for item in self.metadata:
                    self.assertEqual((self.root / item.path).read_bytes(), item.content)
                    self.assertEqual(
                        stat.S_IMODE((self.root / item.path).stat().st_mode), item.mode
                    )
        for path, expected in before.items():
            self.assertEqual(
                (path.lstat().st_ino, stat.S_IMODE(path.lstat().st_mode)), expected
            )
        self.assertEqual((self.root / "source.bin").read_bytes(), b"retained bytes\0")
        self.assertEqual(os.readlink(self.root / "source-alias.bin"), "source.bin")
        self.assertTrue(
            os.path.samefile(self.root / "source.bin", self.root / "source-copy.bin")
        )
        self.assertEqual(list((self.root / "empty").iterdir()), [])
        self.assertEqual(
            (self.root / "docs/local.md").read_bytes(),
            b"retained local documentation\n",
        )
        self.assertEqual(
            (self.root / ".literate/operator.dat").read_bytes(),
            b"retained private input\0",
        )
        self.assertFalse((self.root / "_legacy").exists())

    def test_foreign_scaffold_destination_refuses_before_any_publication(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            intent = self.prepare(custody)
            foreign = self.root / "docs/README.md"
            foreign.write_bytes(b"concurrent operator document\n")
            with self.assertRaises(ValueError), self.acquire(custody, intent):
                self.fail("Changed original namespace must refuse")
            self.assertEqual(foreign.read_bytes(), b"concurrent operator document\n")
            self.assertFalse((self.root / "flavors").exists())
            self.assertFalse((self.root / "skills").exists())
            self.assertEqual(list(self.store.glob("action-*")), [])


if __name__ == "__main__":
    unittest.main()
