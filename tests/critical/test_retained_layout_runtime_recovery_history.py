"""Fresh successors from retained native recovery states and explicit history."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai._cache_lock import CacheLockError
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters import retained_layout_runtime_recovery as recovery
from literate_ai.adapters import retained_layout_runtime_recovery_history as history
from literate_ai.adapters.lifecycle_lock import _read_holder
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.critical import test_retained_layout_runtime_action as publication_cases
from tests.critical import test_retained_layout_runtime_recovery as cases


@unittest.skipIf(os.name == "nt", "Native POSIX fresh runtime recovery successors")
class RuntimeRecoveryHistoryTests(unittest.TestCase):
    def fixture(self, state="completed", existing=0):
        self.case = cases.RuntimeRecoveryTests("runTest")
        self.case.fixture(
            existing,
            "staged" if state in {"before-group", "after-group"} else "published",
        )
        self.addCleanup(self.case.doCleanups)
        with self.case.acquire() as first:
            self.first = first.saved
            if state == "before-group":
                pass
            elif state in {"after-group", "after-archive"}:
                name = (
                    "publish_directory_between_owned_parents_exclusive"
                    if state == "after-group"
                    else "publish_file_between_owned_parents_exclusive"
                )
                publish = getattr(recovery, name)

                def stop(source, target, **kwargs):
                    result = publish(source, target, **kwargs)
                    if state == "after-group" or target.name == "archive":
                        raise OSError("recovery interrupted")
                    return result

                with (
                    patch.object(recovery, name, side_effect=stop),
                    self.assertRaises(OSError),
                ):
                    first.recover_all()
            else:
                first.recover_all()

    def plan(self, saved=None):
        saved = self.first if saved is None else saved
        return history.plan_runtime_recovery_successor(
            self.case.case.root,
            self.case.publication.path,
            saved.path,
            expected_publication_identity=self.case.publication.identity,
            expected_recovery_identity=saved.identity,
        )

    def acquire(self, plan=None):
        plan = self.plan() if plan is None else plan
        return self.case.acquire(plan=plan, expected_plan_identity=plan.identity)

    def inspect(self, saved):
        return history.inspect_runtime_recovery_history(
            self.case.case.root,
            self.case.publication.path,
            saved.path,
            expected_publication_identity=self.case.publication.identity,
            expected_recovery_identity=saved.identity,
        )

    def test_successors_of_unstarted_group_archived_and_completed_attempts(self):
        for state in ("before-group", "after-group", "after-archive", "completed"):
            with self.subTest(state=state):
                self.fixture(state)
                prior = self.first.to_dict()
                with patch("fcntl.flock", side_effect=AssertionError("planning lease")):
                    plan = self.plan()
                self.assertEqual(plan.to_dict()["blocked_reasons"], [])
                self.assertEqual(len(plan.to_dict()["history"]), 1)
                with self.acquire(plan) as second:
                    self.assertEqual(
                        second.saved.to_dict()["schema"], recovery._SUCCESSOR_SCHEMA
                    )
                    self.assertNotEqual(
                        second.saved.to_dict()["fresh_physical"][:2],
                        prior["fresh_physical"][:2],
                    )
                    observed = second.recover_all()
                    self.assertEqual(observed["blocked_reasons"], [])
                    self.assertEqual(observed["fresh_diagnostic"]["state"], "published")
                    self.assertEqual(
                        _read_holder(self.case.case.primary).pid, os.getpid()
                    )
                    self.assertEqual(
                        self.case.case.source.read_bytes(), b"original source"
                    )
                    saved = second.saved
                with patch(
                    "fcntl.flock", side_effect=AssertionError("inspection lease")
                ):
                    current = self.inspect(saved)
                self.assertEqual(current["blocked_reasons"], [])
                if state != "completed":
                    self.assertEqual(
                        (self.first.path / "fresh").read_bytes(),
                        prior["diagnostic_content"].encode(),
                    )
                else:
                    self.assertEqual(
                        (saved.path / "archive").read_bytes(),
                        prior["diagnostic_content"].encode(),
                    )
                self.assertIsNone(_read_holder(self.case.case.primary))

    def test_three_completed_attempts_account_for_each_distinct_archived_hint(self):
        self.fixture()
        original_primary = self.case.case.primary.stat().st_ino
        with self.acquire() as second:
            second.recover_all()
            second_saved = second.saved
        with self.acquire(self.plan(second_saved)) as third:
            result = third.recover_all()
            saved = third.saved
        self.assertEqual(len(result["history"]), 3)
        self.assertEqual(len(result["artifacts"]), 5)
        self.assertEqual(result["blocked_reasons"], [])
        self.assertEqual(self.case.case.primary.stat().st_ino, original_primary)
        self.assertEqual(
            (second_saved.path / "archive").read_bytes(),
            self.first.to_dict()["diagnostic_content"].encode(),
        )
        self.assertEqual(
            (saved.path / "archive").read_bytes(),
            second_saved.to_dict()["diagnostic_content"].encode(),
        )
        self.assertTrue((self.first.path / "archive").is_file())

    def test_unused_previous_fresh_stage_is_preserved_even_while_independently_leased(
        self,
    ):
        self.fixture("after-archive")
        path = self.first.path / "fresh"
        raw = path.read_bytes()
        descriptor = os.open(path, os.O_RDONLY)
        try:
            _acquire(descriptor, path, timeout_seconds=0)
            with self.acquire() as second:
                second.recover_all()
                self.assertEqual(path.read_bytes(), raw)
                self.case.case.assert_busy(path)
        finally:
            _release(descriptor)
            os.close(descriptor)
        self.assertEqual(path.read_bytes(), raw)

    def test_current_old_hint_and_previous_record_contention_refuse_before_allocation(
        self,
    ):
        for kind in ("hint", "record"):
            with self.subTest(kind=kind):
                self.fixture()
                plan = self.plan()
                path = (
                    self.case.case.hint
                    if kind == "hint"
                    else self.first.path / "recovery.json"
                )
                descriptor = os.open(path, os.O_RDONLY)
                before = set(self.case.case.store.iterdir())
                try:
                    _acquire(descriptor, path, timeout_seconds=0)
                    with self.assertRaises(CacheLockError):
                        with self.acquire(plan):
                            self.fail("Contended history acquired a successor")
                finally:
                    _release(descriptor)
                    os.close(descriptor)
                self.assertEqual(set(self.case.case.store.iterdir()), before)

    def test_changed_archive_unused_stage_and_unknown_history_children_block(self):
        for kind in ("archive", "stage", "unknown"):
            with self.subTest(kind=kind):
                self.fixture("after-archive")
                if kind == "unknown":
                    (self.first.path / "foreign").write_bytes(b"foreign")
                else:
                    path = self.first.path / (
                        "archive" if kind == "archive" else "fresh"
                    )
                    raw = path.read_bytes()
                    path.rename(self.case.case.base / "retained-old-file")
                    path.write_bytes(raw)
                    path.chmod(0o600)
                plan = self.plan()
                self.assertTrue(plan.to_dict()["blocked_reasons"])
                before = set(self.case.case.store.iterdir())
                with self.assertRaises(ValueError):
                    with self.acquire(plan):
                        self.fail("Foreign history acquired a successor")
                self.assertEqual(set(self.case.case.store.iterdir()), before)

    def test_closing_check_refuses_change_to_an_unrelated_earlier_archive(self):
        self.fixture()
        earlier = self.first.path / "archive"
        publish = recovery.publish_file_between_owned_parents_exclusive

        def mutate(source, target, **kwargs):
            result = publish(source, target, **kwargs)
            if target.name == "archive":
                node = earlier.stat()
                earlier.write_bytes(b"X" + earlier.read_bytes()[1:])
                os.utime(earlier, ns=(node.st_atime_ns, node.st_mtime_ns))
            return result

        with self.acquire() as second:
            with (
                patch.object(
                    recovery,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=mutate,
                ),
                self.assertRaisesRegex(ValueError, "unresolved"),
            ):
                second.recover_all()
            self.assertTrue((second.saved.path / "fresh").is_file())

    def test_stale_successor_plan_refuses_source_changes_without_allocating(self):
        self.fixture()
        plan = self.plan()
        self.case.case.source.write_bytes(b"changed")
        before = set(self.case.case.store.iterdir())
        with self.assertRaisesRegex(ValueError, "stale"):
            with self.acquire(plan):
                self.fail("Stale successor acquired")
        self.assertEqual(set(self.case.case.store.iterdir()), before)

    def test_unselected_branch_never_becomes_a_recency_choice_for_current_hint(self):
        self.fixture("after-archive")
        plan = self.plan()
        with self.acquire(plan) as unused:
            unused_saved = unused.saved
        with self.acquire(plan) as selected:
            selected.recover_all()
            selected_saved = selected.saved
        self.assertEqual(self.plan(selected_saved).to_dict()["blocked_reasons"], [])
        wrong_branch = self.plan(unused_saved)
        self.assertIn(
            "foreign-canonical-runtime-hint", wrong_branch.to_dict()["blocked_reasons"]
        )
        before = set(self.case.case.store.iterdir())
        with self.assertRaises(ValueError):
            with self.acquire(wrong_branch):
                self.fail("Unselected branch acquired the current hint")
        self.assertEqual(set(self.case.case.store.iterdir()), before)
        self.assertTrue((unused_saved.path / "fresh").is_file())

    def test_forged_history_prefix_refuses_even_with_recomputed_content_id(self):
        self.fixture()
        with self.acquire() as second:
            saved = second.saved
        document = saved.to_dict()
        document["reviewed_plan"]["history"].append(
            document["reviewed_plan"]["history"][0]
        )
        document["reviewed_plan_identity"] = canonical_identity(
            document["reviewed_plan"]
        ).uri
        (saved.path / "recovery.json").write_bytes(canonical_json_bytes(document))
        with self.assertRaisesRegex(ValueError, "prefix|repeats"):
            history.inspect_runtime_recovery_history(
                self.case.case.root,
                self.case.publication.path,
                saved.path,
                expected_publication_identity=self.case.publication.identity,
                expected_recovery_identity=canonical_identity(document).uri,
            )

    def test_real_history_limit_preserves_all_sixteen_records_and_unused_hints(self):
        self.fixture("after-archive")
        saved = self.first
        for _ in range(history._HISTORY_LIMIT - 1):
            with self.acquire(self.plan(saved)) as next_attempt:
                saved = next_attempt.saved
        plan = self.plan(saved)
        self.assertEqual(len(plan.to_dict()["history"]), 16)
        self.assertIn(
            "runtime-recovery-history-bound", plan.to_dict()["blocked_reasons"]
        )
        before = set(self.case.case.store.iterdir())
        with self.assertRaises(ValueError):
            with self.acquire(plan):
                self.fail("Over-bound history acquired")
        self.assertEqual(set(self.case.case.store.iterdir()), before)
        self.assertEqual(
            len(list(self.case.case.store.glob("runtime-recover-*/recovery.json"))), 16
        )
        self.assertEqual(
            len(list(self.case.case.store.glob("runtime-recover-*/fresh"))), 16
        )

    def test_fresh_successor_after_actual_recovery_crashes_uses_new_process_hint(self):
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters import retained_layout_runtime_action as actions
from literate_ai.adapters import retained_layout_runtime_recovery as recovery
from literate_ai.adapters.retained_layout_runtime_recovery_history import (
 plan_runtime_recovery_successor,
)
from literate_ai.adapters.retained_layout_runtime_recovery_plan import (
 plan_initial_runtime_recovery,
)
from literate_ai.adapters.retained_layout_inventory import (
 observe_original_retained_namespace,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits
root,store=map(Path,sys.argv[1:3]);kind=sys.argv[3]
original=observe_original_retained_namespace(root,RetainedProjectLimits(100,4096,32768))
with actions.acquire_initial_runtime_publication(root,original,recovery_root=store,
 expected_original_identity=original.namespace.identity,
 expected_plan_identity='sha256:'+'a'*64,acknowledge=True) as publication:
 saved=publication.saved
 if kind!='group':publication.publish_all()
def crash_run(owner,position):
 print(json.dumps({'publication_path':str(saved.path),'publication':saved.identity,
  'path':str(owner.saved.path),'identity':owner.saved.identity,'pid':os.getpid()}),flush=True)
 name=('publish_directory_between_owned_parents_exclusive' if position=='group'
  else 'publish_file_between_owned_parents_exclusive')
 publish=getattr(recovery,name)
 def crash(source,target,**kwargs):
  result=publish(source,target,**kwargs)
  if (position=='group' or (position=='archive' and target.name=='archive')
   or (position=='fresh' and source.name=='fresh')):os._exit(23)
  return result
 setattr(recovery,name,crash)
 owner.recover_all()
plan=plan_initial_runtime_recovery(root,saved.path,expected_publication_identity=saved.identity)
with recovery.acquire_initial_runtime_recovery(root,saved.path,plan=plan,
 expected_plan_identity=plan.identity,acknowledge=True) as owner:
 if kind.startswith('successor-'):
  owner.recover_all()
  prior=owner.saved
 else:
  crash_run(owner,kind)
plan=plan_runtime_recovery_successor(root,saved.path,prior.path,
 expected_publication_identity=saved.identity,expected_recovery_identity=prior.identity)
with recovery.acquire_initial_runtime_recovery(root,saved.path,plan=plan,
 expected_plan_identity=plan.identity,acknowledge=True) as owner:
 crash_run(owner,kind.removeprefix('successor-'))
"""
        for kind in (
            "group",
            "archive",
            "fresh",
            "successor-archive",
            "successor-fresh",
        ):
            with self.subTest(kind=kind):
                self.case = cases.RuntimeRecoveryTests("runTest")
                self.case.case = publication_cases.InitialRuntimePublicationTests(
                    "runTest"
                )
                self.case.case.fixture()
                self.addCleanup(self.case.case.doCleanups)
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        script,
                        str(self.case.case.root),
                        str(self.case.case.store),
                        kind,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 23, result.stderr)
                marker = json.loads(result.stdout)
                self.case.publication = recovery.read_initial_runtime_publication(
                    Path(marker["publication_path"]),
                    project_root=self.case.case.root,
                    expected_identity=marker["publication"],
                )
                self.first = recovery.read_initial_runtime_recovery(
                    Path(marker["path"]),
                    project_root=self.case.case.root,
                    publication_path=self.case.publication.path,
                    expected_publication_identity=self.case.publication.identity,
                    expected_identity=marker["identity"],
                )
                self.case.plan = self.plan()
                original_primary = self.case.case.primary.stat().st_ino
                with self.acquire() as successor:
                    observed = successor.recover_all()
                    self.assertEqual(observed["blocked_reasons"], [])
                    self.assertEqual(
                        len(observed["history"]),
                        3 if kind.startswith("successor-") else 2,
                    )
                    self.assertEqual(
                        self.case.case.primary.stat().st_ino, original_primary
                    )
                    self.assertEqual(
                        json.loads(self.case.case.hint.read_bytes())["pid"], os.getpid()
                    )
                    self.assertNotEqual(marker["pid"], os.getpid())
                self.assertIsNone(_read_holder(self.case.case.primary))
