"""Shared native tree HTML fixture helpers; no test cases live here."""

import os
import unittest

from literate_ai.adapters import html_tree_recovery_status as status
from tests.support import fixtures_html_tree_continuation_apply as fixtures


@unittest.skipUnless(os.name == "posix", "continuation status requires native custody")
class HtmlTreeContinuationStatusFixtures(unittest.TestCase):
    setUp = fixtures.HtmlTreeContinuationApplyFixtures.setUp
    case = fixtures.HtmlTreeContinuationApplyFixtures.case
    publish = fixtures.HtmlTreeContinuationApplyFixtures.publish
    recorded = fixtures.HtmlTreeContinuationApplyFixtures.recorded
    interrupted = fixtures.HtmlTreeContinuationApplyFixtures.interrupted
    snapshot = fixtures.HtmlTreeContinuationApplyFixtures.snapshot
    files = fixtures.HtmlTreeContinuationApplyFixtures.files
    plan = fixtures.HtmlTreeContinuationApplyFixtures.plan
    recover = fixtures.HtmlTreeContinuationApplyFixtures.recover
    crashed = fixtures.HtmlTreeContinuationApplyFixtures.crashed
    continuation = fixtures.HtmlTreeContinuationApplyFixtures.continuation
    continue_recovery = fixtures.HtmlTreeContinuationApplyFixtures.continue_recovery
    assert_success = fixtures.HtmlTreeContinuationApplyFixtures.assert_success

    def observe(self, info, attempt):
        return status.observe_html_tree_recovery_status(
            info.case.source,
            info.case.declaration,
            attempt=attempt,
            state_root=info.case.state,
            require_declaration_current=info.case.guard,
        )


__all__ = ["HtmlTreeContinuationStatusFixtures"]
