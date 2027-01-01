from __future__ import annotations

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from literate_ai.adapters.authority import (
    AuthorityProjectionStoreError,
    FileAuthorityProjectionStore,
)
from literate_ai.authority import ComponentAuthorityLifecycle
from literate_ai.contracts import (
    ComponentAuthorityProjection,
    ComponentAuthorityState,
    ComponentAuthorityTransition,
    ContentIdentity,
)


def identity(character: str) -> ContentIdentity:
    return ContentIdentity.parse_uri(f"sha256:{character * 64}")


class ComponentAuthorityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = identity("1")
        self.provenance = identity("2")
        self.revision = identity("3")
        self.specification = identity("4")
        self.inventory = ComponentAuthorityLifecycle.inventory(
            component_coordinate="component://example/app",
            source_snapshot_identity=self.source,
            provenance_reference_identity=self.provenance,
            evidence_identities=(self.source,),
        )
        self.derived = ComponentAuthorityLifecycle.derive(
            self.inventory,
            component_revision_identity=self.revision,
            specification_set_identity=self.specification,
            evidence_identities=(self.specification,),
        )

    def test_store_rejects_skipped_transition_and_changed_carried_facts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = FileAuthorityProjectionStore(Path(temporary))
            store.append(self.inventory)
            changed_source = ComponentAuthorityProjection(
                component_coordinate=self.inventory.component_coordinate,
                component_revision_identity=self.revision,
                state=ComponentAuthorityState.SPEC_ASSISTED,
                transition=ComponentAuthorityTransition.SPEC_DERIVATION,
                source_snapshot_identity=identity("9"),
                specification_set_identity=self.specification,
                target_lock_identity=None,
                generation_closure=None,
                verifier_identity=None,
                policy_identity=None,
                evidence_identities=(self.specification,),
                provenance_reference_identity=self.provenance,
                prior_projection_identity=self.inventory.identity,
            )
            with self.assertRaises(AuthorityProjectionStoreError):
                store.append(changed_source)

            skipped = ComponentAuthorityProjection(
                component_coordinate=self.inventory.component_coordinate,
                component_revision_identity=self.revision,
                state=ComponentAuthorityState.DERIVED_SOURCE_RETAINED,
                transition=ComponentAuthorityTransition.HUMAN_ACCEPTANCE,
                source_snapshot_identity=identity("9"),
                specification_set_identity=self.specification,
                target_lock_identity=None,
                generation_closure=None,
                verifier_identity=None,
                policy_identity=None,
                evidence_identities=(identity("5"),),
                provenance_reference_identity=identity("8"),
                prior_projection_identity=self.inventory.identity,
            )
            with self.assertRaises(AuthorityProjectionStoreError):
                store.append(skipped)

    def test_store_rejects_symlinked_authority_ancestor(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            outside = root / "outside"
            project.mkdir()
            outside.mkdir()
            try:
                (project / "provenance").symlink_to(outside, target_is_directory=True)
            except OSError as error:
                self.skipTest(f"host cannot create symlinks: {error}")
            with self.assertRaises(AuthorityProjectionStoreError):
                FileAuthorityProjectionStore(project).append(self.inventory)
            self.assertFalse((outside / "component-authority").exists())

    def test_concurrent_children_cannot_fork_current_history(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = FileAuthorityProjectionStore(Path(temporary))
            store.append(self.inventory)
            first = self.derived
            second = ComponentAuthorityLifecycle.derive(
                self.inventory,
                component_revision_identity=self.revision,
                specification_set_identity=self.specification,
                evidence_identities=(identity("e"),),
            )
            with ThreadPoolExecutor(max_workers=2) as executor:
                outcomes = list(
                    executor.map(
                        lambda projection: self._append_outcome(store, projection),
                        (first, second),
                    )
                )
            self.assertEqual(sorted(outcomes), ["accepted", "rejected"])
            self.assertEqual(len(store.history("component://example/app")), 2)

    @staticmethod
    def _append_outcome(
        store: FileAuthorityProjectionStore,
        projection: ComponentAuthorityProjection,
    ) -> str:
        try:
            store.append(projection)
        except AuthorityProjectionStoreError:
            return "rejected"
        return "accepted"

    def test_append_lock_obeys_windows_lock_001_open_and_fsync_contract(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = FileAuthorityProjectionStore(root)
            lock_dir = root / "lock-target"
            lock_dir.mkdir()
            lock_path = lock_dir / ".append.lock"

            real_open = os.open
            real_fsync = os.fsync
            open_flags_seen: list[int] = []
            lock_fds: set[int] = set()
            fsynced_lock_fds: list[int] = []

            def spy_open(path, flags, *args, **kwargs):
                fd = real_open(path, flags, *args, **kwargs)
                if Path(path) == lock_path:
                    open_flags_seen.append(flags)
                    lock_fds.add(fd)
                return fd

            def spy_fsync(fd):
                if fd in lock_fds:
                    fsynced_lock_fds.append(fd)
                return real_fsync(fd)

            with (
                mock.patch("os.open", side_effect=spy_open),
                mock.patch("os.fsync", side_effect=spy_fsync),
            ):
                with store._append_lock(lock_dir):
                    self.assertTrue(lock_path.is_file())
                    self.assertEqual(lock_path.stat().st_size, 1)
                self.assertEqual(lock_path.read_bytes(), b"\0")

            self.assertEqual(len(open_flags_seen), 1)
            cloexec = getattr(os, "O_CLOEXEC", 0)
            if cloexec:
                self.assertEqual(
                    open_flags_seen[0] & cloexec,
                    0,
                    "WINDOWS-LOCK-001: _append_lock must not pass O_CLOEXEC",
                )
            self.assertEqual(
                fsynced_lock_fds,
                [],
                "WINDOWS-LOCK-001: _append_lock must not fsync the advisory lock fd",
            )


if __name__ == "__main__":
    unittest.main()
