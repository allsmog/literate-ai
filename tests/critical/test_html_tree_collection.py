"""Bounded generation collection: retention bounds, safety refusals, and reclamation."""

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from literate_ai.adapters import html_tree_collection as collection
from literate_ai.adapters import html_tree_freshness as freshness_mod
from literate_ai.adapters import html_tree_render as render_mod
from literate_ai.adapters import html_tree_rerender_apply as rerender_apply
from literate_ai.adapters import html_tree_rerender_plan as rerender_plan
from literate_ai.adapters.html_tree_freshness import check_published_html_tree
from literate_ai.adapters.html_tree_publication_status import (
    observe_html_tree_publication_status,
)
from literate_ai.cli import render_tree as cli
from literate_ai.contracts import canonical_identity
from literate_ai.schema_catalog import schema_catalog_root
from tests.support import fixtures_html_tree_restart_observation as fixtures
from tests.support.fixtures_test_cli_component_locks import _run


@unittest.skipUnless(
    os.name == "posix", "generation collection requires native custody"
)
class HtmlTreeCollectionTests(unittest.TestCase):
    setUp = fixtures.HtmlTreeRestartObservationFixtures.setUp
    case = fixtures.HtmlTreeRestartObservationFixtures.case
    publish = fixtures.HtmlTreeRestartObservationFixtures.publish
    snapshot = fixtures.HtmlTreeRestartObservationFixtures.snapshot

    def _validator(self, schema_id: str) -> Draft202012Validator:
        documents = [
            json.loads(p.read_bytes())
            for version in ("v1", "v2")
            for p in schema_catalog_root(version).glob("*.schema.json")
        ]
        registry = Registry().with_resources(
            (d["$id"], Resource.from_contents(d)) for d in documents
        )
        return Draft202012Validator({"$ref": schema_id}, registry=registry)

    def _run_cli(self, case, *extra_flags: str):
        args = [
            "render",
            "tree",
            "--root",
            str(case.source),
            "--declaration",
            str(case.source.parent / "declaration.json"),
            *extra_flags,
            "--json",
        ]
        with (
            patch.object(
                cli,
                "resolve_user_paths",
                return_value=SimpleNamespace(state_root=case.state),
            ),
            patch.object(freshness_mod, "_framework", render_mod._framework),
        ):
            return _run(args)

    def _publish_three_generations(self, name: str):
        case = self.case(name)
        self.publish(case)
        g1 = next(case.namespace.glob("g-*")).name
        digests = [g1.removeprefix("g-")]
        for version in (b"second generation\n", b"third generation\n"):
            (case.source / "payload.txt").write_bytes(version)
            plan = rerender_plan.plan_html_tree_rerender(
                case.source,
                case.declaration,
                state_root=case.state,
                require_declaration_current=case.guard,
            )
            pub = rerender_apply.apply_html_tree_rerender(
                case.source,
                case.declaration,
                acknowledged_plan_identity=canonical_identity(plan),
                state_root=case.state,
                require_declaration_current=case.guard,
            )
            digests.append(pub["generation_manifest"]["digest"])
        return case, digests

    def test_collect_prunes_oldest_and_preserves_active_and_foreign(
        self,
    ):
        case, digests = self._publish_three_generations("collect-happy-path")
        # Create a sibling file before collecting to prove collection preserves it.
        foreign = case.index.parent / "operator-notes.txt"
        foreign.write_bytes(b"keep this foreign file\n")

        # Plan retaining 2 generations -> collects only oldest (digests[0]).
        code, plan2_res, err = self._run_cli(
            case, "--collect-plan", "--retain-generations", "2"
        )
        self.assertEqual(code, 0, (plan2_res, err))
        self._validator(
            "literate-ai/retained-tree-html-collection-plan-result@1"
        ).validate(plan2_res["result"])
        plan2 = plan2_res["result"]["plan"]
        self.assertEqual(plan2["retain_generations"], 2)
        self.assertEqual(len(plan2["collectible_generations"]), 1)
        self.assertEqual(
            plan2["collectible_generations"][0]["generation_manifest"]["digest"],
            digests[0],
        )
        self.assertEqual(plan2["active_generation_manifest"]["digest"], digests[2])

        # Apply acknowledged collection for retain=2.
        code, col2_res, err = self._run_cli(
            case,
            "--collect",
            "--retain-generations",
            "2",
            "--ack-plan",
            plan2_res["result"]["plan_identity"],
        )
        self.assertEqual(code, 0, (col2_res, err))
        self._validator(
            "literate-ai/retained-tree-html-collection-apply-result@1"
        ).validate(col2_res["result"])
        col2 = col2_res["result"]["collection"]
        self.assertEqual(col2["remaining_generation_count"], 2)
        self.assertTrue(col2["active_generation_preserved"])
        self.assertFalse((case.namespace / ("g-" + digests[0])).exists())
        self.assertTrue((case.namespace / ("g-" + digests[1])).exists())
        self.assertTrue((case.namespace / ("g-" + digests[2])).exists())
        self.assertEqual(foreign.read_bytes(), b"keep this foreign file\n")

        # Prune down to retain=1 (default): collects digests[1], keeps digests[2].
        code, plan1_res, err = self._run_cli(case, "--collect-plan")
        self.assertEqual(code, 0, (plan1_res, err))
        code, col1_res, err = self._run_cli(
            case, "--collect", "--ack-plan", plan1_res["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, (col1_res, err))
        self.assertEqual(
            col1_res["result"]["collection"]["remaining_generation_count"], 1
        )
        self.assertFalse((case.namespace / ("g-" + digests[1])).exists())
        self.assertTrue((case.namespace / ("g-" + digests[2])).exists())
        self.assertEqual(foreign.read_bytes(), b"keep this foreign file\n")

        # Remove post-render sibling (output_root == source_root in this fixture)
        # so --check and --publication-status verify exact source+active parity.
        foreign.unlink()
        with patch.object(freshness_mod, "_framework", render_mod._framework):
            fresh = check_published_html_tree(
                case.source, case.declaration, require_declaration_current=case.guard
            )
        self.assertEqual(fresh["generation_manifest"]["digest"], digests[2])
        status = observe_html_tree_publication_status(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
        )
        self.assertEqual(status["generation_manifest"]["digest"], digests[2])

        # Further collection at retain=1 plans 0 collectible and apply refuses.
        code, empty_plan, err = self._run_cli(case, "--collect-plan")
        self.assertEqual(code, 0, (empty_plan, err))
        self.assertFalse(empty_plan["result"]["plan"]["collection_needed"])
        self.assertEqual(empty_plan["result"]["plan"]["collectible_generations"], [])
        code, empty_apply, _ = self._run_cli(
            case, "--collect", "--ack-plan", empty_plan["result"]["plan_identity"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(
            empty_apply["result"]["refusal"]["code"],
            "html.tree.no-superseded-generations-to-collect",
        )

    def test_collection_works_when_source_changed_and_unblocks_next_rerender(self):
        case, digests = self._publish_three_generations("collect-after-source-edit")
        # Edit source before collecting (reclaiming space before next rerender).
        (case.source / "payload.txt").write_bytes(b"fourth generation content\n")

        code, cplan, err = self._run_cli(case, "--collect-plan")
        self.assertEqual(code, 0, (cplan, err))
        self.assertEqual(len(cplan["result"]["plan"]["collectible_generations"]), 2)
        code, capply, err = self._run_cli(
            case, "--collect", "--ack-plan", cplan["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, (capply, err))
        self.assertEqual(
            capply["result"]["collection"]["remaining_generation_count"], 1
        )

        # Follow immediately with --rerender-plan and --rerender --ack-plan!
        code, rplan, err = self._run_cli(case, "--rerender-plan")
        self.assertEqual(code, 0, (rplan, err))
        code, rapply, err = self._run_cli(
            case, "--rerender", "--ack-plan", rplan["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, (rapply, err))
        self.assertEqual(
            rapply["result"]["publication"]["retained_generation_count"], 2
        )
        self.assertTrue((case.namespace / ("g-" + digests[2])).exists())

    def test_refuses_invalid_bounds_symlinks_foreign_files_hardlinks_and_bad_ack(self):
        case, digests = self._publish_three_generations("collect-safety-refusals")
        oldest_dir = case.namespace / ("g-" + digests[0])

        # Invalid retention bounds refuse.
        for bad in ("0", "-1", "17"):
            code, res, _ = self._run_cli(
                case, "--collect-plan", "--retain-generations", bad
            )
            self.assertEqual(code, 1, res)
            self.assertEqual(
                res["result"]["refusal"]["code"],
                "html.tree.collection-retain-generations-invalid",
            )

        # --retain-generations on non-collection action refuses.
        code, res, _ = self._run_cli(case, "--check", "--retain-generations", "1")
        self.assertEqual(code, 1, res)

        # Missing / wrong --ack-plan refuses without deleting anything.
        before = self.snapshot(case.source.parent)
        code, _, _ = self._run_cli(case, "--collect")
        self.assertEqual(code, 1)
        code, _, _ = self._run_cli(
            case, "--collect", "--ack-plan", case.acknowledgement.uri
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.snapshot(case.source.parent), before)

        # Symlink inside candidate generation refuses without unlinking anything.
        escape_link = oldest_dir / "escape.html"
        os.symlink(case.source / "payload.txt", escape_link)
        code, res, _ = self._run_cli(case, "--collect-plan")
        self.assertEqual(code, 1, res)
        self.assertTrue(escape_link.is_symlink())
        self.assertTrue((case.source / "payload.txt").exists())
        escape_link.unlink()

        # Foreign file inside candidate generation refuses and is preserved.
        foreign_in_gen = oldest_dir / "foreign.txt"
        foreign_in_gen.write_bytes(b"preserve me\n")
        code, res, _ = self._run_cli(case, "--collect-plan")
        self.assertEqual(code, 1, res)
        self.assertEqual(foreign_in_gen.read_bytes(), b"preserve me\n")
        foreign_in_gen.unlink()

        # Hardlinked member inside candidate generation refuses (st_nlink > 1).
        target_html = next(oldest_dir.glob("d-*.html"))
        hardlink = case.index.parent / "hardlink-alias.html"
        os.link(target_html, hardlink)
        try:
            code, res, _ = self._run_cli(case, "--collect-plan")
            self.assertEqual(code, 1, res)
            self.assertTrue(target_html.exists())
            self.assertTrue(hardlink.exists())
        finally:
            hardlink.unlink()

        # Once clean, collection plan succeeds.
        plan = collection.plan_html_tree_collection(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
            retain_generations=1,
        )
        self.assertEqual(len(plan["collectible_generations"]), 2)


if __name__ == "__main__":
    unittest.main()
