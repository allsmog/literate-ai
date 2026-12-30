"""Live source-to-metadata rollback handoff and fresh interrupted-prefix resume.

The immutable journal precedes metadata effects. A held source owner delegates
only its live leases; historical source facts alone never create execution.
"""

from __future__ import annotations

import hashlib
import os
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes

from .exclusive_directory import publish_directory_between_owned_parents_exclusive
from .exclusive_file import publish_file_between_owned_parents_exclusive
from .retained_layout_post_source_metadata import (
    _items,
    _journal_document,
    _stage_path,
    _validate_origin,
    observe_post_source_metadata,
    read_post_source_metadata_journal,
    require_current_post_source_metadata_plan,
    require_current_post_source_metadata_resume,
)
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _fill_file,
    _private_directory,
    _read_file,
)
from .retained_layout_recovery_custody import _pin
from .retained_layout_source_recovery_custody import _source_recovery_lease_frames
from .retained_layout_source_recovery_direction import RenewedSourceRecoveryExecution
from .retained_layout_source_recovery_execution import (
    InitialSourceRecoveryExecution,
    ResumedSourceRecoveryExecution,
)
from .retained_layout_source_recovery_history import (
    require_source_journal_history_tip,
    source_metadata_rollback_path,
)
from .retained_layout_source_recovery_stage import _append_staged_direction
from .retained_project_inputs import _directory_access, _root

_KEY = object()


@dataclass(slots=True)
class _State:
    expected: dict
    active: bool = True
    started: bool = False
    completed: bool = False


class PostSourceMetadataExecution:
    __slots__ = (
        "root",
        "journal",
        "source_journal",
        "source_owner",
        "pins",
        "pid",
        "_state",
    )

    def __init__(
        self, key, root, journal, source_journal, source_owner, pins, observed
    ):
        if key is not _KEY:
            raise TypeError("Post-source metadata execution must be acquired live")
        for name, value in dict(
            root=root,
            journal=journal,
            source_journal=source_journal,
            source_owner=source_owner,
            pins=tuple(pins),
            pid=os.getpid(),
            _state=_State(observed),
        ).items():
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        raise AttributeError("Post-source metadata bindings are immutable")

    def __reduce__(self):
        raise TypeError("Post-source metadata execution cannot be serialized")

    def _check_pins(self):
        if not self._state.active or self.pid != os.getpid():
            raise ValueError("Post-source metadata execution is no longer live")
        if self.source_owner is not None:
            self.source_owner._check_record_leases()
        for access, descriptor, name, physical, content in self.pins:
            if (
                _read_file(access.directory(())[0], name, _RECORD_BYTES)
                != (content, physical)
                or _file_stamp(os.fstat(descriptor)) != physical
            ):
                raise ValueError("Post-source metadata record lease changed")
            access.require_current()
        require_source_journal_history_tip(self.source_journal)

    def observe(self):
        self._check_pins()
        if (
            read_post_source_metadata_journal(
                self.journal.path,
                project_root=self.root,
                expected_identity=self.journal.identity,
            )
            != self.journal
        ):
            raise ValueError("Post-source metadata journal changed")
        result = observe_post_source_metadata(
            self.root, self.journal.to_dict()["origin"]
        )
        self._check_pins()
        return result

    def execute_all(self):
        self._check_pins()
        if self._state.started:
            raise ValueError(
                "Post-source metadata execution started; explicit resume required"
            )
        observed = self.observe()
        if observed != self._state.expected:
            raise ValueError("Post-source metadata acknowledged prefix changed")
        self._state.started = True
        origin = self.journal.to_dict()["origin"]
        _, _, _, action_path, record = _validate_origin(self.root, origin)
        items = _items(record)
        for index in range(observed["progress"], len(origin["step_order"])):
            if self.observe() != observed:
                raise ValueError("Post-source metadata changed before its next effect")
            step = observed["steps"][index]
            entry, group = items[step["path"]]
            before = self.root / step["path"]
            after = action_path / "files" / entry["payload"]
            self._check_pins()
            if group is None:
                publish_file_between_owned_parents_exclusive(
                    before,
                    after,
                    expected_source=decode_stat_stamp(step["physical"]),
                    expected_source_parent=decode_stat_stamp(step["source_parent"][:3]),
                    expected_destination_parent=decode_stat_stamp(
                        step["target_parent"][:3]
                    ),
                    expected_identity="sha256:" + entry["sha256"],
                    maximum_bytes=entry["size"] or 1,
                )
            else:
                publish_directory_between_owned_parents_exclusive(
                    before,
                    after,
                    expected_source=decode_stat_stamp(step["physical"][:3]),
                    expected_source_parent=decode_stat_stamp(step["source_parent"][:3]),
                    expected_destination_parent=decode_stat_stamp(
                        step["target_parent"][:3]
                    ),
                )
            before_observation = observed
            observed = self.observe()
            affected_parents = {
                tuple(step["source_parent"][:2]),
                tuple(step["target_parent"][:2]),
            }
            for other_index, (old, current) in enumerate(
                zip(before_observation["steps"], observed["steps"], strict=True)
            ):
                if other_index != index and any(
                    old[field] != current[field]
                    for field in ("path", "kind", "state", "physical")
                ):
                    raise ValueError("Post-source metadata changed another publication")
                for field in ("source_parent", "target_parent"):
                    closing_field = (
                        (
                            "target_parent"
                            if field == "source_parent"
                            else "source_parent"
                        )
                        if other_index == index
                        else field
                    )
                    before_parent, after_parent = old[field], current[closing_field]
                    if tuple(before_parent[:2]) in affected_parents:
                        stable_before = before_parent[:3] + before_parent[7:]
                        stable_after = after_parent[:3] + after_parent[7:]
                    else:
                        stable_before, stable_after = before_parent, after_parent
                    if stable_before != stable_after:
                        raise ValueError("Post-source metadata changed another parent")
            if observed["progress"] != index + 1:
                raise ValueError(
                    "Post-source metadata effect did not close at its exact step"
                )
            self._state.expected = observed
        result = self.observe()
        self._state.completed = result["complete"]
        return result


