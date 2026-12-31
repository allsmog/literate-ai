"""Immutable pre-effect recovery records, without recovery apply or admission.

Publish a bounded canonical record outside the project under existing live
primary/intent-or-action custody. Historical read-back grants no live owner.
Recovery effects require the separate live three-lease execution owner.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .exclusive_file import publish_file_between_owned_parents_exclusive
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _fill_file,
    _private_directory,
    _read_file,
    read_layout_recovery_intent,
)
from .retained_layout_recovery_custody import InitialLayoutRecoveryCustody
from .retained_project_inputs import _directory_access, _root

_SCHEMA = "literate-ai/initial-layout-recovery-journal@1"
_PLAN_SCHEMA = "literate-ai/initial-layout-recovery-journal@2"


@dataclass(frozen=True, slots=True)
class StoredInitialRecoveryJournal:
    """Immutable observation data; no saved flag can restore a live lease."""

    path: Path
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _journal_path(intent_path, intent_identity, reviewed_plan_identity=None):
    digest = ContentIdentity.parse_uri(intent_identity).digest
    if reviewed_plan_identity is not None:
        ContentIdentity.parse_uri(reviewed_plan_identity)
        digest = canonical_identity(
            {
                "schema": _PLAN_SCHEMA,
                "intent_identity": intent_identity,
                "reviewed_recovery_plan_identity": reviewed_plan_identity,
            }
        ).digest
        return intent_path.parent / ("recover-plan-" + digest + ".json")
    return intent_path.parent / ("recover-" + digest + ".json")


def _check_document(document, *, root, intent, store_node, record_node):
    fields = {
        "schema",
        "project_root",
        "intent_identity",
        "intent_path",
        "store_node",
        "record_node",
        "reviewed_recovery_plan_identity",
        "reviewed_recovery_plan",
        "mutation_authorized",
    }
    if (
        not isinstance(document, dict)
        or set(document) != fields
        or document["schema"] not in {_SCHEMA, _PLAN_SCHEMA}
        or document["project_root"] != str(root)
        or document["intent_path"] != str(intent.path)
        or document["intent_identity"] != intent.identity
        or document["store_node"] != encode_stat_stamp(store_node)
        or document["record_node"] != encode_stat_stamp(record_node)
        or document["mutation_authorized"] is not False
    ):
        raise ValueError("Recovery journal identity or physical bindings differ")
    plan = document["reviewed_recovery_plan"]
    if (
        not isinstance(plan, dict)
        or plan.get("schema") != "literate-ai/initial-layout-recovery-plan@1"
        or canonical_identity(plan).uri != document["reviewed_recovery_plan_identity"]
        or plan.get("project_root") != str(root)
        or plan.get("intent_identity") != intent.identity
        or plan.get("direction") not in {"rollback", "finish"}
        or plan.get("blocked_reasons") != []
        or plan.get("mutation_authorized") is not False
        or plan.get("live_custody_checked") is not False
        or plan.get("apply_implemented") is not False
        or not isinstance(plan.get("source"), dict)
        or plan["source"].get("original_unchanged") is not True
    ):
        raise ValueError("Recovery journal reviewed plan binding differs")


def read_initial_recovery_journal(
    path: Path,
    *,
    project_root: Path,
    intent_path: Path,
    expected_intent_identity: str,
    expected_identity: str,
) -> StoredInitialRecoveryJournal:
    """Read historical bounded data; do not probe leases or grant recovery."""
    if os.name == "nt":
        raise ValueError("Initial recovery journals require POSIX")
    ContentIdentity.parse_uri(expected_identity)
    root, path = _root(Path(project_root)), Path(path)
    intent = read_layout_recovery_intent(
        intent_path, project_root=root, expected_identity=expected_intent_identity
    )
    if path.parent != intent.path.parent:
        raise ValueError("Recovery journal is not at its canonical path")
    store_node = _private_directory(path.parent)
    with _directory_access(path.parent) as access:
        descriptor = access.directory(())[0]
        raw, physical = _read_file(descriptor, path.name, _RECORD_BYTES)
        if physical[7] != os.getuid() or stat.S_IMODE(physical[2]) != 0o600:
            raise ValueError("Recovery journal must be private and owned")
        document = json.loads(raw)
        if (
            canonical_json_bytes(document) != raw
            or canonical_identity(document).uri != expected_identity
        ):
            raise ValueError("Recovery journal content identity differs")
        _check_document(
            document,
            root=root,
            intent=intent,
            store_node=store_node,
            record_node=physical[:3],
        )
        expected_path = _journal_path(
            intent.path,
            intent.identity,
            document["reviewed_recovery_plan_identity"]
            if document["schema"] == _PLAN_SCHEMA
            else None,
        )
        if path != expected_path:
            raise ValueError("Recovery journal is not at its canonical plan-bound path")
        closing, closing_physical = _read_file(descriptor, path.name, _RECORD_BYTES)
        if closing != raw or closing_physical != physical:
            raise ValueError("Recovery journal changed during reading")
        access.directory(())
    return StoredInitialRecoveryJournal(path, expected_identity, raw)


def prepare_initial_recovery_journal(
    custody: InitialLayoutRecoveryCustody,
    *,
    expected_plan_identity: str,
) -> StoredInitialRecoveryJournal:
    """Persist the exact acknowledged plan; never move project metadata here."""
    if os.name == "nt":
        raise ValueError("Initial recovery journals require POSIX")
    if type(custody) is not InitialLayoutRecoveryCustody:
        raise TypeError("Recovery journal requires live recovery custody")
    custody.revalidate()
    if custody.plan.identity != expected_plan_identity:
        raise ValueError("Recovery journal plan acknowledgement differs")
    plan = custody.plan.to_dict()
    intent = read_layout_recovery_intent(
        custody.intent_path,
        project_root=custody.root,
        expected_identity=plan["intent_identity"],
    )
    path = _journal_path(intent.path, intent.identity, custody.plan.identity)
    store_node = _private_directory(path.parent)
    document = {
        "schema": _PLAN_SCHEMA,
        "project_root": str(custody.root),
        "intent_identity": intent.identity,
        "intent_path": str(intent.path),
        "store_node": encode_stat_stamp(store_node),
        "record_node": (0, 0, stat.S_IFREG | 0o600),
        "reviewed_recovery_plan_identity": custody.plan.identity,
        "reviewed_recovery_plan": plan,
        "mutation_authorized": False,
    }
    # Leave room for bounded native integer identities before allocating a stage.
    if len(canonical_json_bytes(document)) > _RECORD_BYTES - 256:
        raise ValueError("Recovery journal exceeds its record bound")
    with _directory_access(path.parent) as access:
        parent = access.directory(())[0]
        if os.path.lexists(path):
            raise FileExistsError("Recovery journal exists; explicit resume required")
        custody.revalidate()
        name = ".recovery-stage-" + secrets.token_hex(12)
        descriptor = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=parent,
        )
        try:
            os.fchmod(descriptor, 0o600)
            document["record_node"] = encode_stat_stamp(
                _file_stamp(os.fstat(descriptor))[:3]
            )
            raw = canonical_json_bytes(document)
            if len(raw) > _RECORD_BYTES:
                raise ValueError("Recovery journal exceeds its record bound")
            physical = _fill_file(descriptor, parent, name, raw, 0o600)
        finally:
            os.close(descriptor)
        os.fsync(parent)
        custody.revalidate()
        access.directory(())
        publish_file_between_owned_parents_exclusive(
            path.parent / name,
            path,
            expected_source=physical,
            expected_source_parent=store_node,
            expected_destination_parent=store_node,
            expected_identity="sha256:" + hashlib.sha256(raw).hexdigest(),
            maximum_bytes=_RECORD_BYTES,
        )
        access.directory(())
        custody.revalidate()
        stored = read_initial_recovery_journal(
            path,
            project_root=custody.root,
            intent_path=intent.path,
            expected_intent_identity=intent.identity,
            expected_identity=canonical_identity(document).uri,
        )
        custody.revalidate()
        return stored
