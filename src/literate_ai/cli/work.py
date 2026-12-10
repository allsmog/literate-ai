"""Roadmap work-item CLI adapter."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from literate_ai.adapters.roadmap_dependencies import require_project_roadmap_acyclic
from literate_ai.application.roadmap_dependencies import RoadmapDependencyError
from literate_ai.application.roadmap_paths import RoadmapPaths
from literate_ai.application.roadmap_work import (
    RoadmapWorkError,
    RoadmapWorkRecord,
    close_work,
    record_work,
)
from literate_ai.projects import ProjectConfigurationStore

from .errors import CliFailure


def _framework_directory(project: Any) -> str | None:
    definition = getattr(project, "definition", None)
    if definition is None:
        return None
    return getattr(definition, "framework_directory", None)


def _reject_redirected_queue(root: Path, path: Path) -> None:
    current = path
    while True:
        if current.is_symlink():
            raise CliFailure(
                "roadmap_work.queue_redirected",
                "work queue path must not be a symlink",
            )
        if current != root and (current / ".git").exists():
            raise CliFailure(
                "roadmap_work.nested_repository",
                "work queue must not cross an independent nested repository",
            )
        if current == root or current.parent == current:
            return
        current = current.parent


def work_queue(project: Any) -> tuple[str, Path]:
    """Bind record/close to the selected framework queue.

    A contained profile never falls back to the host backlog. Canonical projects
    keep the root queue.
    """

    framework = _framework_directory(project)
    relative = RoadmapPaths.for_framework(framework).queue
    path = project.root / relative
    _reject_redirected_queue(project.root, path)
    if framework is not None and (path.is_symlink() or not path.is_file()):
        raise CliFailure(
            "roadmap_work.framework_queue_missing",
            "contained framework work queue is not available",
        )
    return relative, path


def work_from_args(args: Any) -> tuple[dict[str, object], int]:
    project = ProjectConfigurationStore.discover(Path(args.project))
    if project is None:
        raise CliFailure("project.not_found", "no Literate AI project was found")
    relative, path = work_queue(project)
    framework = _framework_directory(project)
    try:
        content = path.read_text(encoding="utf-8")
        if args.work_command == "record":
            updated = record_work(
                content,
                RoadmapWorkRecord(
                    args.work_id,
                    args.title,
                    args.priority,
                    args.owner,
                    args.direction,
                    args.conclusion,
                    tuple(args.depends_on),
                    tuple(args.implementation),
                    tuple(args.evidence),
                    tuple(getattr(args, "completion_prerequisite", ())),
                ),
            )
        else:
            updated = close_work(content, args.work_id)
        require_project_roadmap_acyclic(
            project.root,
            {relative: updated.encode("utf-8")},
            framework_directory=framework,
        )
        if updated != content:
            staging = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            staging.write_text(updated, encoding="utf-8", newline="\n")
            os.replace(staging, path)
    except (OSError, UnicodeError, RoadmapWorkError, RoadmapDependencyError) as exc:
        raise CliFailure(
            getattr(exc, "code", "roadmap_work.write_failed"),
            getattr(exc, "message", str(exc)),
        ) from exc
    return {
        "schema": "literate-ai/roadmap-work-result@1",
        "operation": args.work_command,
        "work_id": args.work_id,
        "path": path.relative_to(project.root).as_posix(),
        "changed": updated != content,
    }, 0


__all__ = ["work_from_args"]
