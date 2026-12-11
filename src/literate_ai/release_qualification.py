"""Tiered release qualification: cover N platforms x M actions left to right.

A release declares the platforms it must provide and the actions (code
generation, build, test and other lifecycle gates) that must pass on each.
Every platform x action cell is covered by the leftmost tier that can run it:

1. ``local``: the host running the coding CLI covers its own platform;
2. ``worker``: one configured ``workers.json`` worker per remaining platform;
3. ``ci``: an exact-revision CI run covers its declared platforms.

CI is required only when a cell is left that no left tier can cover, or when
the policy marks CI mandatory. A failing action is never retried on another
tier: failure is evidence, and only an unavailable runner falls through.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from literate_ai.contracts import canonical_identity

QUALIFICATION_RECORD_SCHEMA = "literate-ai/release-qualification@1"
TIERS = ("local", "worker", "ci")
_OS_FAMILIES = ("freebsd", "linux", "macos", "windows")
_PLATFORM = re.compile(r"^(freebsd|linux|macos|windows)(?:-([a-z0-9_]{1,32}))?$")
_ACTION = re.compile(r"^[a-z][a-z0-9-]{0,63}$")


class ReleaseQualificationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _fail(path: str, message: str) -> None:
    raise ReleaseQualificationError(
        "release.qualification_invalid", f"{path}: {message}"
    )


def _platforms(value: object, path: str, *, minimum: int) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or len(value) < minimum
        or len(value) > 64
        or any(
            not isinstance(item, str) or not _PLATFORM.fullmatch(item) for item in value
        )
        or len(set(value)) != len(value)
    ):
        _fail(
            path,
            "platforms must be unique os_family or os_family-cpu_architecture "
            "values (freebsd, linux, macos, windows)",
        )
    return tuple(value)


@dataclass(frozen=True, slots=True)
class QualificationAction:
    """One required action; ``argv`` runs on Linux and macOS.

    Windows runners have no POSIX shell, so an action runs there only through
    its own ``windows_argv``; without one, Windows is left to CI.
    """

    name: str
    argv: tuple[str, ...]
    windows_argv: tuple[str, ...] | None = None

    def argv_for(self, os_family: str | None) -> tuple[str, ...] | None:
        if os_family == "windows":
            return self.windows_argv
        return self.argv if os_family in {"freebsd", "linux", "macos"} else None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "argv": list(self.argv),
            **(
                {"windows_argv": list(self.windows_argv)}
                if self.windows_argv is not None
                else {}
            ),
        }


@dataclass(frozen=True, slots=True)
class CICoverageBinding:
    """Opt into the fixed coverage.json contract of one native CI producer.

    The existing repository policy selects the workflow. This binding introduces
    neither another platform matrix nor commands for the consumer to execute.
    """

    artifact_name: str
    producer_job: str

    @classmethod
    def from_dict(cls, value: object) -> CICoverageBinding:
        path = "qualification.ci.coverage"
        if (
            not isinstance(value, dict)
            or set(value) != {"schema", "artifact_name", "producer_job"}
            or value.get("schema") != "literate-ai/github-ci-coverage-binding@1"
        ):
            _fail(path, "requires the versioned artifact_name and producer_job binding")
        artifact = value["artifact_name"]
        if (
            not isinstance(artifact, str)
            or not 1 <= len(artifact) <= 128
            or artifact.count("{attempt}") != 1
            or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._-]*", artifact.replace("{attempt}", "1")
            )
        ):
            _fail(
                f"{path}.artifact_name",
                "requires one literal {attempt} in a portable name",
            )
        job = value["producer_job"]
        if (
            not isinstance(job, str)
            or not 1 <= len(job) <= 256
            or job != job.strip()
            or any(not character.isprintable() for character in job)
        ):
            _fail(f"{path}.producer_job", "requires one exact printable job name")
        return cls(artifact, job)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": "literate-ai/github-ci-coverage-binding@1",
            "artifact_name": self.artifact_name,
            "producer_job": self.producer_job,
        }

    def artifact_for(self, attempt: int) -> str:
        if type(attempt) is not int or not 0 < attempt < 2**63:
            _fail("qualification.ci.coverage.attempt", "requires a positive attempt")
        return self.artifact_name.replace("{attempt}", str(attempt))


@dataclass(frozen=True, slots=True)
class ReleaseQualificationPolicy:
    """The release's required platforms (N) and actions (M), and its CI rule."""

    platforms: tuple[str, ...]
    actions: tuple[QualificationAction, ...]
    ci_mandatory: bool
    ci_platforms: tuple[str, ...]
    ci_coverage: CICoverageBinding | None = None

    @classmethod
    def from_dict(
        cls, value: object, *, gate_argv: Sequence[str]
    ) -> ReleaseQualificationPolicy:
        if not isinstance(value, dict) or not {"platforms"} <= set(value) <= {
            "platforms",
            "actions",
            "ci",
        }:
            _fail("qualification", "requires platforms, optional actions and ci")
        platforms = _platforms(value["platforms"], "qualification.platforms", minimum=1)
        raw_actions = value.get("actions")
        if raw_actions is None:
            # The declared release gate is the single action by default.
            actions = (QualificationAction("release-gate", tuple(gate_argv)),)
        else:
            if not isinstance(raw_actions, list) or not 1 <= len(raw_actions) <= 64:
                _fail("qualification.actions", "must list 1 to 64 actions")
            parsed = []
            for index, item in enumerate(raw_actions):
                path = f"qualification.actions[{index}]"
                if not isinstance(item, dict) or not {"name", "argv"} <= set(item) <= {
                    "name",
                    "argv",
                    "windows_argv",
                }:
                    _fail(path, "requires name and argv, and optional windows_argv")
                if not isinstance(item["name"], str) or not _ACTION.fullmatch(
                    item["name"]
                ):
                    _fail(f"{path}.name", "must be a lowercase action name")
                vectors = {}
                for key in ("argv", "windows_argv"):
                    argv = item.get(key)
                    if argv is None and key == "windows_argv":
                        continue
                    if (
                        not isinstance(argv, list)
                        or not argv
                        or any(not isinstance(part, str) or not part for part in argv)
                    ):
                        _fail(f"{path}.{key}", "must be a non-empty argument vector")
                    vectors[key] = tuple(argv)
                parsed.append(
                    QualificationAction(
                        item["name"], vectors["argv"], vectors.get("windows_argv")
                    )
                )
            if len({item.name for item in parsed}) != len(parsed):
                _fail("qualification.actions", "action names must be unique")
            actions = tuple(parsed)
        ci = value.get("ci", {})
        if not isinstance(ci, dict) or not set(ci) <= {
            "mandatory",
            "platforms",
            "coverage",
        }:
            _fail("qualification.ci", "allows only mandatory, platforms and coverage")
        mandatory = ci.get("mandatory", False)
        if type(mandatory) is not bool:
            _fail("qualification.ci.mandatory", "must be a boolean")
        ci_platforms = _platforms(
            ci.get("platforms", []), "qualification.ci.platforms", minimum=0
        )
        if mandatory and not ci_platforms:
            _fail("qualification.ci.platforms", "mandatory CI must cover a platform")
        coverage = (
            CICoverageBinding.from_dict(ci["coverage"]) if "coverage" in ci else None
        )
        if coverage is not None and not ci_platforms:
            _fail(
                "qualification.ci.platforms", "coverage requires declared CI platforms"
            )
        return cls(platforms, actions, mandatory, ci_platforms, coverage)

    def to_dict(self) -> dict[str, object]:
        return {
            "platforms": list(self.platforms),
            "actions": [item.to_dict() for item in self.actions],
            "ci": {
                "mandatory": self.ci_mandatory,
                "platforms": list(self.ci_platforms),
                **(
                    {"coverage": self.ci_coverage.to_dict()} if self.ci_coverage else {}
                ),
            },
        }

    @property
    def identity(self) -> str:
        return canonical_identity(
            {"schema": "literate-ai/release-qualification-policy@1", **self.to_dict()}
        ).uri


