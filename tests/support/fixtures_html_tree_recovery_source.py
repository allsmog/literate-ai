"""Shared native tree HTML fixture helpers; no test cases live here."""

import os
import unittest

from literate_ai.adapters import html_tree_recovery_source as recovery
from tests.support import fixtures_html_tree_restart_observation as fixtures


@unittest.skipUnless(os.name == "posix", "recovery source custody requires POSIX")
class HtmlTreeRecoverySourceFixtures(unittest.TestCase):
    setUp = fixtures.HtmlTreeRestartObservationFixtures.setUp
    case = fixtures.HtmlTreeRestartObservationFixtures.case
    publish = fixtures.HtmlTreeRestartObservationFixtures.publish
    recorded = fixtures.HtmlTreeRestartObservationFixtures.recorded
    interrupted = fixtures.HtmlTreeRestartObservationFixtures.interrupted
    observe = fixtures.HtmlTreeRestartObservationFixtures.observe
    snapshot = fixtures.HtmlTreeRestartObservationFixtures.snapshot
    files = fixtures.HtmlTreeRestartObservationFixtures.files

    def source(self, info, native, **overrides):
        options = dict(
            recorded_output=native, require_authority_current=info.case.guard
        )
        request = overrides.pop("request", info.request)
        options.update(overrides)
        return recovery.observe_recovery_html_tree_source(
            info.case.source, request, **options
        )


__all__ = ["HtmlTreeRecoverySourceFixtures"]
