"""Acknowledged journal-bound metadata recovery, without layout admission.

The journal already persists all exact pre-effect publication frames. Hold the
canonical primary, action and journal leases through every native effect and
closing observation. Keep the journal, stages and old diagnostics on all paths.
"""

from __future__ import annotations

import os
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .exclusive_directory import publish_directory_between_owned_parents_exclusive
from .exclusive_file import publish_file_between_owned_parents_exclusive
from .lifecycle_lock import project_lifecycle_lock_path
from .retained_layout_action import _freeze
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _read_file,
    read_layout_recovery_intent,
)
from .retained_layout_recovery_custody import _pin
from .retained_layout_recovery_plan import (
    InitialLayoutRecoveryPlan,
    _original,
    _read_action,
)
from .retained_layout_recovery_resume_plan import plan_initial_journal_recovery
from .retained_project_inputs import _root

_KEY = object()


@dataclass(slots=True)
class _ExecutionState:
    expected: InitialLayoutRecoveryPlan
    active: bool = True
    started: bool = False


def _without_parent_times(value):
    if isinstance(value, list):
        return [_without_parent_times(item) for item in value]
    result = dict(value)
    if "state" in result and "parent" in result:
        result["parent"] = result["parent"][:3]
    for side in ("stage", "target"):
        if side in result:
            result[side] = _without_parent_times(result[side])
    return result


class InitialMetadataRecoveryExecution:
    """Live process-local owner; saved observations cannot construct this scope."""

    __slots__ = (
        "root",
        "intent_path",
        "journal_path",
        "record",
        "path",
        "pid",
        "_pins",
        "_state",
    )

    def __setattr__(self, name, value):
        raise AttributeError("Recovery execution bindings are immutable")

    def __init__(
        self, key, root, intent_path, journal_path, action_path, record, pins, plan
    ):
        if key is not _KEY:
            raise TypeError("Recovery execution must be acquired live")
        for name, value in {
            "root": root,
            "intent_path": intent_path,
            "journal_path": journal_path,
            "record": _freeze(record),
            "path": action_path,
            "pid": os.getpid(),
            "_pins": tuple(pins),
            "_state": _ExecutionState(plan),
        }.items():
            object.__setattr__(self, name, value)

    def __reduce__(self):
        raise TypeError("Recovery execution cannot be serialized")

    def _check_pins(self):
        if not self._state.active or self.pid != os.getpid():
            raise ValueError("Recovery execution is no longer live")
        for access, descriptor, name, physical, content in self._pins:
            parent = access.directory(())[0]
            raw, observed = _read_file(parent, name, _RECORD_BYTES)
            if (
                observed != physical
                or _file_stamp(os.fstat(descriptor)) != physical
                or raw != content
            ):
                raise ValueError("Recovery execution lease node or bytes changed")
            access.directory(())

    def inspect(self):
        """Return current observations even after a failed native operation."""
        self._check_pins()
        document = self._state.expected.to_dict()
        current = plan_initial_journal_recovery(
            self.root,
            self.intent_path,
            self.journal_path,
            expected_intent_identity=document["intent_identity"],
            expected_journal_identity=document["journal"]["identity"],
        )
        self._check_pins()
        return current

    def revalidate(self):
        current = self.inspect()
        if current != self._state.expected or current.to_dict()["blocked_reasons"]:
            raise ValueError(
                "Acknowledged recovery execution state is stale or blocked"
            )
        return current

    def recover_all(self):
        """Recover metadata only; retain runtime files, records and diagnostics."""
        self.revalidate()
        if self._state.started:
            raise ValueError(
                "Recovery execution already started; explicit resume required"
            )
        self._state.started = True
        entries = {
            row["path"]: row for row in self.record["metadata"] if row["group"] is None
        }
        entries.update({row["path"]: row for row in self.record["groups"]})
        for name in sorted(entries):
            document = self.revalidate().to_dict()
            step = next(row for row in document["steps"] if row["path"] == name)
            if step["proposed_operation"] in {"retain-stage", "retain-published"}:
                continue
            rollback = step["proposed_operation"] == "return-to-stage"
            if step["proposed_operation"] not in {
                "return-to-stage",
                "publish-exclusive",
            }:
                raise ValueError("Recovery publication state is unresolved")
            entry = entries[name]
            stage, target = self.path / "files" / entry["payload"], self.root / name
            source, destination = (target, stage) if rollback else (stage, target)
            present = step["target" if rollback else "stage"]
            absent = step["stage" if rollback else "target"]
            parents = {
                "expected_source_parent": decode_stat_stamp(present["parent"][:3]),
                "expected_destination_parent": decode_stat_stamp(absent["parent"][:3]),
            }
            if step["kind"] == "directory-group":
                publish_directory_between_owned_parents_exclusive(
                    source,
                    destination,
                    expected_source=decode_stat_stamp(present["physical"][:3]),
                    **parents,
                )
            else:
                publish_file_between_owned_parents_exclusive(
                    source,
                    destination,
                    expected_source=decode_stat_stamp(present["physical"]),
                    expected_identity="sha256:" + entry["sha256"],
                    maximum_bytes=entry["size"] or 1,
                    **parents,
                )
            after = self.inspect()
            observed = after.to_dict()
            wanted = "staged" if rollback else "published"
            if (
                observed["blocked_reasons"]
                or any(
                    row["state"] != wanted
                    if row["path"] == name
                    else _without_parent_times(row) != _without_parent_times(old)
                    for old, row in zip(
                        document["steps"], observed["steps"], strict=True
                    )
                )
                or _without_parent_times(document["runtime"])
                != _without_parent_times(observed["runtime"])
            ):
                raise ValueError("Recovery changed an unexpected node or source state")
            self._state.expected = after
        return self.revalidate()


