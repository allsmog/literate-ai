"""Actual interrupted runtime states and lease-free whole-source observations."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import retained_layout_runtime_action as actions
from literate_ai.adapters import retained_layout_runtime_recovery_plan as plans
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from tests.critical import test_retained_layout_runtime_action as cases


@unittest.skipIf(os.name == "nt", "Native POSIX runtime recovery observations")
class RuntimeRecoveryPlanTests(unittest.TestCase):
    def fixture(self, existing=0):
        self.case = cases.InitialRuntimePublicationTests("runTest")
        self.case.fixture(existing)
        self.addCleanup(self.case.doCleanups)

    def plan(self, saved, observation=None):
        return plans.plan_initial_runtime_recovery(
            self.case.root,
            saved.path,
            expected_publication_identity=saved.identity,
            expected_observation_identity=(
                None if observation is None else observation.identity
            ),
        )

    def test_all_original_staged_and_published_geometries_take_no_leases(self):
        for existing in range(3):
            with self.subTest(existing=existing):
                self.fixture(existing)
                with self.case.acquire() as publication:
                    saved = publication.saved
                    with patch("fcntl.flock", side_effect=AssertionError("lease")):
                        staged = self.plan(saved).to_dict()
                    self.assertEqual(staged["blocked_reasons"], [])
                    self.assertTrue(
                        all(s["state"] == "staged" for s in staged["publication_steps"])
                    )
                    publication.publish_all()
                    with patch("fcntl.flock", side_effect=AssertionError("lease")):
                        published = self.plan(saved).to_dict()
                    self.assertEqual(published["blocked_reasons"], [])
                    self.assertTrue(
                        all(
                            s["state"] == "published"
                            for s in published["publication_steps"]
                        )
                    )
                    self.assertNotEqual(staged, published)
                    self.case.assert_busy(self.case.primary)
                    self.case.assert_busy(self.case.hint)

    def test_interrupted_standalone_primary_has_staged_old_hint(self):
        self.fixture(2)
        publish = actions.publish_file_between_owned_parents_exclusive

        def stop_after_primary(*args, **kwargs):
            publish(*args, **kwargs)
            raise OSError("publication interrupted")

        with self.case.acquire() as publication:
            saved = publication.saved
            with (
                patch.object(
                    actions,
                    "publish_file_between_owned_parents_exclusive",
                    side_effect=stop_after_primary,
                ),
                self.assertRaises(OSError),
            ):
                publication.publish_all()
        result = self.plan(saved).to_dict()
        self.assertEqual(result["blocked_reasons"], [])
        self.assertEqual(
            [s["state"] for s in result["publication_steps"]], ["published", "staged"]
        )
        self.assertFalse(self.case.hint.exists())

    def test_handoff_requires_explicit_observation_identity_and_binds_normal_cleanup(
        self,
    ):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            publication.handoff()
            saved, observed = publication.saved, publication.observation
            self.assertIn(
                "unacknowledged-handoff-observation",
                self.plan(saved).to_dict()["blocked_reasons"],
            )
            live = self.plan(saved, observed).to_dict()
            self.assertEqual(live["blocked_reasons"], [])
            self.assertEqual([r["state"] for r in live["runtime"]], ["matching"] * 2)
        with patch("fcntl.flock", side_effect=AssertionError("lease")):
            retired = self.plan(saved, observed).to_dict()
        self.assertEqual(retired["blocked_reasons"], [])
        self.assertEqual(
            [r["state"] for r in retired["runtime"]], ["matching", "absent"]
        )
        self.assertTrue(retired["source"]["original_unchanged"])
        self.assertNotEqual(live, retired)

    def test_unrecorded_missing_diagnostic_does_not_imply_normal_retirement(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            saved = publication.saved
        self.case.hint.unlink()
        self.assertIn(
            "unresolved-runtime-publication",
            self.plan(saved).to_dict()["blocked_reasons"],
        )

    def test_unknown_files_empty_directories_and_source_edits_block(self):
        for kind in ("file", "empty-directory", "same-bytes-new-node"):
            with self.subTest(kind=kind):
                self.fixture()
                with self.case.acquire() as publication:
                    publication.publish_all()
                    publication.handoff()
                    saved, observed = publication.saved, publication.observation
                if kind == "file":
                    (self.case.primary.parent / "foreign").write_bytes(b"foreign")
                elif kind == "empty-directory":
                    (self.case.primary.parent / "foreign").mkdir()
                else:
                    self.case.source.rename(self.case.base / "old-source")
                    self.case.source.write_bytes(b"original source")
                result = self.plan(saved, observed).to_dict()
                self.assertIn("original-source-changed", result["blocked_reasons"])
                self.assertEqual(self.case.source.read_bytes(), b"original source")

    def test_reappeared_original_stage_payload_is_foreign_after_handoff(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            publication.handoff()
            saved, observed = publication.saved, publication.observation
        name = saved.to_dict()["groups"][0]["payload"]
        foreign = saved.path / "files" / name
        foreign.mkdir()
        result = self.plan(saved, observed).to_dict()
        self.assertEqual(result["foreign_staging"], [name])
        self.assertIn("foreign-runtime-staging", result["blocked_reasons"])
        self.assertTrue(foreign.is_dir())

    def test_published_parent_replacement_is_not_hidden_by_same_runtime_files(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            publication.handoff()
            saved, observed = publication.saved, publication.observation
        primary_node = self.case.primary.stat().st_ino
        old_parent = self.case.primary.parent.parent
        moved = self.case.base / "preserved-runtime-parent"
        old_parent.rename(moved)
        old_parent.mkdir(mode=0o755)
        (moved / self.case.primary.parent.name).rename(self.case.primary.parent)
        result = self.plan(saved, observed).to_dict()
        self.assertIn("runtime-directory-node-changed", result["blocked_reasons"])
        self.assertEqual(self.case.primary.stat().st_ino, primary_node)
        self.assertTrue(moved.is_dir())

    def test_foreign_diagnostic_after_normal_cleanup_refuses_without_removal(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            publication.handoff()
            saved, observed = publication.saved, publication.observation
        self.case.hint.write_bytes(b"foreign")
        with self.assertRaises(ValueError):
            self.plan(saved, observed)
        self.assertEqual(self.case.hint.read_bytes(), b"foreign")

    def test_record_and_observation_hash_drift_refuse(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            publication.handoff()
            saved, observed = publication.saved, publication.observation
        with self.assertRaises(ValueError):
            plans.plan_initial_runtime_recovery(
                self.case.root,
                saved.path,
                expected_publication_identity="sha256:" + "f" * 64,
            )
        document = observed.to_dict()
        document["publication_identity"] = "sha256:" + "f" * 64
        observed.path.write_bytes(canonical_json_bytes(document))
        with self.assertRaises(ValueError):
            self.plan(saved, observed)

    def test_closing_complete_source_observation_detects_mid_read_change(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            saved = publication.saved
        frame = plans._record_frame
        calls = 0

        def edit_after_first_frame(*args):
            nonlocal calls
            result = frame(*args)
            calls += 1
            if calls == 1:
                self.case.source.write_bytes(b"changed")
            return result

        with (
            patch.object(plans, "_record_frame", side_effect=edit_after_first_frame),
            self.assertRaisesRegex(ValueError, "state changed"),
        ):
            self.plan(saved)
        self.assertEqual(self.case.source.read_bytes(), b"changed")

    def test_plan_is_detached_canonical_data_without_live_authority(self):
        self.fixture()
        with self.case.acquire() as publication:
            publication.publish_all()
            plan = self.plan(publication.saved)
        document = plan.to_dict()
        self.assertEqual(plan.identity, canonical_identity(document).uri)
        self.assertEqual(plan.canonical_bytes, canonical_json_bytes(document))
        self.assertFalse(document["live_custody_checked"])
        self.assertFalse(document["mutation_authorized"])
        document["blocked_reasons"].append("caller-edited")
        self.assertEqual(plan.to_dict()["blocked_reasons"], [])
        with self.assertRaises(AttributeError):
            plan.identity = "caller-edited"

    def test_actual_crashed_producers_reopen_without_adopting_old_owner(self):
        script = """
