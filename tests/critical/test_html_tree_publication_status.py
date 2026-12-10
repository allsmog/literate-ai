"""Cold completed initial publication over actual native files and journal."""

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource

from literate_ai.adapters import html_tree_publication_status as status
from literate_ai.adapters import html_tree_recovery_index as authorization
from literate_ai.adapters import html_tree_recovery_plan as planning
from literate_ai.cli import render_tree as cli
from literate_ai.contracts import canonical_identity, canonical_json_bytes
from literate_ai.schema_catalog import schema_catalog_root
from tests.support import fixtures_html_tree_restart_observation as fixtures
from tests.support.fixtures_test_cli_component_locks import _run


@unittest.skipUnless(os.name == "posix", "cold publication requires native custody")
class HtmlTreePublicationStatusTests(unittest.TestCase):
    setUp = fixtures.HtmlTreeRestartObservationFixtures.setUp
    case = fixtures.HtmlTreeRestartObservationFixtures.case
    publish = fixtures.HtmlTreeRestartObservationFixtures.publish
    recorded = fixtures.HtmlTreeRestartObservationFixtures.recorded
    snapshot = fixtures.HtmlTreeRestartObservationFixtures.snapshot

    def observe(self, case):
        return status.observe_html_tree_publication_status(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
        )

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
            {"$ref": "literate-ai/retained-tree-html-publication-status-result@1"},
            registry=registry,
        )

    def arguments(self, case):
        return [
            "render",
            "tree",
            "--root",
            str(case.source),
            "--declaration",
            str(case.source.parent / "declaration.json"),
            "--publication-status",
            "--json",
        ]

    def test_publisher_process_exits_then_public_cli_verifies_without_writing(self):
        case = self.case("completed-in-child")
        process = os.fork()
        if process == 0:
            try:
                self.publish(case)
                os._exit(0)
            except BaseException:
                import traceback

                traceback.print_exc()
                os._exit(77)
        _, code = os.waitpid(process, 0)
        self.assertEqual(os.waitstatus_to_exitcode(code), 0)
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
        observed = body["observation"]
        self.assertTrue(observed["original_index_inode_verified"])
        self.assertTrue(observed["original_generation_files_verified"])
        self.assertTrue(observed["current_source_verified"])
        self.assertFalse(observed["writes_authorized"])
        self.assertEqual(observed["original_plan_identity"], case.acknowledgement.uri)
        forged = json.loads(json.dumps(body))
        forged["observation"]["writes_authorized"] = True
        with self.assertRaises(ValidationError):
            self.validator().validate(forged)
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_equal_byte_index_replacement_and_missing_index_refuse(self):
        for missing in (False, True):
            case = self.case("missing-index" if missing else "foreign-index")
            self.publish(case)
            if missing:
                case.index.unlink()
            else:
                foreign = case.index.parent / "replacement"
                foreign.write_bytes(case.index.read_bytes())
                os.replace(foreign, case.index)
            before = self.snapshot(case.source.parent)
            with self.assertRaisesRegex(ValueError, "completed-initial-index-differs"):
                self.observe(case)
            self.assertEqual(self.snapshot(case.source.parent), before)

    def test_copied_intent_and_partial_final_journal_refuse(self):
        for partial in (False, True):
            case = self.case("partial-published" if partial else "copied-intent")
            self.publish(case)
            info = self.recorded(case)
            if partial:
                final = info.journal / "0003.json"
                final.write_bytes(final.read_bytes()[:17])
            else:
                intent = info.journal.parent / "intent.json"
                foreign = intent.parent / "foreign-intent"
                foreign.write_bytes(intent.read_bytes())
                foreign.chmod(0o600)
                os.replace(foreign, intent)
            before = self.snapshot(case.source.parent)
            with self.assertRaises(ValueError):
                self.observe(case)
            self.assertEqual(self.snapshot(case.source.parent), before)

    def test_changed_source_and_equal_byte_generation_replacement_refuse(self):
        for generation in (False, True):
            case = self.case("foreign-page" if generation else "changed-source")
            self.publish(case)
            if generation:
                page = next(case.namespace.glob("g-*/*.html"))
                foreign = page.parent / "replacement"
                foreign.write_bytes(page.read_bytes())
                foreign.chmod(page.stat().st_mode & 0o777)
                os.replace(foreign, page)
            else:
                (case.source / "payload.txt").write_bytes(b"preserve current source")
            before = self.snapshot(case.source.parent)
            with self.assertRaises(ValueError):
                self.observe(case)
            self.assertEqual(self.snapshot(case.source.parent), before)

    def test_live_read_only_candidate_cannot_authorize_and_expires(self):
        case = self.case("read-only-candidate")
        self.publish(case)
        before = self.snapshot(case.source.parent)
        with planning._observe_html_tree_recovery_candidate(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
            _index_factory=status._initial_status_index_factory,
            _completed_initial_publication=True,
        ) as candidate:
            candidate.require_current()
            with self.assertRaisesRegex(ValueError, "read-only-recovery-candidate"):
                with authorization._authorize_recovery_publication(
                    candidate,
                    canonical_identity(candidate.plan),
                    require_lifecycle_current=case.guard,
                ):
                    self.fail("cold status authorized publication")
        with self.assertRaisesRegex(ValueError, "candidate-context-ended"):
            candidate.require_current()
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_extra_index_link_and_restored_bytes_refuse(self):
        for linked in (False, True):
            case = self.case("linked-index" if linked else "restored-index")
            self.publish(case)
            if linked:
                os.link(case.index, case.source.parent / "outside-index-link")
            else:
                content = case.index.read_bytes()
                case.index.write_bytes(b"changed index")
                case.index.write_bytes(content)
            before = self.snapshot(case.source.parent)
            with self.assertRaises(ValueError):
                self.observe(case)
            self.assertEqual(self.snapshot(case.source.parent), before)

    def test_complete_legacy_record_without_native_index_binding_refuses(self):
        case = self.case("legacy-complete-record")
        self.publish(case)
        info = self.recorded(case)
        final = info.journal / "0003.json"
        record = json.loads(final.read_bytes())
        del record["data"]["index_signature"]
        final.write_bytes(canonical_json_bytes(record))
        before = self.snapshot(case.source.parent)
        with self.assertRaisesRegex(ValueError, "initial-index-binding-required"):
            self.observe(case)
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_live_index_replacement_revokes_candidate_without_cleanup(self):
        case = self.case("live-index-replacement")
        self.publish(case)
        with self.assertRaises(ValueError):
            with planning._observe_html_tree_recovery_candidate(
                case.source,
                case.declaration,
                state_root=case.state,
                require_declaration_current=case.guard,
                _index_factory=status._initial_status_index_factory,
                _completed_initial_publication=True,
            ) as candidate:
                candidate.require_current()
                foreign = case.index.parent / "foreign-live-index"
                foreign.write_bytes(case.index.read_bytes())
                os.replace(foreign, case.index)
                before = self.snapshot(case.source.parent)
                candidate.require_current()
        self.assertEqual(self.snapshot(case.source.parent), before)

    def test_public_status_cannot_accept_acknowledgement_or_recovery_attempt(self):
        case = self.case("cli-refusals")
        self.publish(case)
        before = self.snapshot(case.source.parent)
        for flags in (
            ["--ack-plan", case.acknowledgement.uri],
            ["--attempt", "a" * 32],
            ["--apply"],
        ):
            with patch.object(
                cli,
                "resolve_user_paths",
                return_value=SimpleNamespace(state_root=case.state),
            ):
                code, result, _error = _run([*self.arguments(case), *flags])
            self.assertNotEqual(code, 0, result)
        self.assertEqual(self.snapshot(case.source.parent), before)
