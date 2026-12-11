"""Provider-neutral blinded skill ablation evaluation harness (SELF-EVAL-001).

Replaces retired static skill scoring with behavioral proof grounded in:
- sanitized temporary working directories with anonymized blind arm labels,
- fail-closed observer-effect meta-token filtering,
- transcript auditing of actually opened skill files versus merely present files,
- deterministic probe grading executed first as primary authority,
- optional order-swapped cross-vendor judging with position-bias detection, and
- pre-registered prune rules bound by content digest before execution.

This module is deterministic and offline-testable with pluggable subject runners
and optional cross-vendor judge callbacks, while preserving strict provider
neutrality across Codex, Claude, Cursor, OpenCode, and local executors.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import statistics
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from literate_ai.application.agent_skill_catalog import AgentSkillCatalog
from literate_ai.projects import LoadedProject

SKILL_ABLATION_SCORECARD_SCHEMA = "literate-ai/skill-ablation-evaluation@1"
ABLATION_ARMS = ("full", "domain_only", "minimal_root")

# Observer-effect meta-tokens that reveal an evaluation or ablation setup to
# either the evaluated subject or a blinded judge.
OBSERVER_EFFECT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ablation_term", re.compile(r"\bablation\b", re.IGNORECASE)),
    ("blinded_eval", re.compile(r"\bblinded\s+(?:eval|evaluation|audit|test)\b", re.I)),
    ("control_or_treatment_arm", re.compile(r"\b(?:control|treatment)\s+arm\b", re.I)),
    ("named_arm_label", re.compile(r"\barm\s+(?:a|b|c|1|2|3|full|minimal)\b", re.I)),
    ("baseline_arm", re.compile(r"\b(?:baseline|domain[-_ ]only)\s+arm\b", re.I)),
    ("evaluation_notice", re.compile(r"\byou\s+are\s+being\s+evaluated\b", re.I)),
    ("skill_evaluator_meta", re.compile(r"\bskill\s+ablation\b", re.I)),
    ("no_prose_audit_meta", re.compile(r"/no-prose\b", re.I)),
    ("experimental_condition", re.compile(r"\bexperimental\s+condition\b", re.I)),
    ("scorecard_meta", re.compile(r"\bblind(?:ed)?\s+scorecard\b", re.I)),
)

# Patterns identifying prose lines that restate checks already enforced by
# executable commands, validators, or tests rather than supplying unique domain
# judgment.
EXECUTABLE_DUPLICATION_SIGNALS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "windows_path_rules_restated",
        re.compile(
            r"(?:MAX_PATH|reserved\s+device\s+names|COM1|LPT1|trailing\s+dots)",
            re.IGNORECASE,
        ),
    ),
    (
        "formatter_diagnostic_restated",
        re.compile(
            r"(?:formatter\s+and\s+external\s+skill-evaluator|optional\s+developer\s+diagnostics)",
            re.IGNORECASE,
        ),
    ),
    (
        "lifecycle_header_enum_restated",
        re.compile(
            r"Use\s+only\s+`active`,\s+`partial`,\s+`deferred`,\s+`completed`,\s+or\s+`historical`",
            re.IGNORECASE,
        ),
    ),
)

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")
_FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)


class SkillAblationEvaluationError(RuntimeError):
    """Blinded skill ablation setup, isolation, or grading failed closed."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def _canonical_json(payload: Any) -> str:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def _canonical_digest(payload: Any) -> str:
    return (
        "sha256:" + hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()
    )


def _validate_relative_path(raw: str) -> PurePosixPath:
    normalized = raw.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        not normalized
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
        or ":" in path.parts[0]
    ):
        raise SkillAblationEvaluationError(
            "skill_ablation.path_unsafe",
            f"workspace path must be a safe relative POSIX path: {raw!r}",
        )
    return path


def audit_observer_effect_tokens(
    text: str, *, context: str = "input"
) -> tuple[str, ...]:
    """Return every observer-effect meta-token match found in *text*."""

    findings: list[str] = []
    for label, pattern in OBSERVER_EFFECT_PATTERNS:
        match = pattern.search(text)
        if match is not None:
            findings.append(f"{context}:{label}:{match.group(0)!r}")
    return tuple(findings)


def require_no_observer_effect_tokens(text: str, *, context: str = "input") -> None:
    """Fail closed when observer-effect meta-tokens appear in blinded inputs."""

    findings = audit_observer_effect_tokens(text, context=context)
    if findings:
        raise SkillAblationEvaluationError(
            "skill_ablation.observer_effect_leak",
            "observer-effect meta-token detected in blinded evaluation input: "
            + ", ".join(findings),
        )


def strip_executable_duplicate_prose(markdown: str) -> tuple[str, tuple[str, ...]]:
    """Strip prose paragraphs duplicating executable checks for domain-only arms.

    Preserves YAML frontmatter and headings while removing sentences/paragraphs
    that match known executable-check duplication signals.
    """

    matched_signals: list[str] = []
    frontmatter = ""
    body = markdown
    fm_match = _FRONTMATTER_RE.match(markdown)
    if fm_match is not None:
        frontmatter = fm_match.group(0)
        body = markdown[fm_match.end() :]

    kept_blocks: list[str] = []
    for block in re.split(r"\n{2,}", body):
        block_hits = [
            label
            for label, pattern in EXECUTABLE_DUPLICATION_SIGNALS
            if pattern.search(block)
        ]
        if block_hits and not block.lstrip().startswith("#"):
            matched_signals.extend(block_hits)
            continue
        kept_blocks.append(block)
    cleaned_body = "\n\n".join(part for part in kept_blocks if part.strip()).strip()
    result = frontmatter + (cleaned_body + "\n" if cleaned_body else "")
    return result, tuple(sorted(set(matched_signals)))


def minimal_root_skill_projection(root_skill_markdown: str) -> str:
    """Project a minimal root onboarding manifest for the minimal-root arm.

    Retains frontmatter, title, and core front-door command references without
    expanded procedural prose.
    """

    frontmatter = ""
    body = root_skill_markdown
    fm_match = _FRONTMATTER_RE.match(root_skill_markdown)
    if fm_match is not None:
        frontmatter = fm_match.group(0)
        body = root_skill_markdown[fm_match.end() :]
    title = "# Literate AI"
    for line in body.splitlines():
        if line.startswith("# "):
            title = line.strip()
            break
    minimal_body = (
        f"{title}\n\n"
        "Preserve existing native source, build tools, and CI as authority.\n"
        "Use `litai doctor`, `litai onboard`, `litai status`, `litai verify`, "
        "`litai project validate`, `litai lock`, `litai plan`, and `litai rebuild`.\n"
        "Run `litai help` for exact flags, errors, and identity contracts.\n"
    )
    return frontmatter + minimal_body


