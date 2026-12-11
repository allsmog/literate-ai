"""Original local staging creation, copy/archive joins and disposal ownership."""

from __future__ import annotations

import copy
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import evidence_archive, evidence_files
from literate_ai.adapters import evidence_staging as staging

_MAX_FILES = 128
_MAX_BYTES = 16 * 1024 * 1024


class EvidenceStagingOwnerTests(unittest.TestCase):
    def parent(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        return Path(temporary.name).resolve()

    def test_00_unrecorded_private_entry_after_archive_is_preserved(self):
        parent = self.parent()
        observed = []
        with self.assertRaises(staging.EvidenceStagingError):
            with staging.evidence_staging(parent, prefix="stage-") as stage:
                path = stage.path
                stage.write("manifest/lifecycle-result.json", b'{"owned":true}\n')
                stage.seal()
                evidence_archive.write_evidence_archive(
                    path,
                    parent / "result.tar.gz",
                    maximum_files=_MAX_FILES,
                    maximum_bytes=_MAX_BYTES,
                    _source_owner=stage,
                )
                private = path / "private-note.txt"
                private.write_bytes(b"unrecorded private fixture; preserve\n")
                observed.append((private, private.stat().st_ino))
        self.assertEqual(len(observed), 1)
        private, inode = observed[0]
        self.assertEqual(private.stat().st_ino, inode)
        self.assertEqual(
            private.read_bytes(), b"unrecorded private fixture; preserve\n"
        )

    def test_original_self_and_copy_writers_archive_and_retire_native_stage(self):
        parent = self.parent()
        source = parent / "input"
        source.mkdir()
        payload = b"actual stream\n" * 100000
        # Windows reports execute permission from the file extension only.
        suffix = ".bin" if os.name == "posix" else ".exe"
        first, second = "a" + suffix, "b" + suffix
        (source / first).write_bytes(payload)
        (source / first).chmod(0o751)
        os.link(source / first, source / second)
        with staging.evidence_staging(parent, prefix="stage-") as stage:
            path = stage.path
            row = stage.write("manifest/result.json", b'{"fixture":true}')
            copied = evidence_files.copy_evidence_files(
                source,
                path,
                "object/cache",
                maximum_files=_MAX_FILES,
                maximum_bytes=_MAX_BYTES,
                _output_owner=stage,
            )
            self.assertEqual(sum(item.size for item in copied), 2 * len(payload))
            stage.seal()
            archive = parent / "result.tar.gz"
            evidence_archive.write_evidence_archive(
                path,
                archive,
                maximum_files=_MAX_FILES,
                maximum_bytes=_MAX_BYTES,
                _source_owner=stage,
            )
            with tarfile.open(archive, "r:gz") as bundle:
                self.assertEqual(
                    bundle.getnames(),
                    [row.relative, f"object/cache/{first}", f"object/cache/{second}"],
                )
                self.assertEqual(
                    bundle.extractfile(f"object/cache/{first}").read(), payload
                )
                self.assertEqual(bundle.getmember(f"object/cache/{first}").mode, 0o755)
        self.assertFalse(path.exists())
        self.assertEqual((source / first).read_bytes(), payload)

    def test_equal_byte_foreign_postimage_after_archive_is_preserved(self):
        parent = self.parent()
        observed = []
        retained = parent / "retained-result.json"
        with self.assertRaises(staging.EvidenceStagingError):
            with staging.evidence_staging(parent, prefix="stage-") as stage:
                path = stage.path
                stage.write("manifest/lifecycle-result.json", b'{"owned":true}\n')
                stage.seal()
                evidence_archive.write_evidence_archive(
                    path,
                    parent / "result.tar.gz",
                    maximum_files=_MAX_FILES,
                    maximum_bytes=_MAX_BYTES,
                    _source_owner=stage,
                )
                file = path / "manifest/lifecycle-result.json"
                file.rename(retained)
                file.write_bytes(retained.read_bytes())
                observed.append((file, file.stat().st_ino))
        self.assertEqual(len(observed), 1)
        file, inode = observed[0]
        self.assertEqual(file.stat().st_ino, inode)
        self.assertEqual(file.read_bytes(), retained.read_bytes())

    def test_original_rejection_survives_stage_disposal_conflict(self):
        parent = self.parent()
        with self.assertRaisesRegex(RuntimeError, "original rejection") as raised:
            with staging.evidence_staging(parent, prefix="stage-") as stage:
                path = stage.path
                stage.write("result", b"owned bytes")
                stage.seal()
                private = path / "private"
                private.write_bytes(b"private fixture")
                inode = private.stat().st_ino
                raise RuntimeError("original rejection")
        self.assertTrue(
            any("Stage disposal refused" in note for note in raised.exception.__notes__)
        )
        self.assertEqual(private.stat().st_ino, inode)
        self.assertEqual(private.read_bytes(), b"private fixture")

    def test_copied_or_retired_stage_cannot_create_files(self):
        parent = self.parent()
        with staging.evidence_staging(parent, prefix="stage-") as stage:
            path = stage.path
            with self.assertRaises(staging.EvidenceStagingError):
                copy.copy(stage).write("foreign", b"denied")
            self.assertFalse((path / "foreign").exists())
        with self.assertRaises(staging.EvidenceStagingError):
            stage.write("foreign", b"denied")
        self.assertFalse(path.exists())

    def test_original_partial_writer_is_owned_and_retired_on_failure(self):
        parent = self.parent()
        original, writes = os.write, []

        def fail(descriptor, payload):
            if not writes:
                writes.append(True)
                return original(descriptor, payload[:3])
            raise OSError("controlled original writer failure")

        with self.assertRaisesRegex(OSError, "controlled original writer failure"):
            with staging.evidence_staging(parent, prefix="stage-") as stage:
                path = stage.path
                with patch.object(os, "write", fail):
                    stage.write("payload", b"original bytes")
        self.assertEqual(writes, [True])
        self.assertFalse(path.exists())

    def test_windows_api_model_original_stage_writers_and_disposal(self):
        from tests.critical.test_remote_cleanup_windows_handles import WindowsFacade

        parent = self.parent()
        with WindowsFacade(self).installed() as model:
            with staging.evidence_staging(parent, prefix="stage-") as stage:
                path = stage.path
                stage.write("manifest/result.json", b'{"owned":true}')
                stage.seal()
                evidence_archive.write_evidence_archive(
                    path,
                    parent / "evidence.tar.gz",
                    maximum_files=_MAX_FILES,
                    maximum_bytes=_MAX_BYTES,
                    _source_owner=stage,
                )
            self.assertFalse(path.exists())
            self.assertTrue(model.calls)

    def test_primary_writer_rejection_survives_final_read_handle_close_failure(self):
        parent = self.parent()
        identify, close = staging._descriptor_identity, os.close
        readers, observed = [], []

        def identity(access, descriptor):
            value = identify(access, descriptor)
            observed.append(descriptor)
            if len(observed) == 2:
                readers.append(descriptor)
            return value

        def close_reader(descriptor):
            close(descriptor)
            if readers and descriptor == readers[0]:
                readers.clear()
                raise OSError("controlled final read handle close failure")

        with self.assertRaisesRegex(
            RuntimeError, "original writer rejection"
        ) as raised:
            with staging.evidence_staging(parent, prefix="stage-") as stage:
                path = stage.path
                with (
                    patch.object(staging, "_descriptor_identity", identity),
                    patch.object(os, "close", close_reader),
                    patch.object(
                        os,
                        "write",
                        side_effect=RuntimeError("original writer rejection"),
                    ),
                ):
                    stage.write("payload", b"original bytes")
        self.assertFalse(readers)
        self.assertTrue(
            any("read handle" in note for note in raised.exception.__notes__)
        )
        self.assertTrue(path.exists())
