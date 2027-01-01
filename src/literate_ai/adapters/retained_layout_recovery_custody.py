"""Scoped recovery leases, without publication, cleanup, or recovery apply.

Saved plans remain observation data. Acquire the existing canonical primary
before the existing immutable action (or prepared intent) record, then observe
the exact acknowledged state again. Never replace a mutex or adopt an old
diagnostic as the current owner.
"""

from __future__ import annotations

import os
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import encode_stat_stamp
from literate_ai._portable_lock import acquire_file_lock, release_file_lock
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .lifecycle_lock import project_lifecycle_lock_path
from .retained_layout_recovery import _RECORD_BYTES, _file_stamp, _read_file
from .retained_layout_recovery_plan import (
    InitialLayoutRecoveryPlan,
    plan_initial_layout_recovery,
)
from .retained_project_inputs import _directory_access, _root

_KEY = object()


@dataclass(slots=True)
class _RecoveryState:
    active: bool = True


class InitialLayoutRecoveryCustody:
    """A live lease scope; it exposes no metadata mutation operation."""

    __slots__ = ("root", "intent_path", "plan", "pid", "_pins", "_state")

    def __setattr__(self, name, value):
        raise AttributeError("Recovery custody bindings are immutable")

    def __init__(self, key, root, intent_path, plan, pins):
        if key is not _KEY:
            raise TypeError("Recovery custody must be acquired live")
        for name, value in {
            "root": root,
            "intent_path": intent_path,
            "plan": plan,
            "pid": os.getpid(),
            "_pins": tuple(pins),
            "_state": _RecoveryState(),
        }.items():
            object.__setattr__(self, name, value)

    def __reduce__(self):
        raise TypeError("Recovery custody cannot be serialized")

    def _check_pins(self):
        if not self._state.active or self.pid != os.getpid():
            raise ValueError("Recovery custody is no longer live")
        for access, descriptor, name, expected, content in self._pins:
            parent = access.directory(())[0]
            raw, physical = _read_file(parent, name, _RECORD_BYTES)
            if (
                physical != expected
                or _file_stamp(os.fstat(descriptor)) != expected
                or raw != content
            ):
                raise ValueError("Recovery lease node or bytes changed")
            access.directory(())

    def revalidate(self):
        """Require this process's live scope and the unchanged acknowledged plan."""
        self._check_pins()
        _fresh(self.root, self.intent_path, self.plan)
        self._check_pins()


def _fresh(root, intent_path, plan):
    document = plan.to_dict()
    current = plan_initial_layout_recovery(
        root,
        intent_path,
        expected_intent_identity=document["intent_identity"],
        direction=document["direction"],
    )
    if current != plan:
        raise ValueError("Acknowledged recovery observation is stale")


def _pin(stack, path, *, expected_physical, expected_identity=None, primary=False):
    access = stack.enter_context(_directory_access(path.parent))
    parent = access.directory(())[0]
    descriptor = os.open(
        path.name,
        (os.O_RDWR if primary else os.O_RDONLY)
        | os.O_NOFOLLOW
        | os.O_NONBLOCK
        | os.O_CLOEXEC,
        dir_fd=parent,
    )
    stack.callback(os.close, descriptor)
    raw, physical = _read_file(parent, path.name, _RECORD_BYTES)
    if (
        physical != _file_stamp(os.fstat(descriptor))
        or (
            expected_physical is not None
            and tuple(expected_physical)
            not in (physical, tuple(encode_stat_stamp(physical)))
        )
        or (primary and raw != b"\0")
    ):
        raise ValueError("Recovery lease node differs from its observation")
    if expected_identity is not None:
        import json

        document = json.loads(raw)
        if (
            canonical_json_bytes(document) != raw
            or canonical_identity(document).uri != expected_identity
        ):
            raise ValueError("Recovery record identity differs")
    acquire_file_lock(descriptor, path, timeout_seconds=0)
    stack.callback(release_file_lock, descriptor)
    return access, descriptor, path.name, physical, raw


@contextmanager
def acquire_initial_recovery_custody(
    project_root: Path,
    intent_path: Path,
    *,
    plan: InitialLayoutRecoveryPlan,
    expected_plan_identity: str,
    acknowledge: bool,
):
    """Acquire existing leases only; preserve all stage, source and hint files."""
    if os.name == "nt":
        raise ValueError("Initial recovery custody requires POSIX")
    if acknowledge is not True:
        raise ValueError("Recovery custody requires explicit acknowledgement")
    if type(plan) is not InitialLayoutRecoveryPlan:
        raise TypeError("Recovery custody requires a typed observation plan")
    document = plan.to_dict()
    if (
        canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_plan_identity
    ):
        raise ValueError("Acknowledged recovery plan identity differs")
    root, intent_path = _root(Path(project_root)), _root(Path(intent_path))
    if document["project_root"] != str(root) or document["blocked_reasons"]:
        raise ValueError("Recovery observation is blocked or names another project")
    _fresh(root, intent_path, plan)
    primary = project_lifecycle_lock_path(root)
    runtime = next(
        (item for item in document["runtime"] if root / item["path"] == primary),
        None,
    )
    if runtime is None or runtime["state"] != "matching":
        raise ValueError("Recovery requires the recorded existing canonical primary")
    action = document["action"]
    record_path = (
        intent_path / "intent.json"
        if action.get("state") == "absent"
        else intent_path.parent
        / ("action-" + ContentIdentity.parse_uri(document["intent_identity"]).digest)
        / "action.json"
    )
    with ExitStack() as stack:
        pins = [
            _pin(stack, primary, expected_physical=runtime["physical"], primary=True),
            _pin(
                stack,
                record_path,
                expected_physical=action.get("physical"),
                expected_identity=action.get("identity", document["intent_identity"]),
            ),
        ]
        owner = InitialLayoutRecoveryCustody(_KEY, root, intent_path, plan, pins)
        try:
            owner.revalidate()
            yield owner
        finally:
            owner._state.active = False
