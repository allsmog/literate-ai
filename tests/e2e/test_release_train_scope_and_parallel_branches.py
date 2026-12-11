from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from literate_ai.project_releases import (
    ProjectReleaseError,
    ReleasePolicy,
    _required_release_collateral,
    check_release,
    create_release_plan,
    prepare_release,
)
from literate_ai.release_contributions import (
    CHECK_CLASSIFICATION_SCHEMA,
    ReleaseContributionsError,
    classify_candidate_check_failures,
    require_release_contributions_ready,
    sweep_release_contributions,
    validate_release_roadmap_goals,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(root: Path, *args: str) -> str:
    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_NAME", "Release Test")
    env.setdefault("GIT_AUTHOR_EMAIL", "release@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "Release Test")
    env.setdefault("GIT_COMMITTER_EMAIL", "release@example.com")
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


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _schema_validator(def_name: str) -> Draft202012Validator:
    schema_dir = REPO_ROOT / "schemas" / "v2"
    registry = Registry()
    for schema_file in schema_dir.glob("*.json"):
        doc = json.loads(schema_file.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and "$id" in doc:
            registry = registry.with_resource(doc["$id"], Resource.from_contents(doc))
    contract_uri = "urn:literate-ai:schema:v2:project-release-contracts"
    return Draft202012Validator(
        {"$ref": f"{contract_uri}#/$defs/{def_name}"},
        registry=registry,
        format_checker=FormatChecker(),
    )


def _create_parallel_release_repo(
    root: Path,
    remote: Path,
    *,
    release_train: dict | None = None,
    collateral: list[dict] | None = None,
) -> None:
    _git(remote, "init", "--bare")
    _git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(root, "init", "-b", "main")
    _git(root, "remote", "add", "origin", str(remote))
    (root / "literate.project.json").write_text("{}\n", encoding="utf-8")

    (root / "version.py").write_text('VERSION = "1.4.0-dev.0"\n', encoding="utf-8")
    _write_json(root / "project.json", {"version": "1.4.0-dev.0"})
    (root / "CHANGELOG.md").write_text(
        "# Changelog\n\n## Unreleased\n\n- Initial\n", encoding="utf-8"
    )
    (root / "docs").mkdir(exist_ok=True)
    (root / "docs" / "authority.md").write_text("# Authority\n", encoding="utf-8")
    (root / "docs" / "roadmap").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "roadmap" / "active-work.md").write_text(
        "# Active Work\n\n"
        "### [x] CORE-001 — Ship 1.4.0 core\n"
        "- **Release target:** 1.4.0\n\n"
        "### [ ] NEXT-001 — Ship 1.5.0 feature\n"
        "- **Release target:** 1.5.0\n",
        encoding="utf-8",
    )
    _write_json(
        root / "docs" / "roadmap" / "release-goals.json",
        {
            "schema": "literate-ai/release-roadmap-goals@1",
            "roadmap": "docs/roadmap/active-work.md",
            "releases": {
                "1.4.0": [{"id": "CORE-001"}],
                "1.5.0": [{"id": "NEXT-001"}],
            },
        },
    )
    policy: dict = {
        "schema": "literate-ai/release-policy@2",
        "version_scheme": "semver",
        "version_authority": {
            "path": "version.py",
            "format": "python-constant",
            "selectors": ["VERSION"],
        },
        "version_mirrors": [
            {
                "path": "project.json",
                "format": "json-pointer",
                "selectors": ["/version"],
            }
        ],
        "documentation_authority": ["docs/authority.md"],
        "allowed_transitions": ["patch", "minor", "major", "prerelease", "explicit"],
        "gate": {"argv": ["python3", "-c", "print('ok')"], "timeout_seconds": 60},
        "changelog": {"path": "CHANGELOG.md", "unreleased_heading": "## Unreleased"},
        "tag": {"prefix": "v", "signed": False},
        "remote": "origin",
        "provider": None,
        "release_train": release_train
        or {
            "max_blocking_goals": 2,
            "parallel_release_lines": True,
            "roadmap_goal_manifest": "docs/roadmap/release-goals.json",
            "scope_freeze": {
                "frozen_releases": {"1.4.0": ["CORE-001"]},
                "default_next_milestone": "1.5.0",
            },
        },
    }
    if collateral is not None:
        policy["collateral"] = collateral
    _write_json(root / "literate.release.json", policy)

    _git(root, "add", ".")
    _git(root, "commit", "-m", "initial 1.4.0-dev.0 on main")
    _git(root, "push", "-u", "origin", "main")


class ReleaseTrainScopeAndParallelBranchTests(unittest.TestCase):
    def test_root_release_policy_validates_against_schema_v2(self) -> None:
        policy_data = json.loads(
            (REPO_ROOT / "literate.release.json").read_text(encoding="utf-8")
        )
        validator = _schema_validator("release_policy_v2")
        errors = list(validator.iter_errors(policy_data))
        self.assertEqual(errors, [])
        policy = ReleasePolicy.from_dict(policy_data)
        self.assertIsNotNone(policy.release_train)
        assert policy.release_train is not None
        self.assertTrue(policy.release_train.parallel_release_lines)
        self.assertEqual(policy.release_train.max_blocking_goals, 15)
        self.assertEqual(policy.release_train.applies_to_releases_at_or_after, "1.6.0")

    def test_opt_in_collateral_cadence_major_vs_minor(self) -> None:
        policy_data = json.loads(
            (REPO_ROOT / "literate.release.json").read_text(encoding="utf-8")
        )
        policy = ReleasePolicy.from_dict(policy_data)
        revision = "a" * 40
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1.4.0 is explicitly opted in on collateral[0].opt_in_releases -> required
            with self.assertRaises(ProjectReleaseError):
                _required_release_collateral(
                    root,
                    policy,
                    version="1.4.0",
                    release_class="minor",
                    revision=revision,
                )
            # 1.5.0 is a routine minor not opted in -> collateral skipped
            self.assertEqual(
                _required_release_collateral(
                    root,
                    policy,
                    version="1.5.0",
                    release_class="minor",
                    revision=revision,
                ),
                [],
            )
            # 2.0.0 is a major release -> always required
            with self.assertRaises(ProjectReleaseError):
                _required_release_collateral(
                    root,
                    policy,
                    version="2.0.0",
                    release_class="major",
                    revision=revision,
                )
            # patch -> never required
            self.assertEqual(
                _required_release_collateral(
                    root,
                    policy,
                    version="1.4.1",
                    release_class="patch",
                    revision=revision,
                ),
                [],
            )

    def test_wip_cap_and_scope_freeze_enforcement_and_user_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            (root / "docs" / "roadmap").mkdir(parents=True)
            (root / "docs" / "roadmap" / "active-work.md").write_text(
                "# Active\n\n"
                "### [x] F-001 — Legacy 1\n- **Release target:** 1.5.0\n\n"
                "### [x] F-002 — Legacy 2\n- **Release target:** 1.5.0\n\n"
                "### [x] F-003 — Legacy 3\n- **Release target:** 1.5.0\n\n"
                "### [x] G-001 — First\n- **Release target:** 1.6.0\n\n"
                "### [x] G-002 — Second\n- **Release target:** 1.6.0\n\n"
                "### [x] G-003 — Third\n- **Release target:** 1.6.0\n",
                encoding="utf-8",
            )
            _write_json(
                root / "docs" / "roadmap" / "release-goals.json",
                {
                    "schema": "literate-ai/release-roadmap-goals@1",
                    "roadmap": "docs/roadmap/active-work.md",
                    "releases": {
                        "1.5.0": [
                            {"id": "F-001"},
                            {"id": "F-002"},
                            {"id": "F-003"},
                        ],
                        "1.6.0": [
                            {"id": "G-001"},
                            {"id": "G-002"},
                            {"id": "G-003"},
                        ],
                    },
                },
            )

            # Fails WIP cap (3 > 2) and scope freeze (G-003 unapproved)
            summary = validate_release_roadmap_goals(
                root,
                release="1.6.0",
                manifest_path="docs/roadmap/release-goals.json",
                release_train={
                    "max_blocking_goals": 2,
                    "applies_to_releases_at_or_after": "1.6.0",
                    "scope_freeze": {
                        "frozen_releases": {"1.6.0": ["G-001", "G-002"]},
                        "default_next_milestone": "1.7.0",
                    },
                },
            )
            train = summary["release_train"]
            self.assertFalse(summary["ready"])
            self.assertTrue(train["wip_cap_exceeded"])
            self.assertEqual(train["unapproved_scope_additions"], ["G-003"])
            self.assertEqual(train["default_next_milestone"], "1.7.0")

            # Directing-user override for G-003 clears freeze and effective WIP count
            summary_ok = validate_release_roadmap_goals(
                root,
                release="1.6.0",
                manifest_path="docs/roadmap/release-goals.json",
                release_train={
                    "max_blocking_goals": 2,
                    "applies_to_releases_at_or_after": "1.6.0",
                    "scope_freeze": {
                        "frozen_releases": {"1.6.0": ["G-001", "G-002"]},
                        "approved_overrides": {
                            "1.6.0": [
                                {
                                    "id": "G-003",
                                    "approved_by": "user",
                                    "approval_reference": "ADR-0085-override-1",
                                    "reason": "Directing user accepted P0 addition",
                                }
                            ]
                        },
                    },
                },
            )
            train_ok = summary_ok["release_train"]
            self.assertTrue(summary_ok["ready"])
            self.assertFalse(train_ok["wip_cap_exceeded"])
            self.assertEqual(train_ok["unapproved_scope_additions"], [])
            self.assertEqual(train_ok["approved_scope_overrides"], ["G-003"])

            # Agent-authored override fails closed (not ready, raises on require)
            summary_agent = validate_release_roadmap_goals(
                root,
                release="1.6.0",
                manifest_path="docs/roadmap/release-goals.json",
                release_train={
                    "max_blocking_goals": 2,
                    "scope_freeze": {
                        "frozen_releases": {"1.6.0": ["G-001", "G-002"]},
                        "approved_overrides": {
                            "1.6.0": [
                                {
                                    "id": "G-003",
                                    "approved_by": "agent",
                                    "approval_reference": "self",
                                    "reason": "agent self-approved",
                                }
                            ]
                        },
                    },
                },
            )
            self.assertFalse(summary_agent["ready"])
            self.assertEqual(
                summary_agent["release_train"]["unapproved_scope_additions"],
                ["G-003"],
            )
            with self.assertRaises(ReleaseContributionsError) as agent_err:
                require_release_contributions_ready({"roadmap_goals": summary_agent})
            self.assertEqual(agent_err.exception.code, "release.scope_freeze_violation")

            # Floor exemption: 1.5.0 is below applies_to_releases_at_or_after=1.6.0
            summary_exempt = validate_release_roadmap_goals(
                root,
                release="1.5.0",
                manifest_path="docs/roadmap/release-goals.json",
                release_train={
                    "max_blocking_goals": 2,
                    "applies_to_releases_at_or_after": "1.6.0",
                },
            )
            self.assertTrue(summary_exempt["ready"])
            self.assertIsNone(summary_exempt["release_train"]["max_blocking_goals"])
            self.assertFalse(summary_exempt["release_train"]["wip_cap_exceeded"])

    def test_parallel_release_branches_dry_run_and_live_without_cross_contamination(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            remote = Path(tmp) / "remote.git"
            root.mkdir()
            remote.mkdir()
            _create_parallel_release_repo(root, remote)

            # Parallel release/1.4.x branch while main advances to 1.5.0-dev.0
            _git(root, "checkout", "-b", "release/1.4.x")
            _git(root, "push", "-u", "origin", "release/1.4.x")

            _git(root, "checkout", "main")
            (root / "version.py").write_text(
                'VERSION = "1.5.0-dev.0"\n', encoding="utf-8"
            )
            _write_json(root / "project.json", {"version": "1.5.0-dev.0"})
            _git(root, "add", "version.py", "project.json")
            _git(root, "commit", "-m", "advance main to 1.5.0-dev.0")
            _git(root, "push", "origin", "main")

            # Switch back to release/1.4.x: main moved to 1.5.0-dev.0 with open
            # NEXT-001, yet release/1.4.x must plan dry-run (before pre-release flip)
            # and live 1.4.0 without being blocked by 1.5.0.
            _git(root, "checkout", "release/1.4.x")
            project_140_normal = SimpleNamespace(
                root=root,
                definition=SimpleNamespace(
                    framework_directory=None,
                    repository_policy=SimpleNamespace(
                        default_branch="main",
                        main_state=SimpleNamespace(value="free"),
                        pre_release_version=None,
                    ),
                ),
            )
            project_140_prerelease = SimpleNamespace(
                root=root,
                definition=SimpleNamespace(
                    framework_directory=None,
                    repository_policy=SimpleNamespace(
                        default_branch="main",
                        main_state=SimpleNamespace(value="pre-release"),
                        pre_release_version="1.4",
                    ),
                ),
            )
            auth_stub = {"actor": "release-admin", "mode": "strict", "reason": None}
            with (
                patch(
                    "literate_ai.project_releases.discover_project",
                    return_value=project_140_normal,
                ),
                patch(
                    "literate_ai.project_releases._authorize",
                    return_value=auth_stub,
                ),
            ):
                dry_plan = create_release_plan(
                    root,
                    transition="explicit",
                    explicit_version="1.4.0",
                    dry_run=True,
                )
            self.assertTrue(dry_plan["dry_run"])
            self.assertEqual(dry_plan["next_version"], "1.4.0")
            self.assertEqual(dry_plan["source_branch"], "release/1.4.x")
            self.assertTrue(dry_plan["release_train"]["parallel_release_lines"])
            self.assertTrue(dry_plan["release_train"]["version_mirror_isolated"])
            self.assertFalse(dry_plan["release_train"]["pre_release_state_ready"])

            # Validate dry-run plan against schema v2
            plan_validator = _schema_validator("release_plan")
            self.assertEqual(list(plan_validator.iter_errors(dry_plan)), [])

            # prepare_release and check_release must refuse dry-run plans
            dry_plan_path = Path(tmp) / "dry-plan.json"
            _write_json(dry_plan_path, dry_plan)
            with (
                patch(
                    "literate_ai.project_releases.discover_project",
                    return_value=project_140_prerelease,
                ),
                patch(
                    "literate_ai.project_releases._authorize",
                    return_value=auth_stub,
                ),
            ):
                with self.assertRaises(ProjectReleaseError) as prep_err:
                    prepare_release(root, dry_plan_path)
                self.assertEqual(
                    prep_err.exception.code, "release.plan_dry_run_forbidden"
                )
                with self.assertRaises(ProjectReleaseError) as chk_err:
                    check_release(
                        root, dry_plan_path, output=Path(tmp) / "prepared.json"
                    )
                self.assertEqual(
                    chk_err.exception.code, "release.plan_dry_run_forbidden"
                )

                # Live 1.4.0 plan succeeds on release/1.4.x while main is 1.5.0-dev.0
                live_140 = create_release_plan(
                    root,
                    transition="explicit",
                    explicit_version="1.4.0",
                    dry_run=False,
                )
            self.assertNotIn("dry_run", live_140)
            self.assertEqual(live_140["next_version"], "1.4.0")
            self.assertTrue(live_140["release_train"]["pre_release_state_ready"])
            self.assertEqual(list(plan_validator.iter_errors(live_140)), [])

            # Negative control A: partial mirror leak on release/1.4.x
            _write_json(root / "project.json", {"version": "1.5.0-dev.0"})
            _git(root, "add", "project.json")
            _git(root, "commit", "-m", "accidentally pre-bump 1.5.0 mirror on 1.4.x")
            with (
                patch(
                    "literate_ai.project_releases.discover_project",
                    return_value=project_140_prerelease,
                ),
                patch(
                    "literate_ai.project_releases._authorize",
                    return_value=auth_stub,
                ),
            ):
                with self.assertRaises(ProjectReleaseError) as mismatch_err:
                    create_release_plan(
                        root,
                        transition="explicit",
                        explicit_version="1.4.0",
                        dry_run=True,
                    )
            self.assertEqual(mismatch_err.exception.code, "release.version_mismatch")

            # Negative control B: full 1.5.0 contamination on release/1.4.x
            (root / "version.py").write_text(
                'VERSION = "1.5.0-dev.0"\n', encoding="utf-8"
            )
            _git(root, "add", "version.py")
            _git(
                root, "commit", "--amend", "-m", "contaminate release/1.4.x with 1.5.0"
            )
            with (
                patch(
                    "literate_ai.project_releases.discover_project",
                    return_value=project_140_prerelease,
                ),
                patch(
                    "literate_ai.project_releases._authorize",
                    return_value=auth_stub,
                ),
            ):
                with self.assertRaises(ProjectReleaseError) as contam_err:
                    create_release_plan(
                        root,
                        transition="explicit",
                        explicit_version="1.5.0",
                        dry_run=True,
                    )
            self.assertEqual(
                contam_err.exception.code, "release.version_mirror_contamination"
            )
            _git(root, "reset", "--hard", "HEAD~1")

            # On main (1.5.0-dev.0), complete NEXT-001 and plan 1.5.0 on release/1.5.x
            _git(root, "checkout", "main")
            _git(root, "checkout", "-b", "release/1.5.x")
            project_150_prerelease = SimpleNamespace(
                root=root,
                definition=SimpleNamespace(
                    framework_directory=None,
                    repository_policy=SimpleNamespace(
                        default_branch="main",
                        main_state=SimpleNamespace(value="pre-release"),
                        pre_release_version="1.5",
                    ),
                ),
            )
            # Dry-run before NEXT-001 finishes fails on incomplete 1.5.0 goal
            with (
                patch(
                    "literate_ai.project_releases.discover_project",
                    return_value=project_150_prerelease,
                ),
                patch(
                    "literate_ai.project_releases._authorize",
                    return_value=auth_stub,
                ),
            ):
                with self.assertRaises(ProjectReleaseError) as open_150_err:
                    create_release_plan(
                        root,
                        transition="explicit",
                        explicit_version="1.5.0",
                        dry_run=True,
                    )
            self.assertEqual(
                open_150_err.exception.code, "release.roadmap_goals_incomplete"
            )

            # Mark NEXT-001 done on release/1.5.x -> dry-run and live plans succeed
            (root / "docs" / "roadmap" / "active-work.md").write_text(
                "# Active Work\n\n"
                "### [x] CORE-001 — Ship 1.4.0 core\n"
                "- **Release target:** 1.4.0\n\n"
                "### [x] NEXT-001 — Ship 1.5.0 feature\n"
                "- **Release target:** 1.5.0\n",
                encoding="utf-8",
            )
            _git(root, "add", "docs/roadmap/active-work.md")
            _git(root, "commit", "-m", "complete NEXT-001")
            _git(root, "push", "-u", "origin", "release/1.5.x")

            with (
                patch(
                    "literate_ai.project_releases.discover_project",
                    return_value=project_150_prerelease,
                ),
                patch(
                    "literate_ai.project_releases._authorize",
                    return_value=auth_stub,
                ),
            ):
                dry_150 = create_release_plan(
                    root,
                    transition="explicit",
                    explicit_version="1.5.0",
                    dry_run=True,
                )
                live_150 = create_release_plan(
                    root,
                    transition="explicit",
                    explicit_version="1.5.0",
                    dry_run=False,
                )
            self.assertTrue(dry_150["dry_run"])
            self.assertEqual(dry_150["next_version"], "1.5.0")
            self.assertIn(
                "release/1.4.x", dry_150["release_train"]["other_release_lines"]
            )
            self.assertEqual(live_150["next_version"], "1.5.0")

    def test_pre_existing_base_failure_vs_candidate_regression_classification(
        self,
    ) -> None:
        base_sha = "1" * 40
        pr_checks = [
            {"name": "unit-tests", "conclusion": "SUCCESS", "workflowName": "CI"},
            {"name": "windows-smoke", "conclusion": "FAILURE", "workflowName": "CI"},
            {"name": "new-lint-check", "conclusion": "FAILURE", "workflowName": "CI"},
        ]
        base_checks = [
            {"name": "unit-tests", "conclusion": "SUCCESS", "workflowName": "CI"},
            {"name": "windows-smoke", "conclusion": "FAILURE", "workflowName": "CI"},
            {"name": "new-lint-check", "conclusion": "SUCCESS", "workflowName": "CI"},
        ]
        triage = classify_candidate_check_failures(
            candidate_checks=pr_checks,
            base_checks=base_checks,
            base_revision=base_sha,
        )
        self.assertEqual(triage["schema"], CHECK_CLASSIFICATION_SCHEMA)
        self.assertEqual(triage["base_revision"], base_sha)
        self.assertTrue(triage["base_evidence_available"])
        self.assertEqual(len(triage["pre_existing_on_base"]), 1)
        self.assertEqual(triage["pre_existing_on_base"][0]["name"], "windows-smoke")
        self.assertEqual(len(triage["candidate_introduced"]), 1)
        self.assertEqual(triage["candidate_introduced"][0]["name"], "new-lint-check")

        # Fail closed when base check evidence is unavailable.
        unavailable = classify_candidate_check_failures(
            candidate_checks=pr_checks,
            base_checks=None,
            base_revision=base_sha,
        )
        self.assertFalse(unavailable["base_evidence_available"])
        self.assertEqual(len(unavailable["pre_existing_on_base"]), 0)
        self.assertEqual(len(unavailable["candidate_introduced"]), 2)
        self.assertTrue(
            all(
                item["reason"] == "base-check-evidence-unavailable"
                for item in unavailable["candidate_introduced"]
            )
        )

    def test_sweep_attaches_check_triage_and_next_release_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            remote = Path(tmp) / "remote.git"
            root.mkdir()
            remote.mkdir()
            _create_parallel_release_repo(root, remote)
            base_sha = _git(root, "rev-parse", "HEAD")

            fake_issues = [
                {
                    "number": 42,
                    "title": "Non-P0 enhancement discovered mid-cycle",
                    "state": "OPEN",
                    "milestone": None,
                    "labels": [{"name": "enhancement"}],
                    "comments": [],
                    "url": "https://example.invalid/issues/42",
                }
            ]
            fake_reviews = [
                {
                    "number": 99,
                    "title": "PR with pre-existing base failure only",
                    "state": "OPEN",
                    "milestone": {"title": "1.4.0"},
                    "labels": [],
                    "comments": [
                        {
                            "body": (
                                "<!-- litai-release-disposition: "
                                '{"schema":"literate-ai/release-contribution-disposition@1",'
                                '"decision":"include","release":"1.4.0","milestone":"1.4.0",'
                                '"reason":"in scope","state":"open"} -->'
                            )
                        }
                    ],
                    "headRefName": "fix/foo",
                    "baseRefName": "main",
                    "baseRefOid": base_sha,
                    "statusCheckRollup": [
                        {
                            "name": "flake-on-base",
                            "conclusion": "FAILURE",
                            "workflowName": "CI",
                        },
                        {
                            "name": "unit",
                            "conclusion": "SUCCESS",
                            "workflowName": "CI",
                        },
                    ],
                    "url": "https://example.invalid/pull/99",
                }
            ]

            with (
                patch(
                    "literate_ai.release_contributions.inspect_project_tracker",
                    return_value={
                        "forge": "github",
                        "git_root": str(root),
                        "url": "https://github.com/example/demo.git",
                    },
                ),
                patch(
                    "literate_ai.release_contributions._github_items",
                    return_value=(fake_issues, fake_reviews),
                ),
            ):
                result = sweep_release_contributions(
                    root,
                    release="1.4.0",
                    current_milestone="1.4.0",
                    roadmap_goal_manifest="docs/roadmap/release-goals.json",
                    refresh_remote=False,
                    release_train={
                        "max_blocking_goals": 2,
                        "scope_freeze": {
                            "frozen_releases": {"1.4.0": ["CORE-001"]},
                            "default_next_milestone": "1.5.0",
                        },
                    },
                    base_check_runs={
                        "main": {
                            "revision": base_sha,
                            "checks": [
                                {
                                    "name": "flake-on-base",
                                    "conclusion": "FAILURE",
                                    "workflowName": "CI",
                                },
                                {
                                    "name": "unit",
                                    "conclusion": "SUCCESS",
                                    "workflowName": "CI",
                                },
                            ],
                        }
                    },
                )
            self.assertEqual(len(result["check_triage"]), 1)
            triage_entry = result["check_triage"][0]
            self.assertEqual(triage_entry["candidate_introduced"], [])
            self.assertEqual(len(triage_entry["pre_existing_on_base"]), 1)
            self.assertEqual(
                result["reviews"][0]["check_failures"]["pre_existing_on_base"][0][
                    "name"
                ],
                "flake-on-base",
            )
            # Open non-P0 items route to the next milestone when frozen.
            self.assertGreaterEqual(len(result["next_release_routing"]), 1)
            self.assertEqual(
                result["next_release_routing"][0]["recommended_milestone"], "1.5.0"
            )

            # require_release_contributions_ready still fails on open items.
            with self.assertRaises(ReleaseContributionsError):
                require_release_contributions_ready(result)

    def test_cli_wires_dry_run_and_classify_base_checks(self) -> None:
        from literate_ai.cli import main as cli_main

        with (
            patch(
                "literate_ai.cli.release.create_release_plan",
                return_value={"schema": "literate-ai/release-plan@1", "dry_run": True},
            ) as mock_plan,
        ):
            rc = cli_main(["release", "plan", "--dry-run", "--version", "1.5.0"])
        self.assertEqual(rc, 0)
        mock_plan.assert_called_once_with(
            Path("."),
            transition="explicit",
            explicit_version="1.5.0",
            dry_run=True,
        )

        train_policy = SimpleNamespace(
            to_dict=lambda: {"parallel_release_lines": True, "max_blocking_goals": 15}
        )
        fake_policy = SimpleNamespace(
            contributions=SimpleNamespace(
                current_milestone="{version}",
                roadmap_goal_manifest="docs/roadmap/release-goals.json",
            ),
            release_train=train_policy,
        )
        with (
            patch(
                "literate_ai.cli.release.load_release_policy",
                return_value=(Path("."), fake_policy),
            ),
            patch(
                "literate_ai.release_contributions.sweep_release_contributions",
                return_value={
                    "schema": "literate-ai/release-contributions@1",
                    "ready": True,
                },
            ) as mock_sweep,
        ):
            rc = cli_main(
                [
                    "release",
                    "contributions",
                    "sweep",
                    "--version",
                    "1.5.0",
                    "--classify-base-checks",
                ]
            )
        self.assertEqual(rc, 0)
        mock_sweep.assert_called_once_with(
            Path("."),
            release="1.5.0",
            current_milestone="1.5.0",
            remote="origin",
            default_branch="main",
            roadmap_goal_manifest="docs/roadmap/release-goals.json",
            release_train={"parallel_release_lines": True, "max_blocking_goals": 15},
            query_base_checks=True,
        )


if __name__ == "__main__":
    unittest.main()
