"""Finite runtime roles from real creation provenance, never checkout path rules."""

from __future__ import annotations

import os
import pickle
import unittest
from unittest.mock import patch

from literate_ai.adapters import retained_layout_inventory as inventory
from literate_ai.adapters.lifecycle_lock import (
    _project_lifecycle_custody,
    project_lifecycle_lock_path,
)
from literate_ai.adapters.retained_layout_runtime_origin import (
    observe_initial_runtime_origin,
    refresh_runtime_origin,
)
from tests.critical import test_retained_layout_inventory as cases


@unittest.skipIf(os.name == "nt", "Native POSIX source/runtime provenance")
class RuntimeOriginTests(unittest.TestCase):
    def setUp(self):
        self.case = cases.RetainedRootNamespaceTests("runTest")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.root = self.case.root
        self.source = self.case.write("original.c", b"original source")
        self.original = inventory.observe_original_retained_namespace(
            self.root, self.case.limits
        )

    def observe(self, origin):
        return inventory.observe_retained_layout_namespace(
            self.root, self.case.layout, self.case.limits, runtime_origin=origin
        )

    def origin(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            origin = observe_initial_runtime_origin(self.root, self.original, custody)
        return origin

    def test_same_runtime_nodes_are_framework_during_and_after_normal_cleanup(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            origin = observe_initial_runtime_origin(self.root, self.original, custody)
            names = {item.relative_path for item in origin.runtime}
            with patch(
                "fcntl.flock", side_effect=AssertionError("read acquired a lease")
            ):
                during = self.observe(origin)
            self.assertEqual(
                [row.role for row in during.members if row.path in names],
                ["framework", "framework"],
            )
            self.assertFalse(origin.to_dict()["mutation_authorized"])
        after = self.observe(origin)
        self.assertEqual(
            [row.role for row in after.members if row.path in names], ["framework"]
        )
        self.assertEqual(self.source.read_bytes(), b"original source")
        self.assertTrue(project_lifecycle_lock_path(self.root).exists())
        # Without proven ownership, convention alone still excludes nothing.
        unproven = self.case.observe()
        self.assertEqual(
            [row.role for row in unproven.members if row.path in names], ["retained"]
        )

    def test_unknown_files_and_empty_directories_below_runtime_parent_stay_original(
        self,
    ):
        origin = self.origin()
        parent = project_lifecycle_lock_path(self.root).parent
        source = parent / "future-input"
        source.write_bytes(b"future original")
        empty = parent / "empty-input"
        empty.mkdir(mode=0o751)
        observed = self.observe(origin)
        self.assertEqual(
            next(
                row.role
                for row in observed.members
                if row.path == source.relative_to(self.root).as_posix()
            ),
            "retained",
        )
        self.assertIn(empty.relative_to(self.root).as_posix(), observed.directories)
        self.assertEqual(
            dict(observed.modes)[empty.relative_to(self.root).as_posix()], 0o751
        )

    def test_identical_primary_replacement_is_preserved_and_not_excluded(self):
        origin = self.origin()
        primary = project_lifecycle_lock_path(self.root)
        saved = primary.with_name("preserved-primary")
        primary.rename(saved)
        primary.write_bytes(b"\0")
        before = (primary.stat().st_ino, saved.stat().st_ino)
        with self.assertRaisesRegex(ValueError, "node or bytes changed"):
            self.observe(origin)
        self.assertEqual((primary.stat().st_ino, saved.stat().st_ino), before)
        self.assertEqual(primary.read_bytes(), b"\0")
        self.assertEqual(saved.read_bytes(), b"\0")

    def test_existing_primary_cannot_mint_new_origin_but_live_refresh_can_compose_it(
        self,
    ):
        origin = self.origin()
        with _project_lifecycle_custody(self.root, operation="rebuild") as custody:
            with self.assertRaisesRegex(ValueError, "creation is unproven"):
                observe_initial_runtime_origin(self.root, self.original, custody)
            with self.assertRaisesRegex(ValueError, "node or bytes changed"):
                self.observe(origin)
            current = refresh_runtime_origin(origin, custody)
            names = {row.relative_path for row in current.runtime}
            self.assertEqual(
                {
                    row.role
                    for row in self.observe(current).members
                    if row.path in names
                },
                {"framework"},
            )
        self.assertEqual(
            current.original_observation_identity, origin.original_observation_identity
        )
        self.assertEqual(current.runtime[0], origin.runtime[0])
        self.observe(current)

    def test_foreign_diagnostic_is_preserved_and_prevents_refresh(self):
        origin = self.origin()
        primary = project_lifecycle_lock_path(self.root)
        hint = primary.with_name(primary.name + ".owner.json")
        hint.write_bytes(b"foreign hint")
        before = (hint.read_bytes(), hint.stat().st_ino)
        with _project_lifecycle_custody(self.root, operation="rebuild") as custody:
            with self.assertRaisesRegex(ValueError, "diagnostic is not owned"):
                refresh_runtime_origin(origin, custody)
        with self.assertRaisesRegex(ValueError, "node or bytes changed"):
            self.observe(origin)
        self.assertEqual((hint.read_bytes(), hint.stat().st_ino), before)

    def test_saved_json_pickle_and_another_root_do_not_grant_partition_membership(self):
        origin = self.origin()
        with self.assertRaises(TypeError):
            self.observe(origin.to_dict())
        with self.assertRaises(TypeError):
            pickle.dumps(origin)
        other = self.root / "another-root"
        other.mkdir()
        with self.assertRaisesRegex(ValueError, "another project root"):
            origin.current_paths(other)

    def test_diagnostic_added_during_namespace_scan_is_preserved_and_refuses(self):
        origin = self.origin()
        primary = project_lifecycle_lock_path(self.root)
        hint = primary.with_name(primary.name + ".owner.json")
        stream = inventory._stream
        added = False

        def change(*args, **kwargs):
            nonlocal added
            result = stream(*args, **kwargs)
            if not added:
                added = True
                hint.write_bytes(b"concurrent hint")
            return result

        with (
            patch.object(inventory, "_stream", side_effect=change),
            self.assertRaises(ValueError),
        ):
            self.observe(origin)
        self.assertEqual(hint.read_bytes(), b"concurrent hint")

    def test_runtime_to_original_hardlink_still_crosses_partition(self):
        origin = self.origin()
        primary = project_lifecycle_lock_path(self.root)
        alias = self.root / "original-alias"
        os.link(primary, alias)
        with self.assertRaises(ValueError):
            self.observe(origin)
        self.assertTrue(alias.exists())
