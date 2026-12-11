"""Recurring-mistake history mining and structural enforcers (SELF-EVAL-001).

Implements the deterministic core behind ``skills/agent/correct-recurring-mistakes``:
1. Mine ``git log`` fix, revert, and review commits into recurring mistake classes
   (``>= 2`` occurrences).
2. Enforce the four-tier structural correction hierarchy:
   ``architecture`` -> ``types_lint_ci`` -> ``behavior_test`` -> ``prose_last``.
   ``prose_last`` entries are refused unless they state why higher-level enforcement
   is infeasible.
3. Run executable structural checks uniformly against either the live working tree
   or any historical Git revision (via read-only ``git ls-tree`` / ``git show``) so
   every new enforcer is proven to fail on its historical pre-fix commit and pass on
   ``HEAD``.
4. Maintain and validate a canonical rule-to-enforcer table.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from literate_ai.documentation import markdown_anchors

MISTAKE_CLUSTERS_SCHEMA = "literate-ai/recurring-mistake-clusters@1"
ENFORCER_REPORT_SCHEMA = "literate-ai/recurring-mistake-enforcer-report@1"
HISTORICAL_PROOF_SCHEMA = "literate-ai/recurring-mistake-historical-proof@1"

ENFORCER_LEVELS: tuple[str, ...] = (
    "architecture",
    "types_lint_ci",
    "behavior_test",
    "prose_last",
)
ENFORCER_LEVEL_RANK: Mapping[str, int] = {
    level: index + 1 for index, level in enumerate(ENFORCER_LEVELS)
}

# Agent skills intentionally divergent between framework checkout and derived
# project init template. Every other shared skills/agent/**/SKILL.md must stay
# byte-identical.
INTENTIONAL_AGENT_SKILL_TEMPLATE_DIVERGENCES: frozenset[str] = frozenset(
    {
        "configure-test-workers/SKILL.md",
    }
)

# Test-only top-level packages that must never be imported by runtime package
# modules under src/literate_ai/.
FORBIDDEN_RUNTIME_IMPORT_ROOTS: frozenset[str] = frozenset(
    {
        "pytest",
        "_pytest",
        "tests",
    }
)

_FIX_COMMIT_SIGNAL = re.compile(
    r"\b(?:fix|fixes|fixed|revert|reverted|repair|parity|register|"
    r"stop\s+importing|sanitize|stale|broken|drift|anchor|heading|ruff|format|lint)\b",
    re.IGNORECASE,
)

_ROADMAP_HEADING_RE = re.compile(
    r"^###\s+\[([^\]]+)\]\s+([A-Z][A-Z0-9-]+)\b", re.MULTILINE
)
_OWNING_QUEUE_ANCHOR_RE = re.compile(
    r"^\s*-\s+\*\*Owning queue item:\*\*.*\[[^\]]+\]\(active-work\.md#([^)]+)\)",
    re.MULTILINE,
)


class RecurringMistakeError(RuntimeError):
    """History mining, structural enforcement, or enforcer-table validation failed."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def _canonical_digest(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _run_git(
    repo_root: Path, *arguments: str, timeout: float = 30.0
) -> subprocess.CompletedProcess[bytes]:
    try:
        completed = subprocess.run(
            ("git", "-C", str(repo_root), *arguments),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RecurringMistakeError(
            "recurring_mistakes.git_unavailable",
            f"git command failed for {repo_root}: {exc}",
        ) from exc
    return completed


def _git_revision_exists(repo_root: Path, revision: str) -> bool:
    completed = _run_git(repo_root, "rev-parse", "--verify", f"{revision}^{{commit}}")
    return completed.returncode == 0


def _git_resolve_commit(repo_root: Path, revision: str) -> str:
    completed = _run_git(repo_root, "rev-parse", "--verify", f"{revision}^{{commit}}")
    if completed.returncode != 0:
        raise RecurringMistakeError(
            "recurring_mistakes.revision_unavailable",
            f"git revision is not reachable in local history: {revision}",
        )
    return completed.stdout.decode("utf-8").strip()


class _TreeReader:
    """Uniform read-only view over either a working tree or a Git revision."""

    def __init__(self, repo_root: Path, revision: str | None = None) -> None:
        self.repo_root = repo_root.resolve()
        self.revision = revision

    def list_files(self, prefix: str) -> tuple[str, ...]:
        normalized = prefix.strip("/")
        if self.revision is None:
            base = self.repo_root / normalized
            if not base.is_dir():
                return ()
            return tuple(
                sorted(
                    path.relative_to(self.repo_root).as_posix()
                    for path in base.rglob("*")
                    if path.is_file() and not path.is_symlink()
                )
            )
        completed = _run_git(
            self.repo_root, "ls-tree", "-r", "--name-only", self.revision, normalized
        )
        if completed.returncode != 0:
            return ()
        return tuple(
            sorted(
                line
                for line in completed.stdout.decode(
                    "utf-8", errors="replace"
                ).splitlines()
                if line
            )
        )

    def read_bytes(self, relative_path: str) -> bytes | None:
        if self.revision is None:
            target = self.repo_root / relative_path
            if not target.is_file() or target.is_symlink():
                return None
            return target.read_bytes()
        completed = _run_git(self.repo_root, "show", f"{self.revision}:{relative_path}")
        if completed.returncode != 0:
            return None
        return completed.stdout

    def read_text(self, relative_path: str) -> str | None:
        raw = self.read_bytes(relative_path)
        if raw is None:
            return None
        return raw.decode("utf-8", errors="replace")


@dataclass(frozen=True, slots=True)
class MinedCommit:
    """One non-merge commit inspected during history mining."""

    commit: str
    subject: str
    files: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "commit": self.commit,
            "subject": self.subject,
            "files": list(self.files),
        }


