"""Portable tests for audited worktree migration and retirement (ADR 0046)."""

from __future__ import annotations

import hashlib
import io
import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from literate_ai.adapters.project_worktree_audit import (
    ActivityProbeResult,
    audit_project_worktree,
)
from literate_ai.adapters.project_worktree_migration import (
    ItemDisposition,
    authorize_worktree_removal,
    export_worktree_migration_report,
    initialize_worktree_migration,
    record_worktree_disposition,
    retire_project_worktree,
)
from literate_ai.adapters.project_worktrees import (
    ProjectWorktreeError,
    enforce_no_peer_worktrees,
)
from literate_ai.cli import main
from tests.support.worktree_repositories import WorktreeRepositoryFixture


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


class WorktreeAuditAndMigrationTests(WorktreeRepositoryFixture, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        # Journal and retention custody live outside the repository parent so they
        # never overlap any checkout or shared Git metadata.
        self.custody_temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.custody_temp.cleanup)
        self.custody_base = Path(self.custody_temp.name).resolve()
        self.journal_root = self.custody_base / "migration-journal"
        self.retention_root = self.custody_base / "retained-custody"
        # Ensure canonical branch is consistently named "main"
        self.git(self.root, "branch", "-M", "main")

    def _run_cli(self, *args: str) -> tuple[int, dict]:
        stdout, stderr = io.StringIO(), io.StringIO()
        code = main(["--json", *args], stdout=stdout, stderr=stderr)
        raw = stdout.getvalue().strip() or stderr.getvalue().strip()
        payload = json.loads(raw) if raw.startswith("{") else {"raw": raw}
        return code, payload

    def test_audit_detects_dirty_staged_untracked_ignored_without_running_filters(
        self,
    ) -> None:
        peer = self.linked(self.parent / "dirty-peer")
        (peer / ".gitignore").write_text(
            "ignored.log\nverification/out/\n", encoding="utf-8"
        )
        self.git(peer, "add", ".gitignore")
        self.git(peer, "commit", "-qm", "add ignore")

        # Staged addition + tracked working modification + untracked + ignored evidence
        (peer / "staged.txt").write_bytes(b"staged bytes\n")
        self.git(peer, "add", "staged.txt")
        (peer / "source").write_bytes(b"dirty working bytes\n")
        (peer / "untracked.txt").write_bytes(b"untracked notes\n")
        (peer / "ignored.log").write_bytes(b"ignored evidence\n")
        (peer / "verification" / "out").mkdir(parents=True)
        (peer / "verification" / "out" / "receipt.json").write_bytes(b'{"ok":true}\n')

        # Install canary clean/diff/fsmonitor filters that audit must NEVER execute
        marker = self.custody_base / "filter-ran"
        script = self.custody_base / "canary.py"
        script.write_text(
            f"from pathlib import Path; Path({str(marker)!r}).write_text('ran')\n",
            encoding="utf-8",
        )
        command = shlex.join((sys.executable, str(script)))
        for key in (
            "filter.canary.clean",
            "filter.canary.process",
            "diff.external",
            "core.fsmonitor",
        ):
            self.git(peer, "config", key, command)
        (peer / ".gitattributes").write_text("source filter=canary\n", encoding="utf-8")

        audited = audit_project_worktree(self.root, peer, target_branch="main")
        report = audited.report
        self.assertFalse(marker.exists(), "audit must never execute Git filters/hooks")
        self.assertTrue(report.audit_complete)
        self.assertFalse(report.retirement_authorized)
        self.assertFalse(report.working_tree["is_clean"])

        kinds = {(item.kind, item.path_or_ref) for item in report.useful_items}
        self.assertIn(("staged-change", "staged.txt"), kinds)
        self.assertIn(("modified-tracked-file", "source"), kinds)
        self.assertIn(("untracked-file", "untracked.txt"), kinds)
        self.assertIn(("ignored-file", "ignored.log"), kinds)
        self.assertIn(("ignored-file", "verification/out/receipt.json"), kinds)
        self.assertIn(
            "verification/out/receipt.json",
            report.working_tree["retained_evidence_paths"],
        )

    def test_audit_distinguishes_merged_patch_equivalent_and_detached_useful_commits(
        self,
    ) -> None:
        # 1. Detached worktree with a unique unmerged commit + an orphan reflog commit
        detached = self.linked(self.parent / "detached-peer")
        (detached / "source").write_bytes(b"orphan reflog content\n")
        self.git(detached, "add", "source")
        self.git(detached, "commit", "-qm", "orphan work")
        orphan_sha = self.git(detached, "rev-parse", "HEAD").decode().strip()
        self.git(detached, "reset", "--hard", "HEAD~1")
        (detached / "feature.txt").write_bytes(b"useful detached commit\n")
        self.git(detached, "add", "feature.txt")
        self.git(detached, "commit", "-qm", "detached useful")
        detached_sha = self.git(detached, "rev-parse", "HEAD").decode().strip()

        audited = audit_project_worktree(self.root, detached, target_branch="main")
        self.assertTrue(audited.report.git_state["detached"])
        self.assertEqual(audited.report.git_state["unmerged_commits"], [detached_sha])
        self.assertIn(orphan_sha, audited.report.git_state["reflog_unmerged_commits"])

        # 2. Patch-equivalent (cherry-picked) branch is recognized as equivalent
        cherry_peer = self.parent / "cherry-peer"
        self.git(
            self.root, "worktree", "add", "-q", "-b", "cherry-branch", str(cherry_peer)
        )
        (cherry_peer / "cherry.txt").write_bytes(b"cherry content\n")
        self.git(cherry_peer, "add", "cherry.txt")
        self.git(cherry_peer, "commit", "-qm", "cherry work")
        cherry_sha = self.git(cherry_peer, "rev-parse", "HEAD").decode().strip()
        # Cherry-pick the same change onto main with a different commit SHA
        self.git(self.root, "cherry-pick", "-x", cherry_sha)

        cherry_audit = audit_project_worktree(
            self.root, cherry_peer, target_branch="main"
        )
        self.assertEqual(cherry_audit.report.git_state["unmerged_commits"], [])
        self.assertEqual(
            cherry_audit.report.git_state["patch_equivalent_commits"], [cherry_sha]
        )
        self.assertEqual(cherry_audit.report.proposed_disposition, "retire-clean")

    def test_locked_active_and_paused_operation_worktrees_block_retirement(
        self,
    ) -> None:
        locked_peer = self.linked(self.parent / "locked-peer")
        self.git(
            self.root, "worktree", "lock", str(locked_peer), "--reason", "release build"
        )

        active_peer = self.linked(self.parent / "active-peer")

        def busy_probe(path: Path) -> ActivityProbeResult:
            if path == active_peer:
                return ActivityProbeResult(
                    mechanism="test-probe",
                    active_pids=(99999,),
                    details=("simulated active editor process",),
                )
            return ActivityProbeResult(mechanism="test-probe")

        initialize_worktree_migration(
            self.root,
            self.journal_root,
            target_branch="main",
            process_probe=busy_probe,
        )

        # Locked peer refuses retire, accepts defer
        with self.assertRaisesRegex(ProjectWorktreeError, "locked-worktree"):
            record_worktree_disposition(
                self.root,
                self.journal_root,
                locked_peer,
                decision="retire",
                reviewer="maintainer",
                rationale="attempting to retire a locked worktree should fail",
            )
        deferred = record_worktree_disposition(
            self.root,
            self.journal_root,
            locked_peer,
            decision="defer",
            reviewer="maintainer",
            rationale="deferred while release build lock remains active",
        )
        self.assertEqual(deferred.status, "deferred")
        self.assertTrue(locked_peer.exists())

        # Active peer refuses retire
        with self.assertRaisesRegex(ProjectWorktreeError, "active-process"):
            record_worktree_disposition(
                self.root,
                self.journal_root,
                active_peer,
                decision="retire",
                reviewer="maintainer",
                rationale="attempting to retire an active worktree should fail",
            )
        self.assertTrue(active_peer.exists())

    @unittest.skipUnless(
        sys.platform.startswith("linux"), "Linux /proc live process check"
    )
    def test_linux_proc_probe_detects_real_live_subprocess_in_worktree(self) -> None:
        peer = self.linked(self.parent / "live-proc-peer")
        proc = subprocess.Popen(
            (sys.executable, "-c", "import time; time.sleep(30)"),
            cwd=peer,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            audited = audit_project_worktree(self.root, peer, target_branch="main")
            self.assertTrue(audited.report.activity["active"])
            self.assertIn(proc.pid, audited.report.activity["active_pids"])
            self.assertIn("active-process", audited.report.blockers)
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def test_submodule_bearing_worktree_is_audited_retained_and_refuses_forced_removal(
        self,
    ) -> None:
        # Create a real local submodule repository
        sub_origin = self.custody_base / "sub-origin"
        sub_origin.mkdir()
        self.git(sub_origin, "init", "-q", "-b", "main")
        (sub_origin / "lib.txt").write_bytes(b"v1\n")
        self.git(sub_origin, "add", "lib.txt")
        self.git(sub_origin, "commit", "-qm", "sub v1")

        # Add submodule to canonical repo
        self.git(
            self.root,
            "-c",
            "protocol.file.allow=always",
            "submodule",
            "add",
            "-q",
            str(sub_origin),
            "deps/sub",
        )
        self.git(self.root, "commit", "-qm", "add submodule")

        peer = self.linked(self.parent / "submodule-peer")
        self.git(
            peer,
            "-c",
            "protocol.file.allow=always",
            "submodule",
            "update",
            "--init",
            "-q",
        )
        # Dirty the initialized submodule inside the peer worktree
        (peer / "deps" / "sub" / "local.txt").write_bytes(b"submodule dirty\n")

        summary = initialize_worktree_migration(
            self.root, self.journal_root, target_branch="main"
        )
        cand = next(c for c in summary.candidates if Path(c.path) == peer)
        sub_items = [item for item in cand.useful_items if item["kind"] == "submodule"]
        self.assertEqual(len(sub_items), 1)
        self.assertEqual(sub_items[0]["path_or_ref"], "deps/sub")

        disposed = record_worktree_disposition(
            self.root,
            self.journal_root,
            peer,
            decision="retire",
            reviewer="maintainer",
            rationale=(
                "submodule snapshot retained; non-force removal preserves on refusal"
            ),
            item_dispositions=[
                ItemDisposition(
                    item_id=str(sub_items[0]["item_id"]),
                    action="retained",
                    expected_digest=str(sub_items[0]["digest"]),
                )
            ],
            retention_root=self.retention_root,
        )
        # Verify the submodule snapshot was retained in external custody
        retained_files = [p for p in self.retention_root.rglob("*") if p.is_file()]
        self.assertTrue(retained_files)

        authorize_worktree_removal(
            self.root,
            self.journal_root,
            peer,
            actor="maintainer",
            reason="approved submodule worktree retirement after snapshot retention",
            expected_audit_identity=str(disposed.audit_identity),
            expected_disposition_identity=str(disposed.disposition_identity),
        )
        # Strictly non-force `git worktree remove` refuses submodule worktrees;
        # directory and submodule contents stay untouched and journal stays pending.
        with self.assertRaisesRegex(ProjectWorktreeError, "submodules"):
            retire_project_worktree(self.root, self.journal_root, peer)
        self.assertTrue(peer.exists())
        self.assertEqual(
            (peer / "deps" / "sub" / "local.txt").read_bytes(), b"submodule dirty\n"
        )
        resumed = initialize_worktree_migration(
            self.root, self.journal_root, target_branch="main"
        )
        state = next(c for c in resumed.candidates if Path(c.path) == peer)
        self.assertEqual(state.status, "failed-removal")
        self.assertFalse(state.force_removal_used)

    def test_independent_clone_is_report_only_and_never_removed(self) -> None:
        independent = self.parent / "independent-clone"
        self.git(self.parent, "clone", "-q", str(self.root), str(independent))

        summary = initialize_worktree_migration(
            self.root, self.journal_root, target_branch="main"
        )
        cand = next(c for c in summary.candidates if Path(c.path) == independent)
        self.assertEqual(cand.classification, "independent-repository")
        self.assertEqual(cand.status, "report-only")

        with self.assertRaisesRegex(ProjectWorktreeError, "cannot retire"):
            record_worktree_disposition(
                self.root,
                self.journal_root,
                independent,
                decision="retire",
                reviewer="maintainer",
                rationale="independent clones must never be retired as worktrees",
            )
        with self.assertRaisesRegex(ProjectWorktreeError, "cannot be removed"):
            retire_project_worktree(self.root, self.journal_root, independent)
        self.assertTrue(independent.exists())

    def test_failed_landing_failed_retention_and_trivial_rationale_all_refuse(
        self,
    ) -> None:
        peer = self.linked(self.parent / "unmerged-peer")
        (peer / "new.txt").write_bytes(b"unmerged feature\n")
        self.git(peer, "add", "new.txt")
        self.git(peer, "commit", "-qm", "unmerged feature")
        commit_sha = self.git(peer, "rev-parse", "HEAD").decode().strip()
        (peer / "notes.txt").write_bytes(b"local notes\n")

        summary = initialize_worktree_migration(
            self.root, self.journal_root, target_branch="main"
        )
        cand = next(c for c in summary.candidates if Path(c.path) == peer)
        commit_item = next(
            i for i in cand.useful_items if i["kind"] == "unmerged-commit"
        )
        file_item = next(i for i in cand.useful_items if i["kind"] == "untracked-file")

        # 1. Failed landing: commit is NOT actually in main
        with self.assertRaisesRegex(ProjectWorktreeError, "failed landing"):
            record_worktree_disposition(
                self.root,
                self.journal_root,
                peer,
                decision="retire",
                reviewer="maintainer",
                rationale="claiming unmerged commit landed must fail closed",
                item_dispositions=[
                    ItemDisposition(
                        item_id=str(commit_item["item_id"]),
                        action="landed",
                        expected_digest=commit_sha,
                        review_reference="PR#999",
                    ),
                    ItemDisposition(
                        item_id=str(file_item["item_id"]),
                        action="rejected",
                        expected_digest=str(file_item["digest"]),
                        rationale="superseded by finalized design document in PR#999",
                    ),
                ],
            )
        self.assertTrue(peer.exists())

        # 2. Failed retention: attempting to retain inside the retiring worktree itself
        with self.assertRaisesRegex(ProjectWorktreeError, "failed retention"):
            record_worktree_disposition(
                self.root,
                self.journal_root,
                peer,
                decision="retire",
                reviewer="maintainer",
                rationale="retaining inside retiring checkout must fail closed",
                item_dispositions=[
                    ItemDisposition(
                        item_id=str(commit_item["item_id"]),
                        action="rejected",
                        expected_digest=commit_sha,
                        rationale="superseded by canonical implementation on main",
                    ),
                    ItemDisposition(
                        item_id=str(file_item["item_id"]),
                        action="retained",
                        expected_digest=str(file_item["digest"]),
                        retained_path=str(peer / "notes.txt"),
                    ),
                ],
            )

        # 3. Trivial age/name-only rejection rationale refuses
        with self.assertRaisesRegex(
            ProjectWorktreeError, "age or directory naming|substantive"
        ):
            record_worktree_disposition(
                self.root,
                self.journal_root,
                peer,
                decision="retire",
                reviewer="maintainer",
                rationale="superseded worktree with explicit review decision",
                item_dispositions=[
                    ItemDisposition(
                        item_id=str(commit_item["item_id"]),
                        action="rejected",
                        expected_digest=commit_sha,
                        rationale="old stale peer legacy",
                    ),
                    ItemDisposition(
                        item_id=str(file_item["item_id"]),
                        action="rejected",
                        expected_digest=str(file_item["digest"]),
                        rationale="superseded by canonical documentation on main",
                    ),
                ],
            )
        self.assertTrue(peer.exists())

    def test_concurrent_change_and_failed_removal_preserve_directory_and_resume(
        self,
    ) -> None:
        peer_a = self.linked(self.parent / "peer-a")
        peer_b = self.linked(self.parent / "peer-b")

        summary = initialize_worktree_migration(
            self.root, self.journal_root, target_branch="main"
        )
        cand_a = next(c for c in summary.candidates if Path(c.path) == peer_a)
        cand_b = next(c for c in summary.candidates if Path(c.path) == peer_b)

        for peer, cand in ((peer_a, cand_a), (peer_b, cand_b)):
            disp = record_worktree_disposition(
                self.root,
                self.journal_root,
                peer,
                decision="retire",
                reviewer="maintainer",
                rationale="clean merged legacy peer ready for retirement",
            )
            authorize_worktree_removal(
                self.root,
                self.journal_root,
                peer,
                actor="maintainer",
                reason="approved removal of audited clean legacy peer",
                expected_audit_identity=str(cand.audit_identity),
                expected_disposition_identity=str(disp.disposition_identity),
            )

        # Concurrent mutation on peer_a AFTER authorization must refuse removal!
        (peer_a / "late-arrival.txt").write_bytes(b"concurrent change\n")
        with self.assertRaisesRegex(ProjectWorktreeError, "revalidation failed"):
            retire_project_worktree(self.root, self.journal_root, peer_a)
        self.assertTrue(peer_a.exists())

        # Failed git worktree remove on peer_b leaves journal pending & preserves peer_b
        with self.assertRaisesRegex(ProjectWorktreeError, "exited 1"):
            retire_project_worktree(
                self.root,
                self.journal_root,
                peer_b,
                _git_remove=lambda _c, _w: (1, "simulated removal failure"),
            )
        self.assertTrue(peer_b.exists())
        mid_report = export_worktree_migration_report(self.root, self.journal_root)
        self.assertFalse(mid_report["summary"]["complete"])
        self.assertEqual(mid_report["summary"]["refused"], 1)
        self.assertEqual(mid_report["summary"]["failed_removal"], 1)

        # Resume migration: peer_b succeeds on retry; peer_a gets a fresh audit
        retired_b = retire_project_worktree(self.root, self.journal_root, peer_b)
        self.assertEqual(retired_b.status, "removed")
        self.assertFalse(peer_b.exists())

        # Idempotent resume on already-removed peer_b does not fail or repeat removal
        resumed_b = retire_project_worktree(
            self.root,
            self.journal_root,
            peer_b,
            _git_remove=lambda _c, _w: (_ for _ in ()).throw(
                AssertionError("removal must not repeat on resume")
            ),
        )
        self.assertEqual(resumed_b.status, "removed")

        # Re-run migrate to re-audit mutated peer_a and preserve peer_b terminal status
        resumed_summary = initialize_worktree_migration(
            self.root, self.journal_root, target_branch="main"
        )
        new_a = next(c for c in resumed_summary.candidates if Path(c.path) == peer_a)
        self.assertEqual(new_a.status, "pending")
        late_item = next(
            i for i in new_a.useful_items if i["path_or_ref"] == "late-arrival.txt"
        )
        disp_a = record_worktree_disposition(
            self.root,
            self.journal_root,
            peer_a,
            decision="retire",
            reviewer="maintainer",
            rationale="retain late-arriving file before retiring peer_a",
            item_dispositions=[
                ItemDisposition(
                    item_id=str(late_item["item_id"]),
                    action="retained",
                    expected_digest=str(late_item["digest"]),
                )
            ],
            retention_root=self.retention_root,
        )
        authorize_worktree_removal(
            self.root,
            self.journal_root,
            peer_a,
            actor="maintainer",
            reason="approved removal after retaining concurrent file",
            expected_audit_identity=str(new_a.audit_identity),
            expected_disposition_identity=str(disp_a.disposition_identity),
        )
        retired_a = retire_project_worktree(self.root, self.journal_root, peer_a)
        self.assertEqual(retired_a.status, "removed")
        self.assertFalse(peer_a.exists())

        # Verify retained bytes survived intact
        retained_path = Path(str(retired_a.item_dispositions[0]["retained_path"]))
        self.assertEqual(retained_path.read_bytes(), b"concurrent change\n")

        final_report = export_worktree_migration_report(self.root, self.journal_root)
        self.assertTrue(final_report["summary"]["complete"])
        self.assertEqual(final_report["summary"]["removed"], 2)
        self.assertTrue(final_report["proof"]["every_removed_candidate_revalidated"])
        self.assertTrue(
            final_report["proof"]["every_useful_item_retained_landed_or_rejected"]
        )
        self.assertTrue(final_report["proof"]["no_independent_clone_removed"])
        self.assertTrue(final_report["proof"]["no_force_removal_used"])
        self.assertTrue(final_report["proof"]["migration_complete"])

        # After retiring all legacy peers, placement enforcement passes!
        self.assertTrue(enforce_no_peer_worktrees(self.root)["enforced"])

    def test_journal_corruption_and_inside_repo_journal_refuse(self) -> None:
        peer = self.linked(self.parent / "clean-peer")
        for unsafe_journal in (
            self.root / "journal",
            peer / "journal",
            self.root / ".git" / "journal",
        ):
            with self.subTest(path=str(unsafe_journal)):
                with self.assertRaisesRegex(ProjectWorktreeError, "outside"):
                    initialize_worktree_migration(self.root, unsafe_journal)

        initialize_worktree_migration(
            self.root, self.journal_root, target_branch="main"
        )
        # Corrupt one stored object and verify fail-closed refusal without repair
        obj = next((self.journal_root / "migrations").rglob("objects/*.json"))
        obj.write_bytes(b"{}")
        with self.assertRaises(ProjectWorktreeError):
            export_worktree_migration_report(self.root, self.journal_root)
        self.assertEqual(obj.read_bytes(), b"{}")

    def test_full_cli_lifecycle_and_redacted_report(self) -> None:
        # Build a realistic mixed workspace:
        # 1. Legacy peer with ignored evidence + landed detached commit
        peer_landed = self.linked(self.parent / "legacy-landed")
        (peer_landed / ".gitignore").write_text("evidence.bin\n", encoding="utf-8")
        (peer_landed / "landed.txt").write_bytes(b"useful commit bytes\n")
        self.git(peer_landed, "add", ".gitignore", "landed.txt")
        self.git(peer_landed, "commit", "-qm", "useful detached work")
        landed_sha = self.git(peer_landed, "rev-parse", "HEAD").decode().strip()
        (peer_landed / "evidence.bin").write_bytes(b"retained qualification bytes\n")

        # 2. Independent clone sharing parent (must remain report-only & untouched)
        independent = self.parent / "independent-app"
        self.git(self.parent, "clone", "-q", str(self.root), str(independent))

        # Step 1: CLI migrate (discovers & audits)
        rc, mig = self._run_cli(
            "project",
            "worktree",
            "migrate",
            str(self.root),
            "--journal-root",
            str(self.journal_root),
            "--target-branch",
            "main",
        )
        self.assertEqual(rc, 0, mig)
        cand = next(
            c for c in mig["result"]["candidates"] if Path(c["path"]) == peer_landed
        )
        # Land the detached commit onto main via normal Git merge
        self.git(
            self.root, "merge", "-q", "--no-ff", "-m", "land peer work", landed_sha
        )

        # Write item dispositions JSON (commit landed with credentialed URL to test
        # redaction + ignored file retained).
        dispositions_file = self.custody_base / "dispositions.json"
        item_payload = []
        for item in cand["useful_items"]:
            if item["kind"] == "unmerged-commit":
                item_payload.append(
                    {
                        "item_id": item["item_id"],
                        "action": "landed",
                        "expected_digest": item["digest"],
                        "review_reference": "https://user:secret@github.com/org/repo/pull/42",
                    }
                )
            else:
                item_payload.append(
                    {
                        "item_id": item["item_id"],
                        "action": "retained",
                        "expected_digest": item["digest"],
                    }
                )
        dispositions_file.write_text(json.dumps(item_payload), encoding="utf-8")

        # Step 2: CLI dispose
        rc, disp = self._run_cli(
            "project",
            "worktree",
            "dispose",
            str(self.root),
            "--checkout",
            str(peer_landed),
            "--journal-root",
            str(self.journal_root),
            "--decision",
            "retire",
            "--reviewer",
            "maintainer",
            "--rationale",
            "commit landed on main and ignored evidence retained in external custody",
            "--dispositions-file",
            str(dispositions_file),
            "--retention-root",
            str(self.retention_root),
            "--target-branch",
            "main",
        )
        self.assertEqual(rc, 0, disp)
        disp_res = disp["result"]

        # Step 3: CLI authorize
        rc, auth = self._run_cli(
            "project",
            "worktree",
            "authorize",
            str(self.root),
            "--checkout",
            str(peer_landed),
            "--journal-root",
            str(self.journal_root),
            "--actor",
            "maintainer",
            "--reason",
            "explicit authorization after verified landing and retention",
            "--audit-identity",
            disp_res["audit_identity"],
            "--disposition-identity",
            disp_res["disposition_identity"],
        )
        self.assertEqual(rc, 0, auth)

        # Step 4: CLI retire
        rc, retired = self._run_cli(
            "project",
            "worktree",
            "retire",
            str(self.root),
            "--checkout",
            str(peer_landed),
            "--journal-root",
            str(self.journal_root),
        )
        self.assertEqual(rc, 0, retired)
        self.assertEqual(retired["result"]["status"], "removed")
        self.assertFalse(peer_landed.exists())
        self.assertTrue(independent.exists())

        # Step 5: CLI report (redacted!)
        report_file = self.custody_base / "migration-report.json"
        rc, rep = self._run_cli(
            "project",
            "worktree",
            "report",
            str(self.root),
            "--journal-root",
            str(self.journal_root),
            "--output",
            str(report_file),
        )
        self.assertEqual(rc, 0, rep)
        report_text = report_file.read_text(encoding="utf-8")
        # Private host paths and URL credentials MUST be redacted!
        self.assertNotIn(str(self.parent), report_text)
        self.assertNotIn("user:secret@", report_text)
        self.assertIn("<redacted>@", report_text)
        self.assertIn("<parent-directory>/legacy-landed", report_text)
        report_doc = rep["result"]
        self.assertTrue(report_doc["proof"]["every_removed_candidate_revalidated"])
        self.assertTrue(
            report_doc["proof"]["every_useful_item_retained_landed_or_rejected"]
        )
        self.assertTrue(report_doc["proof"]["no_independent_clone_removed"])
        self.assertTrue(report_doc["proof"]["no_force_removal_used"])
        self.assertTrue(report_doc["proof"]["migration_complete"])

        # Step 6: CLI create canonical worktree + enforce-placement passes
        rc, created = self._run_cli(
            "project",
            "worktree",
            "create",
            str(self.root),
            "--purpose",
            "follow-up",
            "--ref",
            "main",
            "--detach",
        )
        self.assertEqual(rc, 0, created)
        self.assertTrue(
            Path(created["result"]["path"]).is_relative_to(self.root / ".worktrees")
        )

        rc, enforced = self._run_cli(
            "project", "worktree", "enforce-placement", str(self.root)
        )
        self.assertEqual(rc, 0, enforced)
        self.assertTrue(enforced["result"]["enforced"])


if __name__ == "__main__":
    unittest.main()
