"""Prospective evidence limits refuse before moving original source."""

import os
import unittest
from unittest.mock import patch

from literate_ai.adapters import retained_layout_source_capacity as capacities
from literate_ai.adapters import retained_layout_source_recovery_execution as recoveries
from literate_ai.adapters.retained_layout_source_recovery_direction_plan import (
    plan_source_recovery_direction,
)
from literate_ai.adapters.retained_layout_source_recovery_plan import (
    plan_initial_source_recovery,
)
from literate_ai.adapters.retained_layout_source_recovery_resume_plan import (
    plan_source_recovery_resume,
)
from tests.critical import (
    test_retained_layout_source_recovery_execution as recovery_fixtures,
)
from tests.critical import test_retained_layout_source_reservation as fixtures


@unittest.skipIf(os.name == "nt", "Source capacity journeys require POSIX")
class SourceRecoveryCapacityTests(unittest.TestCase):
    def fixture(self, implementation="new/retained"):
        case = fixtures.SourcePlacementReservationTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        (case.root / "évidence-雪").write_bytes(b"unicode path\0")
        intent, plan = case.fixture(implementation)
        return case, intent, plan

    def test_placement_refuses_recovery_overhead_before_any_original_effect(self):
        case, intent, plan = self.fixture()
        with case.acquire(intent, plan) as owner:
            before = case.project_snapshot()
            limit = (
                max(len(plan.canonical_bytes), len(owner.stored.canonical_bytes)) + 1024
            )
            self.assertLess(
                limit,
                capacities.require_source_recovery_capacity(owner.stored)[
                    "journal_bytes"
                ],
            )
            with (
                patch.object(capacities, "_RECORD_BYTES", limit),
                patch(
                    "literate_ai.adapters.exclusive_source_entry.move_source_entry_exclusive"
                ) as move,
            ):
                with self.assertRaisesRegex(ValueError, "prospective metadata"):
                    owner.place_all()
                move.assert_not_called()
            self.assertEqual(case.project_snapshot(), before)
            self.assertFalse(owner._state.started)

    def test_published_forest_namespace_overhead_refuses_before_original_effects(self):
        case, intent, plan = self.fixture()
        with case.acquire(intent, plan) as owner:
            before = case.project_snapshot()
            initial_nodes = len(owner.observe().to_dict()["nodes"])
            forest_nodes = len(owner.stored.to_dict()["forest"]["directories"])
            self.assertGreater(forest_nodes, 1)
            with (
                patch.object(
                    capacities, "_MAXIMUM_NODES", initial_nodes + forest_nodes - 1
                ),
                patch(
                    "literate_ai.adapters.exclusive_source_entry.move_source_entry_exclusive"
                ) as move,
            ):
                with self.assertRaisesRegex(ValueError, "prospective namespace"):
                    owner.place_all()
                move.assert_not_called()
            self.assertEqual(case.project_snapshot(), before)

    def test_initial_recovery_refuses_before_first_effect_with_journal_preserved(self):
        helper = recovery_fixtures.SourceRecoveryExecutionTests()
        self.addCleanup(helper.doCleanups)
        case, _, plan = helper.fixture("finish")
        with helper.acquire(case, plan) as owner:
            before, raw = case.project_snapshot(), owner.journal.path.read_bytes()
            limit = (
                max(len(raw), len(owner.custody.reservation.plan.canonical_bytes))
                + 1024
            )
            with (
                patch.object(capacities, "_RECORD_BYTES", limit),
                patch.object(recoveries, "move_source_entry_exclusive") as move,
            ):
                with self.assertRaisesRegex(ValueError, "prospective metadata"):
                    owner.execute_all()
                move.assert_not_called()
            self.assertEqual(case.project_snapshot(), before)
            self.assertEqual(owner.journal.path.read_bytes(), raw)
            self.assertFalse(owner._state.started)

    def test_all_layouts_actual_rollback_records_fit_prospective_envelopes(self):
        for layout in (".", "retained", "new/retained"):
            with self.subTest(layout=layout):
                case, intent, plan = self.fixture(layout)
                with case.acquire(intent, plan) as owner:
                    bounds = capacities.require_source_recovery_capacity(owner.stored)
                    self.assertLessEqual(
                        len(owner.observe().canonical_bytes),
                        bounds["observation_bytes"],
                    )
                    owner.place_all()
                    self.assertLessEqual(
                        len(owner.observe().canonical_bytes),
                        bounds["observation_bytes"],
                    )
                    reservation = owner.stored
                recovery = plan_initial_source_recovery(
                    case.root, reservation, direction="rollback"
                )
                self.assertLessEqual(
                    len(recovery.canonical_bytes), bounds["direction_plan_bytes"]
                )
                with recoveries.acquire_initial_source_recovery_execution(
                    case.root,
                    plan=recovery,
                    expected_plan_identity=recovery.identity,
                    acknowledge=True,
                ) as owner:
                    self.assertLessEqual(
                        len(owner.journal.canonical_bytes), bounds["journal_bytes"]
                    )
                    resume = plan_source_recovery_resume(case.root, owner.journal)
                    renewal = plan_source_recovery_direction(
                        case.root, owner.journal, direction="finish"
                    )
                    self.assertLessEqual(
                        len(renewal.canonical_bytes),
                        bounds["direction_renewal_plan_bytes"],
                    )
                    self.assertLessEqual(
                        len(resume.canonical_bytes), bounds["resume_plan_bytes"]
                    )
                    result = owner.execute_all()
                    self.assertLessEqual(
                        len(result.canonical_bytes), bounds["observation_bytes"]
                    )
                    resume = plan_source_recovery_resume(case.root, owner.journal)
                    self.assertLessEqual(
                        len(resume.canonical_bytes), bounds["resume_plan_bytes"]
                    )
                    self.assertFalse(result.to_dict()["qualified"])
                self.assertEqual(
                    (case.root / "évidence-雪").read_bytes(), b"unicode path\0"
                )

    def test_resume_cannot_bypass_capacity_at_a_fresh_owner(self):
        helper = recovery_fixtures.SourceRecoveryExecutionTests()
        self.addCleanup(helper.doCleanups)
        case, _, plan = helper.fixture("finish")
        with helper.acquire(case, plan) as owner:
            journal = owner.journal
        resume = plan_source_recovery_resume(case.root, journal)
        with recoveries.acquire_source_recovery_resume_execution(
            case.root,
            plan=resume,
            expected_plan_identity=resume.identity,
            acknowledge=True,
        ) as owner:
            before = case.project_snapshot()
            with (
                patch.object(
                    capacities, "_RECORD_BYTES", len(journal.canonical_bytes) + 1024
                ),
                patch.object(recoveries, "move_source_entry_exclusive") as move,
            ):
                with self.assertRaisesRegex(ValueError, "prospective metadata"):
                    owner.execute_all()
                move.assert_not_called()
            self.assertEqual(case.project_snapshot(), before)
            self.assertEqual(journal.path.read_bytes(), journal.canonical_bytes)
