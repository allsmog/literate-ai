"""Live native-publication handoff and passive durable origin reconstruction."""

from __future__ import annotations

import json
import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .exclusive_file import publish_file_between_owned_parents_exclusive
from .lifecycle_lock import (
    _CUSTODY_CONSTRUCTOR,
    _directory_node,
    _LifecycleRuntimeCustody,
    _OwnedDiagnostic,
    _stamp,
    project_lifecycle_lock_path,
)
from .retained_layout_recovery import (
    _file_stamp,
    _fill_file,
    _private_directory,
    _read_file,
)
from .retained_layout_recovery_plan import _original
from .retained_layout_runtime_action import (
    InitialRuntimePublication,
    read_initial_runtime_publication,
)
from .retained_layout_runtime_origin import (
    _from_validated_publication_observation,
    observe_initial_runtime_origin,
)
from .retained_project_inputs import _directory_access, _parent_descriptor, _root

_OBSERVATION_BYTES = 64 * 1024
_SCHEMA = "literate-ai/initial-runtime-handoff-observation@1"


@dataclass(frozen=True, slots=True)
class StoredRuntimeObservation:
    path: Path
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _observation_path(saved):
    return saved.path.parent / (
        "runtime-observed-" + ContentIdentity.parse_uri(saved.identity).digest + ".json"
    )


def _discard_diagnostic(owner):
    """Drop a duplicate binding without unlocking its publisher's shared flock."""
    if owner.descriptor >= 0:
        os.close(owner.descriptor)
        owner.descriptor = -1
    owner.leased = False
    if owner.parent_context is not None:
        owner.parent_context.__exit__(None, None, None)
        owner.parent_context = None
        owner.parent = None


def _persist_observation(
    saved,
    origin,
    *,
    schema=_SCHEMA,
    identity_field="publication_identity",
    record_physical=None,
):
    path = _observation_path(saved)
    node = _private_directory(path.parent)
    with _directory_access(path.parent) as access:
        parent = access.directory(())[0]
        if os.path.lexists(path):
            raise FileExistsError("Runtime handoff observation already exists")
        name = ".runtime-observe-" + secrets.token_hex(12)
        descriptor = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=parent,
        )
        try:
            os.fchmod(descriptor, 0o600)
            document = {
                "schema": schema,
                identity_field: saved.identity,
                "record_node": encode_stat_stamp(_file_stamp(os.fstat(descriptor))[:3]),
                "origin": origin.to_dict(),
                "mutation_authorized": False,
            }
            if record_physical is not None:
                document["source_record_physical"] = encode_stat_stamp(record_physical)
            raw = canonical_json_bytes(document)
            if len(raw) > _OBSERVATION_BYTES:
                raise ValueError("Runtime handoff observation exceeds its bound")
            physical = _fill_file(descriptor, parent, name, raw, 0o600)
        finally:
            os.close(descriptor)
        os.fsync(parent)
        access.directory(())
        publish_file_between_owned_parents_exclusive(
            path.parent / name,
            path,
            expected_source=physical,
            expected_source_parent=node,
            expected_destination_parent=node,
            expected_identity=canonical_identity(document).uri,
            maximum_bytes=_OBSERVATION_BYTES,
        )
        access.directory(())
    return StoredRuntimeObservation(path, canonical_identity(document).uri, raw)


