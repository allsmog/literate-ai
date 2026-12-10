"""Fresh, read-only source custody for independently verified interrupted output.

The separate restart observer grants no source exclusion. Only this issued live
selection joins its complete current output evidence to actual canonical source
capture. Saved records, copied selections and expired contexts cannot do so.
"""

from __future__ import annotations

import os
import weakref
from contextlib import contextmanager
from pathlib import Path

from literate_ai.contracts.html_trees import HtmlTreeRenderRequest

from .html_tree_output_initialization import _node
from .html_tree_restart_observation import RecordedHtmlTreeOutput
from .native_sdk_tree_custody import _capture_composed_native_tree
from .repository_refresh import _local_identity_wire
from .retained_project_inputs import _root

_ISSUER = object()
_OBSERVATIONS = weakref.WeakKeyDictionary()


def _record(value):
    if type(value) is not RecoveryHtmlTreeSource:
        raise TypeError("html.tree.original-recovery-source-required")
    record = _OBSERVATIONS.get(value)
    if record is None:
        raise ValueError("html.tree.recovery-source-context-ended")
    record["paths_current"]()
    return record


class RecoveryHtmlTreeSource:
    """One current hash-only source context, with no publication methods."""

    __slots__ = ("__weakref__",)

    def __init__(self, *, _issuer):
        if _issuer is not _ISSUER:
            raise TypeError("html.tree.original-recovery-source-required")

    def __setattr__(self, name, value):
        raise TypeError("recovery source observations are immutable")

    @property
    def tree(self):
        return _record(self)["tree"]

    @property
    def retained_memory_bytes(self):
        record = _record(self)
        return record["retained_memory"]()

    def require_current(self, *, reserved_memory_bytes=0):
        _record(self)["current"](reserved_memory_bytes)

    def to_dict(self):
        self.require_current()
        return {
            "kind": "tree-html-recovery-source-observation",
            "source_identity": self.tree.identity.uri,
            "current_source_verified": True,
            "grants_output_ownership": False,
            "source_exclusion_scope": (
                "original verified namespace and any live owned index"
            ),
        }

    def __copy__(self):
        raise TypeError("recovery source observations cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("recovery source observations cannot be copied")

    def __reduce__(self):
        raise TypeError("recovery source observations cannot be restored")


def _recovery_source_capture_exclusions(value, source, *, reserved_memory_bytes=0):
    record = _record(value)
    if _root(Path(source)) != record["source"]:
        raise ValueError("html.tree.recovery-source-selection-differs")

    def current(*, reserved_memory_bytes=0):
        record["paths_current"]()
        retained = record["retained_memory"]()
        if type(reserved_memory_bytes) is not int or reserved_memory_bytes < retained:
            raise ValueError("html.tree.recovery-source-reservation-missing")
        if reserved_memory_bytes > record["max_metadata_memory_bytes"]:
            raise ValueError("html.tree.recovery-source-memory-policy-exceeded")
        # Each complete capture audits all output files before and after its
        # scan. Per-entry callbacks keep the original descriptors, directory
        # clocks, index and evidence live without rehashing the entire output
        # for every source member. No source context is issued before the
        # closing full audit succeeds.
        record["paths_current"]()

    current(reserved_memory_bytes=reserved_memory_bytes)
    namespace = record["namespace"]
    directories = (
        frozenset((namespace.relative_to(source).as_posix(),))
        if namespace.is_relative_to(source)
        else frozenset()
    )
    # Only the acknowledged canonical writer's actual live index handle can
    # select an index. Saved snapshots and recognizable foreign HTML cannot.
    index = record["index"]
    files = (
        frozenset((index.relative_to(source).as_posix(),))
        if index is not None and index.is_relative_to(source)
        else frozenset()
    )
    return directories, files, current


def _recovery_source_linked_exclusion_guard(value, source):
    if type(value) is not RecoveryHtmlTreeSource:
        return None
    record = _record(value)
    if _root(Path(source)) != record["source"]:
        raise ValueError("html.tree.recovery-source-selection-differs")

    def verify(name, metadata):
        current = _record(value)
        path = source / name
        if current["index"] != path:
            raise ValueError("html.tree.recovery-source-linked-index-differs")
        from .html_tree_recorded_recovery_index import _require_recorded_index_link

        return _require_recorded_index_link(
            current["index_observation"], path, metadata
        )

    return verify


@contextmanager
def observe_recovery_html_tree_source(
    project_root,
    request,
    *,
    recorded_output,
    require_authority_current,
    reserved_external_memory_bytes=0,
    _require_original_source_identity=True,
):
    """Issue a separate original source context after complete native validation.

    Every capture is hashing-only with no CAS or scratch workspace. The initial
    and closing complete source commitments must agree. Ordinary recovery also
    requires agreement with the independently observed generation. The private
    changed-source mode captures a new stable source beside verified original
    output, without granting publication rights. Evidence and renderer guards remain
    live throughout. This never reopens or grants an output writer.
    """
    if (
        not isinstance(request, HtmlTreeRenderRequest)
        or type(recorded_output) is not RecordedHtmlTreeOutput
        or not callable(require_authority_current)
    ):
        raise TypeError("html.tree.typed-recovery-source-context-required")
    if (
        type(reserved_external_memory_bytes) is not int
        or reserved_external_memory_bytes < 0
        or type(_require_original_source_identity) is not bool
    ):
        raise ValueError("html.tree.recovery-source-memory-policy-exceeded")
    project = _root(Path(project_root))
    recorded_output.require_current(
        reserved_memory_bytes=reserved_external_memory_bytes
    )
    selected_project, selected_request, source, namespace, source_node = (
        recorded_output._values[7]
    )
    if project != selected_project or request.identity != selected_request.identity:
        raise ValueError("html.tree.recovery-source-output-selection-differs")
    # This tuple slot is fixed for the lifetime of the original observation.
    # Retain its non-authorizing byte count once; paths_current below still
    # validates original native evidence on every accounting/capture guard.
    recorded_memory_bytes = recorded_output.retained_memory_bytes
    limits = request.limits
    process, active, observed, issued = os.getpid(), True, None, None

    def paths_current():
        if not active or os.getpid() != process:
            raise ValueError("html.tree.recovery-source-context-ended")
        require_authority_current()
        if _local_identity_wire(_node(_root(source).lstat())) != source_node:
            raise ValueError("html.tree.recovery-source-root-changed")
        # A cheap descriptor/path check; complete file revalidation follows at
        # each capture boundary without recursively capturing source here.
        recorded_output._values[1]()

    def retained_memory():
        paths_current()
        return (
            recorded_memory_bytes
            + reserved_external_memory_bytes
            + (0 if observed is None else observed.index.metadata_memory_bound)
        )

    def capture(additional_memory=0):
        paths_current()
        if type(additional_memory) is not int or additional_memory < 0:
            raise ValueError("html.tree.recovery-source-memory-policy-exceeded")
        reserved = retained_memory() + additional_memory
        if reserved >= limits.max_metadata_memory_bytes:
            raise ValueError("html.tree.recovery-source-memory-policy-exceeded")
        external = reserved - recorded_memory_bytes
        recorded_output.require_current(reserved_memory_bytes=external)
        tree = _capture_composed_native_tree(
            source,
            store=None,
            limits=limits.source,
            case_sensitive=request.case_sensitive,
            max_descriptor_bytes=limits.max_descriptor_bytes,
            max_descriptor_total_bytes=limits.max_descriptor_total_bytes,
            max_index_bytes=limits.max_index_bytes,
            max_metadata_memory_bytes=limits.max_metadata_memory_bytes,
            output_custody=issued,
            reserved_memory_bytes=reserved,
            budget_capture=True,
            retain_payloads=False,
        )
        recorded_output.require_current(
            reserved_memory_bytes=external + tree.index.metadata_memory_bound
        )
        paths_current()
        return tree

    def require_current(additional_memory=0):
        closing = capture(additional_memory)
        if closing.identity != observed.identity:
            raise ValueError("html.tree.recovery-source-stale")
        paths_current()

    try:
        paths_current()
        issued = RecoveryHtmlTreeSource(_issuer=_ISSUER)
        _OBSERVATIONS[issued] = {
            "paths_current": paths_current,
            "source": source,
            "namespace": namespace,
            "index": recorded_output._values[8],
            "index_observation": recorded_output._values[9],
            "output": recorded_output,
            "retained_memory": retained_memory,
            "max_metadata_memory_bytes": limits.max_metadata_memory_bytes,
            "tree": None,
            "current": require_current,
        }
        observed = capture()
        if (
            _require_original_source_identity
            and observed.identity != recorded_output.tree.identity
        ):
            raise ValueError("html.tree.recovery-source-stale")
        _OBSERVATIONS[issued]["tree"] = observed
        require_current()
        yield issued
        require_current()
    finally:
        active = False
        observed = None
        if issued is not None:
            _OBSERVATIONS.pop(issued, None)
