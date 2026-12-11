"""Versioned contracts for roadmap-backed project task management (ADR 0083)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, ClassVar

from ._validation import (
    bool_value,
    contract_fields,
    enum_value,
    fail,
    fields,
    int_value,
    list_value,
    mapping_value,
    optional_string,
    parse_tuple,
    string_tuple,
    string_value,
)
from .identity import ContentIdentity, canonical_identity

TASK_ACTOR_SCHEMA = "literate-ai/task-actor@1"
TASK_SOURCE_REFERENCE_SCHEMA = "literate-ai/task-source-reference@1"
TASK_CHECKPOINT_SCHEMA = "literate-ai/task-checkpoint@1"
TASK_EVENT_SCHEMA = "literate-ai/task-event@1"
TASK_ADAPTER_CAPABILITIES_SCHEMA = "literate-ai/task-adapter-capabilities@1"
TASK_RECORD_SCHEMA = "literate-ai/task-record@1"
TASK_LEDGER_SCHEMA = "literate-ai/task-ledger@1"
TASK_QUEUE_VIEW_SCHEMA = "literate-ai/task-queue-view@1"

_WORK_ID_RE = re.compile(r"^[A-Z][A-Z0-9-]{2,63}$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_UTC_TIMESTAMP_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z$"
)
_ROLLOVER_DISPOSITIONS = frozenset({"demote", "repromote", "complete"})


class TaskActorKind(StrEnum):
    HUMAN = "human"
    AGENT = "agent"


class TaskRunningJobStatus(StrEnum):
    RUNNING = "running"
    PENDING = "pending"
    UNKNOWN = "unknown"
    COMPLETED = "completed"
    FAILED = "failed"


class TaskEventKind(StrEnum):
    ISSUE_IMPORTED = "issue_imported"
    MILESTONE_CONFIGURED = "milestone_configured"
    TASK_PROMOTED = "task_promoted"
    CLAIM_ATTEMPTED = "claim_attempted"
    CLAIM_WON = "claim_won"
    CLAIM_CONFLICTED = "claim_conflicted"
    CHECKPOINT_RECORDED = "checkpoint_recorded"
    TASK_BLOCKED = "task_blocked"
    TASK_RELEASED = "task_released"
    CLAIM_RECLAIMED = "claim_reclaimed"
    TASK_COMPLETED = "task_completed"
    TASK_DEMOTED = "task_demoted"
    TASK_REPROMOTED = "task_repromoted"


class TaskTimestampSource(StrEnum):
    PROVIDER = "provider"
    LOCAL_CLOCK = "local-clock"
    UNCERTAIN = "uncertain"


class TaskState(StrEnum):
    BACKLOG = "backlog"
    UNCLAIMED = "unclaimed"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    DEMOTED = "demoted"


class TaskRoadmapState(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    CLOSED = "closed"


class TaskFreshnessStatus(StrEnum):
    FRESH = "fresh"
    YELLOW_24H = "yellow-24h"
    RECLAIM_ELIGIBLE_72H = "reclaim-eligible-72h"
    UNCERTAIN_CLOCK = "uncertain-clock"
    INACTIVE = "inactive"


def _require_work_id(value: str, path: str) -> str:
    text = string_value(value, path, max_length=64)
    if _WORK_ID_RE.fullmatch(text) is None:
        fail(path, f"must be a valid roadmap work ID, got {text!r}")
    return text


def _require_sha256(value: str, path: str) -> str:
    text = string_value(value, path, max_length=128)
    if _SHA256_RE.fullmatch(text) is None:
        fail(path, "must be a sha256:<64-hex> identity")
    return text


def parse_utc_timestamp(value: str, path: str = "timestamp") -> datetime:
    """Parse a strict canonical UTC ISO-8601 timestamp ending in Z."""

    text = string_value(value, path, max_length=64)
    if _UTC_TIMESTAMP_RE.fullmatch(text) is None:
        fail(path, "must be a canonical UTC ISO-8601 timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        fail(path, f"invalid UTC timestamp: {exc}")
    if parsed.tzinfo is None:
        fail(path, "timestamp must be timezone-aware UTC")
    return parsed.astimezone(UTC)


def format_utc_timestamp(value: datetime) -> str:
    """Format a timezone-aware datetime as canonical UTC ISO-8601 with Z."""

    if value.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    utc = value.astimezone(UTC)
    if utc.microsecond:
        return utc.strftime("%Y-%m-%dT%H:%M:%S.%f").rstrip("0") + "Z"
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_timestamp(value: str, path: str) -> str:
    parse_utc_timestamp(value, path)
    return value


def _optional_timestamp(value: Any, path: str) -> str | None:
    if value is None:
        return None
    return _require_timestamp(value, path)


def task_identity(
    *,
    project_identity: str,
    work_id: str,
    milestone_id: str | None,
    generation: int,
) -> ContentIdentity:
    """Bind project identity, work ID, milestone identity, and activation generation."""

    _require_sha256(project_identity, "task_identity.project_identity")
    _require_work_id(work_id, "task_identity.work_id")
    if milestone_id is not None:
        string_value(milestone_id, "task_identity.milestone_id", max_length=256)
    int_value(generation, "task_identity.generation", minimum=0)
    return canonical_identity(
        {
            "schema": "literate-ai/task-identity@1",
            "project_identity": project_identity,
            "work_id": work_id,
            "milestone_id": milestone_id,
            "generation": generation,
        }
    )


@dataclass(frozen=True, slots=True)
class TaskActor:
    actor_id: str
    actor_kind: TaskActorKind
    display_name: str | None = None
    writer_identity: str | None = None

    SCHEMA: ClassVar[str] = TASK_ACTOR_SCHEMA

    def __post_init__(self) -> None:
        string_value(self.actor_id, "TaskActor.actor_id", max_length=256)
        if not isinstance(self.actor_kind, TaskActorKind):
            fail("TaskActor.actor_kind", "must be a TaskActorKind")
        if self.display_name is not None:
            string_value(self.display_name, "TaskActor.display_name", max_length=4096)
        if self.writer_identity is not None:
            string_value(
                self.writer_identity, "TaskActor.writer_identity", max_length=4096
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "actor_id": self.actor_id,
            "actor_kind": self.actor_kind.value,
            "display_name": self.display_name,
            "writer_identity": self.writer_identity,
        }

    @classmethod
    def from_dict(cls, value: Any, *, path: str = "TaskActor") -> TaskActor:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {"actor_id", "actor_kind", "display_name", "writer_identity"}
            ),
        )
        return cls(
            actor_id=string_value(data["actor_id"], f"{path}.actor_id", max_length=256),
            actor_kind=enum_value(
                TaskActorKind, data["actor_kind"], f"{path}.actor_kind"
            ),
            display_name=optional_string(data["display_name"], f"{path}.display_name"),
            writer_identity=optional_string(
                data["writer_identity"], f"{path}.writer_identity"
            ),
        )


@dataclass(frozen=True, slots=True)
class TaskSourceReference:
    provider: str
    repository: str
    issue_id: str
    url: str | None = None
    observed_revision: str | None = None
    source_milestone: str | None = None
    source_assignees: tuple[str, ...] = ()

    SCHEMA: ClassVar[str] = TASK_SOURCE_REFERENCE_SCHEMA

    def __post_init__(self) -> None:
        string_value(self.provider, "TaskSourceReference.provider", max_length=128)
        string_value(self.repository, "TaskSourceReference.repository", max_length=512)
        string_value(self.issue_id, "TaskSourceReference.issue_id", max_length=128)
        if self.url is not None:
            string_value(self.url, "TaskSourceReference.url", max_length=4096)
        if self.observed_revision is not None:
            string_value(
                self.observed_revision,
                "TaskSourceReference.observed_revision",
                max_length=4096,
            )
        if self.source_milestone is not None:
            string_value(
                self.source_milestone,
                "TaskSourceReference.source_milestone",
                max_length=4096,
            )
        if not isinstance(self.source_assignees, tuple):
            fail("TaskSourceReference.source_assignees", "must be a tuple of strings")
        for index, item in enumerate(self.source_assignees):
            string_value(
                item, f"TaskSourceReference.source_assignees[{index}]", max_length=256
            )

    @property
    def source_key(self) -> tuple[str, str, str]:
        return (self.provider, self.repository, self.issue_id)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "provider": self.provider,
            "repository": self.repository,
            "issue_id": self.issue_id,
            "url": self.url,
            "observed_revision": self.observed_revision,
            "source_milestone": self.source_milestone,
            "source_assignees": list(self.source_assignees),
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "TaskSourceReference"
    ) -> TaskSourceReference:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "provider",
                    "repository",
                    "issue_id",
                    "url",
                    "observed_revision",
                    "source_milestone",
                    "source_assignees",
                }
            ),
        )
        return cls(
            provider=string_value(data["provider"], f"{path}.provider", max_length=128),
            repository=string_value(
                data["repository"], f"{path}.repository", max_length=512
            ),
            issue_id=string_value(data["issue_id"], f"{path}.issue_id", max_length=128),
            url=optional_string(data["url"], f"{path}.url"),
            observed_revision=optional_string(
                data["observed_revision"], f"{path}.observed_revision"
            ),
            source_milestone=optional_string(
                data["source_milestone"], f"{path}.source_milestone"
            ),
            source_assignees=string_tuple(
                data["source_assignees"], f"{path}.source_assignees"
            ),
        )


@dataclass(frozen=True, slots=True)
class TaskRunningJob:
    job_id: str
    status_command: str
    observed_status: TaskRunningJobStatus
    observed_at: str | None = None

    def __post_init__(self) -> None:
        string_value(self.job_id, "TaskRunningJob.job_id", max_length=256)
        string_value(
            self.status_command, "TaskRunningJob.status_command", max_length=1024
        )
        if not isinstance(self.observed_status, TaskRunningJobStatus):
            fail("TaskRunningJob.observed_status", "must be TaskRunningJobStatus")
        if self.observed_at is not None:
            _require_timestamp(self.observed_at, "TaskRunningJob.observed_at")

    def to_dict(self) -> dict[str, object]:
        return {
            "job_id": self.job_id,
            "status_command": self.status_command,
            "observed_status": self.observed_status.value,
            "observed_at": self.observed_at,
        }

    @classmethod
    def from_dict(cls, value: Any, *, path: str = "TaskRunningJob") -> TaskRunningJob:
        data = fields(
            value,
            path=path,
            required=frozenset(
                {"job_id", "status_command", "observed_status", "observed_at"}
            ),
        )
        return cls(
            job_id=string_value(data["job_id"], f"{path}.job_id", max_length=256),
            status_command=string_value(
                data["status_command"], f"{path}.status_command", max_length=1024
            ),
            observed_status=enum_value(
                TaskRunningJobStatus,
                data["observed_status"],
                f"{path}.observed_status",
            ),
            observed_at=_optional_timestamp(data["observed_at"], f"{path}.observed_at"),
        )


@dataclass(frozen=True, slots=True)
class TaskCheckpoint:
    checkpoint_id: str
    recorded_at: str
    meaningful_action: bool
    last_completed_action: str
    current_result: str
    next_safe_action: str
    source_revision: str | None = None
    branch: str | None = None
    retained_artifacts: tuple[str, ...] = ()
    running_jobs: tuple[TaskRunningJob, ...] = ()
    failed_checks: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    pending_approvals: tuple[str, ...] = ()
    private_checkpoint_ref: str | None = None
    external_task_binding: str | None = None

    SCHEMA: ClassVar[str] = TASK_CHECKPOINT_SCHEMA

    def __post_init__(self) -> None:
        string_value(self.checkpoint_id, "TaskCheckpoint.checkpoint_id", max_length=256)
        _require_timestamp(self.recorded_at, "TaskCheckpoint.recorded_at")
        bool_value(self.meaningful_action, "TaskCheckpoint.meaningful_action")
        string_value(
            self.last_completed_action,
            "TaskCheckpoint.last_completed_action",
            max_length=2048,
        )
        string_value(
            self.current_result, "TaskCheckpoint.current_result", max_length=2048
        )
        string_value(
            self.next_safe_action, "TaskCheckpoint.next_safe_action", max_length=2048
        )
        for field_name in (
            "source_revision",
            "branch",
            "private_checkpoint_ref",
            "external_task_binding",
        ):
            optional_string(getattr(self, field_name), f"TaskCheckpoint.{field_name}")
        for field_name in (
            "retained_artifacts",
            "failed_checks",
            "blockers",
            "pending_approvals",
        ):
            items = getattr(self, field_name)
            if not isinstance(items, tuple):
                fail(f"TaskCheckpoint.{field_name}", "must be a tuple of strings")
            for idx, item in enumerate(items):
                string_value(
                    item, f"TaskCheckpoint.{field_name}[{idx}]", max_length=1024
                )
        if not isinstance(self.running_jobs, tuple) or any(
            not isinstance(job, TaskRunningJob) for job in self.running_jobs
        ):
            fail("TaskCheckpoint.running_jobs", "must be a tuple of TaskRunningJob")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "checkpoint_id": self.checkpoint_id,
            "recorded_at": self.recorded_at,
            "meaningful_action": self.meaningful_action,
            "last_completed_action": self.last_completed_action,
            "current_result": self.current_result,
            "source_revision": self.source_revision,
            "branch": self.branch,
            "retained_artifacts": list(self.retained_artifacts),
            "running_jobs": [job.to_dict() for job in self.running_jobs],
            "failed_checks": list(self.failed_checks),
            "blockers": list(self.blockers),
            "next_safe_action": self.next_safe_action,
            "pending_approvals": list(self.pending_approvals),
            "private_checkpoint_ref": self.private_checkpoint_ref,
            "external_task_binding": self.external_task_binding,
        }

    @classmethod
    def from_dict(cls, value: Any, *, path: str = "TaskCheckpoint") -> TaskCheckpoint:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "checkpoint_id",
                    "recorded_at",
                    "meaningful_action",
                    "last_completed_action",
                    "current_result",
                    "source_revision",
                    "branch",
                    "retained_artifacts",
                    "running_jobs",
                    "failed_checks",
                    "blockers",
                    "next_safe_action",
                    "pending_approvals",
                    "private_checkpoint_ref",
                    "external_task_binding",
                }
            ),
        )
        return cls(
            checkpoint_id=string_value(
                data["checkpoint_id"], f"{path}.checkpoint_id", max_length=256
            ),
            recorded_at=_require_timestamp(data["recorded_at"], f"{path}.recorded_at"),
            meaningful_action=bool_value(
                data["meaningful_action"], f"{path}.meaningful_action"
            ),
            last_completed_action=string_value(
                data["last_completed_action"],
                f"{path}.last_completed_action",
                max_length=2048,
            ),
            current_result=string_value(
                data["current_result"], f"{path}.current_result", max_length=2048
            ),
            source_revision=optional_string(
                data["source_revision"], f"{path}.source_revision"
            ),
            branch=optional_string(data["branch"], f"{path}.branch"),
            retained_artifacts=string_tuple(
                data["retained_artifacts"], f"{path}.retained_artifacts"
            ),
            running_jobs=parse_tuple(
                data["running_jobs"], f"{path}.running_jobs", TaskRunningJob.from_dict
            ),
            failed_checks=string_tuple(data["failed_checks"], f"{path}.failed_checks"),
            blockers=string_tuple(data["blockers"], f"{path}.blockers"),
            next_safe_action=string_value(
                data["next_safe_action"], f"{path}.next_safe_action", max_length=2048
            ),
            pending_approvals=string_tuple(
                data["pending_approvals"], f"{path}.pending_approvals"
            ),
            private_checkpoint_ref=optional_string(
                data["private_checkpoint_ref"], f"{path}.private_checkpoint_ref"
            ),
            external_task_binding=optional_string(
                data["external_task_binding"], f"{path}.external_task_binding"
            ),
        )


@dataclass(frozen=True, slots=True)
class TaskEvent:
    event_id: str
    event_kind: TaskEventKind
    occurred_at: str | None
    timestamp_source: TaskTimestampSource
    project_identity: str
    work_id: str | None
    milestone_id: str | None
    generation: int
    claim_generation: int
    actor: TaskActor
    provider_order: int | None = None
    claim_token: str | None = None
    predecessor_state: str | None = None
    predecessor_revision: str | None = None
    source_reference: TaskSourceReference | None = None
    checkpoint: TaskCheckpoint | None = None
    evidence_refs: tuple[str, ...] = ()
    note: str | None = None
    identity: str = ""

    SCHEMA: ClassVar[str] = TASK_EVENT_SCHEMA

    def __post_init__(self) -> None:
        string_value(self.event_id, "TaskEvent.event_id", max_length=256)
        if not isinstance(self.event_kind, TaskEventKind):
            fail("TaskEvent.event_kind", "must be TaskEventKind")
        if self.occurred_at is not None:
            _require_timestamp(self.occurred_at, "TaskEvent.occurred_at")
        if not isinstance(self.timestamp_source, TaskTimestampSource):
            fail("TaskEvent.timestamp_source", "must be TaskTimestampSource")
        if (
            self.occurred_at is None
            and self.timestamp_source is not TaskTimestampSource.UNCERTAIN
        ):
            fail(
                "TaskEvent.timestamp_source",
                "must be 'uncertain' when occurred_at is null",
            )
        if self.provider_order is not None:
            int_value(self.provider_order, "TaskEvent.provider_order", minimum=0)
        _require_sha256(self.project_identity, "TaskEvent.project_identity")
        if self.work_id is not None:
            _require_work_id(self.work_id, "TaskEvent.work_id")
        elif self.event_kind is not TaskEventKind.MILESTONE_CONFIGURED:
            fail("TaskEvent.work_id", "is required for task-scoped events")
        if self.milestone_id is not None:
            string_value(self.milestone_id, "TaskEvent.milestone_id", max_length=4096)
        int_value(self.generation, "TaskEvent.generation", minimum=0)
        int_value(self.claim_generation, "TaskEvent.claim_generation", minimum=0)
        if not isinstance(self.actor, TaskActor):
            fail("TaskEvent.actor", "must be TaskActor")
        for field_name in (
            "claim_token",
            "predecessor_state",
            "predecessor_revision",
            "note",
        ):
            optional_string(getattr(self, field_name), f"TaskEvent.{field_name}")
        if self.source_reference is not None and not isinstance(
            self.source_reference, TaskSourceReference
        ):
            fail("TaskEvent.source_reference", "must be TaskSourceReference")
        if self.checkpoint is not None and not isinstance(
            self.checkpoint, TaskCheckpoint
        ):
            fail("TaskEvent.checkpoint", "must be TaskCheckpoint")
        if not isinstance(self.evidence_refs, tuple):
            fail("TaskEvent.evidence_refs", "must be a tuple of strings")
        for idx, ref in enumerate(self.evidence_refs):
            string_value(ref, f"TaskEvent.evidence_refs[{idx}]", max_length=1024)
        computed = canonical_identity(self._payload()).uri
        if not self.identity:
            object.__setattr__(self, "identity", computed)
        else:
            _require_sha256(self.identity, "TaskEvent.identity")
            if self.identity != computed:
                fail("TaskEvent.identity", "does not match canonical event content")

    def _payload(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "event_id": self.event_id,
            "event_kind": self.event_kind.value,
            "occurred_at": self.occurred_at,
            "timestamp_source": self.timestamp_source.value,
            "provider_order": self.provider_order,
            "project_identity": self.project_identity,
            "work_id": self.work_id,
            "milestone_id": self.milestone_id,
            "generation": self.generation,
            "claim_generation": self.claim_generation,
            "actor": self.actor.to_dict(),
            "claim_token": self.claim_token,
            "predecessor_state": self.predecessor_state,
            "predecessor_revision": self.predecessor_revision,
            "source_reference": (
                self.source_reference.to_dict()
                if self.source_reference is not None
                else None
            ),
            "checkpoint": (
                self.checkpoint.to_dict() if self.checkpoint is not None else None
            ),
            "evidence_refs": list(self.evidence_refs),
            "note": self.note,
        }

    def to_dict(self) -> dict[str, object]:
        return {**self._payload(), "identity": self.identity}

    @classmethod
    def from_dict(cls, value: Any, *, path: str = "TaskEvent") -> TaskEvent:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "event_id",
                    "event_kind",
                    "occurred_at",
                    "timestamp_source",
                    "provider_order",
                    "project_identity",
                    "work_id",
                    "milestone_id",
                    "generation",
                    "claim_generation",
                    "actor",
                    "claim_token",
                    "predecessor_state",
                    "predecessor_revision",
                    "source_reference",
                    "checkpoint",
                    "evidence_refs",
                    "note",
                    "identity",
                }
            ),
        )
        return cls(
            event_id=string_value(data["event_id"], f"{path}.event_id", max_length=256),
            event_kind=enum_value(
                TaskEventKind, data["event_kind"], f"{path}.event_kind"
            ),
            occurred_at=_optional_timestamp(data["occurred_at"], f"{path}.occurred_at"),
            timestamp_source=enum_value(
                TaskTimestampSource,
                data["timestamp_source"],
                f"{path}.timestamp_source",
            ),
            provider_order=(
                None
                if data["provider_order"] is None
                else int_value(
                    data["provider_order"], f"{path}.provider_order", minimum=0
                )
            ),
            project_identity=_require_sha256(
                data["project_identity"], f"{path}.project_identity"
            ),
            work_id=(
                None
                if data["work_id"] is None
                else _require_work_id(data["work_id"], f"{path}.work_id")
            ),
            milestone_id=optional_string(data["milestone_id"], f"{path}.milestone_id"),
            generation=int_value(data["generation"], f"{path}.generation", minimum=0),
            claim_generation=int_value(
                data["claim_generation"], f"{path}.claim_generation", minimum=0
            ),
            actor=TaskActor.from_dict(data["actor"], path=f"{path}.actor"),
            claim_token=optional_string(data["claim_token"], f"{path}.claim_token"),
            predecessor_state=optional_string(
                data["predecessor_state"], f"{path}.predecessor_state"
            ),
            predecessor_revision=optional_string(
                data["predecessor_revision"], f"{path}.predecessor_revision"
            ),
            source_reference=(
                None
                if data["source_reference"] is None
                else TaskSourceReference.from_dict(
                    data["source_reference"], path=f"{path}.source_reference"
                )
            ),
            checkpoint=(
                None
                if data["checkpoint"] is None
                else TaskCheckpoint.from_dict(
                    data["checkpoint"], path=f"{path}.checkpoint"
                )
            ),
            evidence_refs=string_tuple(data["evidence_refs"], f"{path}.evidence_refs"),
            note=optional_string(data["note"], f"{path}.note"),
            identity=_require_sha256(data["identity"], f"{path}.identity"),
        )


@dataclass(frozen=True, slots=True)
class TaskAdapterCapabilities:
    adapter_id: str
    provider: str
    version: str
    observable_revisions: bool
    provider_timestamps: bool
    provider_event_order: bool
    milestones: bool
    logical_actor_distinction: bool
    visible_assignment: bool
    read_back_verification: bool
    conditional_update: bool
    can_authorize_work: bool

    SCHEMA: ClassVar[str] = TASK_ADAPTER_CAPABILITIES_SCHEMA

    def __post_init__(self) -> None:
        string_value(
            self.adapter_id, "TaskAdapterCapabilities.adapter_id", max_length=256
        )
        string_value(self.provider, "TaskAdapterCapabilities.provider", max_length=128)
        string_value(self.version, "TaskAdapterCapabilities.version", max_length=64)
        for field_name in (
            "observable_revisions",
            "provider_timestamps",
            "provider_event_order",
            "milestones",
            "logical_actor_distinction",
            "visible_assignment",
            "read_back_verification",
            "conditional_update",
            "can_authorize_work",
        ):
            bool_value(
                getattr(self, field_name), f"TaskAdapterCapabilities.{field_name}"
            )
        if self.can_authorize_work and not (
            self.read_back_verification or self.conditional_update
        ):
            fail(
                "TaskAdapterCapabilities.can_authorize_work",
                "cannot authorize task work without read-back verification or "
                "conditional-update support",
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "adapter_id": self.adapter_id,
            "provider": self.provider,
            "version": self.version,
            "observable_revisions": self.observable_revisions,
            "provider_timestamps": self.provider_timestamps,
            "provider_event_order": self.provider_event_order,
            "milestones": self.milestones,
            "logical_actor_distinction": self.logical_actor_distinction,
            "visible_assignment": self.visible_assignment,
            "read_back_verification": self.read_back_verification,
            "conditional_update": self.conditional_update,
            "can_authorize_work": self.can_authorize_work,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "TaskAdapterCapabilities"
    ) -> TaskAdapterCapabilities:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "adapter_id",
                    "provider",
                    "version",
                    "observable_revisions",
                    "provider_timestamps",
                    "provider_event_order",
                    "milestones",
                    "logical_actor_distinction",
                    "visible_assignment",
                    "read_back_verification",
                    "conditional_update",
                    "can_authorize_work",
                }
            ),
        )
        return cls(
            adapter_id=string_value(
                data["adapter_id"], f"{path}.adapter_id", max_length=256
            ),
            provider=string_value(data["provider"], f"{path}.provider", max_length=128),
            version=string_value(data["version"], f"{path}.version", max_length=64),
            observable_revisions=bool_value(
                data["observable_revisions"], f"{path}.observable_revisions"
            ),
            provider_timestamps=bool_value(
                data["provider_timestamps"], f"{path}.provider_timestamps"
            ),
            provider_event_order=bool_value(
                data["provider_event_order"], f"{path}.provider_event_order"
            ),
            milestones=bool_value(data["milestones"], f"{path}.milestones"),
            logical_actor_distinction=bool_value(
                data["logical_actor_distinction"], f"{path}.logical_actor_distinction"
            ),
            visible_assignment=bool_value(
                data["visible_assignment"], f"{path}.visible_assignment"
            ),
            read_back_verification=bool_value(
                data["read_back_verification"], f"{path}.read_back_verification"
            ),
            conditional_update=bool_value(
                data["conditional_update"], f"{path}.conditional_update"
            ),
            can_authorize_work=bool_value(
                data["can_authorize_work"], f"{path}.can_authorize_work"
            ),
        )


@dataclass(frozen=True, slots=True)
class TaskPriorOwner:
    actor: TaskActor
    claim_generation: int
    claimed_at: str | None
    ended_at: str | None
    reason: str
    checkpoint_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.actor, TaskActor):
            fail("TaskPriorOwner.actor", "must be TaskActor")
        int_value(self.claim_generation, "TaskPriorOwner.claim_generation", minimum=0)
        if self.claimed_at is not None:
            _require_timestamp(self.claimed_at, "TaskPriorOwner.claimed_at")
        if self.ended_at is not None:
            _require_timestamp(self.ended_at, "TaskPriorOwner.ended_at")
        string_value(self.reason, "TaskPriorOwner.reason", max_length=1024)
        optional_string(self.checkpoint_id, "TaskPriorOwner.checkpoint_id")

    def to_dict(self) -> dict[str, object]:
        return {
            "actor": self.actor.to_dict(),
            "claim_generation": self.claim_generation,
            "claimed_at": self.claimed_at,
            "ended_at": self.ended_at,
            "reason": self.reason,
            "checkpoint_id": self.checkpoint_id,
        }

    @classmethod
    def from_dict(cls, value: Any, *, path: str = "TaskPriorOwner") -> TaskPriorOwner:
        data = fields(
            value,
            path=path,
            required=frozenset(
                {
                    "actor",
                    "claim_generation",
                    "claimed_at",
                    "ended_at",
                    "reason",
                    "checkpoint_id",
                }
            ),
        )
        return cls(
            actor=TaskActor.from_dict(data["actor"], path=f"{path}.actor"),
            claim_generation=int_value(
                data["claim_generation"], f"{path}.claim_generation", minimum=0
            ),
            claimed_at=_optional_timestamp(data["claimed_at"], f"{path}.claimed_at"),
            ended_at=_optional_timestamp(data["ended_at"], f"{path}.ended_at"),
            reason=string_value(data["reason"], f"{path}.reason", max_length=1024),
            checkpoint_id=optional_string(
                data["checkpoint_id"], f"{path}.checkpoint_id"
            ),
        )


@dataclass(frozen=True, slots=True)
class TaskPromotionRecord:
    milestone_id: str
    generation: int
    promoted_at: str
    prior_milestone: str | None = None
    prior_assignees: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        string_value(
            self.milestone_id, "TaskPromotionRecord.milestone_id", max_length=256
        )
        int_value(self.generation, "TaskPromotionRecord.generation", minimum=1)
        _require_timestamp(self.promoted_at, "TaskPromotionRecord.promoted_at")
        optional_string(self.prior_milestone, "TaskPromotionRecord.prior_milestone")
        if not isinstance(self.prior_assignees, tuple):
            fail("TaskPromotionRecord.prior_assignees", "must be a tuple of strings")
        for idx, item in enumerate(self.prior_assignees):
            string_value(
                item, f"TaskPromotionRecord.prior_assignees[{idx}]", max_length=256
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "milestone_id": self.milestone_id,
            "generation": self.generation,
            "promoted_at": self.promoted_at,
            "prior_milestone": self.prior_milestone,
            "prior_assignees": list(self.prior_assignees),
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "TaskPromotionRecord"
    ) -> TaskPromotionRecord:
        data = fields(
            value,
            path=path,
            required=frozenset(
                {
                    "milestone_id",
                    "generation",
                    "promoted_at",
                    "prior_milestone",
                    "prior_assignees",
                }
            ),
        )
        return cls(
            milestone_id=string_value(
                data["milestone_id"], f"{path}.milestone_id", max_length=256
            ),
            generation=int_value(data["generation"], f"{path}.generation", minimum=1),
            promoted_at=_require_timestamp(data["promoted_at"], f"{path}.promoted_at"),
            prior_milestone=optional_string(
                data["prior_milestone"], f"{path}.prior_milestone"
            ),
            prior_assignees=string_tuple(
                data["prior_assignees"], f"{path}.prior_assignees"
            ),
        )


@dataclass(frozen=True, slots=True)
class TaskRecord:
    task_identity: str
    project_identity: str
    work_id: str
    title: str
    roadmap_path: str
    roadmap_anchor: str
    roadmap_state: TaskRoadmapState
    milestone_id: str | None
    generation: int
    claim_generation: int
    state: TaskState
    owner: TaskActor | None = None
    claim_token: str | None = None
    claimed_at: str | None = None
    last_updated_at: str | None = None
    last_meaningful_action_at: str | None = None
    checkpoint: TaskCheckpoint | None = None
    prior_owners: tuple[TaskPriorOwner, ...] = ()
    source_reference: TaskSourceReference | None = None
    promotion_history: tuple[TaskPromotionRecord, ...] = ()
    completion_evidence: tuple[str, ...] = ()
    stale_warning: bool = False
    reclaim_eligible: bool = False
    freshness_status: TaskFreshnessStatus = TaskFreshnessStatus.INACTIVE
    freshness_detail: str | None = None

    SCHEMA: ClassVar[str] = TASK_RECORD_SCHEMA

    def __post_init__(self) -> None:
        _require_sha256(self.project_identity, "TaskRecord.project_identity")
        _require_work_id(self.work_id, "TaskRecord.work_id")
        string_value(self.title, "TaskRecord.title", max_length=1024)
        string_value(self.roadmap_path, "TaskRecord.roadmap_path", max_length=1024)
        string_value(self.roadmap_anchor, "TaskRecord.roadmap_anchor", max_length=512)
        if not isinstance(self.roadmap_state, TaskRoadmapState):
            fail("TaskRecord.roadmap_state", "must be TaskRoadmapState")
        if self.milestone_id is not None:
            string_value(self.milestone_id, "TaskRecord.milestone_id", max_length=4096)
        int_value(self.generation, "TaskRecord.generation", minimum=0)
        int_value(self.claim_generation, "TaskRecord.claim_generation", minimum=0)
        if not isinstance(self.state, TaskState):
            fail("TaskRecord.state", "must be TaskState")
        expected_identity = task_identity(
            project_identity=self.project_identity,
            work_id=self.work_id,
            milestone_id=self.milestone_id,
            generation=self.generation,
        ).uri
        if not self.task_identity:
            object.__setattr__(self, "task_identity", expected_identity)
        else:
            _require_sha256(self.task_identity, "TaskRecord.task_identity")
            if self.task_identity != expected_identity:
                fail(
                    "TaskRecord.task_identity",
                    "must match project_identity, work_id, milestone_id, and "
                    "generation",
                )
        if self.owner is not None and not isinstance(self.owner, TaskActor):
            fail("TaskRecord.owner", "must be TaskActor or None")
        if self.state is TaskState.IN_PROGRESS:
            if self.owner is None or not self.claim_token:
                fail(
                    "TaskRecord.state",
                    "in_progress tasks must have an owner and claim_token",
                )
        else:
            if self.owner is not None or self.claim_token is not None:
                fail(
                    "TaskRecord.state",
                    "only in_progress tasks may carry an active owner or claim_token",
                )
        for ts_field in ("claimed_at", "last_updated_at", "last_meaningful_action_at"):
            val = getattr(self, ts_field)
            if val is not None:
                _require_timestamp(val, f"TaskRecord.{ts_field}")
        if self.checkpoint is not None and not isinstance(
            self.checkpoint, TaskCheckpoint
        ):
            fail("TaskRecord.checkpoint", "must be TaskCheckpoint or None")
        if not isinstance(self.prior_owners, tuple) or any(
            not isinstance(item, TaskPriorOwner) for item in self.prior_owners
        ):
            fail("TaskRecord.prior_owners", "must be a tuple of TaskPriorOwner")
        if self.source_reference is not None and not isinstance(
            self.source_reference, TaskSourceReference
        ):
            fail("TaskRecord.source_reference", "must be TaskSourceReference or None")
        if not isinstance(self.promotion_history, tuple) or any(
            not isinstance(item, TaskPromotionRecord) for item in self.promotion_history
        ):
            fail(
                "TaskRecord.promotion_history",
                "must be a tuple of TaskPromotionRecord",
            )
        if not isinstance(self.completion_evidence, tuple):
            fail("TaskRecord.completion_evidence", "must be a tuple of strings")
        for idx, item in enumerate(self.completion_evidence):
            string_value(
                item, f"TaskRecord.completion_evidence[{idx}]", max_length=1024
            )
        bool_value(self.stale_warning, "TaskRecord.stale_warning")
        bool_value(self.reclaim_eligible, "TaskRecord.reclaim_eligible")
        if not isinstance(self.freshness_status, TaskFreshnessStatus):
            fail("TaskRecord.freshness_status", "must be TaskFreshnessStatus")
        optional_string(self.freshness_detail, "TaskRecord.freshness_detail")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "task_identity": self.task_identity,
            "project_identity": self.project_identity,
            "work_id": self.work_id,
            "title": self.title,
            "roadmap_path": self.roadmap_path,
            "roadmap_anchor": self.roadmap_anchor,
            "roadmap_state": self.roadmap_state.value,
            "milestone_id": self.milestone_id,
            "generation": self.generation,
            "claim_generation": self.claim_generation,
            "state": self.state.value,
            "owner": self.owner.to_dict() if self.owner is not None else None,
            "claim_token": self.claim_token,
            "claimed_at": self.claimed_at,
            "last_updated_at": self.last_updated_at,
            "last_meaningful_action_at": self.last_meaningful_action_at,
            "checkpoint": (
                self.checkpoint.to_dict() if self.checkpoint is not None else None
            ),
            "prior_owners": [item.to_dict() for item in self.prior_owners],
            "source_reference": (
                self.source_reference.to_dict()
                if self.source_reference is not None
                else None
            ),
            "promotion_history": [item.to_dict() for item in self.promotion_history],
            "completion_evidence": list(self.completion_evidence),
            "stale_warning": self.stale_warning,
            "reclaim_eligible": self.reclaim_eligible,
            "freshness_status": self.freshness_status.value,
            "freshness_detail": self.freshness_detail,
        }

    @classmethod
    def from_dict(cls, value: Any, *, path: str = "TaskRecord") -> TaskRecord:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "task_identity",
                    "project_identity",
                    "work_id",
                    "title",
                    "roadmap_path",
                    "roadmap_anchor",
                    "roadmap_state",
                    "milestone_id",
                    "generation",
                    "claim_generation",
                    "state",
                    "owner",
                    "claim_token",
                    "claimed_at",
                    "last_updated_at",
                    "last_meaningful_action_at",
                    "checkpoint",
                    "prior_owners",
                    "source_reference",
                    "promotion_history",
                    "completion_evidence",
                    "stale_warning",
                    "reclaim_eligible",
                    "freshness_status",
                    "freshness_detail",
                }
            ),
        )
        return cls(
            task_identity=_require_sha256(
                data["task_identity"], f"{path}.task_identity"
            ),
            project_identity=_require_sha256(
                data["project_identity"], f"{path}.project_identity"
            ),
            work_id=_require_work_id(data["work_id"], f"{path}.work_id"),
            title=string_value(data["title"], f"{path}.title", max_length=1024),
            roadmap_path=string_value(
                data["roadmap_path"], f"{path}.roadmap_path", max_length=1024
            ),
            roadmap_anchor=string_value(
                data["roadmap_anchor"], f"{path}.roadmap_anchor", max_length=512
            ),
            roadmap_state=enum_value(
                TaskRoadmapState, data["roadmap_state"], f"{path}.roadmap_state"
            ),
            milestone_id=optional_string(data["milestone_id"], f"{path}.milestone_id"),
            generation=int_value(data["generation"], f"{path}.generation", minimum=0),
            claim_generation=int_value(
                data["claim_generation"], f"{path}.claim_generation", minimum=0
            ),
            state=enum_value(TaskState, data["state"], f"{path}.state"),
            owner=(
                None
                if data["owner"] is None
                else TaskActor.from_dict(data["owner"], path=f"{path}.owner")
            ),
            claim_token=optional_string(data["claim_token"], f"{path}.claim_token"),
            claimed_at=_optional_timestamp(data["claimed_at"], f"{path}.claimed_at"),
            last_updated_at=_optional_timestamp(
                data["last_updated_at"], f"{path}.last_updated_at"
            ),
            last_meaningful_action_at=_optional_timestamp(
                data["last_meaningful_action_at"],
                f"{path}.last_meaningful_action_at",
            ),
            checkpoint=(
                None
                if data["checkpoint"] is None
                else TaskCheckpoint.from_dict(
                    data["checkpoint"], path=f"{path}.checkpoint"
                )
            ),
            prior_owners=parse_tuple(
                data["prior_owners"], f"{path}.prior_owners", TaskPriorOwner.from_dict
            ),
            source_reference=(
                None
                if data["source_reference"] is None
                else TaskSourceReference.from_dict(
                    data["source_reference"], path=f"{path}.source_reference"
                )
            ),
            promotion_history=parse_tuple(
                data["promotion_history"],
                f"{path}.promotion_history",
                TaskPromotionRecord.from_dict,
            ),
            completion_evidence=string_tuple(
                data["completion_evidence"], f"{path}.completion_evidence"
            ),
            stale_warning=bool_value(data["stale_warning"], f"{path}.stale_warning"),
            reclaim_eligible=bool_value(
                data["reclaim_eligible"], f"{path}.reclaim_eligible"
            ),
            freshness_status=enum_value(
                TaskFreshnessStatus,
                data["freshness_status"],
                f"{path}.freshness_status",
            ),
            freshness_detail=optional_string(
                data["freshness_detail"], f"{path}.freshness_detail"
            ),
        )


@dataclass(frozen=True, slots=True)
class TaskImportedIssue:
    work_id: str
    title: str
    description: str
    source_reference: TaskSourceReference
    imported_at: str

    def __post_init__(self) -> None:
        _require_work_id(self.work_id, "TaskImportedIssue.work_id")
        string_value(self.title, "TaskImportedIssue.title", max_length=1024)
        string_value(
            self.description,
            "TaskImportedIssue.description",
            nonempty=False,
            max_length=16384,
        )
        if not isinstance(self.source_reference, TaskSourceReference):
            fail("TaskImportedIssue.source_reference", "must be TaskSourceReference")
        _require_timestamp(self.imported_at, "TaskImportedIssue.imported_at")

    def to_dict(self) -> dict[str, object]:
        return {
            "work_id": self.work_id,
            "title": self.title,
            "description": self.description,
            "source_reference": self.source_reference.to_dict(),
            "imported_at": self.imported_at,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "TaskImportedIssue"
    ) -> TaskImportedIssue:
        data = fields(
            value,
            path=path,
            required=frozenset(
                {"work_id", "title", "description", "source_reference", "imported_at"}
            ),
        )
        return cls(
            work_id=_require_work_id(data["work_id"], f"{path}.work_id"),
            title=string_value(data["title"], f"{path}.title", max_length=1024),
            description=string_value(
                data["description"],
                f"{path}.description",
                nonempty=False,
                max_length=16384,
            ),
            source_reference=TaskSourceReference.from_dict(
                data["source_reference"], path=f"{path}.source_reference"
            ),
            imported_at=_require_timestamp(data["imported_at"], f"{path}.imported_at"),
        )


@dataclass(frozen=True, slots=True)
class TaskMilestoneTransition:
    milestone_id: str
    prior_milestone: str | None
    configured_at: str
    actor: TaskActor
    rollover_resolutions: Mapping[str, str]

    def __post_init__(self) -> None:
        string_value(
            self.milestone_id, "TaskMilestoneTransition.milestone_id", max_length=256
        )
        optional_string(self.prior_milestone, "TaskMilestoneTransition.prior_milestone")
        _require_timestamp(self.configured_at, "TaskMilestoneTransition.configured_at")
        if not isinstance(self.actor, TaskActor):
            fail("TaskMilestoneTransition.actor", "must be TaskActor")
        raw = mapping_value(
            self.rollover_resolutions, "TaskMilestoneTransition.rollover_resolutions"
        )
        normalized: dict[str, str] = {}
        for key, disposition in sorted(raw.items()):
            _require_work_id(
                key, f"TaskMilestoneTransition.rollover_resolutions[{key!r}]"
            )
            value = string_value(
                disposition,
                f"TaskMilestoneTransition.rollover_resolutions[{key!r}]",
                max_length=32,
            )
            if value not in _ROLLOVER_DISPOSITIONS:
                fail(
                    f"TaskMilestoneTransition.rollover_resolutions[{key!r}]",
                    "must be one of: complete, demote, repromote",
                )
            normalized[key] = value
        object.__setattr__(self, "rollover_resolutions", normalized)

    def to_dict(self) -> dict[str, object]:
        return {
            "milestone_id": self.milestone_id,
            "prior_milestone": self.prior_milestone,
            "configured_at": self.configured_at,
            "actor": self.actor.to_dict(),
            "rollover_resolutions": dict(self.rollover_resolutions),
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "TaskMilestoneTransition"
    ) -> TaskMilestoneTransition:
        data = fields(
            value,
            path=path,
            required=frozenset(
                {
                    "milestone_id",
                    "prior_milestone",
                    "configured_at",
                    "actor",
                    "rollover_resolutions",
                }
            ),
        )
        return cls(
            milestone_id=string_value(
                data["milestone_id"], f"{path}.milestone_id", max_length=256
            ),
            prior_milestone=optional_string(
                data["prior_milestone"], f"{path}.prior_milestone"
            ),
            configured_at=_require_timestamp(
                data["configured_at"], f"{path}.configured_at"
            ),
            actor=TaskActor.from_dict(data["actor"], path=f"{path}.actor"),
            rollover_resolutions=mapping_value(
                data["rollover_resolutions"], f"{path}.rollover_resolutions"
            ),
        )


@dataclass(frozen=True, slots=True)
class TaskLedger:
    project_identity: str
    current_milestone: str | None = None
    milestone_history: tuple[TaskMilestoneTransition, ...] = ()
    imported_issues: tuple[TaskImportedIssue, ...] = ()
    events: tuple[TaskEvent, ...] = ()
    identity: str = ""

    SCHEMA: ClassVar[str] = TASK_LEDGER_SCHEMA

    def __post_init__(self) -> None:
        _require_sha256(self.project_identity, "TaskLedger.project_identity")
        optional_string(self.current_milestone, "TaskLedger.current_milestone")
        if not isinstance(self.milestone_history, tuple) or any(
            not isinstance(item, TaskMilestoneTransition)
            for item in self.milestone_history
        ):
            fail(
                "TaskLedger.milestone_history",
                "must be a tuple of TaskMilestoneTransition",
            )
        if not isinstance(self.imported_issues, tuple) or any(
            not isinstance(item, TaskImportedIssue) for item in self.imported_issues
        ):
            fail(
                "TaskLedger.imported_issues",
                "must be a tuple of TaskImportedIssue",
            )
        seen_sources: set[tuple[str, str, str]] = set()
        for idx, item in enumerate(self.imported_issues):
            key = item.source_reference.source_key
            if key in seen_sources:
                fail(
                    f"TaskLedger.imported_issues[{idx}]",
                    f"duplicate imported source reference: {key}",
                )
            seen_sources.add(key)
        if not isinstance(self.events, tuple) or any(
            not isinstance(event, TaskEvent) for event in self.events
        ):
            fail("TaskLedger.events", "must be a tuple of TaskEvent")
        seen_event_ids: set[str] = set()
        for idx, event in enumerate(self.events):
            if event.project_identity != self.project_identity:
                fail(
                    f"TaskLedger.events[{idx}].project_identity",
                    "event project_identity differs from ledger project_identity",
                )
            if event.event_id in seen_event_ids:
                fail(
                    f"TaskLedger.events[{idx}].event_id",
                    f"duplicate event_id in ledger: {event.event_id}",
                )
            seen_event_ids.add(event.event_id)
        computed = canonical_identity(self._payload()).uri
        if not self.identity:
            object.__setattr__(self, "identity", computed)
        else:
            _require_sha256(self.identity, "TaskLedger.identity")
            if self.identity != computed:
                fail("TaskLedger.identity", "does not match canonical ledger content")

    def _payload(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "project_identity": self.project_identity,
            "current_milestone": self.current_milestone,
            "milestone_history": [item.to_dict() for item in self.milestone_history],
            "imported_issues": [item.to_dict() for item in self.imported_issues],
            "events": [event.to_dict() for event in self.events],
        }

    def to_dict(self) -> dict[str, object]:
        return {**self._payload(), "identity": self.identity}

    @classmethod
    def from_dict(cls, value: Any, *, path: str = "TaskLedger") -> TaskLedger:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "project_identity",
                    "current_milestone",
                    "milestone_history",
                    "imported_issues",
                    "events",
                    "identity",
                }
            ),
        )
        return cls(
            project_identity=_require_sha256(
                data["project_identity"], f"{path}.project_identity"
            ),
            current_milestone=optional_string(
                data["current_milestone"], f"{path}.current_milestone"
            ),
            milestone_history=parse_tuple(
                data["milestone_history"],
                f"{path}.milestone_history",
                TaskMilestoneTransition.from_dict,
            ),
            imported_issues=parse_tuple(
                data["imported_issues"],
                f"{path}.imported_issues",
                TaskImportedIssue.from_dict,
            ),
            events=parse_tuple(data["events"], f"{path}.events", TaskEvent.from_dict),
            identity=_require_sha256(data["identity"], f"{path}.identity"),
        )


@dataclass(frozen=True, slots=True)
class TaskQueueView:
    project_identity: str
    roadmap_path: str
    current_milestone: str | None
    observed_at: str
    actor_id: str | None
    own_in_progress: tuple[TaskRecord, ...]
    ready_unclaimed: tuple[TaskRecord, ...]
    other_in_progress: tuple[TaskRecord, ...]
    stale_warnings: tuple[TaskRecord, ...]
    reclaim_eligible: tuple[TaskRecord, ...]
    backlog_count: int
    completed_count: int

    SCHEMA: ClassVar[str] = TASK_QUEUE_VIEW_SCHEMA

    def __post_init__(self) -> None:
        _require_sha256(self.project_identity, "TaskQueueView.project_identity")
        string_value(self.roadmap_path, "TaskQueueView.roadmap_path", max_length=1024)
        optional_string(self.current_milestone, "TaskQueueView.current_milestone")
        _require_timestamp(self.observed_at, "TaskQueueView.observed_at")
        optional_string(self.actor_id, "TaskQueueView.actor_id")
        for field_name in (
            "own_in_progress",
            "ready_unclaimed",
            "other_in_progress",
            "stale_warnings",
            "reclaim_eligible",
        ):
            items = getattr(self, field_name)
            if not isinstance(items, tuple) or any(
                not isinstance(item, TaskRecord) for item in items
            ):
                fail(f"TaskQueueView.{field_name}", "must be a tuple of TaskRecord")
        int_value(self.backlog_count, "TaskQueueView.backlog_count", minimum=0)
        int_value(self.completed_count, "TaskQueueView.completed_count", minimum=0)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "project_identity": self.project_identity,
            "roadmap_path": self.roadmap_path,
            "current_milestone": self.current_milestone,
            "observed_at": self.observed_at,
            "actor_id": self.actor_id,
            "own_in_progress": [item.to_dict() for item in self.own_in_progress],
            "ready_unclaimed": [item.to_dict() for item in self.ready_unclaimed],
            "other_in_progress": [item.to_dict() for item in self.other_in_progress],
            "stale_warnings": [item.to_dict() for item in self.stale_warnings],
            "reclaim_eligible": [item.to_dict() for item in self.reclaim_eligible],
            "backlog_count": self.backlog_count,
            "completed_count": self.completed_count,
        }

    @classmethod
    def from_dict(cls, value: Any, *, path: str = "TaskQueueView") -> TaskQueueView:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "project_identity",
                    "roadmap_path",
                    "current_milestone",
                    "observed_at",
                    "actor_id",
                    "own_in_progress",
                    "ready_unclaimed",
                    "other_in_progress",
                    "stale_warnings",
                    "reclaim_eligible",
                    "backlog_count",
                    "completed_count",
                }
            ),
        )
        list_value(data["own_in_progress"], f"{path}.own_in_progress")
        return cls(
            project_identity=_require_sha256(
                data["project_identity"], f"{path}.project_identity"
            ),
            roadmap_path=string_value(
                data["roadmap_path"], f"{path}.roadmap_path", max_length=1024
            ),
            current_milestone=optional_string(
                data["current_milestone"], f"{path}.current_milestone"
            ),
            observed_at=_require_timestamp(data["observed_at"], f"{path}.observed_at"),
            actor_id=optional_string(data["actor_id"], f"{path}.actor_id"),
            own_in_progress=parse_tuple(
                data["own_in_progress"], f"{path}.own_in_progress", TaskRecord.from_dict
            ),
            ready_unclaimed=parse_tuple(
                data["ready_unclaimed"], f"{path}.ready_unclaimed", TaskRecord.from_dict
            ),
            other_in_progress=parse_tuple(
                data["other_in_progress"],
                f"{path}.other_in_progress",
                TaskRecord.from_dict,
            ),
            stale_warnings=parse_tuple(
                data["stale_warnings"], f"{path}.stale_warnings", TaskRecord.from_dict
            ),
            reclaim_eligible=parse_tuple(
                data["reclaim_eligible"],
                f"{path}.reclaim_eligible",
                TaskRecord.from_dict,
            ),
            backlog_count=int_value(
                data["backlog_count"], f"{path}.backlog_count", minimum=0
            ),
            completed_count=int_value(
                data["completed_count"], f"{path}.completed_count", minimum=0
            ),
        )


__all__ = [
    "TASK_ACTOR_SCHEMA",
    "TASK_ADAPTER_CAPABILITIES_SCHEMA",
    "TASK_CHECKPOINT_SCHEMA",
    "TASK_EVENT_SCHEMA",
    "TASK_LEDGER_SCHEMA",
    "TASK_QUEUE_VIEW_SCHEMA",
    "TASK_RECORD_SCHEMA",
    "TASK_SOURCE_REFERENCE_SCHEMA",
    "TaskActor",
    "TaskActorKind",
    "TaskAdapterCapabilities",
    "TaskCheckpoint",
    "TaskEvent",
    "TaskEventKind",
    "TaskFreshnessStatus",
    "TaskImportedIssue",
    "TaskLedger",
    "TaskMilestoneTransition",
    "TaskPriorOwner",
    "TaskPromotionRecord",
    "TaskQueueView",
    "TaskRecord",
    "TaskRoadmapState",
    "TaskRunningJob",
    "TaskRunningJobStatus",
    "TaskSourceReference",
    "TaskState",
    "TaskTimestampSource",
    "format_utc_timestamp",
    "parse_utc_timestamp",
    "task_identity",
]
