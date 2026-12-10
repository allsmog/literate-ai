"""Canonical project-scoped worktree placement, enforcement, and guidance tests."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from argparse import Namespace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from literate_ai.adapters.peer_work import (
    garbage_collect_peer_work,
    mark_branch_lifecycle,
    survey_peer_work,
)
from literate_ai.adapters.project_worktrees import (
    ProjectWorktreeError,
    create_project_worktree,
    enforce_no_peer_worktrees,
    reserve_project_worktree,
    resolve_project_worktree_location,
    validate_worktree_placement,
)
from literate_ai.application.project_guidance import project_guidance
from literate_ai.cli.project import project_worktree_from_args
from tests.support.symlinks import skip_unless_symlinks_followable

ROOT = Path(__file__).resolve().parents[2]


def _git(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
    )
    return subprocess.run(
        (
            "git",
            "-c",
            "user.name=Literate AI test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *arguments,
        ),
        cwd=root,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


class ProjectWorktreeLocationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.parent = Path(self.temporary.name).resolve()
        self.root = self.parent / "project"
        self.root.mkdir()
        _git(self.root, "init", "-q", "-b", "main")
        (self.root / "tracked.txt").write_text("root\n", encoding="utf-8")
        _git(self.root, "add", "tracked.txt")
        _git(self.root, "commit", "-qm", "initial")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_canonical_and_linked_checkouts_resolve_the_same_root(self) -> None:
        canonical = resolve_project_worktree_location(self.root)
        self.assertEqual(canonical.canonical_checkout, self.root.resolve())
        self.assertEqual(canonical.common_directory, self.root.resolve() / ".git")
        self.assertEqual(canonical.worktree_root, self.root.resolve() / ".worktrees")

        linked = self.root / ".worktrees" / "existing"
        linked.parent.mkdir()
        _git(self.root, "worktree", "add", "-q", "--detach", str(linked), "HEAD")
        from_linked = resolve_project_worktree_location(linked)
        self.assertEqual(from_linked.canonical_checkout, canonical.canonical_checkout)
        self.assertEqual(from_linked.worktree_root, canonical.worktree_root)
        self.assertNotEqual(
            from_linked.registration_identity, canonical.registration_identity
        )

    def test_cli_reports_the_same_public_location_contract(self) -> None:
        report = project_worktree_from_args(
            Namespace(worktree_action="location", path=str(self.root))
        )
        self.assertEqual(
            report["worktree_root"], str(self.root.resolve() / ".worktrees")
        )
        self.assertTrue(report["placement_enforced"])
        self.assertTrue(str(report["location_identity"]).startswith("sha256:"))

    def test_bare_repository_and_link_like_worktree_root_refuse(self) -> None:
        bare = self.parent / "bare.git"
        _git(self.parent, "clone", "--bare", "-q", str(self.root), str(bare))
        with self.assertRaisesRegex(ProjectWorktreeError, "bare|common"):
            resolve_project_worktree_location(bare)

        skip_unless_symlinks_followable(self, directory=self.parent)
        outside = self.parent / "outside-dir"
        outside.mkdir()
        (self.root / ".worktrees").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ProjectWorktreeError, "link-like|unsafe"):
            resolve_project_worktree_location(self.root)

    def test_placement_validation_rejects_peers_temp_reserved_names_and_collisions(
        self,
    ) -> None:
        valid = self.root / ".worktrees" / "task-alpha"
        location = validate_worktree_placement(self.root, valid)
        self.assertEqual(location.worktree_root, self.root / ".worktrees")

        for disallowed in (
            self.parent / "sibling-task",
            self.root / "parents" / "upstream",
            self.root / ".git" / "nested",
            self.root / ".worktrees" / "CON",
            self.root / ".worktrees" / "com1.txt",
            self.root / ".worktrees" / "trailing.",
            self.root / ".worktrees" / ("a" * 70),
        ):
            with self.subTest(target=str(disallowed)):
                with self.assertRaises(ProjectWorktreeError):
                    validate_worktree_placement(self.root, disallowed)

        with self.assertRaisesRegex(ProjectWorktreeError, "exceeds"):
            validate_worktree_placement(self.root, valid, maximum_path_length=10)

        (self.root / ".worktrees").mkdir()
        (self.root / ".worktrees" / "Task-Alpha").mkdir()
        with self.assertRaisesRegex(ProjectWorktreeError, "collides"):
            validate_worktree_placement(
                self.root, self.root / ".worktrees" / "task-alpha"
            )

    def test_atomic_reservation_detects_casefold_and_duplicate_collisions(self) -> None:
        with reserve_project_worktree(
            self.root, purpose="Feature Fix", branch_or_revision="main"
        ) as first:
            with self.assertRaisesRegex(ProjectWorktreeError, "collides|reserved"):
                reserve_project_worktree(
                    self.root, purpose="Feature Fix", branch_or_revision="main"
                )
            self.assertEqual(first.path.parent, self.root / ".worktrees")

    def test_create_project_worktree_and_enforce_no_peer_worktrees(self) -> None:
        created = create_project_worktree(
            self.root,
            purpose="audit task",
            branch_or_revision="main",
            new_branch="feat/audit-task",
        )
        self.assertEqual(created.path.parent, self.root / ".worktrees")
        self.assertEqual(created.branch, "feat/audit-task")
        self.assertFalse(created.detached)
        # Canonical checkout remains clean because /.worktrees/ is excluded
        self.assertEqual(_git(self.root, "status", "--porcelain").stdout, "")

        # Independent project sharing parent directory does not violate placement
        independent = self.parent / "other-project"
        independent.mkdir()
        _git(independent, "init", "-q", "-b", "main")
        (independent / "file.txt").write_text("other\n", encoding="utf-8")
        _git(independent, "add", "file.txt")
        _git(independent, "commit", "-qm", "init")

        enforced = enforce_no_peer_worktrees(self.root)
        self.assertTrue(enforced["enforced"])
        self.assertEqual(enforced["peer_violations"], [])

        # Adding a legacy peer worktree triggers placement enforcement failure
        peer = self.parent / "legacy-peer"
        _git(self.root, "worktree", "add", "-q", "--detach", str(peer), "HEAD")
        with self.assertRaisesRegex(ProjectWorktreeError, "peer-directory worktrees"):
            enforce_no_peer_worktrees(self.root)

    def test_guidance_template_and_peer_work_gc_enforce_canonical_policy(self) -> None:
        template_gitignore = (
            ROOT / "src" / "literate_ai" / "project_template" / "project.gitignore"
        ).read_text(encoding="utf-8")
        self.assertIn("/.worktrees/", template_gitignore)

        skill_catalog = (
            ROOT
            / "skills"
            / "agent"
            / "develop-in-production-workflow"
            / "staging"
            / "dev"
            / "survey-peer-work"
            / "SKILL.md"
        ).read_bytes()
        skill_template = (
            ROOT
            / "src"
            / "literate_ai"
            / "project_template"
            / "skills"
            / "agent"
            / "develop-in-production-workflow"
            / "staging"
            / "dev"
            / "survey-peer-work"
            / "SKILL.md"
        ).read_bytes()
        self.assertEqual(skill_catalog, skill_template)

        # Guidance projects canonical worktree placement for develop and gc
        (self.root / "literate.project.json").write_text(
            (ROOT / "literate.project.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        dev_guidance = project_guidance(self.root, operation="develop")
        dev_cmds = {item["id"]: item["argv"] for item in dev_guidance["argv"]}
        self.assertEqual(
            dev_cmds["worktree-location"], ["litai", "project", "worktree", "location"]
        )
        gc_guidance = project_guidance(self.root, operation="gc")
        gc_cmds = {item["id"]: item["argv"] for item in gc_guidance["argv"]}
        self.assertEqual(
            gc_cmds["worktree-discover"], ["litai", "project", "worktree", "discover"]
        )

        # peer-work GC must NOT delete a legacy peer worktree even when merged & old
        peer = self.parent / "legacy-merged-peer"
        _git(self.root, "checkout", "-q", "-b", "legacy-merged")
        (self.root / "tracked.txt").write_text("merged work\n", encoding="utf-8")
        _git(self.root, "add", "tracked.txt")
        _git(self.root, "commit", "-qm", "merged work")
        _git(self.root, "checkout", "-q", "main")
        _git(self.root, "merge", "-q", "--no-ff", "-m", "land", "legacy-merged")
        _git(self.root, "worktree", "add", "-q", str(peer), "legacy-merged")
        _git(self.root, "remote", "add", "origin", "https://github.com/org/repo.git")

        marked_at = datetime(2026, 1, 1, tzinfo=UTC)
        mark_branch_lifecycle(
            self.root,
            state="merged",
            branch="legacy-merged",
            actor="alice",
            clock=lambda: marked_at,
        )

        def no_reviews(command, _root, _timeout):
            return subprocess.CompletedProcess(command, 0, "[]", "")

        survey = survey_peer_work(self.root, when="end", run_command=no_reviews)
        self.assertIn("worktree_inventory", survey)
        by_path = {item["path"]: item for item in survey["worktrees"]}
        self.assertEqual(
            by_path[str(peer.resolve())]["placement"], "legacy-peer-worktree"
        )

        gc_result = garbage_collect_peer_work(
            self.root,
            apply=True,
            authorize_delete=True,
            run_command=no_reviews,
            clock=lambda: marked_at + timedelta(days=10),
        )
        self.assertEqual(gc_result["deleted"], [])
        self.assertTrue(peer.exists())
        rejected = next(
            item for item in gc_result["rejected"] if item["branch"] == "legacy-merged"
        )
        self.assertIn("legacy-peer-worktree-requires-migration", rejected["reasons"])


if __name__ == "__main__":
    unittest.main()
