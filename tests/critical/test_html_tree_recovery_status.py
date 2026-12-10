"""Actual process-exit recovery states; framework measurement alone is a seam."""

import copy
import hashlib
import json
import os
import pickle
import unittest
from contextlib import contextmanager
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from literate_ai.adapters import html_tree_recorded_recovery_index as indices
from literate_ai.adapters import html_tree_recovery_apply as apply
from literate_ai.adapters import html_tree_recovery_index as authorization
from literate_ai.adapters import html_tree_recovery_plan as planning
from literate_ai.adapters import html_tree_recovery_source as source_custody
from literate_ai.adapters import html_tree_recovery_status as status
from literate_ai.adapters.retained_project_inputs import (
    RetainedProjectInputError,
    _inventory,
)
from literate_ai.cli import render_tree as cli
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from literate_ai.schema_catalog import schema_catalog_root
from tests.support import fixtures_html_tree_recovery_status as _shared_fixtures
from tests.support.fixtures_test_cli_component_locks import _run


@unittest.skipUnless(os.name == "posix", "cold recovery requires native POSIX custody")
class HtmlTreeRecoveryStatusTests(_shared_fixtures.HtmlTreeRecoveryStatusFixtures):
    def test_pending_index_after_real_process_exit_is_read_only(self):
        self.assert_observed("pending")

    def test_two_name_link_after_real_process_exit_is_read_only(self):
        guards = []
        actual = source_custody._recovery_source_linked_exclusion_guard

        def observe(*args):
            guard = actual(*args)
            if guard is not None:
                guards.append(guard)
            return guard

        with patch.object(
            source_custody, "_recovery_source_linked_exclusion_guard", observe
        ):
            info = self.assert_observed("linked")
        self.assertEqual(info.case.index.stat().st_nlink, 2)
        self.assertTrue(guards)
        for guard in guards:
            with self.assertRaisesRegex(ValueError, "recovery-source-context-ended"):
                guard(info.case.index.name, info.case.index.stat())

    def test_unqualified_inventory_still_refuses_a_multiply_linked_excluded_file(self):
        index = self.root / "index.html"
        index.write_bytes(b"foreign index")
        alias = self.root / "alias.html"
        os.link(index, alias)
        before = self.snapshot(self.root)
        with self.assertRaisesRegex(
            RetainedProjectInputError, "excluded file is unsafe"
        ):
            _inventory(
                self.root,
                ("index.html",),
                2,
                excluded_regular_files=frozenset({"index.html"}),
            )
        self.assertEqual(self.snapshot(self.root), before)

    def test_committed_index_without_final_record_after_real_process_exit(self):
        self.assert_observed("committed-unrecorded")

    def test_completed_publication_reopens_and_rejects_restored_byte_metadata_drift(
        self,
    ):
        info = self.assert_observed("committed")
        index = info.case.index
        content, original = index.read_bytes(), index.stat()
        index.write_bytes(b"x" * len(content))
        index.write_bytes(content)
        os.utime(index, ns=(original.st_atime_ns, original.st_mtime_ns))
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "recorded-recovery-index-differs"):
            self.observe(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_equal_byte_foreign_index_refuses_without_writes(self):
        info = self.crashed("foreign-cold-index", "committed-unrecorded")
        replacement = info.case.source.parent / "foreign-index"
        replacement.write_bytes(info.case.index.read_bytes())
        replacement.chmod(0o600)
        os.replace(replacement, info.case.index)
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "recorded-recovery-index-differs"):
            self.observe(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_source_drift_and_completed_missing_index_refuse_and_preserve(self):
        info = self.crashed("cold-source-change", "committed")
        source = info.case.source / "payload.txt"
        content = source.read_bytes()
        source.write_bytes(b"preserve current source edit")
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "recovery-source-stale"):
            self.observe(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        source.write_bytes(content)
        info.case.index.unlink()
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "completed-recovery-index-missing"):
            self.observe(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_extra_link_refuses_and_preserves_both_names(self):
        info = self.crashed("cold-foreign-link", "committed-unrecorded")
        alias = info.case.source.parent / "foreign-link"
        os.link(info.case.index, alias)
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "recorded-recovery-index-differs"):
            self.observe(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_consistent_rechained_journal_cannot_substitute_the_approved_plan(self):
        info = self.crashed("cold-substitute-plan", "committed-unrecorded")
        journal = info.journal.parent / "recoveries" / info.attempt / "journal"
        previous = None
        for path in sorted(journal.iterdir()):
            record = json.loads(path.read_bytes())
            if record["sequence"] == 0:
                record["data"]["recovery_plan_identity"] = canonical_identity(
                    "foreign plan"
                ).uri
            record["previous"] = previous
            content = canonical_json_bytes(record)
            path.write_bytes(content)
            previous = "sha256:" + hashlib.sha256(content).hexdigest()
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "recorded-recovery-plan-differs"):
            self.observe(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_cleaned_temporary_after_ordinary_interruption_is_reported_absent(self):
        info = self.interrupted("cold-cleaned-temporary")
        actual = apply.publish_html

        def publish(*args, **options):
            staged = options["revalidate_staged"]

            def interrupt(*args):
                staged(*args)
                raise InterruptedError("after durable index staging")

            options["revalidate_staged"] = interrupt
            return actual(*args, **options)

        with (
            patch.object(apply, "publish_html", publish),
            self.assertRaises(InterruptedError),
        ):
            self.recover(info)
        info.attempt = next((info.journal.parent / "recoveries").iterdir()).name
        before = self.snapshot(info.case.source.parent)
        result = self.observe(info)
        self.assertEqual(result["index_state"], "absent")
        self.assertEqual(result["recorded_phase"], "generation-staged")
        self.assertFalse(result["original_index_inode_verified"])
        self.assertFalse(result["completed_record_verified"])
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_cold_context_expires_and_cannot_mint_publication_authorization(self):
        info = self.crashed("cold-context", "pending")
        handles = []
        actual = status._observe_recorded_recovery_index

        @contextmanager
        def observe(*args, **options):
            with actual(*args, **options) as result:
                handles.append(result[0])
                for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                    with self.assertRaises(TypeError):
                        operation(result[0])
                yield result

        with patch.object(status, "_observe_recorded_recovery_index", observe):
            with planning._observe_html_tree_recovery_candidate(
                info.case.source,
                info.case.declaration,
                state_root=info.case.state,
                require_declaration_current=info.case.guard,
                _index_factory=partial(
                    status._status_index_factory, attempt=info.attempt
                ),
            ) as candidate:
                with self.assertRaisesRegex(ValueError, "read-only-recovery-candidate"):
                    with authorization._authorize_recovery_publication(
                        candidate,
                        canonical_identity(candidate.plan),
                        require_lifecycle_current=info.case.guard,
                    ):
                        self.fail("cold evidence restored publication rights")
        self.assertEqual(len(handles), 1)
        with self.assertRaisesRegex(ValueError, "observation-ended"):
            handles[0].require_current()
        with self.assertRaisesRegex(ValueError, "observation-ended"):
            indices._require_recorded_index_selection(
                {}, info.case.source, info.request
            )

    def test_partial_final_record_reports_only_complete_prefix(
        self,
    ):
        info = self.crashed("cold-partial-final", "committed-unrecorded")
        journal = info.journal.parent / "recoveries" / info.attempt / "journal"
        final = journal / "0003.json"
        final.write_bytes(b'{"phase":')
        final.chmod(0o600)
        before = self.snapshot(info.case.source.parent)
        result = self.observe(info)
        self.assertEqual(result["complete_records"], 3)
        self.assertEqual(result["incomplete_record"], "0003.json")
        self.assertFalse(result["completed_record_verified"])
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_public_status_rejects_acknowledgement_and_attempt_escape(self):
        info = self.crashed("cold-public", "committed")
        arguments = [
            "render",
            "tree",
            "--root",
            str(info.case.source),
            "--declaration",
            str(info.case.source.parent / "declaration.json"),
            "--recovery-status",
            info.attempt,
            "--json",
        ]
        before = self.snapshot(info.case.source.parent)
        with patch.object(
            cli,
            "resolve_user_paths",
            return_value=SimpleNamespace(state_root=info.case.state),
        ):
            code, body, error = _run(arguments)
            self.assertEqual(code, 0, (body, error))
            documents = [
                json.loads(path.read_bytes())
                for version in ("v1", "v2")
                for path in schema_catalog_root(version).glob("*.schema.json")
            ]
            registry = Registry().with_resources(
                (d["$id"], Resource.from_contents(d)) for d in documents
            )
            Draft202012Validator(
                {"$ref": "literate-ai/retained-tree-html-recovery-status-result@1"},
                registry=registry,
            ).validate(body["result"])
            self.assertEqual(body["result"]["observation"]["index_state"], "committed")
            code, body, error = _run(
                [*arguments, "--ack-plan", info.case.acknowledgement.uri]
            )
            self.assertNotEqual(code, 0)
        info.attempt = "../journal"
        with self.assertRaisesRegex(ValueError, "recovery-attempt-invalid"):
            self.observe(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)