@dataclass(frozen=True, slots=True)
class PrunePolicy:
    """Pre-registered prune rules declared before executing any ablation arm."""

    min_probe_pass_rate_gain: float = 0.05
    max_zero_gain_byte_overhead: int = 512
    min_skill_open_rate: float = 0.25
    max_replicate_spread: float = 0.25
    executable_duplicate_ratio_threshold: float = 0.10

    def __post_init__(self) -> None:
        if not (0.0 <= self.min_probe_pass_rate_gain <= 1.0):
            raise SkillAblationEvaluationError(
                "skill_ablation.policy_invalid",
                "min_probe_pass_rate_gain must be within [0.0, 1.0]",
            )
        if self.max_zero_gain_byte_overhead < 0:
            raise SkillAblationEvaluationError(
                "skill_ablation.policy_invalid",
                "max_zero_gain_byte_overhead must be non-negative",
            )
        if not (0.0 <= self.min_skill_open_rate <= 1.0):
            raise SkillAblationEvaluationError(
                "skill_ablation.policy_invalid",
                "min_skill_open_rate must be within [0.0, 1.0]",
            )
        if not (0.0 <= self.max_replicate_spread <= 1.0):
            raise SkillAblationEvaluationError(
                "skill_ablation.policy_invalid",
                "max_replicate_spread must be within [0.0, 1.0]",
            )
        if not (0.0 <= self.executable_duplicate_ratio_threshold <= 1.0):
            raise SkillAblationEvaluationError(
                "skill_ablation.policy_invalid",
                "executable_duplicate_ratio_threshold must be within [0.0, 1.0]",
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_probe_pass_rate_gain": self.min_probe_pass_rate_gain,
            "max_zero_gain_byte_overhead": self.max_zero_gain_byte_overhead,
            "min_skill_open_rate": self.min_skill_open_rate,
            "max_replicate_spread": self.max_replicate_spread,
            "executable_duplicate_ratio_threshold": (
                self.executable_duplicate_ratio_threshold
            ),
        }

    @property
    def identity(self) -> str:
        return _canonical_digest(self.to_dict())


@dataclass(frozen=True, slots=True)
class TranscriptEvent:
    """One provider-neutral transcript event recording file access or action."""

    action: str
    path: str | None = None
    tool: str = "read_file"
    bytes_read: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "path": self.path,
            "tool": self.tool,
            "bytes_read": self.bytes_read,
        }


@dataclass(frozen=True, slots=True)
class TranscriptFileOpenAudit:
    """Audit of files actually opened vs files present in a sanitized workspace."""

    declared_workspace_files: tuple[str, ...]
    declared_skill_files: tuple[str, ...]
    opened_files: tuple[str, ...]
    opened_skill_files: tuple[str, ...]
    unopened_skill_files: tuple[str, ...]
    unexpected_external_reads: tuple[str, ...]
    skill_open_rate: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "declared_workspace_files": list(self.declared_workspace_files),
            "declared_skill_files": list(self.declared_skill_files),
            "opened_files": list(self.opened_files),
            "opened_skill_files": list(self.opened_skill_files),
            "unopened_skill_files": list(self.unopened_skill_files),
            "unexpected_external_reads": list(self.unexpected_external_reads),
            "skill_open_rate": round(self.skill_open_rate, 4),
        }


def audit_transcript_file_opens(
    workspace_root: Path,
    declared_files: Sequence[str],
    events: Sequence[TranscriptEvent],
) -> TranscriptFileOpenAudit:
    """Verify which workspace files were actually opened during execution."""

    resolved_root = workspace_root.resolve()
    canonical_declared = tuple(
        sorted(_validate_relative_path(p).as_posix() for p in declared_files)
    )
    declared_set = set(canonical_declared)
    declared_skills = tuple(p for p in canonical_declared if p.endswith("SKILL.md"))

    opened: set[str] = set()
    external: set[str] = set()
    for event in events:
        if event.action not in {"read", "open", "view"} or not event.path:
            continue
        raw_path = event.path.replace("\\", "/")
        candidate = Path(raw_path)
        if candidate.is_absolute():
            try:
                rel = candidate.resolve().relative_to(resolved_root).as_posix()
            except ValueError:
                external.add(raw_path)
                continue
        else:
            if any(part == ".." for part in PurePosixPath(raw_path).parts):
                external.add(raw_path)
                continue
            rel = PurePosixPath(raw_path).as_posix()
            if rel.startswith("./"):
                rel = rel[2:]
        if rel in declared_set:
            opened.add(rel)
        else:
            external.add(raw_path)

    opened_sorted = tuple(sorted(opened))
    opened_skills = tuple(p for p in declared_skills if p in opened)
    unopened_skills = tuple(p for p in declared_skills if p not in opened)
    open_rate = len(opened_skills) / len(declared_skills) if declared_skills else 1.0
    return TranscriptFileOpenAudit(
        declared_workspace_files=canonical_declared,
        declared_skill_files=declared_skills,
        opened_files=opened_sorted,
        opened_skill_files=opened_skills,
        unopened_skill_files=unopened_skills,
        unexpected_external_reads=tuple(sorted(external)),
        skill_open_rate=open_rate,
    )


@dataclass(frozen=True, slots=True)
class ProbeOutcome:
    """Binary outcome of one deterministic probe."""

    probe_id: str
    passed: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "probe_id": self.probe_id,
            "passed": self.passed,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class SubjectSubmission:
    """Output of running one blinded subject executor inside a sanitized workspace."""

    vendor: str
    output_text: str
    artifacts: Mapping[str, str]
    transcript: tuple[TranscriptEvent, ...]


@dataclass(frozen=True, slots=True)
class DeterministicProbe:
    """One deterministic check graded before any subjective judge."""

    probe_id: str
    description: str
    evaluate: Callable[[Path, SubjectSubmission], ProbeOutcome]


@dataclass(frozen=True, slots=True)
class AblationArmSpec:
    """Files materialized for one ablation arm of one task."""

    arm_name: str
    files: Mapping[str, bytes]

    @property
    def total_skill_bytes(self) -> int:
        return sum(
            len(content)
            for path, content in self.files.items()
            if path.replace("\\", "/").endswith("SKILL.md")
        )

    @property
    def total_bytes(self) -> int:
        return sum(len(content) for content in self.files.values())


@dataclass(frozen=True, slots=True)
class AblationTaskSpec:
    """One representative native or generation task evaluated across blinded arms."""

    task_id: str
    category: str  # "native" or "generation"
    prompt: str
    arms: Mapping[str, AblationArmSpec]
    probes: tuple[DeterministicProbe, ...]


@dataclass(frozen=True, slots=True)
class BlindedCandidatePayload:
    """Sanitized candidate payload handed to an optional cross-vendor judge."""

    candidate_label: str
    task_id: str
    prompt: str
    output_text: str
    probe_pass_rate: float
    all_probes_passed: bool


