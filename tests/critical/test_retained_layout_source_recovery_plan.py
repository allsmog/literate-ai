"""Fresh source recovery choices are observations, never recovered leases."""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from literate_ai.adapters import exclusive_source_entry
from literate_ai.adapters import retained_layout_source_recovery_plan as recovery
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.critical import test_retained_layout_source_observation as fixtures


@unittest.skipIf(os.name == "nt", "Source recovery requires POSIX topology")
class InitialSourceRecoveryPlanTests(unittest.TestCase):
    def fixture(self, implementation="new/retained"):
        helper = fixtures.SourcePlacementObservationTests()
        self.addCleanup(helper.doCleanups)
        return helper.fixture(implementation)

    def current(self, case, plan):
        recovery.require_current_initial_source_recovery_plan(
            case.root, plan, expected_identity=plan.identity
        )

    def test_root_plain_and_nested_plans_are_read_only_and_never_authorize_execution(
        self,
    ):
        for implementation in (".", "retained", "new/retained"):
            with self.subTest(implementation=implementation):
                case, intent, source_plan = self.fixture(implementation)
                with case.acquire(intent, source_plan) as owner:
                    before = case.project_snapshot()
                    finish = recovery.plan_initial_source_recovery(
                        case.root, owner.stored, direction="finish"
                    )
                    rollback = recovery.plan_initial_source_recovery(
                        case.root, owner.stored, direction="rollback"
                    )
                    self.assertEqual(rollback.to_dict()["steps"], [])
                    self.current(case, finish)
                    self.current(case, rollback)
                    for plan in (finish, rollback):
                        document = plan.to_dict()
                        self.assertTrue(document["acknowledgement_required"])
                        self.assertTrue(
                            document["causal_journal_required_before_effects"]
                        )
                        self.assertFalse(document["execution_authorized"])
                        self.assertFalse(document["live_custody_checked"])
                        self.assertFalse(document["metadata_rollback_included"])
                        self.assertFalse(document["qualified"])
                        self.assertFalse(hasattr(plan, "execute"))
                    self.assertEqual(before, case.project_snapshot())
                    owner.place_all()
                    completed = recovery.plan_initial_source_recovery(
                        case.root, owner.stored, direction="finish"
                    )
                    self.assertEqual(completed.to_dict()["steps"], [])
                    self.current(case, completed)

    def test_partial_finish_and_rollback_bind_exact_remaining_and_reverse_prefix(self):
        case, intent, source_plan = self.fixture()
        native = exclusive_source_entry.move_source_entry_exclusive
        with case.acquire(intent, source_plan) as owner:

            def interrupt(source, target, **kwargs):
                result = native(source, target, **kwargs)
                if source.is_relative_to(case.root):
                    raise RuntimeError("controlled post-source-move interruption")
                return result

            with patch.object(
                exclusive_source_entry, "move_source_entry_exclusive", interrupt
            ):
                with self.assertRaises(RuntimeError):
                    owner.place_all()
            stored = owner.stored
        before = case.project_snapshot()
        finish = recovery.plan_initial_source_recovery(
            case.root, stored, direction="finish"
        )
        rollback = recovery.plan_initial_source_recovery(
            case.root, stored, direction="rollback"
        )
        moves = source_plan.to_dict()["geometry"]["moves"]
        self.assertEqual(finish.to_dict()["initial_moved_count"], 1)
        self.assertEqual(
            [s["source"] for s in finish.to_dict()["steps"]],
            [m["source"] for m in moves[1:]],
        )
        returned = rollback.to_dict()["steps"]
        self.assertEqual(returned[0]["source"], moves[0]["target"])
        self.assertEqual(returned[0]["target"], moves[0]["source"])
        self.assertEqual(returned[-1]["operation"], "return-forest")
        self.assertEqual(returned[-1]["target_scope"], "reservation")
        self.current(case, finish)
        self.current(case, rollback)
        self.assertEqual(before, case.project_snapshot())

    def test_old_plan_refuses_after_an_actual_forward_move(self):
        case, intent, source_plan = self.fixture()
        with case.acquire(intent, source_plan) as owner:
            plan = recovery.plan_initial_source_recovery(
                case.root, owner.stored, direction="finish"
            )
            owner.place_all()
            with self.assertRaisesRegex(ValueError, "stale"):
                self.current(case, plan)

    def test_future_input_refuses_and_is_preserved(self):
        case, intent, source_plan = self.fixture()
        with case.acquire(intent, source_plan) as owner:
            foreign = case.root / "future"
            foreign.write_bytes(b"foreign input")
            for direction in ("finish", "rollback"):
                with self.subTest(direction=direction), self.assertRaises(ValueError):
                    recovery.plan_initial_source_recovery(
                        case.root, owner.stored, direction=direction
                    )
            self.assertEqual(foreign.read_bytes(), b"foreign input")
            self.assertEqual(case.source.read_bytes(), b"original bytes\0")

    def test_rehashed_direction_or_authority_flags_cannot_relabel_a_saved_plan(self):
        case, intent, source_plan = self.fixture()
        with case.acquire(intent, source_plan) as owner:
            plan = recovery.plan_initial_source_recovery(
                case.root, owner.stored, direction="finish"
            )
            for field, value in (
                ("direction", "rollback"),
                ("execution_authorized", True),
                ("qualified", True),
                ("future", True),
            ):
                document = plan.to_dict()
                document[field] = value
                forged = replace(
                    plan,
                    identity=canonical_identity(document).uri,
                    canonical_bytes=canonical_json_bytes(document),
                )
                with self.subTest(field=field), self.assertRaises(ValueError):
                    self.current(case, forged)
            with self.assertRaises(ValueError):
                recovery.require_current_initial_source_recovery_plan(
                    case.root, plan, expected_identity="sha256:" + "f" * 64
                )

    def test_closing_source_change_prevents_plan_publication(self):
        case, intent, source_plan = self.fixture()
        observe = recovery.observe_source_placement
        with case.acquire(intent, source_plan) as owner:
            count = 0

            def edit(*args, **kwargs):
                nonlocal count
                result = observe(*args, **kwargs)
                count += 1
                if count == 1:
                    case.source.write_bytes(b"changed during planning")
                return result

            with patch.object(recovery, "observe_source_placement", edit):
                with self.assertRaises(ValueError):
                    recovery.plan_initial_source_recovery(
                        case.root, owner.stored, direction="finish"
                    )
            self.assertEqual(case.source.read_bytes(), b"changed during planning")

    def test_missing_or_implicit_direction_refuses_before_observation(self):
        with patch.object(recovery, "observe_source_placement") as observer:
            for direction in (None, "", "auto", "resume"):
                with self.subTest(direction=direction), self.assertRaises(ValueError):
                    recovery.plan_initial_source_recovery(
                        None, None, direction=direction
                    )
            observer.assert_not_called()