@contextmanager
def acquire_initial_metadata_recovery(
    project_root: Path,
    intent_path: Path,
    journal_path: Path,
    *,
    plan: InitialLayoutRecoveryPlan,
    expected_plan_identity: str,
    acknowledge: bool,
):
    """Acquire all three existing leases in order, then revalidate exact state."""
    if os.name == "nt":
        raise ValueError("Initial metadata recovery execution requires POSIX")
    if acknowledge is not True or type(plan) is not InitialLayoutRecoveryPlan:
        raise ValueError("Metadata recovery requires an acknowledged typed plan")
    document = plan.to_dict()
    if (
        canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_plan_identity
        or document.get("schema")
        != "literate-ai/initial-layout-journal-recovery-plan@1"
        or document["blocked_reasons"]
    ):
        raise ValueError("Metadata recovery plan identity differs or is blocked")
    root, intent_path, journal_path = (
        _root(Path(project_root)),
        _root(Path(intent_path)),
        Path(journal_path),
    )
    current = plan_initial_journal_recovery(
        root,
        intent_path,
        journal_path,
        expected_intent_identity=document["intent_identity"],
        expected_journal_identity=document["journal"]["identity"],
    )
    if current != plan:
        raise ValueError("Acknowledged metadata recovery plan is stale")
    if document["action"].get("state") == "absent":
        raise ValueError("Metadata recovery execution requires a published action")
    intent = read_layout_recovery_intent(
        intent_path, project_root=root, expected_identity=document["intent_identity"]
    )
    action_path = intent.path.parent / (
        "action-" + ContentIdentity.parse_uri(intent.identity).digest
    )
    record, _ = _read_action(
        action_path, root, intent, _original(intent.to_dict()["source"])
    )
    primary = project_lifecycle_lock_path(root)
    runtime = next(
        (row for row in document["runtime"] if root / row["path"] == primary), None
    )
    if runtime is None or runtime["state"] != "matching":
        raise ValueError("Metadata recovery requires the existing recorded primary")
    with ExitStack() as stack:
        pins = [
            _pin(stack, primary, expected_physical=runtime["physical"], primary=True),
            _pin(
                stack,
                action_path / "action.json",
                expected_physical=document["action"]["physical"],
                expected_identity=document["action"]["identity"],
            ),
            _pin(
                stack,
                journal_path,
                expected_physical=document["journal"]["physical"],
                expected_identity=document["journal"]["identity"],
            ),
        ]
        owner = InitialMetadataRecoveryExecution(
            _KEY, root, intent_path, journal_path, action_path, record, pins, plan
        )
        try:
            owner.revalidate()
            yield owner
        finally:
            owner._state.active = False
