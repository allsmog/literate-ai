"""Acknowledged immutable direction renewal under fresh original/history leases.

Publish the complete causal intent before source effects. Failure retains every
uncertain private stage or published successor; it never rolls back foreign data.
"""

from __future__ import annotations

import hashlib
import os
import stat
from contextlib import ExitStack, contextmanager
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
)
from .retained_layout_recovery_custody import _pin
from .retained_layout_source_recovery_custody import (
    _KEY as _CUSTODY_KEY,
)
from .retained_layout_source_recovery_custody import (
    InitialSourceRecoveryCustody,
    _source_recovery_lease_frames,
)
from .retained_layout_source_recovery_direction_plan import (
    require_current_source_recovery_direction_plan,
)
from .retained_layout_source_recovery_execution import _KEY, _SourceRecoveryExecution
from .retained_layout_source_recovery_history import (
    _SCHEMA,
    source_recovery_history_references,
    source_recovery_successor_path,
)
from .retained_layout_source_recovery_journal import read_source_recovery_journal
from .retained_layout_source_recovery_observation import observe_source_recovery
from .retained_layout_source_reservation import read_source_placement_reservation
from .retained_project_inputs import _directory_access, _root


class SourceRecoveryDirectionCustody(InitialSourceRecoveryCustody):
    """Fresh exact proposal and all original/predecessor record leases."""

    __slots__ = ("journal",)

    def revalidate(self):
        self._check_pins()
        require_current_source_recovery_direction_plan(
            self.root, self.plan, expected_identity=self.plan.identity
        )
        self._check_pins()


@contextmanager
def acquire_source_recovery_direction_custody(
    project_root: Path,
    *,
    plan,
    expected_plan_identity: str,
    acknowledge: bool,
):
    if os.name == "nt":
        raise ValueError("Source direction renewal requires POSIX")
    if acknowledge is not True:
        raise ValueError("Source direction renewal requires explicit acknowledgement")
    root = _root(Path(project_root))
    require_current_source_recovery_direction_plan(
        root, plan, expected_identity=expected_plan_identity
    )
    document = plan.to_dict()
    reservation = read_source_placement_reservation(
        root,
        Path(document["reservation_path"]),
        expected_identity=document["reservation_identity"],
    )
    journal = read_source_recovery_journal(
        Path(document["journal_path"]),
        project_root=root,
        reservation_path=reservation.path,
        expected_reservation_identity=reservation.identity,
        expected_identity=document["journal_identity"],
    )
    references = source_recovery_history_references(journal)
    frames = (
        *_source_recovery_lease_frames(root, reservation),
        *(
            (Path(row["path"]), row["physical"], row["identity"], False)
            for row in references
        ),
    )
    with ExitStack() as stack:
        pins = [
            _pin(
                stack,
                path,
                expected_physical=physical,
                expected_identity=identity,
                primary=primary,
            )
            for path, physical, identity, primary in frames
        ]
        owner = SourceRecoveryDirectionCustody(
            _CUSTODY_KEY, root, plan, reservation, pins
        )
        object.__setattr__(owner, "journal", journal)
        try:
            owner.revalidate()
            yield owner
        finally:
            owner._state.active = False


def source_recovery_direction_stage_path(journal):
    return journal.path.parent / (
        ".source-direction-stage-" + ContentIdentity.parse_uri(journal.identity).digest
    )


def _direction_journal_document(
    root, reservation, journal, plan, store_node, record_node
):
    reviewed = plan.to_dict()
    return {
        "schema": _SCHEMA,
        "project_root": str(root),
        "reservation_path": str(reservation.path),
        "reservation_identity": reservation.identity,
        "reviewed_plan_identity": reviewed["reviewed_plan_identity"],
        "reviewed_plan": reviewed["reviewed_plan"],
        "initial_observation_identity": reviewed["predecessor_observation_identity"],
        "initial_observation": reviewed["predecessor_observation"],
        "history": source_recovery_history_references(journal),
        "renewal_plan_identity": plan.identity,
        "store_node": encode_stat_stamp(store_node),
        "record_node": encode_stat_stamp(record_node),
        "mutation_authorized": False,
    }


