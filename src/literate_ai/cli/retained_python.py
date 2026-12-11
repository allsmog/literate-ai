"""Explicit retained-Python library bridge CLI commands."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from literate_ai.adapters.lifecycle_lock import project_lifecycle_lock
from literate_ai.adapters.retained_python_authority import RetainedPythonBridgeError
from literate_ai.adapters.retained_python_execution import (
    admit_retained_python_bridge,
    check_retained_python_bridge,
    materialize_retained_python_bridge,
    retire_retained_python_source,
)
from literate_ai.contracts import ContentIdentity
from literate_ai.projects import ProjectError, load_project

from .errors import CliFailure


def _optional_path(value: str | None) -> Path | None:
    return None if value is None else Path(value)


def retained_python_from_args(args: Any) -> dict[str, object]:
    """Dispatch ``litai project retained-python <check|materialize|admit|retire>``."""

    try:
        project = load_project(Path(args.project))
    except (ProjectError, OSError, ValueError) as exc:
        raise CliFailure(
            getattr(exc, "code", "project.load_failed"),
            str(exc),
        ) from exc

    common: dict[str, Any] = {
        "binding_path": _optional_path(getattr(args, "binding", None)),
        "workspace_plan_path": _optional_path(getattr(args, "plan", None)),
        "qualification_archive_path": _optional_path(getattr(args, "archive", None)),
        "https_base_url": getattr(args, "archive_https", None),
        "https_token_env": getattr(args, "archive_token_env", None),
        "offline": True if getattr(args, "offline", False) else None,
    }

    subcommand = args.retained_python_command
    try:
        if subcommand == "check":
            return check_retained_python_bridge(project, **common)
        if subcommand == "materialize":
            return materialize_retained_python_bridge(
                project,
                destination_root=Path(args.destination),
                **common,
            )
        if subcommand == "admit":
            retirement_id = (
                ContentIdentity.parse_uri(args.source_retirement_identity)
                if getattr(args, "source_retirement_identity", None)
                else None
            )
            receipt = admit_retained_python_bridge(
                project,
                allow_host_execution=bool(args.allow_host_execution),
                prospective=bool(args.prospective),
                acknowledge_source_retirement=bool(args.acknowledge_source_retirement),
                delta_blobs_dir=_optional_path(getattr(args, "delta_blobs_dir", None)),
                source_retirement_identity=retirement_id,
                receipt_output_path=_optional_path(getattr(args, "receipt_out", None)),
                python_executable=getattr(args, "python", None),
                timeout_seconds=int(args.timeout_seconds),
                **common,
            )
            return {
                "schema": "literate-ai/retained-python-admit-result@1",
                "state": "qualified",
                "receipt_identity": receipt.identity.uri,
                "receipt": receipt.to_dict(),
            }
        if subcommand == "retire":
            with project_lifecycle_lock(
                project.root, operation="retained-python.retire"
            ):
                return retire_retained_python_source(
                    project,
                    retirement_plan_path=Path(args.retirement),
                    prospective_receipt_path=Path(args.prospective_receipt),
                    acknowledge_source_retirement=bool(
                        args.acknowledge_source_retirement
                    ),
                    delta_blobs_dir=_optional_path(
                        getattr(args, "delta_blobs_dir", None)
                    ),
                    persist_binding_into_project=bool(
                        getattr(args, "persist_binding", False)
                    ),
                    **common,
                )
    except RetainedPythonBridgeError as exc:
        raise CliFailure(exc.code, exc.message) from exc
    except (OSError, ValueError, TypeError) as exc:
        raise CliFailure("retained_python.failed", str(exc)) from exc

    raise CliFailure(
        "retained_python.command_unknown",
        f"unsupported retained-python subcommand: {subcommand!r}",
    )
