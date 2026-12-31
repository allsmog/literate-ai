"""Live recovered-source handoff and exact passive recovered-origin read-back."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes

from .lifecycle_lock import (
    _CUSTODY_CONSTRUCTOR,
    _directory_node,
    _LifecycleRuntimeCustody,
    _OwnedDiagnostic,
    _stamp,
    project_lifecycle_lock_path,
)
from .retained_layout_recovery import _file_stamp, _read_file
from .retained_layout_recovery_plan import _original
from .retained_layout_runtime_action import read_initial_runtime_publication
from .retained_layout_runtime_handoff import (
    _OBSERVATION_BYTES,
    _discard_diagnostic,
    _observation_path,
    _persist_observation,
)
from .retained_layout_runtime_origin import (
    _decode_runtime_origin,
    observe_initial_runtime_origin,
)
from .retained_layout_runtime_recovery import (
    _MAXIMUM,
    InitialRuntimeRecovery,
    read_initial_runtime_recovery,
)
from .retained_layout_runtime_recovery_history import (
    _inspect_runtime_recovery_history,
    _same_node,
)
from .retained_layout_runtime_recovery_plan import _record_frame
from .retained_project_inputs import _directory_access, _parent_descriptor, _root

_SCHEMA = "literate-ai/recovered-runtime-handoff-observation@1"


def _read_recovered_evidence(root, publication, saved, expected_observation_identity):
    """Validate immutable historical evidence without adopting its old hint."""
    record = saved.to_dict()
    path = _observation_path(saved)
    with _directory_access(path.parent) as access:
        parent = access.directory(())[0]
        raw, physical = _read_file(parent, path.name, _OBSERVATION_BYTES)
        document = json.loads(raw)
        frame = _record_frame(saved.path, "recovery.json", _MAXIMUM)
        if (
            not isinstance(document, dict)
            or set(document)
            != {
                "schema",
                "recovery_identity",
                "record_node",
                "source_record_physical",
                "origin",
                "mutation_authorized",
            }
            or document["schema"] != _SCHEMA
            or document["recovery_identity"] != saved.identity
            or document["mutation_authorized"] is not False
            or decode_stat_stamp(document["record_node"]) != physical[:3]
            or tuple(document["source_record_physical"]) != tuple(frame["physical"])
            or physical[7] != os.getuid()
            or stat.S_IMODE(physical[2]) != 0o600
            or canonical_json_bytes(document) != raw
            or canonical_identity(document).uri != expected_observation_identity
        ):
            raise ValueError(
                "Recovered origin observation identity or physical binding differs"
            )
        origin = _decode_runtime_origin(root, document["origin"])
        metadata = publication.to_dict()["metadata"]
        before = record["runtime_before"][0]
        primary, hint = origin.runtime
        if (
            origin.original_observation_identity
            != publication.to_dict()["source"]["observation_identity"]
            or origin.root_node[:3]
            != decode_stat_stamp(publication.to_dict()["source"]["root_stamp"][:3])
            or origin.root_node != _directory_node(root.lstat())
            or primary.relative_path != metadata[0]["path"]
            or hint.relative_path != metadata[1]["path"]
            or not _same_node(
                encode_stat_stamp(primary.physical),
                before["physical"],
                primary.sha256,
                before["sha256"],
                moved=before["state"] == "staged" and metadata[0]["group"] is None,
            )
            or not _same_node(
                encode_stat_stamp(hint.physical),
                record["fresh_physical"],
                hint.sha256,
                hashlib.sha256(record["diagnostic_content"].encode()).hexdigest(),
                moved=True,
            )
        ):
            raise ValueError("Recovered origin differs from its pre-effect producer")
        if (
            _read_file(parent, path.name, _OBSERVATION_BYTES) != (raw, physical)
            or _record_frame(saved.path, "recovery.json", _MAXIMUM) != frame
        ):
            raise ValueError("Recovered origin changed during read-back")
        access.directory(())
    return origin, physical


def read_recovered_runtime_origin(
    recovery_path,
    *,
    project_root,
    publication_path,
    expected_publication_identity,
    expected_recovery_identity,
    expected_observation_identity,
):
    """Return passive current provenance, including exact normal hint retirement.

    Original source admission remains separate. This reader recognizes runtime
    files and never reconstructs a live owner or source-mutation capability.
    """
    root = _root(Path(project_root))
    publication = read_initial_runtime_publication(
        publication_path,
        project_root=root,
        expected_identity=expected_publication_identity,
    )
    saved = read_initial_runtime_recovery(
        recovery_path,
        project_root=root,
        publication_path=publication.path,
        expected_publication_identity=publication.identity,
        expected_identity=expected_recovery_identity,
    )
    origin, physical = _read_recovered_evidence(
        root, publication, saved, expected_observation_identity
    )
    origin.current_paths(root)
    observed = _inspect_runtime_recovery_history(
        root,
        publication.path,
        saved.path,
        expected_publication_identity=publication.identity,
        expected_recovery_identity=saved.identity,
        retired_origin=origin,
    )
    if set(observed["blocked_reasons"]) - {"original-source-changed"}:
        raise ValueError("Recovered origin runtime history is unresolved")
    closing = _read_recovered_evidence(
        root, publication, saved, expected_observation_identity
    )
    if closing != (origin, physical):
        raise ValueError("Recovered origin changed during read-back")
    origin.current_paths(root)
    return origin


def complete_runtime_recovery_handoff(recovery):
    """Delegate source provenance only from this successful live recovery scope."""
    if type(recovery) is not InitialRuntimeRecovery:
        raise TypeError("Live runtime recovery required")
    observed = recovery.inspect()
    state = recovery._state
    if (
        not state.completed
        or state.handoff_started
        or observed["blocked_reasons"]
        or observed["fresh_diagnostic"]["state"] != "published"
    ):
        raise ValueError("Recovered handoff requires completed live recovery")
    state.handoff_started = True
    root = recovery.root
    primary = project_lifecycle_lock_path(root)
    owner = _OwnedDiagnostic(primary.with_name(primary.name + ".owner.json"))
    custody = None
    try:
        owner.descriptor = os.dup(recovery.fresh)
        os.set_inheritable(owner.descriptor, False)
        parent_context = _parent_descriptor(owner.path)
        owner.parent = parent_context.__enter__()
        owner.parent_context = parent_context
        owner.parent_node = _directory_node(os.fstat(owner.parent))
        owner.content = recovery.saved.to_dict()["diagnostic_content"].encode()
        owner.named_stamp = _stamp(
            os.stat(owner.path.name, dir_fd=owner.parent, follow_symlinks=False)
        )
        owner.opened_stamp = _stamp(os.fstat(owner.descriptor))
        owner.leased = True
        if not owner._current():
            raise ValueError("Recovered current-process diagnostic changed")
        custody = _LifecycleRuntimeCustody(
            _CUSTODY_CONSTRUCTOR,
            root,
            primary,
            recovery.pins[0][1],
            owner,
            primary_created=False,
        )
        custody._initial_source_recovery = recovery
        state.pending_custody = custody
        original = _original(recovery.publication.to_dict()["source"])
        origin = observe_initial_runtime_origin(root, original, custody)
        runtime = custody.recovery_observations(root)
        stored = _persist_observation(
            recovery.saved,
            origin,
            schema=_SCHEMA,
            identity_field="recovery_identity",
            record_physical=_file_stamp(os.fstat(recovery.record_pin[1])),
        )
        reopened = read_recovered_runtime_origin(
            recovery.saved.path,
            project_root=root,
            publication_path=recovery.publication.path,
            expected_publication_identity=recovery.publication.identity,
            expected_recovery_identity=recovery.saved.identity,
            expected_observation_identity=stored.identity,
        )
        if reopened != origin or custody.recovery_observations(root) != runtime:
            raise ValueError("Recovered origin changed while recording handoff")
        recovery._require_original_source(custody, root, original.namespace.identity)
        state.custody, state.diagnostic, state.origin, state.observation = (
            custody,
            owner,
            origin,
            stored,
        )
        return custody
    except BaseException:
        if custody is not None:
            custody.active = False
        _discard_diagnostic(owner)
        raise
    finally:
        state.pending_custody = None