def satisfies(
    platform: str, os_family: str | None, cpu_architecture: str | None
) -> bool:
    """Whether a runner with these proven facts provides one required platform.

    A platform naming an architecture is satisfied only by a runner whose
    architecture is known; an unknown architecture never proves one.
    """

    match = _PLATFORM.fullmatch(platform)
    if match is None or os_family not in _OS_FAMILIES:
        return False
    required_os, required_architecture = match.groups()
    return required_os == os_family and (
        required_architecture is None or required_architecture == cpu_architecture
    )


@dataclass(frozen=True, slots=True)
class QualificationRunner:
    """A worker that may cover a platform, in deterministic preference order."""

    worker_id: str
    os_family: str | None
    cpu_architecture: str | None


@dataclass(frozen=True, slots=True)
class QualificationPlan:
    local: tuple[str, ...]
    workers: Mapping[str, tuple[str, ...]]
    ci: tuple[str, ...]
    ci_required: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "local": list(self.local),
            "workers": {
                key: list(value) for key, value in sorted(self.workers.items())
            },
            "ci": list(self.ci),
            "ci_required": self.ci_required,
        }


def plan_qualification(
    policy: ReleaseQualificationPolicy,
    *,
    host: tuple[str | None, str | None] | None,
    workers: Sequence[QualificationRunner],
    unavailable_workers: frozenset[str] = frozenset(),
) -> QualificationPlan:
    """Assign every platform to its leftmost available tier.

    ``workers`` maps each still-uncovered platform to every eligible worker in
    order, so an unreachable first choice can fall through to the next. CI is
    required when a platform has no left tier or the policy mandates CI, and
    planning fails closed when CI cannot cover what remains.
    """

    def runnable(os_family: str | None) -> bool:
        return all(action.argv_for(os_family) for action in policy.actions)

    local = tuple(
        platform
        for platform in policy.platforms
        if host is not None and runnable(host[0]) and satisfies(platform, *host)
    )
    candidates = {}
    for platform in policy.platforms:
        if platform in local:
            continue
        eligible = tuple(
            runner.worker_id
            for runner in sorted(workers, key=lambda item: item.worker_id)
            if runner.worker_id not in unavailable_workers
            and runnable(runner.os_family)
            and satisfies(platform, runner.os_family, runner.cpu_architecture)
        )
        if eligible:
            candidates[platform] = eligible
    remaining = tuple(
        platform
        for platform in policy.platforms
        if platform not in local and platform not in candidates
    )
    uncoverable = [item for item in remaining if item not in policy.ci_platforms]
    if uncoverable:
        raise ReleaseQualificationError(
            "release.qualification_incomplete",
            "no local host, configured worker or declared CI platform can provide "
            + ", ".join(uncoverable),
        )
    ci_required = bool(remaining) or policy.ci_mandatory
    return QualificationPlan(
        local,
        candidates,
        remaining if not policy.ci_mandatory else policy.ci_platforms,
        ci_required,
    )


