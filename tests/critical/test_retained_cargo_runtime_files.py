"""Explicit compiler-member budgets retain exact byte custody and hard ceilings."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters.retained_cargo_runtime_files import (
    capture_retained_cargo_runtime_files,
)
from literate_ai.projects import PinnedInputClosureError
from tests.support import rust_runtime_custody


class RetainedCargoRuntimeBudgetTests(unittest.TestCase):
    def test_oversized_runtime_probe_matches_custody_for_file_aliases(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "runtime"
            root.mkdir()
            member = root / "compiler-runtime"
            member.write_bytes(b"x" * 17)
            try:
                (root / "alias").symlink_to(member.name)
                (root / "alias-chain").symlink_to("alias")
            except (NotImplementedError, OSError):
                self.skipTest("file symlinks unavailable")

            # The ordinary entry and the aliases use different custody boundaries.
            captured = capture_retained_cargo_runtime_files(
                (root,), file_alias_roots=(root,)
            )
            self.assertEqual(captured.closure.total_bytes, 34)
            with (
                patch.object(
                    rust_runtime_custody.shutil, "which", return_value="rustc"
                ),
                patch.object(rust_runtime_custody.subprocess, "run") as run,
            ):
                run.return_value.stdout = f"{root}\n"
                probe = rust_runtime_custody.rust_runtime_exceeds_default.__wrapped__
                for budget, exceeds in ((34, False), (33, True)):
                    with (
                        self.subTest(budget=budget),
                        patch.object(
                            rust_runtime_custody, "_DEFAULT_RUNTIME_BYTES", budget
                        ),
                    ):
                        self.assertIs(probe(), exceeds)

    def test_exact_member_boundary_and_later_mutation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            member = root / "compiler-runtime"
            member.write_bytes(b"x" * 17)
            with self.assertRaises(PinnedInputClosureError):
                capture_retained_cargo_runtime_files((root,), maximum_file_bytes=16)
            captured = capture_retained_cargo_runtime_files(
                (root,), maximum_file_bytes=17
            )
            self.assertEqual(captured.closure.maximum_file_bytes, 17)
            self.assertEqual(captured.closure.maximum_total_bytes, 512 * 1024**2)
            captured.require_unchanged()
            member.write_bytes(b"y" * 17)
            with self.assertRaises(PinnedInputClosureError):
                captured.require_unchanged()

    def test_default_and_explicit_policy_are_bounded(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "compiler-runtime").write_bytes(b"small")
            default = capture_retained_cargo_runtime_files((root,))
            self.assertEqual(default.closure.maximum_file_bytes, 128 * 1024**2)
            compiler = capture_retained_cargo_runtime_files(
                (root,), maximum_file_bytes=256 * 1024**2
            )
            self.assertEqual(compiler.closure.maximum_total_bytes, 512 * 1024**2)
            for invalid in (0, -1, True, 1.5, 256 * 1024**2 + 1):
                with self.subTest(limit=invalid), self.assertRaises(ValueError):
                    capture_retained_cargo_runtime_files(
                        (root,), maximum_file_bytes=invalid
                    )
