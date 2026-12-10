"""Actual original publication and changed-source rerender planning controls."""

import copy
import json
import os
import pickle
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource

from literate_ai.adapters import html_tree_recovery_index as authorization
from literate_ai.adapters import html_tree_recovery_plan as recovery
from literate_ai.adapters import html_tree_recovery_source as source
from literate_ai.adapters import html_tree_rerender_plan as rerender
from literate_ai.adapters.html_tree_publication_status import (
    observe_html_tree_publication_status,
)
from literate_ai.cli import render_tree as cli
from literate_ai.contracts import canonical_identity
from literate_ai.schema_catalog import schema_catalog_root
from tests.support import fixtures_html_tree_restart_observation as fixtures
from tests.support.fixtures_test_cli_component_locks import _run


@unittest.skipUnless(os.name == "posix", "rerender planning requires native custody")
class HtmlTreeRerenderPlanTests(unittest.TestCase):
    setUp = fixtures.HtmlTreeRestartObservationFixtures.setUp
    case = fixtures.HtmlTreeRestartObservationFixtures.case
    publish = fixtures.HtmlTreeRestartObservationFixtures.publish
    recorded = fixtures.HtmlTreeRestartObservationFixtures.recorded
    snapshot = fixtures.HtmlTreeRestartObservationFixtures.snapshot

    def changed(self, name):
        case = self.case(name)
        self.publish(case)
        (case.source / "payload.txt").write_bytes(b"new source for rerender\n")
        return case

    def plan(self, case):
        return rerender.plan_html_tree_rerender(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
        )

    def arguments(self, case):
        return [
            "render",
            "tree",
            "--root",
            str(case.source),
            "--declaration",
            str(case.source.parent / "declaration.json"),
            "--rerender-plan",
            "--json",
        ]

    def validator(self):
        documents = [
            json.loads(p.read_bytes())
            for version in ("v1", "v2")
            for p in schema_catalog_root(version).glob("*.schema.json")
        ]
        registry = Registry().with_resources(
            (d["$id"], Resource.from_contents(d)) for d in documents
        )
        return Draft202012Validator(
            {"$ref": "literate-ai/retained-tree-html-rerender-plan-result@1"},
            registry=registry,
        )

    def test_public_plan_is_closed_source_bound_and_read_only(self):
        case = self.changed("public-rerender-plan")
        before = self.snapshot(case.source.parent)
        with patch.object(
            cli,
            "resolve_user_paths",
            return_value=SimpleNamespace(state_root=case.state),
        ):
            code, result, error = _run(self.arguments(case))
        self.assertEqual(code, 0, (result, error))
        body = result["result"]
        self.validator().validate(body)
        self.assertEqual(body["plan_identity"], canonical_identity(body["plan"]).uri)
        for field in ("writes_authorized", "collection_authorized"):
            forged = copy.deepcopy(body)
            forged["plan"][field] = True
            with self.assertRaises(ValidationError):
                self.validator().validate(forged)
        forged = copy.deepcopy(body)
        forged["plan"]["initial_journal_record_identities"].pop()
        with self.assertRaises(ValidationError):
            self.validator().validate(forged)
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_public_plan_cannot_apply_recover_or_accept_acknowledgement(self):
        case = self.changed("public-rerender-refusals")
        before = self.snapshot(case.source.parent)
        for flags in (
            ["--apply"],
            ["--recover"],
            ["--ack-plan", case.acknowledgement.uri],
            ["--attempt", "a" * 32],
        ):
            with patch.object(
                cli,
                "resolve_user_paths",
                return_value=SimpleNamespace(state_root=case.state),
            ):
                code, result, _error = _run([*self.arguments(case), *flags])
            self.assertNotEqual(code, 0, result)
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_old_public_publishers_refuse_rerender_plan_identity(self):
        case = self.changed("old-publisher-acknowledgement")
        identity = canonical_identity(self.plan(case)).uri
        arguments = [x for x in self.arguments(case) if x != "--rerender-plan"]
        before = self.snapshot(case.source.parent)
        for action in ("--apply", "--recover"):
            with patch.object(
                cli,
                "resolve_user_paths",
                return_value=SimpleNamespace(state_root=case.state),
            ):
                code, result, _error = _run(
                    [*arguments, action, "--ack-plan", identity]
                )
            self.assertNotEqual(code, 0, result)
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_changed_source_joins_complete_original_publication_without_writes(self):
        case = self.changed("changed-source")
        before = self.snapshot(case.source.parent)
        plan = self.plan(case)
        self.assertNotEqual(plan["source_identity"], plan["previous_source_identity"])
        self.assertEqual(plan["original_plan_identity"], case.acknowledgement.uri)
        self.assertEqual(len(plan["initial_journal_record_identities"]), 4)
        self.assertEqual(plan["previous_index"]["link_count"], 1)
        self.assertTrue(plan["original_publication_verified"])
        self.assertTrue(plan["preserves_previous_generation"])
        self.assertFalse(plan["writes_authorized"])
        self.assertFalse(plan["collection_authorized"])
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_unchanged_source_refuses_without_mutation(self):
        case = self.case("unchanged-source")
        self.publish(case)
        before = self.snapshot(case.source.parent)
        with self.assertRaisesRegex(ValueError, "rerender-source-unchanged"):
            self.plan(case)
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_equal_byte_foreign_original_evidence_refuses(self):
        for kind in ("index", "page", "intent"):
            case = self.changed("foreign-" + kind)
            info = self.recorded(case)
            selected = (
                case.index
                if kind == "index"
                else next(case.namespace.glob("g-*/*.html"))
                if kind == "page"
                else info.journal.parent / "intent.json"
            )
            foreign = selected.parent / "foreign-replacement"
            foreign.write_bytes(selected.read_bytes())
            foreign.chmod(selected.stat().st_mode & 0o777)
            os.replace(foreign, selected)
            before = self.snapshot(case.source.parent)
            with self.assertRaises(ValueError):
                self.plan(case)
            self.assertEqual(self.snapshot(case.source.parent), before)

    def test_source_change_during_actual_capture_refuses_and_preserves_new_file(self):
        case = self.changed("source-capture-race")
        actual = source._capture_composed_native_tree
        calls = []
        added = case.source / "concurrent-source"

        def capture_then_change(*args, **kwargs):
            result = actual(*args, **kwargs)
            calls.append(True)
            if len(calls) == 1:
                added.write_bytes(b"preserve concurrent source\n")
            return result

        with patch.object(source, "_capture_composed_native_tree", capture_then_change):
            with self.assertRaisesRegex(ValueError, "recovery-source-stale"):
                self.plan(case)
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(added.read_bytes(), b"preserve concurrent source\n")

    def test_candidate_expires_is_uncopyable_and_old_publisher_refuses(self):
        case = self.changed("candidate-lifetime")
        before = self.snapshot(case.source.parent)
        with rerender._observe_html_tree_rerender_candidate(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
        ) as candidate:
            candidate.require_current()
            identity = canonical_identity(candidate.plan)
            for copier in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(TypeError):
                    copier(candidate)
            with self.assertRaisesRegex(
                TypeError, "original-recovery-candidate-required"
            ):
                with authorization._authorize_recovery_publication(
                    candidate, identity, require_lifecycle_current=case.guard
                ):
                    self.fail("old publisher accepted a rerender candidate")
        with self.assertRaisesRegex(ValueError, "rerender-candidate-context-ended"):
            candidate.require_current()
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_fresh_source_changes_plan_identity_and_old_status_still_refuses(self):
        case = self.changed("fresh-plan")
        first = self.plan(case)
        (case.source / "payload.txt").write_bytes(b"another distinct source\n")
        second = self.plan(case)
        self.assertNotEqual(canonical_identity(first), canonical_identity(second))
        with self.assertRaisesRegex(ValueError, "recovery-source-stale"):
            observe_html_tree_publication_status(
                case.source,
                case.declaration,
                state_root=case.state,
                require_declaration_current=case.guard,
            )

    def test_plan_memory_admission_precedes_original_intent_read(self):
        case = self.changed("pre-read-budget")
        before = self.snapshot(case.source.parent)
        with (
            patch.object(
                rerender,
                "RERENDER_PLAN_MEMORY_RESERVATION",
                case.declaration.limits.max_metadata_memory_bytes,
            ),
            patch.object(
                recovery,
                "observe_initial_html_tree_intent",
                side_effect=AssertionError("intent read before admission"),
            ),
        ):
            with self.assertRaisesRegex(
                ValueError, "recovery-plan-memory-policy-exceeded"
            ):
                self.plan(case)
        self.assertEqual(self.snapshot(case.source.parent), before)
