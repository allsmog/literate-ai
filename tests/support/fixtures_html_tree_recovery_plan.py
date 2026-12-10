"""Shared native tree HTML fixture helpers; no test cases live here."""

import json
import os
import unittest

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from literate_ai.adapters import html_tree_recovery_plan as recovery
from literate_ai.schema_catalog import schema_catalog_root
from tests.support import fixtures_html_tree_recovery_source as fixtures


@unittest.skipUnless(os.name == "posix", "recovery planning requires native custody")
class HtmlTreeRecoveryPlanFixtures(unittest.TestCase):
    setUp = fixtures.HtmlTreeRecoverySourceFixtures.setUp
    case = fixtures.HtmlTreeRecoverySourceFixtures.case
    publish = fixtures.HtmlTreeRecoverySourceFixtures.publish
    recorded = fixtures.HtmlTreeRecoverySourceFixtures.recorded
    interrupted = fixtures.HtmlTreeRecoverySourceFixtures.interrupted
    snapshot = fixtures.HtmlTreeRecoverySourceFixtures.snapshot
    files = fixtures.HtmlTreeRecoverySourceFixtures.files

    def plan(self, info):
        return recovery.plan_html_tree_recovery(
            info.case.source,
            info.case.declaration,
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
            {"$ref": "literate-ai/retained-tree-html-recovery-plan-result@1"},
            registry=registry,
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
            "--json",
        ]


__all__ = ["HtmlTreeRecoveryPlanFixtures"]
