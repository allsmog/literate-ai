"""Cold recovery, continuation, cleanup-replay, and status for interrupted rerenders."""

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


class _SimulatedCrash(RuntimeError):
    pass


@unittest.skipUnless(os.name == "posix", "rerender recovery requires native custody")
class HtmlTreeRerenderRecoveryTests(unittest.TestCase):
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

    def _prepare_rerender(self, name: str, content: bytes = b"new rerender payload\n"):
        case = self.case(name)
        self.publish(case)
        (case.source / "payload.txt").write_bytes(content)
        plan = rerender_plan.plan_html_tree_rerender(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
        )
        return case, canonical_identity(plan)

    def test_interrupted_before_staged_journal_cleans_stage_and_refuses_foreign(
        self,
    ):
        case, plan_id = self._prepare_rerender("crash-before-0002")
        old_index = case.index.read_bytes()

        # Simulate crash immediately after staging files, before 0002.json is written.
        with patch.object(
            rerender_apply,
            "_retain_provisional_file_custody",
            side_effect=_SimulatedCrash("crash before 0002"),
        ):
            with self.assertRaises(_SimulatedCrash):
                rerender_apply.apply_html_tree_rerender(
                    case.source,
                    case.declaration,
                    acknowledged_plan_identity=plan_id,
                    state_root=case.state,
                    require_declaration_current=case.guard,
                )

        # Leftover .staging-* exists and new rerenders stay blocked until recovered.
        wrappers = sorted(p for p in case.namespace.glob(".staging-*"))
        self.assertEqual(len(wrappers), 2)
        code, blocked, _ = self._run_cli(case, "--rerender-plan")
        self.assertEqual(code, 1)
        self.assertEqual(
            blocked["result"]["refusal"]["code"],
            "html.tree.interrupted-rerender-requires-recovery",
        )

        # Foreign file inside aborted stage -> recovery plan refuses and preserves it.
        aborted_wrapper = next(w for w in wrappers if (w / "payload").is_dir())
        foreign = aborted_wrapper / "foreign-keep.txt"
        foreign.write_bytes(b"must not be deleted\n")
        code, refused, _ = self._run_cli(case, "--recovery-plan")
        self.assertEqual(code, 1, refused)
        self.assertEqual(foreign.read_bytes(), b"must not be deleted\n")
        foreign.unlink()

        # Clean recovery plan now succeeds and selects cleanup-aborted-rerender-stage.
        code, planned, err = self._run_cli(case, "--recovery-plan")
        self.assertEqual(code, 0, (planned, err))
        self._validator(
            "literate-ai/retained-tree-html-rerender-recovery-plan-result@1"
        ).validate(planned["result"])
        plan = planned["result"]["plan"]
        self.assertEqual(plan["action"], "cleanup-aborted-rerender-stage")
        self.assertEqual(plan["provisional_wrapper"], aborted_wrapper.name)

        # --recovery-status reports the interrupted attempt accurately.
        code, status_res, err = self._run_cli(
            case, "--recovery-status", plan["interrupted_attempt"]
        )
        self.assertEqual(code, 0, (status_res, err))
        self._validator(
            "literate-ai/retained-tree-html-rerender-recovery-status@1"
        ).validate(status_res["result"]["observation"])
        self.assertTrue(status_res["result"]["observation"]["unresolved"])
        self.assertFalse(status_res["result"]["observation"]["published"])

        # Apply acknowledged abort cleanup.
        code, recovered, err = self._run_cli(
            case, "--recover", "--ack-plan", planned["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, (recovered, err))
        self._validator(
            "literate-ai/retained-tree-html-rerender-recovery-apply-result@1"
        ).validate(recovered["result"])
        self.assertEqual(recovered["result"]["status"], "cleaned")
        self.assertTrue(recovered["result"]["publication"]["aborted_stage_cleaned"])
        self.assertFalse(aborted_wrapper.exists())
        self.assertEqual(case.index.read_bytes(), old_index)

        # Now fresh rerender plan + apply succeed cleanly.
        code, next_plan, err = self._run_cli(case, "--rerender-plan")
        self.assertEqual(code, 0, (next_plan, err))
        code, next_apply, err = self._run_cli(
            case, "--rerender", "--ack-plan", next_plan["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, (next_apply, err))
        self.assertTrue(next_apply["result"]["publication"]["published"])

    def test_interrupted_after_staged_journal_finishes_rerender_publication(self):
        case, plan_id = self._prepare_rerender("crash-after-0002-staged")

        with patch.object(
            rerender_apply,
            "publish_directory_between_owned_parents_exclusive",
            side_effect=_SimulatedCrash("crash before directory move"),
        ):
            with self.assertRaises(_SimulatedCrash):
                rerender_apply.apply_html_tree_rerender(
                    case.source,
                    case.declaration,
                    acknowledged_plan_identity=plan_id,
                    state_root=case.state,
                    require_declaration_current=case.guard,
                )

        # Wrong --ack-plan refuses without modifying output.
        before = self.snapshot(case.source.parent)
        code, bad, _ = self._run_cli(
            case, "--recover", "--ack-plan", case.acknowledgement.uri
        )
        self.assertEqual(code, 1, bad)
        self.assertEqual(self.snapshot(case.source.parent), before)

        code, planned, err = self._run_cli(case, "--recovery-plan")
        self.assertEqual(code, 0, (planned, err))
        self.assertEqual(
            planned["result"]["plan"]["action"], "finish-rerender-publication"
        )
        self.assertEqual(planned["result"]["plan"]["generation_state"], "staged")

        code, recovered, err = self._run_cli(
            case, "--recover", "--ack-plan", planned["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, (recovered, err))
        self._validator(
            "literate-ai/retained-tree-html-rerender-recovery-apply-result@1"
        ).validate(recovered["result"])
        pub = recovered["result"]["publication"]
        self.assertTrue(pub["published"])

        # Both --check and --publication-status verify the recovered publication.
        with patch.object(freshness_mod, "_framework", render_mod._framework):
            fresh = check_published_html_tree(
                case.source, case.declaration, require_declaration_current=case.guard
            )
        self.assertEqual(fresh["generation_manifest"], pub["generation_manifest"])
        status = observe_html_tree_publication_status(
            case.source,
            case.declaration,
            state_root=case.state,
            require_declaration_current=case.guard,
        )
        self.assertEqual(status["generation_manifest"], pub["generation_manifest"])

    def test_interrupted_after_generation_move_with_pending_temp_continues_index(self):
        case, plan_id = self._prepare_rerender("crash-before-index-swap")

        def crash_after_temp_stage(target, content, previous, **kwargs):
            temp = kwargs["temporary_parent"] / ".litai-html-interrupted-temp"
            temp.write_bytes(content)
            temp.chmod(0o600)
            raise _SimulatedCrash("crash after staging temp index")

        with patch.object(
            rerender_apply, "publish_html", side_effect=crash_after_temp_stage
        ):
            with self.assertRaises(_SimulatedCrash):
                rerender_apply.apply_html_tree_rerender(
                    case.source,
                    case.declaration,
                    acknowledged_plan_identity=plan_id,
                    state_root=case.state,
                    require_declaration_current=case.guard,
                )

        # If source drifts before index commit, recovery plan refuses fail-closed.
        original_payload = (case.source / "payload.txt").read_bytes()
        (case.source / "payload.txt").write_bytes(b"drifted source\n")
        code, stale, _ = self._run_cli(case, "--recovery-plan")
        self.assertEqual(code, 1)
        self.assertEqual(
            stale["result"]["refusal"]["code"], "html.tree.recovery-source-stale"
        )
        (case.source / "payload.txt").write_bytes(original_payload)

        code, planned, err = self._run_cli(case, "--recovery-plan")
        self.assertEqual(code, 0, (planned, err))
        plan = planned["result"]["plan"]
        self.assertEqual(plan["action"], "continue-rerender-index")
        self.assertEqual(plan["generation_state"], "generation-visible")
        self.assertEqual(plan["pending_temp_index"], ".litai-html-interrupted-temp")

        code, recovered, err = self._run_cli(
            case, "--recover", "--ack-plan", planned["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, (recovered, err))
        self.assertTrue(recovered["result"]["publication"]["published"])
        self.assertFalse((case.namespace / ".litai-html-interrupted-temp").exists())

        code, check_res, err = self._run_cli(case, "--check")
        self.assertEqual(code, 0, (check_res, err))
        code, pub_status, err = self._run_cli(case, "--publication-status")
        self.assertEqual(code, 0, (pub_status, err))

    def test_interrupted_after_index_commit_replays_closing_verification_and_journal(
        self,
    ):
        case, plan_id = self._prepare_rerender("crash-after-index-commit")
        real_publish_html = rerender_apply.publish_html

        def commit_then_crash(target, content, previous, **kwargs):
            real_publish_html(target, content, previous, **kwargs)
            raise _SimulatedCrash("crash after index commit before 0003.json")

        with patch.object(
            rerender_apply, "publish_html", side_effect=commit_then_crash
        ):
            with self.assertRaises(_SimulatedCrash):
                rerender_apply.apply_html_tree_rerender(
                    case.source,
                    case.declaration,
                    acknowledged_plan_identity=plan_id,
                    state_root=case.state,
                    require_declaration_current=case.guard,
                )

        code, planned, err = self._run_cli(case, "--recovery-plan")
        self.assertEqual(code, 0, (planned, err))
        plan = planned["result"]["plan"]
        self.assertEqual(plan["action"], "replay-rerender-cleanup")
        self.assertEqual(plan["index_state"], "new-committed-unrecorded")

        code, recovered, err = self._run_cli(
            case, "--recover", "--ack-plan", planned["result"]["plan_identity"]
        )
        self.assertEqual(code, 0, (recovered, err))
        self.assertTrue(recovered["result"]["publication"]["published"])

        # Recovery status for the new recovery attempt confirms completion.
        new_attempt = recovered["result"]["publication"]["attempt"]
        code, st_res, err = self._run_cli(case, "--recovery-status", new_attempt)
        self.assertEqual(code, 0, (st_res, err))
        self.assertFalse(st_res["result"]["observation"]["unresolved"])
        self.assertTrue(st_res["result"]["observation"]["published"])

        code, check_res, err = self._run_cli(case, "--check")
        self.assertEqual(code, 0, (check_res, err))
        code, pub_status, err = self._run_cli(case, "--publication-status")
        self.assertEqual(code, 0, (pub_status, err))


if __name__ == "__main__":
    unittest.main()
