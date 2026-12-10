"""Deterministic active-work record and close transformations."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .roadmap_dependencies import validate_roadmap_dependencies, visible_roadmap

_ID = re.compile(r"^[A-Z][A-Z0-9-]{2,63}$")


class RoadmapWorkError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class RoadmapWorkRecord:
    work_id: str
    title: str
    priority: str
    owner: str
    direction: str
    conclusion: str
    dependencies: tuple[str, ...]
    implementation: tuple[str, ...]
    evidence: tuple[str, ...]
    completion_prerequisites: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if _ID.fullmatch(self.work_id) is None:
            raise RoadmapWorkError("roadmap_work.id_invalid", "work ID is invalid")
        values = (
            self.title,
            self.priority,
            self.owner,
            self.direction,
            self.conclusion,
            *self.dependencies,
            *self.implementation,
            *self.evidence,
            *self.completion_prerequisites,
        )
        if any(not value.strip() or "\n" in value for value in values):
            raise RoadmapWorkError(
                "roadmap_work.field_invalid", "work fields must be non-empty lines"
            )
        if not self.implementation or not self.evidence:
            raise RoadmapWorkError(
                "roadmap_work.checklist_required",
                "implementation and evidence checklists are required",
            )


def record_work(content: str, record: RoadmapWorkRecord) -> str:
    if re.search(
        rf"^### \[[ x~]\] {re.escape(record.work_id)}(?=\s|$)",
        visible_roadmap(content),
        re.M,
    ):
        raise RoadmapWorkError(
            "roadmap_work.duplicate", f"work item already exists: {record.work_id}"
        )
    dependencies = ", ".join(record.dependencies) if record.dependencies else "none"
    lines = [
        f"### [ ] {record.work_id} — {record.title}",
        "",
        f"- **Priority:** {record.priority}",
        f"- **Owner:** {record.owner}",
        f"- **Direction:** {record.direction}",
        f"- **Conclusion:** {record.conclusion}",
        f"- **Depends on:** {dependencies}",
        "- **Completion prerequisites:** "
        + (", ".join(record.completion_prerequisites) or "none"),
        "- **Implementation:**",
        *(f"  - [ ] {item}" for item in record.implementation),
        "- **Evidence:**",
        *(f"  - [ ] {item}" for item in record.evidence),
        "",
    ]
    updated = content.rstrip() + "\n\n" + "\n".join(lines)
    validate_roadmap_dependencies(updated)
    return updated


def close_work(content: str, work_id: str) -> str:
    validate_roadmap_dependencies(content)
    if _ID.fullmatch(work_id) is None:
        raise RoadmapWorkError("roadmap_work.id_invalid", "work ID is invalid")
    visible = visible_roadmap(content)
    heading = re.compile(
        rf"^### \[(?P<state>[ ~x])\] {re.escape(work_id)}(?=\s|$).*$", re.M
    )
    matches = list(heading.finditer(visible))
    if not matches:
        raise RoadmapWorkError("roadmap_work.not_found", "work item does not exist")
    if len(matches) > 1:
        raise RoadmapWorkError(
            "roadmap_work.duplicate", f"work item already exists: {work_id}"
        )
    match = matches[0]
    if match.group("state") == "x":
        return content
    next_heading = re.search(r"^### \[[ x~]\] ", visible[match.end() :], re.M)
    end = (
        match.end() + next_heading.start() if next_heading is not None else len(visible)
    )
    section = visible[match.end() : end]
    if re.search(r"^\s+- \[[ ~]\] ", section, re.M):
        raise RoadmapWorkError(
            "roadmap_work.incomplete", "work item has unchecked implementation/evidence"
        )
    line_index = visible.count("\n", 0, match.start())
    lines = content.splitlines(keepends=True)
    original = lines[line_index]
    if re.match(rf"^### \[[ ~]\] {re.escape(work_id)}(?=\s|$)", original) is None:
        raise RoadmapWorkError("roadmap_work.not_found", "work item does not exist")
    lines[line_index] = re.sub(r"^### \[[ ~]\]", "### [x]", original, count=1)
    return "".join(lines)


__all__ = ["RoadmapWorkError", "RoadmapWorkRecord", "close_work", "record_work"]