@dataclass(frozen=True, slots=True)
class MistakeClusterRule:
    """Deterministic classifier mapping git commits into a recurring mistake class."""

    class_id: str
    title: str
    recommended_level: str
    subject_pattern: re.Pattern[str]
    path_prefixes: tuple[str, ...] = ()


DEFAULT_CLUSTER_RULES: tuple[MistakeClusterRule, ...] = (
    MistakeClusterRule(
        class_id="schema-public-id-unregistered",
        title="JSON schema $id definitions omitted from schemas/v2/index.json",
        recommended_level="types_lint_ci",
        subject_pattern=re.compile(
            r"(?:register.*schema|schema.*catalog\s+index|v2\s+catalog\s+index)",
            re.IGNORECASE,
        ),
        path_prefixes=("schemas/",),
    ),
    MistakeClusterRule(
        class_id="agent-skill-template-drift",
        title="Canonical skills/agent SKILL.md edited without mirroring init template",
        recommended_level="types_lint_ci",
        subject_pattern=re.compile(
            r"(?:skill.*parity|init\s+template.*skill|project\s+template.*skill|release\s+skill.*parity)",
            re.IGNORECASE,
        ),
        path_prefixes=(
            "skills/agent/",
            "src/literate_ai/project_template/skills/agent/",
        ),
    ),
    MistakeClusterRule(
        class_id="roadmap-goal-heading-and-anchor-drift",
        title="Roadmap release-goal headings or Owning queue item anchors out of sync",
        recommended_level="types_lint_ci",
        subject_pattern=re.compile(
            r"(?:roadmap\s+anchor|owner\s+link|fix\s+[A-Z0-9-]+\s+heading|roadmap\s+headings)",
            re.IGNORECASE,
        ),
        path_prefixes=("docs/roadmap/",),
    ),
    MistakeClusterRule(
        class_id="runtime-source-test-import-leak",
        title="Runtime modules under src/literate_ai import test-only packages",
        recommended_level="types_lint_ci",
        subject_pattern=re.compile(
            r"(?:stop\s+importing\s+pytest|pytest\s+internals|test_.*import)",
            re.IGNORECASE,
        ),
        path_prefixes=("src/literate_ai/",),
    ),
    MistakeClusterRule(
        class_id="lifecycle-driver-pin-drift",
        title="Lifecycle driver TCB or documentation review pins drifted after edits",
        recommended_level="types_lint_ci",
        subject_pattern=re.compile(
            r"(?:re-?pin|refresh\s+driver|record.*driver.*pin|driver\s+TCB)",
            re.IGNORECASE,
        ),
        path_prefixes=("literate.project.json",),
    ),
    MistakeClusterRule(
        class_id="python-format-and-lint-drift",
        title="Unformatted or long Python lines committed before ruff check",
        recommended_level="types_lint_ci",
        subject_pattern=re.compile(
            r"(?:\bruff\b|\bformat\b.*(?:test|adapter|wave|import)|line-length|wrap\s+long)",
            re.IGNORECASE,
        ),
        path_prefixes=("src/", "tests/", "scripts/"),
    ),
)