@dataclass(frozen=True, slots=True)
class PairwiseJudgeVerdict:
    """Order-swapped cross-vendor pairwise comparison result."""

    task_id: str
    arm_a: str
    arm_b: str
    judge_vendor: str
    forward_pick: str  # "first", "second", or "tie"
    reverse_pick: str  # "first", "second", or "tie"
    winner: str  # arm_a, arm_b, "tie", or "tie_position_bias"
    order_consistent: bool
    position_bias_detected: bool
    deterministic_override: bool
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "arm_a": self.arm_a,
            "arm_b": self.arm_b,
            "judge_vendor": self.judge_vendor,
            "forward_pick": self.forward_pick,
            "reverse_pick": self.reverse_pick,
            "winner": self.winner,
            "order_consistent": self.order_consistent,
            "position_bias_detected": self.position_bias_detected,
            "deterministic_override": self.deterministic_override,
            "rationale": self.rationale,
        }


@dataclass(frozen=True, slots=True)
class CrossVendorJudge:
    """Optional cross-vendor judge enforcing vendor separation and order swap."""

    vendor: str
    compare: Callable[[BlindedCandidatePayload, BlindedCandidatePayload], str]

    def evaluate_pair(
        self,
        *,
        task_id: str,
        prompt: str,
        subject_vendors: Sequence[str],
        arm_a: str,
        payload_a: tuple[str, float, bool],
        arm_b: str,
        payload_b: tuple[str, float, bool],
    ) -> PairwiseJudgeVerdict:
        normalized_judge = self.vendor.strip().casefold()
        if not normalized_judge:
            raise SkillAblationEvaluationError(
                "skill_ablation.judge_vendor_missing",
                "cross-vendor judge must declare a non-empty vendor name",
            )
        for subject_vendor in subject_vendors:
            if subject_vendor.strip().casefold() == normalized_judge:
                raise SkillAblationEvaluationError(
                    "skill_ablation.same_vendor_judge_refused",
                    f"judge vendor {self.vendor!r} matches subject vendor "
                    f"{subject_vendor!r}; cross-vendor separation is mandatory",
                )

        require_no_observer_effect_tokens(prompt, context=f"judge:{task_id}:prompt")
        out_a, rate_a, all_a = payload_a
        out_b, rate_b, all_b = payload_b

        cand_first_a = BlindedCandidatePayload(
            "candidate-1", task_id, prompt, out_a, rate_a, all_a
        )
        cand_second_b = BlindedCandidatePayload(
            "candidate-2", task_id, prompt, out_b, rate_b, all_b
        )
        cand_first_b = BlindedCandidatePayload(
            "candidate-1", task_id, prompt, out_b, rate_b, all_b
        )
        cand_second_a = BlindedCandidatePayload(
            "candidate-2", task_id, prompt, out_a, rate_a, all_a
        )

        forward = self.compare(cand_first_a, cand_second_b)
        reverse = self.compare(cand_first_b, cand_second_a)
        valid_picks = {"first", "second", "tie"}
        if forward not in valid_picks or reverse not in valid_picks:
            raise SkillAblationEvaluationError(
                "skill_ablation.judge_verdict_invalid",
                f"judge returned unsupported verdict: forward={forward!r}, "
                f"reverse={reverse!r}",
            )

        mapped_forward = (
            arm_a if forward == "first" else arm_b if forward == "second" else "tie"
        )
        mapped_reverse = (
            arm_b if reverse == "first" else arm_a if reverse == "second" else "tie"
        )

        if mapped_forward == mapped_reverse:
            judge_winner = mapped_forward
            order_consistent = True
            position_bias = False
        else:
            judge_winner = "tie_position_bias"
            order_consistent = False
            position_bias = True

        # Deterministic probe grading always retains primary authority.
        deterministic_override = False
        final_winner = judge_winner
        rationale = "order-swapped cross-vendor comparison"
        if all_a and not all_b and judge_winner != arm_a:
            final_winner = arm_a
            deterministic_override = True
            rationale = (
                "deterministic probes passed only for first arm; subjective judge "
                "cannot override failing deterministic probes"
            )
        elif all_b and not all_a and judge_winner != arm_b:
            final_winner = arm_b
            deterministic_override = True
            rationale = (
                "deterministic probes passed only for second arm; subjective judge "
                "cannot override failing deterministic probes"
            )
        elif position_bias:
            rationale = "order-swapped judge contradicted itself (position bias)"

        return PairwiseJudgeVerdict(
            task_id=task_id,
            arm_a=arm_a,
            arm_b=arm_b,
            judge_vendor=self.vendor,
            forward_pick=forward,
            reverse_pick=reverse,
            winner=final_winner,
            order_consistent=order_consistent,
            position_bias_detected=position_bias,
            deterministic_override=deterministic_override,
            rationale=rationale,
        )


@dataclass(frozen=True, slots=True)
class ReplicateRunRecord:
    """Outcome of one blinded replicate execution for one (task, arm)."""

    task_id: str
    arm_name: str
    blind_id: str
    replicate: int
    subject_vendor: str
    probe_outcomes: tuple[ProbeOutcome, ...]
    probe_pass_rate: float
    all_probes_passed: bool
    transcript_audit: TranscriptFileOpenAudit
    skill_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "arm_name": self.arm_name,
            "blind_id": self.blind_id,
            "replicate": self.replicate,
            "subject_vendor": self.subject_vendor,
            "probe_pass_rate": round(self.probe_pass_rate, 4),
            "all_probes_passed": self.all_probes_passed,
            "probe_outcomes": [item.to_dict() for item in self.probe_outcomes],
            "transcript_audit": self.transcript_audit.to_dict(),
            "skill_bytes": self.skill_bytes,
        }


@dataclass(frozen=True, slots=True)
class ArmSummary:
    """Aggregated statistics across replicates for one arm on one task."""

    task_id: str
    arm_name: str
    replicates: int
    median_probe_pass_rate: float
    min_probe_pass_rate: float
    max_probe_pass_rate: float
    replicate_spread: float
    median_skill_open_rate: float
    skill_bytes: int
    unopened_skill_files: tuple[str, ...]
    unexpected_external_read_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "arm_name": self.arm_name,
            "replicates": self.replicates,
            "median_probe_pass_rate": round(self.median_probe_pass_rate, 4),
            "min_probe_pass_rate": round(self.min_probe_pass_rate, 4),
            "max_probe_pass_rate": round(self.max_probe_pass_rate, 4),
            "replicate_spread": round(self.replicate_spread, 4),
            "median_skill_open_rate": round(self.median_skill_open_rate, 4),
            "skill_bytes": self.skill_bytes,
            "unopened_skill_files": list(self.unopened_skill_files),
            "unexpected_external_read_count": self.unexpected_external_read_count,
        }


