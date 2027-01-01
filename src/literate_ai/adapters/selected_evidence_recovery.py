"""Explicit fresh-process finish/rollback of one evidence-publication attempt."""

from __future__ import annotations

import json
import os
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai._portable_lock import acquire_file_lock, release_file_lock
from literate_ai.contracts import canonical_identity, canonical_json_bytes

from .exclusive_file import (
    file_observation_stamp,
    publish_file_between_owned_parents_exclusive,
)
from .lifecycle_lock import project_lifecycle_lock_path
from .retained_layout_recovery import _RECORD_BYTES, _fill_file, _read_file
from .retained_layout_recovery_custody import _pin
from .retained_project_inputs import _directory_access
from .selected_evidence_directions import (
    LEGACY_PUBLICATION_SCHEMA,
    direction_candidate,
    direction_policy,
    require_direction_tip,
)
from .selected_evidence_publication import (
    _project_parent,
    _start_execution,
    _sync_recovery_namespace,
)
from .selected_evidence_records import (
    observation_identity,
    observe_evidence_publication,
    read_evidence_publication,
)


@dataclass(frozen=True, slots=True)
class EvidencePublicationRecoveryPlan:
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)

    @property
    def identity(self):
        return canonical_identity(self.to_dict()).uri


@dataclass(frozen=True, slots=True)
class EvidenceDirectionRenewalPlan(EvidencePublicationRecoveryPlan):
    """A passive opposite-direction proposal, not a saved execution owner."""


def _plan(project_root, store, expected_record_identity, direction, *, renewal):
    saved = read_evidence_publication(
        store, project_root=project_root, expected_identity=expected_record_identity
    )
    observed = observe_evidence_publication(saved)
    name, raw = direction_candidate(saved, observed, direction, renewal=renewal)
    legacy = saved.to_dict()["schema"] == LEGACY_PUBLICATION_SCHEMA
    document = {
        "schema": "literate-ai/selected-evidence-direction-renewal-plan@1"
        if renewal
        else "literate-ai/selected-evidence-recovery-plan@1"
        if legacy
        else "literate-ai/selected-evidence-recovery-plan@2",
        "project_root": saved.to_dict()["project_root"],
        "record_path": str(saved.path),
        "record_identity": saved.identity,
        "direction": direction,
        "observation_identity": observation_identity(observed),
        "direction_bytes": raw.hex(),
        "qualified": False,
        "mutation_authorized": False,
    }
    if not legacy:
        document["direction_name"] = name
    return (
        EvidenceDirectionRenewalPlan if renewal else EvidencePublicationRecoveryPlan
    )(canonical_json_bytes(document))


def plan_evidence_publication_recovery(
    project_root, store, *, expected_record_identity, direction
):
    """Review current-direction continuation, including an unfinished successor."""
    return _plan(
        project_root, store, expected_record_identity, direction, renewal=False
    )


def plan_evidence_direction_renewal(
    project_root, store, *, expected_record_identity, direction
):
    """Review one bounded opposite successor without source or metadata effects."""
    return _plan(project_root, store, expected_record_identity, direction, renewal=True)


def _check_pin(pin):
    access, descriptor, name, physical, content = pin
    if (
        _read_file(access.directory(())[0], name, _RECORD_BYTES) != (content, physical)
        or file_observation_stamp(os.fstat(descriptor)) != physical
    ):
        raise ValueError("Evidence recovery live lease changed")
    access.require_current()


def _pin_ancestor(stack, saved, access, entry):
    """Lease every history inode while sharing its already pinned directory."""
    parent = access.directory(())[0]
    descriptor = os.open(
        entry["name"],
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
        dir_fd=parent,
    )
    stack.callback(os.close, descriptor)
    raw, physical = _read_file(
        parent, entry["name"], direction_policy(saved.to_dict())["maximum_record_bytes"]
    )
    if (
        physical != decode_stat_stamp(entry["physical"])
        or raw.hex() != entry["raw"]
        or file_observation_stamp(os.fstat(descriptor)) != physical
    ):
        raise ValueError("Evidence history changed before its lease")
    acquire_file_lock(descriptor, saved.path.parent / entry["name"], timeout_seconds=0)
    stack.callback(release_file_lock, descriptor)
    return access, descriptor, entry["name"], physical, raw


def _direction_lease(stack, saved, observed, raw, *, name="direction.json"):
    access = stack.enter_context(_directory_access(saved.path.parent))
    parent = access.directory(())[0]
    maximum = direction_policy(saved.to_dict())["maximum_record_bytes"]
    existing = next(
        (
            entry
            for entry in observed.get("direction_history", [])
            if entry["name"] == name
        ),
        None,
    )
    if saved.to_dict()["schema"] == LEGACY_PUBLICATION_SCHEMA:
        existing = observed["direction"]
    descriptor = os.open(
        name,
        os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT | os.O_EXCL if existing is None else 0),
        0o600,
        dir_fd=parent,
    )
    stack.callback(os.close, descriptor)
    acquire_file_lock(descriptor, saved.path.parent / name, timeout_seconds=0)
    stack.callback(release_file_lock, descriptor)
    if existing is None:
        os.fchmod(descriptor, 0o600)
        document = json.loads(raw)
        node = file_observation_stamp(os.fstat(descriptor))
        document["node"] = encode_stat_stamp([node[i] for i in (0, 1, 2, 7, 8)])
        raw = canonical_json_bytes(document)
        if len(raw) > maximum:
            raise ValueError("Evidence direction exceeds its reserved byte bound")
        physical = _fill_file(descriptor, parent, name, raw, 0o600)
    else:
        before_raw, before = _read_file(parent, name, maximum)
        if (
            before != decode_stat_stamp(existing["physical"])
            or before_raw.hex() != existing["raw"]
            or file_observation_stamp(os.fstat(descriptor)) != before
            or not raw.startswith(before_raw)
        ):
            raise ValueError("Evidence direction stage changed before continuation")
        os.lseek(descriptor, 0, os.SEEK_END)
        remaining = memoryview(raw)[len(before_raw) :]
        while remaining:
            count = os.write(descriptor, remaining)
            if count <= 0:
                raise OSError("Evidence direction append made no progress")
            remaining = remaining[count:]
        os.fsync(descriptor)
        physical = file_observation_stamp(os.fstat(descriptor))
        if physical[:3] + physical[4:] != before[:3] + before[4:] or _read_file(
            parent, name, maximum
        ) != (raw, physical):
            raise ValueError("Evidence direction stage changed during continuation")
    os.fsync(parent)
    return access, descriptor, name, physical, raw


