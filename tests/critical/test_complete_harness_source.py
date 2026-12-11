"""Complete selected input copies and observations on real native trees."""

from __future__ import annotations

import copy
import json
import os
import stat
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import harness_complete_copy as copying
from literate_ai.adapters.harness_complete_tree import (
    CompleteHarnessTree,
    complete_scope,
    observe_complete_namespace,
    tree_from_scope,
)
from literate_ai.adapters.harness_tree import (
    copy_retained_source_tree,
    observe_retained_tree,
)
from literate_ai.adapters.retained_layout_placement import (
    execute_initial_layout_placement,
)
from literate_ai.adapters.retained_layout_placement_plan import (
    plan_initial_layout_placement,
)
from literate_ai.adapters.retained_layout_runtime_handoff import (
    read_initial_runtime_origin,
)
from literate_ai.adapters.selected_harness_source import capture_selected_harness_source
from literate_ai.contracts import canonical_identity
from tests.critical import test_selected_project_initialization as fixtures


@unittest.skipIf(
    os.name == "nt", "Complete harness source requires native POSIX topology"
)
class CompleteHarnessSourceTests(unittest.TestCase):
    def fixture(self, implementation=".", *, prepare_source=None):
        case = fixtures.SelectedInitializationTests("runTest")
        case.setUp()
        self.addCleanup(case.doCleanups)
        (case.root / "skills").mkdir(mode=0o751)
        (case.root / ".literate").mkdir(mode=0o711)
        (case.root / ".literate/source-input").write_bytes(b"shared retained source\n")
        if prepare_source is not None:
            prepare_source(case.root)
        prepared = case.prepare(implementation_directory=implementation)
        expected = CompleteHarnessTree.from_namespace(prepared.original.namespace)
        plan = plan_initial_layout_placement(
            case.root,
            prepared.original,
            metadata=prepared.metadata,
            recovery_root=case.store,
        )
        result = execute_initial_layout_placement(
            case.root,
            plan=plan,
            metadata=prepared.metadata,
            expected_plan_identity=plan.identity,
            acknowledge=True,
        ).to_dict()
        case.placement_result = result
        origin = None
        if implementation == ".":
            origin = read_initial_runtime_origin(
                Path(result["runtime_publication_path"]),
                project_root=case.root,
                expected_publication_identity=result["runtime_publication_identity"],
                expected_observation_identity=result["runtime_observation_identity"],
            )
        source = capture_selected_harness_source(case.root, runtime_origin=origin)
        return case, source, expected

    def test_all_layouts_project_complete_source_and_copy_native_topology(self):
        for implementation in (
            ".",
            "retained",
            "nested/source",
            "components/chosen/implementation",
        ):
            with self.subTest(implementation=implementation):
                case, source, expected = self.fixture(implementation)
                self.assertEqual(source.tree, expected)
                destination = case.base / "execution"
                previous = os.umask(0o077)
                try:
                    copy_retained_source_tree(
                        source.implementation_root,
                        destination,
                        complete_scope(source.tree),
                        source_context=source,
                    )
                finally:
                    os.umask(previous)
                actual = CompleteHarnessTree.from_namespace(
                    observe_complete_namespace(destination, expected.limits)
                )
                self.assertEqual(actual, expected)
                self.assertEqual(
                    (destination / "alias.h").stat().st_ino,
                    (destination / "_build/input.h").stat().st_ino,
                )
                self.assertNotEqual(
                    (destination / "alias.h").stat().st_ino,
                    (source.implementation_root / "alias.h").stat().st_ino,
                )
                self.assertEqual(
                    stat.S_IMODE((destination / "skills").stat().st_mode), 0o751
                )
                self.assertEqual(list((destination / "skills").iterdir()), [])
                self.assertEqual(
                    (destination / ".literate/source-input").read_bytes(),
                    b"shared retained source\n",
                )
                self.assertFalse((destination / "literate.project.json").exists())
                self.assertFalse((destination / "litai.harness.mk").exists())
                source.require_current()

    def test_future_ignored_and_shared_ancestor_inputs_are_discovered(self):
        case, source, _ = self.fixture()
        (case.root / "_build/future.bin").write_bytes(b"future input")
        (case.root / "skills/future-empty").mkdir(mode=0o711)
        with self.assertRaisesRegex(ValueError, "changed"):
            source.require_current()
        current = capture_selected_harness_source(
            case.root, runtime_origin=source.runtime_origin
        )
        self.assertIn(
            "_build/future.bin", {member.path for member in current.tree.members}
        )
        self.assertIn("skills/future-empty", current.tree.directories)
        self.assertNotEqual(current.tree.identity, source.tree.identity)
        with self.assertRaisesRegex(ValueError, "differs"):
            copy_retained_source_tree(
                current.implementation_root,
                case.base / "stale",
                complete_scope(source.tree),
                source_context=current,
            )
        self.assertFalse((case.base / "stale").exists())

    def test_root_requires_actual_runtime_provenance_and_keeps_unknown_metadata_inputs(
        self,
    ):
        case, source, _ = self.fixture()
        with patch.dict(
            os.environ, {"LITAI_STATE_DIR": str(case.base / "unproven-host")}
        ):
            with self.assertRaisesRegex(ValueError, "runtime provenance"):
                capture_selected_harness_source(case.root)
        (case.root / ".literate/not-a-framework-file").write_bytes(b"new source")
        current = capture_selected_harness_source(
            case.root, runtime_origin=source.runtime_origin
        )
        self.assertIn(
            ".literate/not-a-framework-file",
            {member.path for member in current.tree.members},
        )
        self.assertNotIn(
            ".literate/harness-inventory.json",
            {member.path for member in current.tree.members},
        )

    def test_closing_source_edit_refuses_without_overwriting_original(self):
        case, source, _ = self.fixture("retained")
        stream = copying._stream
        changed = False

        def race(*args, **kwargs):
            nonlocal changed
            result = stream(*args, **kwargs)
            if not changed:
                changed = True
                path = source.implementation_root / "main.py"
                before = path.stat()
                path.write_bytes(b"print('changed!')\n")
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            return result

        with (
            patch.object(copying, "_stream", side_effect=race),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            copy_retained_source_tree(
                source.implementation_root,
                case.base / "interrupted",
                complete_scope(source.tree),
                source_context=source,
            )
        self.assertEqual(
            (source.implementation_root / "main.py").read_bytes(),
            b"print('changed!')\n",
        )
        self.assertTrue((case.base / "interrupted").exists())

    def test_existing_foreign_destination_and_inside_project_copy_are_refused(self):
        case, source, _ = self.fixture()
        destination = case.base / "foreign"
        destination.mkdir()
        (destination / "sentinel").write_bytes(b"foreign")
        scope = complete_scope(source.tree)
        with self.assertRaises(FileExistsError):
            copy_retained_source_tree(
                case.root, destination, scope, source_context=source
            )
        self.assertEqual((destination / "sentinel").read_bytes(), b"foreign")
        with self.assertRaisesRegex(ValueError, "outside"):
            copy_retained_source_tree(
                case.root, case.root / "copy", scope, source_context=source
            )
        self.assertFalse((case.root / "copy").exists())

    def test_post_command_artifacts_are_distinct_from_original_input_changes(self):
        case, source, _ = self.fixture("retained")
        destination = case.base / "execution"
        scope = complete_scope(source.tree)
        copy_retained_source_tree(
            source.implementation_root, destination, scope, source_context=source
        )
        before = observe_retained_tree(destination, scope)
        (destination / "_build/output.bin").write_bytes(b"generated artifact")
        (destination / "empty/new-dir").mkdir()
        after = observe_retained_tree(destination, scope)
        self.assertEqual(before["source_tree"], after["source_tree"])
        self.assertNotEqual(before["tree"]["identity"], after["tree"]["identity"])
        (destination / "main.py").chmod(0o755)
        edited = observe_retained_tree(destination, scope)
        self.assertNotEqual(
            after["source_tree"]["identity"], edited["source_tree"]["identity"]
        )
        (destination / "main.py").unlink()
        self.assertEqual(
            observe_retained_tree(destination, scope)["source_tree"]["missing_count"], 1
        )

    def test_rehashed_invalid_source_topology_and_snapshot_changes_refuse(self):
        case, source, _ = self.fixture()
        scope = complete_scope(source.tree)
        for mutate in (
            lambda tree: tree.update(root_mode=True),
            lambda tree: tree["modes"].pop(),
            lambda tree: tree["directories"].append("../outside"),
            lambda tree: tree["members"][0].update(role="framework"),
        ):
            bad = copy.deepcopy(scope)
            mutate(bad["tree"])
            bad["tree_identity"] = canonical_identity(bad["tree"]).uri
            with self.subTest(value=bad), self.assertRaises((TypeError, ValueError)):
                tree_from_scope(bad)
        path = case.root / ".literate/initial-retained-source.json"
        value = json.loads(path.read_bytes())
        value["directory_geometry"] = [[".", 0o755]]
        path.write_text(json.dumps(value))
        with self.assertRaises(ValueError):
            capture_selected_harness_source(
                case.root, runtime_origin=source.runtime_origin
            )

    def test_concurrent_destination_file_is_preserved_without_source_changes(self):
        case, source, _ = self.fixture("retained")
        destination = case.base / "raced-copy"
        stream = copying._stream
        changed = False

        def race(*args, **kwargs):
            nonlocal changed
            result = stream(*args, **kwargs)
            if not changed:
                changed = True
                (destination / "main.py").write_bytes(b"foreign destination")
            return result

        with (
            patch.object(copying, "_stream", side_effect=race),
            self.assertRaises(FileExistsError),
        ):
            copy_retained_source_tree(
                source.implementation_root,
                destination,
                complete_scope(source.tree),
                source_context=source,
            )
        self.assertEqual((destination / "main.py").read_bytes(), b"foreign destination")
        source.require_current()

    def test_destination_edit_during_closing_source_hashes_is_detected(self):
        case, source, _ = self.fixture("retained")
        destination = case.base / "closing-copy"
        require = type(source).require_current
        calls = 0

        def race(current):
            nonlocal calls
            require(current)
            calls += 1
            if calls == 2:
                path = destination / "main.py"
                before = path.stat()
                path.write_bytes(b"print('changed!')\n")
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

        with (
            patch.object(type(source), "require_current", race),
            self.assertRaisesRegex(ValueError, "closing"),
        ):
            copy_retained_source_tree(
                source.implementation_root,
                destination,
                complete_scope(source.tree),
                source_context=source,
            )
        source.require_current()

    def test_replaced_destination_root_is_never_populated(self):
        case, source, _ = self.fixture("retained")
        destination = case.base / "replaced-copy"
        displaced = case.base / "displaced-owned-copy"
        directory_access = copying._directory_access
        changed = False

        @contextmanager
        def race(root):
            nonlocal changed
            if root == destination and not changed:
                changed = True
                destination.rename(displaced)
                destination.mkdir()
                (destination / "sentinel").write_bytes(b"foreign root")
            with directory_access(root) as access:
                yield access

        with (
            patch.object(copying, "_directory_access", race),
            self.assertRaisesRegex(ValueError, "before copying"),
        ):
            copy_retained_source_tree(
                source.implementation_root,
                destination,
                complete_scope(source.tree),
                source_context=source,
            )
        self.assertEqual(list(destination.iterdir()), [destination / "sentinel"])
        self.assertEqual((destination / "sentinel").read_bytes(), b"foreign root")
        self.assertEqual(list(displaced.iterdir()), [])
        source.require_current()