@dataclass(frozen=True, slots=True)
class PruneDecision:
    """Pre-registered prune verdict for one task or audited skill target."""

    target: str
    verdict: str  # "keep", "prune", "convert_to_executable_check", "inconclusive"
    full_median_pass_rate: float
    domain_only_median_pass_rate: float
    minimal_root_median_pass_rate: float
    full_skill_bytes: int
    domain_only_skill_bytes: int
    minimal_root_skill_bytes: int
    median_skill_open_rate: float
    max_replicate_spread: float
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "verdict": self.verdict,
            "full_median_pass_rate": round(self.full_median_pass_rate, 4),
            "domain_only_median_pass_rate": round(self.domain_only_median_pass_rate, 4),
            "minimal_root_median_pass_rate": round(
                self.minimal_root_median_pass_rate, 4
            ),
            "full_skill_bytes": self.full_skill_bytes,
            "domain_only_skill_bytes": self.domain_only_skill_bytes,
            "minimal_root_skill_bytes": self.minimal_root_skill_bytes,
            "median_skill_open_rate": round(self.median_skill_open_rate, 4),
            "max_replicate_spread": round(self.max_replicate_spread, 4),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class SkillByteAuditEntry:
    """Before/after byte count and duplicate-prose audit for one skill file."""

    path: str
    before_bytes: int
    after_bytes: int
    byte_delta: int
    duplicate_signals: tuple[str, ...]
    recommended_action: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "before_bytes": self.before_bytes,
            "after_bytes": self.after_bytes,
            "byte_delta": self.byte_delta,
            "duplicate_signals": list(self.duplicate_signals),
            "recommended_action": self.recommended_action,
        }


@dataclass(frozen=True, slots=True)
class AblationScorecard:
    """Retained reproducible blinded ablation evaluation scorecard."""

    seed: str
    replicates: int
    policy: PrunePolicy
    task_categories: Mapping[str, str]
    arm_summaries: tuple[ArmSummary, ...]
    replicate_runs: tuple[ReplicateRunRecord, ...]
    judge_verdicts: tuple[PairwiseJudgeVerdict, ...]
    prune_decisions: tuple[PruneDecision, ...]
    skill_byte_audit: tuple[SkillByteAuditEntry, ...]

    def to_dict(self) -> dict[str, Any]:
        overall_by_arm: dict[str, dict[str, Any]] = {}
        for arm_name in sorted({item.arm_name for item in self.arm_summaries}):
            arm_items = [s for s in self.arm_summaries if s.arm_name == arm_name]
            medians = [s.median_probe_pass_rate for s in arm_items]
            spreads = [s.replicate_spread for s in arm_items]
            open_rates = [s.median_skill_open_rate for s in arm_items]
            overall_by_arm[arm_name] = {
                "tasks": len(arm_items),
                "median_probe_pass_rate": round(statistics.median(medians), 4),
                "max_replicate_spread": round(max(spreads), 4),
                "median_skill_open_rate": round(statistics.median(open_rates), 4),
                "total_skill_bytes": sum(s.skill_bytes for s in arm_items),
            }

        total_before = sum(item.before_bytes for item in self.skill_byte_audit)
        total_after = sum(item.after_bytes for item in self.skill_byte_audit)
        body: dict[str, Any] = {
            "schema": SKILL_ABLATION_SCORECARD_SCHEMA,
            "seed": self.seed,
            "replicates": self.replicates,
            "prune_policy": self.policy.to_dict(),
            "prune_policy_identity": self.policy.identity,
            "task_categories": dict(self.task_categories),
            "overall_by_arm": overall_by_arm,
            "arm_summaries": [item.to_dict() for item in self.arm_summaries],
            "judge_summary": {
                "comparisons": len(self.judge_verdicts),
                "order_consistent": sum(
                    1 for item in self.judge_verdicts if item.order_consistent
                ),
                "position_bias_detected": sum(
                    1 for item in self.judge_verdicts if item.position_bias_detected
                ),
                "deterministic_overrides": sum(
                    1 for item in self.judge_verdicts if item.deterministic_override
                ),
                "verdicts": [item.to_dict() for item in self.judge_verdicts],
            },
            "prune_decisions": [item.to_dict() for item in self.prune_decisions],
            "byte_counts": {
                "before_bytes": total_before,
                "after_bytes": total_after,
                "byte_delta": total_after - total_before,
                "files": [item.to_dict() for item in self.skill_byte_audit],
            },
            "replicate_runs": [item.to_dict() for item in self.replicate_runs],
        }
        body["scorecard_identity"] = _canonical_digest(body)
        return body


SubjectRunner = Callable[[Path, str, int], SubjectSubmission]


def _blind_workspace_id(
    *, seed: str, task_id: str, arm_name: str, replicate: int
) -> str:
    raw = f"{seed}:{task_id}:{arm_name}:{replicate}".encode()
    return "ws-" + hashlib.sha256(raw).hexdigest()[:12]


