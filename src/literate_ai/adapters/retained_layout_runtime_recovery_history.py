"""Bounded explicit runtime recovery history and fresh-successor planning.

Every hint has a producer's immutable physical frame and a finite set of native
stage/canonical/archive coordinates. Account for all of them before selecting a
current old hint. No recency choice, lease probe, owner restoration or cleanup.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes

from .retained_layout_directory_groups import observe_directory_group
from .retained_layout_recovery import _RECORD_BYTES, _names
from .retained_layout_recovery_plan import _current_source, _original
from .retained_layout_runtime_action import read_initial_runtime_publication
from .retained_layout_runtime_recovery import (
    _MAXIMUM,
    _SCHEMA,
    _location,
    _read_runtime_record,
    _stage_path,
)
from .retained_layout_runtime_recovery_plan import (
    InitialRuntimeRecoveryPlan,
    _published_directories,
    _record_frame,
)
from .retained_project_inputs import _directory_access, _root

_HISTORY_LIMIT = 16


def _key(physical, sha256):
    # Inodes may be reused after normal diagnostic retirement. Keep the exact
    # custody frame and content hash, with no timestamp-derived distinctions.
    stable = tuple(physical)
    return ":".join(str(value) for value in stable) + ":" + sha256


def _same_node(actual, expected, sha256, expected_sha256, *, moved=False):
    a, b = tuple(actual), tuple(expected)
    return a == b and sha256 == expected_sha256


def _history(root, publication, path, identity):
    frame = _record_frame(publication.path, "runtime.json", _RECORD_BYTES)

    def read(reference):
        saved = _read_runtime_record(
            reference["path"],
            root=root,
            publication=publication,
            publication_frame=frame,
            expected_identity=reference["identity"],
        )
        actual = _record_frame(saved.path, "recovery.json", _MAXIMUM)
        if tuple(actual["physical"]) != tuple(reference["record_physical"]):
            raise ValueError("Runtime recovery history record physical frame changed")
        return saved

    selected = _read_runtime_record(
        path,
        root=root,
        publication=publication,
        publication_frame=frame,
        expected_identity=identity,
    )
    document = selected.to_dict()
    previous = (
        [] if document["schema"] == _SCHEMA else document["reviewed_plan"]["history"]
    )
    if not isinstance(previous, list) or len(previous) >= _HISTORY_LIMIT:
        raise ValueError("Runtime recovery history exceeds its bound")
    selected_frame = _record_frame(selected.path, "recovery.json", _MAXIMUM)
    references = [
        *previous,
        {
            "path": str(selected.path),
            "identity": selected.identity,
            "record_physical": selected_frame["physical"],
        },
    ]
    seen = set()
    records = []
    for index, reference in enumerate(references):
        if not isinstance(reference, dict) or set(reference) != {
            "path",
            "identity",
            "record_physical",
        }:
            raise ValueError("Runtime recovery history reference fields differ")
        saved = read(reference)
        if saved.path in seen:
            raise ValueError("Runtime recovery history repeats a record")
        seen.add(saved.path)
        row = saved.to_dict()
        prefix = [] if row["schema"] == _SCHEMA else row["reviewed_plan"]["history"]
        if (row["schema"] == _SCHEMA and index != 0) or canonical_json_bytes(
            prefix
        ) != canonical_json_bytes(references[:index]):
            raise ValueError("Runtime recovery history prefix differs")
        records.append(saved)
    if _record_frame(publication.path, "runtime.json", _RECORD_BYTES) != frame:
        raise ValueError("Runtime publication changed during history read")
    return references, records, frame


def _retirement_evidence(root, publication, records):
    from .retained_layout_runtime_recovery_handoff import _read_recovered_evidence

    references, witnesses = [], {}
    for index, saved in enumerate(records):
        declared = saved.to_dict()["reviewed_plan"].get("recovered_observations", [])
        if (
            not isinstance(declared, list)
            or len(declared) > _HISTORY_LIMIT
            or len(declared) not in {len(references), len(references) + 1}
            or canonical_json_bytes(declared[: len(references)])
            != canonical_json_bytes(references)
        ):
            raise ValueError("Recovered observation history prefix differs")
        if len(declared) != len(references):
            row = declared[-1]
            if (
                index == 0
                or not isinstance(row, dict)
                or set(row)
                != {
                    "recovery_path",
                    "recovery_identity",
                    "observation_identity",
                    "observation_physical",
                }
            ):
                raise ValueError("Recovered observation history reference is invalid")
            previous = records[index - 1]
            if (
                row["recovery_path"] != str(previous.path)
                or row["recovery_identity"] != previous.identity
            ):
                raise ValueError("Recovered observation must name the immediate parent")
            origin, physical = _read_recovered_evidence(
                root, publication, previous, row["observation_identity"]
            )
            if decode_stat_stamp(row["observation_physical"]) != physical:
                raise ValueError("Recovered observation physical frame changed")
            witnesses[_key(origin.runtime[1].physical, origin.runtime[1].sha256)] = (
                origin
            )
        references = declared
    return references, witnesses


def _observe(root, publication, path, identity, *, retired_origin=None):
    references, records, publication_frame = _history(root, publication, path, identity)
    recovered_references, witnesses = _retirement_evidence(root, publication, records)
    initial = records[0].to_dict()
    metadata = publication.to_dict()["metadata"]
    primary_entry, original_hint = metadata
    if retired_origin is not None:
        from .retained_layout_runtime_origin import InitialRuntimeOrigin

        latest = records[-1].to_dict()
        if (
            type(retired_origin) is not InitialRuntimeOrigin
            or retired_origin.root != root
            or retired_origin.original_observation_identity
            != publication.to_dict()["source"]["observation_identity"]
            or not _same_node(
                encode_stat_stamp(retired_origin.runtime[1].physical),
                latest["fresh_physical"],
                retired_origin.runtime[1].sha256,
                hashlib.sha256(latest["diagnostic_content"].encode()).hexdigest(),
                moved=True,
            )
        ):
            raise ValueError("Retired runtime origin does not bind this recovery")
        retired_origin.current_paths(root)
        witnesses[
            _key(retired_origin.runtime[1].physical, retired_origin.runtime[1].sha256)
        ] = retired_origin
    primary_witnesses = [origin.runtime[0] for origin in witnesses.values()]
    if primary_witnesses and any(
        row != primary_witnesses[0] for row in primary_witnesses
    ):
        raise ValueError("Recovered observations disagree on the permanent primary")
    first_primary, first_hint = initial["runtime_before"]
    primary = {
        "key": _key(first_primary["physical"], primary_entry["sha256"]),
        "kind": "primary",
        "sha256": primary_entry["sha256"],
        "physical": first_primary["physical"],
        "optional": False,
        "candidates": [
            (
                "stage",
                _stage_path(publication, primary_entry),
                primary_entry["physical"],
                False,
            ),
            (
                "published",
                root / primary_entry["path"],
                encode_stat_stamp(primary_witnesses[0].physical)
                if primary_witnesses
                else first_primary["physical"],
                not primary_witnesses
                and first_primary["state"] == "staged"
                and primary_entry["group"] is None,
            ),
        ],
    }
    hint = {
        "key": _key(original_hint["physical"], original_hint["sha256"]),
        "kind": "hint",
        "sha256": original_hint["sha256"],
        "physical": original_hint["physical"],
        "optional": first_hint["state"] == "absent",
        "candidates": [],
    }
    if first_hint["state"] == "staged":
        hint["candidates"].append(
            (
                "stage",
                _stage_path(publication, original_hint),
                original_hint["physical"],
                False,
            )
        )
    if first_hint["state"] == "published" or (
        first_hint["state"] == "staged" and original_hint["group"] is not None
    ):
        hint["candidates"].append(
            ("published", root / original_hint["path"], first_hint["physical"], False)
        )
    pool = {primary["key"]: primary, hint["key"]: hint}
    for saved in records:
        document = saved.to_dict()
        before_primary, before_hint = document["runtime_before"]
        if not _same_node(
            before_primary["physical"],
            first_primary["physical"],
            before_primary["sha256"],
            primary_entry["sha256"],
            moved=first_primary["state"] == "staged" and primary_entry["group"] is None,
        ):
            raise ValueError("Runtime recovery history primary provenance differs")
        if before_hint["state"] != "absent":
            key = _key(before_hint["physical"], before_hint["sha256"])
            prior = pool.get(key)
            if (
                prior is None
                or prior["kind"] != "hint"
                or not _same_node(
                    before_hint["physical"],
                    prior["physical"],
                    before_hint["sha256"],
                    prior["sha256"],
                    moved=before_hint["state"] == "published",
                )
            ):
                raise ValueError("Runtime recovery history old-hint provenance differs")
            if before_hint["state"] == "staged" and key != hint["key"]:
                raise ValueError(
                    "An unused prior fresh stage cannot become the current owner"
                )
            if (
                before_hint["state"] == "published"
                or original_hint["group"] is not None
            ):
                prior["candidates"].append(
                    ("archived", saved.path / "archive", before_hint["physical"], True)
                )
        fresh = document["fresh_physical"]
        key = _key(
            fresh, hashlib.sha256(document["diagnostic_content"].encode()).hexdigest()
        )
        if key in pool:
            raise ValueError(
                "Runtime recovery history repeats a runtime file observation"
            )
        pool[key] = {
            "key": key,
            "kind": "hint",
            "physical": fresh,
            "sha256": hashlib.sha256(
                document["diagnostic_content"].encode()
            ).hexdigest(),
            "optional": key in witnesses,
            "candidates": [
                ("stage", saved.path / "fresh", fresh, False),
                (
                    "published",
                    root / original_hint["path"],
                    encode_stat_stamp(witnesses[key].runtime[1].physical)
                    if key in witnesses
                    else fresh,
                    key not in witnesses,
                ),
            ],
        }
    # A later attempt that actually observed an old canonical hint must retain
    # that node in its canonical/archive positions. Earlier handoff evidence
    # cannot explain a subsequently missing archive as normal hint cleanup.
    required = {
        _key(
            saved.to_dict()["runtime_before"][1]["physical"],
            saved.to_dict()["runtime_before"][1]["sha256"],
        )
        for saved in records
        if saved.to_dict()["runtime_before"][1]["state"] != "absent"
    }
    for key in required:
        pool[key]["optional"] = False
    artifacts = []
    blocked = []
    allowed_slots = set()
    for value in pool.values():
        candidates = []
        for state, candidate, physical, moved in value["candidates"]:
            observed = _location(candidate, physical, value["sha256"], moved=moved)
            candidates.append({"position": state, **observed})
            if state != "published":
                allowed_slots.add(candidate)
                if observed["state"] not in {"matching", "absent"}:
                    blocked.append("foreign-runtime-history-node")
        matching = [row for row in candidates if row["state"] == "matching"]
        state = (
            "absent"
            if not matching and value["optional"]
            else {"stage": "staged"}.get(
                matching[0]["position"], matching[0]["position"]
            )
            if len(matching) == 1
            else "conflict"
        )
        if state == "conflict":
            blocked.append("unresolved-runtime-history-node")
        if value["key"] in witnesses and state == "staged":
            blocked.append("retired-runtime-hint-is-staged")
        artifacts.append(
            {
                "key": value["key"],
                "kind": value["kind"],
                "sha256": value["sha256"],
                "state": state,
                "location": matching[0] if len(matching) == 1 else None,
                "locations": candidates,
            }
        )
    by_key = {row["key"]: row for row in artifacts}
    primary_now = by_key[primary["key"]]
    if witnesses and primary_now["state"] != "published":
        blocked.append("recovered-primary-not-published")
    active = [
        row
        for row in artifacts
        if row["kind"] == "hint" and row["state"] == "published"
    ]
    if len(active) > 1:
        blocked.append("multiple-current-runtime-hints")
    canonical_hint = _location(root / original_hint["path"], None, "")
    if not active and canonical_hint["state"] != "absent":
        blocked.append("foreign-canonical-runtime-hint")
    known = []
    for value, name in (
        (primary_now, primary_entry["path"]),
        *((row, original_hint["path"]) for row in active),
    ):
        if value["state"] == "published":
            known.append({**value["location"], "path": name, "state": "matching"})
    source = _current_source(
        root,
        _original(publication.to_dict()["source"]),
        publication.to_dict(),
        [],
        known,
    )
    if source["original_unchanged"] is not True:
        blocked.append("original-source-changed")
    for saved in records:
        with _directory_access(saved.path) as access:
            names = _names(access.directory(())[0], 8)
        for name in names - {"recovery.json"}:
            if saved.path / name not in allowed_slots:
                blocked.append("foreign-runtime-history-staging")
    initial_record = publication.to_dict()
    with _directory_access(publication.path / "files") as access:
        expected = {row["payload"] for row in metadata if row["group"] is None} | {
            row["payload"] for row in initial_record["groups"]
        }
        if _names(access.directory(())[0], 4) - expected:
            blocked.append("foreign-runtime-history-staging")
    for entry in metadata:
        candidate = _stage_path(publication, entry)
        if candidate not in allowed_slots and os.path.lexists(candidate):
            blocked.append("foreign-original-runtime-stage")
    directories = []
    if primary_now["state"] == "staged" and initial_record["groups"]:
        group = initial_record["groups"][0]
        observe_directory_group(
            publication.path / "files" / group["payload"], group, metadata
        )
    elif primary_now["state"] == "published":
        directories = _published_directories(root, initial_record)
        if any(not row["matches_recorded_node"] for row in directories):
            blocked.append("runtime-directory-node-changed")
        if any(
            os.path.lexists(publication.path / "files" / group["payload"])
            for group in initial_record["groups"]
        ):
            blocked.append("foreign-original-runtime-stage")
    current = records[-1]
    document = current.to_dict()

    def views(value, *, old=False):
        if value is None:
            return {
                "state": "absent",
                "stage": {"state": "not-selected"},
                "target": canonical_hint,
                "archive": _location(current.path / "archive", None, ""),
            }
        stages = [row for row in value["locations"] if row["position"] == "stage"]
        target = next(
            (row for row in value["locations"] if row["position"] == "published"),
            {"state": "not-planned"},
        )
        archive = next(
            (
                row
                for row in value["locations"]
                if row["path"] == str(current.path / "archive")
            ),
            {"state": "not-planned"},
        )
        if (
            old
            and value["state"] == "archived"
            and value["location"]["path"] != str(current.path / "archive")
        ):
            blocked.append("active-old-hint-is-already-retired")
        return {
            "state": value["state"],
            "stage": stages[0] if stages else {"state": "not-planned"},
            "target": target,
            "archive": archive,
        }

    before_old = document["runtime_before"][1]
    old = (
        None
        if before_old["state"] == "absent"
        else by_key[_key(before_old["physical"], before_old["sha256"])]
    )
    fresh = by_key[
        _key(
            document["fresh_physical"],
            hashlib.sha256(document["diagnostic_content"].encode()).hexdigest(),
        )
    ]
    if fresh["state"] not in (
        {"published", "absent"}
        if retired_origin is not None
        else {"staged", "published"}
    ):
        blocked.append("active-fresh-hint-location-differs")
    if primary_now["state"] == "staged" and (
        by_key[hint["key"]]["state"] != "staged" or active
    ):
        blocked.append("runtime-effect-order-differs")
    if fresh["state"] == "published" and (
        primary_now["state"] != "published"
        or (old is not None and old["state"] == "published")
    ):
        blocked.append("runtime-effect-order-differs")
    result = {
        "schema": "literate-ai/initial-runtime-recovery-history-observation@1",
        "recovery_identity": current.identity,
        "history": references,
        "recovered_observations": recovered_references,
        "publication_record": publication_frame,
        "primary": views(primary_now),
        "old_diagnostic": views(old, old=True),
        "fresh_diagnostic": views(fresh),
        "artifacts": artifacts,
        "directories": directories,
        "source": source,
        "blocked_reasons": sorted(set(blocked)),
        "live_custody_checked": False,
        "mutation_authorized": False,
    }
    # Bracket all record observations as well as the publication header.
    closing, _, closing_frame = _history(root, publication, path, identity)
    if (
        canonical_json_bytes(closing) != canonical_json_bytes(references)
        or closing_frame != publication_frame
    ):
        raise ValueError("Runtime recovery history changed during observation")
    return result, records


def _inspect_runtime_recovery_history(
    project_root,
    publication_path,
    recovery_path,
    *,
    expected_publication_identity,
    expected_recovery_identity,
    retired_origin=None,
):
    """Read the selected finite history twice, with no advisory lease probes."""
    root = _root(Path(project_root))
    publication = read_initial_runtime_publication(
        publication_path,
        project_root=root,
        expected_identity=expected_publication_identity,
    )
    result, _ = _observe(
        root,
        publication,
        recovery_path,
        expected_recovery_identity,
        retired_origin=retired_origin,
    )
    closing, _ = _observe(
        root,
        publication,
        recovery_path,
        expected_recovery_identity,
        retired_origin=retired_origin,
    )
    if canonical_json_bytes(result) != canonical_json_bytes(closing):
        raise ValueError("Runtime recovery history state changed during observation")
    if (
        read_initial_runtime_publication(
            publication_path,
            project_root=root,
            expected_identity=expected_publication_identity,
        )
        != publication
    ):
        raise ValueError("Runtime publication changed during history inspection")
    return result


def inspect_runtime_recovery_history(
    project_root,
    publication_path,
    recovery_path,
    *,
    expected_publication_identity,
    expected_recovery_identity,
):
    return _inspect_runtime_recovery_history(
        project_root,
        publication_path,
        recovery_path,
        expected_publication_identity=expected_publication_identity,
        expected_recovery_identity=expected_recovery_identity,
    )


def plan_runtime_recovery_successor(
    project_root,
    publication_path,
    recovery_path,
    *,
    expected_publication_identity,
    expected_recovery_identity,
    expected_observation_identity=None,
):
    """Plan a new diagnostic; never adopt a previous attempt's leased/PID hint."""
    root = _root(Path(project_root))
    publication = read_initial_runtime_publication(
        publication_path,
        project_root=root,
        expected_identity=expected_publication_identity,
    )
    origin, recovered_reference = None, None
    if expected_observation_identity is not None:
        from .retained_layout_runtime_recovery_handoff import _read_recovered_evidence

        _, selected, _ = _history(
            root, publication, recovery_path, expected_recovery_identity
        )
        origin, physical = _read_recovered_evidence(
            root, publication, selected[-1], expected_observation_identity
        )
        origin.current_paths(root)
        recovered_reference = {
            "recovery_path": str(selected[-1].path),
            "recovery_identity": selected[-1].identity,
            "observation_identity": expected_observation_identity,
            "observation_physical": encode_stat_stamp(physical),
        }
    observed = _inspect_runtime_recovery_history(
        root,
        publication.path,
        recovery_path,
        expected_publication_identity=publication.identity,
        expected_recovery_identity=expected_recovery_identity,
        retired_origin=origin,
    )
    _, records, _ = _history(
        root, publication, recovery_path, expected_recovery_identity
    )
    first_plan = records[0].to_dict()["reviewed_plan"]
    metadata = publication.to_dict()["metadata"]
    primary = next(row for row in observed["artifacts"] if row["kind"] == "primary")
    selected_old = next(
        (
            row
            for row in observed["artifacts"]
            if row["kind"] == "hint" and row["state"] == "published"
        ),
        None,
    )
    if primary["state"] == "staged" and metadata[1]["group"] is not None:
        selected_old = next(
            row
            for row in observed["artifacts"]
            if row["key"] == _key(metadata[1]["physical"], metadata[1]["sha256"])
        )
    frames = []
    for index, value in enumerate((primary, selected_old)):
        state = "absent" if value is None else value["state"]
        frames.append(
            {
                "state": state,
                "path": str(root / metadata[index]["path"])
                if value is None
                else value["location"]["path"]
                if value["location"] is not None
                else str(root / metadata[index]["path"]),
                "physical": None
                if value is None or value["location"] is None
                else value["location"]["physical"],
                "sha256": metadata[index]["sha256"]
                if value is None
                else value["sha256"],
            }
        )
    blocked = list(observed["blocked_reasons"])
    if len(observed["history"]) >= _HISTORY_LIMIT:
        blocked.append("runtime-recovery-history-bound")
    document = {
        "schema": "literate-ai/initial-runtime-recovery-plan@2",
        "project_root": str(root),
        "publication_path": str(publication.path),
        "publication_identity": publication.identity,
        "publication_record": observed["publication_record"],
        "handoff_observation_identity": first_plan["handoff_observation_identity"],
        "handoff_observation": first_plan["handoff_observation"],
        "original_observation_identity": first_plan["original_observation_identity"],
        "history": observed["history"],
        "recovered_observations": [
            *observed["recovered_observations"],
            *([] if recovered_reference is None else [recovered_reference]),
        ],
        "acknowledged_recovered_observation_identity": expected_observation_identity,
        "history_observation_identity": canonical_identity(observed).uri,
        "runtime_frames": frames,
        "source": observed["source"],
        "blocked_reasons": sorted(set(blocked)),
        "live_custody_checked": False,
        "mutation_authorized": False,
    }
    return InitialRuntimeRecoveryPlan(
        canonical_identity(document).uri, canonical_json_bytes(document)
    )
