"""Fresh read-only finish/rollback plans for an interrupted initial source move.

Neither a plan nor a saved observation acquires leases or authorizes recovery.
Execution must separately persist a causal direction journal before effects.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .retained_layout_recovery import _RECORD_BYTES
from .retained_layout_source_observation import observe_source_placement
from .retained_layout_source_reservation import (
    StoredSourcePlacementReservation,
    read_source_placement_reservation,
)
from .retained_project_inputs import _root

_SCHEMA = "literate-ai/initial-source-recovery-plan@1"


@dataclass(frozen=True, slots=True)
class InitialSourceRecoveryPlan:
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _recovery_document(root, reservation, observation, direction):
    """One deterministic geometry projection for live and historical plans."""
    observed = observation.to_dict()
    record = reservation.to_dict()
    geometry = reservation.plan.to_dict()["geometry"]
    count = observed["moved_count"]
    forest = record["forest"]
    steps = []

    def step(operation, source_scope, source, target_scope, target):
        steps.append(
            {
                "operation": operation,
                "source_scope": source_scope,
                "source": source,
                "target_scope": target_scope,
                "target": target,
            }
        )

    if direction == "finish":
        if forest is not None and not observed["forest_published"]:
            step("publish-forest", "reservation", "forest", "project", forest["target"])
        for move in geometry["moves"][count:]:
            step(
                "finish-source-move",
                "project",
                move["source"],
                "project",
                move["target"],
            )
    else:
        for move in reversed(geometry["moves"][:count]):
            step(
                "return-source-move",
                "project",
                move["target"],
                "project",
                move["source"],
            )
        if forest is not None and observed["forest_published"]:
            step("return-forest", "project", forest["target"], "reservation", "forest")
    document = {
        "schema": _SCHEMA,
        "project_root": str(root),
        "reservation_path": str(reservation.path),
        "reservation_identity": reservation.identity,
        "source_plan_identity": reservation.plan.identity,
        "observation_identity": observation.identity,
        "direction": direction,
        "initial_moved_count": count,
        "initial_forest_published": observed["forest_published"],
        "steps": steps,
        "acknowledgement_required": True,
        "live_custody_checked": False,
        "execution_authorized": False,
        "causal_journal_required_before_effects": True,
        "metadata_rollback_included": False,
        "qualified": False,
    }
    return document


def plan_initial_source_recovery(
    project_root: Path,
    reservation: StoredSourcePlacementReservation,
    *,
    direction: str,
) -> InitialSourceRecoveryPlan:
    """Bind one explicit direction to a complete current forward-prefix check.

    Returned entries require a future causal-journal observer; this initial plan
    deliberately cannot reinterpret an earlier rollback as a fresh forward run.
    Source rollback does not remove metadata or claim full adoption rollback.
    """
    if direction not in ("finish", "rollback"):
        raise ValueError("Source recovery requires explicit finish or rollback")
    if type(reservation) is not StoredSourcePlacementReservation:
        raise TypeError("Typed source reservation required")
    root = _root(Path(project_root))
    observation = observe_source_placement(root, reservation)
    document = _recovery_document(root, reservation, observation, direction)
    raw = canonical_json_bytes(document)
    if len(raw) > _RECORD_BYTES:
        raise ValueError("Source recovery plan exceeds its record bound")
    # Bracket all planning with the same exact complete observation. An earlier
    # valid prefix or immutable reservation alone cannot hide intervening edits.
    if observe_source_placement(root, reservation) != observation:
        raise ValueError("Source recovery changed during planning")
    return InitialSourceRecoveryPlan(canonical_identity(document).uri, raw)


def require_current_initial_source_recovery_plan(
    project_root: Path,
    plan: InitialSourceRecoveryPlan,
    *,
    expected_identity: str,
) -> None:
    """Reopen and compare current inputs; never recreate a recovery owner."""
    if type(plan) is not InitialSourceRecoveryPlan:
        raise TypeError("Typed initial source recovery plan required")
    if (
        not isinstance(plan.canonical_bytes, bytes)
        or len(plan.canonical_bytes) > _RECORD_BYTES
    ):
        raise ValueError("Source recovery plan bytes exceed their bound")
    ContentIdentity.parse_uri(expected_identity)
    document = plan.to_dict()
    if (
        not isinstance(document, dict)
        or set(document)
        != {
            "schema",
            "project_root",
            "reservation_path",
            "reservation_identity",
            "source_plan_identity",
            "observation_identity",
            "direction",
            "initial_moved_count",
            "initial_forest_published",
            "steps",
            "acknowledgement_required",
            "live_custody_checked",
            "execution_authorized",
            "causal_journal_required_before_effects",
            "metadata_rollback_included",
            "qualified",
        }
        or canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_identity
        or document.get("schema") != _SCHEMA
    ):
        raise ValueError("Source recovery plan identity differs")
    root = _root(Path(project_root))
    if document.get("project_root") != str(root):
        raise ValueError("Source recovery plan project differs")
    reservation = read_source_placement_reservation(
        root,
        Path(document["reservation_path"]),
        expected_identity=document["reservation_identity"],
    )
    current = plan_initial_source_recovery(
        root, reservation, direction=document["direction"]
    )
    if current != plan:
        raise ValueError("Source recovery plan is stale")
