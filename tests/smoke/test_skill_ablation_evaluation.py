"""Tests for the SELF-EVAL-001 blinded skill ablation evaluation harness."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from literate_ai.cli.dispatch import main
from literate_ai.projects import discover_project
from literate_ai.skill_ablation_evaluation import (
    SKILL_ABLATION_SCORECARD_SCHEMA,
    AblationArmSpec,
    AblationTaskSpec,
    ArmSummary,
    BlindedCandidatePayload,
    CrossVendorJudge,
    DeterministicProbe,
    ProbeOutcome,
    PrunePolicy,
    SkillAblationEvaluationError,
    SubjectSubmission,
    TranscriptEvent,
    audit_observer_effect_tokens,
    audit_transcript_file_opens,
    evaluate_prune_decision,
    require_no_observer_effect_tokens,
    run_blinded_skill_ablation,
    run_repository_prose_ablation_audit,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


class ObserverEffectAndIsolationTests(unittest.TestCase):
    def test_observer_effect_meta_tokens_fail_closed(self) -> None:
        clean = "Validate project entrypoints and report missing delegates."
        self.assertEqual(audit_observer_effect_tokens(clean), ())
        require_no_observer_effect_tokens(clean)

        for leaked in (
            "Run this skill ablation experiment on the control arm.",
            "Remember you are being evaluated on a blinded eval.",
            "Compare Arm A against Arm B using /no-prose.",
        ):
            with self.subTest(leaked=leaked):
                with self.assertRaises(SkillAblationEvaluationError) as caught:
                    require_no_observer_effect_tokens(leaked)
                self.assertEqual(
                    caught.exception.code, "skill_ablation.observer_effect_leak"
                )

    def test_workspace_rejects_arm_name_leak_and_path_traversal(self) -> None:
        probe = DeterministicProbe(
            "always-pass",
            "Always pass",
            lambda _ws, _sub: ProbeOutcome("always-pass", True, "ok"),
        )
        runner = lambda _ws, _prompt, _rep: SubjectSubmission(  # noqa: E731
            vendor="vendor-a",
            output_text="done",
            artifacts={},
            transcript=(),
        )
        leaking_task = AblationTaskSpec(
            task_id="leak-task",
            category="native",
            prompt="Check project layout.",
            arms={
                "full": AblationArmSpec(
                    "full", {"domain_only/SKILL.md": b"---\nname: x\n---\n# X\n"}
                )
            },
            probes=(probe,),
        )
        with self.assertRaises(SkillAblationEvaluationError) as leak_exc:
            run_blinded_skill_ablation(
                (leaking_task,), subject_runner=runner, replicates=1
            )
        self.assertEqual(leak_exc.exception.code, "skill_ablation.arm_name_leak")

        traversal_task = AblationTaskSpec(
            task_id="escape-task",
            category="native",
            prompt="Check project layout.",
            arms={"full": AblationArmSpec("full", {"../escape/SKILL.md": b"# X\n"})},
            probes=(probe,),
        )
        with self.assertRaises(SkillAblationEvaluationError) as esc_exc:
            run_blinded_skill_ablation(
                (traversal_task,), subject_runner=runner, replicates=1
            )
        self.assertEqual(esc_exc.exception.code, "skill_ablation.path_unsafe")

    def test_sanitized_workspace_names_never_expose_arm_labels(self) -> None:
        observed_dirs: list[str] = []
        probe = DeterministicProbe(
            "check-ok",
            "Check output",
            lambda _ws, sub: ProbeOutcome("check-ok", sub.output_text == "ok", "ok"),
        )

        def runner(workspace: Path, _prompt: str, _rep: int) -> SubjectSubmission:
            observed_dirs.append(workspace.name)
            return SubjectSubmission(
                vendor="vendor-a",
                output_text="ok",
                artifacts={},
                transcript=(TranscriptEvent("read", "SKILL.md", "read_file", 10),),
            )

        task = AblationTaskSpec(
            task_id="blind-dir-task",
            category="native",
            prompt="Inspect repository onboarding manifest.",
            arms={
                "full": AblationArmSpec("full", {"SKILL.md": b"# Onboarding\n"}),
                "domain_only": AblationArmSpec(
                    "domain_only", {"SKILL.md": b"# Onboarding\n"}
                ),
                "minimal_root": AblationArmSpec(
                    "minimal_root", {"SKILL.md": b"# Onboarding\n"}
                ),
            },
            probes=(probe,),
        )
        run_blinded_skill_ablation((task,), subject_runner=runner, replicates=2)
        self.assertEqual(len(observed_dirs), 6)
        for directory in observed_dirs:
            self.assertTrue(directory.startswith("ws-"))
            for forbidden in ("full", "domain_only", "minimal_root"):
                self.assertNotIn(forbidden, directory)


class TranscriptAuditAndJudgeTests(unittest.TestCase):
    def test_transcript_audit_tracks_opened_unopened_and_external_reads(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "ws-abc"
            root.mkdir()
            audit = audit_transcript_file_opens(
                root,
                ("SKILL.md", "skills/agent/a/SKILL.md", "skills/agent/b/SKILL.md"),
                (
                    TranscriptEvent("read", "SKILL.md", "read_file", 100),
                    TranscriptEvent(
                        "read",
                        str(root / "skills/agent/a/SKILL.md"),
                        "read_file",
                        200,
                    ),
                    TranscriptEvent("read", "../outside.txt", "read_file", 50),
                ),
            )
            self.assertEqual(
                audit.opened_skill_files, ("SKILL.md", "skills/agent/a/SKILL.md")
            )
            self.assertEqual(audit.unopened_skill_files, ("skills/agent/b/SKILL.md",))
            self.assertEqual(audit.unexpected_external_reads, ("../outside.txt",))
            self.assertAlmostEqual(audit.skill_open_rate, 2 / 3, places=4)

    def test_cross_vendor_judge_refuses_same_vendor_and_detects_position_bias(
        self,
    ) -> None:
        same_vendor = CrossVendorJudge(
            vendor="Vendor-A", compare=lambda _a, _b: "first"
        )
        with self.assertRaises(SkillAblationEvaluationError) as caught:
            same_vendor.evaluate_pair(
                task_id="t1",
                prompt="Validate release contract.",
                subject_vendors=("vendor-a", "vendor-a"),
                arm_a="full",
                payload_a=("out a", 1.0, True),
                arm_b="minimal_root",
                payload_b=("out b", 1.0, True),
            )
        self.assertEqual(
            caught.exception.code, "skill_ablation.same_vendor_judge_refused"
        )

        # Always picks "first" regardless of swap -> position bias detected!
        biased_judge = CrossVendorJudge(
            vendor="vendor-b", compare=lambda _a, _b: "first"
        )
        verdict = biased_judge.evaluate_pair(
            task_id="t1",
            prompt="Validate release contract.",
            subject_vendors=("vendor-a", "vendor-a"),
            arm_a="full",
            payload_a=("out a", 1.0, True),
            arm_b="domain_only",
            payload_b=("out b", 1.0, True),
        )
        self.assertTrue(verdict.position_bias_detected)
        self.assertFalse(verdict.order_consistent)
        self.assertEqual(verdict.winner, "tie_position_bias")

    def test_deterministic_probes_override_subjective_judge(self) -> None:
        # Judge prefers candidate with longer text even though it failed probes.
        def prefer_longer(
            first: BlindedCandidatePayload, second: BlindedCandidatePayload
        ) -> str:
            if len(first.output_text) > len(second.output_text):
                return "first"
            if len(second.output_text) > len(first.output_text):
                return "second"
            return "tie"

        judge = CrossVendorJudge(vendor="vendor-b", compare=prefer_longer)
        verdict = judge.evaluate_pair(
            task_id="t1",
            prompt="Validate release contract.",
            subject_vendors=("vendor-a", "vendor-a"),
            arm_a="domain_only",
            payload_a=("concise passing output", 1.0, True),
            arm_b="full",
            payload_b=(
                "very long verbose output that failed deterministic probes",
                0.5,
                False,
            ),
        )
        self.assertTrue(verdict.deterministic_override)
        self.assertEqual(verdict.winner, "domain_only")


class PrunePolicyDecisionTests(unittest.TestCase):
    def _summary(
        self,
        arm: str,
        *,
        median: float,
        spread: float = 0.0,
        open_rate: float = 1.0,
        skill_bytes: int = 1000,
    ) -> ArmSummary:
        return ArmSummary(
            task_id="t",
            arm_name=arm,
            replicates=3,
            median_probe_pass_rate=median,
            min_probe_pass_rate=max(0.0, median - spread / 2),
            max_probe_pass_rate=min(1.0, median + spread / 2),
            replicate_spread=spread,
            median_skill_open_rate=open_rate,
            skill_bytes=skill_bytes,
            unopened_skill_files=(),
            unexpected_external_read_count=0,
        )

    def test_prune_policy_covers_keep_prune_convert_and_inconclusive(self) -> None:
        policy = PrunePolicy()

        inconclusive = evaluate_prune_decision(
            target="noisy",
            full=self._summary("full", median=0.8, spread=0.5, skill_bytes=3000),
            domain_only=self._summary("domain_only", median=0.7, skill_bytes=1500),
            minimal_root=self._summary("minimal_root", median=0.4, skill_bytes=500),
            policy=policy,
        )
        self.assertEqual(inconclusive.verdict, "inconclusive")

        convert = evaluate_prune_decision(
            target="dup",
            full=self._summary("full", median=1.0, skill_bytes=3000),
            domain_only=self._summary("domain_only", median=1.0, skill_bytes=2000),
            minimal_root=self._summary("minimal_root", median=0.5, skill_bytes=500),
            policy=policy,
            has_executable_duplicates=True,
        )
        self.assertEqual(convert.verdict, "convert_to_executable_check")

        prune_bloat = evaluate_prune_decision(
            target="bloat",
            full=self._summary("full", median=1.0, skill_bytes=4000),
            domain_only=self._summary("domain_only", median=1.0, skill_bytes=2000),
            minimal_root=self._summary("minimal_root", median=0.5, skill_bytes=500),
            policy=policy,
        )
        self.assertEqual(prune_bloat.verdict, "prune")

        keep = evaluate_prune_decision(
            target="valuable",
            full=self._summary("full", median=1.0, skill_bytes=2200),
            domain_only=self._summary("domain_only", median=0.75, skill_bytes=1800),
            minimal_root=self._summary("minimal_root", median=0.25, skill_bytes=500),
            policy=policy,
        )
        self.assertEqual(keep.verdict, "keep")


class RepositoryAblationAuditAndCliTests(unittest.TestCase):
    def test_repository_ablation_audit_is_reproducible_and_covers_three_tasks(
        self,
    ) -> None:
        project = discover_project(REPO_ROOT)
        self.assertIsNotNone(project)
        first = run_repository_prose_ablation_audit(
            project, replicates=3, seed="self-eval-001"
        ).to_dict()
        second = run_repository_prose_ablation_audit(
            project, replicates=3, seed="self-eval-001"
        ).to_dict()
        self.assertEqual(first["schema"], SKILL_ABLATION_SCORECARD_SCHEMA)
        self.assertEqual(first["scorecard_identity"], second["scorecard_identity"])
        self.assertGreaterEqual(len(first["task_categories"]), 3)
        self.assertIn("native", first["task_categories"].values())
        self.assertIn("generation", first["task_categories"].values())
        self.assertEqual(first["judge_summary"]["position_bias_detected"], 0)
        self.assertGreater(
            first["overall_by_arm"]["domain_only"]["median_probe_pass_rate"],
            first["overall_by_arm"]["minimal_root"]["median_probe_pass_rate"],
        )

    def test_retained_scorecard_matches_required_evidence_fields(self) -> None:
        scorecard_path = (
            REPO_ROOT / "verification" / "self-eval-blinded-ablation-scorecard.json"
        )
        payload = json.loads(scorecard_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema"], SKILL_ABLATION_SCORECARD_SCHEMA)
        self.assertGreaterEqual(len(payload["task_categories"]), 3)
        self.assertLess(
            payload["byte_counts"]["after_bytes"],
            payload["byte_counts"]["before_bytes"],
        )
        for arm in ("full", "domain_only", "minimal_root"):
            self.assertIn(arm, payload["overall_by_arm"])

    def test_cli_skills_ablate_end_to_end(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        status = main(
            (
                "--json",
                "skills",
                "ablate",
                "--project",
                str(REPO_ROOT),
                "--replicates",
                "3",
            ),
            stdout=stdout,
            stderr=stderr,
        )
        self.assertEqual(status, 0, stderr.getvalue())
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["schema"], SKILL_ABLATION_SCORECARD_SCHEMA)


if __name__ == "__main__":
    unittest.main()
