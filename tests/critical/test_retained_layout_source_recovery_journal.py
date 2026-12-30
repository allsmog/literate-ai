"""Actual bounded pre-effect source recovery journal publication and read-back."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai._filesystem import decode_stat_stamp, stat_identity_value
from literate_ai.adapters import retained_layout_source_recovery_journal as journals
from literate_ai.contracts.identity import canonical_identity
from tests.critical import test_retained_layout_source_recovery_custody as fixtures


@unittest.skipIf(os.name == "nt", "Source recovery journals require POSIX")
class SourceRecoveryJournalTests(unittest.TestCase):
    def fixture(self):
        helper = fixtures.InitialSourceRecoveryCustodyTests()
        self.addCleanup(helper.doCleanups)
        case, plan = helper.fixture()
        return helper, case, plan

    def read(self, case, stored, reservation):
        return journals.read_source_recovery_journal(
            stored.path,
            project_root=case.root,
            reservation_path=reservation.path,
            expected_reservation_identity=reservation.identity,
            expected_identity=stored.identity,
        )

    def test_actual_private_journal_binds_source_frames_and_never_moves_source(self):
        helper, case, plan = self.fixture()
        before = case.project_snapshot()
        with helper.acquire(case, plan) as owner:
            stored = journals.prepare_source_recovery_journal(
                owner, expected_plan_identity=plan.identity
            )
            reservation = owner.reservation
            document = stored.to_dict()
            self.assertEqual(document["reviewed_plan"], plan.to_dict())
            self.assertEqual(
                document["initial_observation_identity"],
                plan.to_dict()["observation_identity"],
            )
            self.assertFalse(document["mutation_authorized"])
            self.assertEqual(stored.path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.read(case, stored, reservation), stored)
            self.assertEqual(before, case.project_snapshot())
            self.assertFalse(hasattr(stored, "execute"))
        self.assertEqual(self.read(case, stored, reservation), stored)
        self.assertEqual(before, case.project_snapshot())

    def test_closed_owner_wrong_identity_and_duplicate_record_refuse(self):
        helper, case, plan = self.fixture()
        with helper.acquire(case, plan) as owner:
            with self.assertRaises(ValueError):
                journals.prepare_source_recovery_journal(
                    owner, expected_plan_identity="sha256:" + "f" * 64
                )
            stored = journals.prepare_source_recovery_journal(
                owner, expected_plan_identity=plan.identity
            )
            raw = stored.path.read_bytes()
            with self.assertRaises(FileExistsError):
                journals.prepare_source_recovery_journal(
                    owner, expected_plan_identity=plan.identity
                )
            self.assertEqual(stored.path.read_bytes(), raw)
        with self.assertRaises(ValueError):
            journals.prepare_source_recovery_journal(
                owner, expected_plan_identity=plan.identity
            )

    def test_historical_read_does_not_assume_current_source_or_take_leases(self):
        helper, case, plan = self.fixture()
        with helper.acquire(case, plan) as owner:
            stored = journals.prepare_source_recovery_journal(
                owner, expected_plan_identity=plan.identity
            )
            reservation = owner.reservation
            (case.root / "new/retained/src/data").write_bytes(b"late source change")
            self.assertEqual(self.read(case, stored, reservation), stored)
            with self.assertRaises(ValueError):
                owner.revalidate()
            self.assertEqual(
                (case.root / "new/retained/src/data").read_bytes(),
                b"late source change",
            )

    def test_rehashed_saved_frames_and_direction_cannot_invent_original_geometry(self):
        helper, case, plan = self.fixture()
        with helper.acquire(case, plan) as owner:
            stored = journals.prepare_source_recovery_journal(
                owner, expected_plan_identity=plan.identity
            )
            base = stored.to_dict()
            for alteration in ("inode", "path", "authority", "prefix", "direction"):
                document = json.loads(json.dumps(base))
                saved = document["initial_observation"]
                if alteration == "inode":
                    frame = saved["nodes"][-1]["physical"]
                    frame[1] = stat_identity_value(int(frame[1]) + 1)
                elif alteration == "path":
                    saved["nodes"][-1]["path"] = "foreign"
                elif alteration == "authority":
                    saved["qualified"] = True
                elif alteration == "prefix":
                    saved["moved_count"] = 0
                else:
                    document["reviewed_plan"]["direction"] = "finish"
                observation_identity = canonical_identity(saved).uri
                document["initial_observation_identity"] = observation_identity
                document["reviewed_plan"]["observation_identity"] = observation_identity
                document["reviewed_plan_identity"] = canonical_identity(
                    document["reviewed_plan"]
                ).uri
                with self.subTest(alteration=alteration), self.assertRaises(ValueError):
                    journals._validate(
                        document,
                        case.root,
                        owner.reservation,
                        decode_stat_stamp(document["store_node"]),
                        decode_stat_stamp(document["record_node"]),
                    )

    def test_foreign_destination_race_preserves_both_journal_stage_and_foreign_file(
        self,
    ):
        helper, case, plan = self.fixture()
        before = case.project_snapshot()
        native = journals.publish_file_between_owned_parents_exclusive
        with helper.acquire(case, plan) as owner:
            path = journals._journal_path(owner.reservation)

            def race(source, target, **kwargs):
                target.write_bytes(b"foreign journal")
                return native(source, target, **kwargs)

            with patch.object(
                journals, "publish_file_between_owned_parents_exclusive", race
            ):
                with self.assertRaises(FileExistsError):
                    journals.prepare_source_recovery_journal(
                        owner, expected_plan_identity=plan.identity
                    )
            self.assertEqual(path.read_bytes(), b"foreign journal")
            self.assertTrue(list(case.store.glob(".source-recovery-stage-*")))
        self.assertEqual(before, case.project_snapshot())

    def test_byte_bound_refuses_before_staging(self):
        helper, case, plan = self.fixture()
        before = set(case.store.iterdir())
        with helper.acquire(case, plan) as owner:
            with patch.object(journals, "_RECORD_BYTES", 1024):
                with self.assertRaises(ValueError):
                    journals.prepare_source_recovery_journal(
                        owner, expected_plan_identity=plan.identity
                    )
        self.assertEqual(set(case.store.iterdir()), before)

    def test_parent_sync_failure_retains_private_stage_and_unchanged_source(self):
        helper, case, plan = self.fixture()
        before = case.project_snapshot()
        sync = os.fsync
        with helper.acquire(case, plan) as owner:
            target = journals._journal_path(owner.reservation)

            def fail(fd):
                if os.fstat(fd).st_ino == case.store.stat().st_ino:
                    raise OSError("controlled private-store sync failure")
                sync(fd)

            with patch.object(journals.os, "fsync", fail):
                with self.assertRaises(OSError):
                    journals.prepare_source_recovery_journal(
                        owner, expected_plan_identity=plan.identity
                    )
            self.assertFalse(target.exists())
            self.assertTrue(list(case.store.glob(".source-recovery-stage-*")))
        self.assertEqual(before, case.project_snapshot())

    def test_closing_journal_change_refuses(self):
        helper, case, plan = self.fixture()
        with helper.acquire(case, plan) as owner:
            stored = journals.prepare_source_recovery_journal(
                owner, expected_plan_identity=plan.identity
            )
            reservation = owner.reservation
        original = journals._validate

        def edit(*args, **kwargs):
            result = original(*args, **kwargs)
            stored.path.write_bytes(b"changed after validation")
            return result

        with patch.object(journals, "_validate", edit):
            with self.assertRaises(ValueError):
                self.read(case, stored, reservation)
        self.assertEqual(stored.path.read_bytes(), b"changed after validation")

    def test_closing_reservation_replacement_refuses_and_preserves_replacement(self):
        helper, case, plan = self.fixture()
        with helper.acquire(case, plan) as owner:
            stored = journals.prepare_source_recovery_journal(
                owner, expected_plan_identity=plan.identity
            )
            reservation = owner.reservation
        original = journals._validate
        path = reservation.path / "source.json"
        raw = path.read_bytes()

        def edit(*args, **kwargs):
            result = original(*args, **kwargs)
            replacement = case.base / "replacement"
            replacement.write_bytes(raw)
            replacement.chmod(0o600)
            os.replace(replacement, path)
            return result

        with patch.object(journals, "_validate", edit):
            with self.assertRaises(ValueError):
                self.read(case, stored, reservation)
        self.assertEqual(path.read_bytes(), raw)

    def test_actual_child_exit_after_publication_keeps_readable_journal_and_source(
        self,
    ):
        helper, case, plan = self.fixture()
        before = case.project_snapshot()
        script = """
