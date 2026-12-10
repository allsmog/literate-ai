from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from literate_ai.contracts import ContentIdentity
from literate_ai.projects import (
    _PINNED_INPUT_READ_CHUNK_BYTES,
    PinnedInputClosure,
    PinnedInputClosureError,
)


class PinnedInputClosureTests(unittest.TestCase):
    def test_mutation_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            authority = root / "skill.json"
            authority.write_bytes(b"before")
            closure = PinnedInputClosure()
            closure.pin(authority, boundary=root, label="skill:portable")
            authority.write_bytes(b"after")

            with self.assertRaisesRegex(PinnedInputClosureError, "changed"):
                closure.require_unchanged()

    @unittest.skipIf(os.name == "nt", "symbolic-link creation needs Windows privilege")
    def test_symlink_capture_and_replacement_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target.json"
            link = root / "authority.json"
            target.write_bytes(b"exact")
            link.symlink_to(target)
            closure = PinnedInputClosure()
            with self.assertRaisesRegex(PinnedInputClosureError, "symbolic link"):
                closure.pin(link, boundary=root, label="authority")

            link.unlink()
            link.write_bytes(b"exact")
            closure.pin(link, boundary=root, label="authority")
            link.unlink()
            link.symlink_to(target)
            with self.assertRaisesRegex(PinnedInputClosureError, "symbolic link"):
                closure.require_unchanged()

    def test_small_file_reads_do_not_request_the_capability_ceiling(self):
        ceiling = 1024**3
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            authority = root / "small.json"
            payload = b"x" * 1024
            authority.write_bytes(payload)
            requested: list[int] = []
            original_open = Path.open

            def recording_open(path, mode="r", *args, **kwargs):
                return _RecordingStream(
                    original_open(path, mode, *args, **kwargs), requested
                )

            closure = PinnedInputClosure(
                maximum_file_bytes=ceiling,
                maximum_total_bytes=ceiling,
            )
            with mock.patch.object(Path, "open", recording_open):
                captured = closure.pin(authority, boundary=root, label="small")
            self.assertEqual(captured, payload)
            self.assertTrue(requested)
            self.assertNotIn(ceiling + 1, requested)
            self.assertEqual(requested[0], _PINNED_INPUT_READ_CHUNK_BYTES)
            self.assertTrue(
                all(0 < size <= _PINNED_INPUT_READ_CHUNK_BYTES for size in requested)
            )

    def test_empty_exact_and_witness_limits_stay_exact(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            closure = PinnedInputClosure(maximum_file_bytes=4, maximum_total_bytes=8)
            empty = root / "empty"
            empty.write_bytes(b"")
            self.assertEqual(closure.pin(empty, boundary=root, label="empty"), b"")
            exact = root / "exact"
            exact.write_bytes(b"abcd")
            self.assertEqual(closure.pin(exact, boundary=root, label="exact"), b"abcd")
            over = root / "over"
            over.write_bytes(b"abcde")
            with self.assertRaises(PinnedInputClosureError) as rejected:
                closure.pin(over, boundary=root, label="over")
            self.assertEqual(rejected.exception.code, "inputs.closure_file_size_limit")
            self.assertEqual(closure.total_bytes, 4)

    def test_growth_past_the_limit_is_not_hidden_by_an_earlier_short_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            authority = root / "growing"
            authority.write_bytes(b"placeholder")
            stream = _ScriptedReads([b"ab", b"cd", b"EF"])
            closure = PinnedInputClosure(maximum_file_bytes=4, maximum_total_bytes=4)
            with mock.patch.object(Path, "open", return_value=stream):
                with self.assertRaises(PinnedInputClosureError) as rejected:
                    closure.pin(authority, boundary=root, label="growing")
            self.assertEqual(rejected.exception.code, "inputs.closure_file_size_limit")
            self.assertGreater(len(stream.requested), 1)
            self.assertTrue(
                all(size <= _PINNED_INPUT_READ_CHUNK_BYTES for size in stream.requested)
            )

    def test_identity_and_label_conflicts_remain_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            authority = root / "authority"
            payload = b"exact"
            authority.write_bytes(payload)
            identity = ContentIdentity.parse_uri(
                "sha256:" + hashlib.sha256(payload).hexdigest()
            )
            closure = PinnedInputClosure()
            self.assertEqual(
                closure.pin(
                    authority,
                    boundary=root,
                    label="authority",
                    expected_identity=identity,
                ),
                payload,
            )
            other = root / "other"
            other.write_bytes(b"different")
            with self.assertRaises(PinnedInputClosureError) as conflict:
                closure.pin(other, boundary=root, label="authority")
            self.assertEqual(conflict.exception.code, "inputs.closure_label_conflict")
            wrong = ContentIdentity.parse_uri("sha256:" + ("0" * 64))
            with self.assertRaises(PinnedInputClosureError) as changed:
                PinnedInputClosure().pin(
                    authority,
                    boundary=root,
                    label="authority",
                    expected_identity=wrong,
                )
            self.assertEqual(changed.exception.code, "inputs.closure_identity_changed")


class _RecordingStream:
    def __init__(self, raw, requested: list[int]) -> None:
        self._raw = raw
        self._requested = requested

    def read(self, size: int = -1) -> bytes:
        if not isinstance(size, int) or size < 0:
            raise AssertionError(size)
        self._requested.append(size)
        return self._raw.read(size)

    def __enter__(self) -> _RecordingStream:
        return self

    def __exit__(self, *args: object) -> bool:
        self._raw.close()
        return False


class _ScriptedReads:
    def __init__(self, pieces: list[bytes]) -> None:
        self._pieces = list(pieces)
        self.requested: list[int] = []

    def read(self, size: int = -1) -> bytes:
        if not isinstance(size, int) or size < 0:
            raise AssertionError(size)
        self.requested.append(size)
        if not self._pieces:
            return b""
        piece = self._pieces.pop(0)
        if len(piece) > size:
            self._pieces.insert(0, piece[size:])
            piece = piece[:size]
        return piece

    def __enter__(self) -> _ScriptedReads:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


if __name__ == "__main__":
    unittest.main()
