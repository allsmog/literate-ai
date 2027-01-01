"""Bind source moves to real published metadata, without acquiring ownership."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import retained_layout_source_plan as plans
from literate_ai.adapters.exclusive_file import file_observation_stamp
from literate_ai.adapters.lifecycle_lock import (
    _project_lifecycle_custody,
    project_lifecycle_lock_path,
)
from literate_ai.adapters.retained_layout import RETAINED_LAYOUT_PATH
from literate_ai.adapters.retained_layout_action import acquire_initial_metadata_action
from literate_ai.adapters.retained_layout_inventory import (
    observe_original_retained_namespace,
)
from literate_ai.adapters.retained_layout_metadata import render_initial_layout_metadata
from literate_ai.adapters.retained_layout_recovery import (
    RetainedLayoutMetadataIntent,
    prepare_initial_layout_recovery_intent,
)
from literate_ai.contracts.identity import canonical_identity
from literate_ai.contracts.retained_project import RetainedProjectLimits
from tests.critical.test_retained_layout_metadata import inputs


@unittest.skipIf(os.name == "nt", "Source placement topology requires POSIX")
class InitialSourcePlacementPlanTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root, self.store = self.base / "project", self.base / "store"
        self.root.mkdir()
        self.store.mkdir(mode=0o700)
        for name, mode in (
            ("docs", 0o751),
            (".literate", 0o750),
            ("components", 0o755),
            ("src", 0o751),
            ("src/empty", 0o711),
            ("components/retained-input", 0o750),
            ("empty", 0o705),
        ):
            (self.root / name).mkdir(mode=mode)
        for name in (
            "docs/local.md",
            ".literate/operator.bin",
            "components/retained-input/data",
        ):
            (self.root / name).write_bytes(b"retained input\0")
        self.source = self.root / "src/code.bin"
        self.source.write_bytes(b"source bytes\0")
        self.source.chmod(0o751)
        os.link(self.source, self.root / "src/peer.bin")
        (self.root / "src/alias").symlink_to("code.bin")
        (self.root / "src-alias").symlink_to("src")

    @contextmanager
    def publication(
        self,
        implementation="retained",
        wrapper="components/custom",
        *,
        publish=True,
        action=True,
        extra_metadata=(),
    ):
        values = inputs(implementation, wrapper)
        metadata = render_initial_layout_metadata(**values) + extra_metadata
        original = observe_original_retained_namespace(
            self.root, RetainedProjectLimits(100, 4096, 32768)
        )
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            intent = prepare_initial_layout_recovery_intent(
                self.root,
                original,
                custody,
                recovery_root=self.store,
                reviewed_plan_identity="sha256:" + "a" * 64,
                metadata=metadata,
            )
            layout = next(
                item for item in metadata if item.path == RETAINED_LAYOUT_PATH
            )
            declaration = plans.RetainedLayoutDeclaration.from_dict(
                json.loads(layout.content)
            )

            def observe():
                return plans.plan_initial_source_placement(
                    self.root,
                    intent.path,
                    expected_intent_identity=intent.identity,
                    expected_layout_identity=declaration.identity,
                )

            if action:
                with acquire_initial_metadata_action(
                    self.root,
                    original,
                    custody,
                    intent,
                    expected_intent_identity=intent.identity,
                    expected_plan_identity="sha256:" + "a" * 64,
                    acknowledge=True,
                ) as owner:
                    if publish:
                        owner.publish_all()
                    yield intent, declaration, original, observe
            else:
                yield intent, declaration, original, observe

    def snapshot(self):
        result = {}
        for root in (self.root, self.store):
            for path in (root, *root.rglob("*")):
                node = path.lstat()
                raw = (
                    path.read_bytes()
                    if stat.S_ISREG(node.st_mode)
                    else os.fsencode(os.readlink(path))
                    if stat.S_ISLNK(node.st_mode)
                    else b""
                )
                result[str(path.relative_to(self.base))] = (
                    file_observation_stamp(node),
                    hashlib.sha256(raw).hexdigest(),
                )
        return result

    def test_plain_placement_splits_shared_original_ancestors_and_keeps_whole_subtrees(
        self,
    ):
        with self.publication() as (_intent, _decl, original, observe):
            plan = observe()
            data = plan.to_dict()
            self.assertEqual(data["blocked_reasons"], [])
            self.assertFalse(data["mutation_authorized"])
            self.assertFalse(data["apply_implemented"])
            self.assertFalse(data["live_custody_checked"])
            self.assertEqual(plan.identity, canonical_identity(data).uri)
            geometry = data["geometry"]
            self.assertEqual(
                geometry["shared_original_directories"],
                [".literate", "components", "docs"],
            )
            self.assertEqual(
                {row["source"] for row in geometry["moves"]},
                {
                    ".literate/operator.bin",
                    "components/retained-input",
                    "docs/local.md",
                    "empty",
                    "src",
                    "src-alias",
                },
            )
            self.assertTrue(
                all(
                    row["target"] == "retained/" + row["source"]
                    for row in geometry["moves"]
                )
            )
            clones = {row["source"]: row for row in geometry["directory_clones"]}
            self.assertEqual(clones["docs"]["mode"], 0o751)
            self.assertEqual(clones[".literate"]["mode"], 0o750)
            self.assertEqual(
                clones["."]["mode"], stat.S_IMODE(original.namespace.root_stamp[2])
            )
            self.assertEqual(
                data["source_hardlink_groups"][0]["members"],
                ["src/code.bin", "src/peer.bin"],
            )
            self.assertEqual(data["source_hardlink_groups"][0]["link_count"], 2)
            data["geometry"]["moves"].clear()
            self.assertTrue(plan.to_dict()["geometry"]["moves"])

    def test_root_placement_does_not_move_original_nodes(self):
        with self.publication(".") as (_intent, _decl, _original, observe):
            before = self.snapshot()
            data = observe().to_dict()
            self.assertEqual(data["blocked_reasons"], [])
            self.assertEqual(
                data["geometry"],
                {
                    "moves": [],
                    "directory_clones": [],
                    "new_ancestors": [],
                    "shared_original_directories": [],
                },
            )
            self.assertEqual(before, self.snapshot())

    def test_original_runtime_ancestors_and_unknown_inputs_remain_separate_from_mutex(
        self,
    ):
        primary = project_lifecycle_lock_path(self.root)
        primary.parent.mkdir(parents=True, mode=0o751)
        primary.parent.parent.chmod(0o750)
        note = primary.parent.parent / "operator.bin"
        note.write_bytes(b"original runtime-neighbor input")
        original_parent_inode = primary.parent.stat().st_ino
        with self.publication() as (_intent, _decl, _original, observe):
            mutex_inode = primary.stat().st_ino
            data = observe().to_dict()
            self.assertEqual(data["blocked_reasons"], [])
            geometry = data["geometry"]
            paths = {row["source"] for row in geometry["moves"]}
            self.assertIn(".litai-locks/operator.bin", paths)
            self.assertNotIn(primary.relative_to(self.root).as_posix(), paths)
            clones = {row["source"]: row for row in geometry["directory_clones"]}
            runtime_parent = primary.parent.relative_to(self.root).as_posix()
            self.assertEqual(clones[".litai-locks"]["mode"], 0o750)
            self.assertEqual(clones[runtime_parent]["mode"], 0o751)
            self.assertEqual(primary.stat().st_ino, mutex_inode)
            self.assertEqual(primary.parent.stat().st_ino, original_parent_inode)
            self.assertEqual(note.read_bytes(), b"original runtime-neighbor input")

    def test_empty_original_source_preserves_root_geometry_without_invented_members(
        self,
    ):
        for path in self.root.iterdir():
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        with self.publication() as (_intent, _decl, _original, observe):
            data = observe().to_dict()
            self.assertEqual(data["blocked_reasons"], [])
            self.assertEqual(data["physical"]["nodes"], [])
            self.assertEqual(data["geometry"]["moves"], [])
            self.assertEqual(len(data["geometry"]["directory_clones"]), 1)
            self.assertEqual(data["geometry"]["directory_clones"][0]["source"], ".")

    def test_root_partition_cannot_omit_a_published_metadata_file(self):
        extra = RetainedLayoutMetadataIntent("docs/unpartitioned.bin", b"metadata")
        with self.publication(".", extra_metadata=(extra,)) as (
            _intent,
            _decl,
            _original,
            observe,
        ):
            self.assertIn(
                "root-framework-partition-mismatch",
                observe().to_dict()["blocked_reasons"],
            )

    def test_hardlink_added_outside_source_is_not_treated_as_a_complete_group(self):
        with self.publication() as (_intent, _decl, _original, observe):
            external = self.base / "external-link"
            os.link(self.source, external)
            self.assertIn(
                "source-hardlink-group-incomplete",
                observe().to_dict()["blocked_reasons"],
            )
            self.assertEqual(external.read_bytes(), b"source bytes\0")

    def test_custom_wrapper_and_missing_destination_parents_have_explicit_geometry(
        self,
    ):
        with self.publication("new/implementation") as (
            _intent,
            _decl,
            _original,
            observe,
        ):
            data = observe().to_dict()
            self.assertEqual(data["blocked_reasons"], [])
            self.assertEqual(
                data["geometry"]["new_ancestors"], [{"path": "new", "mode": 0o755}]
            )
            self.assertEqual(
                data["geometry"]["directory_clones"][0]["target"], "new/implementation"
            )

    def test_nested_wrapper_implementation_keeps_actual_wrapper_ancestor_in_place(self):
        with self.publication("components/custom/implementation") as (
            _intent,
            _decl,
            _original,
            observe,
        ):
            data = observe().to_dict()
            self.assertEqual(data["blocked_reasons"], [])
            self.assertEqual(data["physical"]["destination"]["state"], "absent")
            self.assertEqual(
                [row["path"] for row in data["physical"]["destination"]["ancestors"]],
                ["components", "components/custom"],
            )
            self.assertNotIn(
                "components", {row["source"] for row in data["geometry"]["moves"]}
            )
            self.assertTrue((self.root / "components/custom/component.md").is_file())

    def test_planning_acquires_no_leases_or_writes(self):
        with self.publication() as (_intent, _decl, _original, observe):
            before = self.snapshot()
            opening = os.open

            def readonly(path, flags, *args, **kwargs):
                self.assertFalse(
                    flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
                )
                return opening(path, flags, *args, **kwargs)

            with (
                patch("os.open", side_effect=readonly),
                patch("os.mkdir", side_effect=AssertionError("mkdir")),
                patch("os.fsync", side_effect=AssertionError("fsync")),
                patch(
                    "literate_ai._portable_lock.acquire_file_lock",
                    side_effect=AssertionError("lease"),
                ),
            ):
                self.assertEqual(observe().to_dict()["blocked_reasons"], [])
            self.assertEqual(before, self.snapshot())

    def test_missing_action_and_staged_metadata_do_not_authorize_source_moves(self):
        with self.publication(publish=False) as (_intent, _decl, _original, observe):
            self.assertIn(
                "metadata-publication-incomplete",
                observe().to_dict()["blocked_reasons"],
            )

    def test_no_action_intent_requires_metadata_publication(self):
        with self.publication(action=False) as (_intent, _decl, _original, observe):
            self.assertIn(
                "metadata-publication-incomplete",
                observe().to_dict()["blocked_reasons"],
            )

    def test_existing_destination_is_preserved_and_blocked(self):
        (self.root / "retained").mkdir()
        (self.root / "retained/foreign").write_bytes(b"foreign")
        with self.publication() as (_intent, _decl, _original, observe):
            self.assertIn(
                "implementation-destination-occupied",
                observe().to_dict()["blocked_reasons"],
            )
            self.assertEqual((self.root / "retained/foreign").read_bytes(), b"foreign")

    def test_destination_portable_alias_refuses(self):
        (self.root / "Retained").mkdir()
        with self.publication() as (_intent, _decl, _original, observe):
            self.assertIn(
                "implementation-destination-portable-alias",
                observe().to_dict()["blocked_reasons"],
            )

    def test_destination_parent_symlink_refuses_without_following(self):
        (self.root / "redirect").symlink_to("src")
        with self.publication("redirect/implementation") as (
            _intent,
            _decl,
            _original,
            observe,
        ):
            self.assertIn(
                "implementation-destination-unsafe-parent",
                observe().to_dict()["blocked_reasons"],
            )
            self.assertFalse((self.root / "src/implementation").exists())

    def test_git_administration_stays_outside_moves(self):
        subprocess.run(
            ["git", "init", "--quiet", str(self.root)], check=True, capture_output=True
        )
        with self.publication() as (_intent, _decl, _original, observe):
            before = (self.root / ".git/HEAD").read_bytes()
            data = observe().to_dict()
            self.assertEqual(data["blocked_reasons"], [])
            self.assertFalse(
                any(
                    row["source"].startswith(".git")
                    for row in data["geometry"]["moves"]
                )
            )
            self.assertEqual((self.root / ".git/HEAD").read_bytes(), before)

    def test_destination_inside_git_is_blocked_even_when_absent(self):
        from literate_ai.adapters.retained_layout import (
            RetainedLayoutError,
            RetainedLayoutSelection,
        )

        with self.assertRaises(RetainedLayoutError):
            RetainedLayoutSelection.from_values(
                "components/custom", ".git/implementation"
            )
        with self.publication("nested/.git/implementation") as (
            _intent,
            _decl,
            _original,
            observe,
        ):
            self.assertIn(
                "implementation-crosses-git-administration",
                observe().to_dict()["blocked_reasons"],
            )

    def test_combined_destination_and_original_path_bound_refuses_without_writes(self):
        implementation = "/".join(["x" * 200] * 20) + "/" + "y" * 68
        self.assertLessEqual(len(implementation.encode("utf-8")), 4096)
        with self.publication(implementation) as (_intent, _decl, _original, observe):
            before = self.snapshot()
            with self.assertRaisesRegex(ValueError, "path exceeds its byte bound"):
                observe()
            self.assertEqual(before, self.snapshot())

    def test_destination_overlapping_framework_metadata_is_blocked(self):
        from literate_ai.adapters.retained_layout import (
            RetainedLayoutError,
            RetainedLayoutSelection,
        )

        with self.assertRaises(RetainedLayoutError):
            RetainedLayoutSelection.from_values("components/custom", ".literate")
        with self.publication("docs") as (_intent, _decl, _original, observe):
            self.assertIn(
                "implementation-overlaps-framework-or-runtime",
                observe().to_dict()["blocked_reasons"],
            )

    def test_independent_child_requires_its_own_supported_transition(self):
        (self.root / "child").mkdir()
        (self.root / "child/literate.project.json").write_bytes(b"child authority\n")
        with self.publication() as (_intent, _decl, _original, observe):
            self.assertIn(
                "source-movement-crosses-independent-project",
                observe().to_dict()["blocked_reasons"],
            )

    def test_future_source_addition_changes_plan_instead_of_becoming_hidden(self):
        with self.publication() as (_intent, _decl, _original, observe):
            before = observe()
            (self.root / "docs/future.bin").write_bytes(b"future original input")
            after = observe()
            self.assertNotEqual(before.identity, after.identity)
            self.assertIn(
                "original-source-changed-or-unobserved",
                after.to_dict()["blocked_reasons"],
            )

    def test_source_change_during_planning_refuses_and_preserves_changed_bytes(self):
        with self.publication() as (_intent, _decl, _original, observe):
            actual = plans._observations
            calls = 0

            def change(*args):
                nonlocal calls
                data = actual(*args)
                calls += 1
                if calls == 1:
                    self.source.write_bytes(b"concurrent changed bytes")
                return data

            with (
                patch.object(plans, "_observations", side_effect=change),
                self.assertRaisesRegex(ValueError, "changed during observation"),
            ):
                observe()
            self.assertEqual(self.source.read_bytes(), b"concurrent changed bytes")

    def test_foreign_source_reservation_requires_explicit_recovery(self):
        with self.publication() as (_intent, _decl, _original, observe):
            first = observe().to_dict()
            reservation = Path(first["reservation_path"])
            reservation.write_bytes(b"foreign reservation")
            data = observe().to_dict()
            self.assertIn(
                "source-placement-reservation-exists", data["blocked_reasons"]
            )
            self.assertEqual(reservation.read_bytes(), b"foreign reservation")

    def test_wrong_reviewed_layout_identity_refuses(self):
        with self.publication() as (intent, _decl, _original, _observe):
            with self.assertRaisesRegex(ValueError, "layout identity"):
                plans.plan_initial_source_placement(
                    self.root,
                    intent.path,
                    expected_intent_identity=intent.identity,
                    expected_layout_identity="sha256:" + "b" * 64,
                )

    def test_normal_owner_cleanup_allows_passive_planning_without_recreating_a_hint(
        self,
    ):
        with self.publication() as (intent, declaration, _original, _observe):
            pass
        primary = project_lifecycle_lock_path(self.root)
        hint = primary.with_name(primary.name + ".owner.json")
        self.assertFalse(hint.exists())
        before = self.snapshot()
        data = plans.plan_initial_source_placement(
            self.root,
            intent.path,
            expected_intent_identity=intent.identity,
            expected_layout_identity=declaration.identity,
        ).to_dict()
        self.assertEqual(data["blocked_reasons"], [])
        self.assertEqual(
            [row["state"] for row in data["runtime"]], ["matching", "absent"]
        )
        self.assertFalse(data["live_custody_checked"])
        self.assertFalse(data["mutation_authorized"])
        self.assertEqual(before, self.snapshot())

    def test_foreign_hint_after_cleanup_is_preserved_and_blocks_planning(self):
        with self.publication() as (intent, declaration, _original, _observe):
            pass
        primary = project_lifecycle_lock_path(self.root)
        hint = primary.with_name(primary.name + ".owner.json")
        hint.write_bytes(b"foreign runtime diagnostic")
        data = plans.plan_initial_source_placement(
            self.root,
            intent.path,
            expected_intent_identity=intent.identity,
            expected_layout_identity=declaration.identity,
        ).to_dict()
        self.assertIn("runtime-state-unresolved", data["blocked_reasons"])
        self.assertEqual(hint.read_bytes(), b"foreign runtime diagnostic")

    def test_identical_byte_replacement_of_permanent_primary_refuses(self):
        with self.publication() as (intent, declaration, _original, _observe):
            pass
        primary = project_lifecycle_lock_path(self.root)
        replacement = self.base / "replacement"
        replacement.write_bytes(primary.read_bytes())
        os.replace(replacement, primary)
        data = plans.plan_initial_source_placement(
            self.root,
            intent.path,
            expected_intent_identity=intent.identity,
            expected_layout_identity=declaration.identity,
        ).to_dict()
        self.assertIn("runtime-state-unresolved", data["blocked_reasons"])
        self.assertEqual(primary.read_bytes(), b"\0")


if __name__ == "__main__":
    unittest.main()
