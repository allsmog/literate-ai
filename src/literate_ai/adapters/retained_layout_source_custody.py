"""Existing source-placement leases; no staging or original-source mutation."""

from __future__ import annotations

import os
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .lifecycle_lock import project_lifecycle_lock_path
from .retained_layout_recovery import _RECORD_BYTES, _file_stamp, _read_file
from .retained_layout_recovery_custody import _pin
from .retained_layout_source_plan import (
    InitialSourcePlacementPlan,
    plan_initial_source_placement,
)
from .retained_project_inputs import _root

_KEY = object()


@dataclass(slots=True)
class _State:
    active: bool = True


class InitialSourcePlacementCustody:
    __slots__ = ("root", "intent_path", "plan", "pid", "_pins", "_state")

    def __init__(self, key, root, intent_path, plan, pins):
        if key is not _KEY:
            raise TypeError("Source placement custody must be acquired live")
        for name, value in {
            "root": root,
            "intent_path": intent_path,
            "plan": plan,
            "pid": os.getpid(),
            "_pins": tuple(pins),
            "_state": _State(),
        }.items():
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        raise AttributeError("Source custody bindings are immutable")

    def __reduce__(self):
        raise TypeError("Source custody cannot be serialized")

    def _check_pins(self):
        if not self._state.active or self.pid != os.getpid():
            raise ValueError("Source custody is no longer live")
        for access, descriptor, name, expected, content in self._pins:
            parent = access.directory(())[0]
            raw, physical = _read_file(parent, name, _RECORD_BYTES)
            if (
                physical != expected
                or _file_stamp(os.fstat(descriptor)) != expected
                or raw != content
            ):
                raise ValueError("Source custody lease node or bytes changed")
            access.require_current()

    def revalidate(self):
        self._check_pins()
        _fresh(self.root, self.intent_path, self.plan)
        self._check_pins()


def _fresh(root, intent_path, plan):
    document = plan.to_dict()
    current = plan_initial_source_placement(
        root,
        intent_path,
        expected_intent_identity=document["intent_identity"],
        expected_layout_identity=document["layout_identity"],
    )
    if current != plan:
        raise ValueError("Acknowledged source placement observation is stale")


@contextmanager
def acquire_initial_source_custody(
    project_root: Path,
    intent_path: Path,
    *,
    plan: InitialSourcePlacementPlan,
    expected_plan_identity: str,
    acknowledge: bool,
):
    """Lease the existing mutex, intent and action in that order; write nothing."""
    if os.name == "nt":
        raise ValueError("Source placement custody requires POSIX")
    if acknowledge is not True:
        raise ValueError("Source placement requires explicit acknowledgement")
    if type(plan) is not InitialSourcePlacementPlan:
        raise TypeError("Source placement requires a typed observation plan")
    document = plan.to_dict()
    if (
        canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_plan_identity
    ):
        raise ValueError("Acknowledged source placement plan identity differs")
    root, intent_path = _root(Path(project_root)), _root(Path(intent_path))
    if (
        document["project_root"] != str(root)
        or document["intent_path"] != str(intent_path)
        or document["blocked_reasons"]
    ):
        raise ValueError("Source placement plan is blocked or names another root")
    _fresh(root, intent_path, plan)
    primary = project_lifecycle_lock_path(root)
    runtime = next(
        (row for row in document["runtime"] if root / row["path"] == primary), None
    )
    if runtime is None or runtime["state"] != "matching":
        raise ValueError("Source placement requires the recorded canonical primary")
    action = document["metadata_action"]
    action_path = (
        intent_path.parent
        / ("action-" + ContentIdentity.parse_uri(document["intent_identity"]).digest)
        / "action.json"
    )
    with ExitStack() as stack:
        pins = [
            _pin(stack, primary, expected_physical=runtime["physical"], primary=True),
            _pin(
                stack,
                intent_path / "intent.json",
                expected_physical=document["intent_physical"],
                expected_identity=document["intent_identity"],
            ),
            _pin(
                stack,
                action_path,
                expected_physical=action["physical"],
                expected_identity=action["identity"],
            ),
        ]
        owner = InitialSourcePlacementCustody(_KEY, root, intent_path, plan, pins)
        try:
            owner.revalidate()
            yield owner
        finally:
            owner._state.active = False
