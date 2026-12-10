"""Pure path parsing may be reused only within one fresh input verification."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import retained_project_inputs as inputs
from literate_ai.contracts.retained_project import RetainedProjectLimits


@unittest.skipIf(os.name == "nt", "POSIX operation-local directory access")
class RetainedVerifierLexicalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="verify-parse-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.root = self.base / "tree"
        for number in range(128):
            path = (
                self.root
                / "inputs"
                / f"group-{number // 8}"
                / "include"
                / f"file-{number}"
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"payload-{number:03}".encode())
        self.file = self.root / "inputs/group-0/include/file-0"
        self.manifest = inputs.discover_retained_project_inputs(
            self.root,
            {"inputs": "source"},
            RetainedProjectLimits(2048, 4096, 8 * 1024**2),
        )

    def verify(self):
        inputs.verify_retained_project_inputs(self.root, self.manifest)

    def test_only_lexical_calls_fall_all_native_and_payload_checks_remain(self):
        original = inputs._directory_access

        @contextmanager
        def uncached(root, **kwargs):
            with original(root, lexical_cache_bytes=0) as access:
                yield access

        results = []
        for disabled in (True, False):
            with ExitStack() as stack:
                if disabled:
                    stack.enter_context(
                        patch.object(inputs, "_directory_access", uncached)
                    )
                native = {
                    name: stack.enter_context(
                        patch.object(inputs.os, name, wraps=getattr(inputs.os, name))
                    )
                    for name in (
                        "stat",
                        "lstat",
                        "fstat",
                        "open",
                        "close",
                        "scandir",
                        "read",
                        "readlink",
                    )
                }
                lexical = stack.enter_context(
                    patch.object(
                        inputs,
                        "canonical_relative_posix_paths",
                        wraps=inputs.canonical_relative_posix_paths,
                    )
                )
                stream = stack.enter_context(
                    patch.object(inputs, "_stream", wraps=inputs._stream)
                )
                self.verify()
                results.append(
                    (
                        {key: value.call_count for key, value in native.items()},
                        stream.call_count,
                        lexical.call_count,
                    )
                )
        before, after = results
        self.assertEqual(before[:2], after[:2])
        self.assertEqual(after[1], 128)
        self.assertGreater(before[2], after[2] * 3)

    def test_each_operation_has_a_bounded_empty_cache_and_releases_handles(self):
        original = inputs._directory_access
        accesses = []

        @contextmanager
        def observe(root, **kwargs):
            with original(root, **kwargs) as access:
                self.assertIsNotNone(access)
                self.assertFalse(access._lexical)
                self.assertGreater(access._lexical_limit, 0)
                self.assertLessEqual(access._lexical_limit, 32 * 1024**2)
                accesses.append(access)
                yield access

        with patch.object(inputs, "_directory_access", observe):
            self.verify()
            self.verify()
        self.assertEqual(len(accesses), 2)
        self.assertIsNot(accesses[0], accesses[1])
        for access in accesses:
            self.assertFalse(access._lexical)
            self.assertFalse(access._cached)
            self.assertFalse(access._absolute)
            self.assertEqual(access._lexical_bytes, 0)

    def test_equal_length_content_drift_with_restored_mtime_still_refuses(self):
        self.verify()
        before = self.file.stat()
        self.file.write_bytes(b"x" * before.st_size)
        os.utime(self.file, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaises(inputs.RetainedProjectInputError):
            self.verify()

    def test_mode_and_membership_drift_between_operations_still_refuse(self):
        self.verify()
        original_mode = self.file.stat().st_mode & 0o777
        self.file.chmod(0o755)
        with self.assertRaises(inputs.RetainedProjectInputError):
            self.verify()
        self.file.chmod(original_mode)
        self.verify()
        (self.root / "inputs/extra").write_bytes(b"extra")
        with self.assertRaises(inputs.RetainedProjectInputError):
            self.verify()

    def test_namespace_replacement_on_a_lexical_hit_still_refuses(self):
        original = inputs._DirectoryAccess.relative_parts
        target = self.file.relative_to(self.root).as_posix()
        changed = []

        def replace(access, name):
            if name == target and name in access._lexical and not changed:
                changed.append(True)
                parent = self.file.parent
                saved = self.base / "saved"
                parent.rename(saved)
                shutil.copytree(saved, parent, copy_function=shutil.copy2)
            return original(access, name)

        with patch.object(inputs._DirectoryAccess, "relative_parts", replace):
            with self.assertRaises(inputs.RetainedProjectInputError):
                self.verify()
        self.assertEqual(changed, [True])

    def test_descriptor_fallback_preserves_verification_and_drift_refusal(self):
        import resource

        with patch.object(resource, "getrlimit", return_value=(1, 1)):
            self.verify()
            self.file.write_bytes(b"changed")
            with self.assertRaises(inputs.RetainedProjectInputError):
                self.verify()

    def test_lexical_budget_bounds_shrink_invalid_names_and_exception_cleanup(self):
        with inputs._directory_access(self.root, lexical_cache_bytes=2048) as access:
            self.assertIsNotNone(access)
            for name in ("first", "second", "third", "fourth"):
                access.relative_parts(name)
                self.assertLessEqual(access._lexical_bytes, 2048)
            self.assertLess(len(access._lexical), 4)
            access.set_lexical_budget(0)
            self.assertEqual((len(access._lexical), access._lexical_bytes), (0, 0))
            for invalid in (-1, True, "1024"):
                with self.assertRaises(ValueError):
                    access.set_lexical_budget(invalid)
            with self.assertRaises(ValueError):
                access.relative_parts("../outside")
            self.assertFalse(access._lexical)
            access.set_lexical_budget(1000)
            self.assertEqual(access.relative_parts("a" * 5000), ("a" * 5000,))
            self.assertFalse(access._lexical)

        with inputs._directory_access(self.root, lexical_cache_bytes=1024**3) as access:
            self.assertIsNotNone(access)
            self.assertEqual(access._lexical_limit, 128 * 1024**2)
            empty_size = sys.getsizeof(access._lexical)
            access.relative_parts("inputs/group-0/include/file-0")
            access.set_lexical_budget(0)
            self.assertEqual(sys.getsizeof(access._lexical), empty_size)

        with self.assertRaisesRegex(RuntimeError, "injected"):
            with inputs._directory_access(
                self.root, lexical_cache_bytes=4096
            ) as access:
                access.metadata(self.file)
                descriptor = access._absolute[-1][1]
                self.assertTrue(access._lexical)
                raise RuntimeError("injected")
        self.assertEqual((len(access._lexical), access._lexical_bytes), (0, 0))
        with self.assertRaises(OSError):
            os.fstat(descriptor)


if __name__ == "__main__":
    unittest.main()
