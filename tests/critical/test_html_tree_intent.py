"""Private durable intent evidence never becomes a publication capability."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import html_tree_intent as intent
from literate_ai.adapters.html_tree_output_initialization import _signature
from literate_ai.contracts import canonical_identity, canonical_json_bytes


@unittest.skipUnless(os.name == "posix", "original intent custody requires POSIX")
class HtmlTreeIntentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.parent = self.root / "private"
        self.parent.mkdir(mode=0o700)
        self.path = self.parent / "intent.json"
        self.value = {"test": "original read-only intent"}
        self.content = canonical_json_bytes(self.value)
        self.identity = canonical_identity(self.value)

    def retain(self, content=None):
        return intent.retain_initial_html_tree_intent(
            self.path,
            self.content if content is None else content,
            expected_identity=self.identity,
            require_current=lambda: None,
        )

    def test_original_intent_is_durable_exclusive_and_context_bound(self):
        with self.retain() as (observed, current):
            current()
            self.assertEqual(observed.content, self.content)
            self.assertEqual(observed.identity, self.identity)
            self.assertEqual(observed.signature, _signature(self.path.stat()))
            self.assertEqual(self.path.stat().st_mode & 0o7777, 0o600)
            self.assertFalse(hasattr(observed, "publish_generation"))
        with self.assertRaisesRegex(ValueError, "intent-context-ended"):
            current()
        with self.assertRaises(FileExistsError):
            with self.retain():
                self.fail("existing original intent was adopted")
        self.assertEqual(self.path.read_bytes(), self.content)

    def test_reopening_is_read_only_and_requires_expected_identity_when_supplied(self):
        with self.retain():
            pass
        before = _signature(self.path.stat()), self.path.read_bytes()
        with intent.observe_initial_html_tree_intent(
            self.path, require_current=lambda: None, expected_identity=self.identity
        ) as (observed, current):
            current()
            self.assertEqual(observed.identity, self.identity)
        self.assertEqual((_signature(self.path.stat()), self.path.read_bytes()), before)
        with self.assertRaisesRegex(ValueError, "identity-differs"):
            with intent.observe_initial_html_tree_intent(
                self.path,
                require_current=lambda: None,
                expected_identity=canonical_identity("foreign"),
            ):
                self.fail("foreign expected identity accepted")

    def test_equal_byte_replacement_revokes_original_context_and_preserves_foreign(
        self,
    ):
        with self.assertRaisesRegex(ValueError, "intent-file-changed"):
            with self.retain() as (_observed, current):
                foreign = self.root / "foreign"
                foreign.write_bytes(self.content)
                foreign.chmod(0o600)
                inode = foreign.stat().st_ino
                os.replace(foreign, self.path)
                current()
        self.assertEqual(
            (self.path.stat().st_ino, self.path.read_bytes()), (inode, self.content)
        )

    def test_partial_write_is_retained_and_not_adopted_on_retry(self):
        actual = os.write
        calls = []

        def interrupted(fd, content):
            calls.append(True)
            if len(calls) == 1:
                return actual(fd, content[:8])
            raise OSError("test-owned intent interruption")

        with (
            patch.object(intent.os, "write", interrupted),
            self.assertRaisesRegex(OSError, "intent interruption"),
        ):
            with self.retain():
                self.fail("partial intent reported success")
        self.assertEqual(self.path.read_bytes(), self.content[:8])
        with self.assertRaises(FileExistsError):
            with self.retain():
                self.fail("partial intent was overwritten")
        self.assertEqual(self.path.read_bytes(), self.content[:8])

    def test_invalid_or_oversized_create_refuses_before_creating_any_file(self):
        for content in (None, b"", b"x" * (intent.MAX_HTML_TREE_INTENT_BYTES + 1)):
            with self.assertRaisesRegex(ValueError, "bounded-original-intent-required"):
                with intent.retain_initial_html_tree_intent(
                    self.path,
                    content,
                    expected_identity=self.identity,
                    require_current=lambda: None,
                ):
                    self.fail("unbounded/absent create became observation")
            self.assertFalse(self.path.exists())

    def test_oversized_or_shared_existing_file_refuses(self):
        self.path.write_bytes(b"x" * (intent.MAX_HTML_TREE_INTENT_BYTES + 1))
        self.path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "control-file-unsafe"):
            with intent.observe_initial_html_tree_intent(
                self.path, require_current=lambda: None
            ):
                self.fail("oversized intent admitted")
        self.path.write_bytes(self.content)
        os.link(self.path, self.root / "foreign-link")
        with self.assertRaisesRegex(ValueError, "control-file-unsafe"):
            with intent.observe_initial_html_tree_intent(
                self.path, require_current=lambda: None
            ):
                self.fail("shared intent admitted")
        self.assertEqual(self.path.read_bytes(), self.content)

    def test_foreign_private_parent_replacement_revokes_without_cleanup(self):
        with self.assertRaisesRegex(ValueError, "intent-parent-changed"):
            with self.retain() as (_observed, current):
                foreign = self.root / "foreign-parent"
                foreign.mkdir(mode=0o700)
                (foreign / "intent.json").write_bytes(self.content)
                (foreign / "intent.json").chmod(0o600)
                self.parent.rename(self.root / "retained-original-parent")
                foreign.rename(self.parent)
                current()
        self.assertEqual(self.path.read_bytes(), self.content)
        self.assertTrue((self.root / "retained-original-parent/intent.json").is_file())
