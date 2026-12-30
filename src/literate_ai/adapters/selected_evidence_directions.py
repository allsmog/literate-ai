"""Bounded immutable causal direction history for selected evidence recovery."""

from __future__ import annotations

import hashlib
import json
import os
import stat

from literate_ai._filesystem import encode_stat_stamp
from literate_ai.contracts import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .retained_layout_recovery import _read_file

LEGACY_PUBLICATION_SCHEMA = "literate-ai/selected-evidence-publication@1"
PUBLICATION_SCHEMA = "literate-ai/selected-evidence-publication@2"
LEGACY_DIRECTION_SCHEMA = "literate-ai/selected-evidence-recovery-direction@1"
DIRECTION_SCHEMA = "literate-ai/selected-evidence-recovery-direction@2"
HISTORY_LIMIT = 16
DIRECTION_BYTES = 8192


def reserved_direction_policy():
    return {
        "maximum_records": HISTORY_LIMIT,
        "maximum_record_bytes": DIRECTION_BYTES,
        "maximum_bytes": HISTORY_LIMIT * DIRECTION_BYTES,
    }


def direction_policy(document):
    if document["schema"] == LEGACY_PUBLICATION_SCHEMA:
        return {
            "maximum_records": 1,
            "maximum_record_bytes": 4096,
            "maximum_bytes": 4096,
        }
    expected = reserved_direction_policy()
    if document["schema"] != PUBLICATION_SCHEMA or canonical_json_bytes(
        document.get("direction_history_limits")
    ) != canonical_json_bytes(expected):
        raise ValueError(
            "Evidence publication has no supported direction history budget"
        )
    return expected


def next_direction_name(identity):
    return "direction-next-" + ContentIdentity.parse_uri(identity).digest + ".json"


def direction_references(history):
    return [
        {
            "name": item["name"],
            "identity": "sha256:"
            + hashlib.sha256(bytes.fromhex(item["raw"])).hexdigest(),
            "physical": item["physical"],
        }
        for item in history
    ]


def _within(direction, start, current, maximum):
    return (
        start <= current <= maximum if direction == "finish" else 0 <= current <= start
    )


def read_direction_history(private, publication, names):
    """Follow only deterministic successor names, never timestamps or lease probes."""
    policy = direction_policy(publication)
    record_identity = canonical_identity(publication).uri
    maximum = 2 * len(publication["files"])
    history, total, name, predecessor = [], 0, "direction.json", None
    while name in names:
        if len(history) >= policy["maximum_records"]:
            raise ValueError("Evidence direction history exceeds its reserved bound")
        raw, physical = _read_file(
            private.directory(())[0], name, policy["maximum_record_bytes"]
        )
        total += len(raw)
        if (
            total > policy["maximum_bytes"]
            or stat.S_IMODE(physical[2]) != 0o600
            or list(physical[7:]) != publication["record_node"][3:]
        ):
            raise ValueError(
                "Evidence direction history ownership or byte budget differs"
            )
        item = {"name": name, "raw": raw.hex(), "physical": encode_stat_stamp(physical)}
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            value = None
        if value is None:
            history.append(item)
            break
        fields = {
            "schema",
            "record_identity",
            "direction",
            "starting_observation_identity",
            "node",
        }
        legacy = publication["schema"] == LEGACY_PUBLICATION_SCHEMA
        if not legacy:
            fields |= {"history", "starting_progress"}
        if (
            not isinstance(value, dict)
            or set(value) != fields
            or canonical_json_bytes(value) != raw
            or value["schema"]
            != (LEGACY_DIRECTION_SCHEMA if legacy else DIRECTION_SCHEMA)
            or value["record_identity"] != record_identity
            or value["direction"] not in {"finish", "rollback"}
            or canonical_json_bytes(value["node"])
            != canonical_json_bytes(
                encode_stat_stamp([physical[i] for i in (0, 1, 2, 7, 8)])
            )
        ):
            raise ValueError(
                "Evidence direction journal fields or native identity differ"
            )
        ContentIdentity.parse_uri(value["starting_observation_identity"])
        if not legacy:
            if (
                canonical_json_bytes(value["history"])
                != canonical_json_bytes(direction_references(history))
                or type(value["starting_progress"]) is not int
                or not 0 <= value["starting_progress"] <= maximum
            ):
                raise ValueError(
                    "Evidence direction history references or prefix differ"
                )
            if predecessor is not None and (
                value["direction"] == predecessor["direction"]
                or not _within(
                    predecessor["direction"],
                    predecessor["starting_progress"],
                    value["starting_progress"],
                    maximum,
                )
            ):
                raise ValueError(
                    "Evidence direction successor is not causally opposite"
                )
        history.append(item)
        predecessor = value
        if legacy:
            break
        name = next_direction_name(canonical_identity(value).uri)
    return history


