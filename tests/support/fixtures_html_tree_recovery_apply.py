"""Shared native tree HTML fixture helpers; no test cases live here."""

import json
import os
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from literate_ai.adapters import html_tree_recovery_apply as apply
from literate_ai.adapters import html_tree_render as render
from literate_ai.adapters.html_framework import HtmlFrameworkObservation
from literate_ai.contracts import canonical_identity
from literate_ai.schema_catalog import schema_catalog_root
from tests.support import fixtures_html_tree_recovery_plan as fixtures


@unittest.skipUnless(os.name == "posix", "recovery publication requires POSIX")
class HtmlTreeRecoveryApplyFixtures(unittest.TestCase):
    case = fixtures.HtmlTreeRecoveryPlanFixtures.case
    publish = fixtures.HtmlTreeRecoveryPlanFixtures.publish
    recorded = fixtures.HtmlTreeRecoveryPlanFixtures.recorded
    interrupted = fixtures.HtmlTreeRecoveryPlanFixtures.interrupted
    snapshot = fixtures.HtmlTreeRecoveryPlanFixtures.snapshot
    files = fixtures.HtmlTreeRecoveryPlanFixtures.files
    plan = fixtures.HtmlTreeRecoveryPlanFixtures.plan

    def setUp(self):
        fixtures.HtmlTreeRecoveryPlanFixtures.setUp(self)
        framework = render._framework()
        self.enterContext(
            patch.object(
                render,
                "observe_html_framework",
                return_value=HtmlFrameworkObservation(
                    framework.framework_distribution_identity,
                    framework.schema_catalog_release,
                ),
            )
        )

    def recover(self, info, *, acknowledgement=None):
        identity = (
            canonical_identity(self.plan(info))
            if acknowledgement is None
            else acknowledgement
        )
        return apply.apply_html_tree_recovery(
            info.case.source,
            info.case.declaration,
            acknowledged_plan_identity=identity,
            state_root=info.case.state,
            require_declaration_current=info.case.guard,
        )

    def validator(self):
        documents = [
            json.loads(path.read_bytes())
            for version in ("v1", "v2")
            for path in schema_catalog_root(version).glob("*.schema.json")
        ]
        registry = Registry().with_resources(
            (d["$id"], Resource.from_contents(d)) for d in documents
        )
        return Draft202012Validator(
            {"$ref": "literate-ai/retained-tree-html-recovery-apply-result@1"},
            registry=registry,
        )


__all__ = ["HtmlTreeRecoveryApplyFixtures"]
