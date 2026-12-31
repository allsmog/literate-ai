"""Read-only acknowledged proposals for an unpublished direction stage.

Only a byte prefix of the exact currently reconstructed canonical journal can
be completed. No saved stage content restores an owner or selects source facts.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .retained_layout_recovery import _RECORD_BYTES, _private_directory, _read_file
from .retained_layout_source_recovery_direction import (
    _direction_journal_document,
    source_recovery_direction_stage_path,
)
from .retained_layout_source_recovery_direction_plan import (
    SourceRecoveryDirectionPlan,
    plan_source_recovery_direction,
    require_current_source_recovery_direction_plan,
)
from .retained_layout_source_recovery_history import source_recovery_successor_path
from .retained_layout_source_recovery_journal import read_source_recovery_journal
from .retained_layout_source_reservation import read_source_placement_reservation
from .retained_project_inputs import _directory_access, _root

_SCHEMA = "literate-ai/source-direction-stage-recovery-plan@1"


@dataclass(frozen=True, slots=True)
class SourceDirectionStageRecoveryPlan:
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _stage_plan_document(
    root,
    direction_plan,
    stage_path,
    physical,
    prefix_identity,
    prefix_bytes,
    journal_path,
    journal_identity,
    journal_bytes,
):
    return {
        "schema": _SCHEMA,
        "project_root": str(root),
        "direction_plan_identity": direction_plan.identity,
        "direction_plan": direction_plan.to_dict(),
        "stage_path": str(stage_path),
        "stage_physical": physical,
        "stage_identity": prefix_identity,
        "prefix_bytes": prefix_bytes,
        "journal_path": str(journal_path),
        "journal_identity": journal_identity,
        "journal_bytes": journal_bytes,
        "append_bytes": journal_bytes - prefix_bytes,
        "acknowledgement_required": True,
        "execution_authorized": False,
        "qualified": False,
    }


def _read_stage(parent, name):
    raw, physical = _read_file(parent, name, _RECORD_BYTES)
    if physical[7] != os.getuid() or stat.S_IMODE(physical[2]) != 0o600:
        raise ValueError("Source direction stage ownership or mode differs")
    return raw, physical


def plan_source_direction_stage_recovery(
    project_root: Path, journal, *, direction: str
):
    """Observe an exact prefix and proposed append without taking leases or writing."""
    if os.name == "nt":
        raise ValueError("Source direction stage recovery requires POSIX")
    root = _root(Path(project_root))
    direction_plan = plan_source_recovery_direction(root, journal, direction=direction)
    previous = direction_plan.to_dict()
    reservation = read_source_placement_reservation(
        root,
        Path(previous["reservation_path"]),
        expected_identity=previous["reservation_identity"],
    )
    path = source_recovery_direction_stage_path(journal)
    store_node = _private_directory(path.parent)
    with _directory_access(path.parent) as access:
        parent = access.directory(())[0]
        prefix, physical = _read_stage(parent, path.name)
        complete = canonical_json_bytes(
            _direction_journal_document(
                root, reservation, journal, direction_plan, store_node, physical[:3]
            )
        )
        if len(complete) > _RECORD_BYTES or not complete.startswith(prefix):
            raise ValueError(
                "Source direction stage is not the exact current journal prefix"
            )
        document = _stage_plan_document(
            root,
            direction_plan,
            path,
            encode_stat_stamp(physical),
            "sha256:" + hashlib.sha256(prefix).hexdigest(),
            len(prefix),
            source_recovery_successor_path(journal),
            "sha256:" + hashlib.sha256(complete).hexdigest(),
            len(complete),
        )
        raw = canonical_json_bytes(document)
        if len(raw) > _RECORD_BYTES:
            raise ValueError("Source direction stage recovery plan exceeds its bound")
        if _read_stage(parent, path.name) != (prefix, physical):
            raise ValueError("Source direction stage changed during planning")
        require_current_source_recovery_direction_plan(
            root, direction_plan, expected_identity=direction_plan.identity
        )
        if _read_stage(parent, path.name) != (prefix, physical):
            raise ValueError("Source direction stage changed during closing")
        access.require_current()
    return SourceDirectionStageRecoveryPlan(canonical_identity(document).uri, raw)


def stage_recovery_direction_plan(plan):
    document = plan.to_dict()
    return SourceRecoveryDirectionPlan(
        document["direction_plan_identity"],
        canonical_json_bytes(document["direction_plan"]),
    )


def require_current_source_direction_stage_plan(
    project_root: Path, plan, *, expected_identity: str
):
    """Rebuild every field from current authority; a decoded plan grants no custody."""
    if type(plan) is not SourceDirectionStageRecoveryPlan:
        raise TypeError("Typed source direction stage recovery plan required")
    if (
        not isinstance(plan.canonical_bytes, bytes)
        or len(plan.canonical_bytes) > _RECORD_BYTES
    ):
        raise ValueError(
            "Source direction stage recovery plan bytes exceed their bound"
        )
    ContentIdentity.parse_uri(expected_identity)
    document = plan.to_dict()
    if (
        not isinstance(document, dict)
        or set(document)
        != {
            "schema",
            "project_root",
            "direction_plan_identity",
            "direction_plan",
            "stage_path",
            "stage_physical",
            "stage_identity",
            "prefix_bytes",
            "journal_path",
            "journal_identity",
            "journal_bytes",
            "append_bytes",
            "acknowledgement_required",
            "execution_authorized",
            "qualified",
        }
        or document["schema"] != _SCHEMA
        or canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_identity
    ):
        raise ValueError("Source direction stage recovery plan identity differs")
    root = _root(Path(project_root))
    if document["project_root"] != str(root):
        raise ValueError("Source direction stage recovery project differs")
    direction_plan = stage_recovery_direction_plan(plan)
    require_current_source_recovery_direction_plan(
        root, direction_plan, expected_identity=direction_plan.identity
    )
    previous = direction_plan.to_dict()
    journal = read_source_recovery_journal(
        Path(previous["journal_path"]),
        project_root=root,
        reservation_path=Path(previous["reservation_path"]),
        expected_reservation_identity=previous["reservation_identity"],
        expected_identity=previous["journal_identity"],
    )
    if (
        plan_source_direction_stage_recovery(
            root, journal, direction=previous["direction"]
        )
        != plan
    ):
        raise ValueError("Source direction stage recovery plan is stale")
