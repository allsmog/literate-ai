"""Initial acknowledged source recovery under six live immutable record leases.

The direction journal is synchronized before effects. Late failures preserve
every current node; another attempt requires explicit fresh recovery, never a
saved success flag or automatic cleanup. Metadata rollback is separate.
"""

from __future__ import annotations

import os
import stat
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp

from .exclusive_source_entry import move_source_entry_exclusive
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _read_file,
    read_layout_recovery_intent,
)
from .retained_layout_recovery_custody import _pin
from .retained_layout_recovery_plan import _original
from .retained_layout_source_recovery_custody import (
    acquire_initial_source_recovery_custody,
    acquire_source_recovery_resume_custody,
)
from .retained_layout_source_recovery_journal import (
    prepare_source_recovery_journal,
    read_source_recovery_journal,
)
from .retained_layout_source_recovery_observation import observe_source_recovery

_KEY = object()


@dataclass(slots=True)
class _State:
    active: bool = True
    started: bool = False
    handoff_started: bool = False
    completed: bool = False


class _SourceRecoveryExecution:
    """Live execution core; factories bind the only accepted starting prefix."""

    __slots__ = ("custody", "journal", "pid", "_pin", "_state", "_start_progress")

    def __init__(self, key, custody, journal, pin, start_progress):
        if key is not _KEY:
            raise TypeError("Source recovery execution must be acquired live")
        for name, value in {
            "custody": custody,
            "journal": journal,
            "pid": os.getpid(),
            "_pin": pin,
            "_state": _State(),
            "_start_progress": start_progress,
        }.items():
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        raise AttributeError("Source recovery execution bindings are immutable")

    def __reduce__(self):
        raise TypeError("Source recovery execution cannot be serialized")

    def _check_record_leases(self):
        if not self._state.active or self.pid != os.getpid():
            raise ValueError("Source recovery execution is no longer live")
        self.custody._check_pins()
        access, descriptor, name, expected, content = self._pin
        raw, physical = _read_file(access.directory(())[0], name, _RECORD_BYTES)
        if (
            raw != content
            or physical != expected
            or _file_stamp(os.fstat(descriptor)) != expected
        ):
            raise ValueError("Source recovery journal lease changed")
        access.require_current()

    def _check_pins(self):
        from .retained_layout_source_recovery_history import require_source_recovery_tip

        self._check_record_leases()
        if self._state.handoff_started:
            raise ValueError("Source recovery handed off to metadata")
        require_source_recovery_tip(self.journal)

    def observe(self):
        self._check_pins()
        observed = observe_source_recovery(self.custody.root, self.journal)
        self._check_pins()
        return observed

    def execute_all(self):
        if self._state.started:
            raise ValueError(
                "Source recovery already started; explicit fresh recovery required"
            )
        observed = self.observe().to_dict()
        if observed["progress"] != self._start_progress:
            raise ValueError(
                "Source recovery moved outside its acknowledged live prefix"
            )
        from .retained_layout_source_capacity import require_source_recovery_capacity

        require_source_recovery_capacity(self.custody.reservation)
        self._state.started = True
        reservation = self.custody.reservation
        source_plan = reservation.plan.to_dict()
        document = self.journal.to_dict()
        plan = document["reviewed_plan"]
        intent = read_layout_recovery_intent(
            Path(source_plan["intent_path"]),
            project_root=self.custody.root,
            expected_identity=source_plan["intent_identity"],
        )
        identities = {
            member.path: "sha256:" + member.sha256
            for member in _original(intent.to_dict()["source"]).namespace.members
        }
        moves = {
            (row["source"], row["target"]): row
            for row in source_plan["geometry"]["moves"]
        }
        roots = {"project": self.custody.root, "reservation": reservation.path}
        reservation_node = decode_stat_stamp(reservation.to_dict()["reservation_node"])
        for index, step in enumerate(
            plan["steps"][self._start_progress :], start=self._start_progress
        ):
            if observed["progress"] != index:
                raise ValueError("Source recovery moved outside this live operation")
            nodes = {
                row["path"]: decode_stat_stamp(row["physical"])
                for row in observed["nodes"]
            }
            staged = {
                row["path"]: decode_stat_stamp(row["physical"])
                for row in observed["staged_forest_nodes"]
            }
            before, after = step["source"], step["target"]
            if step["source_scope"] == "reservation":
                if before != "forest":
                    raise ValueError("Source recovery private source differs")
                node, parent = staged["."], reservation_node
            else:
                node = nodes[before]
                parent = nodes[before.rpartition("/")[0] or "."][:3]
            if step["target_scope"] == "reservation":
                if after != "forest":
                    raise ValueError("Source recovery private target differs")
                target_parent = reservation_node
            else:
                target_parent = nodes[after.rpartition("/")[0] or "."][:3]
            identity = None
            if not stat.S_ISDIR(node[2]):
                move = moves.get((before, after)) or moves.get((after, before))
                if move is None:
                    raise ValueError(
                        "Source recovery file differs from original geometry"
                    )
                identity = identities[move["source"]]
            self._check_pins()
            move_source_entry_exclusive(
                roots[step["source_scope"]] / before,
                roots[step["target_scope"]] / after,
                expected_source=node,
                expected_source_parent=parent,
                expected_destination_parent=target_parent,
                expected_identity=identity,
            )
            observed = self.observe().to_dict()
            if observed["progress"] != index + 1:
                raise ValueError(
                    "Source recovery effect did not close at its exact step"
                )
        result = self.observe()
        if not result.to_dict()["complete"]:
            raise ValueError("Source recovery did not complete its reviewed direction")
        self._state.completed = True
        return result


