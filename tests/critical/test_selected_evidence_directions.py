"""Actual native causal direction changes, bounded history and fresh resumption."""

import json
import os
import subprocess
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from literate_ai._cache_lock import CacheLockError
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters import selected_evidence_publication as publication
from literate_ai.adapters import selected_evidence_recovery as recovery
from literate_ai.adapters.selected_evidence_directions import (
    HISTORY_LIMIT,
    LEGACY_PUBLICATION_SCHEMA,
    next_direction_name,
)
from literate_ai.adapters.selected_evidence_records import (
    observe_evidence_publication,
    read_evidence_publication,
)
from literate_ai.adapters.selected_harness_source import capture_selected_harness_source
from literate_ai.contracts import canonical_identity, canonical_json_bytes
from tests.critical import test_selected_evidence_publication as fixtures


@unittest.skipIf(
    os.name == "nt", "Evidence direction renewal requires native POSIX leases"
)
class EvidenceDirectionRenewalTests(unittest.TestCase):
    def fixture(self, implementation="retained"):
        helper = fixtures.SelectedEvidencePublicationTests("runTest")
        self.addCleanup(helper.doCleanups)
        return helper.interrupted(implementation)

    def plan(self, case, store, saved, direction, *, renewal=False):
        factory = (
            recovery.plan_evidence_direction_renewal
            if renewal
            else recovery.plan_evidence_publication_recovery
        )
        return factory(
            case.root,
            store,
            expected_record_identity=saved.identity,
            direction=direction,
        )

    def apply(self, plan, *, renewal=False):
        factory = (
            recovery.renew_evidence_publication_direction
            if renewal
            else recovery.recover_evidence_publication
        )
        return factory(plan, expected_plan_identity=plan.identity, acknowledge=True)

    def test_real_finish_rollback_finish_cycles_preserve_all_layouts(self):
        for implementation in (
            ".",
            "retained",
            "nested/source",
            "components/chosen/implementation",
        ):
            with self.subTest(implementation=implementation):
                case, source, expected, store, saved = self.fixture(implementation)
                self.assertEqual(
                    saved.to_dict()["direction_history_limits"]["maximum_records"],
                    HISTORY_LIMIT,
                )
                for index, direction in enumerate(("finish", "rollback", "finish")):
                    plan = self.plan(case, store, saved, direction, renewal=index > 0)
                    result = self.apply(plan, renewal=index > 0)
                    observed = result["observation"]
                    self.assertEqual(len(observed["direction_history"]), index + 1)
                    self.assertEqual(
                        observed["progress"],
                        0
                        if direction == "rollback"
                        else 2 * len(saved.to_dict()["files"]),
                    )
                    self.assertFalse(result["qualified"])
                    self.assertEqual(
                        capture_selected_harness_source(
                            case.root, runtime_origin=source.runtime_origin
                        ).tree,
                        expected,
                    )
                self.assertFalse((case.root / "verification/current.json").exists())

    def test_stale_and_rehashed_proposals_cannot_publish_a_successor(self):
        case, _, _, store, saved = self.fixture()
        with patch.object(
            publication.EvidencePublicationExecution,
            "execute",
            side_effect=OSError("checkpoint after journal"),
        ):
            with self.assertRaises(OSError):
                self.apply(self.plan(case, store, saved, "finish"))
            stale = self.plan(case, store, saved, "finish")
            proposal = self.plan(case, store, saved, "rollback", renewal=True)
            before = observe_evidence_publication(saved)
            for field, value in (
                ("qualified", True),
                ("mutation_authorized", True),
                ("direction_name", "foreign.json"),
                ("observation_identity", "sha256:" + "0" * 64),
            ):
                document = proposal.to_dict()
                document[field] = value
                bad = replace(proposal, canonical_bytes=canonical_json_bytes(document))
                with self.subTest(field=field), self.assertRaises(ValueError):
                    self.apply(bad, renewal=True)
                self.assertEqual(observe_evidence_publication(saved), before)
            with self.assertRaises(OSError):
                self.apply(proposal, renewal=True)
            after = observe_evidence_publication(saved)
            self.assertEqual(after["project_identity"], before["project_identity"])
            self.assertEqual(after["progress"], before["progress"])
            self.assertEqual(len(after["direction_history"]), 2)
            with self.assertRaises(ValueError):
                self.apply(stale)

    def test_all_prior_journals_are_leased_before_successor_publication(self):
        case, _, _, store, saved = self.fixture()
        self.apply(self.plan(case, store, saved, "finish"))
        self.apply(
            self.plan(case, store, saved, "rollback", renewal=True), renewal=True
        )
        proposal = self.plan(case, store, saved, "finish", renewal=True)
        before = observe_evidence_publication(saved)
        path = store / before["direction_history"][0]["name"]
        descriptor = os.open(path, os.O_RDONLY)
        try:
            _acquire(descriptor, path, timeout_seconds=0)
            with self.assertRaises(CacheLockError):
                self.apply(proposal, renewal=True)
        finally:
            _release(descriptor)
            os.close(descriptor)
        self.assertEqual(observe_evidence_publication(saved), before)
        self.apply(proposal, renewal=True)

    def test_all_sixteen_native_journals_fit_and_next_renewal_has_no_effect(self):
        case, _, _, store, saved = self.fixture()
        with patch.object(
            publication.EvidencePublicationExecution,
            "execute",
            side_effect=OSError("checkpoint after journal"),
        ):
            for index in range(HISTORY_LIMIT):
                direction = "finish" if index % 2 == 0 else "rollback"
                plan = self.plan(case, store, saved, direction, renewal=index > 0)
                with self.assertRaises(OSError):
                    self.apply(plan, renewal=index > 0)
        before = observe_evidence_publication(saved)
        self.assertEqual(len(before["direction_history"]), HISTORY_LIMIT)
        self.assertEqual(before["progress"], 3)
        self.assertLessEqual(
            sum(
                len(bytes.fromhex(entry["raw"]))
                for entry in before["direction_history"]
            ),
            saved.to_dict()["direction_history_limits"]["maximum_bytes"],
        )
        with self.assertRaisesRegex(ValueError, "budget"):
            self.plan(case, store, saved, "finish", renewal=True)
        self.assertEqual(observe_evidence_publication(saved), before)

    def test_partial_successor_requires_exact_fresh_review(self):
        case, source, expected, store, saved = self.fixture()
        self.apply(self.plan(case, store, saved, "finish"))
        proposal = self.plan(case, store, saved, "rollback", renewal=True)
        write = os.write

        def partial(descriptor, data):
            write(descriptor, data[:13])
            raise OSError("partial successor")

        with (
            patch.object(recovery.os, "write", side_effect=partial),
            self.assertRaises(OSError),
        ):
            self.apply(proposal, renewal=True)
        observed = observe_evidence_publication(saved)
        self.assertEqual(len(observed["direction_history"]), 2)
        self.assertEqual(
            len(bytes.fromhex(observed["direction_history"][-1]["raw"])), 13
        )
        with self.assertRaises(ValueError):
            self.apply(proposal, renewal=True)
        current = self.plan(case, store, saved, "rollback")
        self.apply(current)
        self.assertEqual(
            capture_selected_harness_source(
                case.root, runtime_origin=source.runtime_origin
            ).tree,
            expected,
        )

    def test_live_old_owner_refuses_even_an_unfinished_successor(self):
        case, _, _, store, saved = self.fixture()
        start = recovery._start_execution

        def successor(*args, **kwargs):
            owner = start(*args, **kwargs)
            observed = observe_evidence_publication(saved)
            identity = canonical_identity(
                json.loads(bytes.fromhex(observed["direction_history"][-1]["raw"]))
            ).uri
            (store / next_direction_name(identity)).touch(mode=0o600)
            return owner

        with patch.object(recovery, "_start_execution", side_effect=successor):
            with self.assertRaisesRegex(ValueError, "successor"):
                self.apply(self.plan(case, store, saved, "finish"))
        self.assertEqual(observe_evidence_publication(saved)["progress"], 3)
        self.apply(self.plan(case, store, saved, "rollback"))

    def test_legacy_publications_retain_single_direction_budget_and_bytes(self):
        with patch.object(publication, "PUBLICATION_SCHEMA", LEGACY_PUBLICATION_SCHEMA):
            case, _, _, store, saved = self.fixture()
        original = saved.path.read_bytes()
        self.assertNotIn("direction_history_limits", saved.to_dict())
        self.apply(self.plan(case, store, saved, "finish"))
        with self.assertRaisesRegex(ValueError, "Legacy"):
            self.plan(case, store, saved, "rollback", renewal=True)
        self.assertEqual(saved.path.read_bytes(), original)
        self.assertEqual(
            read_evidence_publication(
                store, project_root=case.root, expected_identity=saved.identity
            ),
            saved,
        )

    def test_boolean_history_frames_refuse_and_restored_bytes_remain_valid(self):
        case, _, _, store, saved = self.fixture()
        self.apply(self.plan(case, store, saved, "finish"))
        self.apply(
            self.plan(case, store, saved, "rollback", renewal=True), renewal=True
        )
        before = observe_evidence_publication(saved)
        path = store / before["direction_history"][-1]["name"]
        raw = path.read_bytes()
        value = json.loads(raw)
        self.assertEqual(value["history"][0]["physical"][4], 0)
        value["history"][0]["physical"][4] = False
        path.write_bytes(canonical_json_bytes(value))
        with self.assertRaisesRegex(ValueError, "references"):
            observe_evidence_publication(saved)
        path.write_bytes(raw)
        self.assertEqual(observe_evidence_publication(saved), before)

    def test_actual_child_exit_during_successor_is_resumed_in_fresh_process(self):
        for failure in ("stage", "metadata"):
            with self.subTest(failure=failure):
                case, source, expected, store, saved = self.fixture(".")
                self.apply(self.plan(case, store, saved, "finish"))
                proposal = self.plan(case, store, saved, "rollback", renewal=True)
                arguments = {
                    "plan": proposal.canonical_bytes.hex(),
                    "identity": proposal.identity,
                    "failure": failure,
                }
                producer = r"""
import json,os,sys
from literate_ai.adapters import selected_evidence_publication as p
from literate_ai.adapters import selected_evidence_recovery as r
a=json.loads(sys.argv[1])
if a['failure']=='stage':
 write=os.write
 def die(fd,data):
  write(fd,data[:13]);os._exit(24)
 r.os.write=die
else:
 move=p._move_metadata_step
 def die(*args,**kwargs):
  move(*args,**kwargs);os._exit(24)
 p._move_metadata_step=die
plan=r.EvidenceDirectionRenewalPlan(bytes.fromhex(a['plan']))
r.renew_evidence_publication_direction(
 plan,expected_plan_identity=a['identity'],acknowledge=True)
"""
                child = subprocess.run(
                    (sys.executable, "-c", producer, json.dumps(arguments)),
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                self.assertEqual(child.returncode, 24, child.stderr)
                current = self.plan(case, store, saved, "rollback")
                consumer = r"""
import json,sys
from literate_ai.adapters import selected_evidence_recovery as r
a=json.loads(sys.argv[1]);p=r.EvidencePublicationRecoveryPlan(bytes.fromhex(a['plan']))
print(json.dumps(r.recover_evidence_publication(
 p,expected_plan_identity=a['identity'],acknowledge=True)))
"""
                arguments.update(
                    plan=current.canonical_bytes.hex(), identity=current.identity
                )
                child = subprocess.run(
                    (sys.executable, "-c", consumer, json.dumps(arguments)),
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                self.assertEqual(child.returncode, 0, child.stderr)
                self.assertEqual(json.loads(child.stdout)["observation"]["progress"], 0)
                self.assertEqual(
                    capture_selected_harness_source(
                        case.root, runtime_origin=source.runtime_origin
                    ).tree,
                    expected,
                )
