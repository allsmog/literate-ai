"""Read-only direction renewal plans rooted in a current causal journal.

This is a proposal only. Publishing bounded causal history and acquiring fresh
acknowledged execution custody remain separate; no saved plan grants effects.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .retained_layout_recovery import _RECORD_BYTES
from .retained_layout_source_recovery_journal import (
    StoredSourceRecoveryJournal,
    read_source_recovery_journal,
)
from .retained_layout_source_recovery_observation import observe_source_recovery
from .retained_layout_source_recovery_plan import _recovery_document
from .retained_layout_source_reservation import read_source_placement_reservation
from .retained_project_inputs import _root

_SCHEMA = "literate-ai/source-recovery-direction-plan@1"


@dataclass(frozen=True, slots=True)
class SourceRecoveryDirectionPlan:
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _direction_document(
    root,
    reservation,
    journal_path,
    journal_identity,
    journal_physical,
    observation,
    direction,
):
    reviewed = _recovery_document(root, reservation, observation, direction)
    return {
        "schema": _SCHEMA,
        "project_root": str(root),
        "journal_path": str(journal_path),
        "journal_identity": journal_identity,
        "journal_physical": journal_physical,
        "reservation_path": str(reservation.path),
        "reservation_identity": reservation.identity,
        "predecessor_progress": observation.to_dict()["progress"],
        "predecessor_observation_identity": observation.identity,
        "predecessor_observation": observation.to_dict(),
        "direction": direction,
        "reviewed_plan_identity": canonical_identity(reviewed).uri,
        "reviewed_plan": reviewed,
        "acknowledgement_required": True,
        "causal_history_required_before_effects": True,
        "live_custody_checked": False,
        "execution_authorized": False,
        "qualified": False,
    }


def plan_source_recovery_direction(
    project_root: Path, journal: StoredSourceRecoveryJournal, *, direction: str
) -> SourceRecoveryDirectionPlan:
    """Propose the opposite direction from an exact causally validated frontier."""
    if type(journal) is not StoredSourceRecoveryJournal:
        raise TypeError("Typed source recovery journal required")
    if direction not in ("finish", "rollback"):
        raise ValueError("Source recovery requires explicit finish or rollback")
    root = _root(Path(project_root))
    observation = observe_source_recovery(root, journal)
    from .retained_layout_source_recovery_history import (
        source_recovery_history_references,
    )

    source_recovery_history_references(journal)
    previous = journal.to_dict()
    if direction == previous["reviewed_plan"]["direction"]:
        raise ValueError("Unchanged source recovery direction requires resume")
    reservation = read_source_placement_reservation(
        root,
        Path(previous["reservation_path"]),
        expected_identity=previous["reservation_identity"],
    )
    # Use the journal-aware observation, never the original forward-only
    # observer: earlier legitimate rollback effects have changed physical frames.
    document = _direction_document(
        root,
        reservation,
        journal.path,
        journal.identity,
        encode_stat_stamp(journal.physical),
        observation,
        direction,
    )
    raw = canonical_json_bytes(document)
    if len(raw) > _RECORD_BYTES:
        raise ValueError("Source recovery direction plan exceeds its record bound")
    if observe_source_recovery(root, journal) != observation:
        raise ValueError("Source recovery changed during direction planning")
    return SourceRecoveryDirectionPlan(canonical_identity(document).uri, raw)


def require_current_source_recovery_direction_plan(
    project_root: Path, plan: SourceRecoveryDirectionPlan, *, expected_identity: str
) -> None:
    """Recompute the entire proposal; rehashed assertions cannot grant authority."""
    if type(plan) is not SourceRecoveryDirectionPlan:
        raise TypeError("Typed source recovery direction plan required")
    if (
        not isinstance(plan.canonical_bytes, bytes)
        or len(plan.canonical_bytes) > _RECORD_BYTES
    ):
        raise ValueError("Source recovery direction plan bytes exceed their bound")
    ContentIdentity.parse_uri(expected_identity)
    document = plan.to_dict()
    if (
        not isinstance(document, dict)
        or set(document)
        != {
            "schema",
            "project_root",
            "journal_path",
            "journal_identity",
            "journal_physical",
            "reservation_path",
            "reservation_identity",
            "predecessor_progress",
            "predecessor_observation_identity",
            "predecessor_observation",
            "direction",
            "reviewed_plan_identity",
            "reviewed_plan",
            "acknowledgement_required",
            "causal_history_required_before_effects",
            "live_custody_checked",
            "execution_authorized",
            "qualified",
        }
        or document.get("schema") != _SCHEMA
        or canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_identity
    ):
        raise ValueError("Source recovery direction plan identity differs")
    root = _root(Path(project_root))
    if document.get("project_root") != str(root):
        raise ValueError("Source recovery direction plan project differs")
    journal = read_source_recovery_journal(
        Path(document["journal_path"]),
        project_root=root,
        reservation_path=Path(document["reservation_path"]),
        expected_reservation_identity=document["reservation_identity"],
        expected_identity=document["journal_identity"],
    )
    if (
        plan_source_recovery_direction(root, journal, direction=document["direction"])
        != plan
    ):
        raise ValueError("Source recovery direction plan is stale")
