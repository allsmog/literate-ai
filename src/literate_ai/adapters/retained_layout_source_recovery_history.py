"""Immutable bounded causal direction history; saved records grant no owner.

One canonical successor coordinate per predecessor prevents competing direction
origins. Readers validate every prior frame and causal prefix without following
current source or inferring a direction from timestamps.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _private_directory,
    _read_file,
    read_layout_recovery_intent,
)
from .retained_layout_source_recovery_graph import validate_saved_recovery_observation
from .retained_layout_source_recovery_journal import (
    StoredSourceRecoveryJournal,
    _journal_path,
    _read_initial_source_recovery_journal,
)
from .retained_layout_source_recovery_plan import _recovery_document
from .retained_layout_source_reservation import read_source_placement_reservation
from .retained_project_inputs import _directory_access, _root

_SCHEMA = "literate-ai/source-recovery-direction-journal@1"
_HISTORY_LIMIT = 16
_HISTORY_BYTES = _HISTORY_LIMIT * _RECORD_BYTES


def source_recovery_successor_path(journal):
    return journal.path.parent / (
        "recover-source-next-"
        + ContentIdentity.parse_uri(journal.identity).digest
        + ".json"
    )


def require_source_journal_history_tip(journal):
    if os.path.lexists(source_recovery_successor_path(journal)):
        raise ValueError(
            "Source recovery has a successor; explicit current direction required"
        )


def source_metadata_rollback_path(journal):
    return journal.path.parent / (
        "source-metadata-rollback-"
        + ContentIdentity.parse_uri(journal.to_dict()["reservation_identity"]).digest
        + ".json"
    )


def require_source_recovery_tip(journal):
    require_source_journal_history_tip(journal)
    if os.path.lexists(source_metadata_rollback_path(journal)):
        raise ValueError(
            "Source handed off to metadata; explicit metadata recovery required"
        )


def source_recovery_history_references(journal):
    """Return immutable prior references plus this exact predecessor."""
    previous = journal.to_dict().get("history", [])
    if not isinstance(previous, list) or len(previous) >= _HISTORY_LIMIT - 1:
        raise ValueError("Source recovery direction history exceeds its bound")
    return [
        *previous,
        {
            "path": str(journal.path),
            "identity": journal.identity,
            "physical": encode_stat_stamp(journal.physical),
        },
    ]


def _read_raw(parent, path, identity, *, maximum_bytes=_RECORD_BYTES):
    ContentIdentity.parse_uri(identity)
    if maximum_bytes < 1:
        raise ValueError("Source direction history byte budget is exhausted")
    raw, physical = _read_file(parent, path.name, min(_RECORD_BYTES, maximum_bytes))
    document = json.loads(raw)
    if (
        physical[7] != os.getuid()
        or stat.S_IMODE(physical[2]) != 0o600
        or not isinstance(document, dict)
        or canonical_json_bytes(document) != raw
        or canonical_identity(document).uri != identity
    ):
        raise ValueError("Source direction journal bytes or ownership differ")
    return StoredSourceRecoveryJournal(path, identity, raw, physical)


def _validate_direction_journal(
    saved, root, reservation, store_node, previous, references
):
    from .retained_layout_source_recovery_direction_plan import _direction_document
    from .retained_layout_source_recovery_observation import SourceRecoveryObservation

    document = saved.to_dict()
    if (
        set(document)
        != {
            "schema",
            "project_root",
            "reservation_path",
            "reservation_identity",
            "reviewed_plan_identity",
            "reviewed_plan",
            "initial_observation_identity",
            "initial_observation",
            "history",
            "renewal_plan_identity",
            "store_node",
            "record_node",
            "mutation_authorized",
        }
        or document["schema"] != _SCHEMA
        or document["project_root"] != str(root)
        or document["reservation_path"] != str(reservation.path)
        or document["reservation_identity"] != reservation.identity
        or document["store_node"] != encode_stat_stamp(store_node)
        or document["record_node"] != encode_stat_stamp(saved.physical[:3])
        or document["mutation_authorized"] is not False
        or canonical_json_bytes(document["history"]) != canonical_json_bytes(references)
        or saved.path != source_recovery_successor_path(previous)
    ):
        raise ValueError("Source direction journal scope or causal history differs")
    source = reservation.plan.to_dict()
    intent = read_layout_recovery_intent(
        Path(source["intent_path"]),
        project_root=root,
        expected_identity=source["intent_identity"],
    )
    initial = document["initial_observation"]
    validate_saved_recovery_observation(
        reservation,
        intent.to_dict(),
        previous,
        initial,
        document["initial_observation_identity"],
    )
    observation = SourceRecoveryObservation(
        document["initial_observation_identity"], canonical_json_bytes(initial)
    )
    plan = document["reviewed_plan"]
    if (
        not isinstance(plan, dict)
        or plan.get("direction") not in ("finish", "rollback")
        or plan["direction"] == previous.to_dict()["reviewed_plan"]["direction"]
        or canonical_identity(plan).uri != document["reviewed_plan_identity"]
        or canonical_json_bytes(
            _recovery_document(root, reservation, observation, plan["direction"])
        )
        != canonical_json_bytes(plan)
    ):
        raise ValueError("Source direction journal reviewed plan differs")
    renewal = _direction_document(
        root,
        reservation,
        previous.path,
        previous.identity,
        previous.physical,
        observation,
        plan["direction"],
    )
    if canonical_identity(renewal).uri != document["renewal_plan_identity"]:
        raise ValueError("Source direction journal acknowledgement differs")


def read_source_recovery_direction_journal(
    path,
    *,
    project_root,
    reservation_path,
    expected_reservation_identity,
    expected_identity,
):
    """Validate one finite immutable chain; never observe current source."""
    if os.name == "nt":
        raise ValueError("Source direction journals require POSIX")
    root, path = _root(Path(project_root)), Path(path)
    reservation = read_source_placement_reservation(
        root, reservation_path, expected_identity=expected_reservation_identity
    )
    if path.parent != reservation.path.parent:
        raise ValueError("Source direction journal is outside its private store")
    store_node = _private_directory(path.parent)
    with _directory_access(path.parent) as access:
        parent = access.directory(())[0]
        selected = _read_raw(
            parent, path, expected_identity, maximum_bytes=_HISTORY_BYTES
        )
        references = selected.to_dict().get("history")
        if (
            not isinstance(references, list)
            or not 1 <= len(references) < _HISTORY_LIMIT
        ):
            raise ValueError("Source recovery direction history exceeds its bound")
        previous = None
        seen = {path}
        total = len(selected.canonical_bytes)
        frames = []
        for index, reference in enumerate(references):
            if (
                not isinstance(reference, dict)
                or set(reference) != {"path", "identity", "physical"}
                or not isinstance(reference["path"], str)
                or not isinstance(reference["identity"], str)
                or not isinstance(reference["physical"], list)
                or len(reference["physical"]) != 9
                or any(
                    not -(2**63) <= value < 2**63
                    for value in decode_stat_stamp(reference["physical"])[2:]
                )
            ):
                raise ValueError("Source direction history reference fields differ")
            prior_path = Path(reference["path"])
            if (
                str(prior_path) != reference["path"]
                or prior_path.parent != path.parent
                or prior_path in seen
            ):
                raise ValueError("Source direction history repeats or escapes a record")
            canonical_path = (
                _journal_path(reservation)
                if index == 0
                else source_recovery_successor_path(previous)
            )
            if prior_path != canonical_path:
                raise ValueError("Source direction history coordinate differs")
            seen.add(prior_path)
            if index == 0:
                saved = _read_initial_source_recovery_journal(
                    prior_path,
                    project_root=root,
                    reservation_path=reservation.path,
                    expected_reservation_identity=reservation.identity,
                    expected_identity=reference["identity"],
                    _maximum_bytes=_HISTORY_BYTES - total,
                )
            else:
                saved = _read_raw(
                    parent,
                    prior_path,
                    reference["identity"],
                    maximum_bytes=_HISTORY_BYTES - total,
                )
                _validate_direction_journal(
                    saved, root, reservation, store_node, previous, references[:index]
                )
            if encode_stat_stamp(saved.physical) != reference["physical"]:
                raise ValueError("Source direction history physical frame changed")
            total += len(saved.canonical_bytes)
            if total > _HISTORY_BYTES:
                raise ValueError("Source direction history bytes exceed their bound")
            frames.append((saved.path, saved.physical, saved.identity))
            previous = saved
        _validate_direction_journal(
            selected, root, reservation, store_node, previous, references
        )
        for current_path, expected_frame, identity in [
            *frames,
            (selected.path, selected.physical, selected.identity),
        ]:
            raw, physical = _read_file(parent, current_path.name, _RECORD_BYTES)
            if (
                physical != expected_frame
                or "sha256:" + hashlib.sha256(raw).hexdigest() != identity
            ):
                raise ValueError("Source direction history changed during reading")
        # Closing raw reads also take time. Revisit all named physical frames
        # after the last payload so an earlier replacement during a later read
        # cannot escape this history observation.
        for current_path, expected_frame, _ in [
            *frames,
            (selected.path, selected.physical, selected.identity),
        ]:
            if _file_stamp(access.metadata(current_path)) != expected_frame:
                raise ValueError("Source direction history changed during closing")
        if (
            read_source_placement_reservation(
                root, reservation.path, expected_identity=reservation.identity
            )
            != reservation
        ):
            raise ValueError("Source direction reservation changed during history read")
        access.require_current()
    return selected
