"""One passive review of initial runtime, metadata and source placement effects."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import encode_stat_stamp
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes

from .lifecycle_lock import project_lifecycle_lock_path
from .retained_layout import (
    RETAINED_LAYOUT_PATH,
    RetainedLayoutDeclaration,
    original_source_occupies_coordinate,
)
from .retained_layout_inventory import (
    RetainedOriginalNamespace,
    observe_original_retained_namespace,
)
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _names,
    _original_collisions,
    _planned_directories,
    _private_directory,
    _source_record,
    _validate_metadata_destinations,
    validate_initial_layout_metadata,
)
from .retained_layout_runtime_action import _source_boundaries
from .retained_layout_source_plan import _alias, _geometry, _observations
from .retained_project_inputs import _directory_access, _root


@dataclass(frozen=True, slots=True)
class InitialLayoutPlacementPlan:
    """Review data only; neither saved plans nor their hashes restore a live owner."""

    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _metadata_rows(metadata):
    return [
        {
            "path": row.path,
            "mode": row.mode,
            "size": len(row.content),
            "sha256": hashlib.sha256(row.content).hexdigest(),
        }
        for row in metadata
    ]


def _require_placement_source_custody(reviewed, current):
    before, after = reviewed["source_physical"], current["physical"]
    if before["ancestors"] != after["ancestors"]:
        raise ValueError("Reviewed source ancestry changed during publication")
    old = {row["path"]: tuple(row["physical"]) for row in before["nodes"]}
    new = {row["path"]: tuple(row["physical"]) for row in after["nodes"]}
    old["."], new["."] = tuple(before["root"]), tuple(after["root"])
    if old.keys() != new.keys():
        raise ValueError("Reviewed source membership changed during publication")
    for name, expected in old.items():
        actual = new[name]
        # Framework directories may change a shared parent's link count.
        # Complete membership remains the source planner/observer's job.
        if stat.S_ISDIR(expected[2]):
            actual, expected = actual[:6] + actual[7:], expected[:6] + expected[7:]
        if actual != expected:
            raise ValueError("Reviewed source custody changed during publication")


def plan_initial_layout_placement(project_root, original, *, metadata, recovery_root):
    """Review exact bytes and moves before creating any runtime or project files.

    The caller's metadata renderer retains authoring authority. An existing empty
    private recovery directory is required; interrupted transactions use their
    explicit existing phase recovery, never this new-placement entry point.
    """
    if os.name == "nt":
        raise ValueError("Initial retained placement requires POSIX")
    if type(original) is not RetainedOriginalNamespace:
        raise TypeError("Typed original namespace required")
    root, store = _root(Path(project_root)), _root(Path(recovery_root))
    if store.is_relative_to(root) or root.is_relative_to(store):
        raise ValueError("Placement recovery must be outside the project")
    store_node = _private_directory(store)
    if store_node[0] != original.namespace.root_stamp[0]:
        raise ValueError("Placement recovery requires the source filesystem")
    with _directory_access(store) as access:
        if _names(access.directory(())[0], 1):
            raise ValueError(
                "Placement recovery directory is not empty; recover explicitly"
            )
    if len(canonical_json_bytes(_source_record(original))) > _RECORD_BYTES // 2:
        raise ValueError("Initial placement source record exceeds its bound")
    if observe_original_retained_namespace(root, original.namespace.limits) != original:
        raise ValueError("Original placement source changed")
    metadata = validate_initial_layout_metadata(metadata)
    _original_collisions(original, metadata)
    paths = tuple(row.path for row in metadata)
    if any(_alias(name)[0] == ".git" for name in paths):
        raise ValueError("Layout metadata crosses Git administration")
    declarations = [row for row in metadata if row.path == RETAINED_LAYOUT_PATH]
    if len(declarations) != 1:
        raise ValueError("Initial placement requires one layout declaration")
    raw = declarations[0].content
    declaration = RetainedLayoutDeclaration.from_dict(json.loads(raw))
    if (
        canonical_json_bytes(declaration.to_dict()) + b"\n" != raw
        or declaration.previous_layout_identity is not None
        or declaration.wrapper_component + "/component.md" not in paths
    ):
        raise ValueError("Initial placement declaration or wrapper differs")
    primary = project_lifecycle_lock_path(root).relative_to(root).as_posix()
    runtime = (primary, primary + ".owner.json")
    _source_boundaries(original, runtime)
    _validate_metadata_destinations((*paths, *runtime))
    if set(paths).intersection(runtime) or any(
        original_source_occupies_coordinate(root, name) for name in runtime
    ):
        raise ValueError("Original source or metadata collides with canonical runtime")
    implementation = declaration.implementation_directory
    if implementation == ".":
        if set(declaration.framework_owned_paths) != set(paths):
            raise ValueError("Initial root partition differs from rendered metadata")
        for member in original.namespace.members:
            target = member.symlink_destination
            if target is not None and any(
                name == target or name.startswith(target + "/") for name in paths
            ):
                raise ValueError("Original alias crosses the root framework partition")
    else:
        target = _alias(implementation)
        if any(part == ".git" for part in target) or any(
            _alias(name)[: len(target)] == target for name in (*paths, *runtime)
        ):
            raise ValueError("Implementation overlaps framework or runtime authority")
        if any(
            m.path.endswith("/literate.project.json")
            for m in original.namespace.members
        ):
            raise ValueError("Source placement crosses an independent project")
    observed = _observations(
        root, original, implementation, store / "source-not-created"
    )
    if observed["unobserved_count"] or observed["destination"]["state"] not in {
        "absent",
        "retain-root",
    }:
        raise ValueError("Initial implementation destination is occupied or unobserved")
    # Metadata/runtime publication creates these parents before the source phase.
    # Their future inode numbers are not guessed or used as review authority.
    parents = {
        row["path"]
        for row in _planned_directories(
            original.namespace.directories, (*paths, *runtime)
        )
    }
    observed["destination"]["missing_directories"] = [
        name
        for name in observed["destination"]["missing_directories"]
        if name not in parents
    ]
    geometry = _geometry(original, declaration, paths, runtime, observed)
    document = {
        "schema": "literate-ai/initial-layout-placement-plan@1",
        "project_root": str(root),
        "source": _source_record(original),
        "source_physical": observed,
        "metadata": _metadata_rows(metadata),
        "layout_identity": declaration.identity,
        "geometry": geometry,
        "recovery_root": str(store),
        "recovery_node": encode_stat_stamp(store_node),
        "phases": ["runtime-publication", "metadata-publication", "source-placement"],
        "acknowledgement_required": True,
        "mutation_authorized": False,
        "qualified": False,
    }
    result = InitialLayoutPlacementPlan(
        canonical_identity(document).uri, canonical_json_bytes(document)
    )
    if len(result.canonical_bytes) > _RECORD_BYTES:
        raise ValueError("Initial placement review exceeds its record bound")
    if observe_original_retained_namespace(root, original.namespace.limits) != original:
        raise ValueError("Original source changed during placement review")
    closing = _observations(
        root, original, implementation, store / "source-not-created"
    )
    closing["destination"]["missing_directories"] = [
        name
        for name in closing["destination"]["missing_directories"]
        if name not in parents
    ]
    if closing != observed:
        raise ValueError("Source custody changed during placement review")
    with _directory_access(store) as access:
        if _private_directory(store) != store_node or _names(
            access.directory(())[0], 1
        ):
            raise ValueError("Recovery directory changed during placement review")
    return result
