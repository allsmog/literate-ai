"""Shared native tree HTML fixture helpers; no test cases live here."""

import os
import traceback
import unittest
from unittest.mock import patch

from literate_ai.adapters import html_tree_recovery_apply as apply
from literate_ai.adapters import html_tree_recovery_status as status
from literate_ai.contracts.identity import canonical_identity
from tests.support import fixtures_html_tree_recovery_apply as fixtures


@unittest.skipUnless(os.name == "posix", "cold recovery requires native POSIX custody")
class HtmlTreeRecoveryStatusFixtures(unittest.TestCase):
    setUp = fixtures.HtmlTreeRecoveryApplyFixtures.setUp
    case = fixtures.HtmlTreeRecoveryApplyFixtures.case
    publish = fixtures.HtmlTreeRecoveryApplyFixtures.publish
    recorded = fixtures.HtmlTreeRecoveryApplyFixtures.recorded
    interrupted = fixtures.HtmlTreeRecoveryApplyFixtures.interrupted
    snapshot = fixtures.HtmlTreeRecoveryApplyFixtures.snapshot
    files = fixtures.HtmlTreeRecoveryApplyFixtures.files
    plan = fixtures.HtmlTreeRecoveryApplyFixtures.plan
    recover = fixtures.HtmlTreeRecoveryApplyFixtures.recover

    def crashed(self, name, phase):
        info = self.interrupted(name)
        acknowledgement = canonical_identity(self.plan(info))
        process = os.fork()
        if process == 0:
            try:
                actual_link, actual_publish = os.link, apply.publish_html

                def link(source, target, **options):
                    if target == info.case.index and phase == "pending":
                        os._exit(73)
                    result = actual_link(source, target, **options)
                    if target == info.case.index and phase == "linked":
                        os._exit(73)
                    return result

                def publish(*args, **options):
                    result = actual_publish(*args, **options)
                    if phase == "committed-unrecorded":
                        os._exit(73)
                    return result

                with (
                    patch.object(os, "link", link),
                    patch.object(apply, "publish_html", publish),
                ):
                    self.recover(info, acknowledgement=acknowledgement)
                os._exit(0)
            except BaseException:
                traceback.print_exc()
                os._exit(75)
        _, result = os.waitpid(process, 0)
        self.assertEqual(
            os.waitstatus_to_exitcode(result), 0 if phase == "committed" else 73
        )
        attempts = list((info.journal.parent / "recoveries").iterdir())
        self.assertEqual(len(attempts), 1)
        info.attempt = attempts[0].name
        return info

    def observe(self, info):
        return status.observe_html_tree_recovery_status(
            info.case.source,
            info.case.declaration,
            attempt=info.attempt,
            state_root=info.case.state,
            require_declaration_current=info.case.guard,
        )

    def assert_observed(self, phase):
        info = self.crashed("cold-" + phase, phase)
        before = self.snapshot(info.case.source.parent)
        result = self.observe(info)
        self.assertEqual(result["index_state"], phase)
        self.assertTrue(result["current_source_verified"])
        self.assertTrue(result["original_generation_files_verified"])
        self.assertTrue(result["original_index_inode_verified"])
        self.assertEqual(result["completed_record_verified"], phase == "committed")
        self.assertFalse(result["writes_authorized"])
        self.assertFalse(result["grants_output_ownership"])
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        self.assertEqual(info.case.index.exists(), phase != "pending")
        return info


__all__ = ["HtmlTreeRecoveryStatusFixtures"]