@dataclass(frozen=True, slots=True)
class QualificationReusePlan:
    """Lane-level qualification plan combining cryptographic reuse and fresh runs."""

    execution_plan: QualificationPlan
    reused_cells: tuple[dict[str, object], ...]
    fresh_cells: tuple[dict[str, str], ...]
    decisions: tuple[dict[str, object], ...]
    fresh_platforms: tuple[str, ...]
    ci_required: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "execution_plan": self.execution_plan.to_dict(),
            "reused_cells": list(self.reused_cells),
            "fresh_cells": list(self.fresh_cells),
            "decisions": list(self.decisions),
            "fresh_platforms": list(self.fresh_platforms),
            "ci_required": self.ci_required,
        }


def plan_qualification_with_reuse(
    policy: ReleaseQualificationPolicy,
    *,
    host: tuple[str | None, str | None] | None,
    workers: Sequence[QualificationRunner],
    candidate_snapshots: Mapping[tuple[str, str], object],
    prior_verdicts: Mapping[tuple[str, str], object],
    repo_root: Path | None = None,
    now: datetime | None = None,
    unavailable_workers: frozenset[str] = frozenset(),
) -> QualificationReusePlan:
    """Plan qualification lanes, reusing verdicts only on exact cryptographic match.

    Any missing snapshot, missing/expired verdict, code diff, built-artifact
    mismatch, dependency/caller/toolchain/TCB drift, platform mismatch, or
    policy/tier mismatch fails closed and schedules fresh execution for the
    affected platform via ``plan_qualification``.
    """
    from literate_ai.release_patch_reuse import (
        PATCH_EQUIVALENCE_DECISION_SCHEMA,
        PatchEquivalenceSnapshot,
        QualificationLaneVerdict,
        evaluate_qualification_lane_reuse,
    )

    reused_cells: list[dict[str, object]] = []
    fresh_cells: list[dict[str, str]] = []
    decisions: list[dict[str, object]] = []
    fresh_platform_set: set[str] = set()

    for platform in policy.platforms:
        for action in policy.actions:
            key = (platform, action.name)
            expected_action_id = canonical_identity(action.to_dict()).uri
            candidate = candidate_snapshots.get(key)
            prior = prior_verdicts.get(key)

            if not isinstance(candidate, PatchEquivalenceSnapshot):
                decisions.append(
                    {
                        "schema": PATCH_EQUIVALENCE_DECISION_SCHEMA,
                        "lane_id": f"{platform}:{action.name}",
                        "platform": platform,
                        "action_name": action.name,
                        "reusable": False,
                        "refusal_reasons": ["candidate_snapshot_missing"],
                        "patch_id_matched": False,
                        "artifacts_matched": False,
                        "base_closure_matched": False,
                        "lane_policy_matched": False,
                        "prior_verdict_identity": None,
                        "candidate_snapshot_identity": None,
                    }
                )
                fresh_cells.append({"platform": platform, "action": action.name})
                fresh_platform_set.add(platform)
                continue

            policy_mismatch_reasons: list[str] = []
            if candidate.platform != platform:
                policy_mismatch_reasons.append("target_platform_mismatch")
            if (
                candidate.action_name != action.name
                or candidate.action_identity != expected_action_id
            ):
                policy_mismatch_reasons.append("lane_action_mismatch")
            if candidate.policy_identity != policy.identity:
                policy_mismatch_reasons.append("policy_identity_mismatch")

            verdict_obj = prior if isinstance(prior, QualificationLaneVerdict) else None
            decision = evaluate_qualification_lane_reuse(
                candidate,
                verdict_obj,
                repo_root=repo_root,
                now=now,
            )
            combined_reasons = tuple(
                dict.fromkeys((*policy_mismatch_reasons, *decision.refusal_reasons))
            )
            reusable = decision.reusable and not combined_reasons
            decision_dict = decision.to_dict()
            if policy_mismatch_reasons:
                decision_dict["reusable"] = False
                decision_dict["lane_policy_matched"] = False
                decision_dict["refusal_reasons"] = list(combined_reasons)
            decisions.append(decision_dict)

            if reusable:
                assert verdict_obj is not None
                reused_cells.append(
                    {
                        "platform": platform,
                        "action": action.name,
                        "patch_id": candidate.patch_id,
                        "prior_verdict_identity": verdict_obj.identity,
                        "reuse_decision_identity": decision.identity,
                    }
                )
            else:
                fresh_cells.append({"platform": platform, "action": action.name})
                fresh_platform_set.add(platform)

    fresh_platforms = tuple(
        platform for platform in policy.platforms if platform in fresh_platform_set
    )
    if fresh_platforms:
        scoped_policy = ReleaseQualificationPolicy(
            platforms=fresh_platforms,
            actions=policy.actions,
            ci_mandatory=policy.ci_mandatory,
            ci_platforms=policy.ci_platforms,
            ci_coverage=policy.ci_coverage,
        )
        execution_plan = plan_qualification(
            scoped_policy,
            host=host,
            workers=workers,
            unavailable_workers=unavailable_workers,
        )
    else:
        execution_plan = QualificationPlan(
            local=(),
            workers={},
            ci=policy.ci_platforms if policy.ci_mandatory else (),
            ci_required=policy.ci_mandatory,
        )
    return QualificationReusePlan(
        execution_plan=execution_plan,
        reused_cells=tuple(reused_cells),
        fresh_cells=tuple(fresh_cells),
        decisions=tuple(decisions),
        fresh_platforms=fresh_platforms,
        ci_required=execution_plan.ci_required,
    )


