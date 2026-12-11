"""Reobserve completed placement across source and runtime producer records.

This reader restores passive facts only. Recovery journal references are explicit;
an old success or an arbitrary physical tree cannot become a current live owner.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes

from .retained_layout_placement_plan import (
    InitialLayoutPlacementPlan,
    _require_placement_source_custody,
)
from .retained_layout_placement_review import read_initial_layout_placement_plan
from .retained_layout_recovery import read_layout_recovery_intent
from .retained_layout_runtime_action import read_initial_runtime_publication
from .retained_layout_runtime_handoff import read_initial_runtime_origin
from .retained_layout_source_observation import observe_source_placement
from .retained_layout_source_recovery_journal import (
    _journal_path,
    read_source_recovery_journal,
)
from .retained_layout_source_recovery_observation import observe_source_recovery
from .retained_layout_source_reservation import read_source_placement_reservation
from .retained_project_inputs import _root


@dataclass(frozen=True, slots=True)
class InitialLayoutPlacementResult:
    """Passive phase references; readers must revalidate before current use."""

    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def observe_initial_layout_placement(
    project_root,
    *,
    plan,
    reservation_path,
    expected_reservation_identity,
    runtime_publication_path,
    expected_runtime_publication_identity,
    expected_runtime_observation_identity,
    source_journal=None,
):
    """Validate a current complete initial placement or its explicit finish journal."""
    if type(plan) is not InitialLayoutPlacementPlan:
        raise TypeError("Typed initial placement plan required")
    reviewed = plan.to_dict()
    if (
        canonical_json_bytes(reviewed) != plan.canonical_bytes
        or canonical_identity(reviewed).uri != plan.identity
    ):
        raise ValueError("Initial placement review identity differs")
    root = _root(Path(project_root))
    if (
        read_initial_layout_placement_plan(
            reviewed["recovery_root"], expected_identity=plan.identity
        )
        != plan
    ):
        raise ValueError("Persisted placement review differs")
    reservation = read_source_placement_reservation(
        root,
        Path(reservation_path),
        expected_identity=expected_reservation_identity,
    )
    source = reservation.plan.to_dict()
    _require_placement_source_custody(reviewed, source)
    intent = read_layout_recovery_intent(
        Path(source["intent_path"]),
        project_root=root,
        expected_identity=source["intent_identity"],
    )
    metadata = [
        {key: row[key] for key in ("path", "mode", "size", "sha256")}
        for row in intent.to_dict()["metadata"]
    ]
    publication = read_initial_runtime_publication(
        Path(runtime_publication_path),
        project_root=root,
        expected_identity=expected_runtime_publication_identity,
    )
    runtime = publication.to_dict()
    if (
        reviewed["project_root"] != str(root)
        or reviewed["recovery_root"] != str(publication.path.parent)
        or source["reviewed_initial_plan_identity"] != plan.identity
        or source["geometry"] != reviewed["geometry"]
        or source["layout_identity"] != reviewed["layout_identity"]
        or metadata != reviewed["metadata"]
        or runtime["reviewed_plan_identity"] != plan.identity
        or canonical_json_bytes(runtime["source"])
        != canonical_json_bytes(reviewed["source"])
        or source["original_observation_identity"]
        != reviewed["source"]["observation_identity"]
    ):
        raise ValueError("Placement source and runtime producer lineage differs")

    def observe_source():
        if source_journal is None:
            if os.path.lexists(_journal_path(reservation)):
                raise ValueError(
                    "Placement requires the explicit current source journal"
                )
            return observe_source_placement(root, reservation)
        saved = read_source_recovery_journal(
            source_journal.path,
            project_root=root,
            reservation_path=reservation.path,
            expected_reservation_identity=reservation.identity,
            expected_identity=source_journal.identity,
        )
        if (
            saved != source_journal
            or saved.to_dict()["reviewed_plan"]["direction"] != "finish"
        ):
            raise ValueError("Placement requires an exact source-finish journal")
        return observe_source_recovery(root, saved)

    complete = observe_source()
    if not complete.to_dict()["complete"]:
        raise ValueError("Initial source placement is incomplete")

    def observe_runtime():
        return read_initial_runtime_origin(
            publication.path,
            project_root=root,
            expected_publication_identity=publication.identity,
            expected_observation_identity=expected_runtime_observation_identity,
        )

    origin = observe_runtime()
    if origin.original_observation_identity != source["original_observation_identity"]:
        raise ValueError("Placement runtime origin differs from original source")
    if (
        observe_source() != complete
        or observe_runtime() != origin
        or read_initial_layout_placement_plan(
            reviewed["recovery_root"], expected_identity=plan.identity
        )
        != plan
    ):
        raise ValueError("Placement changed during completion observation")
    result = {
        "schema": "literate-ai/initial-layout-placement-result@1",
        "project_root": str(root),
        "recovery_root": reviewed["recovery_root"],
        "plan_identity": plan.identity,
        "runtime_publication_path": str(publication.path),
        "runtime_publication_identity": publication.identity,
        "runtime_observation_identity": expected_runtime_observation_identity,
        "intent_path": source["intent_path"],
        "intent_identity": source["intent_identity"],
        "reservation_path": str(reservation.path),
        "reservation_identity": reservation.identity,
        "source_journal": None
        if source_journal is None
        else {"path": str(source_journal.path), "identity": source_journal.identity},
        "layout_identity": reviewed["layout_identity"],
        "source_observation_identity": complete.identity,
        "runtime_origin_identity": origin.identity,
        "stage": "placed-awaiting-evidence-renewal",
        "qualified": False,
        "mutation_authorized": False,
    }
    return InitialLayoutPlacementResult(
        canonical_identity(result).uri, canonical_json_bytes(result)
    )