import json,os,sys
from pathlib import Path
from literate_ai.adapters import retained_layout_runtime_action as actions
from literate_ai.adapters.retained_layout_inventory import (
 observe_original_retained_namespace,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits
root,store=map(Path,sys.argv[1:3]);kind=sys.argv[3]
original=observe_original_retained_namespace(root,RetainedProjectLimits(100,4096,32768))
if kind!='handoff':
 name=('publish_file_between_owned_parents_exclusive' if kind=='file'
  else 'publish_directory_between_owned_parents_exclusive')
 publish=getattr(actions,name)
 def crash(*args,**kwargs):
  publish(*args,**kwargs)
  os._exit(23)
 setattr(actions,name,crash)
with actions.acquire_initial_runtime_publication(root,original,recovery_root=store,
 expected_original_identity=original.namespace.identity,
 expected_plan_identity='sha256:'+'a'*64,acknowledge=True) as publication:
 if kind!='handoff':
  print(json.dumps({'path':str(publication.saved.path),
   'identity':publication.saved.identity}),flush=True)
 publication.publish_all()
 publication.handoff()
 print(json.dumps({'path':str(publication.saved.path),
  'identity':publication.saved.identity,'observation':publication.observation.identity}),flush=True)
 os._exit(23)
"""
        for existing, kind in ((2, "file"), (0, "group"), (0, "handoff")):
            with self.subTest(kind=kind):
                self.fixture(existing)
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        script,
                        str(self.case.root),
                        str(self.case.store),
                        kind,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 23, result.stderr)
                marker = json.loads(result.stdout)
                hint = self.case.hint.read_bytes() if self.case.hint.exists() else None
                with patch("fcntl.flock", side_effect=AssertionError("lease")):
                    plan = plans.plan_initial_runtime_recovery(
                        self.case.root,
                        Path(marker["path"]),
                        expected_publication_identity=marker["identity"],
                        expected_observation_identity=marker.get("observation"),
                    ).to_dict()
                self.assertEqual(plan["blocked_reasons"], [])
                self.assertFalse(plan["live_custody_checked"])
                self.assertEqual(self.case.primary.read_bytes(), b"\0")
                self.assertEqual(
                    self.case.hint.read_bytes() if self.case.hint.exists() else None,
                    hint,
                )
