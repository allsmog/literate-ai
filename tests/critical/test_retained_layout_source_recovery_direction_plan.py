"""Direction changes bind current causal observations without granting effects."""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from literate_ai.adapters import retained_layout_source_recovery_direction_plan as plans
from literate_ai.adapters.retained_layout_source_recovery_resume_plan import (
    plan_source_recovery_resume,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.critical import test_retained_layout_source_recovery_resume as fixtures


@unittest.skipIf(os.name == "nt", "Source direction planning requires POSIX")
class SourceRecoveryDirectionPlanTests(unittest.TestCase):
    def fixture(self, direction="rollback"):
        helper = fixtures.SourceRecoveryResumeTests()
        self.addCleanup(helper.doCleanups)
        case, reservation, journal = helper.interrupted(direction)
        return helper, case, reservation, journal

    def validate(self, case, plan):
        plans.require_current_source_recovery_direction_plan(
            case.root, plan, expected_identity=plan.identity
        )

    def test_opposite_directions_bind_actual_frontier_and_preserve_every_node(self):
        for old, new in (("finish", "rollback"), ("rollback", "finish")):
            with self.subTest(old=old):
                _, case, _, journal = self.fixture(old)
                before, raw = case.project_snapshot(), journal.path.read_bytes()
                plan = plans.plan_source_recovery_direction(
                    case.root, journal, direction=new
                )
                self.validate(case, plan)
                document = plan.to_dict()
                observed = document["predecessor_observation"]
                reviewed = document["reviewed_plan"]
                self.assertEqual(observed["progress"], 1)
                self.assertEqual(document["predecessor_progress"], 1)
                self.assertEqual(reviewed["direction"], new)
                self.assertEqual(
                    reviewed["initial_moved_count"], observed["moved_count"]
                )
                self.assertEqual(
                    reviewed["initial_forest_published"], observed["forest_published"]
                )
                self.assertEqual(
                    reviewed["observation_identity"],
                    document["predecessor_observation_identity"],
                )
                self.assertTrue(document["acknowledgement_required"])
                self.assertTrue(document["causal_history_required_before_effects"])
                self.assertFalse(document["qualified"])
                self.assertFalse(document["execution_authorized"])
                self.assertFalse(document["live_custody_checked"])
                self.assertEqual(case.project_snapshot(), before)
                self.assertEqual(journal.path.read_bytes(), raw)

    def test_resume_remains_the_only_same_direction_proposal(self):
        _, case, _, journal = self.fixture()
        for direction in ("rollback", "invalid", None):
            with self.subTest(direction=direction), self.assertRaises(ValueError):
                plans.plan_source_recovery_direction(
                    case.root, journal, direction=direction
                )
        plan_source_recovery_resume(case.root, journal)

    def test_rehashed_progress_observation_steps_scope_and_authority_refuse(self):
        _, case, _, journal = self.fixture()
        plan = plans.plan_source_recovery_direction(
            case.root, journal, direction="finish"
        )
        for field, value in (
            ("predecessor_progress", 0),
            ("predecessor_observation", {}),
            ("journal_physical", [0] * 9),
            ("reviewed_plan", {}),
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
                self.validate(case, forged)
        with self.assertRaises(ValueError):
            plans.require_current_source_recovery_direction_plan(
                case.root, plan, expected_identity="sha256:" + "f" * 64
            )
        for field in plan.to_dict():
            document = plan.to_dict()
            del document[field]
            forged = replace(
                plan,
                identity=canonical_identity(document).uri,
                canonical_bytes=canonical_json_bytes(document),
            )
            with self.subTest(missing=field), self.assertRaises(ValueError):
                self.validate(case, forged)

    def test_legitimate_later_progress_invalidates_old_proposal(self):
        helper, case, _, journal = self.fixture()
        old = plans.plan_source_recovery_direction(
            case.root, journal, direction="finish"
        )
        resume = plan_source_recovery_resume(case.root, journal)
        with helper.acquire(case, resume) as owner:
            owner.execute_all()
        with self.assertRaises(ValueError):
            self.validate(case, old)
        fresh = plans.plan_source_recovery_direction(
            case.root, journal, direction="finish"
        )
        self.validate(case, fresh)
        self.assertNotEqual(old.identity, fresh.identity)

    def test_changed_source_and_same_byte_journal_replacement_refuse(self):
        for change in ("source", "journal"):
            with self.subTest(change=change):
                _, case, _, journal = self.fixture()
                plan = plans.plan_source_recovery_direction(
                    case.root, journal, direction="finish"
                )
                if change == "source":
                    # Rollback has already returned the final source move; use a
                    # current ordinary node rather than assuming its old location.
                    (case.root / "foreign").write_bytes(b"preserve foreign input")
                else:
                    raw = journal.path.read_bytes()
                    replacement = journal.path.with_name("replacement")
                    replacement.write_bytes(raw)
                    replacement.chmod(0o600)
                    replacement.replace(journal.path)
                with self.assertRaises(ValueError):
                    self.validate(case, plan)

    def test_bound_and_closing_namespace_change_refuse_without_repair(self):
        _, case, _, journal = self.fixture()
        with patch.object(plans, "_RECORD_BYTES", 1):
            with self.assertRaises(ValueError):
                plans.plan_source_recovery_direction(
                    case.root, journal, direction="finish"
                )
        observe = plans.observe_source_recovery
        calls = 0

        def edit(*args, **kwargs):
            nonlocal calls
            result = observe(*args, **kwargs)
            calls += 1
            if calls == 1:
                (case.root / "foreign").write_bytes(b"late input")
            return result

        with (
            patch.object(plans, "observe_source_recovery", edit),
            self.assertRaises(ValueError),
        ):
            plans.plan_source_recovery_direction(case.root, journal, direction="finish")
        self.assertEqual((case.root / "foreign").read_bytes(), b"late input")
