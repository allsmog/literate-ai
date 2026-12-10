"""Read-only native index custody joined to a verified recovery journal.

The retained signature selects an inode to inspect; it cannot restore the former
publisher. Link transitions may change ctime, so only a completed journal binds
the final clock. Every observation still binds all current clocks while live.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import weakref
from contextlib import ExitStack, contextmanager

from literate_ai.contracts.identity import canonical_json_bytes

from .html_publication import read_output
from .html_tree_file_custody import _integer_wire
from .html_tree_output_initialization import _node
from .repository_refresh import _local_identity_wire
from .retained_project_inputs import _root

_ISSUER = object()
_OBSERVATIONS = weakref.WeakKeyDictionary()
_OBSERVATION_SCHEMA = "literate-ai/tree-html-recorded-recovery-index-observation@1"


class RecordedRecoveryIndexObservation:
    __slots__ = ("__weakref__",)

    def __init__(self, *, _issuer):
        if _issuer is not _ISSUER:
            raise TypeError("html.tree.original-recorded-index-required")

    def require_current(self):
        _record(self)

    @property
    def content(self):
        return _record(self)["content"]

    def to_dict(self):
        record = _record(self)
        return json.loads(
            canonical_json_bytes(
                {
                    "schema": _OBSERVATION_SCHEMA,
                    "index_path": record["relative_index"],
                    "temporary_name": record["temporary_name"],
                    "node": record["node"],
                    "original_signature": record["original_signature"],
                    "current_signature": _local_identity_wire(record["signature"]),
                    "identity": "sha256:"
                    + hashlib.sha256(record["content"]).hexdigest(),
                    "index_state": record["index_state"],
                    "link_count": 2 if record["index_state"] == "linked" else 1,
                    "grants_output_ownership": False,
                }
            )
        )

    def __copy__(self):
        raise TypeError("recorded index observations cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("recorded index observations cannot be copied")

    def __reduce__(self):
        raise TypeError("recorded index observations cannot be restored")


def _record(value):
    if (
        type(value) is not RecordedRecoveryIndexObservation
        or value not in _OBSERVATIONS
    ):
        raise ValueError("html.tree.recovery-index-observation-ended")
    record = _OBSERVATIONS[value]
    record["current"]()
    return record


def _require_recorded_index_selection(value, project, request):
    record = _record(value)
    if record["root"] != project or record["request"] != request.identity:
        raise ValueError("html.tree.recovery-index-selection-differs")
    return record["path"], record["committed"], record["namespace_entries"]


def _require_recorded_index_link(value, path, metadata):
    """Verify exactly the two current names before a linked source exclusion."""
    record = _record(value)
    if (
        record["path"] != path
        or not record["committed"]
        or record["temporary"] is None
        or metadata.st_nlink != 2
        or _local_identity_wire(_node(metadata)) != record["node"]
        or (
            metadata.st_dev,
            metadata.st_ino,
            metadata.st_size,
            metadata.st_mtime_ns,
            metadata.st_ctime_ns,
            metadata.st_mode,
        )
        != record["signature"]
    ):
        raise ValueError("html.tree.recorded-recovery-index-links-differ")
    return True


@contextmanager
def _observe_completed_initial_index(
    root, request, checkpoint, published, *, require_evidence_current
):
    """Reopen the final original inode, with no temporary or publication grant."""
    signature = published.get("index_signature")
    if (
        type(signature) is not list
        or len(signature) != 6
        or not all(_integer_wire(value) for value in signature)
        or type(published.get("index_identity")) is not str
        or re.fullmatch(r"sha256:[0-9a-f]{64}", published["index_identity"]) is None
    ):
        raise ValueError("html.tree.completed-initial-index-binding-required")
    root = _root(root)
    index = root / request.index_path
    maximum = min(65536, request.limits.max_page_bytes)
    active, process = True, os.getpid()
    with ExitStack() as stack:
        parent = os.open(
            _root(index.parent),
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
        )
        stack.callback(os.close, parent)
        if _local_identity_wire(_node(os.fstat(parent))) != checkpoint["output_node"]:
            raise ValueError("html.tree.completed-initial-index-parent-differs")
        require_evidence_current()
        snapshot = read_output(index, maximum_bytes=maximum)
        if (
            snapshot is None
            or _local_identity_wire(snapshot.signature) != signature
            or "sha256:" + hashlib.sha256(snapshot.content).hexdigest()
            != published["index_identity"]
        ):
            raise ValueError("html.tree.completed-initial-index-differs")
        descriptor = os.open(
            index.name,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=parent,
        )
        stack.callback(os.close, descriptor)
        original_node = _node(os.fstat(descriptor))

        def current():
            if not active or os.getpid() != process:
                raise ValueError("html.tree.recovery-index-observation-ended")
            require_evidence_current()
            if (
                _local_identity_wire(_node(_root(index.parent).lstat()))
                != checkpoint["output_node"]
                or _local_identity_wire(_node(os.fstat(parent)))
                != checkpoint["output_node"]
            ):
                raise ValueError("html.tree.completed-initial-index-parent-differs")
            for node in (
                os.fstat(descriptor),
                os.stat(index.name, dir_fd=parent, follow_symlinks=False),
            ):
                if (
                    _node(node) != original_node
                    or node.st_uid != os.geteuid()
                    or node.st_nlink != 1
                    or (
                        node.st_dev,
                        node.st_ino,
                        node.st_size,
                        node.st_mtime_ns,
                        node.st_ctime_ns,
                        node.st_mode,
                    )
                    != snapshot.signature
                ):
                    raise ValueError("html.tree.completed-initial-index-changed")
            if read_output(index, maximum_bytes=maximum) != snapshot:
                raise ValueError("html.tree.completed-initial-index-changed")

        current()
        issued = RecordedRecoveryIndexObservation(_issuer=_ISSUER)
        _OBSERVATIONS[issued] = {
            "root": root,
            "request": request.identity,
            "relative_index": request.index_path,
            "temporary_name": None,
            "namespace_entries": frozenset(),
            "original_signature": signature,
            "index_state": "committed",
            "path": index,
            "temporary": None,
            "committed": True,
            "content": snapshot.content,
            "node": _local_identity_wire(original_node),
            "signature": snapshot.signature,
            "current": current,
        }
        try:
            yield issued
            current()
        finally:
            active = False
            _OBSERVATIONS.pop(issued, None)


@contextmanager
def _observe_recorded_recovery_index(
    root,
    request,
    checkpoint,
    staged_index,
    *,
    published,
    require_evidence_current,
    _cleanup_observation=None,
):
    if (
        type(staged_index) is not dict
        or set(staged_index)
        != {"name", "node", "signature", "identity", "grants_output_ownership"}
        or staged_index["grants_output_ownership"] is not False
        or not isinstance(staged_index["name"], str)
        or re.fullmatch(r"\.litai-html-[A-Za-z0-9_-]{1,116}", staged_index["name"])
        is None
        or type(staged_index["node"]) is not list
        or len(staged_index["node"]) != 5
        or type(staged_index["signature"]) is not list
        or len(staged_index["signature"]) != 6
    ):
        raise ValueError("html.tree.recorded-recovery-index-invalid")
    root = _root(root)
    temporary = root / request.namespace_path / staged_index["name"]
    original_temporary = temporary
    namespace_entries = frozenset()
    temporary_parent_node = checkpoint["namespace_node"]
    if _cleanup_observation is not None:
        from .html_tree_cleanup_observation import (
            _cleanup_selection,
            _require_cleanup_local_current,
        )

        alternate, namespace_entries, cleanup_node = _cleanup_selection(
            _cleanup_observation, root, request, original_temporary
        )
        if alternate is not None:
            if os.path.lexists(original_temporary):
                raise ValueError("html.tree.cleanup-original-temporary-still-present")
            temporary, temporary_parent_node = alternate, cleanup_node
    index = root / request.index_path
    maximum = min(65536, request.limits.max_page_bytes)
    active, process = True, os.getpid()
    issued = None
    with ExitStack() as stack:
        parents = {}
        for parent, expected in (
            (temporary.parent, temporary_parent_node),
            (index.parent, checkpoint["output_node"]),
        ):
            descriptor = os.open(
                _root(parent),
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
            )
            stack.callback(os.close, descriptor)
            if _local_identity_wire(_node(os.fstat(descriptor))) != expected:
                raise ValueError("html.tree.recovery-index-parent-differs")
            parents[parent] = (descriptor, expected)
        snapshots = {
            path: read_output(path, maximum_bytes=maximum)
            for path in (temporary, index)
        }
        present = [path for path, snapshot in snapshots.items() if snapshot is not None]
        if published is not None and (present != [index]):
            raise ValueError("html.tree.completed-recovery-index-missing")
        index_state = (
            "committed"
            if published is not None
            else "linked"
            if len(present) == 2
            else "committed-unrecorded"
            if index in present
            else "pending"
            if temporary in present
            else "absent"
        )
        descriptors = {}
        for path in present:
            descriptor = os.open(
                path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                dir_fd=parents[path.parent][0],
            )
            stack.callback(os.close, descriptor)
            node = os.fstat(descriptor)
            snapshot = snapshots[path]
            signature = _local_identity_wire(snapshot.signature)
            original = staged_index["signature"]
            if (
                _local_identity_wire(_node(node)) != staged_index["node"]
                or node.st_uid != os.geteuid()
                or node.st_nlink != len(present)
                or signature[:4] != original[:4]
                or signature[-1] != original[-1]
                or "sha256:" + hashlib.sha256(snapshot.content).hexdigest()
                != staged_index["identity"]
                or index_state == "pending"
                and signature != original
                or published is not None
                and signature != published.get("index_signature")
            ):
                raise ValueError("html.tree.recorded-recovery-index-differs")
            descriptors[path] = (descriptor, node.st_nlink)

        def current():
            if not active or os.getpid() != process:
                raise ValueError("html.tree.recovery-index-observation-ended")
            require_evidence_current()
            if _cleanup_observation is not None:
                _require_cleanup_local_current(_cleanup_observation)
            if temporary != original_temporary and os.path.lexists(original_temporary):
                raise ValueError("html.tree.cleanup-original-temporary-still-present")
            for parent, (descriptor, expected) in parents.items():
                if (
                    _local_identity_wire(_node(_root(parent).lstat())) != expected
                    or _local_identity_wire(_node(os.fstat(descriptor))) != expected
                ):
                    raise ValueError("html.tree.recovery-index-parent-differs")
            for path, before in snapshots.items():
                if read_output(path, maximum_bytes=maximum) != before:
                    raise ValueError("html.tree.recorded-recovery-index-changed")
                if before is not None:
                    descriptor, links = descriptors[path]
                    node = os.fstat(descriptor)
                    if (
                        _local_identity_wire(_node(node)) != staged_index["node"]
                        or node.st_nlink != links
                        or (
                            node.st_dev,
                            node.st_ino,
                            node.st_size,
                            node.st_mtime_ns,
                            node.st_ctime_ns,
                            node.st_mode,
                        )
                        != before.signature
                    ):
                        raise ValueError("html.tree.recorded-recovery-index-changed")

        current()
        if present:
            issued = RecordedRecoveryIndexObservation(_issuer=_ISSUER)
            _OBSERVATIONS[issued] = {
                "root": root,
                "request": request.identity,
                "relative_index": request.index_path,
                "temporary_name": original_temporary.name,
                "namespace_entries": namespace_entries
                | (
                    frozenset({original_temporary.name})
                    if original_temporary in present
                    else frozenset()
                ),
                "original_signature": staged_index["signature"],
                "index_state": index_state,
                "path": index if index in present else temporary,
                "temporary": temporary if temporary in present else None,
                "committed": index in present,
                "content": snapshots[present[0]].content,
                "node": staged_index["node"],
                "signature": snapshots[present[0]].signature,
                "current": current,
            }
        try:
            yield issued, index_state, current
            current()
        finally:
            active = False
            if issued is not None:
                _OBSERVATIONS.pop(issued, None)
