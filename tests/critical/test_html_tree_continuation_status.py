"""New continuation evidence is read back with actual current native/source custody."""

import hashlib
import json
import os
import traceback
import unittest
from unittest.mock import patch

from literate_ai.adapters import html_tree_continuation_status as continuation
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.support import fixtures_html_tree_continuation_status as _shared_fixtures


@unittest.skipUnless(os.name == "posix", "continuation status requires native custody")
class HtmlTreeContinuationStatusTests(
    _shared_fixtures.HtmlTreeContinuationStatusFixtures
):
    def test_completed_new_continuation_reopens_without_writes(self):
        info, result = self.assert_success("committed-unrecorded")
        before = self.snapshot(info.case.source.parent)
        observed = self.observe(info, result["recovery_attempt"])
        self.assertEqual(observed["index_state"], "committed")
        self.assertTrue(observed["completed_record_verified"])
        self.assertTrue(observed["current_source_verified"])
        self.assertTrue(observed["original_index_inode_verified"])
        self.assertFalse(observed["writes_authorized"])
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        with (
            patch.object(
                continuation,
                "CONTINUATION_STATUS_MEMORY_RESERVATION",
                info.request.limits.max_metadata_memory_bytes,
            ),
            patch.object(
                continuation,
                "observe_initial_html_tree_intent",
                side_effect=AssertionError("unreserved continuation intent read"),
            ),
            self.assertRaisesRegex(
                ValueError, "continuation-status-memory-policy-exceeded"
            ),
        ):
            self.observe(info, result["recovery_attempt"])
        self.assertEqual(self.snapshot(info.case.source.parent), before)

        journal = (
            info.journal.parent / "recoveries" / result["recovery_attempt"] / "journal"
        )
        previous = None
        for path in sorted(journal.glob("*.json")):
            row = json.loads(path.read_bytes())
            if row["sequence"] == 1:
                row["data"]["index_observation"]["link_count"] = True
            row["previous"] = previous
            content = canonical_json_bytes(row)
            path.write_bytes(content)
            previous = "sha256:" + hashlib.sha256(content).hexdigest()
        corrupted = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "continuation-reservation-differs"):
            self.observe(info, result["recovery_attempt"])
        self.assertEqual(self.snapshot(info.case.source.parent), corrupted)

    def test_pending_continuation_history_joins_final_signature_after_link_cleanup(
        self,
    ):
        info, result = self.assert_success("pending")
        observed = self.observe(info, result["recovery_attempt"])
        self.assertEqual(observed["index_state"], "committed")
        self.assertTrue(observed["completed_record_verified"])
        index = info.case.index
        node = index.stat()
        content = index.read_bytes()
        index.write_bytes(b"x" * len(content))
        index.write_bytes(content)
        os.utime(index, ns=(node.st_atime_ns, node.st_mtime_ns))
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(
            ValueError, "continuation-completed-result-differs"
        ):
            self.observe(info, result["recovery_attempt"])
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_equal_byte_new_intent_substitution_refuses_without_cleanup(self):
        info, result = self.assert_success("linked")
        selected = info.journal.parent / "recoveries" / result["recovery_attempt"]
        intent = selected / "intent.json"
        replacement = info.case.source.parent / "foreign-continuation-intent"
        replacement.write_bytes(intent.read_bytes())
        replacement.chmod(0o600)
        inode = replacement.stat().st_ino
        os.replace(replacement, intent)
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "prepared-intent-mismatch"):
            self.observe(info, result["recovery_attempt"])
        self.assertEqual(intent.stat().st_ino, inode)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_completed_continuation_reopens_after_its_publisher_process_exits(self):
        info = self.crashed("continue-new-process", "pending")
        acknowledgement = canonical_identity(self.continuation(info))
        result_path = info.case.source.parent / "continuation-result.json"
        process = os.fork()
        if process == 0:
            try:
                result = self.continue_recovery(info, acknowledgement)
                with result_path.open("x") as stream:
                    json.dump(result, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os._exit(0)
            except BaseException:
                traceback.print_exc()
                os._exit(75)
        _, code = os.waitpid(process, 0)
        self.assertEqual(os.waitstatus_to_exitcode(code), 0)
        result = json.loads(result_path.read_bytes())
        self.assertTrue(result["published"])
        before = self.snapshot(info.case.source.parent)
        observed = self.observe(info, result["recovery_attempt"])
        self.assertEqual(observed["index_state"], "committed")
        self.assertTrue(observed["current_source_verified"])
        self.assertTrue(observed["completed_record_verified"])
        self.assertEqual(self.snapshot(info.case.source.parent), before)