@dataclass(frozen=True, slots=True)
class MinedMistakeCluster:
    """One recurring mistake class mined from git history."""

    class_id: str
    title: str
    recommended_level: str
    occurrences: int
    commits: tuple[MinedCommit, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "class_id": self.class_id,
            "title": self.title,
            "recommended_level": self.recommended_level,
            "occurrences": self.occurrences,
            "commits": [item.to_dict() for item in self.commits],
        }


def mine_recurring_mistake_clusters(
    repo_root: Path,
    *,
    revision: str = "HEAD",
    max_commits: int = 1200,
    min_occurrences: int = 2,
    rules: Sequence[MistakeClusterRule] = DEFAULT_CLUSTER_RULES,
) -> dict[str, Any]:
    """Cluster recurring fix/revert/review mistake classes from git history."""

    if max_commits < 1:
        raise RecurringMistakeError(
            "recurring_mistakes.max_commits_invalid", "max_commits must be >= 1"
        )
    if min_occurrences < 2:
        raise RecurringMistakeError(
            "recurring_mistakes.min_occurrences_invalid",
            "min_occurrences must be >= 2 so only genuinely recurring classes qualify",
        )
    resolved_head = _git_resolve_commit(repo_root, revision)
    completed = _run_git(
        repo_root,
        "log",
        resolved_head,
        "--no-merges",
        f"-n{max_commits}",
        "--name-only",
        "--pretty=format:===COMMIT===%n%H%n%s",
    )
    if completed.returncode != 0:
        raise RecurringMistakeError(
            "recurring_mistakes.git_log_failed",
            completed.stderr.decode("utf-8", errors="replace").strip(),
        )

    commits: list[MinedCommit] = []
    raw_text = completed.stdout.decode("utf-8", errors="replace")
    for block in raw_text.split("===COMMIT===\n"):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        commit_hash = lines[0]
        subject = lines[1]
        files = tuple(lines[2:])
        commits.append(MinedCommit(commit=commit_hash, subject=subject, files=files))

    fix_commits = [item for item in commits if _FIX_COMMIT_SIGNAL.search(item.subject)]
    grouped: dict[str, list[MinedCommit]] = {rule.class_id: [] for rule in rules}
    rules_by_id = {rule.class_id: rule for rule in rules}

    for entry in commits:
        for rule in rules:
            if not rule.subject_pattern.search(entry.subject):
                continue
            if rule.path_prefixes and not any(
                path.startswith(rule.path_prefixes) for path in entry.files
            ):
                continue
            grouped[rule.class_id].append(entry)
            break

    clusters = [
        MinedMistakeCluster(
            class_id=class_id,
            title=rules_by_id[class_id].title,
            recommended_level=rules_by_id[class_id].recommended_level,
            occurrences=len(matched),
            commits=tuple(matched),
        )
        for class_id, matched in grouped.items()
        if len(matched) >= min_occurrences
    ]
    clusters.sort(key=lambda item: (-item.occurrences, item.class_id))

    return {
        "schema": MISTAKE_CLUSTERS_SCHEMA,
        "revision": resolved_head,
        "scanned_commits": len(commits),
        "fix_signal_commits": len(fix_commits),
        "min_occurrences": min_occurrences,
        "enforcer_hierarchy": list(ENFORCER_LEVELS),
        "clusters": [item.to_dict() for item in clusters],
    }


@dataclass(frozen=True, slots=True)
class StructuralFinding:
    """One violation reported by a recurring-mistake structural enforcer."""

    enforcer_id: str
    path: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "enforcer_id": self.enforcer_id,
            "path": self.path,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class EnforcerResult:
    """Outcome of running one structural enforcer on a tree or revision."""

    enforcer_id: str
    target: str
    passed: bool
    findings: tuple[StructuralFinding, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "enforcer_id": self.enforcer_id,
            "target": self.target,
            "passed": self.passed,
            "finding_count": len(self.findings),
            "findings": [item.to_dict() for item in self.findings],
        }


