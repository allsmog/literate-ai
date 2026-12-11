"""Actual private intent persistence; no project publication or recovery claims."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import retained_layout_recovery as recovery
from literate_ai.adapters.lifecycle_lock import _project_lifecycle_custody
from literate_ai.adapters.retained_layout_inventory import (
    observe_original_retained_namespace,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from literate_ai.contracts.retained_project import RetainedProjectLimits


@unittest.skipIf(
    os.name == "nt", "POSIX initial-intent foundation; Windows remains unqualified"
)
class RetainedLayoutRecoveryIntentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root, self.store = self.base / "project", self.base / "recovery"
        self.root.mkdir()
        self.store.mkdir(mode=0o700)
        self.source = self.root / "original.bin"
        self.source.write_bytes(b"original\0")
        self.original = observe_original_retained_namespace(
            self.root, RetainedProjectLimits(100, 4096, 32768)
        )
        self.metadata = (
            recovery.RetainedLayoutMetadataIntent(".literate/new.json", b"{}\n"),
            recovery.RetainedLayoutMetadataIntent(
                "tools/entry.sh", b"#!/bin/sh\nexit 0\n", 0o751
            ),
        )

    def prepare(self, custody, **overrides):
        values = {
            "recovery_root": self.store,
            "reviewed_plan_identity": "sha256:" + "a" * 64,
            "metadata": self.metadata,
        }
        values.update(overrides)
        return recovery.prepare_initial_layout_recovery_intent(
            self.root, self.original, custody, **values
        )

    def reopen(self, stored):
        return recovery.read_layout_recovery_intent(
            stored.path, project_root=self.root, expected_identity=stored.identity
        )

    def test_exact_private_record_and_payloads_survive_context_without_project_writes(
        self,
    ):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            stored = self.prepare(custody)
            self.assertEqual(self.reopen(stored), stored)
            document = stored.to_dict()
            self.assertFalse(document["mutation_authorized"])
            self.assertEqual(
                document["schema"], "literate-ai/retained-layout-prepared-intent@3"
            )
            self.assertEqual(
                document["directories"],
                [
                    {"path": ".literate", "mode": 0o755},
                    {"path": "tools", "mode": 0o755},
                ],
            )
            self.assertEqual(
                document["source"]["content_identity"],
                self.original.namespace.content_identity,
            )
            for entry, expected in zip(
                document["metadata"], self.metadata, strict=True
            ):
                payload = stored.path / "files" / entry["payload"]
                self.assertEqual(payload.read_bytes(), expected.content)
                self.assertEqual(payload.stat().st_mode & 0o777, expected.mode)
                self.assertFalse((self.root / expected.path).exists())
        self.assertEqual(self.reopen(stored), stored)
        self.assertEqual(self.source.read_bytes(), b"original\0")

    def test_directory_modes_and_membership_are_bound_in_prepared_intent(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            stored = self.prepare(custody)
            original = stored.to_dict()
            choices = [
                [],
                [
                    {"path": ".literate", "mode": 0o700},
                    {"path": "tools", "mode": 0o755},
                ],
                [*original["directories"], {"path": "unused", "mode": 0o755}],
            ]
            for directories in choices:
                document = dict(original, directories=directories)
                (stored.path / "intent.json").write_bytes(
                    canonical_json_bytes(document)
                )
                with (
                    self.subTest(directories=directories),
                    self.assertRaisesRegex(ValueError, "directory intent differs"),
                ):
                    recovery.read_layout_recovery_intent(
                        stored.path,
                        project_root=self.root,
                        expected_identity=canonical_identity(document).uri,
                    )
        self.assertFalse((self.root / ".literate").exists())
        self.assertFalse((self.root / "tools").exists())

    def test_historical_runtime_data_is_bounded_and_legacy_v2_remains_readable(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            stored = self.prepare(custody)
            original = stored.to_dict()
            self.assertEqual(len(original["runtime"]), 2)
            for item in original["runtime"]:
                self.assertEqual(len(item["physical"]), 9)
            for change in ("foreign-coordinate", "wrong-count", "hardlink"):
                document = json.loads(json.dumps(original))
                if change == "foreign-coordinate":
                    document["runtime"][0]["path"] = "original.bin"
                elif change == "wrong-count":
                    document["runtime"].pop()
                else:
                    document["runtime"][0]["physical"][6] = 2
                (stored.path / "intent.json").write_bytes(
                    canonical_json_bytes(document)
                )
                with self.subTest(change=change), self.assertRaises(ValueError):
                    recovery.read_layout_recovery_intent(
                        stored.path,
                        project_root=self.root,
                        expected_identity=canonical_identity(document).uri,
                    )
            document = dict(original)
            document["schema"] = "literate-ai/retained-layout-prepared-intent@2"
            del document["runtime"]
            (stored.path / "intent.json").write_bytes(canonical_json_bytes(document))
            legacy_identity = canonical_identity(document).uri
        # No live diagnostic remains, but historical data is still only data.
        legacy = recovery.read_layout_recovery_intent(
            stored.path, project_root=self.root, expected_identity=legacy_identity
        )
        self.assertEqual(legacy.to_dict(), document)

    def test_directory_count_bound_refuses_before_creating_a_private_stage(self):
        metadata = tuple(
            recovery.RetainedLayoutMetadataIntent(f"d{index:04d}/sub/data", b"x")
            for index in range(4097)
        )
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            with self.assertRaisesRegex(ValueError, "directory count exceeds"):
                self.prepare(custody, metadata=metadata)
        self.assertEqual(list(self.store.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), b"original\0")

    def test_directory_prefix_byte_budget_refuses_before_private_staging(self):
        # Every segment is <=255 bytes and each leaf path is <4096 bytes.
        # 8180 new directories stay below the count cap, but their distinct
        # ancestor names exceed the 16MiB prefix budget despite small payloads.
        metadata = tuple(
            recovery.RetainedLayoutMetadataIntent(
                "/".join([f"d{index:03d}" + "r" * 196, *(["n" * 200] * 19), "data"]),
                b"x",
            )
            for index in range(409)
        )
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            with self.assertRaisesRegex(ValueError, "directory.*byte bound"):
                self.prepare(custody, metadata=metadata)
        self.assertEqual(list(self.store.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), b"original\0")

    def test_metadata_destination_path_has_a_finite_byte_bound(self):
        path = "/".join(["n" * 200] * 21 + ["data"])
        with self.assertRaisesRegex(ValueError, "path.*byte bound"):
            recovery.RetainedLayoutMetadataIntent(path, b"x")

    def test_reopened_intent_also_refuses_unmaterializable_destination_names(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            stored = self.prepare(custody)
            original = stored.to_dict()
            choices = [
                (
                    ("Alias/a", "alias/b"),
                    [
                        {"path": "Alias", "mode": 0o755},
                        {"path": "alias", "mode": 0o755},
                    ],
                ),
                (
                    ("/".join(["n" * 200] * 21 + ["data"]), "tools/entry.sh"),
                    original["directories"],
                ),
            ]
            for paths, directories in choices:
                document = json.loads(json.dumps(original))
                for entry, path in zip(document["metadata"], paths, strict=True):
                    entry["path"] = path
                document["directories"] = directories
                (stored.path / "intent.json").write_bytes(
                    canonical_json_bytes(document)
                )
                with self.subTest(paths=paths), self.assertRaises(ValueError):
                    recovery.read_layout_recovery_intent(
                        stored.path,
                        project_root=self.root,
                        expected_identity=canonical_identity(document).uri,
                    )

    def test_existing_reservation_requires_recovery_and_preserves_bytes(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            stored = self.prepare(custody)
            before = (stored.path / "intent.json").read_bytes()
            with self.assertRaisesRegex(FileExistsError, "explicit recovery required"):
                self.prepare(custody)
            self.assertEqual((stored.path / "intent.json").read_bytes(), before)
            self.assertEqual(len(list(self.store.iterdir())), 1)

    def test_original_collision_and_tight_bounds_refuse_before_staging(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            with self.assertRaisesRegex(ValueError, "Original input collides"):
                self.prepare(
                    custody,
                    metadata=(
                        recovery.RetainedLayoutMetadataIntent(
                            "original.bin", b"replacement"
                        ),
                    ),
                )
            with self.assertRaisesRegex(ValueError, "byte bound"):
                self.prepare(custody, limits=RetainedProjectLimits(2, 1, 1))
            self.assertEqual(list(self.store.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), b"original\0")

    def test_overlapping_or_portable_alias_destinations_refuse(self):
        choices = [("a", "a/b"), ("Alias/a", "alias/b"), ("a", "A")]
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            for names in choices:
                with self.subTest(names=names), self.assertRaises(ValueError):
                    self.prepare(
                        custody,
                        metadata=tuple(
                            recovery.RetainedLayoutMetadataIntent(name, b"x")
                            for name in names
                        ),
                    )
            self.assertEqual(list(self.store.iterdir()), [])

    def test_payload_replacement_or_corruption_is_not_saved_ownership(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            stored = self.prepare(custody)
        path = stored.path / "files/f000000"
        content = path.read_bytes()
        retained = path.with_name("retained-original")
        path.rename(retained)
        path.write_bytes(content)
        with self.assertRaisesRegex(ValueError, "bytes or custody changed"):
            self.reopen(stored)
        self.assertEqual(retained.read_bytes(), content)
        path.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "bytes or custody changed"):
            self.reopen(stored)
        self.assertEqual(path.read_bytes(), b"corrupt")

    def test_header_replacement_and_unknown_entries_refuse_without_cleanup(self):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            stored = self.prepare(custody)
        path = stored.path / "intent.json"
        content = path.read_bytes()
        path.rename(path.with_name("old-intent"))
        path.write_bytes(content)
        with self.assertRaisesRegex(ValueError, "identity or custody differs"):
            self.reopen(stored)
        self.assertEqual(path.read_bytes(), content)
        self.assertTrue(path.with_name("old-intent").exists())

    def _assert_closing_mutation_refused(self, target):
        with _project_lifecycle_custody(
            self.root, operation="onboard-adopt", _require_new_primary=True
        ) as custody:
            stored = self.prepare(custody)
        read = recovery._read_file
        changed = False

        def observe_and_change(parent, name, maximum):
            nonlocal changed
            result = read(parent, name, maximum)
            if name == "f000001" and not changed:
                changed = True
                if target == "header":
                    header = stored.path / "intent.json"
                    header.write_bytes(b"X" + header.read_bytes()[1:])
                elif target == "payload":
                    payload = stored.path / "files/f000000"
                    before = payload.stat()
                    payload.write_bytes(b"x" * before.st_size)
                    os.utime(payload, ns=(before.st_atime_ns, before.st_mtime_ns))
                else:
                    (stored.path / "foreign").write_bytes(b"preserve foreign")
            return result

        with patch.object(recovery, "_read_file", side_effect=observe_and_change):
            with self.assertRaisesRegex(ValueError, "changed|membership|entry bound"):
                self.reopen(stored)
        self.assertTrue(changed)

    def test_closing_observation_refuses_header_change(self):
        self._assert_closing_mutation_refused("header")

    def test_closing_observation_refuses_payload_change_with_restored_mtime(self):
        self._assert_closing_mutation_refused("payload")

    def test_closing_observation_refuses_late_foreign_entry(self):
        self._assert_closing_mutation_refused("foreign")

    def test_foreign_publication_race_keeps_foreign_node_and_private_stage(self):
        publish = recovery.publish_directory_exclusive

        def race(stage, destination, **values):
            destination.mkdir(mode=0o700)
            (destination / "foreign").write_bytes(b"foreign state")
            return publish(stage, destination, **values)

        with (
            _project_lifecycle_custody(
                self.root, operation="onboard-adopt", _require_new_primary=True
            ) as custody,
            patch.object(recovery, "publish_directory_exclusive", side_effect=race),
        ):
            with self.assertRaises(FileExistsError):
                self.prepare(custody)
        self.assertEqual(len(list(self.store.glob("prepare-*"))), 1)
        self.assertEqual(
            next(self.store.glob("project-*/foreign")).read_bytes(), b"foreign state"
        )
        self.assertFalse((self.root / ".literate/new.json").exists())
        self.assertEqual(self.source.read_bytes(), b"original\0")

    def test_interrupted_preparation_retains_stage_without_publishing_project(self):
        with (
            _project_lifecycle_custody(
                self.root, operation="onboard-adopt", _require_new_primary=True
            ) as custody,
            patch.object(
                recovery,
                "publish_directory_exclusive",
                side_effect=OSError("interrupted before reservation publication"),
            ),
        ):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.prepare(custody)
        stages = list(self.store.glob("prepare-*"))
        self.assertEqual(len(stages), 1)
        self.assertTrue((stages[0] / "intent.json").is_file())
        self.assertEqual(list(self.store.glob("project-*")), [])
        self.assertFalse((self.root / ".literate/new.json").exists())

    def test_abrupt_native_child_exit_leaves_reopenable_private_intent(self):
        program = """import os,sys,json
