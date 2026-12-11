"""Fresh explicit completion of a canonical unpublished source direction prefix.

Append only the acknowledged missing suffix, synchronize it and publish without
replacement. The stage lease transfers to the published journal inode; no saved
result restores ownership, and failures preserve every remaining byte and node.
"""

from __future__ import annotations

import hashlib
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path

from literate_ai.contracts.identity import canonical_json_bytes

from .exclusive_file import publish_file_between_owned_parents_exclusive
from .retained_layout_recovery import _RECORD_BYTES, _file_stamp, _private_directory
from .retained_layout_recovery_custody import _pin
from .retained_layout_source_recovery_direction import (
    RenewedSourceRecoveryExecution,
    _direction_journal_document,
    acquire_source_recovery_direction_custody,
    require_published_source_direction,
)
from .retained_layout_source_recovery_execution import _KEY
from .retained_layout_source_recovery_stage_plan import (
    _read_stage,
    require_current_source_direction_stage_plan,
    stage_recovery_direction_plan,
)
from .retained_project_inputs import _root


def _append_staged_direction(access, pin, expected, prefix, physical):
    parent = access.directory(())[0]
    _, held, name, _, _ = pin
    if (
        _read_stage(parent, name) != (prefix, physical)
        or _file_stamp(os.fstat(held)) != physical
    ):
        raise ValueError("Source direction stage lease changed before append")
    descriptor = os.open(
        name,
        os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
        dir_fd=parent,
    )
    try:
        if _file_stamp(os.fstat(descriptor)) != physical:
            raise ValueError("Source direction stage changed while opening writer")
        view = memoryview(expected)[len(prefix) :]
        while view:
            count = os.write(descriptor, view[:65536])
            if count <= 0:
                raise OSError("Source direction stage append made no progress")
            view = view[count:]
        os.fsync(descriptor)
        raw, current = _read_stage(parent, name)
        stable = (0, 1, 2, 6, 7, 8)
        if (
            raw != expected
            or any(current[index] != physical[index] for index in stable)
            or _file_stamp(os.fstat(held)) != current
            or _file_stamp(os.fstat(descriptor)) != current
        ):
            raise ValueError("Source direction stage changed during append")
        access.require_current()
        return current
    finally:
        os.close(descriptor)


@contextmanager
def acquire_staged_source_recovery_direction_execution(
    project_root: Path,
    *,
    plan,
    expected_plan_identity: str,
    acknowledge: bool,
):
    """Complete only the exact reviewed prefix under fresh original/stage leases."""
    from .retained_layout_source_capacity import require_source_recovery_capacity

    if os.name == "nt":
        raise ValueError("Staged source direction recovery requires POSIX")
    if acknowledge is not True:
        raise ValueError("Staged source direction recovery requires acknowledgement")
    root = _root(Path(project_root))
    require_current_source_direction_stage_plan(
        root, plan, expected_identity=expected_plan_identity
    )
    direction_plan = stage_recovery_direction_plan(plan)
    with acquire_source_recovery_direction_custody(
        root,
        plan=direction_plan,
        expected_plan_identity=direction_plan.identity,
        acknowledge=True,
    ) as custody:
        document = plan.to_dict()
        with ExitStack() as stack:
            stage_path = Path(document["stage_path"])
            pin = _pin(stack, stage_path, expected_physical=document["stage_physical"])
            access, descriptor, name, physical, prefix = pin
            if (
                "sha256:" + hashlib.sha256(prefix).hexdigest()
                != document["stage_identity"]
            ):
                raise ValueError("Source direction stage prefix identity differs")
            require_current_source_direction_stage_plan(
                root, plan, expected_identity=expected_plan_identity
            )
            require_source_recovery_capacity(custody.reservation)
            store_node = _private_directory(stage_path.parent)
            expected = canonical_json_bytes(
                _direction_journal_document(
                    root,
                    custody.reservation,
                    custody.journal,
                    custody.plan,
                    store_node,
                    physical[:3],
                )
            )
            if (
                len(expected) > _RECORD_BYTES
                or not expected.startswith(prefix)
                or len(expected) != document["journal_bytes"]
                or "sha256:" + hashlib.sha256(expected).hexdigest()
                != document["journal_identity"]
            ):
                raise ValueError("Source direction stage canonical completion differs")
            custody.revalidate()
            completed = _append_staged_direction(
                access, pin, expected, prefix, physical
            )
            os.fsync(access.directory(())[0])
            custody.revalidate()
            # Capture the append's closing frame, never adopt another writer's
            # subsequent same-byte change as an effect of this live recovery.
            if _read_stage(access.directory(())[0], name) != (expected, completed):
                raise ValueError("Source direction stage changed before publication")
            access.require_current()
            path = Path(document["journal_path"])
            publish_file_between_owned_parents_exclusive(
                stage_path,
                path,
                expected_source=completed,
                expected_source_parent=store_node,
                expected_destination_parent=store_node,
                expected_identity=document["journal_identity"],
                maximum_bytes=_RECORD_BYTES,
            )
            journal = require_published_source_direction(
                custody, path, expected_identity=document["journal_identity"]
            )
            if _file_stamp(os.fstat(descriptor)) != journal.physical:
                raise ValueError("Source direction stage lease changed at handoff")
            # Same held file description, newly published name and closing frame.
            # Reacquiring a second inode lock would contend with our own stage.
            published_pin = (
                access,
                descriptor,
                path.name,
                journal.physical,
                journal.canonical_bytes,
            )
            owner = RenewedSourceRecoveryExecution(
                _KEY, custody, journal, published_pin, 0
            )
            try:
                owner.observe()
                yield owner
            finally:
                owner._state.active = False
