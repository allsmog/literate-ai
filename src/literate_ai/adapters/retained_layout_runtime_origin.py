"""Exact runtime provenance observations, separate from portable layout intent.

A live, initially created canonical owner establishes this provenance. Validated
durable publication observations can reconstruct only its passive data. It grants
no mutation or source admission. Read-only consumers revalidate the same physical
files after normal diagnostic cleanup.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import canonical_identity

from .retained_project_inputs import _directory_access, _root

_KEY = object()


def _directory_node(node):
    return node.st_dev, node.st_ino, node.st_mode, node.st_uid, node.st_gid


@dataclass(frozen=True, slots=True, init=False)
class InitialRuntimeOrigin:
    """Immutable provenance data; never a live lock, cleanup or admission grant."""

    root: Path
    root_node: tuple[int, ...]
    original_observation_identity: str
    runtime: tuple

    def __init__(self, key, root, root_node, original_identity, runtime):
        if key is not _KEY:
            raise TypeError("Initial runtime provenance must be observed live")
        for name, value in {
            "root": root,
            "root_node": root_node,
            "original_observation_identity": original_identity,
            "runtime": tuple(runtime),
        }.items():
            object.__setattr__(self, name, value)

    def __reduce__(self):
        raise TypeError("Runtime provenance needs supported validated read-back")

    def to_dict(self):
        return {
            "schema": "literate-ai/initial-runtime-origin-observation@1",
            "project_root": str(self.root),
            "root_node": encode_stat_stamp(self.root_node),
            "original_observation_identity": self.original_observation_identity,
            "runtime": [item.to_dict() for item in self.runtime],
            "mutation_authorized": False,
        }

    @property
    def identity(self):
        return canonical_identity(self.to_dict()).uri

    def _current_paths(self, project_root, *, primary_only=False):
        from .retained_layout_recovery import _read_file

        root = _root(Path(project_root))
        if root != self.root:
            raise ValueError("Runtime provenance names another project root")
        observed = set()
        with _directory_access(root) as access:
            if _directory_node(os.fstat(access.directory(())[0])) != self.root_node:
                raise ValueError("Runtime provenance root changed")
            selected = self.runtime[:1] if primary_only else self.runtime
            for item in selected:
                parts = item.relative_path.split("/")
                parent = access.directory(tuple(parts[:-1]))[0]
                try:
                    raw, physical = _read_file(parent, parts[-1], item.physical[3])
                except FileNotFoundError:
                    if item is self.runtime[1]:
                        continue
                    raise ValueError("Runtime provenance primary is missing") from None
                if (
                    physical != item.physical
                    or hashlib.sha256(raw).hexdigest() != item.sha256
                ):
                    raise ValueError("Runtime provenance node or bytes changed")
                observed.add(item.relative_path)
            access.directory(())
        return frozenset(observed)

    def current_paths(self, project_root):
        """Reobserve the permanent primary and any still-identical diagnostic."""
        return self._current_paths(project_root)


def observe_initial_runtime_origin(project_root, original, custody):
    """Require live creation/recovery provenance and complete unchanged source."""
    from .retained_layout_inventory import (
        observe_original_namespace_under_lifecycle_lock,
    )

    root = _root(Path(project_root))
    before = observe_original_namespace_under_lifecycle_lock(root, original, custody)
    runtime = custody.recovery_observations(root)
    with _directory_access(root) as access:
        node = _directory_node(os.fstat(access.directory(())[0]))
    origin = InitialRuntimeOrigin(
        _KEY, root, node, original.namespace.identity, runtime
    )
    origin.current_paths(root)
    if (
        custody.recovery_observations(root) != runtime
        or observe_original_namespace_under_lifecycle_lock(root, original, custody)
        != before
    ):
        raise ValueError("Initial runtime provenance changed during observation")
    return origin


def refresh_runtime_origin(origin: InitialRuntimeOrigin, custody):
    """Compose proven primary identity with this live owner's new diagnostic."""
    from .lifecycle_lock import _LifecycleRuntimeCustody

    if (
        type(origin) is not InitialRuntimeOrigin
        or type(custody) is not _LifecycleRuntimeCustody
    ):
        raise TypeError("Typed runtime provenance and live lifecycle custody required")
    origin._current_paths(origin.root, primary_only=True)
    runtime = custody.recovery_observations(origin.root)
    if runtime[0] != origin.runtime[0]:
        raise ValueError("Current lifecycle primary differs from runtime provenance")
    current = InitialRuntimeOrigin(
        _KEY,
        origin.root,
        origin.root_node,
        origin.original_observation_identity,
        runtime,
    )
    current.current_paths(origin.root)
    if custody.recovery_observations(origin.root) != runtime:
        raise ValueError("Current runtime provenance changed during observation")
    origin._current_paths(origin.root, primary_only=True)
    return current


def _decode_runtime_origin(root, document):
    """Decode only passive data; the evidence reader must validate its producer."""
    from .lifecycle_lock import _RuntimeRecoveryObservation
    from .retained_layout_recovery import _validate_runtime_observations

    if (
        not isinstance(document, dict)
        or set(document)
        != {
            "schema",
            "project_root",
            "root_node",
            "original_observation_identity",
            "runtime",
            "mutation_authorized",
        }
        or document["schema"] != "literate-ai/initial-runtime-origin-observation@1"
        or document["project_root"] != str(root)
        or document["mutation_authorized"] is not False
    ):
        raise ValueError("Runtime origin observation fields differ")
    node = decode_stat_stamp(document["root_node"])
    if len(node) != 5 or any(type(item) is not int or item < 0 for item in node):
        raise ValueError("Runtime origin root observation is invalid")
    _validate_runtime_observations(root, document["runtime"])
    original_identity = document["original_observation_identity"]
    from literate_ai.contracts.identity import ContentIdentity

    ContentIdentity.parse_uri(original_identity)
    runtime = tuple(
        _RuntimeRecoveryObservation(
            item["path"], decode_stat_stamp(item["physical"]), item["sha256"]
        )
        for item in document["runtime"]
    )
    return InitialRuntimeOrigin(_KEY, root, node, original_identity, runtime)


def _from_validated_publication_observation(root, document):
    """Build passive data and require its current canonical runtime nodes."""
    origin = _decode_runtime_origin(root, document)
    origin.current_paths(root)
    return origin