def validate_current_direction(publication, history, progress):
    """Current metadata must remain inside the latest complete journal's interval."""
    if publication["schema"] == LEGACY_PUBLICATION_SCHEMA:
        return
    for item in reversed(history):
        try:
            value = json.loads(bytes.fromhex(item["raw"]))
        except (ValueError, UnicodeError):
            continue
        if not _within(
            value["direction"],
            value["starting_progress"],
            progress,
            2 * len(publication["files"]),
        ):
            raise ValueError("Current evidence prefix is outside its causal direction")
        return


def direction_candidate(saved, observed, direction, *, renewal=False):
    """Return one exact current or proposed journal, without writing or authority."""
    if direction not in {"finish", "rollback"}:
        raise ValueError("Evidence recovery direction is invalid")
    publication = saved.to_dict()
    policy = direction_policy(publication)
    history = observed.get("direction_history", [])
    if publication["schema"] == LEGACY_PUBLICATION_SCHEMA:
        if renewal:
            raise ValueError(
                "Legacy evidence publication reserved no direction renewal budget"
            )
        from .selected_evidence_records import expected_direction_bytes

        return "direction.json", expected_direction_bytes(saved, observed, direction)
    current = history[-1] if history else None
    complete = None
    if current is not None:
        try:
            complete = json.loads(bytes.fromhex(current["raw"]))
        except (ValueError, UnicodeError):
            pass
    if renewal:
        if current is None or complete is None:
            raise ValueError(
                "Evidence direction renewal requires a complete current journal"
            )
        if direction == complete["direction"]:
            raise ValueError(
                "Evidence direction renewal must select the opposite direction"
            )
        if len(history) >= policy["maximum_records"]:
            raise ValueError("Evidence direction history budget is exhausted")
        name, prior, node = (
            next_direction_name(canonical_identity(complete).uri),
            history,
            None,
        )
    elif complete is not None:
        if direction != complete["direction"]:
            raise ValueError(
                "Evidence recovery already has another direction; "
                "explicit renewal required"
            )
        return current["name"], bytes.fromhex(current["raw"])
    else:
        name = "direction.json" if current is None else current["name"]
        prior = [] if current is None else history[:-1]
        node = (
            None
            if current is None
            else [current["physical"][i] for i in (0, 1, 2, 7, 8)]
        )
        if (
            prior
            and direction == json.loads(bytes.fromhex(prior[-1]["raw"]))["direction"]
        ):
            raise ValueError(
                "Unfinished evidence successor requires its opposite direction"
            )
    from .selected_evidence_records import core_identity

    document = {
        "schema": DIRECTION_SCHEMA,
        "record_identity": saved.identity,
        "direction": direction,
        "starting_observation_identity": core_identity(observed),
        "starting_progress": observed["progress"],
        "node": node,
        "history": direction_references(prior),
    }
    raw = canonical_json_bytes(document)
    if (
        len(raw) + 128 > policy["maximum_record_bytes"]
        or sum(len(bytes.fromhex(item["raw"])) for item in prior) + len(raw) + 128
        > policy["maximum_bytes"]
    ):
        raise ValueError(
            "Evidence direction candidate exceeds its reserved byte budget"
        )
    if (
        not renewal
        and current is not None
        and not raw.startswith(bytes.fromhex(current["raw"]))
    ):
        raise ValueError("Evidence direction stage is not the expected current prefix")
    return name, raw


def require_direction_tip(saved, name, raw):
    if saved.to_dict()["schema"] == LEGACY_PUBLICATION_SCHEMA:
        return
    successor = saved.path.parent / next_direction_name(
        "sha256:" + hashlib.sha256(raw).hexdigest()
    )
    if os.path.lexists(successor):
        raise ValueError(
            "Evidence direction has a successor; explicit current recovery required"
        )
