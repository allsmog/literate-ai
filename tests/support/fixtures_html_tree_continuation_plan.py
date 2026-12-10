"""Shared native tree HTML fixture helpers; no test cases live here."""

import json
import os
import unittest

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from literate_ai.adapters import html_tree_recovery_plan as planning
from literate_ai.schema_catalog import schema_catalog_root
from tests.support import fixtures_html_tree_recovery_status as fixtures


@unittest.skipUnless(os.name == "posix", "continuation requires native POSIX custody")
class HtmlTreeContinuationPlanFixtures(unittest.TestCase):
    setUp = fixtures.HtmlTreeRecoveryStatusFixtures.setUp
    case = fixtures.HtmlTreeRecoveryStatusFixtures.case
    publish = fixtures.HtmlTreeRecoveryStatusFixtures.publish
    recorded = fixtures.HtmlTreeRecoveryStatusFixtures.recorded
    interrupted = fixtures.HtmlTreeRecoveryStatusFixtures.interrupted
    snapshot = fixtures.HtmlTreeRecoveryStatusFixtures.snapshot
    files = fixtures.HtmlTreeRecoveryStatusFixtures.files
    plan = fixtures.HtmlTreeRecoveryStatusFixtures.plan
    recover = fixtures.HtmlTreeRecoveryStatusFixtures.recover
    crashed = fixtures.HtmlTreeRecoveryStatusFixtures.crashed

    def continuation(self, info):
        return planning.plan_html_tree_recovery(
            info.case.source,
            info.case.declaration,
            state_root=info.case.state,
            require_declaration_current=info.case.guard,
            recovery_attempt=info.attempt,
        )

    def arguments(self, info):
        return [
            "render",
            "tree",
            "--root",
            str(info.case.source),
            "--declaration",
            str(info.case.source.parent / "declaration.json"),
            "--recovery-plan",
            "--attempt",
            info.attempt,
            "--json",
        ]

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
            {"$ref": "literate-ai/retained-tree-html-continuation-plan-result@1"},
            registry=registry,
        )


__all__ = ["HtmlTreeContinuationPlanFixtures"]
