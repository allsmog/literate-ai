"""Smoke tests for versioned project task contracts and v2 JSON schemas (ADR 0083)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import jsonschema

from literate_ai.contracts.identity import canonical_identity
from literate_ai.contracts.project_tasks import (
    TASK_ACTOR_SCHEMA,
    TASK_ADAPTER_CAPABILITIES_SCHEMA,
    TASK_CHECKPOINT_SCHEMA,
    TASK_EVENT_SCHEMA,
    TASK_LEDGER_SCHEMA,
    TASK_QUEUE_VIEW_SCHEMA,
    TASK_RECORD_SCHEMA,
    TASK_SOURCE_REFERENCE_SCHEMA,
    TaskActor,
    TaskActorKind,
    TaskAdapterCapabilities,
    TaskCheckpoint,
    TaskEvent,
    TaskEventKind,
    TaskFreshnessStatus,
    TaskLedger,
    TaskQueueView,
    TaskRecord,
    TaskRoadmapState,
    TaskRunningJob,
    TaskRunningJobStatus,
    TaskSourceReference,
    TaskState,
    TaskTimestampSource,
    task_identity,
)
from literate_ai.ports.tasks import (
    ExternalIssueRecord,
    TaskAdapterRegistry,
    TaskAdapterRegistryError,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "schemas" / "v2" / "project-tasks.schema.json"
INDEX_PATH = REPO_ROOT / "schemas" / "v2" / "index.json"
COMPAT_PATH = REPO_ROOT / "schemas" / "v2" / "compatibility.json"
TEST_PROJECT_ID = canonical_identity({"schema": "test/project@1", "name": "demo"}).uri


def _validator_for(def_name: str) -> jsonschema.Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    subschema = {
        "$schema": schema["$schema"],
        "$id": schema["$id"],
        "$defs": schema["$defs"],
        "$ref": f"#/$defs/{def_name}",
    }
    return jsonschema.Draft202012Validator(subschema)


class ProjectTaskContractTests(unittest.TestCase):
    def test_v2_schema_catalog_registration_and_compatibility(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator.check_schema(schema)

        index = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        entries = {entry["file"]: entry for entry in index["schemas"]}
        self.assertIn("project-tasks.schema.json", entries)
        registered = set(entries["project-tasks.schema.json"]["public_ids"])
        expected = {
            TASK_ACTOR_SCHEMA,
            TASK_SOURCE_REFERENCE_SCHEMA,
            TASK_CHECKPOINT_SCHEMA,
            TASK_EVENT_SCHEMA,
            TASK_ADAPTER_CAPABILITIES_SCHEMA,
            TASK_RECORD_SCHEMA,
            TASK_LEDGER_SCHEMA,
            TASK_QUEUE_VIEW_SCHEMA,
        }
        self.assertEqual(registered, expected)

        compat = json.loads(COMPAT_PATH.read_text(encoding="utf-8"))
        compat_names = set(compat["write_contracts"])
        self.assertTrue(expected.issubset(compat_names))

    def test_all_eight_contracts_validate_and_round_trip(self) -> None:
        actor = TaskActor(
            actor_id="agent-alpha",
            actor_kind=TaskActorKind.AGENT,
            display_name="Agent Alpha",
            writer_identity="alpha-bot",
        )
        _validator_for("actor").validate(actor.to_dict())
        self.assertEqual(TaskActor.from_dict(actor.to_dict()), actor)

        source = TaskSourceReference(
            provider="github",
            repository="jordanhubbard/literate-ai",
            issue_id="526",
            url="https://github.com/jordanhubbard/literate-ai/issues/526",
            observed_revision="2026-12-10T12:00:00Z",
            source_milestone="1.5.0",
            source_assignees=("jordanhubbard",),
        )
        _validator_for("source_reference").validate(source.to_dict())
        self.assertEqual(TaskSourceReference.from_dict(source.to_dict()), source)

        checkpoint = TaskCheckpoint(
            checkpoint_id="chk-001",
            recorded_at="2026-12-10T12:05:00Z",
            meaningful_action=True,
            last_completed_action="ran unit tests",
            current_result="42 passed",
            next_safe_action="run E2E suite",
            source_revision="abc1234",
            branch="cursor/adr-0083",
            blockers=("waiting on worker alignment",),
            running_jobs=(
                TaskRunningJob(
                    job_id="job-1",
                    status_command="ps -p 1234",
                    observed_status=TaskRunningJobStatus.RUNNING,
                    observed_at="2026-12-10T12:05:00Z",
                ),
            ),
            retained_artifacts=("receipt://sha256:abc",),
            external_task_binding="ext-42",
        )
        _validator_for("checkpoint").validate(checkpoint.to_dict())
        self.assertEqual(TaskCheckpoint.from_dict(checkpoint.to_dict()), checkpoint)

        event = TaskEvent(
            event_id="evt-001",
            event_kind=TaskEventKind.CLAIM_WON,
            occurred_at="2026-12-10T12:05:00Z",
            timestamp_source=TaskTimestampSource.PROVIDER,
            provider_order=99,
            project_identity=TEST_PROJECT_ID,
            work_id="TASK-001",
            milestone_id="1.5.0",
            generation=1,
            claim_generation=0,
            actor=actor,
            claim_token="claim-xyz",
            predecessor_state="unclaimed",
            checkpoint=checkpoint,
            source_reference=source,
            note="won read-back",
        )
        _validator_for("event").validate(event.to_dict())
        self.assertEqual(TaskEvent.from_dict(event.to_dict()), event)

        caps = TaskAdapterCapabilities(
            adapter_id="github-issues",
            provider="github",
            version="1",
            observable_revisions=True,
            provider_timestamps=True,
            provider_event_order=True,
            milestones=True,
            logical_actor_distinction=True,
            visible_assignment=True,
            read_back_verification=True,
            conditional_update=False,
            can_authorize_work=True,
        )
        _validator_for("adapter_capabilities").validate(caps.to_dict())
        self.assertEqual(TaskAdapterCapabilities.from_dict(caps.to_dict()), caps)

        tid = task_identity(
            project_identity=TEST_PROJECT_ID,
            work_id="TASK-001",
            milestone_id="1.5.0",
            generation=1,
        ).uri
        record = TaskRecord(
            task_identity=tid,
            project_identity=TEST_PROJECT_ID,
            work_id="TASK-001",
            title="Implement task queue",
            roadmap_path="docs/roadmap/active-work.md",
            roadmap_anchor="task-001-implement-task-queue",
            roadmap_state=TaskRoadmapState.OPEN,
            milestone_id="1.5.0",
            generation=1,
            claim_generation=0,
            state=TaskState.IN_PROGRESS,
            owner=actor,
            claim_token="claim-xyz",
            claimed_at="2026-12-10T12:05:00Z",
            last_updated_at="2026-12-10T12:05:00Z",
            last_meaningful_action_at="2026-12-10T12:05:00Z",
            checkpoint=checkpoint,
            source_reference=source,
            stale_warning=False,
            reclaim_eligible=False,
            freshness_status=TaskFreshnessStatus.FRESH,
        )
        _validator_for("task_record").validate(record.to_dict())
        self.assertEqual(TaskRecord.from_dict(record.to_dict()), record)

        ledger = TaskLedger(
            project_identity=TEST_PROJECT_ID,
            current_milestone="1.5.0",
            events=(event,),
        )
        _validator_for("ledger").validate(ledger.to_dict())
        self.assertEqual(TaskLedger.from_dict(ledger.to_dict()), ledger)

        queue = TaskQueueView(
            project_identity=TEST_PROJECT_ID,
            roadmap_path="docs/roadmap/active-work.md",
            current_milestone="1.5.0",
            observed_at="2026-12-10T12:06:00Z",
            actor_id="agent-alpha",
            own_in_progress=(record,),
            ready_unclaimed=(),
            other_in_progress=(),
            stale_warnings=(),
            reclaim_eligible=(),
            backlog_count=1,
            completed_count=0,
        )
        _validator_for("queue_view").validate(queue.to_dict())

    def test_fail_closed_capability_and_timestamp_invariants(self) -> None:
        with self.assertRaises(ValueError):
            TaskAdapterCapabilities(
                adapter_id="unsafe-adapter",
                provider="custom",
                version="1",
                observable_revisions=False,
                provider_timestamps=False,
                provider_event_order=False,
                milestones=False,
                logical_actor_distinction=False,
                visible_assignment=False,
                read_back_verification=False,
                conditional_update=False,
                can_authorize_work=True,
            )

        actor = TaskActor(actor_id="human-1", actor_kind=TaskActorKind.HUMAN)
        with self.assertRaises(ValueError):
            TaskEvent(
                event_id="evt-bad-time",
                event_kind=TaskEventKind.TASK_PROMOTED,
                occurred_at="2026-12-10T12:00:00",  # missing timezone offset
                timestamp_source=TaskTimestampSource.LOCAL_CLOCK,
                project_identity=TEST_PROJECT_ID,
                work_id="TASK-001",
                milestone_id="1.5.0",
                generation=1,
                claim_generation=0,
                actor=actor,
            )

        # Uncertain timestamp allows occurred_at=None.
        uncertain_event = TaskEvent(
            event_id="evt-uncertain",
            event_kind=TaskEventKind.CHECKPOINT_RECORDED,
            occurred_at=None,
            timestamp_source=TaskTimestampSource.UNCERTAIN,
            project_identity=TEST_PROJECT_ID,
            work_id="TASK-001",
            milestone_id="1.5.0",
            generation=1,
            claim_generation=0,
            actor=actor,
        )
        self.assertIsNone(uncertain_event.occurred_at)

    def test_adapter_registry_rejects_duplicates_and_unknown_ids(self) -> None:
        class _DummyAdapter:
            def capabilities(self) -> TaskAdapterCapabilities:
                return TaskAdapterCapabilities(
                    adapter_id="custom-skill-adapter",
                    provider="custom-tracker",
                    version="1",
                    observable_revisions=True,
                    provider_timestamps=True,
                    provider_event_order=True,
                    milestones=False,
                    logical_actor_distinction=True,
                    visible_assignment=False,
                    read_back_verification=True,
                    conditional_update=False,
                    can_authorize_work=True,
                )

            def list_issues(self) -> tuple[ExternalIssueRecord, ...]:
                return ()

            def read_events(
                self, *, work_id=None, source_reference=None
            ) -> tuple[TaskEvent, ...]:
                return ()

            def append_event(
                self, event: TaskEvent, *, source_reference=None
            ) -> TaskEvent:
                return event

            def sync_milestone(self, source_reference, milestone_id) -> None:
                return None

            def sync_assignee(self, source_reference, actor) -> None:
                return None

        registry = TaskAdapterRegistry()
        adapter = _DummyAdapter()
        caps = registry.register(adapter)
        self.assertEqual(caps.adapter_id, "custom-skill-adapter")
        self.assertIs(registry.get("custom-skill-adapter"), adapter)
        with self.assertRaises(TaskAdapterRegistryError) as dup:
            registry.register(adapter)
        self.assertEqual(dup.exception.code, "task.adapter_duplicate")
        with self.assertRaises(TaskAdapterRegistryError) as missing:
            registry.get("nonexistent")
        self.assertEqual(missing.exception.code, "task.adapter_not_found")
