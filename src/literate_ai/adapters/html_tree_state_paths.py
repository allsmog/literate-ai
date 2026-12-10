"""Bounded live state-directory guards without repeated ancestor reopening.

Held descriptors do not grant publication. Every use revalidates their no-follow
lineages, exact original nodes, current cache owner and actual marker bytes.
"""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager

from literate_ai.cache_directories import (
    _MARKER,
    _MARKER_SCHEMA,
    CacheDirectoryError,
    _project_owner,
    require_cache_directory_current,
)
from literate_ai.contracts.identity import canonical_json_bytes

from .html_tree_journal_observation import _private_directory
from .html_tree_output_initialization import _node
from .retained_project_inputs import _directory_access

# Each shared directory owner retains at most 32 handles/lineages. Reserve
# both owners and three bounded marker buffers before opening any evidence.
STATE_PATH_MEMORY_RESERVATION = 64 * 8192 + 3 * 65536


def _signature(value):
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_uid,
        value.st_gid,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _marker_current(directory, expected):
    if len(expected) > 65536:
        raise CacheDirectoryError("object cache marker exceeds its byte budget")
    try:
        descriptor = os.open(
            _MARKER,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=directory,
        )
    except OSError as error:
        raise CacheDirectoryError(
            "object cache marker is unavailable or indirect"
        ) from error
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_size != len(expected):
            raise CacheDirectoryError("object cache marker differs")
        content = bytearray()
        while len(content) <= len(expected):
            block = os.read(descriptor, len(expected) + 1 - len(content))
            if not block:
                break
            content.extend(block)
        if (
            content != expected
            or _signature(os.fstat(descriptor)) != _signature(before)
            or _signature(os.stat(_MARKER, dir_fd=directory, follow_symlinks=False))
            != _signature(before)
        ):
            raise CacheDirectoryError("object cache marker changed")
    finally:
        os.close(descriptor)


@contextmanager
def observe_html_tree_state_paths(state, state_node, nodes):
    """Revalidate the already selected private state and its three cache roots.

    Resource-constrained/deep paths retain the existing complete path checks.
    No path, marker, source, or cache is created or repaired by this observer.
    """
    if len(nodes) != 3:
        raise ValueError("html.tree.original-recovery-state-paths-required")

    def fallback():
        if _private_directory(state) != state_node:
            raise ValueError("html.tree.recovery-state-custody-changed")
        for path, expected in nodes.items():
            if _private_directory(path) != expected:
                raise ValueError("html.tree.recovery-state-custody-changed")
            require_cache_directory_current(path, kind="object", project_root=state)

    fallback()
    with _directory_access(state) as access:
        required = sum(len(path.relative_to(state).parts) for path in nodes)
        if access is None or access._capacity < required:
            native_current = fallback
        else:
            directory, _ = access.directory(())
            if _node(os.fstat(directory)) != state_node:
                raise ValueError("html.tree.recovery-state-custody-changed")
            selected = []
            for path, expected in nodes.items():
                relative = path.relative_to(state).parts
                descriptor, _ = access.directory(relative)
                if _node(os.fstat(descriptor)) != expected:
                    raise ValueError("html.tree.recovery-state-custody-changed")
                selected.append((descriptor, expected))

            def native_current():
                access.require_current()
                owner = _project_owner(state)
                expected = canonical_json_bytes(
                    {"schema": _MARKER_SCHEMA, "kind": "object", "project_owner": owner}
                )
                for descriptor, node in selected:
                    if _node(os.fstat(descriptor)) != node:
                        raise ValueError("html.tree.recovery-state-custody-changed")
                    _marker_current(descriptor, expected)
                if _project_owner(state) != owner:
                    raise CacheDirectoryError("object cache project owner changed")
                access.require_current()

        process, active = os.getpid(), True

        def current():
            if not active or os.getpid() != process:
                raise ValueError("html.tree.recovery-state-path-context-ended")
            native_current()

        try:
            current()
            yield current
            current()
        finally:
            active = False


@contextmanager
def observe_html_tree_authority_paths(root, source, project_node, source_node):
    """Keep the original project/source coordinates current through held lineages."""
    from .repository_refresh import _local_identity_wire
    from .retained_project_inputs import _root

    def require_nodes(project, selected):
        if (
            _local_identity_wire(_node(project)) != project_node
            or _local_identity_wire(_node(selected)) != source_node
        ):
            raise ValueError("html.tree.recovery-authority-changed")

    def fallback():
        require_nodes(_root(root).lstat(), _root(source).lstat())

    fallback()
    with _directory_access(root) as access:
        relative = source.relative_to(root).parts
        if access is None or access._capacity < len(relative):
            native_current = fallback
        else:
            project, _ = access.directory(())
            selected, _ = access.directory(relative)
            require_nodes(os.fstat(project), os.fstat(selected))

            def native_current():
                access.require_current()
                require_nodes(os.fstat(project), os.fstat(selected))
                access.require_current()

        process, active = os.getpid(), True

        def current():
            if not active or os.getpid() != process:
                raise ValueError("html.tree.recovery-authority-path-context-ended")
            native_current()

        try:
            current()
            yield current
            current()
        finally:
            active = False
