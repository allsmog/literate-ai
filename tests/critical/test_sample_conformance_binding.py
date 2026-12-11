"""Conformance report structure: failed or duplicated members never count.

The report envelope here has the exact field shape the conformance driver writes
(``project_standard_sample_execution_report`` nodes and native executions); a real
service-stack capture was attempted and is recorded in track-g as failing in this
environment, so these controls are shape-faithful, not a real driver run.
"""

from __future__ import annotations

import copy
import unittest

from literate_ai.application.sample_conformance_binding import (
    sample_test_subject_members,
)
from literate_ai.application.standard_tested_pin_binding import (
    StandardTestedPinBindingError,
)
from tests.support.sample_conformance_fixtures import report


class ConformanceReportStructureTests(unittest.TestCase):
    """Report-level refusals that need no authenticated root evidence."""

    def refuse(self, code, value):
        with self.assertRaises(StandardTestedPinBindingError) as caught:
            sample_test_subject_members(value)
        self.assertEqual(caught.exception.code, code)

    def test_valid_report_has_every_member_once(self):
        members = sample_test_subject_members(report())
        # 3 + 2 Standard nodes, 1 native, 1 + 2 durable-root nodes.
        self.assertEqual(len(members), 9)

    def test_failed_inner_executions_refuse(self):
        failed_standard = report()
        failed_standard["samples"][0]["executions"][0]["passed"] = False
        self.refuse("conformance.execution_failed", failed_standard)
        failed_native = report()
        failed_native["samples"][2]["executions"][0]["passed"] = False
        self.refuse("conformance.execution_failed", failed_native)
        failed_root = report()
        failed_root["samples"][3]["executions"][0]["frontend_root"]["passed"] = False
        self.refuse("conformance.report_invalid", failed_root)

    def test_duplicated_sample_refuses(self):
        duplicated = report()
        duplicated["samples"].append(copy.deepcopy(duplicated["samples"][2]))
        self.refuse("conformance.report_invalid", duplicated)


class HandoffBoundTests(unittest.TestCase):
    """Both handoff versions refuse oversized bytes before any JSON parsing."""

    def test_size_bound_applies_before_parsing(self):
        from unittest import mock

        from literate_ai.application import tested_pin_binding_handoff as owner

        candidate = mock.Mock()
        limit = owner.MAXIMUM_TESTED_PIN_BINDING_HANDOFF_BYTES
        for reader in (
            owner.TestedPinBindingHandoff.from_bytes,
            owner.SampleConformanceHandoff.from_bytes,
        ):
            with self.subTest(reader=reader.__qualname__):
                with mock.patch.object(owner.json, "loads") as parser:
                    with self.assertRaises(StandardTestedPinBindingError) as caught:
                        reader(b" " * (limit + 1), candidate)
                    parser.assert_not_called()
                self.assertEqual(caught.exception.code, "standard_handoff.invalid")
                with mock.patch.object(
                    owner.json, "loads", side_effect=ValueError("spy")
                ) as parser:
                    with self.assertRaises(StandardTestedPinBindingError):
                        reader(b" " * limit, candidate)
                    parser.assert_called_once()
                with mock.patch.object(owner.json, "loads") as parser:
                    with self.assertRaises(StandardTestedPinBindingError):
                        reader(b"", candidate)
                    parser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