@contextmanager
def _published_execution(
    root, journal, source_journal, source_owner, pins, *, expected_observation_identity
):
    observed = observe_post_source_metadata(root, journal.to_dict()["origin"])
    if canonical_identity(observed).uri != expected_observation_identity:
        raise ValueError("Post-source metadata changed during execution acquisition")
    owner = PostSourceMetadataExecution(
        _KEY, root, journal, source_journal, source_owner, pins, observed
    )
    try:
        owner.observe()
        yield owner
    finally:
        owner._state.active = False


@contextmanager
def acquire_post_source_metadata_handoff(
    source_owner, *, plan, expected_plan_identity, acknowledge
):
    """Consume the completed live source scope, retaining every original lease."""
    if type(source_owner) not in (
        InitialSourceRecoveryExecution,
        ResumedSourceRecoveryExecution,
        RenewedSourceRecoveryExecution,
    ):
        raise TypeError("Live completed source recovery required")
    if acknowledge is not True:
        raise ValueError("Post-source metadata handoff requires acknowledgement")
    source_owner._check_pins()
    root = source_owner.custody.root
    require_current_post_source_metadata_plan(
        root, plan, expected_identity=expected_plan_identity
    )
    document = plan.to_dict()
    origin = document["origin"]
    reservation, journal, _, _, _ = _validate_origin(root, origin)
    snapshot = source_owner.observe()
    if (
        not source_owner._state.completed
        or snapshot.identity != origin["source_snapshot_identity"]
        or journal != source_owner.journal
    ):
        raise ValueError("Post-source handoff requires this completed source operation")
    from .retained_layout_source_capacity import require_source_recovery_capacity

    require_source_recovery_capacity(reservation)
    source_owner._state.handoff_started = True
    stage_path, target = (
        _stage_path(reservation),
        source_metadata_rollback_path(journal),
    )
    store_node = _private_directory(stage_path.parent)
    with ExitStack() as stack:
        if document["stage"]["state"] == "absent":
            parent_access = stack.enter_context(_directory_access(stage_path.parent))
            parent = parent_access.directory(())[0]
            descriptor = os.open(
                stage_path.name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=parent,
            )
            try:
                os.fchmod(descriptor, 0o600)
                body = _journal_document(
                    origin,
                    encode_stat_stamp(store_node),
                    encode_stat_stamp(_file_stamp(os.fstat(descriptor))[:3]),
                )
                raw = canonical_json_bytes(body)
                if len(raw) > _RECORD_BYTES:
                    raise ValueError("Post-source metadata journal exceeds its bound")
                physical = _fill_file(descriptor, parent, stage_path.name, raw, 0o600)
            finally:
                os.close(descriptor)
            pin = _pin(stack, stage_path, expected_physical=physical)
        else:
            pin = _pin(
                stack, stage_path, expected_physical=document["stage"]["physical"]
            )
            if (
                "sha256:" + hashlib.sha256(pin[4]).hexdigest()
                != document["stage"]["identity"]
            ):
                raise ValueError("Post-source metadata stage prefix changed")
        access, descriptor, name, physical, prefix = pin
        raw = canonical_json_bytes(
            _journal_document(
                origin, encode_stat_stamp(store_node), encode_stat_stamp(physical[:3])
            )
        )
        if len(raw) > _RECORD_BYTES or not raw.startswith(prefix):
            raise ValueError("Post-source metadata stage completion differs")
        source_owner._check_record_leases()
        if (
            canonical_identity(observe_post_source_metadata(root, origin)).uri
            != document["observation_identity"]
        ):
            raise ValueError("Post-source metadata changed before journal completion")
        completed = _append_staged_direction(access, pin, raw, prefix, physical)
        os.fsync(access.directory(())[0])
        source_owner._check_record_leases()
        if canonical_identity(
            observe_post_source_metadata(root, origin)
        ).uri != document["observation_identity"] or _read_file(
            access.directory(())[0], name, _RECORD_BYTES
        ) != (raw, completed):
            raise ValueError("Post-source metadata changed before journal publication")
        publish_file_between_owned_parents_exclusive(
            stage_path,
            target,
            expected_source=completed,
            expected_source_parent=store_node,
            expected_destination_parent=store_node,
            expected_identity="sha256:" + hashlib.sha256(raw).hexdigest(),
            maximum_bytes=_RECORD_BYTES,
        )
        saved = read_post_source_metadata_journal(
            target,
            project_root=root,
            expected_identity="sha256:" + hashlib.sha256(raw).hexdigest(),
        )
        if _file_stamp(os.fstat(descriptor)) != saved.physical:
            raise ValueError("Post-source metadata stage handoff changed")
        published_pin = (access, descriptor, target.name, saved.physical, raw)
        with _published_execution(
            root,
            saved,
            journal,
            source_owner,
            [published_pin],
            expected_observation_identity=document["observation_identity"],
        ) as owner:
            yield owner