import json,os,sys
from pathlib import Path
from unittest.mock import patch
from literate_ai.adapters import retained_layout_source_recovery_journal as journals
from literate_ai.adapters import retained_layout_source_reservation as reservations
from literate_ai.adapters import retained_layout_source_recovery_plan as plans
from literate_ai.adapters import retained_layout_source_recovery_custody as scopes
from literate_ai.contracts.identity import canonical_identity
root,reservation,identity=sys.argv[1:]
root=Path(root)
stored=reservations.read_source_placement_reservation(
 root,Path(reservation),expected_identity=identity)
plan=plans.plan_initial_source_recovery(root,stored,direction='rollback')
publish=journals.publish_file_between_owned_parents_exclusive
def crash(source,target,**kwargs):
 publish(source,target,**kwargs)
 print(canonical_identity(json.loads(target.read_bytes())).uri,flush=True)
 os._exit(23)
with scopes.acquire_initial_source_recovery_custody(
 root,plan=plan,expected_plan_identity=plan.identity,acknowledge=True) as owner:
 with patch.object(journals,'publish_file_between_owned_parents_exclusive',crash):
  journals.prepare_source_recovery_journal(owner,expected_plan_identity=plan.identity)
 raise AssertionError('crash callback missed')
"""
        document = plan.to_dict()
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(case.root),
                document["reservation_path"],
                document["reservation_identity"],
            ],
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(result.returncode, 23, result.stderr)
        reservation = journals.read_source_placement_reservation(
            case.root,
            Path(document["reservation_path"]),
            expected_identity=document["reservation_identity"],
        )
        path = journals._journal_path(reservation)
        stored = journals.read_source_recovery_journal(
            path,
            project_root=case.root,
            reservation_path=reservation.path,
            expected_reservation_identity=reservation.identity,
            expected_identity=result.stdout.strip(),
        )
        self.assertEqual(stored.to_dict()["reviewed_plan_identity"], plan.identity)
        self.assertFalse(hasattr(stored, "execute"))
        self.assertEqual(case.project_snapshot(), before)
        with helper.acquire(case, plan) as owner:
            owner.revalidate()
