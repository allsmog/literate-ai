"""Acknowledged rerender publication, custody verification, and fail-closed refusals."""

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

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


@unittest.skipUnless(os.name == "posix", "rerender apply requires native custody")
class HtmlTreeRerenderApplyTests(unittest.TestCase):
    setUp = fixtures.HtmlTreeRestartObservationFixtures.setUp
    case = fixtures.HtmlTreeRestartObservationFixtures.case
    publish = fixtures.HtmlTreeRestartObservationFixtures.publish
    recorded = fixtures.HtmlTreeRestartObservationFixtures.recorded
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

    def _changed(self, name: str, content: bytes = b"updated source content\n"):
        case = self.case(name)
        self.publish(case)
        (case.source / "payload.txt").write_bytes(content)
        return case

    def test_acknowledged_rerender_publishes_new_generation_preserves_old_and_no_script(
        self,
    ):
        case = self._changed("rerender-happy-path")
        foreign = case.index.parent / "keep-foreign-sibling.txt"
        foreign.write_bytes(b"foreign sibling must remain untouched\n")
        old_index_bytes = case.index.read_bytes()
        old_generations = sorted(p.name for p in case.namespace.glob("g-*"))
        self.assertEqual(len(old_generations), 1)

        code, planned, err = self._run_cli(case, "--rerender-plan")
        self.assertEqual(code, 0, (planned, err))
        plan_id = planned["result"]["plan_identity"]

        code, applied, err = self._run_cli(case, "--rerender", "--ack-plan", plan_id)
        self.assertEqual(code, 0, (applied, err))
        body = applied["result"]
        self._validator(
            "literate-ai/retained-tree-html-rerender-apply-result@1"
        ).validate(body)
        pub = body["publication"]
        self.assertTrue(pub["published"])
        self.assertTrue(pub["previous_generation_preserved"])
        self.assertEqual(pub["retained_generation_count"], 2)
        self.assertNotEqual(
            pub["generation_manifest"], pub["previous_generation_manifest"]
        )
        self.assertNotEqual(case.index.read_bytes(), old_index_bytes)
        self.assertEqual(
            foreign.read_bytes(), b"foreign sibling must remain untouched\n"
        )

        # Both old and new immutable generations exist in namespace.
        new_generations = sorted(p.name for p in case.namespace.glob("g-*"))
        self.assertEqual(len(new_generations), 2)
        self.assertIn(old_generations[0], new_generations)
        self.assertIn("g-" + pub["generation_manifest"]["digest"], new_generations)

        # Strict no-script invariant across index.html and all generation HTML pages.
        self.assertNotIn(b"<script", case.index.read_bytes().lower())
        for html_file in case.namespace.glob("g-*/*.html"):
            self.assertNotIn(b"<script", html_file.read_bytes().lower())

        # --check and --publication-status succeed on the rerendered output.
        with patch.object(freshness_mod, "_framework", render_mod._framework):
            freshness = check_published_html_tree(
                case.source, case.declaration, require_declaration_current=case.guard
            )
        self.assertEqual(freshness["generation_manifest"], pub["generation_manifest"])
        status = observe_html_tree_publication_status(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
        )
        self.assertEqual(status["generation_manifest"], pub["generation_manifest"])
        self.assertEqual(status["source_identity"], pub["source_identity"])
        self.assertEqual(status["recorded_phase"], "published")

    def test_chained_rerenders_preserve_causal_history_and_all_generations(self):
        case = self._changed("chained-rerenders", b"version 2\n")
        code, plan1, _ = self._run_cli(case, "--rerender-plan")
        self.assertEqual(code, 0, plan1)
        code, res1, _ = self._run_cli(
            case, "--rerender", "--ack-plan", plan1["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, res1)
        self.assertEqual(res1["result"]["publication"]["retained_generation_count"], 2)

        # Edit source again and chain a second rerender.
        (case.source / "payload.txt").write_bytes(b"version 3\n")
        code, plan2, _ = self._run_cli(case, "--rerender-plan")
        self.assertEqual(code, 0, plan2)
        self.assertEqual(
            plan2["result"]["plan"]["previous_generation_manifest"],
            res1["result"]["publication"]["generation_manifest"],
        )
        code, res2, _ = self._run_cli(
            case, "--rerender", "--ack-plan", plan2["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, res2)
        self.assertEqual(res2["result"]["publication"]["retained_generation_count"], 3)
        self.assertEqual(len(list(case.namespace.glob("g-*"))), 3)

        code, status_res, _ = self._run_cli(case, "--publication-status")
        self.assertEqual(code, 0, status_res)
        self.assertEqual(
            status_res["result"]["observation"]["generation_manifest"],
            res2["result"]["publication"]["generation_manifest"],
        )
        code, check_res, _ = self._run_cli(case, "--check")
        self.assertEqual(code, 0, check_res)

    def test_refuses_unacknowledged_mismatched_stale_and_tampered_plans(self):
        case = self._changed("rerender-refusals")
        plan = rerender_plan.plan_html_tree_rerender(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
        )
        plan_id = canonical_identity(plan).uri
        before = self.snapshot(case.source.parent)

        # Missing --ack-plan refuses.
        code, res, _ = self._run_cli(case, "--rerender")
        self.assertEqual(code, 1)
        self.assertEqual(
            res["result"]["refusal"]["code"],
            "html.tree.explicit-plan-acknowledgement-required",
        )
        self.assertEqual(self.snapshot(case.source.parent), before)

        # Wrong / initial-plan digest refuses.
        code, res, _ = self._run_cli(
            case, "--rerender", "--ack-plan", case.acknowledgement.uri
        )
        self.assertEqual(code, 1)
        self.assertEqual(
            res["result"]["refusal"]["code"],
            "html.tree.rerender-plan-acknowledgement-mismatch",
        )
        self.assertEqual(self.snapshot(case.source.parent), before)

        # Mutually exclusive flags refuse.
        for bad_flags in (
            ["--rerender", "--ack-plan", plan_id, "--retain-generations", "1"],
            ["--rerender", "--ack-plan", plan_id, "--attempt", "a" * 32],
        ):
            code, _, _ = self._run_cli(case, *bad_flags)
            self.assertNotEqual(code, 0)
        self.assertEqual(self.snapshot(case.source.parent), before)

        # Stale plan after source edit refuses.
        (case.source / "payload.txt").write_bytes(b"edited after planning\n")
        after_edit = self.snapshot(case.source.parent)
        code, res, _ = self._run_cli(case, "--rerender", "--ack-plan", plan_id)
        self.assertEqual(code, 1)
        self.assertEqual(
            res["result"]["refusal"]["code"],
            "html.tree.rerender-plan-acknowledgement-mismatch",
        )
        self.assertEqual(self.snapshot(case.source.parent), after_edit)

    def test_refuses_foreign_namespace_file_and_tampered_index_without_deletion(self):
        case = self._changed("rerender-foreign-file")
        plan = rerender_plan.plan_html_tree_rerender(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
        )
        plan_id = canonical_identity(plan).uri
        intruder = case.namespace / "foreign-note.txt"
        intruder.write_bytes(b"do not delete me\n")
        before = self.snapshot(case.source.parent)
        code, res, _ = self._run_cli(case, "--rerender", "--ack-plan", plan_id)
        self.assertEqual(code, 1, res)
        self.assertEqual(intruder.read_bytes(), b"do not delete me\n")
        self.assertEqual(self.snapshot(case.source.parent), before)

        # Remove intruder, then replace index.html with equal-byte foreign inode.
        intruder.unlink()
        foreign = case.index.parent / "foreign-index"
        foreign.write_bytes(case.index.read_bytes())
        foreign.chmod(case.index.stat().st_mode & 0o777)
        os.replace(foreign, case.index)
        before_tamper = self.snapshot(case.source.parent)
        code, res, _ = self._run_cli(case, "--rerender", "--ack-plan", plan_id)
        self.assertEqual(code, 1, res)
        self.assertEqual(self.snapshot(case.source.parent), before_tamper)

    def test_refuses_reverting_generation_and_preserves_concurrent_source(
        self,
    ):
        case = self.case("rerender-reverted-gen")
        initial_payload = (case.source / "payload.txt").read_bytes()
        self.publish(case)
        (case.source / "payload.txt").write_bytes(b"v2\n")
        code, plan1, _ = self._run_cli(case, "--rerender-plan")
        self.assertEqual(code, 0)
        code, res1, _ = self._run_cli(
            case, "--rerender", "--ack-plan", plan1["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, res1)

        # Reverting source to already-retained initial generation refuses fail-closed.
        (case.source / "payload.txt").write_bytes(initial_payload)
        code, rev_plan, err = self._run_cli(case, "--rerender-plan")
        self.assertEqual(code, 0, (rev_plan, err))
        code, rev_apply, _ = self._run_cli(
            case, "--rerender", "--ack-plan", rev_plan["result"]["plan_identity"]
        )
        self.assertEqual(code, 1, rev_apply)
        self.assertEqual(
            rev_apply["result"]["refusal"]["code"],
            "html.tree.rerender-generation-already-retained",
        )

        # Clean up aborted rerender attempt via recovery, then test concurrent edit.
        code, rec_plan, err = self._run_cli(case, "--recovery-plan")
        self.assertEqual(code, 0, (rec_plan, err))
        code, rec_apply, err = self._run_cli(
            case, "--recover", "--ack-plan", rec_plan["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, (rec_apply, err))

        # Source changes mid-apply during capture: refuses and preserves new file.
        (case.source / "payload.txt").write_bytes(b"v3\n")
        plan2 = rerender_plan.plan_html_tree_rerender(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
        )
        plan2_id = canonical_identity(plan2)
        actual_capture = rerender_apply._capture_composed_native_tree
        concurrent = case.source / "concurrent.txt"
        triggered = []

        def inject_concurrent_edit(*args, **kwargs):
            if not triggered:
                triggered.append(True)
                concurrent.write_bytes(b"preserve concurrent write\n")
            return actual_capture(*args, **kwargs)

        with patch.object(
            rerender_apply, "_capture_composed_native_tree", inject_concurrent_edit
        ):
            with self.assertRaisesRegex(ValueError, "rerender-source-changed"):
                rerender_apply.apply_html_tree_rerender(
                    case.source,
                    case.declaration,
                    acknowledged_plan_identity=plan2_id,
                    state_root=case.state,
                    require_declaration_current=case.guard,
                )
        self.assertEqual(concurrent.read_bytes(), b"preserve concurrent write\n")


if __name__ == "__main__":
    unittest.main()
