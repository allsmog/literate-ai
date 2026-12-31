"""Prospective bounds for every currently supported source-recovery record.

This pure preflight grants no custody. Reserve every supported direction record
and the complete finite history before any original source effect.
"""

from __future__ import annotations

import stat
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import canonical_json_bytes

from .retained_layout_recovery import _RECORD_BYTES
from .retained_layout_source_observation import (
    _MAXIMUM_BYTES,
    _MAXIMUM_NODES,
    SourcePlacementObservation,
    _source_projection,
)
from .retained_layout_source_recovery_plan import _recovery_document
from .retained_layout_source_reservation import StoredSourcePlacementReservation

# Budget for the largest native ID strings and signed integer fields.
_NATIVE_FRAME = (-(1 << 127),) * 2 + (-(2**63),) * 7
_FRAME = encode_stat_stamp(_NATIVE_FRAME)
_PADDING = 65536
_IDENTITY = "sha256:" + "f" * 64


def require_source_recovery_capacity(stored: StoredSourcePlacementReservation):
    """Refuse unsupported metadata size before any native source rename.

    Include both coordinates for each source node rather than enumerating all
    prefixes. This intentionally overestimates each reachable observation and
    stays linear in the immutable namespace and move graph.
    """
    if type(stored) is not StoredSourcePlacementReservation:
        raise TypeError("Typed source reservation required for capacity preflight")
    source, record = stored.plan.to_dict(), stored.to_dict()
    moves, forest = source["geometry"]["moves"], record["forest"]
    all_nodes = (*source["physical"]["nodes"], *record["extra_project_nodes"])
    # Every original node remains present, each forest directory can be added to
    # the project, and the observer also retains its root frame. No prefix can
    # need more project entries or more non-directory payload than this union.
    maximum_nodes = 1 + len(all_nodes) + (len(forest["directories"]) if forest else 0)
    payload_bytes = sum(
        row["physical"][3] for row in all_nodes if not stat.S_ISDIR(row["physical"][2])
    )
    if maximum_nodes > _MAXIMUM_NODES or payload_bytes > _MAXIMUM_BYTES:
        raise ValueError("Source recovery prospective namespace exceeds its bound")
    _, placed = _source_projection(moves, len(moves))
    nodes = [{"path": ".", "physical": _FRAME}]

    def admit(path, physical):
        if len(physical) != 9 or any(
            not -(2**63) <= value < 2**63 for value in decode_stat_stamp(physical)[2:]
        ):
            raise ValueError("Source capacity physical frame exceeds its bound")
        nodes.append({"path": path, "physical": _FRAME})

    admit(".", source["physical"]["root"])
    for row in source["physical"]["nodes"]:
        admit(row["path"], row["physical"])
        if placed(row["path"]) != row["path"]:
            admit(placed(row["path"]), row["physical"])
    for row in record["extra_project_nodes"]:
        admit(row["path"], row["physical"])
    staged = []
    if forest is not None:
        for row in forest["directories"]:
            admit(
                forest["target"] + ("" if row["path"] == "." else "/" + row["path"]),
                row["physical"],
            )
            staged.append({"path": row["path"], "physical": _FRAME})
    observation = {
        "schema": "literate-ai/initial-source-recovery-observation@1",
        "project_root": source["project_root"],
        "reservation_identity": stored.identity,
        "journal_identity": _IDENTITY,
        "direction": "rollback",
        "progress": len(moves) + 1,
        "moved_count": len(moves),
        "forest_published": False,
        "complete": False,
        "nodes": nodes,
        "staged_forest_nodes": staged,
        "live_custody_checked": False,
        "qualified": False,
    }
    # Both complete sequences overestimate any initial direction or resume tail.
    steps = []
    for direction, count, published in (
        ("finish", 0, False),
        ("rollback", len(moves), forest is not None),
    ):
        start = dict(observation, moved_count=count, forest_published=published)
        plan = _recovery_document(
            Path(source["project_root"]),
            stored,
            SourcePlacementObservation(_IDENTITY, canonical_json_bytes(start)),
            direction,
        )
        steps.extend(plan["steps"])
    plan["steps"] = steps
    journal = {
        "schema": "literate-ai/initial-source-recovery-journal@1",
        "project_root": source["project_root"],
        "reservation_path": str(stored.path),
        "reservation_identity": stored.identity,
        "reviewed_plan_identity": _IDENTITY,
        "reviewed_plan": plan,
        "initial_observation_identity": _IDENTITY,
        "initial_observation": observation,
        "store_node": _FRAME,
        "record_node": _FRAME,
        "mutation_authorized": False,
    }
    resume = {
        "schema": "literate-ai/source-recovery-resume-plan@1",
        "project_root": source["project_root"],
        "journal_path": str(
            stored.path.parent / ("recover-source-" + "f" * 64 + ".json")
        ),
        "journal_identity": _IDENTITY,
        "journal_physical": _FRAME,
        "reservation_path": str(stored.path),
        "reservation_identity": stored.identity,
        "reviewed_plan_identity": _IDENTITY,
        "observation_identity": _IDENTITY,
        "progress": len(moves) + 1,
        "direction": "rollback",
        "remaining_steps": steps,
        "complete": False,
        "acknowledgement_required": True,
        "live_custody_checked": False,
        "execution_authorized": False,
        "qualified": False,
    }
    from .retained_layout_source_recovery_direction_plan import (
        SourceRecoveryDirectionPlan,
        _direction_document,
    )
    from .retained_layout_source_recovery_history import (
        _HISTORY_BYTES,
        _HISTORY_LIMIT,
        _SCHEMA,
    )

    renewal = _direction_document(
        Path(source["project_root"]),
        stored,
        stored.path.parent / ("recover-source-next-" + "f" * 64 + ".json"),
        _IDENTITY,
        _NATIVE_FRAME,
        SourcePlacementObservation(_IDENTITY, canonical_json_bytes(observation)),
        "rollback",
    )
    # Either direction can contain a full sequence at a renewal frontier.
    renewal["reviewed_plan"]["steps"] = steps
    history_journal = dict(
        journal,
        schema=_SCHEMA,
        history=[
            {
                "path": str(
                    stored.path.parent / ("recover-source-next-" + "f" * 64 + ".json")
                ),
                "identity": _IDENTITY,
                "physical": _FRAME,
            }
            for _ in range(_HISTORY_LIMIT - 1)
        ],
        renewal_plan_identity=_IDENTITY,
    )
    from .retained_layout_source_recovery_stage_plan import _stage_plan_document

    stage_recovery = _stage_plan_document(
        Path(source["project_root"]),
        SourceRecoveryDirectionPlan(_IDENTITY, canonical_json_bytes(renewal)),
        stored.path.parent / (".source-direction-stage-" + "f" * 64),
        _FRAME,
        _IDENTITY,
        _RECORD_BYTES // 2,
        stored.path.parent / ("recover-source-next-" + "f" * 64 + ".json"),
        _IDENTITY,
        _RECORD_BYTES,
    )
    from .retained_layout_post_source_metadata import (
        _initial_plan_document,
        _journal_document,
        _origin_document,
    )
    from .retained_layout_source_recovery_journal import StoredSourceRecoveryJournal

    source_journal = StoredSourceRecoveryJournal(
        stored.path.parent / ("recover-source-next-" + "f" * 64 + ".json"),
        _IDENTITY,
        canonical_json_bytes({"reservation_identity": stored.identity}),
        _NATIVE_FRAME,
    )
    metadata_order = [row["path"] for row in record["extra_project_nodes"]]
    metadata_origin = _origin_document(
        Path(source["project_root"]),
        stored,
        source_journal,
        SourcePlacementObservation(_IDENTITY, canonical_json_bytes(observation)),
        {
            "path": str(
                Path(source["intent_path"]).parent
                / ("action-" + "f" * 64)
                / "action.json"
            ),
            "identity": _IDENTITY,
            "physical": _FRAME,
        },
        metadata_order,
    )
    metadata_origin["reservation_physical"] = _FRAME
    metadata_plan = _initial_plan_document(
        metadata_origin,
        _IDENTITY,
        {
            "state": "prefix",
            "physical": _FRAME,
            "identity": _IDENTITY,
            "complete_identity": _IDENTITY,
        },
    )
    metadata_journal = _journal_document(metadata_origin, _FRAME, _FRAME)
    metadata_observation = {
        "schema": "literate-ai/post-source-metadata-observation@1",
        "origin_identity": _IDENTITY,
        "progress": len(metadata_order),
        "complete": False,
        "steps": [
            {
                "path": name,
                "kind": "directory-group",
                "state": "published",
                "physical": _FRAME,
                "source_parent": _FRAME,
                "target_parent": _FRAME,
            }
            for name in metadata_order
        ],
        "project_observation_identity": _IDENTITY,
        "staged_forest_identity": _IDENTITY,
        "qualified": False,
    }
    metadata_resume = {
        "schema": "literate-ai/post-source-metadata-resume-plan@1",
        "journal": {
            "path": str(
                stored.path.parent / ("source-metadata-rollback-" + "f" * 64 + ".json")
            ),
            "identity": _IDENTITY,
            "physical": _FRAME,
        },
        "observation_identity": _IDENTITY,
        "progress": len(metadata_order),
        "acknowledgement_required": True,
        "execution_authorized": False,
        "qualified": False,
    }
    bounds = {
        name: len(canonical_json_bytes(document)) + _PADDING
        for name, document in (
            ("observation_bytes", observation),
            ("direction_plan_bytes", plan),
            ("journal_bytes", journal),
            ("resume_plan_bytes", resume),
            ("direction_renewal_plan_bytes", renewal),
            ("history_journal_bytes", history_journal),
            ("stage_recovery_plan_bytes", stage_recovery),
            ("post_source_plan_bytes", metadata_plan),
            ("post_source_journal_bytes", metadata_journal),
            ("post_source_observation_bytes", metadata_observation),
            ("post_source_resume_bytes", metadata_resume),
        )
    }
    if any(size > _RECORD_BYTES for size in bounds.values()):
        raise ValueError(
            "Source recovery prospective metadata exceeds its record bound"
        )
    bounds["history_total_bytes"] = (
        bounds["journal_bytes"] + (_HISTORY_LIMIT - 1) * bounds["history_journal_bytes"]
    )
    if bounds["history_total_bytes"] > _HISTORY_BYTES:
        raise ValueError("Source recovery prospective history exceeds its byte bound")
    bounds["post_source_total_bytes"] = (
        bounds["history_total_bytes"] + bounds["post_source_journal_bytes"]
    )
    if bounds["post_source_total_bytes"] > _HISTORY_BYTES + _RECORD_BYTES:
        raise ValueError("Post-source metadata prospective storage exceeds its bound")
    return bounds
