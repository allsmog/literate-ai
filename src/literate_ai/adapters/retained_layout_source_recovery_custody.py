"""Acknowledged fresh leases over an exact mixed-location source recovery plan.

No diagnostic is adopted, mutex replaced, journal written or source moved here.
Recovery effects require a separately persisted causal direction record.
"""

from __future__ import annotations

import os
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai.contracts.identity import ContentIdentity

from .lifecycle_lock import project_lifecycle_lock_path
from .retained_layout_recovery import _RECORD_BYTES, _file_stamp, _read_file
from .retained_layout_recovery_custody import _pin
from .retained_layout_source_recovery_plan import (
    InitialSourceRecoveryPlan,
    require_current_initial_source_recovery_plan,
)
from .retained_layout_source_reservation import read_source_placement_reservation
from .retained_project_inputs import _root

_KEY = object()


@dataclass(slots=True)
class _State:
    active: bool = True


class InitialSourceRecoveryCustody:
    """Process-local read-only recovery custody, never a serializable permit."""

    __slots__ = ("root", "plan", "reservation", "pid", "_pins", "_state")

    def __init__(self, key, root, plan, reservation, pins):
        if key is not _KEY:
            raise TypeError("Source recovery custody must be acquired live")
        for name, value in {
            "root": root,
            "plan": plan,
            "reservation": reservation,
            "pid": os.getpid(),
            "_pins": tuple(pins),
            "_state": _State(),
        }.items():
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        raise AttributeError("Source recovery custody bindings are immutable")

    def __reduce__(self):
        raise TypeError("Source recovery custody cannot be serialized")

    def _check_pins(self):
        if not self._state.active or self.pid != os.getpid():
            raise ValueError("Source recovery custody is no longer live")
        for access, descriptor, name, expected, content in self._pins:
            raw, physical = _read_file(access.directory(())[0], name, _RECORD_BYTES)
            if (
                raw != content
                or physical != expected
                or _file_stamp(os.fstat(descriptor)) != expected
            ):
                raise ValueError("Source recovery lease node or bytes changed")
            access.require_current()

    def revalidate(self):
        self._check_pins()
        require_current_initial_source_recovery_plan(
            self.root, self.plan, expected_identity=self.plan.identity
        )
        self._check_pins()


def _source_recovery_lease_frames(root, reservation):
    """The same original five immutable leases for initial and resumed recovery."""
    source = reservation.plan.to_dict()
    primary = project_lifecycle_lock_path(root)
    runtime = next(
        (row for row in source["runtime"] if root / row["path"] == primary), None
    )
    if runtime is None or runtime["state"] != "matching":
        raise ValueError("Source recovery requires the recorded canonical primary")
    intent = Path(source["intent_path"])
    action = (
        intent.parent
        / ("action-" + ContentIdentity.parse_uri(source["intent_identity"]).digest)
        / "action.json"
    )
    return (
        (primary, runtime["physical"], None, True),
        (
            intent / "intent.json",
            source["intent_physical"],
            source["intent_identity"],
            False,
        ),
        (
            action,
            source["metadata_action"]["physical"],
            source["metadata_action"]["identity"],
            False,
        ),
        (
            reservation.path / "plan.json",
            reservation.to_dict()["plan_physical"],
            reservation.plan.identity,
            False,
        ),
        (
            reservation.path / "source.json",
            reservation.physical,
            reservation.identity,
            False,
        ),
    )


@contextmanager
def acquire_initial_source_recovery_custody(
    project_root: Path,
    *,
    plan: InitialSourceRecoveryPlan,
    expected_plan_identity: str,
    acknowledge: bool,
):
    """Lease primary, intent, action and source/plan records; write nothing."""
    if os.name == "nt":
        raise ValueError("Source recovery custody requires POSIX")
    if acknowledge is not True:
        raise ValueError("Source recovery requires explicit acknowledgement")
    root = _root(Path(project_root))
    require_current_initial_source_recovery_plan(
        root, plan, expected_identity=expected_plan_identity
    )
    document = plan.to_dict()
    reservation = read_source_placement_reservation(
        root,
        Path(document["reservation_path"]),
        expected_identity=document["reservation_identity"],
    )
    frames = _source_recovery_lease_frames(root, reservation)
    with ExitStack() as stack:
        pins = [
            _pin(
                stack,
                path,
                expected_physical=physical,
                expected_identity=identity,
                primary=is_primary,
            )
            for path, physical, identity, is_primary in frames
        ]
        owner = InitialSourceRecoveryCustody(_KEY, root, plan, reservation, pins)
        try:
            owner.revalidate()
            yield owner
        finally:
            owner._state.active = False


class SourceRecoveryResumeCustody(InitialSourceRecoveryCustody):
    """Fresh observation-bound scope for an existing journal; creates no intent."""

    __slots__ = ()

    def revalidate(self):
        from .retained_layout_source_recovery_resume_plan import (
            require_current_source_recovery_resume_plan,
        )

        self._check_pins()
        require_current_source_recovery_resume_plan(
            self.root, self.plan, expected_identity=self.plan.identity
        )
        self._check_pins()


@contextmanager
def acquire_source_recovery_resume_custody(
    project_root: Path, *, plan, expected_plan_identity: str, acknowledge: bool
):
    """Acquire fresh original leases from an acknowledged exact journal prefix."""
    from .retained_layout_source_recovery_resume_plan import (
        require_current_source_recovery_resume_plan,
    )

    if os.name == "nt":
        raise ValueError("Source recovery resume custody requires POSIX")
    if acknowledge is not True:
        raise ValueError("Source recovery resume requires explicit acknowledgement")
    root = _root(Path(project_root))
    require_current_source_recovery_resume_plan(
        root, plan, expected_identity=expected_plan_identity
    )
    document = plan.to_dict()
    reservation = read_source_placement_reservation(
        root,
        Path(document["reservation_path"]),
        expected_identity=document["reservation_identity"],
    )
    from .retained_layout_source_recovery_journal import read_source_recovery_journal

    journal = read_source_recovery_journal(
        Path(document["journal_path"]),
        project_root=root,
        reservation_path=reservation.path,
        expected_reservation_identity=reservation.identity,
        expected_identity=document["journal_identity"],
    )
    frames = (
        *_source_recovery_lease_frames(root, reservation),
        *(
            (Path(row["path"]), row["physical"], row["identity"], False)
            for row in journal.to_dict().get("history", [])
        ),
    )
    with ExitStack() as stack:
        pins = [
            _pin(
                stack,
                path,
                expected_physical=physical,
                expected_identity=identity,
                primary=is_primary,
            )
            for path, physical, identity, is_primary in frames
        ]
        owner = SourceRecoveryResumeCustody(_KEY, root, plan, reservation, pins)
        try:
            owner.revalidate()
            yield owner
        finally:
            owner._state.active = False
