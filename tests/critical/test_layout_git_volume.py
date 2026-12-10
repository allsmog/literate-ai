"""Layout Git discovery stops at a filesystem boundary."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from literate_ai.adapters.project_layout_planning import _git_state


class LayoutGitVolumeTests(unittest.TestCase):
    def test_marker_on_another_volume_is_not_this_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / ".git").mkdir()
            root = base / "project"
            root.mkdir()

            def device(path: Path) -> int:
                return 1 if Path(path).resolve() == root else 2

            with (
                patch(
                    "literate_ai.adapters.project_layout_planning._directory_device",
                    side_effect=device,
                ),
                patch(
                    "literate_ai.adapters.project_layout_planning.run_bounded_process"
                ) as git,
            ):
                self.assertIsNone(_git_state(root))
            git.assert_not_called()

    def test_marker_on_the_same_volume_remains_index_authority(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / ".git").mkdir()
            root = base / "project"
            root.mkdir()
            completed = SimpleNamespace(returncode=0, stdout=b"head")
            with (
                patch(
                    "literate_ai.adapters.project_layout_planning._directory_device",
                    return_value=1,
                ),
                patch(
                    "literate_ai.adapters.project_layout_planning.run_bounded_process",
                    return_value=completed,
                ),
            ):
                state = _git_state(root)
            self.assertIsNotNone(state)
            assert state is not None
            self.assertIn("head", state)
            self.assertTrue(state["head"].startswith("sha256:"))
