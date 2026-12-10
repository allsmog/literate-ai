"""Actual abrupt exits reopen only the durably recorded native cleanup nodes."""

import copy
import hashlib
import json
import os
import pickle
import traceback
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource

from literate_ai.adapters import html_tree_cleanup_observation as cleanup
from literate_ai.adapters import html_tree_cleanup_replay_apply as replay_apply
from literate_ai.adapters import html_tree_cleanup_replay_status as replay_status
from literate_ai.adapters import html_tree_continuation_apply as apply
from literate_ai.adapters import html_tree_continuation_status as observation
from literate_ai.adapters import html_tree_recovery_apply as recovery_apply
from literate_ai.adapters import html_tree_recovery_plan as planning
from literate_ai.cli import render_tree as cli
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from literate_ai.schema_catalog import schema_catalog_root
from tests.support import fixtures_html_tree_continuation_status as fixtures
from tests.support.fixtures_test_cli_component_locks import _run


@unittest.skipUnless(os.name == "posix", "cleanup reopening requires native custody")
class HtmlTreeCleanupObservationTests(unittest.TestCase):
    setUp = fixtures.HtmlTreeContinuationStatusFixtures.setUp
    case = fixtures.HtmlTreeContinuationStatusFixtures.case
    publish = fixtures.HtmlTreeContinuationStatusFixtures.publish
    recorded = fixtures.HtmlTreeContinuationStatusFixtures.recorded
    interrupted = fixtures.HtmlTreeContinuationStatusFixtures.interrupted
    snapshot = fixtures.HtmlTreeContinuationStatusFixtures.snapshot
    files = fixtures.HtmlTreeContinuationStatusFixtures.files
    plan = fixtures.HtmlTreeContinuationStatusFixtures.plan
    recover = fixtures.HtmlTreeContinuationStatusFixtures.recover
    crashed = fixtures.HtmlTreeContinuationStatusFixtures.crashed
    continuation = fixtures.HtmlTreeContinuationStatusFixtures.continuation
    continue_recovery = fixtures.HtmlTreeContinuationStatusFixtures.continue_recovery
    observe = fixtures.HtmlTreeContinuationStatusFixtures.observe

    def interrupted_cleanup(self, name, state):
        info = self.crashed(name, "pending")
        acknowledgement = canonical_identity(self.continuation(info))
        process = os.fork()
        if process == 0:
            try:
                rename, unlink, rmdir, journal = (
                    apply._native_rename,
                    os.unlink,
                    os.rmdir,
                    apply.initial_html_tree_journal,
                )

                def move(*args):
                    if state == "before-move":
                        os._exit(73)
                    result = rename(*args)
                    if state == "with-file":
                        os._exit(73)
                    return result

                def remove(path, **options):
                    result = unlink(path, **options)
                    if state == "empty" and path == "index" and "dir_fd" in options:
                        os._exit(73)
                    return result

                def remove_directory(path, **options):
                    result = rmdir(path, **options)
                    if state == "absent" and str(path).startswith(
                        ".litai-html-cleanup-"
                    ):
                        os._exit(73)
                    return result

                @contextmanager
                def append_context(*args, **options):
                    with journal(*args, **options) as (append, current):

                        def write(phase, data):
                            if (
                                state == "unrecorded-directory"
                                and phase == "generation-staged"
                            ):
                                os._exit(73)
                            append(phase, data)

                        yield write, current

                with (
                    patch.object(apply, "_native_rename", move),
                    patch.object(os, "unlink", remove),
                    patch.object(os, "rmdir", remove_directory),
                    patch.object(apply, "initial_html_tree_journal", append_context),
                ):
                    self.continue_recovery(info, acknowledgement)
                os._exit(75)
            except BaseException:
                traceback.print_exc()
                os._exit(76)
        _, result = os.waitpid(process, 0)
        self.assertEqual(os.waitstatus_to_exitcode(result), 73)
        attempts = [
            p
            for p in (info.journal.parent / "recoveries").iterdir()
            if p.name != info.attempt
        ]
        self.assertEqual(len(attempts), 1)
        info.cleanup_attempt = attempts[0].name
        info.cleanup_path = (
            info.case.source
            / info.request.namespace_path
            / (".litai-html-cleanup-" + info.cleanup_attempt)
        )
        return info

    def assert_current(self, state, expected, index_state):
        info = self.interrupted_cleanup("observe-cleanup-" + state, state)
        before = self.snapshot(info.case.source.parent)
        result = self.observe(info, info.cleanup_attempt)
        self.assertEqual(result["index_state"], index_state)
        self.assertEqual(result["cleanup_observation"]["state"], expected)
        self.assertTrue(result["current_source_verified"])
        self.assertTrue(result["original_generation_files_verified"])
        self.assertTrue(result["original_index_inode_verified"])
        self.assertFalse(result["completed_record_verified"])
        self.assertFalse(result["writes_authorized"])
        self.assertFalse(result["cleanup_observation"]["grants_output_ownership"])
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        return info

    def test_before_move_empty_directory_and_both_original_links_reopen(self):
        self.assert_current("before-move", "empty", "linked")

    def test_quarantined_original_inode_reopens_after_actual_process_exit(self):
        info = self.assert_current("with-file", "with-file", "linked")
        self.assertEqual(
            (info.cleanup_path / "index").stat().st_ino, info.case.index.stat().st_ino
        )
        self.assertEqual(info.case.index.stat().st_nlink, 2)

    def test_empty_directory_after_unlink_reopens_without_cleanup(self):
        info = self.assert_current("empty", "empty", "committed-unrecorded")
        self.assertEqual(list(info.cleanup_path.iterdir()), [])
        self.assertEqual(info.case.index.stat().st_nlink, 1)

    def test_public_status_validates_cleanup_metadata_and_rejects_acknowledgement(self):
        info = self.interrupted_cleanup("observe-cleanup-public", "empty")
        before = self.snapshot(info.case.source.parent)
        arguments = [
            "render",
            "tree",
            "--root",
            str(info.case.source),
            "--declaration",
            str(info.case.source.parent / "declaration.json"),
            "--recovery-status",
            info.cleanup_attempt,
            "--json",
        ]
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
            validator = Draft202012Validator(
                {"$ref": "literate-ai/retained-tree-html-recovery-status-result@1"},
                registry=registry,
            )
            validator.validate(body["result"])
            forged = copy.deepcopy(body["result"])
            forged["observation"]["cleanup_observation"]["grants_output_ownership"] = (
                True
            )
            with self.assertRaises(ValidationError):
                validator.validate(forged)
            code, body, error = _run(
                [*arguments, "--ack-plan", info.case.acknowledgement.uri]
            )
            self.assertNotEqual(code, 0, (body, error))
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_unrecorded_cleanup_directory_is_not_adopted_from_its_name(self):
        info = self.interrupted_cleanup(
            "observe-unrecorded-cleanup", "unrecorded-directory"
        )
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "foreign-restart-output-member"):
            self.observe(info, info.cleanup_attempt)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_equal_membership_foreign_directory_preserves_both_directories(self):
        info = self.interrupted_cleanup("observe-foreign-cleanup-dir", "before-move")
        retained = info.case.source.parent / "preserve-original-cleanup"
        os.rename(info.cleanup_path, retained)
        info.cleanup_path.mkdir(mode=0o700)
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "original-cleanup-directory-differs"):
            self.observe(info, info.cleanup_attempt)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_equal_byte_foreign_quarantine_file_is_not_adopted(self):
        info = self.interrupted_cleanup("observe-foreign-cleanup-file", "with-file")
        replacement = info.case.source.parent / "foreign-index"
        replacement.write_bytes(info.case.index.read_bytes())
        replacement.chmod(0o600)
        inode = replacement.stat().st_ino
        os.replace(replacement, info.cleanup_path / "index")
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "recorded-recovery-index-differs"):
            self.observe(info, info.cleanup_attempt)
        self.assertEqual((info.cleanup_path / "index").stat().st_ino, inode)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_foreign_cleanup_member_refuses_without_enumerating_unbounded_members(self):
        info = self.interrupted_cleanup("observe-foreign-cleanup-member", "empty")
        (info.cleanup_path / "foreign").write_bytes(b"preserve foreign member")
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "foreign-cleanup-member"):
            self.observe(info, info.cleanup_attempt)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_cleanup_context_expires_cannot_be_copied_and_returns_only_copies(self):
        info = self.interrupted_cleanup("observe-cleanup-context", "with-file")
        actual = observation._observe_recorded_html_tree_cleanup
        captured = []

        @contextmanager
        def observe(*args, **options):
            with actual(*args, **options) as value:
                captured.append(value)
                for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                    with self.assertRaises(TypeError):
                        operation(value)
                data = value.to_dict()
                data["node"][0] = 0
                self.assertNotEqual(value.to_dict(), data)
                yield value

        with patch.object(observation, "_observe_recorded_html_tree_cleanup", observe):
            self.observe(info, info.cleanup_attempt)
        self.assertEqual(len(captured), 1)
        with self.assertRaisesRegex(ValueError, "cleanup-observation-ended"):
            captured[0].require_current()
        with self.assertRaisesRegex(ValueError, "cleanup-observation-ended"):
            cleanup._cleanup_selection(
                {}, info.case.source, info.request, info.case.source / "index"
            )

    def replay(self, info, attempt=None):
        return planning.plan_html_tree_recovery(
            info.case.source,
            info.case.declaration,
            recovery_attempt=info.cleanup_attempt if attempt is None else attempt,
            state_root=info.case.state,
            require_declaration_current=info.case.guard,
        )

    def replay_validator(
        self, resource="literate-ai/retained-tree-html-cleanup-replay-plan-result@1"
    ):
        documents = [
            json.loads(p.read_bytes())
            for version in ("v1", "v2")
            for p in schema_catalog_root(version).glob("*.schema.json")
        ]
        registry = Registry().with_resources(
            (d["$id"], Resource.from_contents(d)) for d in documents
        )
        return Draft202012Validator(
            {"$ref": resource},
            registry=registry,
        )

    def test_public_before_move_plan_binds_both_histories_and_authorizes_no_write(self):
        info = self.interrupted_cleanup("replay-plan-public", "before-move")
        before = self.snapshot(info.case.source.parent)
        argv = [
            "render",
            "tree",
            "--root",
            str(info.case.source),
            "--declaration",
            str(info.case.source.parent / "declaration.json"),
            "--recovery-plan",
            "--attempt",
            info.cleanup_attempt,
            "--json",
        ]
        with patch.object(
            cli,
            "resolve_user_paths",
            return_value=SimpleNamespace(state_root=info.case.state),
        ):
            code, body, error = _run(argv)
        self.assertEqual(code, 0, (body, error))
        result = body["result"]
        plan = result["plan"]
        self.replay_validator().validate(result)
        self.assertEqual(result["plan_identity"], canonical_identity(plan).uri)
        self.assertEqual(
            plan["steps"],
            [
                "move-exact-temporary-to-recorded-cleanup",
                "remove-exact-quarantined-link",
                "remove-exact-empty-cleanup-directory",
                "verify-current-source-and-index",
                "record-recovery-completion",
            ],
        )
        self.assertEqual(plan["bootstrap_recovery_attempt"], info.attempt)
        self.assertEqual(plan["recovery_attempt"], info.cleanup_attempt)
        intent = (
            info.journal.parent / "recoveries" / info.cleanup_attempt / "intent.json"
        )
        self.assertEqual(
            plan["recovery_intent"]["identity"],
            canonical_identity(json.loads(intent.read_bytes())).uri,
        )
        self.assertEqual(len(plan["recovery_journal_record_identities"]), 3)
        self.assertEqual(len(plan["bootstrap_recovery_journal_record_identities"]), 3)
        self.assertFalse(plan["writes_authorized"])
        self.assertTrue(plan["requires_acknowledgement"])
        forged = copy.deepcopy(result)
        forged["plan"]["cleanup_observation"]["grants_output_ownership"] = True
        with self.assertRaises(ValidationError):
            self.replay_validator().validate(forged)
        with self.assertRaisesRegex(ValueError, "cleanup-replay-apply-unavailable"):
            apply.apply_html_tree_continuation(
                info.case.source,
                info.case.declaration,
                attempt=info.cleanup_attempt,
                acknowledged_plan_identity=canonical_identity(plan),
                state_root=info.case.state,
                require_declaration_current=info.case.guard,
            )
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def apply_replay(self, info, acknowledgement, attempt=None):
        return recovery_apply.apply_html_tree_recovery(
            info.case.source,
            info.case.declaration,
            recovery_attempt=info.cleanup_attempt if attempt is None else attempt,
            acknowledged_plan_identity=acknowledgement,
            state_root=info.case.state,
            require_declaration_current=info.case.guard,
        )

    def assert_replay_completed(self, state, *, public=False):
        info = self.interrupted_cleanup("apply-cleanup-" + state, state)
        plan = self.replay(info)
        acknowledgement = canonical_identity(plan)
        frozen = {
            p: (
                p.stat().st_ino,
                p.stat().st_mtime_ns,
                p.stat().st_ctime_ns,
                p.read_bytes(),
            )
            for p in info.journal.parent.rglob("*")
            if p.is_file()
        }
        original_index = info.case.index.stat()
        original_bytes = info.case.index.read_bytes()
        source_before = self.snapshot(info.case.source)
        if public:
            with patch.object(
                cli,
                "resolve_user_paths",
                return_value=SimpleNamespace(state_root=info.case.state),
            ):
                code, body, error = _run(
                    [
                        "render",
                        "tree",
                        "--root",
                        str(info.case.source),
                        "--declaration",
                        str(info.case.source.parent / "declaration.json"),
                        "--recover",
                        "--attempt",
                        info.cleanup_attempt,
                        "--ack-plan",
                        acknowledgement.uri,
                        "--json",
                    ]
                )
            self.assertEqual(code, 0, (body, error))
            result = body["result"]
            self.replay_validator(
                "literate-ai/retained-tree-html-cleanup-replay-apply-result@1"
            ).validate(result)
            result = result["publication"]
        else:
            result = self.apply_replay(info, acknowledgement)
        self.replay_validator(
            "literate-ai/retained-tree-html-cleanup-replay-result@1"
        ).validate(result)
        self.assertTrue(result["published"])
        self.assertTrue(result["cleanup_replayed"])
        self.assertTrue(result["cleanup_removed"])
        self.assertEqual(result["plan_identity"], acknowledgement.uri)
        self.assertEqual(result["previous_recovery_attempt"], info.cleanup_attempt)
        self.assertEqual(result["bootstrap_recovery_attempt"], info.attempt)
        self.assertNotIn(
            result["recovery_attempt"], (info.attempt, info.cleanup_attempt)
        )
        self.assertEqual(info.case.index.stat().st_ino, original_index.st_ino)
        self.assertEqual(info.case.index.stat().st_nlink, 1)
        self.assertEqual(info.case.index.read_bytes(), original_bytes)
        self.assertFalse(info.cleanup_path.exists())
        self.assertFalse(
            (info.case.namespace / plan["index_observation"]["temporary_name"]).exists()
        )
        if state == "absent":
            self.assertEqual(self.snapshot(info.case.source), source_before)
        for p, signature in frozen.items():
            self.assertEqual(
                (
                    p.stat().st_ino,
                    p.stat().st_mtime_ns,
                    p.stat().st_ctime_ns,
                    p.read_bytes(),
                ),
                signature,
                p,
            )
        fresh = info.journal.parent / "recoveries" / result["recovery_attempt"]
        self.assertEqual(json.loads((fresh / "intent.json").read_bytes()), plan)
        self.assertEqual(
            json.loads((fresh / "journal" / "0000.json").read_bytes())["data"][
                "operation"
            ],
            "replay-cleanup",
        )
        self.assertEqual(
            json.loads((fresh / "journal" / "0003.json").read_bytes())["data"],
            result,
        )
        self.assertFalse(apply._TRANSACTIONS)
        return info, result

    def test_replay_before_move_uses_the_original_recorded_directory(self):
        self.assert_replay_completed("before-move")

    def test_public_replay_unlinks_only_the_quarantined_original_inode(self):
        self.assert_replay_completed("with-file", public=True)

    def test_replay_empty_directory_preserves_the_single_link_index(self):
        self.assert_replay_completed("empty")

    def test_replay_absent_directory_changes_no_source_or_output_node(self):
        self.assert_replay_completed("absent")

    def test_wrong_or_stale_cleanup_acknowledgement_reserves_nothing(self):
        info = self.interrupted_cleanup("apply-cleanup-stale", "before-move")
        acknowledgement = canonical_identity(self.replay(info))
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "acknowledgement-mismatch"):
            self.apply_replay(info, canonical_identity("wrong replay"))
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        marker = info.cleanup_path / "changed-directory-metadata"
        marker.write_bytes(b"preserve changed current metadata")
        marker.unlink()
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "acknowledgement-mismatch"):
            self.apply_replay(info, acknowledgement)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_replay_foreign_move_is_restored_without_deleting_either_inode(self):
        info = self.interrupted_cleanup("apply-cleanup-foreign", "before-move")
        plan = self.replay(info)
        temporary = info.case.namespace / plan["index_observation"]["temporary_name"]
        preserved = info.case.source.parent / "preserve-original-index-link"
        actual = replay_apply._native_rename
        calls = []

        def replace_then_move(*args):
            if not calls:
                calls.append(True)
                os.rename(temporary, preserved)
                temporary.write_bytes(b"preserve foreign replacement")
            return actual(*args)

        with patch.object(replay_apply, "_native_rename", replace_then_move):
            with self.assertRaisesRegex(
                ValueError, "cleanup-replay-temporary-replaced"
            ):
                self.apply_replay(info, canonical_identity(plan))
        self.assertEqual(temporary.read_bytes(), b"preserve foreign replacement")
        self.assertEqual(preserved.stat().st_ino, info.case.index.stat().st_ino)
        self.assertTrue(info.cleanup_path.is_dir())
        self.assertEqual(list(info.cleanup_path.iterdir()), [])
        self.assertFalse(apply._TRANSACTIONS)

    def test_replay_source_closing_refusal_cannot_issue_a_writable_transaction(self):
        info = self.interrupted_cleanup("apply-cleanup-close", "with-file")
        acknowledgement = canonical_identity(self.replay(info))
        before = self.snapshot(info.case.source)
        actual = apply._observe_html_tree_continuation_candidate
        calls = []

        @contextmanager
        def refuse_candidate_close(*args, **options):
            with actual(*args, **options) as candidate:
                calls.append(True)
                yield candidate
                self.assertFalse(apply._TRANSACTIONS)
                raise ValueError("html.tree.test-replay-source-closing-refused")

        with patch.object(
            apply, "_observe_html_tree_continuation_candidate", refuse_candidate_close
        ):
            with self.assertRaisesRegex(ValueError, "replay-source-closing-refused"):
                self.apply_replay(info, acknowledgement)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.snapshot(info.case.source), before)
        self.assertFalse(apply._TRANSACTIONS)

    def test_replay_journal_interruption_preserves_output_and_finite_history(self):
        info = self.interrupted_cleanup("apply-cleanup-interrupt", "empty")
        acknowledgement = canonical_identity(self.replay(info))
        before = self.snapshot(info.case.source)
        actual = apply.initial_html_tree_journal

        @contextmanager
        def interrupt_stage(*args, **options):
            with actual(*args, **options) as (append, current):

                def write(phase, data):
                    append(phase, data)
                    if phase == "generation-staged":
                        raise InterruptedError("new cleanup journal retained")

                yield write, current

        with patch.object(apply, "initial_html_tree_journal", interrupt_stage):
            with self.assertRaisesRegex(
                InterruptedError, "new cleanup journal retained"
            ):
                self.apply_replay(info, acknowledgement)
        self.assertEqual(self.snapshot(info.case.source), before)
        self.assertFalse(apply._TRANSACTIONS)
        attempts = info.journal.parent / "recoveries"
        interrupted = [
            p
            for p in attempts.iterdir()
            if p.name not in (info.attempt, info.cleanup_attempt)
        ]
        self.assertEqual(len(interrupted), 1)
        journal = interrupted[0] / "journal"
        self.assertEqual(
            {p.name for p in journal.iterdir()},
            {"0000.json", "0001.json", "0002.json"},
        )
        retained = self.snapshot(interrupted[0])
        for number in range(16):
            if len(list(attempts.iterdir())) == recovery_apply.MAX_RECOVERY_ATTEMPTS:
                break
            (attempts / f"{number:032x}").mkdir(mode=0o700)
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(
            ValueError, "recovery-attempt-storage-policy-exceeded"
        ):
            self.apply_replay(info, acknowledgement)
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        self.assertEqual(self.snapshot(interrupted[0]), retained)

    def test_quarantined_file_plan_removes_only_that_original_link(self):
        info = self.interrupted_cleanup("replay-plan-file", "with-file")
        before = self.snapshot(info.case.source.parent)
        plan = self.replay(info)
        self.assertEqual(
            plan["steps"],
            [
                "remove-exact-quarantined-link",
                "remove-exact-empty-cleanup-directory",
                "verify-current-source-and-index",
                "record-recovery-completion",
            ],
        )
        self.assertEqual(plan["cleanup_observation"]["state"], "with-file")
        self.assertEqual(plan["index_observation"]["link_count"], 2)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_after_unlink_plan_binds_current_empty_directory_signature(self):
        info = self.interrupted_cleanup("replay-plan-empty", "empty")
        before = self.snapshot(info.case.source.parent)
        plan = self.replay(info)
        self.assertEqual(
            plan["steps"],
            [
                "remove-exact-empty-cleanup-directory",
                "verify-current-source-and-index",
                "record-recovery-completion",
            ],
        )
        self.assertEqual(plan["index_observation"]["link_count"], 1)
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        marker = info.cleanup_path / "temporary-foreign-member"
        marker.write_bytes(b"changed directory metadata")
        marker.unlink()
        revised = self.replay(info)
        self.assertNotEqual(
            plan["cleanup_observation"]["directory_signature"],
            revised["cleanup_observation"]["directory_signature"],
        )
        self.assertNotEqual(canonical_identity(plan), canonical_identity(revised))

    def test_after_directory_removal_plan_requires_only_verification_and_record(self):
        info = self.interrupted_cleanup("replay-plan-absent", "absent")
        before = self.snapshot(info.case.source.parent)
        plan = self.replay(info)
        self.assertEqual(
            plan["steps"],
            ["verify-current-source-and-index", "record-recovery-completion"],
        )
        self.assertEqual(plan["index_observation"]["link_count"], 1)
        self.assertEqual(plan["cleanup_observation"]["state"], "absent")
        self.assertIsNone(plan["cleanup_observation"]["directory_signature"])
        self.replay_validator().validate(
            {
                "schema": "literate-ai/retained-tree-html-cleanup-replay-plan-result@1",
                "status": "planned",
                "plan_identity": canonical_identity(plan).uri,
                "plan": plan,
            }
        )
        self.assertFalse(info.cleanup_path.exists())
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def read_replay_in_child(self, info, attempt):
        reader, writer = os.pipe()
        process = os.fork()
        if process == 0:
            os.close(reader)
            try:
                raw = canonical_json_bytes(self.observe(info, attempt))
                self.assertLessEqual(len(raw), 4096)
                self.assertEqual(os.write(writer, raw), len(raw))
                os.close(writer)
                os._exit(0)
            except BaseException:
                traceback.print_exc()
                os._exit(76)
        os.close(writer)
        raw = b""
        try:
            while block := os.read(reader, 4096):
                raw += block
                self.assertLessEqual(len(raw), 4096)
        finally:
            os.close(reader)
        _, result = os.waitpid(process, 0)
        self.assertEqual(os.waitstatus_to_exitcode(result), 0)
        return json.loads(raw)

    def test_completed_replay_reopens_in_fresh_process_and_rejects_copied_intent(self):
        info, publication = self.assert_replay_completed("with-file")
        attempt = publication["recovery_attempt"]
        before = self.snapshot(info.case.source.parent)
        result = self.read_replay_in_child(info, attempt)
        self.assertTrue(result["completed_record_verified"])
        self.assertEqual(result["index_state"], "committed")
        self.assertEqual(result["cleanup_observation"]["state"], "absent")
        self.assertFalse(result["writes_authorized"])
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        with patch.object(
            cli,
            "resolve_user_paths",
            return_value=SimpleNamespace(state_root=info.case.state),
        ):
            code, body, error = _run(
                [
                    "render",
                    "tree",
                    "--root",
                    str(info.case.source),
                    "--declaration",
                    str(info.case.source.parent / "declaration.json"),
                    "--recovery-status",
                    attempt,
                    "--json",
                ]
            )
        self.assertEqual(code, 0, (body, error))
        self.replay_validator(
            "literate-ai/retained-tree-html-recovery-status-result@1"
        ).validate(body["result"])
        with self.assertRaisesRegex(ValueError, "recovery-already-recorded"):
            self.replay(info, attempt)

        # Constrain the real factory's supplied budget so it can charge/read its
        # selected record but cannot open another ancestor intent.
        actual = replay_status._cleanup_replay_status_index_factory

        @contextmanager
        def constrain_budget(**options):
            options["available_memory_bytes"] = (
                observation.CONTINUATION_STATUS_MEMORY_RESERVATION
                + replay_status._FROZEN_MEMORY
                + 1
            )
            with actual(**options) as result:
                yield result

        with (
            patch.object(
                replay_status, "_cleanup_replay_status_index_factory", constrain_budget
            ),
            patch.object(
                replay_status,
                "_peek_intent",
                side_effect=AssertionError("ancestor read before budget"),
            ),
            self.assertRaisesRegex(ValueError, "history-budget-exceeded"),
        ):
            self.observe(info, attempt)
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        intent = info.journal.parent / "recoveries" / attempt / "intent.json"
        preserved = info.case.source.parent / "preserved-original-replay-intent"
        raw = intent.read_bytes()
        os.rename(intent, preserved)
        intent.write_bytes(raw)
        intent.chmod(0o600)
        before = self.snapshot(info.case.source.parent)
        with self.assertRaises(ValueError):
            self.observe(info, attempt)
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        self.assertEqual(preserved.read_bytes(), raw)

    def crash_replay(self, info, phase):
        acknowledgement = canonical_identity(self.replay(info))
        attempts = info.journal.parent / "recoveries"
        previous = {p.name for p in attempts.iterdir()}
        process = os.fork()
        if process == 0:
            try:
                journal, rename = (
                    apply.initial_html_tree_journal,
                    replay_apply._native_rename,
                )

                @contextmanager
                def interrupt_journal(*args, **options):
                    with journal(*args, **options) as (append, current):
                        if phase == "prepared":
                            os._exit(74)

                        def write(record_phase, data):
                            if (
                                phase == "partial-reserved"
                                and record_phase == "output-reserved"
                            ):
                                native_write = os.write

                                def partial_write(fd, content):
                                    native_write(fd, content[:17])
                                    os.fsync(fd)
                                    os._exit(74)

                                with patch.object(os, "write", partial_write):
                                    append(record_phase, data)
                            append(record_phase, data)
                            if phase == record_phase:
                                os._exit(74)

                        yield write, current

                def move(*args):
                    result = rename(*args)
                    if phase == "quarantined":
                        os._exit(74)
                    return result

                with (
                    patch.object(apply, "initial_html_tree_journal", interrupt_journal),
                    patch.object(replay_apply, "_native_rename", move),
                ):
                    self.apply_replay(info, acknowledgement)
                os._exit(75)
            except BaseException:
                traceback.print_exc()
                os._exit(76)
        _, result = os.waitpid(process, 0)
        self.assertEqual(os.waitstatus_to_exitcode(result), 74)
        created = {p.name for p in attempts.iterdir()} - previous
        self.assertEqual(len(created), 1)
        return created.pop()

    def finish_replay_history(self, phase, records):
        info = self.interrupted_cleanup("new-replay-history-" + phase, "before-move")
        first = self.crash_replay(info, phase)
        before = self.snapshot(info.case.source.parent)
        status = self.observe(info, first)
        self.assertEqual(status["complete_records"], records)
        self.assertFalse(status["completed_record_verified"])
        if phase == "partial-reserved":
            self.assertEqual(status["incomplete_record"], "0001.json")
        plan = self.replay(info, first)
        self.assertEqual(plan["recovery_attempt"], first)
        self.assertEqual(plan["bootstrap_recovery_attempt"], info.attempt)
        self.replay_validator().validate(
            {
                "schema": "literate-ai/retained-tree-html-cleanup-replay-plan-result@1",
                "status": "planned",
                "plan_identity": canonical_identity(plan).uri,
                "plan": plan,
            }
        )
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        if phase == "partial-reserved":
            suffix = (
                info.journal.parent / "recoveries" / first / "journal" / "0001.json"
            )
            previous_plan = canonical_identity(plan)
            suffix.write_bytes(suffix.read_bytes() + b"0")
            before = self.snapshot(info.case.source.parent)
            with self.assertRaisesRegex(ValueError, "acknowledgement-mismatch"):
                self.apply_replay(info, previous_plan, first)
            self.assertEqual(self.snapshot(info.case.source.parent), before)
            plan = self.replay(info, first)
            self.assertNotEqual(canonical_identity(plan), previous_plan)
        result = self.apply_replay(info, canonical_identity(plan), first)
        self.assertEqual(result["previous_recovery_attempt"], first)
        self.assertEqual(result["bootstrap_recovery_attempt"], info.attempt)
        self.assertEqual(info.case.index.stat().st_nlink, 1)
        self.assertFalse(info.cleanup_path.exists())
        before = self.snapshot(info.case.source.parent)
        status = self.observe(info, result["recovery_attempt"])
        self.assertTrue(status["completed_record_verified"])
        self.assertEqual(status["index_state"], "committed")
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        return info, first, result["recovery_attempt"]

    def test_prepared_only_replay_can_be_selected_for_fresh_acknowledged_recovery(self):
        self.finish_replay_history("prepared", 1)

    def test_reserved_replay_can_be_selected_for_fresh_acknowledged_recovery(self):
        self.finish_replay_history("output-reserved", 2)

    def test_partial_replay_record_is_preserved_and_changes_the_exact_acknowledgement(
        self,
    ):
        self.finish_replay_history("partial-reserved", 1)

    def test_actual_replay_move_crash_repeats_through_new_history_and_refuses_cycle(
        self,
    ):
        info, first, second = self.finish_replay_history("quarantined", 3)
        directory = info.journal.parent / "recoveries" / first
        intent = directory / "intent.json"
        body = json.loads(intent.read_bytes())
        body["recovery_attempt"] = second
        intent.write_bytes(canonical_json_bytes(body))
        with apply.observe_initial_html_tree_intent(
            intent,
            require_current=lambda: None,
        ) as (retained, _current):
            signature = apply._local_identity_wire(retained.signature)
        previous = None
        for path in sorted((directory / "journal").iterdir()):
            row = json.loads(path.read_bytes())
            if row["sequence"] == 0:
                row["data"].update(
                    continuation_plan_identity=canonical_identity(body).uri,
                    previous_recovery_attempt=second,
                    intent_signature=signature,
                )
            row["previous"] = previous
            raw = canonical_json_bytes(row)
            path.write_bytes(raw)
            previous = "sha256:" + hashlib.sha256(raw).hexdigest()
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "history-cycle-or-limit"):
            self.observe(info, second)
        self.assertEqual(self.snapshot(info.case.source.parent), before)
