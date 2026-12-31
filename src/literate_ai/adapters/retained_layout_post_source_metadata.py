"""Source-backed metadata rollback observations after completed source rollback.

A terminal causal source snapshot binds the new physical frames. Metadata may
then move only along one prefix of its immutable action order. No observation
restores a live owner, excuses original-file changes or qualifies a layout.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .retained_layout_recovery import (
    _RECORD_BYTES,
    _names,
    _private_directory,
    _read_file,
    read_layout_recovery_intent,
)
from .retained_layout_recovery_plan import _original, _read_action, _side
from .retained_layout_source_observation import (
    _close_namespace_frames,
    _placement_graph,
    _scan_exact,
)
from .retained_layout_source_recovery_graph import validate_saved_recovery_observation
from .retained_layout_source_recovery_history import (
    require_source_journal_history_tip,
    source_metadata_rollback_path,
)
from .retained_layout_source_recovery_journal import (
    StoredSourceRecoveryJournal,
    read_source_recovery_journal,
)
from .retained_layout_source_recovery_observation import observe_source_recovery
from .retained_layout_source_reservation import _git, read_source_placement_reservation
from .retained_project_inputs import _directory_access, _root

_ORIGIN_SCHEMA = "literate-ai/post-source-metadata-origin@1"
_PLAN_SCHEMA = "literate-ai/post-source-metadata-plan@1"
_JOURNAL_SCHEMA = "literate-ai/post-source-metadata-journal@1"
_RESUME_SCHEMA = "literate-ai/post-source-metadata-resume-plan@1"


@dataclass(frozen=True, slots=True)
class PostSourceMetadataPlan:
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


@dataclass(frozen=True, slots=True)
class StoredPostSourceMetadataJournal:
    path: Path
    identity: str
    canonical_bytes: bytes
    physical: tuple[int, ...]

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _reference(saved):
    return {
        "path": str(saved.path),
        "identity": saved.identity,
        "physical": encode_stat_stamp(saved.physical),
    }


def _stage_path(reservation):
    return reservation.path.parent / (
        ".metadata-rollback-stage-"
        + ContentIdentity.parse_uri(reservation.identity).digest
    )


def _action(root, reservation):
    source = reservation.plan.to_dict()
    intent = read_layout_recovery_intent(
        Path(source["intent_path"]),
        project_root=root,
        expected_identity=source["intent_identity"],
    )
    action_path = intent.path.parent / (
        "action-" + ContentIdentity.parse_uri(intent.identity).digest
    )
    record, frame = _read_action(
        action_path, root, intent, _original(intent.to_dict()["source"])
    )
    if frame["identity"] != source["metadata_action"]["identity"] or frame[
        "physical"
    ] != tuple(source["metadata_action"]["physical"]):
        raise ValueError("Post-source metadata action differs from source reservation")
    return (
        intent,
        action_path,
        record,
        {
            "path": str(action_path / "action.json"),
            "identity": frame["identity"],
            "physical": list(frame["physical"]),
        },
    )


def _items(record):
    result = {
        row["path"]: (row, None) for row in record["metadata"] if row["group"] is None
    }
    result.update({row["path"]: (row, row) for row in record["groups"]})
    return result


def _origin_document(root, reservation, journal, snapshot, action_frame, order):
    return {
        "schema": _ORIGIN_SCHEMA,
        "project_root": str(root),
        "reservation_path": str(reservation.path),
        "reservation_identity": reservation.identity,
        "reservation_physical": encode_stat_stamp(reservation.physical),
        "source_journal": _reference(journal),
        "source_snapshot_identity": snapshot.identity,
        "source_snapshot": snapshot.to_dict(),
        "metadata_action": action_frame,
        "step_order": order,
        "direction": "rollback",
        "qualified": False,
    }


def _validate_origin(root, origin):
    if (
        not isinstance(origin, dict)
        or set(origin)
        != {
            "schema",
            "project_root",
            "reservation_path",
            "reservation_identity",
            "reservation_physical",
            "source_journal",
            "source_snapshot_identity",
            "source_snapshot",
            "metadata_action",
            "step_order",
            "direction",
            "qualified",
        }
        or origin["schema"] != _ORIGIN_SCHEMA
        or origin["project_root"] != str(root)
        or origin["direction"] != "rollback"
        or origin["qualified"] is not False
    ):
        raise ValueError("Post-source metadata origin scope differs")
    reservation = read_source_placement_reservation(
        root,
        Path(origin["reservation_path"]),
        expected_identity=origin["reservation_identity"],
    )
    if canonical_json_bytes(
        encode_stat_stamp(reservation.physical)
    ) != canonical_json_bytes(origin["reservation_physical"]):
        raise ValueError("Post-source reservation physical frame changed")
    reference = origin["source_journal"]
    if not isinstance(reference, dict) or set(reference) != {
        "path",
        "identity",
        "physical",
    }:
        raise ValueError("Post-source journal reference differs")
    journal = read_source_recovery_journal(
        Path(reference["path"]),
        project_root=root,
        reservation_path=reservation.path,
        expected_reservation_identity=reservation.identity,
        expected_identity=reference["identity"],
    )
    if canonical_json_bytes(_reference(journal)) != canonical_json_bytes(reference):
        raise ValueError("Post-source journal physical frame differs")
    require_source_journal_history_tip(journal)
    intent, action_path, record, frame = _action(root, reservation)
    saved = origin["source_snapshot"]
    validate_saved_recovery_observation(
        reservation,
        intent.to_dict(),
        journal,
        saved,
        origin["source_snapshot_identity"],
    )
    if (
        saved["complete"] is not True
        or saved["direction"] != "rollback"
        or saved["moved_count"] != 0
        or saved["forest_published"] is not False
    ):
        raise ValueError("Post-source metadata requires completed source rollback")
    if canonical_json_bytes(frame) != canonical_json_bytes(
        origin["metadata_action"]
    ) or origin["step_order"] != sorted(_items(record)):
        raise ValueError("Post-source metadata action or order differs")
    return reservation, journal, intent, action_path, record


def _rebase(record, snapshot):
    """Use only causally validated terminal frames, retaining immutable action bytes."""
    result = copy.deepcopy(record)
    nodes = {row["path"]: row["physical"] for row in snapshot["nodes"]}
    for row in result["metadata"]:
        row["physical"] = nodes[row["path"]]
    for group in result["groups"]:
        for row in group["directories"]:
            name = (
                group["path"]
                if row["path"] == "."
                else group["path"] + "/" + row["path"]
            )
            row["physical"] = nodes[name]
    return result


def _item_names(record, entry, group):
    if group is None:
        return {entry["path"]}
    return {
        group["path"] if row["path"] == "." else group["path"] + "/" + row["path"]
        for row in group["directories"]
    } | {row["path"] for row in record["metadata"] if row["group"] == group["payload"]}


def _sides(root, action_path, record, order):
    if _private_directory(action_path / "files") != decode_stat_stamp(
        record["files_node"]
    ):
        raise ValueError("Post-source metadata staging directory changed")
    items = _items(record)
    steps = []
    states = []
    for name in order:
        entry, group = items[name]
        stage = _side(
            action_path / "files" / entry["payload"],
            record["files_node"],
            entry,
            group,
            record["metadata"],
            moved=True,
        )
        target = _side(
            root / name,
            entry["parent_node"],
            entry,
            group,
            record["metadata"],
            moved=False,
        )
        returned = stage["state"] == "matching" and target["state"] == "absent"
        published = stage["state"] == "absent" and target["state"] == "matching"
        if not (returned or published):
            raise ValueError(
                "Post-source metadata has unresolved publication coordinates"
            )
        states.append(returned)
        present, absent = (stage, target) if returned else (target, stage)
        steps.append(
            {
                "path": name,
                "kind": "directory-group" if group else "file",
                "state": "staged" if returned else "published",
                "physical": present["physical"],
                "source_parent": present["parent"],
                "target_parent": absent["parent"],
            }
        )
    count = sum(states)
    if states != [True] * count + [False] * (len(states) - count):
        raise ValueError("Post-source metadata moved outside its causal prefix")
    expected = {items[name][0]["payload"] for name in order[:count]}
    with _directory_access(action_path / "files") as access:
        if _names(access.directory(())[0], 16384) != expected:
            raise ValueError("Post-source metadata staging has foreign members")
        access.require_current()
    return steps, count


def observe_post_source_metadata(root, origin):
    """Check all original nodes and the exact current metadata/runtime namespace."""
    root = _root(Path(root))
    reservation, journal, intent, action_path, original_record = _validate_origin(
        root, origin
    )
    record = _rebase(original_record, origin["source_snapshot"])
    order = origin["step_order"]
    steps, progress = _sides(root, action_path, record, order)
    snapshot = origin["source_snapshot"]
    expected = {
        row["path"]: decode_stat_stamp(row["physical"]) for row in snapshot["nodes"]
    }
    _, digests, _ = _placement_graph(reservation, intent.to_dict(), 0, False)
    originals = {row["path"] for row in reservation.plan.to_dict()["physical"]["nodes"]}
    rules = {}
    items = _items(record)
    for name in order[:progress]:
        entry, group = items[name]
        removed = _item_names(record, entry, group)
        if removed & originals:
            raise ValueError("Post-source metadata overlaps original source")
        for relative in removed:
            del expected[relative]
            digests.pop(relative, None)
        rules[name.rpartition("/")[0] or "."] = "parent"
    git = reservation.to_dict()["git_administration"]
    if canonical_json_bytes(_git(root)) != canonical_json_bytes(git):
        raise ValueError("Post-source Git administration changed")
    observed = _scan_exact(root, expected, digests, rules, git=git)
    staged = {
        row["path"]: decode_stat_stamp(row["physical"])
        for row in snapshot["staged_forest_nodes"]
    }
    staged_observed = (
        _scan_exact(reservation.path / "forest", staged, {}, {}) if staged else {}
    )
    if _sides(root, action_path, record, order) != (
        steps,
        progress,
    ) or _validate_origin(root, origin) != (
        reservation,
        journal,
        intent,
        action_path,
        original_record,
    ):
        raise ValueError("Post-source metadata changed during observation")
    _close_namespace_frames(root, observed, digests=digests, git=git)
    if staged:
        _close_namespace_frames(reservation.path / "forest", staged_observed)
    result = {
        "schema": "literate-ai/post-source-metadata-observation@1",
        "origin_identity": canonical_identity(origin).uri,
        "progress": progress,
        "complete": progress == len(order),
        "steps": steps,
        "project_observation_identity": canonical_identity(
            {name: encode_stat_stamp(node) for name, node in observed.items()}
        ).uri,
        "staged_forest_identity": canonical_identity(
            {name: encode_stat_stamp(node) for name, node in staged_observed.items()}
        ).uri,
        "qualified": False,
    }
    if len(canonical_json_bytes(result)) > _RECORD_BYTES:
        raise ValueError("Post-source metadata observation exceeds its bound")
    return result


def _journal_document(origin, store_node, record_node):
    return {
        "schema": _JOURNAL_SCHEMA,
        "origin_identity": canonical_identity(origin).uri,
        "origin": origin,
        "store_node": store_node,
        "record_node": record_node,
        "mutation_authorized": False,
    }


def _initial_plan_document(origin, observation_identity, stage):
    return {
        "schema": _PLAN_SCHEMA,
        "origin": origin,
        "observation_identity": observation_identity,
        "stage": stage,
        "acknowledgement_required": True,
        "execution_authorized": False,
        "qualified": False,
    }


def _stage_observation(root, origin, reservation):
    path = _stage_path(reservation)
    if not os.path.lexists(path):
        return {"state": "absent"}
    with _directory_access(path.parent) as access:
        raw, physical = _read_file(access.directory(())[0], path.name, _RECORD_BYTES)
        if physical[7] != os.getuid() or stat.S_IMODE(physical[2]) != 0o600:
            raise ValueError("Post-source metadata stage ownership differs")
        complete = canonical_json_bytes(
            _journal_document(
                origin,
                encode_stat_stamp(_private_directory(path.parent)),
                encode_stat_stamp(physical[:3]),
            )
        )
        if len(complete) > _RECORD_BYTES or not complete.startswith(raw):
            raise ValueError(
                "Post-source metadata stage is not the current journal prefix"
            )
        if _read_file(access.directory(())[0], path.name, _RECORD_BYTES) != (
            raw,
            physical,
        ):
            raise ValueError("Post-source metadata stage changed during observation")
        access.require_current()
    return {
        "state": "prefix",
        "physical": encode_stat_stamp(physical),
        "identity": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "complete_identity": "sha256:" + hashlib.sha256(complete).hexdigest(),
    }


def plan_post_source_metadata(root, journal):
    root = _root(Path(root))
    if type(journal) is not StoredSourceRecoveryJournal:
        raise TypeError("Typed completed source journal required")
    if os.path.lexists(source_metadata_rollback_path(journal)):
        raise ValueError(
            "Post-source metadata journal exists; explicit resume required"
        )
    snapshot = observe_source_recovery(root, journal)
    source = journal.to_dict()
    reservation = read_source_placement_reservation(
        root,
        Path(source["reservation_path"]),
        expected_identity=source["reservation_identity"],
    )
    _, _, record, frame = _action(root, reservation)
    origin = _origin_document(
        root, reservation, journal, snapshot, frame, sorted(_items(record))
    )
    observed = observe_post_source_metadata(root, origin)
    if observed["progress"] != 0:
        raise ValueError("Post-source metadata already moved")
    stage = _stage_observation(root, origin, reservation)
    document = _initial_plan_document(
        origin,
        canonical_identity(observed).uri,
        stage,
    )
    raw = canonical_json_bytes(document)
    if len(raw) > _RECORD_BYTES:
        raise ValueError("Post-source metadata plan exceeds its bound")
    if (
        observe_source_recovery(root, journal) != snapshot
        or observe_post_source_metadata(root, origin) != observed
        or _stage_observation(root, origin, reservation) != stage
        or os.path.lexists(source_metadata_rollback_path(journal))
    ):
        raise ValueError("Post-source metadata changed during planning")
    return PostSourceMetadataPlan(canonical_identity(document).uri, raw)


def require_current_post_source_metadata_plan(root, plan, *, expected_identity):
    if (
        type(plan) is not PostSourceMetadataPlan
        or not isinstance(plan.canonical_bytes, bytes)
        or len(plan.canonical_bytes) > _RECORD_BYTES
    ):
        raise ValueError("Typed bounded post-source metadata plan required")
    document = plan.to_dict()
    if (
        not isinstance(document, dict)
        or canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_identity
    ):
        raise ValueError("Post-source metadata plan identity differs")
    origin = document.get("origin")
    _, journal, _, _, _ = _validate_origin(_root(Path(root)), origin)
    if plan_post_source_metadata(root, journal) != plan:
        raise ValueError("Post-source metadata plan is stale")


def read_post_source_metadata_journal(path, *, project_root, expected_identity):
    root, path = _root(Path(project_root)), Path(path)
    ContentIdentity.parse_uri(expected_identity)
    store_node = _private_directory(path.parent)
    with _directory_access(path.parent) as access:
        raw, physical = _read_file(access.directory(())[0], path.name, _RECORD_BYTES)
        document = json.loads(raw)
        if (
            not isinstance(document, dict)
            or set(document)
            != {
                "schema",
                "origin_identity",
                "origin",
                "store_node",
                "record_node",
                "mutation_authorized",
            }
            or document["schema"] != _JOURNAL_SCHEMA
            or canonical_json_bytes(document) != raw
            or canonical_identity(document).uri != expected_identity
            or document["origin_identity"] != canonical_identity(document["origin"]).uri
            or document["store_node"] != encode_stat_stamp(store_node)
            or document["record_node"] != encode_stat_stamp(physical[:3])
            or physical[7] != os.getuid()
            or stat.S_IMODE(physical[2]) != 0o600
            or document["mutation_authorized"] is not False
        ):
            raise ValueError(
                "Post-source metadata journal identity or ownership differs"
            )
        _, journal, _, _, _ = _validate_origin(root, document["origin"])
        if path != source_metadata_rollback_path(journal):
            raise ValueError("Post-source metadata journal coordinate differs")
        if _read_file(access.directory(())[0], path.name, _RECORD_BYTES) != (
            raw,
            physical,
        ):
            raise ValueError("Post-source metadata journal changed during reading")
        access.require_current()
    return StoredPostSourceMetadataJournal(path, expected_identity, raw, physical)


def plan_post_source_metadata_resume(root, journal):
    if type(journal) is not StoredPostSourceMetadataJournal:
        raise TypeError("Typed post-source metadata journal required")
    if (
        read_post_source_metadata_journal(
            journal.path, project_root=root, expected_identity=journal.identity
        )
        != journal
    ):
        raise ValueError("Post-source metadata journal changed")
    observed = observe_post_source_metadata(root, journal.to_dict()["origin"])
    document = {
        "schema": _RESUME_SCHEMA,
        "journal": _reference(journal),
        "observation_identity": canonical_identity(observed).uri,
        "progress": observed["progress"],
        "acknowledgement_required": True,
        "execution_authorized": False,
        "qualified": False,
    }
    if (
        observe_post_source_metadata(root, journal.to_dict()["origin"]) != observed
        or read_post_source_metadata_journal(
            journal.path, project_root=root, expected_identity=journal.identity
        )
        != journal
    ):
        raise ValueError("Post-source metadata changed during resume planning")
    raw = canonical_json_bytes(document)
    if len(raw) > _RECORD_BYTES:
        raise ValueError("Post-source metadata resume plan exceeds its bound")
    return PostSourceMetadataPlan(canonical_identity(document).uri, raw)


def require_current_post_source_metadata_resume(root, plan, *, expected_identity):
    if (
        type(plan) is not PostSourceMetadataPlan
        or not isinstance(plan.canonical_bytes, bytes)
        or len(plan.canonical_bytes) > _RECORD_BYTES
    ):
        raise ValueError("Typed bounded post-source metadata resume plan required")
    document = plan.to_dict()
    if (
        not isinstance(document, dict)
        or set(document)
        != {
            "schema",
            "journal",
            "observation_identity",
            "progress",
            "acknowledgement_required",
            "execution_authorized",
            "qualified",
        }
        or document["schema"] != _RESUME_SCHEMA
        or canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_identity
    ):
        raise ValueError("Post-source metadata resume plan identity differs")
    reference = document["journal"]
    if not isinstance(reference, dict) or set(reference) != {
        "path",
        "identity",
        "physical",
    }:
        raise ValueError("Post-source metadata resume reference differs")
    journal = read_post_source_metadata_journal(
        Path(reference["path"]),
        project_root=root,
        expected_identity=reference["identity"],
    )
    if plan_post_source_metadata_resume(root, journal) != plan:
        raise ValueError("Post-source metadata resume plan is stale")
    return journal
