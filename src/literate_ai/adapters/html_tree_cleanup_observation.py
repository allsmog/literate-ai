"""Current read-only cleanup custody; retained records never grant deletion."""

from __future__ import annotations

import json
import os
import re
import weakref
from contextlib import ExitStack, contextmanager

from literate_ai.contracts.identity import canonical_json_bytes

from .html_publication import _signature
from .html_tree_journal_observation import _private_directory
from .html_tree_output_initialization import _node
from .repository_refresh import _local_identity_wire
from .retained_project_inputs import _root

CLEANUP_OBSERVATION_MEMORY_RESERVATION = 65536
_ISSUER = object()
_OBSERVATIONS = weakref.WeakKeyDictionary()


def _require_cleanup_local_current(value):
    if type(value) is not RecordedHtmlTreeCleanup or value not in _OBSERVATIONS:
        raise ValueError("html.tree.cleanup-observation-ended")
    _OBSERVATIONS[value]["local_current"]()


def _record(value):
    if type(value) is not RecordedHtmlTreeCleanup or value not in _OBSERVATIONS:
        raise ValueError("html.tree.cleanup-observation-ended")
    record = _OBSERVATIONS[value]
    record["current"]()
    return record


class RecordedHtmlTreeCleanup:
    __slots__ = ("__weakref__",)

    def __init__(self, *, _issuer):
        if _issuer is not _ISSUER:
            raise TypeError("html.tree.original-cleanup-observation-required")

    def require_current(self):
        _record(self)

    def to_dict(self):
        record = _record(self)
        return json.loads(
            canonical_json_bytes(
                {
                    "schema": "literate-ai/tree-html-cleanup-observation@1",
                    "name": record["path"].name,
                    "node": record["description"]["node"],
                    "file": "index",
                    "state": record["state"],
                    "directory_signature": _local_identity_wire(record["signature"])
                    if record["signature"] is not None
                    else None,
                    "directory_link_count": record["links"],
                    "grants_output_ownership": False,
                }
            )
        )

    def __copy__(self):
        raise TypeError("cleanup observations cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("cleanup observations cannot be copied")

    def __reduce__(self):
        raise TypeError("cleanup observations cannot be restored")


def _cleanup_selection(value, root, request, original_temporary):
    record = _record(value)
    if (
        record["root"] != root
        or record["request"] != request.identity
        or original_temporary.parent != record["path"].parent
    ):
        raise ValueError("html.tree.cleanup-selection-differs")
    return (
        record["path"] / "index" if record["state"] == "with-file" else None,
        frozenset({record["path"].name})
        if record["state"] != "absent"
        else frozenset(),
        record["description"]["node"],
    )


def _names(descriptor):
    names = set()
    with os.scandir(descriptor) as entries:
        for entry in entries:
            if names or entry.name != "index":
                raise ValueError("html.tree.foreign-cleanup-member")
            names.add(entry.name)
    return frozenset(names)


@contextmanager
def _observe_recorded_html_tree_cleanup(
    root,
    request,
    checkpoint,
    description,
    *,
    attempt,
    require_evidence_current,
):
    if (
        not isinstance(attempt, str)
        or re.fullmatch(r"[0-9a-f]{32}", attempt) is None
        or type(description) is not dict
        or set(description) != {"name", "node", "file"}
        or description["name"] != ".litai-html-cleanup-" + attempt
        or description["file"] != "index"
        or type(description["node"]) is not list
        or len(description["node"]) != 5
    ):
        raise ValueError("html.tree.cleanup-record-invalid")
    root = _root(root)
    namespace = _root(root / request.namespace_path)
    path = namespace / description["name"]
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    active, process = True, os.getpid()
    with ExitStack() as stack:
        parent_fd = os.open(namespace, flags)
        stack.callback(os.close, parent_fd)
        if (
            _local_identity_wire(_node(os.fstat(parent_fd)))
            != checkpoint["namespace_node"]
        ):
            raise ValueError("html.tree.cleanup-parent-differs")
        present = os.path.lexists(path)
        descriptor, signature, links = None, None, None
        names = frozenset()
        if present:
            node = _private_directory(path)
            descriptor = os.open(path.name, flags, dir_fd=parent_fd)
            stack.callback(os.close, descriptor)
            opened = os.fstat(descriptor)
            if (
                canonical_json_bytes(_local_identity_wire(node))
                != canonical_json_bytes(description["node"])
                or _node(opened) != node
            ):
                raise ValueError("html.tree.original-cleanup-directory-differs")
            signature, links = _signature(opened), opened.st_nlink
            names = _names(descriptor)
        state = "absent" if not present else "with-file" if names else "empty"

        def local_current():
            if not active or os.getpid() != process:
                raise ValueError("html.tree.cleanup-observation-ended")
            if (
                _local_identity_wire(_node(_root(namespace).lstat()))
                != checkpoint["namespace_node"]
                or _local_identity_wire(_node(os.fstat(parent_fd)))
                != checkpoint["namespace_node"]
                or os.path.lexists(path) != present
            ):
                raise ValueError("html.tree.cleanup-custody-changed")
            if present:
                observed = path.lstat()
                opened = os.fstat(descriptor)
                if (
                    canonical_json_bytes(_local_identity_wire(_node(observed)))
                    != canonical_json_bytes(description["node"])
                    or _signature(observed) != signature
                    or _signature(opened) != signature
                    or observed.st_nlink != links
                    or opened.st_nlink != links
                    or _names(descriptor) != names
                ):
                    raise ValueError("html.tree.cleanup-custody-changed")

        def current():
            if not active or os.getpid() != process:
                raise ValueError("html.tree.cleanup-observation-ended")
            require_evidence_current()
            local_current()

        current()
        issued = RecordedHtmlTreeCleanup(_issuer=_ISSUER)
        _OBSERVATIONS[issued] = {
            "root": root,
            "request": request.identity,
            "path": path,
            "description": description,
            "state": state,
            "signature": signature,
            "links": links,
            "current": current,
            "local_current": local_current,
        }
        try:
            yield issued
            current()
        finally:
            active = False
            _OBSERVATIONS.pop(issued, None)
