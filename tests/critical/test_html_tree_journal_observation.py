"""Real-file historical diagnostics, never recovered output authority."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters.html_tree_journal import initial_html_tree_journal
from literate_ai.adapters.html_tree_journal_observation import (
    JOURNAL_OBSERVATION_MEMORY_RESERVATION,
    observe_html_tree_journal,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes


@unittest.skipUnless(os.name == "posix", "journal observation requires POSIX")
class HtmlTreeJournalObservationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.root.chmod(0o700)
        self.path = self.root / "journal"
        self.intent = {"test": "independently selected intent"}

    def create(self, *, complete=False):
        with initial_html_tree_journal(
            self.path, prepared_data=self.intent, require_current=lambda: None
        ) as (append, _guard):
            if complete:
                for phase in ("output-reserved", "generation-staged", "published"):
                    append(phase, {"descriptive": True})

    def observe(self, *, expected=None, memory=JOURNAL_OBSERVATION_MEMORY_RESERVATION):
        return observe_html_tree_journal(
            self.path,
            expected_prepared_identity=expected or canonical_identity(self.intent),
            max_memory_bytes=memory,
        )

    def test_complete_chain_is_read_only_and_cannot_claim_current_publication(self):
        self.create(complete=True)
        before = {p.name: (p.stat(), p.read_bytes()) for p in self.path.iterdir()}
        with self.observe() as (observed, current):
            current()
            self.assertEqual(observed.recorded_phase, "published")
            self.assertEqual(observed.complete_records, 4)
            self.assertIsNone(observed.incomplete_or_corrupt_record)
            self.assertFalse(observed.to_dict()["grants_output_ownership"])
            self.assertFalse(observed.to_dict()["current_publication_verified"])
            self.assertFalse(hasattr(observed, "append"))
            self.assertEqual(
                observed.record_identities,
                tuple(
                    "sha256:" + hashlib.sha256(before[name][1]).hexdigest()
                    for name in sorted(before)
                ),
            )
        for name, (metadata, content) in before.items():
            after = (self.path / name).stat()
            self.assertEqual(
                (after.st_ino, after.st_mtime_ns, after.st_ctime_ns),
                (metadata.st_ino, metadata.st_mtime_ns, metadata.st_ctime_ns),
            )
            self.assertEqual((self.path / name).read_bytes(), content)
        with self.assertRaisesRegex(ValueError, "observation-ended"):
            current()

    def test_empty_or_partial_last_record_is_only_an_incomplete_observation(self):
        self.create()
        partial = self.path / "0001.json"
        partial.write_bytes(b"")
        partial.chmod(0o600)
        for content in (b"", b'{"schema":'):
            partial.write_bytes(content)
            with self.observe() as (observed, current):
                current()
                self.assertEqual(observed.recorded_phase, "prepared")
                self.assertEqual(observed.complete_records, 1)
                self.assertEqual(observed.incomplete_or_corrupt_record, "0001.json")
                self.assertFalse(observed.to_dict()["current_publication_verified"])
            self.assertEqual(partial.read_bytes(), content)

    def test_actual_crash_can_be_observed_but_cannot_reopen_original_writer(self):
        script = """
import os,sys,json
from pathlib import Path
from literate_ai.adapters.html_tree_journal import initial_html_tree_journal
with initial_html_tree_journal(
    Path(sys.argv[1]),
    prepared_data=json.loads(sys.argv[2]),
    require_current=lambda: None,
):
    os._exit(17)
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.path), json.dumps(self.intent)],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 17, result.stderr)
        with self.observe() as (observed, _guard):
            self.assertEqual(observed.recorded_phase, "prepared")
            self.assertFalse(observed.to_dict()["grants_output_ownership"])
        with self.assertRaises(FileExistsError):
            self.create()

    def test_foreign_equal_byte_record_replacement_revokes_observation(self):
        self.create()
        original = self.path / "0000.json"
        with self.assertRaisesRegex(ValueError, "journal-record-changed"):
            with self.observe() as (_observed, current):
                foreign = self.root / "foreign"
                foreign.write_bytes(original.read_bytes())
                foreign.chmod(0o600)
                inode = foreign.stat().st_ino
                os.replace(foreign, original)
                current()
        self.assertEqual(original.stat().st_ino, inode)

    def test_wrong_expected_intent_and_foreign_members_refuse_without_writes(self):
        self.create()
        with self.assertRaisesRegex(ValueError, "prepared-intent-mismatch"):
            with self.observe(expected=canonical_identity({"wrong": True})):
                self.fail("wrong intent must refuse")
        foreign = self.path / "foreign"
        foreign.write_bytes(b"preserve")
        with self.assertRaisesRegex(ValueError, "membership-invalid"):
            with self.observe():
                self.fail("foreign membership must refuse")
        self.assertEqual(foreign.read_bytes(), b"preserve")

    def test_oversized_record_refuses_before_json_decode(self):
        self.create()
        record = self.path / "0000.json"
        record.write_bytes(b"x" * 4097)
        with patch(
            "literate_ai.adapters.html_tree_journal_observation.json.loads",
            side_effect=AssertionError("decode before byte admission"),
        ):
            with self.assertRaisesRegex(ValueError, "record-unsafe"):
                with self.observe():
                    self.fail("oversized record must refuse")
        self.assertEqual(record.stat().st_size, 4097)

    def test_duplicate_fields_and_corrupt_chain_never_become_partial_completion(self):
        self.create(complete=True)
        record = self.path / "0003.json"
        original = record.read_bytes()
        record.write_bytes(original[:-1] + b',"phase":"published"}')
        with self.assertRaisesRegex(ValueError, "duplicate-field"):
            with self.observe():
                self.fail("duplicate fields must refuse")
        value = json.loads(original)
        value["previous"] = canonical_identity({"foreign": True}).uri
        record.write_bytes(canonical_json_bytes(value))
        with self.assertRaisesRegex(ValueError, "record-invalid"):
            with self.observe():
                self.fail("foreign chain must refuse")

    def test_hardlinks_and_unbudgeted_decode_refuse(self):
        self.create()
        os.link(self.path / "0000.json", self.root / "foreign-link")
        with self.assertRaisesRegex(ValueError, "record-unsafe"):
            with self.observe():
                self.fail("shared record inode must refuse")
        with self.assertRaisesRegex(ValueError, "memory-policy-exceeded"):
            with self.observe(memory=JOURNAL_OBSERVATION_MEMORY_RESERVATION - 1):
                self.fail("unbudgeted decode must refuse")