class InitialSourceRecoveryExecution(_SourceRecoveryExecution):
    """First execution of a newly published direction journal."""

    __slots__ = ()


class ResumedSourceRecoveryExecution(_SourceRecoveryExecution):
    """Fresh scope over an explicitly acknowledged existing journal frontier."""

    __slots__ = ()


@contextmanager
def acquire_initial_source_recovery_execution(
    project_root: Path, *, plan, expected_plan_identity: str, acknowledge: bool
):
    """Publish current pre-effect intent, then hold its sixth record lease."""
    with acquire_initial_source_recovery_custody(
        project_root,
        plan=plan,
        expected_plan_identity=expected_plan_identity,
        acknowledge=acknowledge,
    ) as custody:
        journal = prepare_source_recovery_journal(
            custody, expected_plan_identity=expected_plan_identity
        )
        with ExitStack() as stack:
            pin = _pin(
                stack,
                journal.path,
                expected_physical=journal.physical,
                expected_identity=journal.identity,
            )
            owner = InitialSourceRecoveryExecution(_KEY, custody, journal, pin, 0)
            try:
                custody.revalidate()
                owner.observe()
                yield owner
            finally:
                owner._state.active = False


@contextmanager
def acquire_source_recovery_resume_execution(
    project_root: Path, *, plan, expected_plan_identity: str, acknowledge: bool
):
    """Resume only the fresh reviewed prefix; keep the original journal intact."""
    with acquire_source_recovery_resume_custody(
        project_root,
        plan=plan,
        expected_plan_identity=expected_plan_identity,
        acknowledge=acknowledge,
    ) as custody:
        document = plan.to_dict()
        journal = read_source_recovery_journal(
            Path(document["journal_path"]),
            project_root=custody.root,
            reservation_path=Path(document["reservation_path"]),
            expected_reservation_identity=document["reservation_identity"],
            expected_identity=document["journal_identity"],
        )
        with ExitStack() as stack:
            pin = _pin(
                stack,
                journal.path,
                expected_physical=journal.physical,
                expected_identity=journal.identity,
            )
            owner = ResumedSourceRecoveryExecution(
                _KEY, custody, journal, pin, document["progress"]
            )
            try:
                custody.revalidate()
                owner.observe()
                yield owner
            finally:
                owner._state.active = False
