"""Actual host creation provenance and source capture across native processes."""

from __future__ import annotations

import json
import os
import pickle
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai import _portable_lock as locking
from literate_ai.adapters import runtime_mutex_origins as origins
from literate_ai.adapters.component_lock_application import update_component_lock
from literate_ai.adapters.component_locks import (
    ComponentLockStore,
    ComponentLockStoreError,
)
from literate_ai.adapters.harness_complete_tree import complete_scope
from literate_ai.adapters.harness_tree import copy_retained_source_tree
from literate_ai.adapters.lifecycle_lock import (
    ProjectLifecycleLockError,
    _project_lifecycle_custody,
    project_lifecycle_lock_path,
)
from literate_ai.adapters.selected_harness_source import capture_selected_harness_source
from tests.critical import test_complete_harness_source as fixtures


@unittest.skipIf(os.name == "nt", "requires native POSIX retained source observation")
class RuntimeMutexOriginsTests(unittest.TestCase):
    def fixture(self, implementation="."):
        fixture = fixtures.CompleteHarnessSourceTests("runTest")
        self.addCleanup(fixture.doCleanups)
        case, source, expected = fixture.fixture(implementation)
        self.state = case.base / "host-state"
        environment = patch.dict(os.environ, {"LITAI_STATE_DIR": str(self.state)})
        environment.start()
        self.addCleanup(environment.stop)
        return case, source, expected

    def update_lock(self, case):
        return update_component_lock(
            case.root / "components/chosen",
            target_name="host",
            flavor_selectors=("+flavor://legacy-adoption/build-legacy-shim",),
            flavor_roots=(case.root / "flavors",),
        )

    def clone(self, case, source):
        root = case.base / "clone"
        copy_retained_source_tree(
            source.implementation_root,
            root,
            complete_scope(source.tree),
            source_context=source,
        )
        for relative in source.layout.framework_owned_paths:
            original, target = case.root / relative, root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(original.read_bytes())
            target.chmod(stat.S_IMODE(original.stat().st_mode))
        return root

    def test_actual_lock_owner_omits_only_three_proven_mutexes(self):
        case, source, _ = self.fixture()
        self.update_lock(case)
        current = capture_selected_harness_source(
            case.root, runtime_origin=source.runtime_origin
        )
        before = {row.path for row in source.tree.members}
        self.assertEqual(
            {row.path for row in current.tree.members} - before,
            {
                "components/chosen/component.lock.json",
                "components/chosen/component.resolution-audit.host.json",
            },
        )
        host = origins.read_host_mutex_origins(case.root)
        self.assertEqual(len(host.records), 4)
        with self.assertRaises(TypeError):
            pickle.dumps(host)
        unknown = (
            case.root
            / "components/chosen/.component.resolution-audit.foreign.json.write.lock"
        )
        unknown.write_bytes(b"\0")
        later = capture_selected_harness_source(
            case.root, runtime_origin=source.runtime_origin
        )
        self.assertIn(
            unknown.relative_to(case.root).as_posix(),
            {r.path for r in later.tree.members},
        )
        self.assertFalse((case.root / "MUST-NOT-RUN").exists())

    def test_new_host_lifecycle_creation_survives_a_fresh_process_read(self):
        case, source, _ = self.fixture()
        root = self.clone(case, source)
        self.assertIsNone(origins.read_host_mutex_origins(root))
        before = capture_selected_harness_source(root)
        self.assertEqual(before.tree, source.tree)
        with _project_lifecycle_custody(root, operation="native-clone-test"):
            live = capture_selected_harness_source(root)
            self.assertEqual(live.tree, source.tree)
        idle = capture_selected_harness_source(root)
        self.assertEqual(idle.tree, source.tree)
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; from pathlib import Path; "
                "from literate_ai.adapters import selected_harness_source as source; "
                "print(source.capture_selected_harness_source(Path(sys.argv[1])).tree.identity)",
                str(root),
            ],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), idle.tree.identity)
        self.assertFalse(
            Path(str(project_lifecycle_lock_path(root)) + ".owner.json").exists()
        )
        self.assertEqual(len(origins.read_host_mutex_origins(root).records), 1)

    def test_initial_live_handoff_persists_without_transaction_store_dependency(self):
        case, source, _ = self.fixture()
        case.store.rename(case.base / "retired-transaction-store")
        current = capture_selected_harness_source(case.root)
        self.assertEqual(current.tree, source.tree)
        host = origins.read_host_mutex_origins(case.root)
        self.assertEqual(len(host.records), 1)
        for record in self.state.rglob("*.json"):
            self.assertNotIn(str(case.store).encode(), record.read_bytes())

    def test_times_do_not_guard_records_or_mutexes_and_restored_bytes_are_valid(self):
        case, _, _ = self.fixture()
        with ComponentLockStore(case.root / "components/chosen").operation():
            pass
        host = origins.read_host_mutex_origins(case.root)
        record = next(
            path
            for path in self.state.rglob("*.json")
            if "component.operation"
            in json.loads(path.read_bytes())["mutex_relative_path"]
        )
        value = json.loads(record.read_bytes())
        mutex = case.root / value["mutex_relative_path"]
        for path in (record, mutex):
            node = path.stat()
            os.utime(path, ns=(node.st_atime_ns, node.st_mtime_ns + 1_000_000_000))
        host.current_paths(case.root)
        before = mutex.stat()
        mutex.write_bytes(b"X")
        os.utime(mutex, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaises(ValueError):
            host.current_paths(case.root)
        mutex.write_bytes(b"\0")
        host.current_paths(case.root)

    def test_same_byte_record_or_mutex_replacement_is_not_creation_provenance(self):
        for kind in ("record", "mutex"):
            with self.subTest(kind=kind):
                case, _, _ = self.fixture()
                with ComponentLockStore(case.root / "components/chosen").operation():
                    pass
                host = origins.read_host_mutex_origins(case.root)
                record = next(
                    path
                    for path in self.state.rglob("*.json")
                    if "component.operation"
                    in json.loads(path.read_bytes())["mutex_relative_path"]
                )
                path = (
                    record
                    if kind == "record"
                    else case.root
                    / json.loads(record.read_bytes())["mutex_relative_path"]
                )
                raw, mode = path.read_bytes(), stat.S_IMODE(path.stat().st_mode)
                saved = case.base / "saved-native-node"
                path.rename(saved)
                path.write_bytes(raw)
                path.chmod(mode)
                with self.assertRaises(ValueError):
                    host.current_paths(case.root)
                path.unlink()
                saved.rename(path)
                host.current_paths(case.root)

    def test_empty_file_race_is_preserved_by_native_lock_before_initialization(self):
        case, _, _ = self.fixture()
        path = case.root / "components/chosen/.component.operation.write.lock"
        original = locking._open_lock_with_creation

        def race(lock_path, flags, **kwargs):
            if lock_path == path and not path.exists():
                path.write_bytes(b"")
            return original(lock_path, flags, **kwargs)

        with patch.object(locking, "_open_lock_with_creation", side_effect=race):
            with self.assertRaises(ComponentLockStoreError):
                with ComponentLockStore(path.parent).operation():
                    self.fail("unproven empty source reached application code")
        self.assertEqual(path.read_bytes(), b"")
        self.assertEqual(len(origins.read_host_mutex_origins(case.root).records), 1)

    def test_real_child_crash_keeps_partial_record_and_refuses_later_application(self):
        case, source, _ = self.fixture()
        code = """
import os, sys
from pathlib import Path
from literate_ai.adapters import runtime_mutex_origins as origins
from literate_ai.adapters.component_locks import ComponentLockStore
def crash(descriptor, content):
    os.write(descriptor, content[:17])
    os.fsync(descriptor)
    os._exit(27)
origins._write_record = crash
with ComponentLockStore(Path(sys.argv[1])).operation():
    raise AssertionError('application must not run')
"""
        component = case.root / "components/chosen"
        result = subprocess.run(
            [sys.executable, "-c", code, str(component)],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 27, result.stderr)
        record = next(
            path for path in self.state.rglob("*.json") if len(path.read_bytes()) == 17
        )
        partial = record.read_bytes()
        self.assertEqual(len(partial), 17)
        with self.assertRaises(ComponentLockStoreError):
            with ComponentLockStore(component).operation():
                self.fail("partial origin granted application access")
        self.assertEqual(record.read_bytes(), partial)
        self.assertFalse((component / "component.lock.json").exists())
        with self.assertRaises(ValueError):
            capture_selected_harness_source(
                case.root, runtime_origin=source.runtime_origin
            )

    def test_unproven_empty_lifecycle_primary_is_preserved(self):
        case, source, _ = self.fixture()
        root = self.clone(case, source)
        primary = project_lifecycle_lock_path(root)
        primary.parent.mkdir(parents=True)
        primary.write_bytes(b"")
        with self.assertRaises(ProjectLifecycleLockError):
            with _project_lifecycle_custody(root, operation="unproven-primary"):
                self.fail("unproven primary reached application code")
        self.assertEqual(primary.read_bytes(), b"")
        self.assertIsNone(origins.read_host_mutex_origins(root))

    def test_foreign_owner_diagnostic_needs_supported_recovery(self):
        case, source, _ = self.fixture()
        root = self.clone(case, source)
        with _project_lifecycle_custody(root, operation="new-host-primary"):
            pass
        owner = Path(str(project_lifecycle_lock_path(root)) + ".owner.json")
        owner.write_bytes(b"foreign diagnostic\n")
        with self.assertRaisesRegex(ValueError, "diagnostic"):
            capture_selected_harness_source(root)
        self.assertEqual(owner.read_bytes(), b"foreign diagnostic\n")

    def test_directory_layout_keeps_original_behavior_without_host_records(self):
        case, source, _ = self.fixture("retained")
        self.update_lock(case)
        with _project_lifecycle_custody(case.root, operation="directory-layout"):
            current = capture_selected_harness_source(case.root)
            self.assertEqual(current.tree, source.tree)
        self.assertFalse(self.state.exists())