def _collect_nested_schema_ids(document: Any, *, root_id: str | None) -> set[str]:
    found: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            schema_id = node.get("$id")
            if isinstance(schema_id, str) and schema_id and schema_id != root_id:
                found.add(schema_id)
            for value in node.values():
                _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(document)
    return found


def check_schema_public_id_index(
    repo_root: Path, *, revision: str | None = None
) -> EnforcerResult:
    """Enforce that every schemas/v2 file and nested $id is listed in index.json."""

    enforcer_id = "schema-public-id-unregistered"
    reader = _TreeReader(repo_root, revision)
    target = revision or "working-tree"
    findings: list[StructuralFinding] = []

    index_raw = reader.read_text("schemas/v2/index.json")
    if index_raw is None:
        findings.append(
            StructuralFinding(
                enforcer_id, "schemas/v2/index.json", "schemas/v2/index.json is missing"
            )
        )
        return EnforcerResult(enforcer_id, target, False, tuple(findings))

    try:
        index_doc = json.loads(index_raw)
    except json.JSONDecodeError as exc:
        findings.append(
            StructuralFinding(
                enforcer_id,
                "schemas/v2/index.json",
                f"invalid JSON in index.json: {exc}",
            )
        )
        return EnforcerResult(enforcer_id, target, False, tuple(findings))

    entries = index_doc.get("schemas", [])
    indexed_files: set[str] = set()
    for entry in entries:
        file_name = entry.get("file")
        if not isinstance(file_name, str) or not file_name:
            findings.append(
                StructuralFinding(
                    enforcer_id,
                    "schemas/v2/index.json",
                    "schema index entry is missing a valid 'file' field",
                )
            )
            continue
        indexed_files.add(file_name)
        rel_path = f"schemas/v2/{file_name}"
        raw_schema = reader.read_text(rel_path)
        if raw_schema is None:
            findings.append(
                StructuralFinding(
                    enforcer_id,
                    rel_path,
                    f"indexed schema file does not exist: {rel_path}",
                )
            )
            continue
        try:
            schema_doc = json.loads(raw_schema)
        except json.JSONDecodeError as exc:
            findings.append(
                StructuralFinding(enforcer_id, rel_path, f"invalid JSON: {exc}")
            )
            continue
        root_id = schema_doc.get("$id")
        declared_nested = _collect_nested_schema_ids(schema_doc, root_id=root_id)
        indexed_public = set(entry.get("public_ids", []))
        for missing_id in sorted(declared_nested - indexed_public):
            findings.append(
                StructuralFinding(
                    enforcer_id,
                    rel_path,
                    f"nested schema $id {missing_id!r} is missing from "
                    "schemas/v2/index.json public_ids",
                )
            )

    actual_files = {
        path.split("/")[-1]
        for path in reader.list_files("schemas/v2")
        if path.endswith(".schema.json")
    }
    for unindexed in sorted(actual_files - indexed_files):
        findings.append(
            StructuralFinding(
                enforcer_id,
                f"schemas/v2/{unindexed}",
                f"schema file {unindexed!r} is missing from schemas/v2/index.json",
            )
        )

    return EnforcerResult(enforcer_id, target, not findings, tuple(findings))


def check_agent_skill_template_parity(
    repo_root: Path, *, revision: str | None = None
) -> EnforcerResult:
    """Enforce dynamic byte-parity across all shared skills/agent SKILL.md files."""

    enforcer_id = "agent-skill-template-drift"
    reader = _TreeReader(repo_root, revision)
    target = revision or "working-tree"
    findings: list[StructuralFinding] = []

    cat_prefix = "skills/agent/"
    tpl_prefix = "src/literate_ai/project_template/skills/agent/"
    cat_rel = {
        path[len(cat_prefix) :]
        for path in reader.list_files("skills/agent")
        if path.endswith("SKILL.md")
    }
    tpl_rel = {
        path[len(tpl_prefix) :]
        for path in reader.list_files("src/literate_ai/project_template/skills/agent")
        if path.endswith("SKILL.md")
    }

    for relative in sorted(
        (cat_rel & tpl_rel) - INTENTIONAL_AGENT_SKILL_TEMPLATE_DIVERGENCES
    ):
        cat_bytes = reader.read_bytes(cat_prefix + relative)
        tpl_bytes = reader.read_bytes(tpl_prefix + relative)
        if cat_bytes != tpl_bytes:
            findings.append(
                StructuralFinding(
                    enforcer_id,
                    cat_prefix + relative,
                    f"skills/agent/{relative} diverges from "
                    f"src/literate_ai/project_template/skills/agent/{relative}",
                )
            )

    return EnforcerResult(enforcer_id, target, not findings, tuple(findings))


