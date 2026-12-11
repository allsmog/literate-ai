"""POSIX alias topology (#225) and >10k-entry / >256 MiB streaming custody (#226)."""

from __future__ import annotations

import hashlib
import os
import resource
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters.retained_cargo_input_scope_v2 import (
    capture_retained_cargo_input_scope_v2,
)
from literate_ai.adapters.retained_cargo_tree_v2 import capture_retained_cargo_tree_v2
from literate_ai.adapters.retained_project_inputs import (
    RetainedProjectInputError,
    RetainedProjectLimits,
    discover_retained_project_inputs,
)
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.repositories import RepositoryBuildCommand
from literate_ai.contracts.retained_cargo_custody import (
    RetainedCargoCustodyPolicy,
    RetainedCargoInputBudget,
    RetainedCargoOwnerBudget,
)
from literate_ai.contracts.retained_cargo_policy import RetainedLibraryGatePolicyV2
from literate_ai.contracts.retained_libraries import RetainedLibraryGatePolicy


def _id(seed: str) -> ContentIdentity:
    return ContentIdentity.parse_uri(
        "sha256:" + hashlib.sha256(seed.encode()).hexdigest()
    )


class RetainedCargoCustodyV2Tests(unittest.TestCase):
    def test_closed_relative_symlinks_chained_symlinks_and_complete_hardlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "tree"
            (root / "dir").mkdir(parents=True)
            target = root / "dir" / "data.txt"
            target.write_bytes(b"hello-world")
            # Relative file, chained relative, and relative directory symlinks.
            (root / "link1.txt").symlink_to("dir/data.txt")
            (root / "link2.txt").symlink_to("link1.txt")
            (root / "dir_alias").symlink_to("dir")
            # Complete internal hard-link group (both links inside root, nlink == 2).
            os.link(target, root / "hard_copy.txt")

            budget = RetainedCargoInputBudget(100, 200, 1024 * 1024, 4 * 1024 * 1024)
            captured = capture_retained_cargo_tree_v2(root, budget=budget)
            # Physical file payload is charged ONCE for the 2-member hard-link group.
            self.assertEqual(captured.file_count, 1)
            alias_kinds = {(a.path, a.kind, a.target) for a in captured.aliases}
            self.assertIn(("link1.txt", "symlink", "dir/data.txt"), alias_kinds)
            self.assertIn(("link2.txt", "symlink", "link1.txt"), alias_kinds)
            self.assertIn(("dir_alias", "symlink", "dir"), alias_kinds)
            self.assertTrue(
                any(kind == "hardlink" for _, kind, _ in alias_kinds),
                f"expected hardlink alias in {alias_kinds}",
            )
            captured.require_unchanged()

            # Unchanged v1 retained project input reader still refuses symlinks.
            with self.assertRaises((RetainedProjectInputError, ValueError)):
                discover_retained_project_inputs(
                    root,
                    {"link1.txt": "source"},
                    RetainedProjectLimits(100, 1024 * 1024, 4 * 1024 * 1024),
                )

            # Referent byte mutation invalidates captured custody.
            target.write_bytes(b"mutated-val")
            with self.assertRaises(ValueError):
                captured.require_unchanged()

            # Re-capture at mutated content, then mutate symlink target -> refuses.
            recaptured = capture_retained_cargo_tree_v2(root, budget=budget)
            self.assertNotEqual(recaptured.identity, captured.identity)
            (root / "dir" / "other.txt").write_bytes(b"other")
            (root / "link1.txt").unlink()
            (root / "link1.txt").symlink_to("dir/other.txt")
            with self.assertRaises(ValueError):
                recaptured.require_unchanged()

    def test_alias_escape_and_invalid_topology_refusals(self):
        budget = RetainedCargoInputBudget(100, 200, 1024 * 1024, 4 * 1024 * 1024)

        # 1. Escaping relative symlink.
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            outside = base / "secret.txt"
            outside.write_bytes(b"outside")
            root = base / "owned"
            root.mkdir()
            (root / "escape").symlink_to("../secret.txt")
            with self.assertRaises(ValueError):
                capture_retained_cargo_tree_v2(root, budget=budget)

        # 2. Absolute symlink even pointing inside root.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "owned"
            root.mkdir()
            (root / "file.txt").write_bytes(b"inside")
            (root / "abs").symlink_to(str(root / "file.txt"))
            with self.assertRaises((ValueError, TypeError)):
                capture_retained_cargo_tree_v2(root, budget=budget)

        # 3. Dangling relative symlink.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "owned"
            root.mkdir()
            (root / "dangling").symlink_to("does-not-exist.txt")
            with self.assertRaises(ValueError):
                capture_retained_cargo_tree_v2(root, budget=budget)

        # 4. Cyclic symlink.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "owned"
            root.mkdir()
            (root / "a").symlink_to("b")
            (root / "b").symlink_to("a")
            with self.assertRaises(ValueError):
                capture_retained_cargo_tree_v2(root, budget=budget)

        # 5. Symlink targeting an excluded scratch root.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "owned"
            (root / "scratch").mkdir(parents=True)
            (root / "scratch" / "out.txt").write_bytes(b"out")
            (root / "peek").symlink_to("scratch/out.txt")
            with self.assertRaises(ValueError):
                capture_retained_cargo_tree_v2(
                    root, budget=budget, exclusions=("scratch",)
                )

        # 6. Incomplete/external hard-link (st_nlink > links inside owned root).
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            outside = base / "external.txt"
            outside.write_bytes(b"shared")
            root = base / "owned"
            root.mkdir()
            os.link(outside, root / "linked.txt")
            with self.assertRaises(ValueError):
                capture_retained_cargo_tree_v2(root, budget=budget)

        # 7. Portable case-collision refusal.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "owned"
            root.mkdir()
            (root / "Foo.rs").write_bytes(b"a")
            (root / "foo.rs").write_bytes(b"b")
            if (root / "Foo.rs").stat().st_ino != (root / "foo.rs").stat().st_ino:
                with self.assertRaises(ValueError):
                    capture_retained_cargo_tree_v2(root, budget=budget)

    def test_large_streaming_closure_over_10000_entries_and_256mib(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "large-closure"
            root.mkdir()
            # 10,100 files across 100 subdirectories = 10,200 entries (>10,000 entries)
            # plus 33 x 8 MiB = 264 MiB payload (>256 MiB total bytes).
            large_dir = root / "blobs"
            large_dir.mkdir()
            chunk = b"L" * (1024 * 1024)
            for idx in range(33):
                with (large_dir / f"blob_{idx:02d}.bin").open("wb") as handle:
                    for _ in range(8):
                        handle.write(chunk)
            small_root = root / "crates"
            small_root.mkdir()
            for bucket in range(100):
                subdir = small_root / f"b{bucket:03d}"
                subdir.mkdir()
                for item in range(101):
                    (subdir / f"f{item:03d}.rs").write_bytes(b"pub const X: u8 = 1;\n")

            expected_files = 33 + 100 * 101  # 10,133 files
            expected_dirs = 2 + 100  # blobs, crates, b000..b099 = 102 dirs
            expected_entries = expected_files + expected_dirs  # 10,235 entries
            expected_bytes = 33 * 8 * 1024 * 1024 + (100 * 101) * len(
                b"pub const X: u8 = 1;\n"
            )
            self.assertGreater(expected_entries, 10_000)
            self.assertGreater(expected_bytes, 256 * 1024 * 1024)

            exact_budget = RetainedCargoInputBudget(
                maximum_files=expected_files,
                maximum_entries=expected_entries,
                maximum_file_bytes=8 * 1024 * 1024,
                maximum_total_bytes=expected_bytes,
            )

            # Observe Python heap allocation and RSS delta while streaming >256 MiB.
            rss_before_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            tracemalloc.start()
            try:
                tree = capture_retained_cargo_tree_v2(root, budget=exact_budget)
                _, peak_py_bytes = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            rss_after_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

            self.assertEqual(tree.file_count, expected_files)
            self.assertEqual(tree.entry_count, expected_entries)
            self.assertEqual(tree.payload_bytes, expected_bytes)
            # Streaming hashing must NOT buffer the 264 MiB payload in Python memory.
            self.assertLess(
                peak_py_bytes,
                64 * 1024 * 1024,
                f"Python heap peak {peak_py_bytes} bytes exceeded streaming bound",
            )
            rss_unit_bytes = 1 if sys.platform == "darwin" else 1024
            rss_delta_bytes = (rss_after_kb - rss_before_kb) * rss_unit_bytes
            self.assertLess(
                rss_delta_bytes,
                160 * 1024 * 1024,
                f"RSS growth {rss_delta_bytes} bytes indicates buffering",
            )

            # Unchanged re-observation succeeds cleanly.
            tree.require_unchanged()

            # Exact +1 over-limit boundary refusals for all 4 budget dimensions.
            with self.assertRaises(ValueError):
                capture_retained_cargo_tree_v2(
                    root,
                    budget=RetainedCargoInputBudget(
                        maximum_files=expected_files - 1,
                        maximum_entries=expected_entries,
                        maximum_file_bytes=8 * 1024 * 1024,
                        maximum_total_bytes=expected_bytes,
                    ),
                )
            with self.assertRaises(ValueError):
                capture_retained_cargo_tree_v2(
                    root,
                    budget=RetainedCargoInputBudget(
                        maximum_files=expected_files,
                        maximum_entries=expected_entries - 1,
                        maximum_file_bytes=8 * 1024 * 1024,
                        maximum_total_bytes=expected_bytes,
                    ),
                )
            with self.assertRaises(ValueError):
                capture_retained_cargo_tree_v2(
                    root,
                    budget=RetainedCargoInputBudget(
                        maximum_files=expected_files,
                        maximum_entries=expected_entries,
                        maximum_file_bytes=8 * 1024 * 1024 - 1,
                        maximum_total_bytes=expected_bytes,
                    ),
                )
            with self.assertRaises(ValueError):
                capture_retained_cargo_tree_v2(
                    root,
                    budget=RetainedCargoInputBudget(
                        maximum_files=expected_files,
                        maximum_entries=expected_entries,
                        maximum_file_bytes=8 * 1024 * 1024,
                        maximum_total_bytes=expected_bytes - 1,
                    ),
                )

            # Concurrent mid-read mutation detection: mutate one file while streaming.
            target_file = large_dir / "blob_00.bin"
            original_stream = __import__(
                "literate_ai.adapters.retained_cargo_tree_v2",
                fromlist=["_stream"],
            )._stream
            mutated = {"done": False}

            def mutating_stream(*args, **kwargs):
                result = original_stream(*args, **kwargs)
                name = args[1] if len(args) > 1 else kwargs.get("name")
                if not mutated["done"] and name == "blobs/blob_00.bin":
                    mutated["done"] = True
                    # Replace the file mid-capture before the closing verification pass.
                    replacement = large_dir / "blob_00.tmp"
                    with replacement.open("wb") as handle:
                        handle.write(b"M" * (8 * 1024 * 1024))
                    replacement.replace(target_file)
                return result

            with patch(
                "literate_ai.adapters.retained_cargo_tree_v2._stream",
                side_effect=mutating_stream,
            ):
                with self.assertRaises(ValueError):
                    capture_retained_cargo_tree_v2(root, budget=exact_budget)

    def test_complete_cargo_home_external_roots_and_budget_in_identity_chain(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            workspace = base / "ws"
            cargo_home = base / "cargo-home"
            ext_root = base / "vendor-ext"
            for folder in (workspace, cargo_home / "custom-subdir", ext_root):
                folder.mkdir(parents=True)
            (workspace / "Cargo.toml").write_text(
                '[package]\nname="a"\n', encoding="utf-8"
            )
            (cargo_home / "custom-subdir" / "extra.dat").write_bytes(b"home-extra")
            (cargo_home / "credentials.note").write_bytes(b"tracked")
            (ext_root / "artifact.bin").write_bytes(b"ext-bytes")

            def make_policy(total_bytes: int) -> RetainedLibraryGatePolicyV2:
                small = RetainedCargoInputBudget(50, 100, 1024 * 1024, total_bytes)
                agg = RetainedCargoInputBudget(150, 300, 1024 * 1024, total_bytes * 3)
                custody = RetainedCargoCustodyPolicy(
                    (
                        RetainedCargoOwnerBudget("cargo-home", small),
                        RetainedCargoOwnerBudget("external:EXT_ASSETS", small),
                        RetainedCargoOwnerBudget("workspace", small),
                    ),
                    agg,
                )
                common = RetainedLibraryGatePolicy(
                    importer_project_id="importer-proj",
                    commands=(
                        RepositoryBuildCommand(
                            "cargo-check",
                            ("cargo", "check", "--offline"),
                            ".",
                            (),
                            network=False,
                        ),
                    ),
                    toolchains=(_id("cargo"), _id("rustc")),
                    external_input_variables=("EXT_ASSETS",),
                )
                return RetainedLibraryGatePolicyV2(common, custody)

            policy_a = make_policy(2 * 1024 * 1024)
            policy_b = make_policy(4 * 1024 * 1024)
            env = {
                "CARGO_HOME": str(cargo_home),
                "EXT_ASSETS": str(ext_root),
            }
            scope_a = capture_retained_cargo_input_scope_v2(
                workspace, policy=policy_a, environment=env
            )
            scope_b = capture_retained_cargo_input_scope_v2(
                workspace, policy=policy_b, environment=env
            )
            # Custody budget enters the policy AND input-scope identity chain.
            self.assertNotEqual(policy_a.identity, policy_b.identity)
            self.assertNotEqual(scope_a.identity, scope_b.identity)
            scope_a.require_unchanged(environment=env)

            # Mutating an arbitrary file outside registry/git in CARGO_HOME is caught.
            (cargo_home / "custom-subdir" / "extra.dat").write_bytes(b"drifted!!")
            with self.assertRaises(ValueError):
                scope_a.require_unchanged(environment=env)

            # Mutating external root is also caught.
            scope_c = capture_retained_cargo_input_scope_v2(
                workspace, policy=policy_a, environment=env
            )
            (ext_root / "artifact.bin").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                scope_c.require_unchanged(environment=env)


if __name__ == "__main__":
    unittest.main()
