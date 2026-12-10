"""The mock Rust fixture root refuses ambient Cargo configuration loudly."""

from __future__ import annotations

import os
import stat
import unittest
from pathlib import Path

from tests.support.rust_fixture_root import (
    RUST_FIXTURE_ROOT_ENVIRONMENT,
    AmbientCargoConfigurationError,
    cargo_configuration_ancestors,
    default_rust_fixture_parent,
    owned_rust_fixture_root,
)


@unittest.skipUnless(os.name == "posix", "owned POSIX fixture root")
class RustFixtureRootTests(unittest.TestCase):
    def setUp(self):
        # The private tree for these cases is itself an owned root outside $HOME.
        self.tree = owned_rust_fixture_root(self, prefix="rust fixture root test ")

    def owned(self, parent: Path, case=None):
        return owned_rust_fixture_root(
            case or self,
            prefix="probe ",
            environment={RUST_FIXTURE_ROOT_ENVIRONMENT: str(parent)},
        )

    def test_refuses_parent_whose_ancestor_holds_cargo_configuration(self):
        for name in ("config.toml", "config"):
            with self.subTest(name=name):
                ancestor = self.tree / ("operator-" + name.replace(".", "-"))
                (ancestor / ".cargo").mkdir(parents=True)
                (ancestor / ".cargo" / name).write_text(
                    '[build]\nrustc-wrapper="ambient"\n'
                )
                parent = ancestor / "volume/tmp"
                parent.mkdir(parents=True)
                before = sorted(parent.iterdir())
                with self.assertRaises(AmbientCargoConfigurationError) as caught:
                    self.owned(parent)
                message = str(caught.exception)
                self.assertIn(str(ancestor / ".cargo" / name), message)
                self.assertIn(RUST_FIXTURE_ROOT_ENVIRONMENT, message)
                # Refused before any fixture root is created.
                self.assertEqual(sorted(parent.iterdir()), before)

    def test_dangling_configuration_link_is_still_ambient(self):
        ancestor = self.tree / "linked"
        (ancestor / ".cargo").mkdir(parents=True)
        (ancestor / ".cargo/config.toml").symlink_to(ancestor / "missing")
        (ancestor / "child").mkdir()
        self.assertEqual(
            cargo_configuration_ancestors(ancestor / "child"),
            (ancestor / ".cargo/config.toml",),
        )
        with self.assertRaises(AmbientCargoConfigurationError):
            self.owned(ancestor / "child")

    def test_clean_override_yields_private_child_and_cleans_up(self):
        parent = self.tree / "clean"
        parent.mkdir()
        inner = unittest.TestCase()
        root = self.owned(parent, inner)
        self.assertEqual(root.parent, parent.resolve())
        self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
        self.assertEqual(cargo_configuration_ancestors(root), ())
        (root / "tools").mkdir()
        (root / "tools/cargo").write_bytes(b"protocol fixture; never executed\n")
        inner.doCleanups()
        self.assertFalse(root.exists())

    def test_relative_override_is_refused(self):
        with self.assertRaises(AmbientCargoConfigurationError):
            owned_rust_fixture_root(
                self,
                prefix="probe ",
                environment={RUST_FIXTURE_ROOT_ENVIRONMENT: "relative/root"},
            )

    def test_default_parent_ignores_tmpdir(self):
        inner = unittest.TestCase()
        root = owned_rust_fixture_root(inner, prefix="probe ", environment={})
        self.addCleanup(inner.doCleanups)
        self.assertEqual(root.parent, default_rust_fixture_parent().resolve())
        self.assertEqual(default_rust_fixture_parent(), Path("/tmp"))


if __name__ == "__main__":
    unittest.main()
