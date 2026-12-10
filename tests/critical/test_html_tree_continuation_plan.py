"""Current native continuation plans, with no restored publisher or write grant."""

import copy
import hashlib
import os
import pickle
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import ValidationError

from literate_ai.adapters import html_tree_continuation_plan as continuation
from literate_ai.adapters import html_tree_recovery_apply as apply
from literate_ai.adapters import html_tree_recovery_index as authorization
from literate_ai.adapters import html_tree_recovery_plan as planning
from literate_ai.cli import render_tree as cli
from literate_ai.contracts.identity import canonical_identity
from tests.support import fixtures_html_tree_continuation_plan as _shared_fixtures
from tests.support.fixtures_test_cli_component_locks import _run


@unittest.skipUnless(os.name == "posix", "continuation requires native POSIX custody")
class HtmlTreeContinuationPlanTests(_shared_fixtures.HtmlTreeContinuationPlanFixtures):
    def test_public_pending_plan_binds_actual_index_and_changes_nothing(self):
        info = self.crashed("continuation-public", "pending")
        before = self.snapshot(info.case.source.parent)
        with patch.object(
            cli,
            "resolve_user_paths",
            return_value=SimpleNamespace(state_root=info.case.state),
        ):
            code, body, error = _run(self.arguments(info))
        self.assertEqual(code, 0, (body, error))
        result = body["result"]
        self.validator().validate(result)
        plan = result["plan"]
        self.assertEqual(result["plan_identity"], canonical_identity(plan).uri)
        self.assertEqual(
            plan["steps"],
            [
                "publish-index-link-exclusively",
                "remove-exact-temporary-link",
                "verify-current-source-and-index",
                "record-recovery-completion",
            ],
        )
        self.assertEqual(plan["recovery_attempt"], info.attempt)
        self.assertFalse(plan["writes_authorized"])
        self.assertTrue(plan["requires_acknowledgement"])
        observed = plan["index_observation"]
        index = (
            info.case.source / info.request.namespace_path / observed["temporary_name"]
        )
        self.assertEqual(
            observed["node"][:2], [index.stat().st_dev, index.stat().st_ino]
        )
        self.assertEqual(
            observed["identity"],
            "sha256:" + hashlib.sha256(index.read_bytes()).hexdigest(),
        )
        self.assertEqual(observed["link_count"], 1)
        self.assertFalse(info.case.index.exists())
        forged = copy.deepcopy(result)
        forged["plan"]["steps"].remove("publish-index-link-exclusively")
        with self.assertRaises(ValidationError):
            self.validator().validate(forged)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_linked_plan_only_schedules_the_exact_temporary_removal(self):
        info = self.crashed("continuation-linked", "linked")
        before = self.snapshot(info.case.source.parent)
        plan = self.continuation(info)
        self.assertEqual(
            plan["steps"],
            [
                "remove-exact-temporary-link",
                "verify-current-source-and-index",
                "record-recovery-completion",
            ],
        )
        self.assertEqual(plan["index_observation"]["link_count"], 2)
        self.validator().validate(
            {
                "schema": "literate-ai/retained-tree-html-continuation-plan-result@1",
                "status": "planned",
                "plan": plan,
                "plan_identity": canonical_identity(plan).uri,
            }
        )
        self.assertEqual(info.case.index.stat().st_nlink, 2)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_committed_unrecorded_plan_schedules_no_output_path_mutation(self):
        info = self.crashed("continuation-committed", "committed-unrecorded")
        before = self.snapshot(info.case.source.parent)
        plan = self.continuation(info)
        self.assertEqual(
            plan["steps"],
            ["verify-current-source-and-index", "record-recovery-completion"],
        )
        self.assertEqual(
            plan["index_observation"]["index_state"], "committed-unrecorded"
        )
        self.assertEqual(plan["index_observation"]["link_count"], 1)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_candidate_and_observation_copies_never_restore_old_authorization(self):
        info = self.crashed("continuation-capability", "pending")
        before = self.snapshot(info.case.source.parent)
        with continuation._observe_html_tree_continuation_candidate(
            info.case.source,
            info.case.declaration,
            attempt=info.attempt,
            state_root=info.case.state,
            require_declaration_current=info.case.guard,
        ) as candidate:
            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(TypeError):
                    operation(candidate)
            original = candidate.plan
            changed = candidate.plan
            changed["index_observation"]["node"][0] = 0
            self.assertEqual(candidate.plan, original)
            base = continuation._continuation_record(candidate)["base"]
            record = planning._candidate_record(base)
            index = record["recorded"]._values[9]
            data = index.to_dict()
            data["node"][0] = 0
            data["original_signature"][0] = 0
            self.assertNotEqual(index.to_dict(), data)
            with self.assertRaisesRegex(
                TypeError, "original-recovery-candidate-required"
            ):
                with authorization._authorize_recovery_publication(
                    candidate,
                    canonical_identity(original),
                    require_lifecycle_current=info.case.guard,
                ):
                    self.fail("continuation restored the earlier publisher")
            with self.assertRaisesRegex(ValueError, "read-only-recovery-candidate"):
                with authorization._authorize_recovery_publication(
                    base,
                    canonical_identity(base.plan),
                    require_lifecycle_current=info.case.guard,
                ):
                    self.fail("read-only evidence restored the earlier publisher")
            candidate.require_current()
        for operation in (lambda: candidate.plan, candidate.require_current):
            with self.assertRaisesRegex(
                ValueError, "continuation-candidate-context-ended"
            ):
                operation()
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_completed_publication_refuses_a_new_continuation_plan(self):
        info = self.crashed("continuation-already-complete", "committed")
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "recovery-already-recorded"):
            self.continuation(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_absent_index_refuses_a_continuation_plan_and_preserves_attempt(self):
        info = self.interrupted("continuation-absent")
        with (
            patch.object(apply, "publish_html", side_effect=InterruptedError),
            self.assertRaises(InterruptedError),
        ):
            self.recover(info)
        info.attempt = next((info.journal.parent / "recoveries").iterdir()).name
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "recovery-index-not-retained"):
            self.continuation(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_partial_suffix_identity_participates_in_the_complete_plan(self):
        info = self.crashed("continuation-partial", "committed-unrecorded")
        path = (
            info.journal.parent / "recoveries" / info.attempt / "journal" / "0003.json"
        )
        path.write_bytes(b'{"phase":')
        path.chmod(0o600)
        before = self.snapshot(info.case.source.parent)
        plan = self.continuation(info)
        self.assertEqual(plan["recovery_complete_records"], 3)
        self.assertEqual(plan["recovery_incomplete_record"], "0003.json")
        self.assertEqual(
            plan["recovery_journal_record_identities"][-1],
            "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        path.write_bytes(b'{"different":')
        revised = self.continuation(info)
        self.assertNotEqual(canonical_identity(plan), canonical_identity(revised))

    def test_extra_memory_is_charged_before_opening_original_intent(self):
        case = self.case("continuation-memory")
        before = self.snapshot(case.source.parent)
        with (
            patch.object(
                continuation,
                "CONTINUATION_PLAN_MEMORY_RESERVATION",
                self.limits.max_metadata_memory_bytes,
            ),
            patch.object(
                planning,
                "observe_initial_html_tree_intent",
                side_effect=AssertionError("unreserved intent read"),
            ),
            self.assertRaisesRegex(ValueError, "recovery-plan-memory-policy-exceeded"),
        ):
            planning.plan_html_tree_recovery(
                case.source,
                case.declaration,
                state_root=case.state,
                require_declaration_current=case.guard,
                recovery_attempt="a" * 32,
            )
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_attempt_selector_and_acknowledgement_cannot_mutate(self):
        info = self.crashed("continuation-read-only", "pending")
        arguments = self.arguments(info)
        before = self.snapshot(info.case.source.parent)
        with patch.object(
            cli,
            "resolve_user_paths",
            return_value=SimpleNamespace(state_root=info.case.state),
        ):
            for action in ("--apply", "--recover", "--check"):
                argv = [
                    action if item == "--recovery-plan" else item for item in arguments
                ]
                code, body, error = _run(
                    [*argv, "--ack-plan", info.case.acknowledgement.uri]
                )
                self.assertNotEqual(code, 0, (body, error))
            code, body, error = _run(
                [*arguments, "--ack-plan", info.case.acknowledgement.uri]
            )
            self.assertNotEqual(code, 0, (body, error))
        self.assertEqual(self.snapshot(info.case.source.parent), before)
