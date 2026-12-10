"""Fresh acknowledged recovery and actual filesystem collision controls."""

import copy
import hashlib
import json
import os
import pickle
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import ValidationError

from literate_ai.adapters import html_tree_recovery_apply as apply
from literate_ai.adapters import html_tree_recovery_index as index_owner
from literate_ai.cli import render_tree as cli
from literate_ai.contracts import canonical_identity
from literate_ai.contracts.blobs import BlobRef
from tests.support import fixtures_html_tree_recovery_apply as _shared_fixtures
from tests.support.fixtures_test_cli_component_locks import _run


@unittest.skipUnless(os.name == "posix", "recovery publication requires POSIX")
class HtmlTreeRecoveryApplyTests(_shared_fixtures.HtmlTreeRecoveryApplyFixtures):
    def test_public_recovery_publishes_both_states_and_expires_actual_index_handles(
        self,
    ):
        for moved in (False, True):
            info = self.interrupted(
                "recover-moved" if moved else "recover-staged", moved=moved
            )
            plan = self.plan(info)
            original = {
                p: (
                    p.stat().st_ino,
                    p.stat().st_mtime_ns,
                    p.stat().st_ctime_ns,
                    p.read_bytes(),
                )
                for p in [info.journal.parent / "intent.json", *info.journal.iterdir()]
            }
            actual = apply._observe_owned_recovery_index
            handles = []

            @contextmanager
            def observe(*args, _actual=actual, _handles=handles, **options):
                with _actual(*args, **options) as value:
                    _handles.append(value)
                    for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                        with self.assertRaises(TypeError):
                            operation(value)
                    yield value

            arguments = [
                "render",
                "tree",
                "--root",
                str(info.case.source),
                "--declaration",
                str(info.case.source.parent / "declaration.json"),
                "--recover",
                "--ack-plan",
                canonical_identity(plan).uri,
                "--json",
            ]
            with (
                patch.object(
                    cli,
                    "resolve_user_paths",
                    return_value=SimpleNamespace(state_root=info.case.state),
                ),
                patch.object(apply, "_observe_owned_recovery_index", observe),
            ):
                status, result, error = _run(arguments)
            self.assertEqual(status, 0, (result, error))
            body = result["result"]
            self.validator().validate(body)
            publication = body["publication"]
            self.assertTrue(publication["current_state_verified"])
            self.assertEqual(
                publication["generation_manifest"], info.data["generation_manifest"]
            )
            self.assertEqual(
                publication["index_identity"],
                "sha256:" + hashlib.sha256(info.case.index.read_bytes()).hexdigest(),
            )
            for path, before in original.items():
                self.assertEqual(
                    (
                        path.stat().st_ino,
                        path.stat().st_mtime_ns,
                        path.stat().st_ctime_ns,
                        path.read_bytes(),
                    ),
                    before,
                )
            self.assertEqual(len(handles), 2)
            for handle in handles:
                with self.assertRaisesRegex(ValueError, "observation-ended"):
                    handle.require_current()
            paths = sorted(
                (
                    info.journal.parent
                    / "recoveries"
                    / publication["recovery_attempt"]
                    / "journal"
                ).glob("*.json")
            )
            self.assertEqual(len(paths), 4)
            staged = json.loads(paths[2].read_bytes())["data"]
            self.assertEqual(
                staged["index"]["node"][:2],
                [info.case.index.stat().st_dev, info.case.index.stat().st_ino],
            )
            self.assertEqual(json.loads(paths[-1].read_bytes())["data"], publication)
            forged = json.loads(json.dumps(body))
            forged["publication"]["original_journal_preserved"] = False
            with self.assertRaises(ValidationError):
                self.validator().validate(forged)
            with patch.object(
                cli,
                "resolve_user_paths",
                return_value=SimpleNamespace(state_root=info.case.state),
            ):
                status, checked, error = _run(
                    [
                        "render",
                        "tree",
                        "--root",
                        str(info.case.source),
                        "--declaration",
                        str(info.case.source.parent / "declaration.json"),
                        "--check",
                        "--json",
                    ]
                )
            self.assertEqual(status, 0, (checked, error))

    def test_wrong_acknowledgement_and_changed_source_never_reserve_attempts(self):
        info = self.interrupted("wrong-ack")
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "acknowledgement-mismatch"):
            self.recover(info, acknowledgement=canonical_identity("foreign plan"))
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        old = canonical_identity(self.plan(info))
        (info.case.source / "payload.txt").write_bytes(b"preserve source drift")
        before = self.snapshot(info.case.source.parent)
        with self.assertRaisesRegex(ValueError, "recovery-source-stale"):
            self.recover(info, acknowledgement=old)
        self.assertEqual(self.snapshot(info.case.source.parent), before)

    def test_atomic_index_collision_preserves_foreign_destination(self):
        info = self.interrupted("index-race")
        actual = os.link
        foreign = []

        def race(source, target, **options):
            if target == info.case.index:
                with info.case.index.open("xb") as stream:
                    stream.write(b"preserve foreign index")
                foreign.append(info.case.index.stat().st_ino)
            return actual(source, target, **options)

        with patch.object(os, "link", race), self.assertRaises(FileExistsError):
            self.recover(info)
        self.assertEqual(
            (info.case.index.stat().st_ino, info.case.index.read_bytes()),
            (foreign[0], b"preserve foreign index"),
        )

    def test_foreign_equal_byte_index_after_commit_never_reports_success(self):
        info = self.interrupted("committed-foreign-index")
        actual = apply.publish_html
        foreign = []

        def replace_after(*args, **options):
            result = actual(*args, **options)
            replacement = info.case.source.parent / "foreign-index"
            replacement.write_bytes(info.case.index.read_bytes())
            replacement.chmod(0o600)
            foreign.append((replacement.stat().st_ino, replacement.read_bytes()))
            os.replace(replacement, info.case.index)
            return result

        with (
            patch.object(apply, "publish_html", replace_after),
            self.assertRaisesRegex(ValueError, "index-custody-changed"),
        ):
            self.recover(info)
        self.assertEqual(
            (info.case.index.stat().st_ino, info.case.index.read_bytes()), foreign[0]
        )

    def test_source_change_at_precommit_is_preserved_without_index(self):
        info = self.interrupted("precommit-source")
        actual = apply.publish_html

        def change_before(*args, **options):
            current = options["revalidate"]

            def changed():
                (info.case.source / "payload.txt").write_bytes(
                    b"preserve precommit source"
                )
                current()

            options["revalidate"] = changed
            return actual(*args, **options)

        with (
            patch.object(apply, "publish_html", change_before),
            self.assertRaisesRegex(ValueError, "recovery-source-stale"),
        ):
            self.recover(info)
        self.assertFalse(info.case.index.exists())
        self.assertEqual(
            (info.case.source / "payload.txt").read_bytes(),
            b"preserve precommit source",
        )

    def test_generation_mutation_after_owned_move_refuses_and_preserves_bytes(self):
        info = self.interrupted("postmove-generation")
        actual = apply.publish_directory_between_owned_parents_exclusive
        changed = []

        def move_then_edit(source, destination, **options):
            result = actual(source, destination, **options)
            path = next(destination.glob("*.html"))
            path.write_bytes(b"preserve changed generation")
            changed.append(path)
            return result

        with (
            patch.object(
                apply,
                "publish_directory_between_owned_parents_exclusive",
                move_then_edit,
            ),
            self.assertRaisesRegex(ValueError, "original-restart-file-differs"),
        ):
            self.recover(info)
        self.assertFalse(info.case.index.exists())
        self.assertEqual(changed[0].read_bytes(), b"preserve changed generation")

    def test_preindex_interruption_can_retry_with_fresh_plan_without_reopening_attempt(
        self,
    ):
        info = self.interrupted("retry-before-index")
        acknowledgement = canonical_identity(self.plan(info))
        with patch.object(
            apply, "publish_html", side_effect=InterruptedError("before index staging")
        ):
            with self.assertRaises(InterruptedError):
                self.recover(info, acknowledgement=acknowledgement)
        self.assertFalse(info.case.index.exists())
        previous = list((info.journal.parent / "recoveries").glob("*/journal/*.json"))
        self.assertEqual(len(previous), 2)
        before = {
            p: (
                p.stat().st_ino,
                p.stat().st_mtime_ns,
                p.stat().st_ctime_ns,
                p.read_bytes(),
            )
            for p in previous
        }
        renewed = canonical_identity(self.plan(info))
        self.assertNotEqual(renewed, acknowledgement)
        result = self.recover(info, acknowledgement=renewed)
        self.assertTrue(result["published"])
        for path, expected in before.items():
            self.assertEqual(
                (
                    path.stat().st_ino,
                    path.stat().st_mtime_ns,
                    path.stat().st_ctime_ns,
                    path.read_bytes(),
                ),
                expected,
            )
        self.assertEqual(len(list((info.journal.parent / "recoveries").iterdir())), 2)

    def test_attempt_limit_refuses_before_output_mutation_and_preserves_history(self):
        info = self.interrupted("attempt-cap")
        attempts = info.journal.parent / "recoveries"
        attempts.mkdir(mode=0o700)
        for number in range(apply.MAX_RECOVERY_ATTEMPTS):
            (attempts / f"{number:032x}").mkdir(mode=0o700)
        before = self.snapshot(info.case.source)
        with self.assertRaisesRegex(ValueError, "attempt-storage-policy-exceeded"):
            self.recover(info)
        self.assertEqual(self.snapshot(info.case.source), before)
        self.assertEqual(len(list(attempts.iterdir())), apply.MAX_RECOVERY_ATTEMPTS)
        self.assertFalse(info.case.index.exists())

    def test_foreign_attempt_membership_refuses_after_first_unexpected_entry(self):
        info = self.interrupted("bounded-attempt-members")
        parent = info.journal.parent / "recoveries"
        parent.mkdir(mode=0o700)
        previous = parent / ("a" * 32)
        previous.mkdir(mode=0o700)
        for name in ("foreign-a", "foreign-b"):
            (previous / name).write_bytes(b"preserve")
        actual = os.scandir
        reads = []

        class Entries:
            def __init__(self, iterator):
                self.iterator = iterator

            def __enter__(self):
                self.iterator.__enter__()
                return self

            def __iter__(self):
                return self

            def __next__(self):
                if reads:
                    raise AssertionError(
                        "foreign membership enumerated past first refusal"
                    )
                value = next(self.iterator)
                reads.append(value.name)
                return value

            def __exit__(self, *arguments):
                return self.iterator.__exit__(*arguments)

        def bounded(path):
            iterator = actual(path)
            return (
                Entries(iterator)
                if path == previous or path == str(previous)
                else iterator
            )

        with patch.object(os, "scandir", bounded):
            with self.assertRaisesRegex(ValueError, "foreign-recovery-attempt-member"):
                self.recover(info)
        self.assertEqual(len(reads), 1)
        self.assertEqual((previous / "foreign-a").read_bytes(), b"preserve")
        self.assertEqual((previous / "foreign-b").read_bytes(), b"preserve")
        self.assertFalse(info.case.index.exists())

    def test_metadata_only_initial_render_never_retains_source_payload(self):
        info = self.interrupted("metadata-only")
        payload = info.case.source / "payload.txt"
        reference = BlobRef(
            hashlib.sha256(payload.read_bytes()).hexdigest(), payload.stat().st_size
        )
        self.assertFalse(info.store.contains(reference))

    def test_recovery_requires_acknowledgement_and_saved_index_data_is_not_a_handle(
        self,
    ):
        info = self.interrupted("recover-no-ack")
        before = self.snapshot(info.case.source.parent)
        with patch.object(
            cli,
            "resolve_user_paths",
            return_value=SimpleNamespace(state_root=info.case.state),
        ):
            status, result, _error = _run(
                [
                    "render",
                    "tree",
                    "--root",
                    str(info.case.source),
                    "--declaration",
                    str(info.case.source.parent / "declaration.json"),
                    "--recover",
                    "--json",
                ]
            )
        self.assertNotEqual(status, 0, result)
        self.assertEqual(self.snapshot(info.case.source.parent), before)
        with self.assertRaisesRegex(ValueError, "observation-ended"):
            index_owner._require_recovery_index_selection(
                {"node": [1, 2, 3]}, info.case.source, info.request
            )
