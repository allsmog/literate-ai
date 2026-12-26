"""Retained release review cannot select an unrelated or changed policy."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters import retained_project_release as release
from literate_ai.adapters.retained_project_inputs import (
    discover_retained_project_inputs,
)
from literate_ai.adapters.retained_project_metadata import (
    read_retained_project_document,
)
from literate_ai.contracts import ContentIdentity, canonical_identity
from literate_ai.contracts.retained_project import RetainedProjectLimits
from literate_ai.project_releases import ReleasePolicy


class RetainedProjectReleasePolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        repository = Path(__file__).resolve().parents[2]
        (self.root / "literate.project.json").write_bytes(
            (repository / "literate.project.json").read_bytes()
        )
        self.path = self.root / "literate.release.json"
        self.path.write_bytes((repository / "literate.release.json").read_bytes())
        self.capture()

    def capture(self, path="literate.release.json"):
        self.manifest = discover_retained_project_inputs(
            self.root, {path: "release-policy"}, RetainedProjectLimits(10, 65536, 65536)
        )
        self.expected = ContentIdentity.parse_uri(
            "sha256:" + self.manifest.members[0].sha256
        )

    def read(self):
        return release.read_retained_project_release_policy(
            self.root, self.manifest, self.expected
        )

    def test_current_reviewed_policy_uses_existing_release_owner(self):
        expected = ReleasePolicy.from_dict(json.loads(self.path.read_bytes()))
        self.assertEqual(self.read(), replace(expected, default_branch="main"))

    def test_conflicting_repository_release_branch_refuses(self):
        policy = json.loads(self.path.read_bytes())
        policy["default_branch"] = "different"
        self.path.write_text(json.dumps(policy))
        self.capture()
        with self.assertRaisesRegex(ValueError, "default_branch differs"):
            self.read()

    def test_another_hashed_policy_is_not_configured_release_authority(self):
        (self.root / "alternative.json").write_bytes(self.path.read_bytes())
        self.capture("alternative.json")
        with self.assertRaisesRegex(ValueError, "configured-policy-input-required"):
            self.read()

    def test_stale_reviewed_bytes_or_identity_refuse(self):
        self.expected = canonical_identity("different policy")
        with self.assertRaisesRegex(ValueError, "configured-policy-input-required"):
            self.read()
        self.capture()
        self.path.write_bytes(self.path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "document-changed"):
            self.read()

    def test_duplicate_keys_and_invalid_release_policy_refuse(self):
        for content in (b'{"schema":"one","schema":"two"}', b"{}"):
            with self.subTest(content=content):
                self.path.write_bytes(content)
                self.capture()
                with self.assertRaises(ValueError):
                    self.read()

    def test_non_utf8_policy_refuses_even_with_matching_identity(self):
        self.path.write_bytes(self.path.read_text(encoding="utf-8").encode("utf-16"))
        self.capture()
        with self.assertRaisesRegex(ValueError, "document-invalid"):
            self.read()

    def test_contained_policy_requires_exact_location_and_rejects_root_shadow(self):
        root_policy = self.path
        framework = self.root / "litai"
        framework.mkdir()
        manifest_path = self.root / "literate.project.json"
        configuration = json.loads(manifest_path.read_bytes())
        configuration["framework_directory"] = "litai"
        (framework / manifest_path.name).write_text(json.dumps(configuration))
        manifest_path.unlink()
        self.path = root_policy.rename(framework / root_policy.name)
        contained_path = "litai/literate.release.json"
        self.capture(contained_path)
        self.assertEqual(self.read().default_branch, "main")

        alternative = framework / "alternative.json"
        alternative.write_bytes(self.path.read_bytes())
        self.capture("litai/alternative.json")
        with self.assertRaisesRegex(ValueError, "configured-policy-input-required"):
            self.read()

        self.capture(contained_path)
        root_policy.write_bytes(self.path.read_bytes())
        with self.assertRaisesRegex(
            ValueError, "shadows the declared contained policy"
        ):
            self.read()
        root_policy.unlink()
        self.path.write_bytes(self.path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "document-changed"):
            self.read()

    def test_change_during_policy_validation_is_detected(self):
        parse = release.parse_configured_release_policy

        def changed(document, repository_policy):
            result = parse(document, repository_policy)
            self.path.write_bytes(self.path.read_bytes() + b"\n")
            return result

        with (
            patch.object(
                release, "parse_configured_release_policy", side_effect=changed
            ),
            self.assertRaisesRegex(ValueError, "document-changed"),
        ):
            self.read()

    def test_metadata_reader_keeps_policy_budget(self):
        with self.assertRaises(ValueError):
            read_retained_project_document(
                self.root, self.manifest.members[0], maximum_bytes=64
            )
