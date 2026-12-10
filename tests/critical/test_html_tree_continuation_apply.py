"""Actual newly authorized continuation, private journaling and native link custody."""

import copy
import json
import os
import pickle
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource

from literate_ai.adapters import html_tree_continuation_apply as apply
from literate_ai.adapters import html_tree_continuation_plan as planning
from literate_ai.adapters import html_tree_recovery_apply as history
from literate_ai.cli import render_tree as cli
from literate_ai.contracts.identity import canonical_identity
from literate_ai.schema_catalog import schema_catalog_root
from tests.support import fixtures_html_tree_continuation_apply as _shared_fixtures
from tests.support.fixtures_test_cli_component_locks import _run


@unittest.skipUnless(os.name == "posix", "continuation requires native POSIX custody")
class HtmlTreeContinuationApplyTests(
    _shared_fixtures.HtmlTreeContinuationApplyFixtures
):
    def test_pending_index_continues_with_original_inode_and_frozen_prior_journals(
        self,
    ):
        self.assert_success("pending")

    def test_linked_index_continues_by_removing_only_its_original_temporary(self):
        self.assert_success("linked")

    def test_committed_unrecorded_continues_without_replacing_index(self):
        self.assert_success("committed-unrecorded")

    def test_public_continuation_result_and_existing_freshness_check(self):
        info = self.crashed("continue-public", "committed-unrecorded")
        acknowledgement = canonical_identity(self.continuation(info))
        arguments = [
            "render",
            "tree",
            "--root",
            str(info.case.source),
            "--declaration",
            str(info.case.source.parent / "declaration.json"),
        ]
        with patch.object(
            cli,
            "resolve_user_paths",
            return_value=SimpleNamespace(state_root=info.case.state),
        ):
            code, body, error = _run(
                [
                    *arguments,
                    "--recover",
                    "--attempt",
                    info.attempt,
                    "--ack-plan",
                    acknowledgement.uri,
                    "--json",
                ]
            )
            self.assertEqual(code, 0, (body, error))
            documents = [
                json.loads(p.read_bytes())
                for version in ("v1", "v2")
                for p in schema_catalog_root(version).glob("*.schema.json")
            ]
            registry = Registry().with_resources(
                (d["$id"], Resource.from_contents(d)) for d in documents
            )
            validator = Draft202012Validator(
                {"$ref": "literate-ai/retained-tree-html-continuation-apply-result@1"},
                registry=registry,
            )
            validator.validate(body["result"])
            forged = copy.deepcopy(body["result"])
            forged["publication"]["previous_attempt_preserved"] = False
            with self.assertRaises(ValidationError):
                validator.validate(forged)
            code, checked, error = _run([*arguments, "--check", "--json"])
            self.assertEqual(code, 0, (checked, error))

    def test_unsupported_native_cleanup_refuses_before_any_transaction_write(self):
        info = self.crashed("continue-native-unsupported", "pending")
        before = self.snapshot(info.case.source.parent)
        with (
            patch.object(
                planning,
                "_native_rename_function",
                side_effect=OSError("no native exclusive rename"),
            ),
            self.assertRaises(OSError),
        ):
            self.continue_recovery(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_source_edit_after_stage_record_refuses_final_publication_record(self):
        info = self.crashed("continue-closing-source", "committed-unrecorded")
        acknowledgement = canonical_identity(self.continuation(info))
        actual = apply.initial_html_tree_journal
        index_before = (
            info.case.index.stat().st_ino,
            info.case.index.stat().st_mtime_ns,
            info.case.index.stat().st_ctime_ns,
            info.case.index.read_bytes(),
        )

        @contextmanager
        def change(*args, **options):
            with actual(*args, **options) as (append, current):

                def edited(phase, data):
                    append(phase, data)
                    if phase == "generation-staged":
                        (info.case.source / "payload.txt").write_bytes(
                            b"preserve closing source edit"
                        )

                yield edited, current

        with (
            patch.object(apply, "initial_html_tree_journal", change),
            self.assertRaisesRegex(ValueError, "recovery-source-stale"),
        ):
            self.continue_recovery(info, acknowledgement)
        self.assertEqual(
            (
                info.case.index.stat().st_ino,
                info.case.index.stat().st_mtime_ns,
                info.case.index.stat().st_ctime_ns,
                info.case.index.read_bytes(),
            ),
            index_before,
        )
        self.assertEqual(
            (info.case.source / "payload.txt").read_bytes(),
            b"preserve closing source edit",
        )
        previous = [
            p
            for p in (info.journal.parent / "recoveries").iterdir()
            if p.name != info.attempt
        ]
        self.assertEqual(len(previous), 1)
        self.assertFalse((previous[0] / "journal" / "0003.json").exists())

    def test_wrong_acknowledgement_changes_neither_state_nor_source(self):
        info = self.crashed("continue-wrong-ack", "pending")
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(
            ValueError, "continuation-plan-acknowledgement-mismatch"
        ):
            self.continue_recovery(info, canonical_identity("foreign continuation"))
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_source_closing_refusal_never_registers_a_writable_transaction(self):
        info = self.crashed("continue-closing-refusal", "pending")
        acknowledgement = canonical_identity(self.continuation(info))
        actual = apply._observe_html_tree_continuation_candidate

        @contextmanager
        def refuse_closing(*args, **options):
            with actual(*args, **options) as candidate:
                yield candidate
                raise ValueError("html.tree.test-continuation-source-closing-refused")

        retained = []
        with patch.object(
            apply, "_observe_html_tree_continuation_candidate", refuse_closing
        ):
            try:
                self.continue_recovery(info, acknowledgement)
            except ValueError as error:
                retained.append(error)
        self.assertEqual(len(retained), 1)
        self.assertRegex(str(retained[0]), "source-closing-refused")
        self.assertFalse(apply._TRANSACTIONS)
        self.assertFalse(info.case.index.exists())

    def test_atomic_destination_collision_preserves_foreign_file(self):
        info = self.crashed("continue-collision", "pending")
        actual = os.link

        def collide(source, destination, **options):
            if destination == info.case.index.name and "dst_dir_fd" in options:
                info.case.index.write_bytes(b"preserve foreign destination")
            return actual(source, destination, **options)

        with patch.object(os, "link", collide), self.assertRaises(FileExistsError):
            self.continue_recovery(info)
        self.assertEqual(info.case.index.read_bytes(), b"preserve foreign destination")
        self.assertFalse(
            list(
                (info.case.source / info.request.namespace_path).glob(
                    ".litai-html-cleanup-*"
                )
            )
        )

    def test_foreign_temporary_at_atomic_cleanup_move_is_restored_and_never_deleted(
        self,
    ):
        info = self.crashed("continue-foreign-temporary", "linked")
        row = json.loads(
            (
                info.journal.parent
                / "recoveries"
                / info.attempt
                / "journal"
                / "0002.json"
            ).read_bytes()
        )["data"]["index"]
        temporary = info.case.source / info.request.namespace_path / row["name"]
        actual = apply._native_rename
        foreign = []

        def replace_before(parent, source, destination, destination_parent=None):
            if source == os.fsencode(temporary.name):
                replacement = info.case.source.parent / "foreign-temporary"
                replacement.write_bytes(b"preserve replaced temporary")
                replacement.chmod(0o600)
                foreign.append(replacement.stat().st_ino)
                os.replace(replacement, temporary)
            return actual(parent, source, destination, destination_parent)

        with (
            patch.object(apply, "_native_rename", replace_before),
            self.assertRaisesRegex(ValueError, "continuation-temporary-replaced"),
        ):
            self.continue_recovery(info)
        self.assertEqual(
            (temporary.stat().st_ino, temporary.read_bytes()),
            (foreign[0], b"preserve replaced temporary"),
        )

    def test_new_transaction_expires_and_is_never_copyable(self):
        info = self.crashed("continue-scope", "committed-unrecorded")
        acknowledgement = canonical_identity(self.continuation(info))
        with apply._open_continuation_transaction(
            info.case.source,
            info.case.declaration,
            attempt=info.attempt,
            acknowledged_plan_identity=acknowledgement,
            state_root=info.case.state,
            require_declaration_current=info.case.guard,
        ) as transaction:
            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(TypeError):
                    operation(transaction)
            transaction.complete()
            with self.assertRaisesRegex(ValueError, "continuation-already-completed"):
                transaction.complete()
        with self.assertRaisesRegex(ValueError, "continuation-transaction-ended"):
            transaction.require_current()

    def test_journal_interruption_precedes_output_mutation_and_can_retry(self):
        info = self.crashed("continue-before-reserved-record", "pending")
        acknowledgement = canonical_identity(self.continuation(info))
        actual = apply.initial_html_tree_journal

        @contextmanager
        def interrupt(*args, **options):
            with actual(*args, **options) as (append, current):

                def refuse(phase, data):
                    if phase == "output-reserved":
                        raise InterruptedError("before reserved record")
                    append(phase, data)

                yield refuse, current

        with (
            patch.object(apply, "initial_html_tree_journal", interrupt),
            self.assertRaises(InterruptedError),
        ):
            self.continue_recovery(info, acknowledgement)
        self.assertFalse(info.case.index.exists())
        previous = [
            p
            for p in (info.journal.parent / "recoveries").iterdir()
            if p.name != info.attempt
        ]
        self.assertEqual(len(previous), 1)
        frozen = self.snapshot(previous[0])
        result = self.continue_recovery(info, acknowledgement)
        self.assertTrue(result["published"])
        self.assertEqual(self.snapshot(previous[0]), frozen)

    def test_unsafe_retained_intent_refuses_before_index_change(self):
        info = self.crashed("continue-history-intent", "pending")
        previous = info.journal.parent / "recoveries" / ("b" * 32)
        previous.mkdir(mode=0o700)
        intent = previous / "intent.json"
        intent.write_bytes(b"preserve foreign intent")
        intent.chmod(0o644)
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "foreign-recovery-attempt-member"):
            self.continue_recovery(info)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_history_intent_allowance_is_charged_before_reserving_new_attempt(self):
        info = self.crashed("continue-history-budget", "pending")
        parent = info.journal.parent / "recoveries"
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "attempt-storage-policy-exceeded"):
            history._attempt(
                parent,
                maximum_bytes=2 * history.JOURNAL_STORAGE_RESERVATION,
                require_current=info.case.guard,
                new_intent_bytes=65536,
            )
        self.assertEqual(self.snapshot(info.case.source.parent), before)
