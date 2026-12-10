"""Placed retained wrappers stay reachable after the root copy is retired."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from literate_ai.adapters.retained_harness_receipts import (
    RetainedHarnessReceiptError,
    retained_wrapper_path,
)


def project(root: Path):
    return SimpleNamespace(
        root=root,
        context=SimpleNamespace(
            framework_path=lambda relative: root / "litai" / relative
        ),
    )


class RetainedWrapperCoordinateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "litai").mkdir()

    def test_retired_root_wrapper_uses_the_contained_copy(self):
        placed = self.root / "litai" / "litai.harness.mk"
        placed.write_bytes(b"placed wrapper\n")
        self.assertEqual(retained_wrapper_path(project(self.root)), placed)

    def test_root_wrapper_remains_the_legacy_coordinate(self):
        root_wrapper = self.root / "litai.harness.mk"
        root_wrapper.write_bytes(b"root wrapper\n")
        (self.root / "litai" / "litai.harness.mk").write_bytes(b"root wrapper\n")
        self.assertEqual(retained_wrapper_path(project(self.root)), root_wrapper)

    def test_disagreeing_copies_refuse(self):
        (self.root / "litai.harness.mk").write_bytes(b"root\n")
        (self.root / "litai" / "litai.harness.mk").write_bytes(b"placed\n")
        with self.assertRaises(RetainedHarnessReceiptError) as caught:
            retained_wrapper_path(project(self.root))
        self.assertEqual(caught.exception.code, "retained_receipt.wrapper_ambiguous")

    def test_missing_wrapper_refuses(self):
        with self.assertRaises(RetainedHarnessReceiptError) as caught:
            retained_wrapper_path(project(self.root))
        self.assertEqual(caught.exception.code, "retained_receipt.wrapper_invalid")