def check_roadmap_goal_heading_and_anchors(
    repo_root: Path, *, revision: str | None = None
) -> EnforcerResult:
    """Enforce canonical release-goal headings and valid Owning queue item anchors."""

    enforcer_id = "roadmap-goal-heading-and-anchor-drift"
    reader = _TreeReader(repo_root, revision)
    target = revision or "working-tree"
    findings: list[StructuralFinding] = []

    active_work = reader.read_text("docs/roadmap/active-work.md")
    if active_work is None:
        findings.append(
            StructuralFinding(
                enforcer_id,
                "docs/roadmap/active-work.md",
                "docs/roadmap/active-work.md is missing",
            )
        )
        return EnforcerResult(enforcer_id, target, False, tuple(findings))

    goals_raw = reader.read_text("docs/roadmap/release-goals.json")
    goal_ids: set[str] = set()
    if goals_raw is not None:
        try:
            goals_doc = json.loads(goals_raw)
        except json.JSONDecodeError as exc:
            findings.append(
                StructuralFinding(
                    enforcer_id,
                    "docs/roadmap/release-goals.json",
                    f"invalid JSON in release-goals.json: {exc}",
                )
            )
            goals_doc = {}
        for entries in goals_doc.get("releases", {}).values():
            if isinstance(entries, list):
                for item in entries:
                    gid = item if isinstance(item, str) else item.get("id")
                    if isinstance(gid, str):
                        goal_ids.add(gid)

    for match in _ROADMAP_HEADING_RE.finditer(active_work):
        marker, item_id = match.group(1), match.group(2)
        if item_id in goal_ids and marker not in {" ", "x"}:
            findings.append(
                StructuralFinding(
                    enforcer_id,
                    "docs/roadmap/active-work.md",
                    f"release goal {item_id} uses non-canonical heading marker "
                    f"[{marker}]; expected [ ] or [x]",
                )
            )

    anchors = markdown_anchors(active_work)
    for path in reader.list_files("docs/roadmap"):
        if not path.endswith(".md") or path == "docs/roadmap/active-work.md":
            continue
        content = reader.read_text(path)
        if content is None:
            continue
        for match in _OWNING_QUEUE_ANCHOR_RE.finditer(content):
            fragment = match.group(1)
            if fragment not in anchors:
                findings.append(
                    StructuralFinding(
                        enforcer_id,
                        path,
                        f"Owning queue item anchor active-work.md#{fragment} "
                        "does not match any heading or explicit anchor",
                    )
                )

    return EnforcerResult(enforcer_id, target, not findings, tuple(findings))


def check_runtime_source_test_imports(
    repo_root: Path, *, revision: str | None = None
) -> EnforcerResult:
    """Enforce that runtime modules under src/literate_ai never import test packages."""

    enforcer_id = "runtime-source-test-import-leak"
    reader = _TreeReader(repo_root, revision)
    target = revision or "working-tree"
    findings: list[StructuralFinding] = []

    for path in reader.list_files("src/literate_ai"):
        if not path.endswith(".py"):
            continue
        source = reader.read_text(path)
        if source is None:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError as exc:
            findings.append(
                StructuralFinding(enforcer_id, path, f"syntax error: {exc}")
            )
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in FORBIDDEN_RUNTIME_IMPORT_ROOTS:
                        findings.append(
                            StructuralFinding(
                                enforcer_id,
                                f"{path}:{node.lineno}",
                                f"runtime source imports forbidden test package "
                                f"{alias.name!r}",
                            )
                        )
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in FORBIDDEN_RUNTIME_IMPORT_ROOTS:
                    findings.append(
                        StructuralFinding(
                            enforcer_id,
                            f"{path}:{node.lineno}",
                            f"runtime source imports from forbidden test package "
                            f"{node.module!r}",
                        )
                    )

    return EnforcerResult(enforcer_id, target, not findings, tuple(findings))