from pathlib import Path
from literate_ai.adapters.lifecycle_lock import _project_lifecycle_custody
from literate_ai.adapters.retained_layout_inventory import (
 observe_original_retained_namespace,
)
from literate_ai.adapters.retained_layout_recovery import (
 prepare_initial_layout_recovery_intent,RetainedLayoutMetadataIntent,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits
root,store=map(Path,sys.argv[1:])
original=observe_original_retained_namespace(root,RetainedProjectLimits(100,4096,32768))
with _project_lifecycle_custody(
 root,operation="onboard-adopt", _require_new_primary=True,
) as custody:
 result=prepare_initial_layout_recovery_intent(root,original,custody,recovery_root=store,reviewed_plan_identity="sha256:"+"a"*64,metadata=(RetainedLayoutMetadataIntent(".literate/new.json",b"{}\\n"),))
 print(json.dumps({"path":str(result.path),"identity":result.identity}),flush=True)
 os._exit(23)
"""
        result = subprocess.run(
            [sys.executable, "-c", program, str(self.root), str(self.store)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 23, result.stderr)
        observed = json.loads(result.stdout)
        stored = recovery.read_layout_recovery_intent(
            Path(observed["path"]),
            project_root=self.root,
            expected_identity=observed["identity"],
        )
        self.assertFalse(stored.to_dict()["mutation_authorized"])
        self.assertFalse((self.root / ".literate/new.json").exists())
        self.assertEqual(self.source.read_bytes(), b"original\0")
