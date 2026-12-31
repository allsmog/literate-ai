"""Read-only initial-layout recovery observations, never a mutation capability.

Bind complete current source and both possible locations of every recorded
publication. A future acknowledged apply must independently acquire real
custody and revalidate this exact observation before any effect.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.contracts.retained_project import (
    RetainedProjectLimits,
    RetainedProjectManifest,
)

from .retained_layout_directory_groups import observe_directory_group
from .retained_layout_inventory import (
    _ORIGINAL_NAMESPACE_SCOPE,
    RetainedLayoutNamespace,
    RetainedOriginalNamespace,
    _observe_namespace,
)
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _names,
    _private_directory,
    _read_file,
    _validate_runtime_observations,
    read_layout_recovery_intent,
)
from .retained_project_inputs import _directory_access, _root


@dataclass(frozen=True, slots=True)
class InitialLayoutRecoveryPlan:
    """Saved observation data; cannot deserialize a live recovery owner."""

    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _physical(value, *, directory=False):
    value = decode_stat_stamp(value)
    if len(value) != 9 or any(type(x) is not int or x < 0 for x in value):
        raise ValueError("Recovery action has an invalid physical observation")
    if not (
        stat.S_ISDIR(value[2])
        if directory
        else stat.S_ISREG(value[2]) and value[6] == 1
    ):
        raise ValueError("Recovery action has an invalid node type")
    return tuple(value)


def _original(source):
    fields = {
        "observation_identity",
        "content_identity",
        "layout_identity",
        "limits",
        "root_stamp",
        "manifest",
        "modes",
        "stamps",
        "empty_roots",
        "empty_directories",
        "original_directory_geometry",
    }
    if not isinstance(source, dict) or set(source) != fields:
        raise ValueError("Recovery original-source frame is invalid")
    limits = RetainedProjectLimits.from_dict(source["limits"])
    if (
        limits.max_entries > 100000
        or max(limits.max_file_bytes, limits.max_total_bytes) > 2 * 1024**3
    ):
        raise ValueError("Recovery original-source policy exceeds supported bounds")
    namespace = RetainedLayoutNamespace(
        None
        if source["manifest"] is None
        else RetainedProjectManifest.from_dict(source["manifest"]),
        tuple((name, mode) for name, mode in source["modes"]),
        tuple((name, decode_stat_stamp(value)) for name, value in source["stamps"]),
        decode_stat_stamp(source["root_stamp"]),
        source["layout_identity"],
        limits,
        tuple(source["empty_roots"]),
        tuple(source["empty_directories"]),
    )
    original = RetainedOriginalNamespace(namespace)
    if (
        namespace.layout_identity != _ORIGINAL_NAMESPACE_SCOPE
        or namespace.identity != source["observation_identity"]
        or namespace.content_identity != source["content_identity"]
        or original.directory_geometry
        != tuple((name, mode) for name, mode in source["original_directory_geometry"])
        or any(member.role != "retained" for member in namespace.members)
    ):
        raise ValueError("Recovery original-source identity differs")
    return original


def _read_action(path, root, intent, before):
    node = _private_directory(path)
    with _directory_access(path) as access:
        descriptor = access.directory(())[0]
        raw, physical = _read_file(descriptor, "action.json", _RECORD_BYTES)
        record = json.loads(raw)
        fields = {
            "schema",
            "intent_identity",
            "reviewed_plan_identity",
            "project_root",
            "original_observation_identity",
            "action_node",
            "files_node",
            "metadata",
            "groups",
            "runtime",
        }
        if (
            not isinstance(record, dict)
            or set(record) != fields
            or record["schema"] != "literate-ai/initial-layout-metadata-action@3"
            or canonical_json_bytes(record) != raw
            or record["intent_identity"] != intent.identity
            or record["reviewed_plan_identity"]
            != intent.to_dict()["reviewed_plan_identity"]
            or record["project_root"] != str(root)
            or record["original_observation_identity"] != before.namespace.identity
            or decode_stat_stamp(record["action_node"]) != node
            or _names(descriptor, 2) != {"action.json", "files"}
        ):
            raise ValueError("Recovery action identity or custody differs")
        files_node = os.stat("files", dir_fd=descriptor, follow_symlinks=False)
        if (
            files_node.st_dev,
            files_node.st_ino,
            files_node.st_mode,
        ) != decode_stat_stamp(record["files_node"]):
            raise ValueError("Recovery action staging directory changed")
        _validate_runtime_observations(root, record["runtime"])
        _validate_steps(record, intent.to_dict(), before)
        closing, closing_stamp = _read_file(descriptor, "action.json", _RECORD_BYTES)
        if closing != raw or closing_stamp != physical:
            raise ValueError("Recovery action changed during reading")
        access.directory(())
    return record, {
        "identity": canonical_identity(record).uri,
        "physical": tuple(encode_stat_stamp(physical)),
        "live_custody_checked": False,
    }


def _validate_steps(record, intent, before):
    originals = {name: value for name, value in before.namespace.stamps}
    new_dirs = {row["path"]: row["mode"] for row in intent["directories"]}
    roots = sorted(name for name in new_dirs if name.rpartition("/")[0] not in new_dirs)
    if not isinstance(record["groups"], list) or len(record["groups"]) != len(roots):
        raise ValueError("Recovery action group membership differs")
    group_by_path = {}
    for index, (name, group) in enumerate(zip(roots, record["groups"], strict=True)):
        parent = name.rpartition("/")[0]
        expected_parent = (
            before.namespace.root_stamp[:3] if not parent else originals[parent][:3]
        )
        descendants = sorted(
            (n for n in new_dirs if n.startswith(name + "/")),
            key=lambda n: (n.count("/"), n),
        )
        relative = [".", *(n[len(name) + 1 :] for n in descendants)]
        if (
            not isinstance(group, dict)
            or set(group) != {"path", "payload", "parent_node", "directories"}
            or group["path"] != name
            or group["payload"] != f"d{index:06d}"
            or decode_stat_stamp(group["parent_node"]) != tuple(expected_parent)
            or not isinstance(group["directories"], list)
            or len(group["directories"]) != len(relative)
        ):
            raise ValueError("Recovery action group coordinates differ")
        for expected, row in zip(relative, group["directories"], strict=True):
            if (
                not isinstance(row, dict)
                or set(row) != {"path", "mode", "physical"}
                or row["path"] != expected
            ):
                raise ValueError("Recovery action directory membership differs")
            physical = _physical(row["physical"], directory=True)
            if (
                row["mode"] != 0o755
                or stat.S_IMODE(physical[2]) != row["mode"]
                or physical[0] != decode_stat_stamp(record["files_node"])[0]
            ):
                raise ValueError("Recovery action directory mode or filesystem differs")
        group_by_path[name] = group
    if not isinstance(record["metadata"], list) or len(record["metadata"]) != len(
        intent["metadata"]
    ):
        raise ValueError("Recovery action metadata count differs")
    for entry, archived in zip(record["metadata"], intent["metadata"], strict=True):
        name = archived["path"]
        group = next(
            (
                group
                for path, group in group_by_path.items()
                if name.startswith(path + "/")
            ),
            None,
        )
        required = {
            "path",
            "payload",
            "size",
            "sha256",
            "mode",
            "physical",
            "group",
            "relative",
        } | ({"parent_node"} if group is None else set())
        if (
            not isinstance(entry, dict)
            or set(entry) != required
            or any(
                entry[key] != archived[key]
                for key in ("path", "payload", "size", "sha256", "mode")
            )
        ):
            raise ValueError("Recovery action metadata differs from immutable intent")
        physical = _physical(entry["physical"])
        if (
            physical[0] != decode_stat_stamp(record["files_node"])[0]
            or physical[:2] == decode_stat_stamp(archived["physical"][:2])
            or physical[3] != entry["size"]
            or stat.S_IMODE(physical[2]) != entry["mode"]
        ):
            raise ValueError("Recovery action clone identity differs")
        expected_group = None if group is None else group["payload"]
        expected_relative = (
            entry["payload"] if group is None else name[len(group["path"]) + 1 :]
        )
        if entry["group"] != expected_group or entry["relative"] != expected_relative:
            raise ValueError("Recovery action metadata grouping differs")
        if group is None:
            parent = name.rpartition("/")[0]
            expected = (
                before.namespace.root_stamp[:3] if not parent else originals[parent][:3]
            )
            if decode_stat_stamp(entry["parent_node"]) != tuple(expected):
                raise ValueError("Recovery action parent identity differs")


def _side(path, expected_parent, entry, group, metadata, *, moved):
    result = {}
    try:
        with _directory_access(path.parent) as access:
            parent = access.directory(())[0]
            parent_stamp = _file_stamp(os.fstat(parent))
            result["parent"] = encode_stat_stamp(parent_stamp)
            if expected_parent is not None and parent_stamp[:3] != decode_stat_stamp(
                expected_parent
            ):
                return {
                    "state": "parent-changed",
                    "parent": encode_stat_stamp(parent_stamp),
                }
            try:
                observed = _file_stamp(
                    os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                )
            except FileNotFoundError:
                return {"state": "absent", "parent": encode_stat_stamp(parent_stamp)}
            result = {
                "state": "different",
                "parent": encode_stat_stamp(parent_stamp),
                "physical": encode_stat_stamp(observed),
            }
            if group is not None:
                files, directories = observe_directory_group(
                    path, group, metadata, moved=moved
                )
                if directories[group["path"]] != observed:
                    raise ValueError("Group root changed during recovery inspection")
                result.update(
                    state="matching",
                    files={
                        name: encode_stat_stamp(node) for name, node in files.items()
                    },
                    directories={
                        name: encode_stat_stamp(node)
                        for name, node in directories.items()
                    },
                )
            else:
                raw, actual = _read_file(parent, path.name, entry["size"])
                result["sha256"] = hashlib.sha256(raw).hexdigest()
                expected = decode_stat_stamp(entry["physical"])
                if (
                    actual == observed
                    and actual == expected
                    and result["sha256"] == entry["sha256"]
                ):
                    result["state"] = "matching"
            access.directory(())
            return result
    except (OSError, ValueError) as error:
        return {**result, "state": "unavailable", "reason": str(error)}


def _steps(root, action_path, record, direction):
    steps = []
    items = [
        (entry["path"], entry, None)
        for entry in record["metadata"]
        if entry["group"] is None
    ]
    items.extend((group["path"], group, group) for group in record["groups"])
    for name, entry, group in sorted(items):
        stage = _side(
            action_path / "files" / entry["payload"],
            record["files_node"],
            entry,
            group,
            record["metadata"],
            moved=False,
        )
        target = _side(
            root / name,
            entry["parent_node"],
            entry,
            group,
            record["metadata"],
            moved=True,
        )
        state = (
            "staged"
            if stage["state"] == "matching" and target["state"] == "absent"
            else "published"
            if stage["state"] == "absent" and target["state"] == "matching"
            else "missing"
            if stage["state"] == target["state"] == "absent"
            else "conflict"
        )
        operation = {
            ("rollback", "staged"): "retain-stage",
            ("rollback", "published"): "return-to-stage",
            ("finish", "staged"): "publish-exclusive",
            ("finish", "published"): "retain-published",
        }.get((direction, state), "retain-unresolved")
        steps.append(
            {
                "path": name,
                "kind": "directory-group" if group else "file",
                "state": state,
                "proposed_operation": operation,
                "stage": stage,
                "target": target,
            }
        )
    return steps


def _runtime(root, observations):
    result = []
    for item in observations:
        entry = {
            "size": item["physical"][3],
            "physical": item["physical"],
            "sha256": item["sha256"],
        }
        side = _side(root / item["path"], None, entry, None, (), moved=False)
        result.append(
            {
                "path": item["path"],
                **side,
                "live_custody_checked": False,
            }
        )
    return result


def _parents(names):
    result = set()
    for name in names:
        parent = name.rpartition("/")[0]
        while parent:
            result.add(parent)
            parent = parent.rpartition("/")[0]
    return result


def _current_source(root, before, intent, steps, runtime, *, affected_parents=()):
    known = {item["path"] for item in runtime if item["state"] == "matching"}
    for step in steps:
        if step["target"]["state"] == "matching":
            known.update(step["target"].get("files", {step["path"]: ()}))
    policy = before.namespace.limits
    limits = RetainedProjectLimits(
        policy.max_entries + len(intent["metadata"]) + len(intent["directories"]) + 4,
        max(
            policy.max_file_bytes,
            *(row["size"] or 1 for row in intent["metadata"]),
            16385,
        ),
        policy.max_total_bytes + sum(row["size"] for row in intent["metadata"]) + 32770,
    )
    try:
        current = _observe_namespace(
            root,
            frozenset(known),
            before.namespace.layout_identity,
            limits,
            preserve_project_git_administration=True,
        )
    except (OSError, ValueError) as error:
        return {
            "observation_identity": None,
            "original_unchanged": None,
            "original_bounds_satisfied": None,
            "error": str(error),
        }
    originals = {member.path: member for member in before.namespace.members}
    retained = {
        member.path: member for member in current.members if member.role == "retained"
    }
    allowed_parents = _parents(known)
    changed_parents = allowed_parents | set(affected_parents)
    previous, actual = dict(before.namespace.stamps), dict(current.stamps)
    unchanged = (
        retained == originals
        and current.root_stamp[:3] == before.namespace.root_stamp[:3]
        and set(current.directories)
        == set(before.namespace.directories) | allowed_parents
    )
    for name in originals:
        unchanged = unchanged and actual.get(name) == previous[name]
    for name in before.namespace.directories:
        current_stamp = actual.get(name, ())
        unchanged = unchanged and (
            current_stamp[:3] == previous[name][:3]
            if name in changed_parents
            else current_stamp == previous[name]
        )
    file_parents = _parents(member.path for member in current.members)
    candidate_dirs = set(current.directories) & (
        set(before.namespace.directories)
        | _parents(retained)
        | (set(current.directories) - file_parents)
    )
    bounds = (
        len(retained) + len(candidate_dirs) <= policy.max_entries
        and sum(member.size for member in retained.values()) <= policy.max_total_bytes
        and all(member.size <= policy.max_file_bytes for member in retained.values())
    )
    return {
        "observation_identity": current.identity,
        "original_unchanged": unchanged and bounds,
        "original_bounds_satisfied": bounds,
        "unexpected_original_paths": sorted(set(retained) - set(originals))[:100],
        "missing_original_paths": sorted(set(originals) - set(retained))[:100],
        "changed_original_paths": sorted(
            name
            for name in set(originals) & set(retained)
            if originals[name] != retained[name] or actual.get(name) != previous[name]
        )[:100],
        "unexpected_directories": sorted(
            set(current.directories)
            - set(before.namespace.directories)
            - allowed_parents
        )[:100],
        "missing_directories": sorted(
            set(before.namespace.directories) - set(current.directories)
        )[:100],
    }


def plan_initial_layout_recovery(
    project_root: Path,
    intent_path: Path,
    *,
    expected_intent_identity: str,
    direction: str = "rollback",
) -> InitialLayoutRecoveryPlan:
    """Inspect once, bracket all observations, and return no mutation authority."""
    if os.name == "nt":
        raise ValueError("Initial recovery planning requires POSIX")
    if direction not in {"rollback", "finish"}:
        raise ValueError("Recovery direction must be rollback or finish")
    root = _root(Path(project_root))
    intent = read_layout_recovery_intent(
        intent_path, project_root=root, expected_identity=expected_intent_identity
    )
    document = intent.to_dict()
    if "runtime" not in document:
        raise ValueError("Runtime-bound intent required for recovery planning")
    before = _original(document["source"])
    action_path = intent.path.parent / (
        "action-" + ContentIdentity.parse_uri(intent.identity).digest
    )
    if not os.path.lexists(action_path):
        runtime = _runtime(root, document["runtime"])
        source = _current_source(root, before, document, [], runtime)
        if (
            os.path.lexists(action_path)
            or _runtime(root, document["runtime"]) != runtime
            or _current_source(root, before, document, [], runtime) != source
            or read_layout_recovery_intent(
                intent_path,
                project_root=root,
                expected_identity=expected_intent_identity,
            )
            != intent
        ):
            raise ValueError("Recovery state changed during observation")
        return _plan(
            root, intent, direction, {"state": "absent"}, source, runtime, [], {}
        )
    record, action_observation = _read_action(action_path, root, intent, before)
    steps = _steps(root, action_path, record, direction)
    runtime = _runtime(root, record["runtime"])
    with _directory_access(action_path / "files") as access:
        descriptor = access.directory(())[0]
        names = _names(descriptor, 16384)
        expected_names = {
            entry["payload"] for entry in record["metadata"] if entry["group"] is None
        } | {group["payload"] for group in record["groups"]}
        foreign = {
            name: _file_stamp(os.stat(name, dir_fd=descriptor, follow_symlinks=False))
            for name in sorted(names - expected_names)
        }
        source = _current_source(root, before, document, steps, runtime)
        closing_record, closing_action = _read_action(action_path, root, intent, before)
        if (
            closing_record != record
            or closing_action != action_observation
            or _steps(root, action_path, record, direction) != steps
            or _runtime(root, record["runtime"]) != runtime
            or _current_source(root, before, document, steps, runtime) != source
            or _names(descriptor, 16384) != names
            or any(
                _file_stamp(os.stat(name, dir_fd=descriptor, follow_symlinks=False))
                != node
                for name, node in foreign.items()
            )
            or read_layout_recovery_intent(
                intent_path,
                project_root=root,
                expected_identity=expected_intent_identity,
            )
            != intent
        ):
            raise ValueError("Recovery state changed during observation")
        access.directory(())
    return _plan(
        root, intent, direction, action_observation, source, runtime, steps, foreign
    )


def _plan(root, intent, direction, action, source, runtime, steps, foreign):
    blocked = []
    if source["original_unchanged"] is not True:
        blocked.append("original-source-changed-or-unobserved")
    if any(step["state"] not in {"staged", "published"} for step in steps):
        blocked.append("publication-state-unresolved")
    if foreign:
        blocked.append("foreign-staging-members")
    result = {
        "schema": "literate-ai/initial-layout-recovery-plan@1",
        "project_root": str(root),
        "intent_identity": intent.identity,
        "direction": direction,
        "action": action,
        "source": source,
        "runtime": runtime,
        "steps": steps,
        "uninspected_foreign_staging": {
            name: encode_stat_stamp(node) for name, node in foreign.items()
        },
        "unpublished_sibling_stages_inspected": False,
        "blocked_reasons": blocked,
        "live_custody_checked": False,
        "mutation_authorized": False,
        "apply_implemented": False,
    }
    raw = canonical_json_bytes(result)
    if len(raw) > _RECORD_BYTES:
        raise ValueError("Recovery observation exceeds its record bound")
    return InitialLayoutRecoveryPlan(canonical_identity(result).uri, raw)