def coverage_cells(
    policy: ReleaseQualificationPolicy,
    covered: Mapping[str, Mapping[str, object]],
) -> list[dict[str, object]]:
    """Return one cell per platform x action, failing on any uncovered cell."""

    cells = []
    for platform in policy.platforms:
        source = covered.get(platform)
        if source is None or source.get("tier") not in TIERS:
            raise ReleaseQualificationError(
                "release.qualification_incomplete",
                f"platform {platform!r} has no passing qualification",
            )
        for action in policy.actions:
            cells.append({"platform": platform, "action": action.name, **source})
    return cells


def require_qualification_record(
    record: object,
    policy: ReleaseQualificationPolicy,
    *,
    revision: str,
    release_policy_identity: str | None = None,
) -> dict[str, object]:
    """Accept a recorded qualification only for this policy and exact revision."""

    if (
        not isinstance(record, dict)
        or record.get("schema") != QUALIFICATION_RECORD_SCHEMA
        or record.get("revision") != revision
        or record.get("policy_identity") != policy.identity
    ):
        raise ReleaseQualificationError(
            "release.qualification_stale",
            "qualification record is not for this policy and exact revision",
        )
    identity = record.get("identity")
    body = {key: value for key, value in record.items() if key != "identity"}
    if identity != canonical_identity(body).uri:
        raise ReleaseQualificationError(
            "release.qualification_invalid", "qualification record identity mismatch"
        )
    cells = record.get("coverage")
    expected = {
        (platform, action.name)
        for platform in policy.platforms
        for action in policy.actions
    }
    if (
        not isinstance(cells, list)
        or {
            (item.get("platform"), item.get("action"))
            for item in cells
            if isinstance(item, dict) and item.get("tier") in TIERS
        }
        != expected
        or len(cells) != len(expected)
    ):
        raise ReleaseQualificationError(
            "release.qualification_incomplete",
            "qualification record does not cover every platform and action",
        )
    if policy.ci_mandatory and record.get("ci") is None:
        raise ReleaseQualificationError(
            "release.qualification_incomplete",
            "the release policy makes CI mandatory",
        )
    if policy.ci_coverage is not None:
        required = {
            (cell["platform"], cell["action"]) for cell in cells if cell["tier"] == "ci"
        }
        if policy.ci_mandatory:
            required.update(
                (platform, action.name)
                for platform in policy.ci_platforms
                for action in policy.actions
            )
        ci = record.get("ci")
        if required or ci is not None:
            if not isinstance(ci, dict) or release_policy_identity is None:
                raise ReleaseQualificationError(
                    "release.qualification_incomplete",
                    "strict CI proof and release policy identity are required",
                )
            from literate_ai.release_ci_coverage import (
                CICoverageError,
                validate_retained_ci_coverage,
            )

            try:
                proof = validate_retained_ci_coverage(
                    ci.get("coverage"),
                    policy=policy,
                    revision=revision,
                    release_policy_identity=release_policy_identity,
                    required_cells=required,
                )
            except CICoverageError as exc:
                raise ReleaseQualificationError(
                    "release.qualification_invalid", str(exc)
                ) from exc
            if any(
                cell["tier"] == "ci"
                and (
                    type(cell.get("run_id")) is not int
                    or cell["run_id"] != proof["run_id"]
                )
                for cell in cells
            ):
                raise ReleaseQualificationError(
                    "release.qualification_invalid",
                    "CI cells do not bind the retained run",
                )
    return record