def read_initial_runtime_origin(
    publication_path,
    *,
    project_root,
    expected_publication_identity,
    expected_observation_identity,
):
    """Reopen exact durable observations; return data, never a live owner."""
    root = _root(Path(project_root))
    saved = read_initial_runtime_publication(
        publication_path,
        project_root=root,
        expected_identity=expected_publication_identity,
    )
    record = saved.to_dict()
    path = _observation_path(saved)
    with _directory_access(path.parent) as access:
        parent = access.directory(())[0]
        raw, physical = _read_file(parent, path.name, _OBSERVATION_BYTES)
        document = json.loads(raw)
        if (
            canonical_json_bytes(document) != raw
            or canonical_identity(document).uri != expected_observation_identity
            or not isinstance(document, dict)
            or set(document)
            != {
                "schema",
                "publication_identity",
                "record_node",
                "origin",
                "mutation_authorized",
            }
            or document["schema"] != _SCHEMA
            or document["publication_identity"] != saved.identity
            or document["mutation_authorized"] is not False
            or decode_stat_stamp(document["record_node"]) != physical[:3]
            or physical[7] != os.getuid()
            or stat.S_IMODE(physical[2]) != 0o600
        ):
            raise ValueError(
                "Runtime handoff observation identity or physical binding differs"
            )
        origin_document = document["origin"]
        origin = _from_validated_publication_observation(root, origin_document)
        if origin.original_observation_identity != record["source"][
            "observation_identity"
        ] or origin.root_node[:3] != decode_stat_stamp(
            record["source"]["root_stamp"][:3]
        ):
            raise ValueError("Runtime handoff source binding differs")
        for actual, staged in zip(origin.runtime, record["metadata"], strict=True):
            before = decode_stat_stamp(staged["physical"])
            if (
                actual.physical != before
                or actual.sha256 != staged["sha256"]
                or actual.relative_path != staged["path"]
            ):
                raise ValueError(
                    "Runtime handoff node differs from pre-effect publication"
                )
        if _read_file(parent, path.name, _OBSERVATION_BYTES) != (raw, physical):
            raise ValueError("Runtime handoff observation changed during read")
        origin.current_paths(root)
        access.directory(())
    if (
        read_initial_runtime_publication(
            publication_path,
            project_root=root,
            expected_identity=expected_publication_identity,
        )
        != saved
    ):
        raise ValueError("Runtime publication changed during origin read-back")
    return origin


def complete_initial_runtime_handoff(publication):
    """Use only a successful live exclusive publication as creation provenance."""
    if type(publication) is not InitialRuntimePublication:
        raise TypeError("Live runtime publication required")
    state = publication.inspect()
    if (
        not publication._state.completed
        or publication._state.handoff_started
        or state["source"]["original_unchanged"] is not True
        or state["foreign_staging"]
        or any(row["state"] != "published" for row in state["steps"])
    ):
        raise ValueError("Runtime handoff requires completed new live publication")
    publication._state.handoff_started = True
    root = publication.root
    primary = project_lifecycle_lock_path(root)
    owner = _OwnedDiagnostic(primary.with_name(primary.name + ".owner.json"))
    custody = None
    try:
        owner.descriptor = os.dup(publication.files[1])
        os.set_inheritable(owner.descriptor, False)
        parent_context = _parent_descriptor(owner.path)
        owner.parent = parent_context.__enter__()
        owner.parent_context = parent_context
        owner.parent_node = _directory_node(os.fstat(owner.parent))
        owner.content = publication.record["diagnostic_content"].encode()
        owner.named_stamp = _stamp(
            os.stat(owner.path.name, dir_fd=owner.parent, follow_symlinks=False)
        )
        owner.opened_stamp = _stamp(os.fstat(owner.descriptor))
        owner.leased = True
        if not owner._current():
            raise ValueError("Published diagnostic adoption changed")
        # True derives from this object's closed native no-replace effects,
        # never a loaded success field or an existing-name lock acquisition.
        custody = _LifecycleRuntimeCustody(
            _CUSTODY_CONSTRUCTOR,
            root,
            primary,
            publication.files[0],
            owner,
            primary_created=True,
        )
        original = _original(publication.saved.to_dict()["source"])
        origin = observe_initial_runtime_origin(root, original, custody)
        observations = custody.recovery_observations(root)
        stored = _persist_observation(publication.saved, origin)
        reopened = read_initial_runtime_origin(
            publication.saved.path,
            project_root=root,
            expected_publication_identity=publication.saved.identity,
            expected_observation_identity=stored.identity,
        )
        if reopened != origin or custody.recovery_observations(root) != observations:
            raise ValueError("Runtime handoff changed while recording observations")
        closing = publication.inspect()
        if (
            closing["source"]["original_unchanged"] is not True
            or closing["foreign_staging"]
            or any(row["state"] != "published" for row in closing["steps"])
        ):
            raise ValueError("Runtime source changed during lifecycle handoff")
        publication._state.custody = custody
        publication._state.diagnostic = owner
        publication._state.origin = origin
        publication._state.observation = stored
        return custody
    except BaseException:
        if custody is not None:
            custody.active = False
        _discard_diagnostic(owner)
        raise
