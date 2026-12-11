"""Complete root input observation without movement or execution authority."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import retained_layout_inventory as inventory
from literate_ai.adapters.lifecycle_lock import (
    ProjectLifecycleLockError,
    _project_lifecycle_custody,
    project_lifecycle_lock_path,
)
from literate_ai.adapters.retained_layout import ResolvedRetainedLayout
from literate_ai.contracts.retained_project import RetainedProjectLimits


@unittest.skipIf(
    os.name == "nt", "POSIX original geometry remains unqualified on Windows"
)
class RetainedOriginalNamespaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.limits = RetainedProjectLimits(100, 4096, 32768)

    def observe(self):
        return inventory.observe_original_retained_namespace(self.root, self.limits)

    def test_empty_original_root_keeps_actual_geometry_without_writing(self):
        self.root.chmod(0o750)
        observed = self.observe()
        self.assertEqual(observed.directory_geometry, ((".", 0o750),))
        self.assertIsNone(observed.namespace.manifest)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_metadata_ignored_inputs_and_empty_directories_are_original(self):
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True)
        (self.root / ".gitignore").write_bytes(b"build/\n")
        for relative in (".literate", ".litai-locks", "empty", "build"):
            (self.root / relative).mkdir()
        (self.root / ".literate").chmod(0o711)
        (self.root / ".litai-locks").chmod(0o750)
        (self.root / "build/original").write_bytes(b"ignored source\0")
        (self.root / "literate.project.json").write_bytes(b"original metadata")
        observed = self.observe()
        self.assertEqual(
            {m.path for m in observed.namespace.members},
            {".gitignore", "build/original", "literate.project.json"},
        )
        self.assertEqual({m.role for m in observed.namespace.members}, {"retained"})
        geometry = dict(observed.directory_geometry)
        self.assertEqual(geometry[".literate"], 0o711)
        self.assertEqual(geometry[".litai-locks"], 0o750)
        self.assertIn("empty", geometry)
        self.assertNotIn(".git", geometry)
        (self.root / ".literate/owned-later.json").write_bytes(b"framework later")
        self.assertEqual(dict(observed.directory_geometry)[".literate"], 0o711)
        later = self.observe()
        self.assertNotEqual(
            observed.namespace.content_identity, later.namespace.content_identity
        )
        self.assertEqual(later.namespace.members[1].role, "retained")

    def test_content_identity_does_not_substitute_for_physical_observation(self):
        source = self.root / "source"
        source.write_bytes(b"same bytes")
        before = self.observe().namespace
        node = source.stat()
        os.utime(source, ns=(node.st_atime_ns, node.st_mtime_ns + 1_000_000_000))
        after = self.observe().namespace
        self.assertEqual(before.content_identity, after.content_identity)
        self.assertEqual(before.identity, after.identity)
        # Keep the old inode alive so this is an actual replacement even on a
        # filesystem that immediately reuses just-unlinked inode numbers.
        with source.open("rb"):
            source.unlink()
            source.write_bytes(b"same bytes")
        replaced = self.observe().namespace
        self.assertEqual(before.content_identity, replaced.content_identity)
        self.assertNotEqual(after.identity, replaced.identity)

    def test_same_size_edit_with_preserved_mtime_changes_content_identity(self):
        source = self.root / "source"
        source.write_bytes(b"first bytes")
        before = self.observe().namespace
        node = source.stat()
        source.write_bytes(b"other bytes")
        os.utime(source, ns=(node.st_atime_ns, node.st_mtime_ns))
        after = self.observe().namespace
        self.assertEqual(before.stamps, after.stamps)
        self.assertNotEqual(before.content_identity, after.content_identity)

    def test_same_size_edit_after_first_hash_refuses_at_closing(self):
        source = self.root / "source"
        source.write_bytes(b"first bytes")
        stream = inventory._stream
        changed = False

        def read_and_change(*args, **kwargs):
            nonlocal changed
            result = stream(*args, **kwargs)
            if not changed:
                changed = True
                node = source.stat()
                source.write_bytes(b"other bytes")
                os.utime(source, ns=(node.st_atime_ns, node.st_mtime_ns))
            return result

        with patch.object(inventory, "_stream", read_and_change):
            with self.assertRaisesRegex(ValueError, "bytes changed"):
                self.observe()
        self.assertEqual(source.read_bytes(), b"other bytes")

    def test_original_modes_and_link_topology_are_bound(self):
        directory = self.root / "original"
        directory.mkdir(mode=0o711)
        source = directory / "run"
        source.write_bytes(b"#!/bin/sh\nexit 0\n")
        source.chmod(0o751)
        os.link(source, directory / "twin")
        (directory / "alias").symlink_to("run")
        before = self.observe()
        by_path = {m.path: m for m in before.namespace.members}
        self.assertEqual(by_path["original/twin"].hardlink_target, "original/run")
        self.assertEqual(by_path["original/alias"].symlink_target, "run")
        self.assertEqual(dict(before.directory_geometry)["original"], 0o711)
        directory.chmod(0o750)
        after = self.observe()
        self.assertNotEqual(
            before.namespace.content_identity, after.namespace.content_identity
        )
        self.root.chmod(0o751)
        self.assertNotEqual(
            after.namespace.content_identity, self.observe().namespace.content_identity
        )


@unittest.skipIf(os.name == "nt", "POSIX runtime/source composition foundation")
class OriginalNamespaceRuntimeCompositionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "original"
        self.source.write_bytes(b"original source\0")
        self.limits = RetainedProjectLimits(100, 4096, 32768)

    def original(self):
        return inventory.observe_original_retained_namespace(self.root, self.limits)

    def observe(self, original, custody):
        return inventory.observe_original_namespace_under_lifecycle_lock(
            self.root, original, custody
        )

    def test_actual_live_runtime_additions_preserve_original_source(self):
        original = self.original()
        with _project_lifecycle_custody(self.root, operation="relocate") as custody:
            observed = self.observe(original, custody)
            self.assertEqual(
                observed.source_content_identity, original.namespace.content_identity
            )
            self.assertEqual(
                observed.original_directory_geometry, original.directory_geometry
            )
            lock = project_lifecycle_lock_path(self.root)
            self.assertEqual(
                set(observed.runtime_paths),
                {
                    lock.relative_to(self.root).as_posix(),
                    (lock.relative_to(self.root).as_posix() + ".owner.json"),
                },
            )
            self.assertEqual(self.source.read_bytes(), b"original source\0")

    def test_original_empty_runtime_ancestors_keep_their_geometry_and_modes(self):
        lock = project_lifecycle_lock_path(self.root)
        lock.parent.mkdir(parents=True)
        lock.parent.chmod(0o711)
        empty = lock.parent / "original-empty"
        empty.mkdir(mode=0o750)
        original = self.original()
        with _project_lifecycle_custody(self.root, operation="relocate") as custody:
            observed = self.observe(original, custody)
            self.assertEqual(
                observed.original_directory_geometry, original.directory_geometry
            )
            self.assertEqual(
                dict(observed.original_directory_geometry)[
                    lock.parent.relative_to(self.root).as_posix()
                ],
                0o711,
            )
            self.assertEqual(
                dict(observed.original_directory_geometry)[
                    empty.relative_to(self.root).as_posix()
                ],
                0o750,
            )
        self.assertTrue(empty.is_dir())

    def test_unknown_future_file_or_empty_directory_inside_runtime_parent_refuses(self):
        for directory in (False, True):
            with self.subTest(directory=directory):
                original = self.original()
                with _project_lifecycle_custody(
                    self.root, operation="relocate"
                ) as custody:
                    foreign = project_lifecycle_lock_path(self.root).parent / "foreign"
                    if directory:
                        foreign.mkdir()
                    else:
                        foreign.write_bytes(b"preserve foreign input")
                    with self.assertRaisesRegex(ValueError, "membership changed"):
                        self.observe(original, custody)
                self.assertTrue(foreign.exists())
                foreign.rmdir() if directory else foreign.unlink()
                # A later fresh attempt needs a newly observed source and may
                # not silently adopt the persistent primary as original input.
                project_lifecycle_lock_path(self.root).unlink()

    def test_changed_original_source_refuses_without_removing_it(self):
        original = self.original()
        with _project_lifecycle_custody(self.root, operation="relocate") as custody:
            self.source.write_bytes(b"changed source\0")
            with self.assertRaisesRegex(ValueError, "Original file changed"):
                self.observe(original, custody)
        self.assertEqual(self.source.read_bytes(), b"changed source\0")

    def test_original_file_at_exact_primary_coordinate_is_not_hidden(self):
        lock = project_lifecycle_lock_path(self.root)
        lock.parent.mkdir(parents=True)
        lock.write_bytes(b"\0")
        original = self.original()
        with _project_lifecycle_custody(self.root, operation="relocate") as custody:
            with self.assertRaisesRegex(
                ValueError, "collides with a runtime reservation"
            ):
                self.observe(original, custody)
        self.assertEqual(lock.read_bytes(), b"\0")

    def test_foreign_primary_created_after_snapshot_is_not_runtime_ownership(self):
        original = self.original()
        lock = project_lifecycle_lock_path(self.root)
        lock.parent.mkdir(parents=True)
        lock.write_bytes(b"\0")
        physical = lock.stat()
        with _project_lifecycle_custody(self.root, operation="relocate") as custody:
            with self.assertRaisesRegex(ValueError, "primary.*creat"):
                self.observe(original, custody)
        self.assertEqual(lock.read_bytes(), b"\0")
        self.assertEqual(
            (lock.stat().st_dev, lock.stat().st_ino), (physical.st_dev, physical.st_ino)
        )

    def test_initial_lock_refuses_an_empty_foreign_primary_before_writing_it(self):
        self.original()
        lock = project_lifecycle_lock_path(self.root)
        lock.parent.mkdir(parents=True)
        lock.write_bytes(b"")
        before = lock.stat()
        with self.assertRaises(ProjectLifecycleLockError) as failure:
            with _project_lifecycle_custody(
                self.root, operation="onboard-adopt", _require_new_primary=True
            ):
                self.fail("Initial acquisition must not initialize foreign source")
        self.assertEqual(failure.exception.code, "lifecycle.primary_reservation_exists")
        self.assertEqual(lock.read_bytes(), b"")
        self.assertEqual(
            (lock.stat().st_dev, lock.stat().st_ino), (before.st_dev, before.st_ino)
        )

    def test_released_context_cannot_authorize_a_later_observation(self):
        original = self.original()
        with _project_lifecycle_custody(self.root, operation="relocate") as custody:
            self.observe(original, custody)
        with self.assertRaisesRegex(ValueError, "no longer live"):
            self.observe(original, custody)

    def test_runtime_overhead_does_not_widen_the_original_source_budget(self):
        self.source.write_bytes(b"x")
        self.limits = RetainedProjectLimits(1, 1, 1)
        original = self.original()
        with _project_lifecycle_custody(self.root, operation="relocate") as custody:
            self.observe(original, custody)
            self.source.write_bytes(b"xx")
            with self.assertRaisesRegex(ValueError, "total byte bound"):
                self.observe(original, custody)
        self.assertEqual(self.source.read_bytes(), b"xx")


@unittest.skipIf(
    os.name == "nt", "POSIX namespace foundation; Windows remains unqualified"
)
class RetainedRootNamespaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.framework = ".literate/owned.json"
        self.write(self.framework, b"framework\n")
        self.layout = ResolvedRetainedLayout(
            wrapper_component="components/wrapper",
            wrapper_root=self.root / "components/wrapper",
            implementation_directory=".",
            implementation_root=self.root,
            framework_owned_paths=frozenset({self.framework}),
            layout_identity="sha256:" + "a" * 64,
        )
        self.limits = RetainedProjectLimits(100, 4096, 32768)

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def observe(self):
        return inventory.observe_retained_root_namespace(
            self.root, self.layout, self.limits
        )

    def test_ignored_future_inputs_and_shared_ancestors_are_observed(self):
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True)
        self.write(".gitignore", b"build/\n.venv/\n")
        first = self.observe()
        for name in (
            "build/new.bin",
            ".venv/input.py",
            ".literate/new.json",
            "components/original/source.c",
            "docs/source.md",
        ):
            self.write(name, b"original\r\n\x00")
        current = self.observe()
        by_path = {m.path: m for m in current.manifest.members}
        self.assertNotEqual(first.manifest.identity, current.manifest.identity)
        self.assertEqual(by_path[self.framework].role, "framework")
        for name in (
            "build/new.bin",
            ".venv/input.py",
            ".literate/new.json",
            "components/original/source.c",
            "docs/source.md",
        ):
            self.assertEqual(by_path[name].role, "retained")
            self.assertEqual(by_path[name].size, 11)
        self.assertFalse(
            any(m.path.startswith(".git/") for m in current.manifest.members)
        )
        self.assertIn(".literate", current.manifest.directories)

    def test_exact_bytes_modes_internal_links_and_empty_directories(self):
        original = self.write("src/run", b"#!/bin/sh\r\nexit 0\r\n")
        original.chmod(0o751)
        os.link(original, self.root / "src/twin")
        (self.root / "src/alias").symlink_to("run")
        (self.root / "directory-alias").symlink_to("src", target_is_directory=True)
        (self.root / "empty").mkdir(mode=0o711)
        current = self.observe()
        by_path = {m.path: m for m in current.manifest.members}
        self.assertEqual(by_path["src/twin"].hardlink_target, "src/run")
        self.assertEqual(by_path["src/alias"].symlink_target, "run")
        self.assertEqual(by_path["directory-alias"].symlink_target, "src")
        self.assertEqual(dict(current.modes)["src/run"], 0o751)
        self.assertEqual(dict(current.modes)["empty"], 0o711)
        self.assertEqual(original.read_bytes(), b"#!/bin/sh\r\nexit 0\r\n")
        original.write_bytes(b"#!/bin/sh\nexit 0\n")
        self.assertNotEqual(current.manifest.identity, self.observe().manifest.identity)

    def test_hardlink_across_partition_refuses(self):
        os.link(self.root / self.framework, self.root / "original")
        with self.assertRaisesRegex(ValueError, "ownership partition"):
            self.observe()
        self.assertEqual((self.root / self.framework).read_bytes(), b"framework\n")

    def test_external_hardlink_refuses(self):
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside) / "original"
            external.write_bytes(b"original")
            os.link(external, self.root / "original")
            with self.assertRaisesRegex(ValueError, "incomplete"):
                self.observe()

    def test_alias_to_shared_ancestor_or_framework_file_refuses(self):
        for target in (".literate", self.framework):
            with self.subTest(target=target):
                link = self.root / "alias"
                link.symlink_to(target, target_is_directory=target == ".literate")
                try:
                    with self.assertRaisesRegex(ValueError, "ownership partition"):
                        self.observe()
                finally:
                    link.unlink()

    def test_escape_cycle_and_broken_alias_refuse(self):
        for target in ("../outside", "alias", "missing"):
            with self.subTest(target=target):
                link = self.root / "alias"
                link.symlink_to(target)
                try:
                    with self.assertRaises(ValueError):
                        self.observe()
                finally:
                    link.unlink()

    def test_portable_alias_of_framework_ancestor_refuses(self):
        self.write(".LITERATE/original", b"original")
        with self.assertRaisesRegex(ValueError, "aliases framework"):
            self.observe()

    def test_ordinary_case_sensitive_original_names_remain_distinct(self):
        self.write("original/Aa", b"A")
        self.write("original/aa", b"a")
        self.assertTrue(
            {"original/Aa", "original/aa"}.issubset(
                {m.path for m in self.observe().manifest.members}
            )
        )

    def test_ordinary_git_named_directory_cannot_be_hidden(self):
        self.write(".git/original", b"original")
        with self.assertRaises(ValueError):
            self.observe()
        self.assertEqual((self.root / ".git/original").read_bytes(), b"original")

    def test_bounds_include_ignored_files(self):
        self.write("build/large", b"x" * 4097)
        with self.assertRaisesRegex(ValueError, "size|bound"):
            self.observe()

    def test_future_root_addition_during_observation_refuses(self):
        original = inventory._stream
        changed = False

        def mutate(*args, **kwargs):
            nonlocal changed
            result = original(*args, **kwargs)
            if not changed:
                changed = True
                self.write("future/new", b"new")
            return result

        with patch.object(inventory, "_stream", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "changed"):
                self.observe()
        self.assertEqual((self.root / "future/new").read_bytes(), b"new")

    def test_unqualified_legacy_or_nonroot_selection_refuses(self):
        for layout in (
            replace(self.layout, layout_identity=None),
            replace(self.layout, implementation_directory="impl"),
        ):
            with self.subTest(layout=layout), self.assertRaises(ValueError):
                inventory.observe_retained_root_namespace(
                    self.root, layout, self.limits
                )

    def test_git_administration_alias_refuses(self):
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True)
        self.write(".GIT/original", b"original")
        with self.assertRaisesRegex(ValueError, "aliases Git"):
            self.observe()

    def test_missing_or_symbolic_framework_file_refuses(self):
        path = self.root / self.framework
        path.unlink()
        with self.assertRaisesRegex(ValueError, "Framework partition"):
            self.observe()
        self.write("original", b"original")
        path.symlink_to("../original")
        with self.assertRaisesRegex(ValueError, "direct regular"):
            self.observe()

    def test_aggregate_and_entry_bounds_refuse(self):
        self.write("original", b"x" * 20)
        for limits in (
            RetainedProjectLimits(100, 4096, 20),
            RetainedProjectLimits(2, 4096, 32768),
        ):
            with (
                self.subTest(limits=limits),
                self.assertRaisesRegex(ValueError, "bound"),
            ):
                inventory.observe_retained_root_namespace(
                    self.root, self.layout, limits
                )

    def test_future_ignored_directory_child_during_read_refuses(self):
        self.write("build/first", b"first")
        original = inventory._stream
        changed = False

        def mutate(*args, **kwargs):
            nonlocal changed
            result = original(*args, **kwargs)
            if not changed:
                changed = True
                self.write("build/future", b"future")
            return result

        with patch.object(inventory, "_stream", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "changed"):
                self.observe()
        self.assertEqual((self.root / "build/future").read_bytes(), b"future")


@unittest.skipIf(
    os.name == "nt", "POSIX namespace foundation; Windows remains unqualified"
)
class RetainedDirectoryNamespaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.wrapper = "components/legacy-project-wrapper"
        self.coordinate = self.wrapper + "/implementation"
        self.source = self.root / self.coordinate
        self.source.mkdir(parents=True)
        self.layout = ResolvedRetainedLayout(
            wrapper_component=self.wrapper,
            wrapper_root=self.root / self.wrapper,
            implementation_directory=self.coordinate,
            implementation_root=self.source,
        )
        self.limits = RetainedProjectLimits(100, 4096, 32768)

    def observe(self, layout=None, limits=None):
        return inventory.observe_retained_layout_namespace(
            self.root, layout or self.layout, limits or self.limits
        )

    def test_legacy_directory_observes_all_inputs_and_child_metadata(self):
        (self.root / "literate.project.json").write_bytes(b"outside source\n")
        for relative in (".venv/input.py", ".git/config", "src/run"):
            path = self.source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"original\r\n\x00")
        current = self.observe()
        self.assertEqual(
            {m.path for m in current.members},
            {".venv/input.py", ".git/config", "src/run"},
        )
        self.assertEqual({m.role for m in current.members}, {"retained"})
        self.assertEqual(current.identity, self.observe().identity)
        (self.source / "future.bin").write_bytes(b"future")
        self.assertNotEqual(current.identity, self.observe().identity)
        self.assertEqual(
            (self.root / "literate.project.json").read_bytes(), b"outside source\n"
        )

    def test_declared_plain_directory_keeps_its_layout_identity(self):
        source = self.root / "plain"
        source.mkdir()
        (source / "original.bin").write_bytes(b"original\x00")
        identity = "sha256:" + "b" * 64
        layout = replace(
            self.layout,
            implementation_directory="plain",
            implementation_root=source,
            layout_identity=identity,
        )
        current = self.observe(layout)
        self.assertEqual(current.layout_identity, identity)
        self.assertEqual([m.path for m in current.members], ["original.bin"])

    def test_empty_implementation_has_no_invented_member(self):
        current = self.observe()
        self.assertIsNone(current.manifest)
        self.assertEqual(current.members, ())
        self.assertEqual(current.directories, ())
        self.assertEqual(current.roots, ())
        self.assertEqual(list(self.source.iterdir()), [])

    def test_directory_only_implementation_preserves_exact_modes(self):
        first = self.observe()
        empty = self.source / "empty/deep"
        empty.mkdir(parents=True)
        empty.chmod(0o711)
        (self.source / "empty").chmod(0o750)
        current = self.observe()
        self.assertIsNone(current.manifest)
        self.assertEqual(current.members, ())
        self.assertEqual(current.roots, ("empty",))
        self.assertEqual(current.directories, ("empty", "empty/deep"))
        self.assertEqual(dict(current.modes), {"empty": 0o750, "empty/deep": 0o711})
        self.assertNotEqual(first.identity, current.identity)

    def test_empty_observation_identity_binds_resource_policy(self):
        first = self.observe()
        self.assertNotEqual(
            first.identity,
            self.observe(limits=RetainedProjectLimits(101, 4096, 32768)).identity,
        )

    def test_mismatched_coordinate_or_framework_partition_refuses(self):
        for layout in (
            replace(self.layout, implementation_root=self.root),
            replace(self.layout, wrapper_root=self.root),
            replace(self.layout, framework_owned_paths=frozenset({"hidden"})),
        ):
            with (
                self.subTest(layout=layout),
                self.assertRaisesRegex(ValueError, "coordinates"),
            ):
                self.observe(layout)

    def test_custom_directory_cannot_claim_implicit_legacy_authority(self):
        source = self.root / "plain"
        source.mkdir()
        with self.assertRaisesRegex(ValueError, "declaration identity"):
            self.observe(
                replace(
                    self.layout,
                    implementation_directory="plain",
                    implementation_root=source,
                )
            )

    def test_generic_root_route_matches_the_complete_root_owner(self):
        framework = self.root / ".literate/owned.json"
        framework.parent.mkdir()
        framework.write_bytes(b"framework")
        layout = replace(
            self.layout,
            implementation_directory=".",
            implementation_root=self.root,
            framework_owned_paths=frozenset({".literate/owned.json"}),
            layout_identity="sha256:" + "c" * 64,
        )
        direct = inventory.observe_retained_root_namespace(
            self.root, layout, self.limits
        )
        self.assertEqual(direct.identity, self.observe(layout).identity)