EnforcerCallable = Callable[..., EnforcerResult]

STRUCTURAL_ENFORCERS: Mapping[str, EnforcerCallable] = {
    "schema-public-id-unregistered": check_schema_public_id_index,
    "agent-skill-template-drift": check_agent_skill_template_parity,
    "roadmap-goal-heading-and-anchor-drift": check_roadmap_goal_heading_and_anchors,
    "runtime-source-test-import-leak": check_runtime_source_test_imports,
}


@dataclass(frozen=True, slots=True)
class RuleToEnforcerEntry:
    """One row of the maintained rule-to-enforcer table."""

    class_id: str
    rule: str
    enforcer_level: str
    enforcer_symbol: str
    historical_fix_commits: tuple[str, ...]
    pre_fix_proof_commits: tuple[str, ...]
    higher_level_infeasible_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "class_id": self.class_id,
            "rule": self.rule,
            "enforcer_level": self.enforcer_level,
            "enforcer_rank": ENFORCER_LEVEL_RANK[self.enforcer_level],
            "enforcer_symbol": self.enforcer_symbol,
            "historical_fix_commits": list(self.historical_fix_commits),
            "pre_fix_proof_commits": list(self.pre_fix_proof_commits),
            "higher_level_infeasible_reason": self.higher_level_infeasible_reason,
        }


DEFAULT_RULE_TO_ENFORCER_TABLE: tuple[RuleToEnforcerEntry, ...] = (
    RuleToEnforcerEntry(
        class_id="schema-public-id-unregistered",
        rule=(
            "Every schemas/v2/*.schema.json file and nested $id declaration must be "
            "registered in schemas/v2/index.json"
        ),
        enforcer_level="types_lint_ci",
        enforcer_symbol=(
            "literate_ai.recurring_mistake_correction:check_schema_public_id_index"
        ),
        historical_fix_commits=(
            "64b2dfa006623e06774a220b785271ccf8690c42",
            "5eee157f0b89dcd254890c4fbcd6d4107f893512",
        ),
        pre_fix_proof_commits=(
            "64b2dfa006623e06774a220b785271ccf8690c42~1",
            "5eee157f0b89dcd254890c4fbcd6d4107f893512~1",
        ),
    ),
    RuleToEnforcerEntry(
        class_id="agent-skill-template-drift",
        rule=(
            "Every shared skills/agent/**/SKILL.md must stay byte-identical to its "
            "src/literate_ai/project_template/skills/agent/ copy outside the explicit "
            "divergence allowlist"
        ),
        enforcer_level="types_lint_ci",
        enforcer_symbol=(
            "literate_ai.recurring_mistake_correction:check_agent_skill_template_parity"
        ),
        historical_fix_commits=(
            "fc98330bdfdb66374556e836a10167defb5401ad",
            "868d2272b21eb9f4ad2a30d1441567e3c7148b87",
        ),
        pre_fix_proof_commits=(
            "fc98330bdfdb66374556e836a10167defb5401ad~1",
            "868d2272b21eb9f4ad2a30d1441567e3c7148b87~1",
        ),
    ),
    RuleToEnforcerEntry(
        class_id="roadmap-goal-heading-and-anchor-drift",
        rule=(
            "Every release-goal heading in docs/roadmap/active-work.md must use [ ] "
            "or [x] and every Owning queue item anchor in docs/roadmap/*.md must "
            "resolve to an active-work.md heading or explicit anchor"
        ),
        enforcer_level="types_lint_ci",
        enforcer_symbol=(
            "literate_ai.recurring_mistake_correction:"
            "check_roadmap_goal_heading_and_anchors"
        ),
        historical_fix_commits=(
            "64f648c494fd48e33163744a31a15806e5f771ef",
            "a003e46c6e4a97d13460c5defa8863a37157e4b1",
        ),
        pre_fix_proof_commits=(
            "64f648c494fd48e33163744a31a15806e5f771ef~1",
            "a003e46c6e4a97d13460c5defa8863a37157e4b1~1",
        ),
    ),
    RuleToEnforcerEntry(
        class_id="runtime-source-test-import-leak",
        rule=(
            "Runtime modules under src/literate_ai/ must never import pytest, "
            "_pytest, or tests.*"
        ),
        enforcer_level="types_lint_ci",
        enforcer_symbol=(
            "literate_ai.recurring_mistake_correction:check_runtime_source_test_imports"
        ),
        historical_fix_commits=("9f2d948e93e95fc34dbdf77e64a0037d4f139432",),
        pre_fix_proof_commits=("9f2d948e93e95fc34dbdf77e64a0037d4f139432~1",),
    ),
)


