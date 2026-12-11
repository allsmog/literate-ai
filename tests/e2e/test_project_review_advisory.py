"""Narrative review metadata must not replace structural project authority."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from literate_ai.adapters.project_validation import FilesystemProjectValidationAdapter
from tests.support.fixtures_test_project_cli import invoke


class ProjectReviewAdvisoryTests(unittest.TestCase):
    def initialize(self, root: Path) -> None:
        status, result = invoke("init", str(root), "--flavor", "python")
        self.assertEqual(status, 0, result)

    def test_stale_marker_is_advisory_but_actual_authority_still_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "project"
            self.initialize(root)
            adapter = FilesystemProjectValidationAdapter()
            previous = adapter.authority_identity(root)
            guide = root / "litai/docs/user/framework-flow.md"
            guide.write_text(guide.read_text() + "\nUpdated narrative.\n")
            before = {
                p.relative_to(root): p.read_bytes()
                for p in root.rglob("*")
                if p.is_file()
            }

            status, envelope = invoke("project", "validate", str(root))

            self.assertEqual(status, 0, envelope)
            review = envelope["result"]["authority_review"]
            self.assertEqual(review["state"], "stale")
            current = adapter.authority_identity(root)
            self.assertNotEqual(previous, current)
            self.assertEqual(current.uri, review["authority_identity"])
            self.assertEqual(
                before,
                {
                    p.relative_to(root): p.read_bytes()
                    for p in root.rglob("*")
                    if p.is_file()
                },
            )

    def test_missing_marker_does_not_hide_a_structurally_invalid_project(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "project"
            self.initialize(root)
            trace = root / "litai/docs/architecture/design-traceability.md"
            trace.write_text(
                re.sub(
                    r"<!--\s*literate-ai:authority-reviewed sha256:[0-9a-f]{64}\s*-->",
                    "",
                    trace.read_text(),
                )
            )
            status, envelope = invoke("project", "validate", str(root))
            self.assertEqual(status, 0, envelope)
            self.assertEqual(envelope["result"]["authority_review"]["state"], "missing")

            manifest = root / "litai/literate.project.json"
            value = json.loads(manifest.read_text())
            value["project_id"] = 42
            manifest.write_text(json.dumps(value))
            status, envelope = invoke("project", "validate", str(root))
            self.assertNotEqual(status, 0)
            self.assertEqual(envelope["error"]["code"], "project.manifest_invalid")


if __name__ == "__main__":
    unittest.main()
