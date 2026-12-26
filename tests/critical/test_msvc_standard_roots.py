"""Real file/PE-format controls; these do not qualify a native Windows host."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from literate_ai.bootstrap import windows_images
from literate_ai.bootstrap.windows_msvc import (
    WindowsMsvcDiscoveryError,
    discover_native_msvc_compiler,
)


class MsvcStandardRootTests(unittest.TestCase):
    def compiler(self, root, version, edition, machine=0xAA64):
        vc = root / "Microsoft Visual Studio" / version / edition / "VC"
        metadata = vc / "Auxiliary/Build/Microsoft.VCToolsVersion.default.txt"
        metadata.parent.mkdir(parents=True)
        metadata.write_text("14.50.00000\n", encoding="ascii")
        compiler = vc / "Tools/MSVC/14.50.00000/bin/Hostarm64/arm64/cl.exe"
        compiler.parent.mkdir(parents=True)
        image = bytearray(88)
        image[:2] = b"MZ"
        image[60:64] = (64).to_bytes(4, "little")
        image[64:68] = b"PE\0\0"
        image[68:70] = machine.to_bytes(2, "little")
        compiler.write_bytes(image)
        return compiler

    def test_vs2026_standard_root_observes_native_image_and_refuses_foreign(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            compiler = self.compiler(root, "18", "Enterprise")
            environment = {"ProgramFiles": str(root)}
            self.assertEqual(
                discover_native_msvc_compiler("arm64", environment), compiler
            )
            original = compiler.read_bytes()
            foreign = bytearray(original)
            foreign[68:70] = (0x8664).to_bytes(2, "little")
            compiler.write_bytes(foreign)
            with self.assertRaisesRegex(WindowsMsvcDiscoveryError, "not native"):
                discover_native_msvc_compiler("arm64", environment)
            self.assertEqual(compiler.read_bytes(), foreign)

    def test_existing_2022_selection_keeps_priority_over_new_standard_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            legacy = self.compiler(root, "2022", "BuildTools")
            recent = self.compiler(root, "18", "Enterprise")
            original = legacy.read_bytes(), recent.read_bytes()
            self.assertEqual(
                discover_native_msvc_compiler("arm64", {"ProgramFiles": str(root)}),
                legacy,
            )
            self.assertEqual((legacy.read_bytes(), recent.read_bytes()), original)

    def test_windows_volatile_recall_attribute_clearing_preserves_custody(self):
        before = SimpleNamespace(
            st_dev=99,
            st_ino=12345,
            st_mode=0o100777,
            st_size=824672,
            st_mtime_ns=1797200451496872100,
            st_ctime_ns=1797200451489045400,
            st_birthtime_ns=1797200451489045400,
            st_file_attributes=0x00040020,  # RECALL_ON_OPEN | ARCHIVE
        )
        opened = SimpleNamespace(
            st_dev=99,
            st_ino=12345,
            st_mode=0o100666,
            st_size=824672,
            st_mtime_ns=1797200451496872100,
            st_ctime_ns=1797206339541944400,
            st_birthtime_ns=1797200451489045400,
            st_file_attributes=0x00000020,  # ARCHIVE only after first open
        )
        reparse = SimpleNamespace(**{**opened.__dict__, "st_file_attributes": 0x0420})
        readonly = SimpleNamespace(**{**opened.__dict__, "st_file_attributes": 0x0021})
        with mock.patch.object(windows_images.os, "name", "nt"):
            self.assertEqual(
                windows_images._opening_identity(before),
                windows_images._opening_identity(opened),
            )
            self.assertNotEqual(
                windows_images._opening_identity(before),
                windows_images._opening_identity(reparse),
            )
            self.assertNotEqual(
                windows_images._opening_identity(before),
                windows_images._opening_identity(readonly),
            )