def validate_rule_to_enforcer_table(
    entries: Sequence[RuleToEnforcerEntry],
) -> tuple[str, ...]:
    """Validate structural hierarchy and completeness of a rule-to-enforcer table."""

    errors: list[str] = []
    seen_ids: set[str] = set()
    for entry in entries:
        if not entry.class_id or entry.class_id in seen_ids:
            errors.append(f"invalid or duplicate class_id: {entry.class_id!r}")
        seen_ids.add(entry.class_id)
        if entry.enforcer_level not in ENFORCER_LEVEL_RANK:
            errors.append(
                f"{entry.class_id}: unknown enforcer_level {entry.enforcer_level!r}; "
                f"expected one of {ENFORCER_LEVELS}"
            )
        if entry.enforcer_level == "prose_last" and not (
            entry.higher_level_infeasible_reason
            and entry.higher_level_infeasible_reason.strip()
        ):
            errors.append(
                f"{entry.class_id}: prose_last requires a non-empty "
                "higher_level_infeasible_reason"
            )
        if not entry.historical_fix_commits or not entry.pre_fix_proof_commits:
            errors.append(
                f"{entry.class_id}: must record at least one historical fix commit "
                "and pre-fix proof commit"
            )
        if not entry.enforcer_symbol.strip():
            errors.append(f"{entry.class_id}: enforcer_symbol must not be empty")
    return tuple(errors)


def run_structural_enforcers(
    repo_root: Path,
    *,
    enforcer_ids: Sequence[str] | None = None,
    revision: str | None = None,
) -> dict[str, Any]:
    """Run all (or selected) structural enforcers against a tree or revision."""

    selected = (
        tuple(STRUCTURAL_ENFORCERS.keys())
        if enforcer_ids is None
        else tuple(enforcer_ids)
    )
    unknown = [item for item in selected if item not in STRUCTURAL_ENFORCERS]
    if unknown:
        raise RecurringMistakeError(
            "recurring_mistakes.enforcer_unknown",
            "unknown structural enforcer id(s): " + ", ".join(unknown),
        )
    results = tuple(
        STRUCTURAL_ENFORCERS[enforcer_id](repo_root, revision=revision)
        for enforcer_id in selected
    )
    passed = all(item.passed for item in results)
    return {
        "schema": ENFORCER_REPORT_SCHEMA,
        "target": revision or "working-tree",
        "passed": passed,
        "enforcer_count": len(results),
        "failed_enforcers": [item.enforcer_id for item in results if not item.passed],
        "results": [item.to_dict() for item in results],
    }


