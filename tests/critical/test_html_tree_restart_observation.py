"""Actual original-file restart checks; no recovered writer or native SDK claim."""

import copy
import os
import pickle
import shutil
import unittest
from dataclasses import replace
from unittest.mock import patch

from literate_ai.adapters import html_tree_inputs as inputs
from literate_ai.adapters import html_tree_output_initialization as output
from literate_ai.adapters import html_tree_restart_observation as restart
from literate_ai.contracts import canonical_identity
from tests.support import fixtures_html_tree_restart_observation as _shared_fixtures


@unittest.skipUnless(os.name == "posix", "native restart observation requires POSIX")
class HtmlTreeRestartObservationTests(
    _shared_fixtures.HtmlTreeRestartObservationFixtures
):
    def test_staged_and_moved_generations_reopen_read_only_and_expire(self):
        for moved in (False, True):
            with self.subTest(moved=moved):
                info = self.interrupted("moved" if moved else "staged", moved=moved)
                before = self.snapshot(info.case.source.parent)
                with self.observe(info) as observed:
                    observed.require_current()
                    facts = observed.to_dict()
                    self.assertEqual(
                        facts["generation_state"],
                        "generation-visible" if moved else "staged",
                    )
                    self.assertTrue(facts["original_file_bindings_verified"])
                    self.assertTrue(facts["deterministic_generation_verified"])
                    self.assertFalse(facts["current_source_verified"])
                    self.assertFalse(facts["current_publication_verified"])
                    self.assertFalse(facts["grants_output_ownership"])
                    self.assertFalse(facts["grants_source_exclusion"])
                    self.assertEqual(
                        observed.tree.identity.uri, info.data["source_identity"]
                    )
                    self.assertEqual(
                        observed.staged.manifest.to_dict(),
                        info.data["generation_manifest"],
                    )
                self.assertEqual(self.snapshot(info.case.source.parent), before)
                for action in (
                    observed.require_current,
                    lambda: observed.tree,
                    observed.to_dict,
                ):
                    with self.assertRaisesRegex(ValueError, "observation-ended"):
                        action()

    def test_equal_byte_foreign_file_before_restart_observation_refuses(self):
        info = self.interrupted("foreign-file")
        _wrapper, _generation, page = self.files(info)
        foreign = info.case.source.parent / "foreign-page"
        foreign.write_bytes(page.read_bytes())
        foreign.chmod(0o600)
        inode, content = foreign.stat().st_ino, foreign.read_bytes()
        os.replace(foreign, page)
        with self.assertRaisesRegex(ValueError, "original-restart-file-differs"):
            with self.observe(info):
                self.fail("foreign original-file binding accepted")
        self.assertEqual((page.stat().st_ino, page.read_bytes()), (inode, content))
        self.assertFalse(info.case.index.exists())

    def test_edit_then_restore_bytes_cannot_restore_original_file_signature(self):
        info = self.interrupted("edited-file")
        _wrapper, _generation, page = self.files(info)
        original, metadata = page.read_bytes(), page.stat()
        page.write_bytes(b"changed")
        page.write_bytes(original)
        os.utime(page, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "original-restart-file-differs"):
            with self.observe(info):
                self.fail("restored bytes erased custody history")
        self.assertEqual(page.read_bytes(), original)

    def test_foreign_members_and_hardlinks_are_preserved_and_refused(self):
        for hardlink in (False, True):
            info = self.interrupted("hardlink" if hardlink else "foreign-member")
            _wrapper, generation, page = self.files(info)
            foreign = (
                info.case.source.parent / "foreign-link"
                if hardlink
                else generation / "metadata/foreign"
            )
            if hardlink:
                os.link(page, foreign)
            else:
                foreign.write_bytes(b"preserve")
            before = foreign.read_bytes()
            with self.assertRaisesRegex(
                ValueError,
                "original-restart-file-differs|foreign-restart-output-member",
            ):
                with self.observe(info):
                    self.fail("foreign output admitted")
            self.assertEqual(foreign.read_bytes(), before)

    def test_held_observation_revokes_on_foreign_leaf_replacement(self):
        info = self.interrupted("live-replacement")
        _wrapper, _generation, page = self.files(info)
        with self.assertRaisesRegex(ValueError, "custody-changed|file-differs"):
            with self.observe(info) as observed:
                foreign = info.case.source.parent / "replacement"
                foreign.write_bytes(page.read_bytes())
                foreign.chmod(0o600)
                inode = foreign.stat().st_ino
                os.replace(foreign, page)
                observed.require_current()
        self.assertEqual(page.stat().st_ino, inode)

    def test_foreign_directory_and_control_replacement_refuse(self):
        for directory in (False, True):
            info = self.interrupted("directory" if directory else "control")
            wrapper, generation, _page = self.files(info)
            if directory:
                replacement = info.case.source.parent / "replacement-dir"
                shutil.copytree(generation, replacement)
                generation.rename(wrapper / "retained-original-payload")
                replacement.rename(generation)
                expected = "original-restart-directory-differs"
            else:
                replacement = info.case.source.parent / "replacement-control"
                replacement.write_bytes((wrapper / "owner.json").read_bytes())
                replacement.chmod(0o600)
                os.replace(replacement, wrapper / "owner.json")
                expected = "original-restart-control-differs"
            with self.assertRaisesRegex(ValueError, expected):
                with self.observe(info):
                    self.fail("foreign original node accepted")
            self.assertFalse(info.case.index.exists())

    def test_foreign_project_root_cannot_reuse_copied_checkpoint_controls(self):
        info = self.interrupted("project-replacement")
        replacement = info.case.source.parent / "replacement-project"
        shutil.copytree(info.case.source, replacement)
        retained = info.case.source.parent / "retained-original-project"
        info.case.source.rename(retained)
        replacement.rename(info.case.source)
        before = self.snapshot(info.case.source)
        with self.assertRaisesRegex(ValueError, "original-restart-directory-differs"):
            with self.observe(info):
                self.fail("copied control files reissued original project custody")
        self.assertEqual(self.snapshot(info.case.source), before)
        self.assertTrue(retained.is_dir())

    def test_existing_index_is_preserved_without_recovered_write_rights(self):
        case = self.case("index-present")
        self.publish(case)
        info = self.recorded(case)
        before = output._signature(case.index.stat()), case.index.read_bytes()
        with self.assertRaisesRegex(ValueError, "index-present"):
            with self.observe(info):
                self.fail("publication observation must remain separate")
        self.assertEqual(
            (output._signature(case.index.stat()), case.index.read_bytes()), before
        )

    def test_checkpoint_identity_and_memory_refuse_before_physical_reads(self):
        info = self.interrupted("identity-memory")
        with self.assertRaisesRegex(ValueError, "checkpoint-identity-differs"):
            with self.observe(
                info,
                expected_checkpoint_identity=canonical_identity("wrong checkpoint"),
            ):
                self.fail("wrong checkpoint admitted")
        small = replace(
            info.request,
            limits=replace(info.request.limits, max_metadata_memory_bytes=262144),
        )
        with patch.object(
            restart,
            "_checkpoint",
            side_effect=AssertionError("decode before memory admission"),
        ):
            with self.assertRaisesRegex(ValueError, "memory-policy-exceeded"):
                with self.observe(info, request=small):
                    self.fail("unreserved observation admitted")
        with patch.object(
            restart,
            "_decode",
            side_effect=AssertionError("custody read before history storage admission"),
        ):
            with self.assertRaisesRegex(ValueError, "storage-policy-exceeded"):
                with self.observe(
                    info,
                    _reserved_external_storage_bytes=(
                        info.request.limits.max_retained_generation_bytes + 1
                    ),
                ):
                    self.fail("unreserved history storage admitted")

    def test_observation_cannot_be_copied_or_used_as_source_or_output_owner(self):
        info = self.interrupted("not-an-owner")
        with self.observe(info) as observed:
            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(TypeError):
                    operation(observed)
            self.assertFalse(hasattr(observed, "publish_generation"))
            self.assertFalse(hasattr(observed, "stage_generation"))
            with self.assertRaisesRegex(TypeError, "original-output-owner-required"):
                with inputs.observe_owned_html_tree_inputs(
                    info.case.source, info.request, info.store, output_owner=observed
                ):
                    self.fail("restart records hid source without a source owner")