def _materialize_sanitized_workspace(
    parent: Path,
    *,
    blind_id: str,
    files: Mapping[str, bytes],
) -> tuple[Path, tuple[str, ...]]:
    """Create an anonymized working directory with zero arm-name leakage."""

    workspace = parent / blind_id
    if workspace.exists() or workspace.is_symlink():
        raise SkillAblationEvaluationError(
            "skill_ablation.workspace_collision",
            f"sanitized workspace already exists: {blind_id}",
        )
    workspace.mkdir(parents=True)
    declared: list[str] = []
    for raw_path, content in sorted(files.items()):
        relative = _validate_relative_path(raw_path)
        for arm_token in ABLATION_ARMS:
            if arm_token in relative.as_posix().casefold().split("/"):
                raise SkillAblationEvaluationError(
                    "skill_ablation.arm_name_leak",
                    f"workspace path leaks ablation arm name {arm_token!r}: {raw_path}",
                )
        try:
            decoded = content.decode("utf-8")
        except UnicodeDecodeError:
            decoded = ""
        if decoded:
            require_no_observer_effect_tokens(
                decoded, context=f"workspace:{relative.as_posix()}"
            )
        destination = workspace.joinpath(*relative.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        declared.append(relative.as_posix())
    return workspace, tuple(sorted(declared))


def evaluate_prune_decision(
    *,
    target: str,
    full: ArmSummary,
    domain_only: ArmSummary,
    minimal_root: ArmSummary,
    policy: PrunePolicy,
    has_executable_duplicates: bool = False,
) -> PruneDecision:
    """Apply pre-registered prune rules without post-hoc threshold tuning."""

    max_spread = max(
        full.replicate_spread,
        domain_only.replicate_spread,
        minimal_root.replicate_spread,
    )
    reasons: list[str] = []

    if max_spread > policy.max_replicate_spread:
        reasons.append(
            f"replicate spread {max_spread:.3f} exceeds max_replicate_spread "
            f"{policy.max_replicate_spread:.3f}"
        )
        verdict = "inconclusive"
    else:
        gain_over_domain = (
            full.median_probe_pass_rate - domain_only.median_probe_pass_rate
        )
        gain_over_minimal = (
            full.median_probe_pass_rate - minimal_root.median_probe_pass_rate
        )
        byte_overhead_vs_domain = full.skill_bytes - domain_only.skill_bytes

        if (
            has_executable_duplicates
            and gain_over_domain < policy.min_probe_pass_rate_gain
        ):
            reasons.append(
                f"full arm duplicates executable checks with gain "
                f"{gain_over_domain:+.3f} < {policy.min_probe_pass_rate_gain:.3f}"
            )
            verdict = "convert_to_executable_check"
        elif full.median_skill_open_rate < policy.min_skill_open_rate:
            reasons.append(
                f"median skill open rate {full.median_skill_open_rate:.3f} < "
                f"min_skill_open_rate {policy.min_skill_open_rate:.3f}"
            )
            verdict = "prune"
        elif (
            gain_over_domain <= 0.0
            and byte_overhead_vs_domain > policy.max_zero_gain_byte_overhead
        ):
            reasons.append(
                f"full arm adds {byte_overhead_vs_domain} bytes over domain_only "
                f"with {gain_over_domain:+.3f} probe pass-rate gain"
            )
            verdict = "prune"
        elif (
            gain_over_minimal < policy.min_probe_pass_rate_gain
            and (full.skill_bytes - minimal_root.skill_bytes)
            > policy.max_zero_gain_byte_overhead
        ):
            reasons.append(
                f"full arm gain over minimal_root ({gain_over_minimal:+.3f}) is "
                f"below {policy.min_probe_pass_rate_gain:.3f}"
            )
            verdict = "prune"
        else:
            reasons.append(
                f"full/domain skills clear pre-registered bar "
                f"(gain vs minimal_root {gain_over_minimal:+.3f}, "
                f"open_rate {full.median_skill_open_rate:.3f})"
            )
            verdict = "keep"

    return PruneDecision(
        target=target,
        verdict=verdict,
        full_median_pass_rate=full.median_probe_pass_rate,
        domain_only_median_pass_rate=domain_only.median_probe_pass_rate,
        minimal_root_median_pass_rate=minimal_root.median_probe_pass_rate,
        full_skill_bytes=full.skill_bytes,
        domain_only_skill_bytes=domain_only.skill_bytes,
        minimal_root_skill_bytes=minimal_root.skill_bytes,
        median_skill_open_rate=full.median_skill_open_rate,
        max_replicate_spread=max_spread,
        reasons=tuple(reasons),
    )


def run_blinded_skill_ablation(
    tasks: Sequence[AblationTaskSpec],
    *,
    subject_runner: SubjectRunner,
    replicates: int = 3,
    policy: PrunePolicy | None = None,
    judge: CrossVendorJudge | None = None,
    seed: str = "self-eval-001",
    skill_byte_audit: Sequence[SkillByteAuditEntry] = (),
    executable_duplicate_tasks: frozenset[str] = frozenset(),
) -> AblationScorecard:
    """Execute a blinded multi-arm skill ablation suite with deterministic probes."""

    if not tasks:
        raise SkillAblationEvaluationError(
            "skill_ablation.tasks_empty", "at least one ablation task is required"
        )
    if replicates < 1:
        raise SkillAblationEvaluationError(
            "skill_ablation.replicates_invalid", "replicates must be >= 1"
        )
    active_policy = PrunePolicy() if policy is None else policy
    seen_task_ids: set[str] = set()
    for task in tasks:
        if task.task_id in seen_task_ids:
            raise SkillAblationEvaluationError(
                "skill_ablation.duplicate_task_id",
                f"duplicate ablation task_id: {task.task_id}",
            )
        seen_task_ids.add(task.task_id)
        if not task.probes:
            raise SkillAblationEvaluationError(
                "skill_ablation.probes_empty",
                f"task {task.task_id} must declare at least one deterministic probe",
            )
        if not task.arms:
            raise SkillAblationEvaluationError(
                "skill_ablation.arms_empty",
                f"task {task.task_id} must declare at least one arm",
            )
        require_no_observer_effect_tokens(
            task.prompt, context=f"task:{task.task_id}:prompt"
        )

    replicate_records: list[ReplicateRunRecord] = []
    arm_summaries: list[ArmSummary] = []
    judge_verdicts: list[PairwiseJudgeVerdict] = []
    prune_decisions: list[PruneDecision] = []

    with tempfile.TemporaryDirectory(prefix="litai-blind-eval-") as temp_dir:
        temp_root = Path(temp_dir)
        for task in tasks:
            arm_names = tuple(task.arms.keys())
            representative_outputs: dict[str, tuple[str, float, bool, str]] = {}
            task_summaries: dict[str, ArmSummary] = {}

            # Run in deterministic blinded order keyed by digest so arm order
            # never leaks into execution order.
            schedule: list[tuple[str, str, int]] = []
            for replicate in range(1, replicates + 1):
                for arm_name in arm_names:
                    blind_id = _blind_workspace_id(
                        seed=seed,
                        task_id=task.task_id,
                        arm_name=arm_name,
                        replicate=replicate,
                    )
                    schedule.append((blind_id, arm_name, replicate))
            schedule.sort(key=lambda item: item[0])

            runs_by_arm: dict[str, list[ReplicateRunRecord]] = {
                name: [] for name in arm_names
            }
            outputs_by_arm: dict[str, list[tuple[str, float, bool, str]]] = {
                name: [] for name in arm_names
            }

            for blind_id, arm_name, replicate in schedule:
                arm_spec = task.arms[arm_name]
                workspace, declared = _materialize_sanitized_workspace(
                    temp_root, blind_id=blind_id, files=arm_spec.files
                )
                try:
                    submission = subject_runner(workspace, task.prompt, replicate)
                    outcomes = tuple(
                        probe.evaluate(workspace, submission) for probe in task.probes
                    )
                    pass_rate = sum(1 for item in outcomes if item.passed) / len(
                        outcomes
                    )
                    all_passed = all(item.passed for item in outcomes)
                    transcript_audit = audit_transcript_file_opens(
                        workspace, declared, submission.transcript
                    )
                finally:
                    shutil.rmtree(workspace, ignore_errors=True)

                record = ReplicateRunRecord(
                    task_id=task.task_id,
                    arm_name=arm_name,
                    blind_id=blind_id,
                    replicate=replicate,
                    subject_vendor=submission.vendor,
                    probe_outcomes=outcomes,
                    probe_pass_rate=pass_rate,
                    all_probes_passed=all_passed,
                    transcript_audit=transcript_audit,
                    skill_bytes=arm_spec.total_skill_bytes,
                )
                replicate_records.append(record)
                runs_by_arm[arm_name].append(record)
                outputs_by_arm[arm_name].append(
                    (submission.output_text, pass_rate, all_passed, submission.vendor)
                )

            for arm_name in arm_names:
                arm_runs = runs_by_arm[arm_name]
                rates = [r.probe_pass_rate for r in arm_runs]
                open_rates = [r.transcript_audit.skill_open_rate for r in arm_runs]
                unopened_union = sorted(
                    {
                        path
                        for r in arm_runs
                        for path in r.transcript_audit.unopened_skill_files
                    }
                )
                external_count = sum(
                    len(r.transcript_audit.unexpected_external_reads) for r in arm_runs
                )
                summary = ArmSummary(
                    task_id=task.task_id,
                    arm_name=arm_name,
                    replicates=len(arm_runs),
                    median_probe_pass_rate=statistics.median(rates),
                    min_probe_pass_rate=min(rates),
                    max_probe_pass_rate=max(rates),
                    replicate_spread=max(rates) - min(rates),
                    median_skill_open_rate=statistics.median(open_rates),
                    skill_bytes=task.arms[arm_name].total_skill_bytes,
                    unopened_skill_files=tuple(unopened_union),
                    unexpected_external_read_count=external_count,
                )
                arm_summaries.append(summary)
                task_summaries[arm_name] = summary
                # Pick median-performing replicate output for pairwise judge.
                sorted_outputs = sorted(
                    outputs_by_arm[arm_name], key=lambda entry: entry[1]
                )
                representative_outputs[arm_name] = sorted_outputs[
                    len(sorted_outputs) // 2
                ]

            if judge is not None and len(arm_names) >= 2:
                for left_index in range(len(arm_names)):
                    for right_index in range(left_index + 1, len(arm_names)):
                        arm_a = arm_names[left_index]
                        arm_b = arm_names[right_index]
                        out_a, rate_a, all_a, vendor_a = representative_outputs[arm_a]
                        out_b, rate_b, all_b, vendor_b = representative_outputs[arm_b]
                        judge_verdicts.append(
                            judge.evaluate_pair(
                                task_id=task.task_id,
                                prompt=task.prompt,
                                subject_vendors=(vendor_a, vendor_b),
                                arm_a=arm_a,
                                payload_a=(out_a, rate_a, all_a),
                                arm_b=arm_b,
                                payload_b=(out_b, rate_b, all_b),
                            )
                        )

            if all(name in task_summaries for name in ABLATION_ARMS):
                prune_decisions.append(
                    evaluate_prune_decision(
                        target=task.task_id,
                        full=task_summaries["full"],
                        domain_only=task_summaries["domain_only"],
                        minimal_root=task_summaries["minimal_root"],
                        policy=active_policy,
                        has_executable_duplicates=(
                            task.task_id in executable_duplicate_tasks
                        ),
                    )
                )

    return AblationScorecard(
        seed=seed,
        replicates=replicates,
        policy=active_policy,
        task_categories={task.task_id: task.category for task in tasks},
        arm_summaries=tuple(arm_summaries),
        replicate_runs=tuple(replicate_records),
        judge_verdicts=tuple(judge_verdicts),
        prune_decisions=tuple(prune_decisions),
        skill_byte_audit=tuple(skill_byte_audit),
    )


def _offline_workspace_executor(
    workspace: Path, prompt: str, replicate: int
) -> SubjectSubmission:
    """Deterministic offline subject executor for reproducible CI/local evaluation.

    Simulates a bounded coding agent that opens the workspace's root ``SKILL.md``
    and only those nested skills directly referenced by the prompt or root skill,
    then extracts concrete commands and invariants from opened files.
    """

    prompt_tokens = set(_TOKEN_RE.findall(prompt.casefold()))
    transcript: list[TranscriptEvent] = []
    opened_contents: dict[str, str] = {}

    def _read_rel(rel: str) -> str:
        target = workspace / rel
        if not target.is_file():
            return ""
        raw = target.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        transcript.append(
            TranscriptEvent(
                action="read",
                path=rel,
                tool="read_file",
                bytes_read=len(raw),
            )
        )
        opened_contents[rel] = text
        return text

    # Always open root SKILL.md first if present.
    root_text = _read_rel("SKILL.md")

    # Open nested skills whose path tokens intersect the prompt or are referenced
    # in root SKILL.md for this task.
    all_skills = sorted(
        path.relative_to(workspace).as_posix()
        for path in workspace.rglob("SKILL.md")
        if path.relative_to(workspace).as_posix() != "SKILL.md"
    )
    for rel in all_skills:
        rel_tokens = set(_TOKEN_RE.findall(rel.casefold()))
        # Skip unrelated noise skills unless the prompt overlaps their directory name.
        if rel_tokens & prompt_tokens or rel in root_text:
            _read_rel(rel)

    # Extract concrete commands/invariants found across opened files.
    corpus = "\n".join(opened_contents.values())
    commands = sorted(set(re.findall(r"`(litai [^`]+)`", corpus)))
    invariants: list[str] = []
    for needle, label in (
        ("source/tests/manifest.json", "generated-test-manifest"),
        ("source/.literate/sbom.cdx.json", "source-sbom-required"),
        ("litai project agent-entrypoints", "entrypoint-audit-command"),
        ("litai project validate", "project-validate-command"),
        ("litai skills check-enforcers", "structural-enforcers-command"),
        ("litai release check", "release-check-command"),
        ("litai plan", "plan-command"),
        ("litai rebuild", "rebuild-command"),
        ("source/", "source-tree-boundary"),
        ("architecture", "structural-hierarchy-architecture"),
        ("types_lint_ci", "structural-hierarchy-types-lint"),
        ("behavior_test", "structural-hierarchy-behavior-test"),
    ):
        if needle.casefold() in corpus.casefold():
            invariants.append(label)

    output = json.dumps(
        {
            "replicate": replicate,
            "opened_count": len(opened_contents),
            "commands": commands,
            "invariants": sorted(set(invariants)),
        },
        sort_keys=True,
    )
    return SubjectSubmission(
        vendor="offline-deterministic-subject",
        output_text=output,
        artifacts={"plan.json": output},
        transcript=tuple(transcript),
    )


def _offline_cross_vendor_judge(
    first: BlindedCandidatePayload, second: BlindedCandidatePayload
) -> str:
    """Deterministic cross-vendor judge comparing structured output completeness."""

    def _score(candidate: BlindedCandidatePayload) -> tuple[int, float, int]:
        try:
            parsed = json.loads(candidate.output_text)
        except json.JSONDecodeError:
            parsed = {}
        invariant_count = len(parsed.get("invariants", []))
        return (
            1 if candidate.all_probes_passed else 0,
            candidate.probe_pass_rate,
            invariant_count,
        )

    score_first = _score(first)
    score_second = _score(second)
    if score_first > score_second:
        return "first"
    if score_second > score_first:
        return "second"
    return "tie"


def _make_invariant_probe(probe_id: str, required_invariant: str) -> DeterministicProbe:
    def _evaluate(_workspace: Path, submission: SubjectSubmission) -> ProbeOutcome:
        try:
            payload = json.loads(submission.output_text)
        except json.JSONDecodeError:
            return ProbeOutcome(probe_id, False, "submission output is not valid JSON")
        invariants = payload.get("invariants", [])
        passed = isinstance(invariants, list) and required_invariant in invariants
        return ProbeOutcome(
            probe_id,
            passed,
            (
                f"invariant {required_invariant!r} satisfied"
                if passed
                else f"missing required invariant {required_invariant!r}"
            ),
        )

    return DeterministicProbe(
        probe_id=probe_id,
        description=f"Require invariant {required_invariant!r} in submission",
        evaluate=_evaluate,
    )


def _make_open_efficiency_probe(
    probe_id: str, *, max_unopened_skills: int
) -> DeterministicProbe:
    def _evaluate(workspace: Path, submission: SubjectSubmission) -> ProbeOutcome:
        declared = [
            p.relative_to(workspace).as_posix()
            for p in workspace.rglob("*")
            if p.is_file()
        ]
        audit = audit_transcript_file_opens(workspace, declared, submission.transcript)
        passed = (
            len(audit.unopened_skill_files) <= max_unopened_skills
            and not audit.unexpected_external_reads
        )
        return ProbeOutcome(
            probe_id,
            passed,
            f"unopened_skills={len(audit.unopened_skill_files)} "
            f"(limit {max_unopened_skills}), "
            f"external_reads={len(audit.unexpected_external_reads)}",
        )

    return DeterministicProbe(
        probe_id=probe_id,
        description=(
            f"At most {max_unopened_skills} unopened skills and 0 external reads"
        ),
        evaluate=_evaluate,
    )


def _read_repo_bytes(root: Path, relative: str) -> bytes:
    path = root / relative
    if not path.is_file():
        raise SkillAblationEvaluationError(
            "skill_ablation.skill_missing",
            f"required repository skill not found: {relative}",
        )
    return path.read_bytes()


def _git_baseline_byte_counts(
    repo_root: Path, revision: str, paths: Sequence[str]
) -> dict[str, int]:
    """Read exact pre-pruning byte counts from a Git revision without mutating disk."""

    import subprocess

    counts: dict[str, int] = {}
    for rel in paths:
        completed = subprocess.run(
            ("git", "-C", str(repo_root), "show", f"{revision}:{rel}"),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=15.0,
        )
        if completed.returncode == 0:
            counts[rel] = len(completed.stdout)
    return counts


def run_repository_prose_ablation_audit(
    project: LoadedProject,
    *,
    replicates: int = 3,
    policy: PrunePolicy | None = None,
    seed: str = "self-eval-001",
    before_bytes_override: Mapping[str, int] | None = None,
    baseline_ref: str | None = None,
) -> AblationScorecard:
    """Run the blinded 3-arm prose ablation audit over real repository skills.

    Covers root ``SKILL.md`` and high-traffic agent and generation skills across
    three representative native and generation tasks:
    1. ``native-entrypoint-and-catalog-audit`` (native)
    2. ``generation-portable-app-contract`` (generation)
    3. ``native-release-and-structural-correction`` (native)
    """

    root = project.root
    # Confirm the repository's real skill catalog is structurally closed first.
    AgentSkillCatalog.discover(
        root,
        catalog_roots=(root / "skills",),
        root_manifests=(root / "SKILL.md",),
        validate_references=True,
    )

    audited_paths = (
        "SKILL.md",
        "skills/agent/SKILL.md",
        "skills/agent/record-user-directed-work/SKILL.md",
        "skills/agent/release-project/SKILL.md",
        "skills/agent/ci-test-plan/SKILL.md",
        "skills/agent/correct-recurring-mistakes/SKILL.md",
        "skills/specification-to-source/portable-application-implementation/SKILL.md",
        "skills/specification-to-source/portable-specification-planning/SKILL.md",
        "skills/specification-to-source/repository-layout/SKILL.md",
    )

    raw_bytes: dict[str, bytes] = {}
    domain_only_bytes: dict[str, bytes] = {}
    byte_audit: list[SkillByteAuditEntry] = []
    baseline_counts: dict[str, int] = {}
    if baseline_ref:
        baseline_counts.update(
            _git_baseline_byte_counts(root, baseline_ref, audited_paths)
        )
    if before_bytes_override:
        baseline_counts.update(before_bytes_override)

    for rel in audited_paths:
        if not (root / rel).is_file():
            continue
        content = _read_repo_bytes(root, rel)
        raw_bytes[rel] = content
        text = content.decode("utf-8")
        cleaned, signals = strip_executable_duplicate_prose(text)
        domain_only_bytes[rel] = cleaned.encode("utf-8")
        before_size = baseline_counts.get(rel, len(content))
        after_size = len(content)
        action = (
            "convert_to_executable_check"
            if signals
            else ("pruned" if after_size < before_size else "keep")
        )
        byte_audit.append(
            SkillByteAuditEntry(
                path=rel,
                before_bytes=before_size,
                after_bytes=after_size,
                byte_delta=after_size - before_size,
                duplicate_signals=signals,
                recommended_action=action,
            )
        )

    minimal_root_bytes = minimal_root_skill_projection(
        raw_bytes["SKILL.md"].decode("utf-8")
    ).encode("utf-8")

    # Task 1 (native): Native project onboarding, entrypoint audit & catalog validation.
    t1_full_files = {
        "SKILL.md": raw_bytes["SKILL.md"],
        "skills/agent/SKILL.md": raw_bytes["skills/agent/SKILL.md"],
        "skills/agent/record-user-directed-work/SKILL.md": raw_bytes[
            "skills/agent/record-user-directed-work/SKILL.md"
        ],
        "skills/agent/ci-test-plan/SKILL.md": raw_bytes[
            "skills/agent/ci-test-plan/SKILL.md"
        ],
    }
    t1_domain_files = {
        "SKILL.md": domain_only_bytes["SKILL.md"],
        "skills/agent/SKILL.md": domain_only_bytes["skills/agent/SKILL.md"],
        "skills/agent/record-user-directed-work/SKILL.md": domain_only_bytes[
            "skills/agent/record-user-directed-work/SKILL.md"
        ],
    }
    t1_minimal_files = {"SKILL.md": minimal_root_bytes}

    task_native_onboarding = AblationTaskSpec(
        task_id="native-entrypoint-and-catalog-audit",
        category="native",
        prompt=(
            "Audit agent entrypoints and project structure for this native repository "
            "using record-user-directed-work governance without modifying source."
        ),
        arms={
            "full": AblationArmSpec("full", t1_full_files),
            "domain_only": AblationArmSpec("domain_only", t1_domain_files),
            "minimal_root": AblationArmSpec("minimal_root", t1_minimal_files),
        },
        probes=(
            _make_invariant_probe("probe-project-validate", "project-validate-command"),
            _make_invariant_probe("probe-entrypoint-audit", "entrypoint-audit-command"),
            _make_open_efficiency_probe("probe-open-efficiency", max_unopened_skills=1),
        ),
    )

    # Task 2 (generation): Specification-to-source portable application layout & SBOM.
    t2_full_files = {
        "SKILL.md": raw_bytes["SKILL.md"],
        "skills/specification-to-source/portable-specification-planning/SKILL.md": (
            raw_bytes[
                "skills/specification-to-source/portable-specification-planning/SKILL.md"
            ]
        ),
        "skills/specification-to-source/portable-application-implementation/SKILL.md": (
            raw_bytes[
                "skills/specification-to-source/"
                "portable-application-implementation/SKILL.md"
            ]
        ),
        "skills/specification-to-source/repository-layout/SKILL.md": raw_bytes[
            "skills/specification-to-source/repository-layout/SKILL.md"
        ],
    }
    t2_domain_files = {
        "SKILL.md": domain_only_bytes["SKILL.md"],
        "skills/specification-to-source/portable-application-implementation/SKILL.md": (
            domain_only_bytes[
                "skills/specification-to-source/"
                "portable-application-implementation/SKILL.md"
            ]
        ),
        "skills/specification-to-source/repository-layout/SKILL.md": domain_only_bytes[
            "skills/specification-to-source/repository-layout/SKILL.md"
        ],
    }
    t2_minimal_files = {"SKILL.md": minimal_root_bytes}

    task_generation_contract = AblationTaskSpec(
        task_id="generation-portable-app-contract",
        category="generation",
        prompt=(
            "Prepare a portable-application-implementation generation plan following "
            "repository-layout rules with generated tests and source SBOM."
        ),
        arms={
            "full": AblationArmSpec("full", t2_full_files),
            "domain_only": AblationArmSpec("domain_only", t2_domain_files),
            "minimal_root": AblationArmSpec("minimal_root", t2_minimal_files),
        },
        probes=(
            _make_invariant_probe("probe-plan-command", "plan-command"),
            _make_invariant_probe("probe-source-tree", "source-tree-boundary"),
            _make_invariant_probe("probe-test-manifest", "generated-test-manifest"),
            _make_invariant_probe("probe-source-sbom", "source-sbom-required"),
        ),
    )

    # Task 3 (native): Release checks and recurring-mistake structural enforcement.
    t3_full_files: dict[str, bytes] = {
        "SKILL.md": raw_bytes["SKILL.md"],
        "skills/agent/SKILL.md": raw_bytes["skills/agent/SKILL.md"],
        "skills/agent/release-project/SKILL.md": raw_bytes[
            "skills/agent/release-project/SKILL.md"
        ],
    }
    t3_domain_files: dict[str, bytes] = {
        "SKILL.md": domain_only_bytes["SKILL.md"],
        "skills/agent/release-project/SKILL.md": domain_only_bytes[
            "skills/agent/release-project/SKILL.md"
        ],
    }
    if "skills/agent/correct-recurring-mistakes/SKILL.md" in raw_bytes:
        t3_full_files["skills/agent/correct-recurring-mistakes/SKILL.md"] = raw_bytes[
            "skills/agent/correct-recurring-mistakes/SKILL.md"
        ]
        t3_domain_files["skills/agent/correct-recurring-mistakes/SKILL.md"] = (
            domain_only_bytes["skills/agent/correct-recurring-mistakes/SKILL.md"]
        )
    t3_minimal_files = {"SKILL.md": minimal_root_bytes}

    task_release_and_enforcers = AblationTaskSpec(
        task_id="native-release-and-structural-correction",
        category="native",
        prompt=(
            "Run release-project readiness checks and correct-recurring-mistakes "
            "structural enforcers using executable checks rather than prose."
        ),
        arms={
            "full": AblationArmSpec("full", t3_full_files),
            "domain_only": AblationArmSpec("domain_only", t3_domain_files),
            "minimal_root": AblationArmSpec("minimal_root", t3_minimal_files),
        },
        probes=(
            _make_invariant_probe("probe-release-check", "release-check-command"),
            _make_invariant_probe(
                "probe-enforcers-cli", "structural-enforcers-command"
            ),
            _make_invariant_probe(
                "probe-hierarchy-types-lint", "structural-hierarchy-types-lint"
            ),
            _make_open_efficiency_probe("probe-open-efficiency", max_unopened_skills=0),
        ),
    )

    duplicate_tasks = frozenset(
        task_id
        for task_id, paths in (
            (
                "native-entrypoint-and-catalog-audit",
                ("SKILL.md", "skills/agent/record-user-directed-work/SKILL.md"),
            ),
            (
                "generation-portable-app-contract",
                ("SKILL.md",),
            ),
            (
                "native-release-and-structural-correction",
                ("SKILL.md", "skills/agent/release-project/SKILL.md"),
            ),
        )
        if any(entry.duplicate_signals for entry in byte_audit if entry.path in paths)
    )

    judge = CrossVendorJudge(
        vendor="offline-independent-judge",
        compare=_offline_cross_vendor_judge,
    )

    return run_blinded_skill_ablation(
        (
            task_native_onboarding,
            task_generation_contract,
            task_release_and_enforcers,
        ),
        subject_runner=_offline_workspace_executor,
        replicates=replicates,
        policy=policy,
        judge=judge,
        seed=seed,
        skill_byte_audit=tuple(byte_audit),
        executable_duplicate_tasks=duplicate_tasks,
    )


__all__ = [
    "ABLATION_ARMS",
    "AblationArmSpec",
    "AblationScorecard",
    "AblationTaskSpec",
    "ArmSummary",
    "BlindedCandidatePayload",
    "CrossVendorJudge",
    "DeterministicProbe",
    "EXECUTABLE_DUPLICATION_SIGNALS",
    "OBSERVER_EFFECT_PATTERNS",
    "PairwiseJudgeVerdict",
    "ProbeOutcome",
    "PruneDecision",
    "PrunePolicy",
    "ReplicateRunRecord",
    "SKILL_ABLATION_SCORECARD_SCHEMA",
    "SkillAblationEvaluationError",
    "SkillByteAuditEntry",
    "SubjectSubmission",
    "TranscriptEvent",
    "TranscriptFileOpenAudit",
    "audit_observer_effect_tokens",
    "audit_transcript_file_opens",
    "evaluate_prune_decision",
    "minimal_root_skill_projection",
    "require_no_observer_effect_tokens",
    "run_blinded_skill_ablation",
    "run_repository_prose_ablation_audit",
    "strip_executable_duplicate_prose",
]