def verify_enforcers_against_history(
    repo_root: Path,
    *,
    entries: Sequence[RuleToEnforcerEntry] = DEFAULT_RULE_TO_ENFORCER_TABLE,
    head_revision: str = "HEAD",
) -> dict[str, Any]:
    """Prove every registered enforcer fails on its pre-fix commits and passes now."""

    table_errors = validate_rule_to_enforcer_table(entries)
    if table_errors:
        raise RecurringMistakeError(
            "recurring_mistakes.table_invalid", "; ".join(table_errors)
        )

    resolved_head = _git_resolve_commit(repo_root, head_revision)
    proofs: list[dict[str, Any]] = []
    all_proven = True

    for entry in entries:
        checker = STRUCTURAL_ENFORCERS.get(entry.class_id)
        if checker is None:
            raise RecurringMistakeError(
                "recurring_mistakes.enforcer_missing",
                f"no executable enforcer registered for {entry.class_id!r}",
            )
        pre_fix_checks: list[dict[str, Any]] = []
        pre_fix_all_failed = True
        for pre_fix_rev in entry.pre_fix_proof_commits:
            if not _git_revision_exists(repo_root, pre_fix_rev):
                raise RecurringMistakeError(
                    "recurring_mistakes.historical_commit_missing",
                    f"historical proof revision unavailable: {pre_fix_rev}",
                )
            resolved_pre = _git_resolve_commit(repo_root, pre_fix_rev)
            pre_result = checker(repo_root, revision=resolved_pre)
            caught_defect = not pre_result.passed and len(pre_result.findings) > 0
            if not caught_defect:
                pre_fix_all_failed = False
            pre_fix_checks.append(
                {
                    "spec": pre_fix_rev,
                    "commit": resolved_pre,
                    "failed_as_expected": caught_defect,
                    "finding_count": len(pre_result.findings),
                    "findings": [item.to_dict() for item in pre_result.findings],
                }
            )

        head_result = checker(repo_root, revision=resolved_head)
        working_result = checker(repo_root, revision=None)
        proven = pre_fix_all_failed and head_result.passed and working_result.passed
        if not proven:
            all_proven = False

        proofs.append(
            {
                "class_id": entry.class_id,
                "enforcer_level": entry.enforcer_level,
                "enforcer_symbol": entry.enforcer_symbol,
                "historical_fix_commits": list(entry.historical_fix_commits),
                "pre_fix_checks": pre_fix_checks,
                "head_check": head_result.to_dict(),
                "working_tree_check": working_result.to_dict(),
                "proven": proven,
            }
        )

    payload: dict[str, Any] = {
        "schema": HISTORICAL_PROOF_SCHEMA,
        "head_commit": resolved_head,
        "enforcer_hierarchy": list(ENFORCER_LEVELS),
        "all_proven": all_proven,
        "rule_to_enforcer_table": [entry.to_dict() for entry in entries],
        "proofs": proofs,
    }
    payload["proof_identity"] = _canonical_digest(payload)
    return payload


def render_rule_to_enforcer_markdown(
    entries: Sequence[RuleToEnforcerEntry] = DEFAULT_RULE_TO_ENFORCER_TABLE,
) -> str:
    """Render the rule-to-enforcer table as portable Markdown."""

    lines = [
        (
            "| Mistake class | Enforcer level | Executable enforcer | "
            "Historical fix commits | Pre-fix proof commits |"
        ),
        "| --- | --- | --- | --- | --- |",
    ]
    for entry in entries:
        fixes = ", ".join(f"`{commit[:9]}`" for commit in entry.historical_fix_commits)
        proofs = ", ".join(
            f"`{rev.split('~')[0][:9]}~{rev.split('~')[1]}`"
            if "~" in rev
            else f"`{rev[:9]}`"
            for rev in entry.pre_fix_proof_commits
        )
        lines.append(
            f"| `{entry.class_id}` | `{entry.enforcer_level}` | "
            f"`{entry.enforcer_symbol}` | {fixes} | {proofs} |"
        )
    return "\n".join(lines) + "\n"


__all__ = [
    "DEFAULT_CLUSTER_RULES",
    "DEFAULT_RULE_TO_ENFORCER_TABLE",
    "ENFORCER_LEVELS",
    "ENFORCER_LEVEL_RANK",
    "ENFORCER_REPORT_SCHEMA",
    "FORBIDDEN_RUNTIME_IMPORT_ROOTS",
    "HISTORICAL_PROOF_SCHEMA",
    "INTENTIONAL_AGENT_SKILL_TEMPLATE_DIVERGENCES",
    "MISTAKE_CLUSTERS_SCHEMA",
    "EnforcerResult",
    "MinedCommit",
    "MinedMistakeCluster",
    "MistakeClusterRule",
    "RecurringMistakeError",
    "RuleToEnforcerEntry",
    "STRUCTURAL_ENFORCERS",
    "StructuralFinding",
    "check_agent_skill_template_parity",
    "check_roadmap_goal_heading_and_anchors",
    "check_runtime_source_test_imports",
    "check_schema_public_id_index",
    "mine_recurring_mistake_clusters",
    "render_rule_to_enforcer_markdown",
    "run_structural_enforcers",
    "validate_rule_to_enforcer_table",
    "verify_enforcers_against_history",
]
