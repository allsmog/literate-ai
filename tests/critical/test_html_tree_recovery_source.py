"""Actual hash-only source custody for a separately issued recovery selection."""

import copy
import os
import pickle
import shutil
import unittest
from dataclasses import replace
from unittest.mock import patch

from literate_ai.adapters import html_tree_output_initialization as output
from literate_ai.adapters import html_tree_recovery_source as recovery
from literate_ai.adapters import native_sdk_tree_custody as capture
from literate_ai.storage import FileSystemCAS
from tests.support import fixtures_html_tree_recovery_source as _shared_fixtures


@unittest.skipUnless(os.name == "posix", "recovery source custody requires POSIX")
class HtmlTreeRecoverySourceTests(_shared_fixtures.HtmlTreeRecoverySourceFixtures):
    def test_output_edit_after_closing_capture_refuses_before_source_is_issued(self):
        info = self.interrupted("closing-capture-output-edit", moved=True)
        actual = recovery._capture_composed_native_tree
        calls = []
        issued = False
        with self.assertRaises(ValueError):
            with self.observe(info) as native:
                page = next(native.generation_path.glob("*.html"))
                original = page.read_bytes()
                changed = (b"X" if original[:1] != b"X" else b"Y") + original[1:]
                parent_before = output._signature(page.parent.stat())
                mode = page.stat().st_mode & 0o777

                def capture_then_edit(*args, **options):
                    result = actual(*args, **options)
                    calls.append(True)
                    if len(calls) == 2:
                        page.chmod(mode | 0o200)
                        page.write_bytes(changed)
                        page.chmod(mode)
                        self.assertEqual(
                            output._signature(page.parent.stat()), parent_before
                        )
                    return result

                with patch.object(
                    recovery, "_capture_composed_native_tree", capture_then_edit
                ):
                    with self.source(info, native):
                        issued = True
        self.assertEqual(len(calls), 2)
        self.assertFalse(issued)
        self.assertEqual(page.read_bytes(), changed)

    def test_inside_source_selection_reobserves_complete_source_without_writes(self):
        info = self.interrupted("hash-only-source")
        with self.observe(info) as native:
            before = self.snapshot(info.case.source.parent)
            with (
                patch.object(
                    capture.tempfile,
                    "TemporaryDirectory",
                    side_effect=AssertionError("hash-only scratch write"),
                ),
                patch.object(
                    FileSystemCAS,
                    "put_bytes",
                    side_effect=AssertionError("hash-only CAS write"),
                ),
                patch.object(
                    FileSystemCAS,
                    "put_file",
                    side_effect=AssertionError("hash-only payload write"),
                ),
            ):
                with self.source(info, native) as source:
                    source.require_current()
                    self.assertEqual(
                        source.tree.identity.uri, info.data["source_identity"]
                    )
                    self.assertTrue(source.to_dict()["current_source_verified"])
                    self.assertFalse(source.to_dict()["grants_output_ownership"])
                    directories, files, guard = output._html_tree_capture_exclusions(
                        source,
                        info.case.source,
                        reserved_memory_bytes=source.retained_memory_bytes,
                    )
                    self.assertEqual(
                        directories, frozenset({info.request.namespace_path})
                    )
                    self.assertEqual(files, frozenset())
                    guard(reserved_memory_bytes=source.retained_memory_bytes)
            self.assertEqual(self.snapshot(info.case.source.parent), before)
            with self.assertRaisesRegex(ValueError, "context-ended"):
                source.require_current()
            with self.assertRaisesRegex(ValueError, "context-ended"):
                guard(reserved_memory_bytes=100000000)
            native.require_current()

    def test_outside_source_output_needs_no_source_exclusion(self):
        case = self.case("outside-source", source_root="inputs", output_root="site")
        with (
            patch.object(
                output.InitialHtmlTreeOutput,
                "publish_generation",
                side_effect=InterruptedError,
            ),
            self.assertRaises(InterruptedError),
        ):
            self.publish(case)
        info = self.recorded(case)
        with self.observe(info) as native, self.source(info, native) as source:
            directories, files, _guard = output._html_tree_capture_exclusions(
                source,
                case.source / "inputs",
                reserved_memory_bytes=source.retained_memory_bytes,
            )
            self.assertEqual((directories, files), (frozenset(), frozenset()))
            self.assertEqual(source.tree.identity, native.tree.identity)

    def test_payload_edits_and_top_level_additions_refuse_without_writes(self):
        for addition in (False, True):
            info = self.interrupted("addition" if addition else "edit")
            path = info.case.source / ("new-file" if addition else "payload.txt")
            path.write_bytes(b"preserve changed source")
            with self.observe(info) as native:
                before = self.snapshot(info.case.source.parent)
                with self.assertRaisesRegex(ValueError, "recovery-source-stale"):
                    with self.source(info, native):
                        self.fail("stale source accepted")
                self.assertEqual(self.snapshot(info.case.source.parent), before)
            self.assertEqual(path.read_bytes(), b"preserve changed source")
            self.assertFalse(info.case.index.exists())

    def test_added_source_between_initial_and_closing_capture_refuses(self):
        info = self.interrupted("source-recapture")
        actual = recovery._capture_composed_native_tree
        calls = []
        foreign = info.case.source / "concurrent-source"

        def capture_then_add(*args, **options):
            result = actual(*args, **options)
            calls.append(True)
            if len(calls) == 1:
                foreign.write_bytes(b"preserve concurrent source")
            return result

        with self.observe(info) as native:
            with patch.object(
                recovery, "_capture_composed_native_tree", capture_then_add
            ):
                with self.assertRaisesRegex(ValueError, "recovery-source-stale"):
                    with self.source(info, native):
                        self.fail("closing capture was skipped")
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(foreign.read_bytes(), b"preserve concurrent source")

    def test_changed_source_alias_target_refuses_without_following_it(self):
        case = self.case("source-alias")
        alias = case.source / "alias"
        alias.symlink_to("payload.txt")
        with (
            patch.object(
                output.InitialHtmlTreeOutput,
                "publish_generation",
                side_effect=InterruptedError,
            ),
            self.assertRaises(InterruptedError),
        ):
            self.publish(case)
        info = self.recorded(case)
        alias.unlink()
        alias.symlink_to("empty", target_is_directory=True)
        with self.observe(info) as native:
            with self.assertRaisesRegex(ValueError, "recovery-source-stale"):
                with self.source(info, native):
                    self.fail("changed alias topology admitted")
        self.assertEqual(os.readlink(alias), "empty")
        self.assertFalse(case.index.exists())

    def test_original_source_node_is_required_even_when_payload_bytes_match(self):
        case = self.case("source-node", source_root="inputs", output_root="site")
        with (
            patch.object(
                output.InitialHtmlTreeOutput,
                "publish_generation",
                side_effect=InterruptedError,
            ),
            self.assertRaises(InterruptedError),
        ):
            self.publish(case)
        info = self.recorded(case)
        original = case.source / "inputs"
        copied = case.source / "replacement-inputs"
        shutil.copytree(original, copied)
        original.rename(case.source / "retained-original-inputs")
        copied.rename(original)
        with self.observe(info) as native:
            with self.assertRaisesRegex(ValueError, "recovery-source-root-changed"):
                with self.source(info, native):
                    self.fail("equal-byte copied source reissued original custody")
        self.assertEqual((original / "payload.txt").read_bytes(), b"original payload\n")

    def test_wrong_request_expired_output_and_missing_memory_refuse(self):
        info = self.interrupted("source-selection")
        with self.observe(info) as native:
            with self.assertRaisesRegex(ValueError, "source-output-selection-differs"):
                with self.source(
                    info, native, request=replace(info.request, case_sensitive=False)
                ):
                    self.fail("wrong request accepted")
            with self.assertRaisesRegex(ValueError, "memory-policy-exceeded"):
                with self.source(
                    info,
                    native,
                    reserved_external_memory_bytes=info.request.limits.max_metadata_memory_bytes,
                ):
                    self.fail("unreserved source accepted")
            with self.source(info, native) as source:
                with self.assertRaisesRegex(ValueError, "reservation-missing"):
                    output._html_tree_capture_exclusions(source, info.case.source)
        with self.assertRaisesRegex(ValueError, "observation-ended"):
            with self.source(info, native):
                self.fail("expired output reissued source selection")

    def test_source_selection_cannot_be_copied_or_publish(self):
        info = self.interrupted("source-copy")
        with self.observe(info) as native, self.source(info, native) as source:
            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(TypeError):
                    operation(source)
            self.assertFalse(hasattr(source, "publish_generation"))
            self.assertFalse(hasattr(source, "stage_generation"))
            self.assertFalse(native.to_dict()["grants_source_exclusion"])

    def test_foreign_generated_member_cannot_hide_behind_source_selection(self):
        info = self.interrupted("source-foreign-output")
        with self.assertRaisesRegex(
            ValueError, "custody-changed|foreign-restart-output-member"
        ):
            with self.observe(info) as native, self.source(info, native) as source:
                foreign = info.case.namespace / "foreign"
                foreign.write_bytes(b"preserve foreign output")
                source.require_current()
        self.assertEqual(foreign.read_bytes(), b"preserve foreign output")
