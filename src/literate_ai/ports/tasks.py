"""Provider-neutral ports for roadmap-backed project task backends (ADR 0083)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from literate_ai.contracts.project_tasks import (
    TaskActor,
    TaskAdapterCapabilities,
    TaskEvent,
    TaskSourceReference,
)


@dataclass(frozen=True, slots=True)
class ExternalIssueRecord:
    """Provider-neutral issue intake snapshot prior to roadmap activation."""

    source_reference: TaskSourceReference
    title: str
    description: str = ""
    state: str = "open"
    created_at: str | None = None
    updated_at: str | None = None


@runtime_checkable
class TaskBackendAdapter(Protocol):
    """Declared, versioned task-backend boundary for built-in and derived adapters."""

    def capabilities(self) -> TaskAdapterCapabilities:
        """Declare revision, event/time, milestone, actor, and read-back support."""

    def list_issues(self) -> tuple[ExternalIssueRecord, ...]:
        """Return observed external issues for intake without mutating them."""

    def read_events(
        self,
        *,
        work_id: str | None = None,
        source_reference: TaskSourceReference | None = None,
    ) -> tuple[TaskEvent, ...]:
        """Read back persisted task events for verification and race resolution."""

    def append_event(
        self,
        event: TaskEvent,
        *,
        source_reference: TaskSourceReference | None = None,
    ) -> TaskEvent:
        """Append one uniquely identified task event and return the persisted copy."""

    def sync_milestone(
        self,
        source_reference: TaskSourceReference,
        milestone_id: str,
    ) -> None:
        """Synchronize an explicit task milestone to its issue when supported."""

    def sync_assignee(
        self,
        source_reference: TaskSourceReference,
        actor: TaskActor | None,
    ) -> None:
        """Reflect the winning owner in visible assignment when supported."""


class TaskAdapterRegistryError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class TaskAdapterRegistry:
    """Explicit registry for declared derived-project or skill task adapters.

    No external vendor clients are discovered implicitly; each adapter must declare
    valid versioned capabilities before registration.
    """

    def __init__(self) -> None:
        self._adapters: dict[str, TaskBackendAdapter] = {}

    def register(self, adapter: TaskBackendAdapter) -> TaskAdapterCapabilities:
        if not isinstance(adapter, TaskBackendAdapter):
            raise TaskAdapterRegistryError(
                "task.adapter_invalid",
                "task adapter must implement TaskBackendAdapter",
            )
        caps = adapter.capabilities()
        if not isinstance(caps, TaskAdapterCapabilities):
            raise TaskAdapterRegistryError(
                "task.adapter_capabilities_invalid",
                "task adapter capabilities() must return TaskAdapterCapabilities",
            )
        if caps.adapter_id in self._adapters:
            raise TaskAdapterRegistryError(
                "task.adapter_duplicate",
                f"task adapter is already registered: {caps.adapter_id}",
            )
        self._adapters[caps.adapter_id] = adapter
        return caps

    def get(self, adapter_id: str) -> TaskBackendAdapter:
        adapter = self._adapters.get(adapter_id)
        if adapter is None:
            raise TaskAdapterRegistryError(
                "task.adapter_not_found",
                f"task adapter is not registered: {adapter_id}",
            )
        return adapter

    def registered_capabilities(self) -> tuple[TaskAdapterCapabilities, ...]:
        return tuple(
            self._adapters[key].capabilities() for key in sorted(self._adapters)
        )


__all__ = [
    "ExternalIssueRecord",
    "TaskAdapterRegistry",
    "TaskAdapterRegistryError",
    "TaskBackendAdapter",
]
