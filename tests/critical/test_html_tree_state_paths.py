"""Actual native lineage and marker changes invalidate held state observations."""

import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import html_tree_state_paths as paths
from literate_ai.adapters.html_tree_journal_observation import _private_directory
from literate_ai.adapters.html_tree_output_initialization import _node
from literate_ai.adapters.html_tree_state_paths import (
    observe_html_tree_authority_paths,
    observe_html_tree_state_paths,
)
from literate_ai.adapters.repository_refresh import _local_identity_wire
from literate_ai.cache_directories import CacheDirectoryError, ensure_cache_directory


@unittest.skipUnless(os.name == "posix", "native held state descriptors require POSIX")
class HtmlTreeStatePathsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.paths = [
            self.state / "managed",
            self.state / "managed/target",
            self.state / "managed/target/cas",
        ]
        self.nodes = {}
        for path in self.paths:
            path.mkdir(mode=0o700)
            ensure_cache_directory(path, kind="object", project_root=self.state)
            self.nodes[path] = _private_directory(path)
        self.node = _private_directory(self.state)

    def observe(self):
        return observe_html_tree_state_paths(self.state, self.node, self.nodes)

    def test_unchanged_paths_and_marker_bytes_remain_current_and_context_expires(self):
        before = {p: p.read_bytes() for p in self.state.rglob("*.json")}
        with self.observe() as current:
            current()
            current()
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        with self.assertRaisesRegex(ValueError, "context-ended"):
            current()

    def test_redirected_ancestor_refuses_even_when_original_leaf_inode_survives(self):
        returned = False
        with self.assertRaises(ValueError):
            with self.observe() as current:
                saved = self.root / "original-state"
                self.state.rename(saved)
                self.state.symlink_to(saved, target_is_directory=True)
                current()
                returned = True
        self.assertFalse(returned, "a stale lineage was exposed before context close")
        self.assertTrue(
            (self.state / "managed/target/cas").samefile(saved / "managed/target/cas")
        )

    def test_marker_edit_is_read_and_refused_without_repair(self):
        marker = self.paths[-1] / ".litai-cache-root.json"
        changed = b"foreign marker must survive"
        with self.assertRaises(CacheDirectoryError):
            with self.observe() as current:
                marker.write_bytes(changed)
                current()
        self.assertEqual(marker.read_bytes(), changed)

    def test_directory_mode_change_invalidates_held_original_node(self):
        with self.assertRaises(ValueError):
            with self.observe() as current:
                self.paths[-1].chmod(0o755)
                current()
        self.assertEqual(self.paths[-1].stat().st_mode & 0o777, 0o755)

    def test_descriptor_budget_fallback_preserves_complete_marker_checks(self):
        @contextmanager
        def unavailable(_state):
            yield None

        with patch(
            "literate_ai.adapters.html_tree_state_paths._directory_access", unavailable
        ):
            with self.assertRaises(CacheDirectoryError):
                with self.observe() as current:
                    (self.paths[0] / ".litai-cache-root.json").write_bytes(b"changed")
                    current()

    def test_inherited_guard_refuses_in_a_forked_process(self):
        with self.observe() as current:
            child = os.fork()
            if child == 0:
                try:
                    current()
                except ValueError:
                    os._exit(0)
                except BaseException:
                    os._exit(2)
                os._exit(3)
            _, status = os.waitpid(child, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)

    def test_fifo_marker_refuses_without_waiting_for_a_writer(self):
        marker = self.paths[-1] / ".litai-cache-root.json"
        with self.assertRaises(CacheDirectoryError):
            with self.observe() as current:
                marker.rename(marker.with_suffix(".saved"))
                os.mkfifo(marker, 0o600)
                current()
        self.assertTrue(marker.exists())

    def test_oversized_marker_refuses_before_payload_read(self):
        marker = self.paths[-1] / ".litai-cache-root.json"
        with self.assertRaises(CacheDirectoryError):
            with self.observe() as current:
                marker.write_bytes(b"x" * 65537)
                target = marker.stat()
                read = os.read

                def guarded_read(descriptor, count):
                    value = os.fstat(descriptor)
                    if (value.st_dev, value.st_ino) == (target.st_dev, target.st_ino):
                        raise AssertionError("oversized marker was read")
                    return read(descriptor, count)

                with patch(
                    "literate_ai.adapters.html_tree_state_paths.os.read",
                    side_effect=guarded_read,
                ):
                    current()
        self.assertEqual(marker.stat().st_size, 65537)

    def test_source_replacement_refuses_before_coordinate_guard_returns(self):
        source = self.root / "input"
        source.mkdir(mode=0o700)
        project_node = _local_identity_wire(_node(self.root.stat()))
        source_node = _local_identity_wire(_node(source.stat()))
        returned = False
        with self.assertRaises(ValueError):
            with observe_html_tree_authority_paths(
                self.root, source, project_node, source_node
            ) as current:
                source.rename(self.root / "original-input")
                source.mkdir(mode=0o700)
                current()
                returned = True
        self.assertFalse(returned)
        self.assertTrue((self.root / "original-input").is_dir())

    def test_unchanged_authority_coordinates_expire_without_writes(self):
        node = _local_identity_wire(_node(self.root.stat()))
        with observe_html_tree_authority_paths(
            self.root, self.root, node, node
        ) as current:
            current()
        with self.assertRaisesRegex(ValueError, "context-ended"):
            current()

    def test_reused_descriptor_refuses_equal_byte_foreign_marker(self):
        seen = []
        original = paths._marker_current

        def remember(descriptor, expected):
            if descriptor not in seen:
                seen.append(descriptor)
            return original(descriptor, expected)

        foreign = self.root / "foreign"
        foreign.mkdir(mode=0o700)
        marker = foreign / ".litai-cache-root.json"
        content = (self.paths[-1] / marker.name).read_bytes()
        marker.write_bytes(content)
        with patch.object(paths, "_marker_current", remember):
            with self.assertRaisesRegex(ValueError, "state-custody-changed"):
                with self.observe() as current:
                    self.assertEqual(len(seen), 3)
                    replacement = os.open(foreign, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.dup2(replacement, seen[-1])
                    finally:
                        os.close(replacement)
                    current()
        self.assertEqual(marker.read_bytes(), content)