@contextmanager
def acquire_post_source_metadata_resume(
    root, *, plan, expected_plan_identity, acknowledge
):
    """Acquire fresh original, history and metadata-journal leases without adoption."""
    if os.name == "nt":
        raise ValueError("Post-source metadata recovery requires POSIX")
    if acknowledge is not True:
        raise ValueError("Post-source metadata resume requires acknowledgement")
    root = _root(Path(root))
    saved = require_current_post_source_metadata_resume(
        root, plan, expected_identity=expected_plan_identity
    )
    reservation, journal, _, _, _ = _validate_origin(root, saved.to_dict()["origin"])
    references = [
        *journal.to_dict().get("history", []),
        _reference_for_execution(journal),
    ]
    frames = (
        *_source_recovery_lease_frames(root, reservation),
        *(
            (Path(row["path"]), row["physical"], row["identity"], False)
            for row in references
        ),
        (saved.path, saved.physical, saved.identity, False),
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
        require_current_post_source_metadata_resume(
            root, plan, expected_identity=expected_plan_identity
        )
        with _published_execution(
            root,
            saved,
            journal,
            None,
            pins,
            expected_observation_identity=plan.to_dict()["observation_identity"],
        ) as owner:
            yield owner


def _reference_for_execution(journal):
    return {
        "path": str(journal.path),
        "identity": journal.identity,
        "physical": encode_stat_stamp(journal.physical),
    }
