from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from literate_ai.contracts import canonical_identity
from literate_ai.release_patch_reuse import (
    PATCH_EQUIVALENCE_DECISION_SCHEMA,
    PATCH_EQUIVALENCE_SNAPSHOT_SCHEMA,
    PATCH_EQUIVALENCE_VERDICT_SCHEMA,
    PatchReuseError,
    capture_patch_equivalence_snapshot,
    compute_artifact_digests,
    compute_candidate_patch_id,
    discover_direct_callers,
    evaluate_qualification_lane_reuse,
    record_qualification_lane_verdict,
)
from literate_ai.release_qualification import (
    QualificationAction,
    ReleaseQualificationPolicy,
    plan_qualification_with_reuse,
)

ACTION_SPEC = QualificationAction(name="release-gate", argv=("make", "release-check"))
ACTION_ID = canonical_identity(ACTION_SPEC.to_dict()).uri
POLICY_SPEC = ReleaseQualificationPolicy(
    platforms=("linux", "macos"),
    actions=(ACTION_SPEC,),
    ci_mandatory=False,
    ci_platforms=("linux", "macos"),
)
POLICY_ID = POLICY_SPEC.identity
TOOLCHAIN_V1 = "sha256:" + "b" * 64
TOOLCHAIN_V2 = "sha256:" + "c" * 64
SEC_ID = "sha256:" + "a" * 64
RECORDED_AT = "2026-12-10T10:00:00Z"
EXPIRES_AT = "2026-12-17T10:00:00Z"
WITHIN_TTL = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def _git(root: Path, *args: str) -> str:
    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_NAME", "Test Engineer")
    env.setdefault("GIT_AUTHOR_EMAIL", "test@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "Test Engineer")
    env.setdefault("GIT_COMMITTER_EMAIL", "test@example.com")
    proc = subprocess.run(
        ["git", *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr}"
        )
    return proc.stdout.strip()


def _init_project_repo(root: Path) -> str:
    _git(root, "init", "-b", "main")
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "pkg" / "core.py").write_text(
        "def compute(value: int) -> int:\n    return value + 1\n",
        encoding="utf-8",
    )
    (root / "src" / "pkg" / "caller.py").write_text(
        "from pkg.core import compute\n\n\n"
        "def run(x: int) -> int:\n    return compute(x)\n",
        encoding="utf-8",
    )
    (root / "src" / "pkg" / "unrelated.py").write_text(
        "def note() -> str:\n    return 'v1'\n",
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        "[project]\nname = 'demo'\nversion = '1.5.0'\n",
        encoding="utf-8",
    )
    (root / "uv.lock").write_text("version = 1\npackage = 'demo'\n", encoding="utf-8")
    (root / ".python-version").write_text("3.12\n", encoding="utf-8")
    (root / "literate.project.json").write_text(
        json.dumps(
            {
                "schema": "literate-ai/project@2",
                "lifecycle_driver": {"implementation_identity": "sha256:" + "1" * 64},
                "test_receipt_policy": {"runner_identity": "sha256:" + "2" * 64},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(root, "add", ".")
    _git(root, "commit", "-m", "initial base")
    return _git(root, "rev-parse", "HEAD")


def _make_artifact_digests(
    directory: Path, payload: bytes = b"wheel-bytes-v1"
) -> dict[str, str]:
    directory.mkdir(parents=True, exist_ok=True)
    wheel = directory / "demo-1.5.0-py3-none-any.whl"
    wheel.write_bytes(payload)
    return compute_artifact_digests({"wheel": wheel})


def _capture(
    root: Path,
    *,
    base: str,
    head: str,
    digests: dict[str, str],
    target_branch: str = "main",
    platform: str = "linux",
    lane_id: str | None = None,
    action_name: str = "release-gate",
    action_identity: str = ACTION_ID,
    toolchain_identity: str = TOOLCHAIN_V1,
    policy_identity: str = POLICY_ID,
    security_gate_identity: str = SEC_ID,
    receipt_tier: str = "tier-3",
):
    return capture_patch_equivalence_snapshot(
        root,
        target_branch=target_branch,
        base_revision=base,
        head_revision=head,
        artifact_digests=digests,
        toolchain_identity=toolchain_identity,
        lane_id=lane_id or f"{platform}:{action_name}",
        platform=platform,
        action_name=action_name,
        action_identity=action_identity,
        policy_identity=policy_identity,
        security_gate_identity=security_gate_identity,
        receipt_tier=receipt_tier,
    )


class ReleasePatchIdReuseTests(unittest.TestCase):
    def _build_base_and_candidate(self, root: Path) -> tuple[str, str]:
        base = _init_project_repo(root)
        _git(root, "checkout", "-b", "feature/fix")
        (root / "src" / "pkg" / "core.py").write_text(
            "def compute(value: int) -> int:\n    return value + 2\n",
            encoding="utf-8",
        )
        _git(root, "add", "src/pkg/core.py")
        _git(root, "commit", "-m", "candidate fix")
        head = _git(root, "rev-parse", "HEAD")
        return base, head

    def test_positive_control_exact_rebase_over_unrelated_base_reuses_verdict(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            base_v1, head_v1 = self._build_base_and_candidate(root)
            digests_v1 = _make_artifact_digests(Path(tmp) / "dist-v1")

            snapshot_v1 = _capture(root, base=base_v1, head=head_v1, digests=digests_v1)
            self.assertEqual(snapshot_v1.schema, PATCH_EQUIVALENCE_SNAPSHOT_SCHEMA)
            self.assertIn("src/pkg/caller.py", snapshot_v1.base_closure.callers)

            verdict_v1 = record_qualification_lane_verdict(
                snapshot_v1,
                status="passed",
                recorded_at=RECORDED_AT,
                expires_at=EXPIRES_AT,
            )
            self.assertEqual(verdict_v1.schema, PATCH_EQUIVALENCE_VERDICT_SCHEMA)

            # Advance main with an unrelated commit and rebase the feature branch.
            _git(root, "checkout", "main")
            (root / "src" / "pkg" / "unrelated.py").write_text(
                "def note() -> str:\n    return 'v2-unrelated'\n",
                encoding="utf-8",
            )
            _git(root, "add", "src/pkg/unrelated.py")
            _git(root, "commit", "-m", "unrelated main change")
            base_v2 = _git(root, "rev-parse", "HEAD")

            _git(root, "checkout", "feature/fix")
            _git(root, "rebase", "main")
            head_v2 = _git(root, "rev-parse", "HEAD")
            self.assertNotEqual(head_v1, head_v2)

            digests_v2 = _make_artifact_digests(Path(tmp) / "dist-v2")
            snapshot_v2 = _capture(root, base=base_v2, head=head_v2, digests=digests_v2)
            self.assertEqual(snapshot_v1.patch_id, snapshot_v2.patch_id)

            decision = evaluate_qualification_lane_reuse(
                snapshot_v2,
                verdict_v1,
                repo_root=root,
                now=WITHIN_TTL,
            )
            self.assertEqual(decision.schema, PATCH_EQUIVALENCE_DECISION_SCHEMA)
            self.assertTrue(decision.reusable, decision.refusal_reasons)
            self.assertEqual(decision.refusal_reasons, ())
            self.assertEqual(decision.prior_verdict_identity, verdict_v1.identity)

            # Planner skips fresh execution for linux and schedules macos freshly.
            reuse_plan = plan_qualification_with_reuse(
                POLICY_SPEC,
                host=("linux", "x86_64"),
                workers=[],
                candidate_snapshots={("linux", "release-gate"): snapshot_v2},
                prior_verdicts={("linux", "release-gate"): verdict_v1},
                repo_root=root,
                now=WITHIN_TTL,
            )
            self.assertEqual(len(reuse_plan.reused_cells), 1)
            self.assertEqual(reuse_plan.reused_cells[0]["platform"], "linux")
            self.assertEqual(
                reuse_plan.fresh_cells,
                ({"platform": "macos", "action": "release-gate"},),
            )
            self.assertEqual(reuse_plan.fresh_platforms, ("macos",))
            self.assertEqual(reuse_plan.execution_plan.ci, ("macos",))

    def test_negative_control_modified_candidate_code_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            base, head_v1 = self._build_base_and_candidate(root)
            digests = _make_artifact_digests(Path(tmp) / "dist")
            snap_v1 = _capture(root, base=base, head=head_v1, digests=digests)
            verdict_v1 = record_qualification_lane_verdict(
                snap_v1, status="passed", recorded_at=RECORDED_AT, expires_at=EXPIRES_AT
            )

            (root / "src" / "pkg" / "core.py").write_text(
                "def compute(value: int) -> int:\n    return value + 3\n",
                encoding="utf-8",
            )
            _git(root, "add", "src/pkg/core.py")
            _git(root, "commit", "--amend", "-m", "modified candidate code")
            head_v2 = _git(root, "rev-parse", "HEAD")

            snap_v2 = _capture(root, base=base, head=head_v2, digests=digests)
            decision = evaluate_qualification_lane_reuse(
                snap_v2, verdict_v1, repo_root=root, now=WITHIN_TTL
            )
            self.assertFalse(decision.reusable)
            self.assertIn("patch_id_mismatch", decision.refusal_reasons)

    def test_negative_control_changed_artifact_digest_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            base, head = self._build_base_and_candidate(root)
            snap_v1 = _capture(
                root,
                base=base,
                head=head,
                digests=_make_artifact_digests(Path(tmp) / "dist-1", b"wheel-v1"),
            )
            verdict = record_qualification_lane_verdict(
                snap_v1, status="passed", recorded_at=RECORDED_AT, expires_at=EXPIRES_AT
            )
            snap_v2 = _capture(
                root,
                base=base,
                head=head,
                digests=_make_artifact_digests(
                    Path(tmp) / "dist-2", b"wheel-v2-different"
                ),
            )
            decision = evaluate_qualification_lane_reuse(
                snap_v2, verdict, repo_root=root, now=WITHIN_TTL
            )
            self.assertFalse(decision.reusable)
            self.assertIn("artifact_digest_mismatch", decision.refusal_reasons)

    def test_negative_control_changed_dependency_lockfile_on_base_fails_closed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            base_v1, head_v1 = self._build_base_and_candidate(root)
            digests = _make_artifact_digests(Path(tmp) / "dist")
            snap_v1 = _capture(root, base=base_v1, head=head_v1, digests=digests)
            verdict = record_qualification_lane_verdict(
                snap_v1, status="passed", recorded_at=RECORDED_AT, expires_at=EXPIRES_AT
            )

            _git(root, "checkout", "main")
            (root / "uv.lock").write_text(
                "version = 2\npackage = 'demo'\n", encoding="utf-8"
            )
            _git(root, "add", "uv.lock")
            _git(root, "commit", "-m", "bump uv.lock")
            base_v2 = _git(root, "rev-parse", "HEAD")

            _git(root, "checkout", "feature/fix")
            _git(root, "rebase", "main")
            head_v2 = _git(root, "rev-parse", "HEAD")

            snap_v2 = _capture(root, base=base_v2, head=head_v2, digests=digests)
            decision = evaluate_qualification_lane_reuse(
                snap_v2, verdict, repo_root=root, now=WITHIN_TTL
            )
            self.assertFalse(decision.reusable)
            self.assertIn("dependency_closure_changed", decision.refusal_reasons)

    def test_negative_control_changed_direct_caller_on_base_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            base_v1, head_v1 = self._build_base_and_candidate(root)
            digests = _make_artifact_digests(Path(tmp) / "dist")
            snap_v1 = _capture(root, base=base_v1, head=head_v1, digests=digests)
            verdict = record_qualification_lane_verdict(
                snap_v1, status="passed", recorded_at=RECORDED_AT, expires_at=EXPIRES_AT
            )

            _git(root, "checkout", "main")
            (root / "src" / "pkg" / "caller.py").write_text(
                "from pkg.core import compute\n\n\n"
                "def run(x: int) -> int:\n    return compute(x) * 10\n",
                encoding="utf-8",
            )
            _git(root, "add", "src/pkg/caller.py")
            _git(root, "commit", "-m", "update direct caller")
            base_v2 = _git(root, "rev-parse", "HEAD")

            _git(root, "checkout", "feature/fix")
            _git(root, "rebase", "main")
            head_v2 = _git(root, "rev-parse", "HEAD")

            snap_v2 = _capture(root, base=base_v2, head=head_v2, digests=digests)
            decision = evaluate_qualification_lane_reuse(
                snap_v2, verdict, repo_root=root, now=WITHIN_TTL
            )
            self.assertFalse(decision.reusable)
            self.assertIn("base_caller_changed", decision.refusal_reasons)

    def test_negative_control_changed_toolchain_and_tcb_pins_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            base_v1, head_v1 = self._build_base_and_candidate(root)
            digests = _make_artifact_digests(Path(tmp) / "dist")
            snap_v1 = _capture(
                root,
                base=base_v1,
                head=head_v1,
                digests=digests,
                toolchain_identity=TOOLCHAIN_V1,
            )
            verdict = record_qualification_lane_verdict(
                snap_v1, status="passed", recorded_at=RECORDED_AT, expires_at=EXPIRES_AT
            )

            # Runtime toolchain bump on identical commit
            snap_runtime_drift = _capture(
                root,
                base=base_v1,
                head=head_v1,
                digests=digests,
                toolchain_identity=TOOLCHAIN_V2,
            )
            decision_runtime = evaluate_qualification_lane_reuse(
                snap_runtime_drift, verdict, repo_root=root, now=WITHIN_TTL
            )
            self.assertFalse(decision_runtime.reusable)
            self.assertIn("toolchain_closure_changed", decision_runtime.refusal_reasons)

            # TCB pin + tracked toolchain file change on base
            _git(root, "checkout", "main")
            (root / ".python-version").write_text("3.13\n", encoding="utf-8")
            (root / "literate.project.json").write_text(
                json.dumps(
                    {
                        "schema": "literate-ai/project@2",
                        "lifecycle_driver": {
                            "implementation_identity": "sha256:" + "9" * 64
                        },
                        "test_receipt_policy": {
                            "runner_identity": "sha256:" + "2" * 64
                        },
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            _git(root, "add", ".python-version", "literate.project.json")
            _git(root, "commit", "-m", "bump python version and driver pin")
            base_v2 = _git(root, "rev-parse", "HEAD")

            _git(root, "checkout", "feature/fix")
            _git(root, "rebase", "main")
            head_v2 = _git(root, "rev-parse", "HEAD")

            snap_v2 = _capture(
                root,
                base=base_v2,
                head=head_v2,
                digests=digests,
                toolchain_identity=TOOLCHAIN_V1,
            )
            decision_tcb = evaluate_qualification_lane_reuse(
                snap_v2, verdict, repo_root=root, now=WITHIN_TTL
            )
            self.assertFalse(decision_tcb.reusable)
            self.assertIn("toolchain_closure_changed", decision_tcb.refusal_reasons)
            self.assertIn("tcb_pin_changed", decision_tcb.refusal_reasons)

    def test_negative_control_wrong_base_platform_tier_expiry_and_tamper_fail_closed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            base_v1, head_v1 = self._build_base_and_candidate(root)
            digests = _make_artifact_digests(Path(tmp) / "dist")
            snap_v1 = _capture(root, base=base_v1, head=head_v1, digests=digests)
            verdict = record_qualification_lane_verdict(
                snap_v1,
                status="passed",
                recorded_at="2026-12-01T00:00:00Z",
                expires_at="2026-12-05T00:00:00Z",
            )

            # Divergent base branch (not a descendant of base_v1)
            _git(root, "checkout", "--orphan", "release/1.4.x")
            _git(root, "checkout", base_v1, "--", "src/pkg/core.py")
            _git(root, "commit", "-m", "orphan 1.4.x base")
            orphan_base = _git(root, "rev-parse", "HEAD")
            (root / "src" / "pkg" / "core.py").write_text(
                "def compute(value: int) -> int:\n    return value + 2\n",
                encoding="utf-8",
            )
            _git(root, "add", "src/pkg/core.py")
            _git(root, "commit", "-m", "same patch on wrong base")
            orphan_head = _git(root, "rev-parse", "HEAD")

            snap_wrong_base = _capture(
                root,
                base=orphan_base,
                head=orphan_head,
                digests=digests,
                target_branch="release/1.4.x",
                platform="macos",
            )
            decision = evaluate_qualification_lane_reuse(
                snap_wrong_base,
                verdict,
                repo_root=root,
                now=datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
            )
            self.assertFalse(decision.reusable)
            self.assertIn("target_branch_mismatch", decision.refusal_reasons)
            self.assertIn("target_platform_mismatch", decision.refusal_reasons)
            self.assertIn("wrong_base_lineage", decision.refusal_reasons)
            self.assertIn("prior_verdict_expired", decision.refusal_reasons)

            # Tier-1 prior verdict cannot satisfy tier-3 candidate
            snap_tier1 = _capture(
                root, base=base_v1, head=head_v1, digests=digests, receipt_tier="tier-1"
            )
            verdict_tier1 = record_qualification_lane_verdict(
                snap_tier1,
                status="passed",
                recorded_at=RECORDED_AT,
                expires_at=EXPIRES_AT,
            )
            tier_decision = evaluate_qualification_lane_reuse(
                snap_v1, verdict_tier1, repo_root=root, now=WITHIN_TTL
            )
            self.assertFalse(tier_decision.reusable)
            self.assertIn("receipt_tier_mismatch", tier_decision.refusal_reasons)

            # Tampered verdict identity fails closed
            tampered = replace(verdict, identity="sha256:" + "0" * 64)
            tamper_decision = evaluate_qualification_lane_reuse(
                snap_v1,
                tampered,
                repo_root=root,
                now=datetime(2026, 12, 2, 0, 0, tzinfo=UTC),
            )
            self.assertFalse(tamper_decision.reusable)
            self.assertIn("verdict_identity_mismatch", tamper_decision.refusal_reasons)

            # Planner forces fresh execution when prior verdict is refused
            single_platform_policy = ReleaseQualificationPolicy(
                platforms=("linux",),
                actions=(ACTION_SPEC,),
                ci_mandatory=False,
                ci_platforms=("linux",),
            )
            snap_single = _capture(
                root,
                base=base_v1,
                head=head_v1,
                digests=digests,
                policy_identity=single_platform_policy.identity,
            )
            plan = plan_qualification_with_reuse(
                single_platform_policy,
                host=("linux", "x86_64"),
                workers=[],
                candidate_snapshots={("linux", "release-gate"): snap_single},
                prior_verdicts={("linux", "release-gate"): verdict_tier1},
                repo_root=root,
                now=WITHIN_TTL,
            )
            self.assertEqual(plan.reused_cells, ())
            self.assertEqual(
                plan.fresh_cells, ({"platform": "linux", "action": "release-gate"},)
            )
            self.assertEqual(plan.fresh_platforms, ("linux",))
            self.assertEqual(plan.execution_plan.local, ("linux",))

    def test_fail_closed_on_empty_patch_or_missing_or_symlink_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            base = _init_project_repo(root)
            with self.assertRaises(PatchReuseError) as empty_err:
                compute_candidate_patch_id(root, base_revision=base, head_revision=base)
            self.assertEqual(
                empty_err.exception.code, "release.patch_reuse_empty_patch"
            )

            missing = Path(tmp) / "missing.whl"
            with self.assertRaises(PatchReuseError) as missing_err:
                compute_artifact_digests({"wheel": missing})
            self.assertEqual(
                missing_err.exception.code, "release.patch_reuse_artifacts_missing"
            )

            real_file = Path(tmp) / "real.whl"
            real_file.write_bytes(b"ok")
            link = Path(tmp) / "link.whl"
            link.symlink_to(real_file)
            with self.assertRaises(PatchReuseError) as link_err:
                compute_artifact_digests({"wheel": link})
            self.assertEqual(
                link_err.exception.code, "release.patch_reuse_artifacts_missing"
            )

            callers = discover_direct_callers(
                root, base_revision=base, touched_paths=("src/pkg/core.py",)
            )
            self.assertEqual(callers, ("src/pkg/caller.py",))


if __name__ == "__main__":
    unittest.main()
