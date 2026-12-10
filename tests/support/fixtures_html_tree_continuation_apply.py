"""Shared native tree HTML fixture helpers; no test cases live here."""

import hashlib
import json
import os
import unittest

from literate_ai.adapters import html_tree_continuation_apply as apply
from literate_ai.contracts.identity import canonical_identity
from tests.support import fixtures_html_tree_continuation_plan as fixtures


@unittest.skipUnless(os.name == "posix", "continuation requires native POSIX custody")
class HtmlTreeContinuationApplyFixtures(unittest.TestCase):
    setUp = fixtures.HtmlTreeContinuationPlanFixtures.setUp
    case = fixtures.HtmlTreeContinuationPlanFixtures.case
    publish = fixtures.HtmlTreeContinuationPlanFixtures.publish
    recorded = fixtures.HtmlTreeContinuationPlanFixtures.recorded
    interrupted = fixtures.HtmlTreeContinuationPlanFixtures.interrupted
    snapshot = fixtures.HtmlTreeContinuationPlanFixtures.snapshot
    files = fixtures.HtmlTreeContinuationPlanFixtures.files
    plan = fixtures.HtmlTreeContinuationPlanFixtures.plan
    recover = fixtures.HtmlTreeContinuationPlanFixtures.recover
    crashed = fixtures.HtmlTreeContinuationPlanFixtures.crashed
    continuation = fixtures.HtmlTreeContinuationPlanFixtures.continuation

    def continue_recovery(self, info, acknowledgement=None):
        acknowledgement = (
            canonical_identity(self.continuation(info))
            if acknowledgement is None
            else acknowledgement
        )
        return apply.apply_html_tree_continuation(
            info.case.source,
            info.case.declaration,
            attempt=info.attempt,
            acknowledged_plan_identity=acknowledgement,
            state_root=info.case.state,
            require_declaration_current=info.case.guard,
        )

    def assert_success(self, state):
        info = self.crashed("continue-" + state, state)
        original = {
            p: (
                p.stat().st_ino,
                p.stat().st_mtime_ns,
                p.stat().st_ctime_ns,
                p.read_bytes(),
            )
            for p in [
                info.journal.parent / "intent.json",
                *info.journal.iterdir(),
                *(
                    info.journal.parent / "recoveries" / info.attempt / "journal"
                ).iterdir(),
            ]
        }
        initial = json.loads(
            (
                info.journal.parent
                / "recoveries"
                / info.attempt
                / "journal"
                / "0002.json"
            ).read_bytes()
        )["data"]["index"]
        acknowledgement = canonical_identity(self.continuation(info))
        result = self.continue_recovery(info, acknowledgement)
        self.assertTrue(result["published"])
        self.assertTrue(result["current_state_verified"])
        self.assertEqual(result["plan_identity"], acknowledgement.uri)
        self.assertEqual(result["previous_recovery_attempt"], info.attempt)
        self.assertNotEqual(result["recovery_attempt"], info.attempt)
        self.assertEqual(info.case.index.stat().st_ino, initial["node"][1])
        self.assertEqual(info.case.index.stat().st_nlink, 1)
        self.assertEqual(
            result["index_identity"],
            "sha256:" + hashlib.sha256(info.case.index.read_bytes()).hexdigest(),
        )
        self.assertFalse(
            list((info.case.source / info.request.namespace_path).glob(".litai-html-*"))
        )
        new = info.journal.parent / "recoveries" / result["recovery_attempt"]
        self.assertEqual(
            canonical_identity(json.loads((new / "intent.json").read_bytes())),
            acknowledgement,
        )
        rows = sorted((new / "journal").glob("*.json"))
        self.assertEqual(len(rows), 4)
        self.assertEqual(json.loads(rows[-1].read_bytes())["data"], result)
        for p, before in original.items():
            self.assertEqual(
                (
                    p.stat().st_ino,
                    p.stat().st_mtime_ns,
                    p.stat().st_ctime_ns,
                    p.read_bytes(),
                ),
                before,
            )
        return info, result


__all__ = ["HtmlTreeContinuationApplyFixtures"]
