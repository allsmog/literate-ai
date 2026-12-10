"""Public read-only recovery planning with real intent/source/output custody."""

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import ValidationError

from literate_ai.cli import render_tree as cli
from literate_ai.contracts import canonical_identity
from literate_ai.storage import FileSystemCAS
from tests.support import fixtures_html_tree_recovery_plan as _shared_fixtures
from tests.support.fixtures_test_cli_component_locks import _run


@unittest.skipUnless(os.name == "posix", "recovery planning requires native custody")
class HtmlTreeRecoveryPlanTests(_shared_fixtures.HtmlTreeRecoveryPlanFixtures):
    def test_public_plan_reopens_both_states_without_any_writes(self):
        for moved in (False, True):
            info = self.interrupted(
                "public-moved" if moved else "public-staged", moved=moved
            )
            before = self.snapshot(info.case.source.parent)
            with (
                patch.object(
                    cli,
                    "resolve_user_paths",
                    return_value=SimpleNamespace(state_root=info.case.state),
                ),
                patch.object(
                    FileSystemCAS,
                    "put_bytes",
                    side_effect=AssertionError("planning wrote CAS"),
                ),
                patch.object(
                    FileSystemCAS,
                    "put_file",
                    side_effect=AssertionError("planning retained payload"),
                ),
            ):
                status, result, error = _run(self.arguments(info))
            self.assertEqual(status, 0, (result, error))
            body = result["result"]
            self.validator().validate(body)
            plan = body["plan"]
            self.assertEqual(
                plan["generation_state"], "generation-visible" if moved else "staged"
            )
            self.assertEqual(body["plan_identity"], canonical_identity(plan).uri)
            self.assertEqual(
                plan["original_plan_identity"], info.case.acknowledgement.uri
            )
            self.assertEqual(plan["source_identity"], info.data["source_identity"])
            self.assertFalse(plan["writes_authorized"])
            self.assertTrue(plan["requires_acknowledgement"])
            forged = json.loads(json.dumps(body))
            forged["plan"]["writes_authorized"] = True
            with self.assertRaises(ValidationError):
                self.validator().validate(forged)
            self.assertEqual(self.snapshot(info.case.source.parent), before)
            self.assertFalse(info.case.index.exists())

    def test_changed_source_refuses_and_preserves_everything(self):
        info = self.interrupted("changed-source")
        (info.case.source / "payload.txt").write_bytes(b"preserve changed source")
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "recovery-source-stale"):
            self.plan(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_foreign_equal_byte_intent_substitution_refuses(self):
        info = self.interrupted("changed-intent")
        intent = info.journal.parent / "intent.json"
        foreign = info.case.source.parent / "foreign-intent"
        foreign.write_bytes(intent.read_bytes())
        foreign.chmod(0o600)
        inode = foreign.stat().st_ino
        os.replace(foreign, intent)
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "prepared-intent-mismatch"):
            self.plan(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        self.assertEqual(intent.stat().st_ino, inode)

    def test_partial_journal_and_missing_intent_refuse_without_cleanup(self):
        for missing in (False, True):
            info = self.interrupted("missing-intent" if missing else "partial-journal")
            if missing:
                (info.journal.parent / "intent.json").unlink()
            else:
                partial = info.journal / "0003.json"
                partial.write_bytes(b'{"phase":')
                partial.chmod(0o600)
            before = self.snapshot(info.case.source.parent)
            with self.assertRaises((ValueError, OSError)):
                self.plan(info)
            self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_existing_publication_is_not_adopted_as_a_recovery_writer(self):
        case = self.case("already-published")
        self.publish(case)
        info = self.recorded(case)
        before = self.snapshot(case.source.parent)
        with self.assertRaisesRegex(
            ValueError, "complete-staged-recovery-journal-required"
        ):
            self.plan(info)
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_public_recovery_plan_cannot_apply_or_accept_an_acknowledgement(self):
        info = self.interrupted("read-only-cli")
        before = self.snapshot(info.case.source.parent)
        for flags in (
            ["--apply"],
            ["--check"],
            ["--ack-plan", info.case.acknowledgement.uri],
        ):
            with patch.object(
                cli,
                "resolve_user_paths",
                return_value=SimpleNamespace(state_root=info.case.state),
            ):
                status, result, _error = _run([*self.arguments(info), *flags])
            self.assertNotEqual(status, 0, result)
        self.assertEqual(self.snapshot(info.case.source.parent), before)