def recover_evidence_publication(plan, *, expected_plan_identity, acknowledge):
    """Continue the exact current journal under fresh canonical/history leases."""
    return _recover(
        plan,
        expected_plan_identity=expected_plan_identity,
        acknowledge=acknowledge,
        renewal=False,
    )


def renew_evidence_publication_direction(plan, *, expected_plan_identity, acknowledge):
    """Publish and execute the exact reviewed opposite causal successor."""
    return _recover(
        plan,
        expected_plan_identity=expected_plan_identity,
        acknowledge=acknowledge,
        renewal=True,
    )


def _recover(plan, *, expected_plan_identity, acknowledge, renewal):
    if acknowledge is not True:
        raise ValueError("Evidence recovery requires acknowledgement")
    if (
        type(plan)
        is not (
            EvidenceDirectionRenewalPlan if renewal else EvidencePublicationRecoveryPlan
        )
        or plan.identity != expected_plan_identity
    ):
        raise ValueError("Evidence recovery acknowledgement differs")
    document = plan.to_dict()
    root, path = Path(document["project_root"]), Path(document["record_path"])
    planner = (
        plan_evidence_direction_renewal
        if renewal
        else plan_evidence_publication_recovery
    )
    fresh = planner(
        root,
        path.parent,
        expected_record_identity=document["record_identity"],
        direction=document["direction"],
    )
    if fresh != plan:
        raise ValueError("Evidence recovery plan is stale")
    saved = read_evidence_publication(
        path.parent, project_root=root, expected_identity=document["record_identity"]
    )
    record = saved.to_dict()
    observed = observe_evidence_publication(saved)
    pid = os.getpid()
    with ExitStack() as stack:
        primary = _pin(
            stack,
            project_lifecycle_lock_path(root),
            expected_physical=record["runtime"][0]["physical"],
            primary=True,
        )
        journal = _pin(
            stack,
            saved.path,
            expected_physical=observed["record_frame"],
            expected_identity=saved.identity,
        )
        if (
            planner(
                root,
                path.parent,
                expected_record_identity=saved.identity,
                direction=document["direction"],
            )
            != plan
        ):
            raise ValueError("Evidence recovery changed while acquiring leases")
        name = document.get("direction_name", "direction.json")
        ancestors = []
        for entry in observed.get("direction_history", []):
            if entry["name"] != name:
                ancestors.append(_pin_ancestor(stack, saved, journal[0], entry))
        if (
            planner(
                root,
                path.parent,
                expected_record_identity=saved.identity,
                direction=document["direction"],
            )
            != plan
        ):
            raise ValueError(
                "Evidence history changed while acquiring all journal leases"
            )
        os.fsync(journal[1])
        _sync_recovery_namespace(saved, primary[1])
        direction_pin = _direction_lease(
            stack,
            saved,
            observed,
            bytes.fromhex(document["direction_bytes"]),
            name=name,
        )
        hint_pin = None

        def check():
            if os.getpid() != pid:
                raise ValueError("Evidence recovery belongs to another process")
            for pin in (primary, journal, *ancestors, direction_pin):
                _check_pin(pin)
            require_direction_tip(saved, name, direction_pin[4])
            if hint_pin is not None and file_observation_stamp(
                os.fstat(hint_pin[1])
            ) != decode_stat_stamp(record["runtime"][1]["physical"]):
                raise ValueError("Evidence recovery diagnostic lease changed")

        check()
        current = observe_evidence_publication(saved)
        if (
            current["progress"] != observed["progress"]
            or current["project_identity"] != observed["project_identity"]
            or current["runtime_position"] != observed["runtime_position"]
        ):
            raise ValueError(
                "Evidence recovery frontier changed during direction publication"
            )
        if current["runtime_position"] == "project":
            hint = record["runtime"][1]
            hint_pin = _pin(
                stack, root / hint["path"], expected_physical=hint["physical"]
            )
            check()
            if observe_evidence_publication(saved) != current:
                raise ValueError("Evidence recovery diagnostic changed before archive")
            publish_file_between_owned_parents_exclusive(
                root / hint["path"],
                path.parent / "runtime-owner.json",
                expected_source=decode_stat_stamp(hint["physical"]),
                expected_source_parent=decode_stat_stamp(
                    _project_parent(record, hint["path"])[:3]
                ),
                expected_destination_parent=decode_stat_stamp(
                    record["store_frames"]["."][:3]
                ),
                expected_identity="sha256:" + hint["sha256"],
                maximum_bytes=hint["physical"][3],
            )
            check()
            observe_evidence_publication(saved)
        observed = _start_execution(
            stack, saved, document["direction"], check
        ).execute()
        check()
        return {
            "state": "evidence-recovery-complete",
            "direction": document["direction"],
            "record_path": str(saved.path),
            "record_identity": saved.identity,
            "observation": observed,
            "qualified": False,
            "mutation_authorized": False,
        }