def require_published_source_direction(custody, path, *, expected_identity):
    # The predecessor is now superseded. Check its still-live immutable pins,
    # then reopen the successor and demand its exact zero-effect frontier.
    custody._check_pins()
    saved = read_source_recovery_journal(
        path,
        project_root=custody.root,
        reservation_path=custody.reservation.path,
        expected_reservation_identity=custody.reservation.identity,
        expected_identity=expected_identity,
    )
    observed = observe_source_recovery(custody.root, saved).to_dict()
    if observed["progress"] != 0:
        raise ValueError("Source direction changed before execution handoff")
    custody._check_pins()
    return saved


def prepare_source_recovery_direction_journal(custody, *, expected_plan_identity: str):
    """Synchronize one canonical successor while all predecessor leases are held."""
    from .retained_layout_source_capacity import require_source_recovery_capacity

    if type(custody) is not SourceRecoveryDirectionCustody:
        raise TypeError("Source direction journal requires live direction custody")
    custody.revalidate()
    if custody.plan.identity != expected_plan_identity:
        raise ValueError("Source direction journal acknowledgement differs")
    require_source_recovery_capacity(custody.reservation)
    path = source_recovery_successor_path(custody.journal)
    store_node = _private_directory(path.parent)
    document = _direction_journal_document(
        custody.root,
        custody.reservation,
        custody.journal,
        custody.plan,
        store_node,
        (0, 0, stat.S_IFREG | 0o600),
    )
    if len(canonical_json_bytes(document)) > _RECORD_BYTES - 256:
        raise ValueError("Source direction journal exceeds its record bound")
    with _directory_access(path.parent) as access:
        parent = access.directory(())[0]
        custody.revalidate()
        # One stage per predecessor also bounds uncertain failed attempts. It is
        # retained on failure and cannot be silently overwritten on another try.
        name = source_recovery_direction_stage_path(custody.journal).name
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
                raise ValueError("Source direction journal exceeds its record bound")
            physical = _fill_file(descriptor, parent, name, raw, 0o600)
        finally:
            os.close(descriptor)
        os.fsync(parent)
        custody.revalidate()
        access.require_current()
        publish_file_between_owned_parents_exclusive(
            path.parent / name,
            path,
            expected_source=physical,
            expected_source_parent=store_node,
            expected_destination_parent=store_node,
            expected_identity="sha256:" + hashlib.sha256(raw).hexdigest(),
            maximum_bytes=_RECORD_BYTES,
        )
        saved = require_published_source_direction(
            custody, path, expected_identity=canonical_identity(document).uri
        )
        access.require_current()
    return saved


class RenewedSourceRecoveryExecution(_SourceRecoveryExecution):
    """Live scope over a newly synchronized successor; no historical owner reuse."""

    __slots__ = ()


@contextmanager
def acquire_source_recovery_direction_execution(
    project_root: Path,
    *,
    plan,
    expected_plan_identity: str,
    acknowledge: bool,
):
    with acquire_source_recovery_direction_custody(
        project_root,
        plan=plan,
        expected_plan_identity=expected_plan_identity,
        acknowledge=acknowledge,
    ) as custody:
        journal = prepare_source_recovery_direction_journal(
            custody, expected_plan_identity=expected_plan_identity
        )
        with ExitStack() as stack:
            pin = _pin(
                stack,
                journal.path,
                expected_physical=journal.physical,
                expected_identity=journal.identity,
            )
            owner = RenewedSourceRecoveryExecution(_KEY, custody, journal, pin, 0)
            try:
                owner.observe()
                yield owner
            finally:
                owner._state.active = False
