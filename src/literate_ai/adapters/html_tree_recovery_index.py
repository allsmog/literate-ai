"""Live index observations within a freshly acknowledged recovery operation.

Only the canonical HTML writer's staging callback and returned creation snapshot
are joined here. Saved snapshots cannot restore an authorization or observation.
"""

from __future__ import annotations

import hashlib
import os
import weakref
from contextlib import contextmanager

from literate_ai.contracts.identity import ContentIdentity, canonical_identity

from .html_publication import OutputSnapshot, read_output
from .html_tree_output_initialization import _node
from .repository_refresh import _local_identity_wire
from .retained_project_inputs import _root

_ISSUER = object()
_SCOPES = weakref.WeakKeyDictionary()
_INDICES = weakref.WeakKeyDictionary()
RECOVERY_OPERATION_MEMORY_RESERVATION = 3 * (16 * 65536 + 65536)


class RecoveryPublicationAuthorization:
    __slots__ = ("__weakref__",)

    def __init__(self, *, _issuer):
        if _issuer is not _ISSUER:
            raise TypeError("html.tree.original-recovery-authorization-required")

    def __copy__(self):
        raise TypeError("recovery authorization cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("recovery authorization cannot be copied")

    def __reduce__(self):
        raise TypeError("recovery authorization cannot be restored")


def _scope(value):
    if type(value) is not RecoveryPublicationAuthorization or value not in _SCOPES:
        raise ValueError("html.tree.recovery-authorization-ended")
    record = _SCOPES[value]
    if os.getpid() != record["process"]:
        raise ValueError("html.tree.recovery-authorization-process-differs")
    record["current"]()
    return record


@contextmanager
def _authorize_recovery_publication(
    candidate, acknowledgement, *, require_lifecycle_current
):
    from .html_tree_recovery_plan import _candidate_record

    if not isinstance(acknowledgement, ContentIdentity) or not callable(
        require_lifecycle_current
    ):
        raise TypeError("html.tree.typed-recovery-authorization-required")
    record = _candidate_record(candidate)
    if not record.get("permits_new_publication_authorization", False):
        raise ValueError("html.tree.read-only-recovery-candidate")
    candidate.require_current()
    if canonical_identity(candidate.plan) != acknowledgement:
        raise ValueError("html.tree.recovery-plan-acknowledgement-mismatch")
    issued = RecoveryPublicationAuthorization(_issuer=_ISSUER)
    _SCOPES[issued] = {
        "root": record["root"],
        "request": record["request"],
        "checkpoint": record["checkpoint"],
        "process": os.getpid(),
        "current": require_lifecycle_current,
        "pending": None,
    }
    record = None  # Do not retain the closed candidate's large generation maps.
    try:
        _scope(issued)
        yield issued
        _scope(issued)
    finally:
        _SCOPES.pop(issued, None)


class OwnedRecoveryIndexObservation:
    __slots__ = ("__weakref__",)

    def __init__(self, *, _issuer):
        if _issuer is not _ISSUER:
            raise TypeError("html.tree.original-recovery-index-required")

    def require_current(self):
        _index_record(self)["current"]()

    @property
    def path(self):
        record = _index_record(self)
        record["current"]()
        return record["path"]

    @property
    def committed(self):
        return _index_record(self)["committed"]

    @property
    def content(self):
        record = _index_record(self)
        record["current"]()
        return record["snapshot"].content

    def to_dict(self):
        record = _index_record(self)
        record["current"]()
        return {
            "name": record["path"].name,
            "node": _local_identity_wire(record["node"]),
            "signature": _local_identity_wire(record["snapshot"].signature),
            "identity": "sha256:"
            + hashlib.sha256(record["snapshot"].content).hexdigest(),
            "grants_output_ownership": False,
        }

    def __copy__(self):
        raise TypeError("owned index observations cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("owned index observations cannot be copied")

    def __reduce__(self):
        raise TypeError("owned index observations cannot be restored")


def _index_record(value):
    if type(value) is not OwnedRecoveryIndexObservation or value not in _INDICES:
        raise ValueError("html.tree.recovery-index-observation-ended")
    record = _INDICES[value]
    _scope(record["authorization"])
    return record


def _require_recovery_index_selection(value, project, request):
    if type(value) is not OwnedRecoveryIndexObservation:
        from .html_tree_recorded_recovery_index import _require_recorded_index_selection

        return _require_recorded_index_selection(value, project, request)
    record = _index_record(value)
    scope = _scope(record["authorization"])
    if scope["root"] != project or scope["request"].identity != request.identity:
        raise ValueError("html.tree.recovery-index-selection-differs")
    record["current"]()
    return (
        record["path"],
        record["committed"],
        frozenset() if record["committed"] else frozenset({record["path"].name}),
    )


@contextmanager
def _observe_owned_recovery_index(authorization, path, snapshot, *, committed=False):
    scope = _scope(authorization)
    if type(snapshot) is not OutputSnapshot or type(committed) is not bool:
        raise TypeError("html.tree.actual-recovery-index-snapshot-required")
    request, root = scope["request"], scope["root"]
    namespace, index = root / request.namespace_path, root / request.index_path
    if (
        committed
        and path != index
        or not committed
        and (
            path.parent != namespace
            or not path.name.startswith(".litai-html-")
            or len(path.name) > 128
        )
    ):
        raise ValueError("html.tree.recovery-index-path-differs")
    maximum = min(65536, request.limits.max_page_bytes)
    if not 0 < len(snapshot.content) <= maximum:
        raise ValueError("html.tree.recovery-index-byte-policy-exceeded")
    if committed:
        previous = scope["pending"]
        if (
            previous is None
            or snapshot.signature[:4] != previous.signature[:4]
            or snapshot.signature[-1] != previous.signature[-1]
            or snapshot.content != previous.content
        ):
            raise ValueError("html.tree.recovery-index-created-inode-differs")
    elif scope["pending"] is not None:
        raise ValueError("html.tree.recovery-index-staging-repeated")
    expected_parent = scope["checkpoint"][
        "output_node" if committed else "namespace_node"
    ]
    parent = _root(path.parent)
    parent_fd = os.open(
        parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    )
    descriptor = None
    issued = None
    try:
        if _local_identity_wire(_node(os.fstat(parent_fd))) != expected_parent:
            raise ValueError("html.tree.recovery-index-parent-differs")
        descriptor = os.open(
            path.name,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=parent_fd,
        )
        node = _node(os.fstat(descriptor))
        if node[3] != os.geteuid():
            raise ValueError("html.tree.recovery-index-owner-differs")

        def current():
            _scope(authorization)
            if (
                _local_identity_wire(_node(_root(parent).lstat())) != expected_parent
                or _local_identity_wire(_node(os.fstat(parent_fd))) != expected_parent
                or _node(os.fstat(descriptor)) != node
                or os.fstat(descriptor).st_nlink != 1
                or read_output(path, maximum_bytes=maximum) != snapshot
            ):
                raise ValueError("html.tree.recovery-index-custody-changed")

        current()
        if not committed:
            scope["pending"] = snapshot
        issued = OwnedRecoveryIndexObservation(_issuer=_ISSUER)
        _INDICES[issued] = {
            "authorization": authorization,
            "path": path,
            "snapshot": snapshot,
            "node": node,
            "current": current,
            "committed": committed,
        }
        yield issued
        # The canonical writer may have linked/unlinked its own temporary before
        # returning. Its final creation snapshot is joined separately above.
        if committed:
            current()
    finally:
        if issued is not None:
            _INDICES.pop(issued, None)
        if descriptor is not None:
            os.close(descriptor)
        os.close(parent_fd)
