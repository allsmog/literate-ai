"""Read-only initial source placement after exact metadata publication.

This plan binds observations and move geometry. It acquires no leases, creates
no reservation and never turns saved metadata or PID data into a live owner.
Source execution and dual-location recovery must separately own that boundary.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.contracts.paths import canonical_relative_posix_path

from .exclusive_file import file_observation_stamp
from .exclusive_source_entry import _MAXIMUM_PARENT_ENTRIES
from .retained_layout import (
    RETAINED_LAYOUT_PATH,
    RetainedLayoutDeclaration,
)
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _read_file,
    read_layout_recovery_intent,
)
from .retained_layout_recovery_plan import (
    _original,
    _parents,
    plan_initial_layout_recovery,
)
from .retained_project_inputs import _directory_access, _root

_MAXIMUM_MOVE_NAME_BYTES = _RECORD_BYTES // 4


@dataclass(frozen=True, slots=True)
class InitialSourcePlacementPlan:
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _alias(value):
    return tuple(
        unicodedata.normalize("NFC", part.casefold()) for part in value.split("/")
    )


def _declaration(intent):
    matches = [
        row
        for row in intent.to_dict()["metadata"]
        if row["path"] == RETAINED_LAYOUT_PATH
    ]
    if len(matches) != 1:
        raise ValueError("Source placement requires an archived layout declaration")
    entry = matches[0]
    with _directory_access(intent.path / "files") as access:
        raw, physical = _read_file(
            access.directory(())[0], entry["payload"], entry["size"]
        )
        if (
            physical != decode_stat_stamp(entry["physical"])
            or hashlib.sha256(raw).hexdigest() != entry["sha256"]
        ):
            raise ValueError("Source placement declaration archive changed")
        declaration = RetainedLayoutDeclaration.from_dict(json.loads(raw))
        if canonical_json_bytes(declaration.to_dict()) + b"\n" != raw:
            raise ValueError("Source placement declaration bytes are not canonical")
        # The intent reader independently hashes every archived payload.
        access.require_current()
        return declaration


def _intent_physical(intent):
    with _directory_access(intent.path) as access:
        raw, physical = _read_file(
            access.directory(())[0], "intent.json", _RECORD_BYTES
        )
        if raw != intent.canonical_bytes:
            raise ValueError("Source placement intent bytes changed")
        access.require_current()
        return physical


def _destination(access, implementation, root_node):
    if implementation == ".":
        return {"state": "retain-root", "ancestors": [], "missing_directories": []}
    parts = canonical_relative_posix_path(implementation, label="implementation").parts
    ancestors = []
    for depth, name in enumerate(parts):
        parent = access.directory(parts[:depth])[0]
        matches = []
        with os.scandir(parent) as entries:
            for count, entry in enumerate(entries):
                if count >= _MAXIMUM_PARENT_ENTRIES:
                    raise ValueError("Source placement parent exceeds its bound")
                if _alias(entry.name) == _alias(name):
                    matches.append(entry.name)
        path = "/".join(parts[: depth + 1])
        if not matches:
            return {
                "state": "absent",
                "ancestors": ancestors,
                "missing_directories": [
                    "/".join(parts[: index + 1]) for index in range(depth, len(parts))
                ],
            }
        if matches != [name]:
            return {
                "state": "portable-alias",
                "path": path,
                "ancestors": ancestors,
                "missing_directories": [],
            }
        node = file_observation_stamp(
            os.stat(name, dir_fd=parent, follow_symlinks=False)
        )
        ancestors.append({"path": path, "physical": encode_stat_stamp(node)})
        if node[0] != root_node[0]:
            state = "cross-device"
        elif depth == len(parts) - 1:
            state = "occupied"
        elif not stat.S_ISDIR(node[2]):
            state = "unsafe-parent"
        else:
            continue
        return {
            "state": state,
            "path": path,
            "ancestors": ancestors,
            "missing_directories": [],
        }
    raise AssertionError("A non-root destination must have a final component")


def _observations(root, original, implementation, reservation):
    with _directory_access(root) as access:
        descriptor = access.directory(())[0]
        root_node = file_observation_stamp(os.fstat(descriptor))
        nodes, errors, unobserved_count = [], [], 0
        for name in sorted(dict(original.namespace.stamps)):
            try:
                nodes.append(
                    {
                        "path": name,
                        "physical": encode_stat_stamp(
                            file_observation_stamp(access.metadata(root / name))
                        ),
                    }
                )
            except (OSError, ValueError) as error:
                unobserved_count += 1
                if len(errors) < 100:
                    errors.append({"path": name, "error": str(error)[:512]})
        destination = _destination(access, implementation, root_node)
        ancestry = [
            {"name": name, "physical": encode_stat_stamp(identity)}
            for name, _fd, identity in access._absolute
        ]
        access.require_current()
    try:
        reservation_node = file_observation_stamp(reservation.lstat())
    except FileNotFoundError:
        reservation_node = None
    return {
        "root": encode_stat_stamp(root_node),
        "ancestors": ancestry,
        "nodes": nodes,
        "unobserved": errors,
        "unobserved_count": unobserved_count,
        "destination": destination,
        "reservation": None
        if reservation_node is None
        else encode_stat_stamp(reservation_node),
    }


def _geometry(original, declaration, metadata, runtime, observations):
    implementation = declaration.implementation_directory
    if implementation == ".":
        return {
            "moves": [],
            "directory_clones": [],
            "new_ancestors": [],
            "shared_original_directories": [],
        }
    protected = _parents((*metadata, *runtime, implementation + "/.placement"))
    shared = set(original.namespace.directories) & protected
    nodes = {row["path"]: row["physical"] for row in observations["nodes"]}
    moves, name_bytes = [], 0

    def target_path(name):
        nonlocal name_bytes
        target = implementation if name == "." else implementation + "/" + name
        canonical_relative_posix_path(target, label="placed original source")
        size = len(target.encode("utf-8"))
        if size > 4096:
            raise ValueError("Placed original source path exceeds its byte bound")
        name_bytes += size + len(name.encode("utf-8"))
        if name_bytes > _MAXIMUM_MOVE_NAME_BYTES:
            raise ValueError("Source placement names exceed their byte bound")
        return target

    for name, physical in original.namespace.stamps:
        if name in shared or (
            name.rpartition("/")[0] and name.rpartition("/")[0] not in shared
        ):
            continue
        target = target_path(name)
        moves.append(
            {
                "source": name,
                "target": target,
                "kind": "directory"
                if stat.S_ISDIR(physical[2])
                else "symlink"
                if stat.S_ISLNK(physical[2])
                else "file",
            }
        )
    clones = []
    for name in (".", *sorted(shared)):
        physical = observations["root"] if name == "." else nodes.get(name)
        if physical is None:
            continue
        target = target_path(name)
        clones.append(
            {
                "source": name,
                "target": target,
                "mode": stat.S_IMODE(physical[2]),
                "uid": physical[7],
                "gid": physical[8],
            }
        )
    return {
        "moves": sorted(moves, key=lambda row: row["source"]),
        "directory_clones": clones,
        "new_ancestors": [
            {"path": name, "mode": 0o755}
            for name in observations["destination"]["missing_directories"]
            if name != implementation
        ],
        "shared_original_directories": sorted(shared),
    }


def plan_initial_source_placement(
    project_root: Path,
    intent_path: Path,
    *,
    expected_intent_identity: str,
    expected_layout_identity: str,
) -> InitialSourcePlacementPlan:
    """Bind a completed metadata observation to finite original-source moves."""

    if os.name == "nt":
        raise ValueError("Source placement planning requires POSIX")
    ContentIdentity.parse_uri(expected_layout_identity)
    root = _root(Path(project_root))
    intent = read_layout_recovery_intent(
        intent_path, project_root=root, expected_identity=expected_intent_identity
    )
    intent_physical = _intent_physical(intent)
    declaration = _declaration(intent)
    if (
        declaration.identity != expected_layout_identity
        or declaration.previous_layout_identity is not None
    ):
        raise ValueError("Initial source placement layout identity or lineage differs")
    initial = intent.to_dict()
    original = _original(initial["source"])
    metadata = tuple(row["path"] for row in initial["metadata"])
    recovery = plan_initial_layout_recovery(
        root,
        intent_path,
        expected_intent_identity=expected_intent_identity,
        direction="finish",
    )
    current = recovery.to_dict()
    runtime = tuple(row["path"] for row in current["runtime"])
    reservation = intent.path.parent / (
        "source-place-" + ContentIdentity.parse_uri(intent.identity).digest
    )
    observed = _observations(
        root, original, declaration.implementation_directory, reservation
    )
    geometry = _geometry(original, declaration, metadata, runtime, observed)
    blocked = list(current["blocked_reasons"])
    if (
        current["action"].get("state") == "absent"
        or not current["steps"]
        or any(step["state"] != "published" for step in current["steps"])
    ):
        blocked.append("metadata-publication-incomplete")
    if current["runtime"][0]["state"] != "matching" or any(
        row["state"] not in {"matching", "absent"} for row in current["runtime"]
    ):
        blocked.append("runtime-state-unresolved")
    if observed["unobserved_count"]:
        blocked.append("source-nodes-unobserved")
    if observed["reservation"] is not None:
        blocked.append("source-placement-reservation-exists")
    if observed["destination"]["state"] not in {"absent", "retain-root"}:
        blocked.append("implementation-destination-" + observed["destination"]["state"])
    if declaration.wrapper_component + "/component.md" not in metadata:
        blocked.append("selected-wrapper-authority-missing")
    implementation = declaration.implementation_directory
    if implementation == ".":
        if set(declaration.framework_owned_paths) != set(metadata):
            blocked.append("root-framework-partition-mismatch")
    else:
        target = _alias(implementation)
        if any(part == ".git" for part in target):
            blocked.append("implementation-crosses-git-administration")
        if any(_alias(name)[: len(target)] == target for name in (*metadata, *runtime)):
            blocked.append("implementation-overlaps-framework-or-runtime")
        if any(
            member.path.endswith("/literate.project.json")
            for member in original.namespace.members
        ):
            blocked.append("source-movement-crosses-independent-project")
    groups = defaultdict(list)
    for row in observed["nodes"]:
        node = row["physical"]
        if not stat.S_ISDIR(node[2]):
            groups[decode_stat_stamp(node[:2])].append(row)
    hardlinks = []
    for node, rows in sorted(groups.items()):
        links = rows[0]["physical"][6]
        if any(row["physical"][6] != links for row in rows) or len(rows) != links:
            blocked.append("source-hardlink-group-incomplete")
        if links > 1:
            hardlinks.append(
                {
                    "node": encode_stat_stamp(node),
                    "members": [row["path"] for row in rows],
                    "link_count": links,
                }
            )
    if (
        read_layout_recovery_intent(
            intent_path, project_root=root, expected_identity=expected_intent_identity
        )
        != intent
        or _declaration(intent) != declaration
        or _intent_physical(intent) != intent_physical
        or plan_initial_layout_recovery(
            root,
            intent_path,
            expected_intent_identity=expected_intent_identity,
            direction="finish",
        )
        != recovery
        or _observations(root, original, implementation, reservation) != observed
    ):
        raise ValueError("Source placement changed during observation")
    result = {
        "schema": "literate-ai/initial-source-placement-plan@1",
        "project_root": str(root),
        "intent_path": str(intent.path),
        "intent_identity": intent.identity,
        "intent_physical": encode_stat_stamp(intent_physical),
        "reviewed_initial_plan_identity": initial["reviewed_plan_identity"],
        "layout_identity": declaration.identity,
        "metadata_observation_identity": recovery.identity,
        "metadata_action": current["action"],
        "source_observation_identity": current["source"]["observation_identity"],
        "original_observation_identity": original.namespace.identity,
        "original_content_identity": original.namespace.content_identity,
        "runtime": current["runtime"],
        "physical": observed,
        "geometry": geometry,
        "source_hardlink_groups": hardlinks,
        "reservation_path": str(reservation),
        "blocked_reasons": sorted(set(blocked)),
        "live_custody_checked": False,
        "mutation_authorized": False,
        "apply_implemented": False,
    }
    raw = canonical_json_bytes(result)
    if len(raw) > _RECORD_BYTES:
        raise ValueError("Source placement observation exceeds its record bound")
    return InitialSourcePlacementPlan(canonical_identity(result).uri, raw)
