"""Pre-recorded initial runtime publication under real private-file leases.

This private transaction preserves every stage and project effect until its
explicit live handoff succeeds. Historical inspection grants no live owner,
cleanup permission, source admission or public adoption.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import platform
import secrets
import socket
import stat
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai._portable_lock import acquire_file_lock, release_file_lock
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .exclusive_directory import (
    directory_node,
    publish_directory_between_owned_parents_exclusive,
    publish_directory_exclusive,
)
from .exclusive_file import publish_file_between_owned_parents_exclusive
from .lifecycle_lock import (
    _OWNER_PROTOCOL,
    LifecycleLockHolder,
    project_lifecycle_lock_path,
)
from .retained_layout import original_source_occupies_coordinate
from .retained_layout_action import _freeze
from .retained_layout_directory_groups import (
    prepare_group_directories,
    seal_group_directories,
)
from .retained_layout_inventory import (
    RetainedOriginalNamespace,
    observe_original_retained_namespace,
)
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _names,
    _open_directory,
    _planned_directories,
    _private_directory,
    _read_file,
    _source_record,
    _write_file,
)
from .retained_layout_recovery_plan import (
    _current_source,
    _original,
    _parents,
    _physical,
    _steps,
)
from .retained_project_inputs import _directory_access, _root

_KEY = object()
_SCHEMA = "literate-ai/initial-runtime-publication@1"


def _coordinates(root):
    primary = project_lifecycle_lock_path(root).relative_to(root).as_posix()
    return primary, primary + ".owner.json"


def _bucket(root, store):
    return store / ("runtime-" + canonical_identity({"project_root": str(root)}).digest)


def _unchanged(root, original):
    if observe_original_retained_namespace(root, original.namespace.limits) != original:
        raise ValueError("Original source changed before runtime publication")


def _source_boundaries(original, paths):
    names = {member.path for member in original.namespace.members} | set(
        original.namespace.directories
    )
    if any(parent + "/literate.project.json" in names for parent in _parents(paths)):
        raise ValueError("Initial runtime publication crosses an independent project")
    for member in original.namespace.members:
        target = member.symlink_destination
        if target is not None and any(
            name == target or name.startswith(target + "/") for name in paths
        ):
            raise ValueError("Initial runtime publication crosses an original alias")


def _validate_record(record, root, path, header_physical):
    if not isinstance(record, dict) or set(record) != {
        "schema",
        "project_root",
        "store_node",
        "action_node",
        "files_node",
        "record_node",
        "reviewed_plan_identity",
        "source",
        "directories",
        "diagnostic_content",
        "metadata",
        "groups",
        "mutation_authorized",
    }:
        raise ValueError("Runtime publication record fields differ")
    if (
        record["schema"] != _SCHEMA
        or record["project_root"] != str(root)
        or record["mutation_authorized"] is not False
    ):
        raise ValueError("Runtime publication record identity differs")
    ContentIdentity.parse_uri(record["reviewed_plan_identity"])
    if (
        decode_stat_stamp(record["store_node"]) != _private_directory(path.parent)
        or decode_stat_stamp(record["action_node"]) != _private_directory(path)
        or decode_stat_stamp(record["record_node"]) != header_physical[:3]
    ):
        raise ValueError("Runtime publication record physical bindings differ")
    before = _original(record["source"])
    paths = _coordinates(root)
    _source_boundaries(before, paths)
    originals = {member.path for member in before.namespace.members}
    if set(paths).intersection(before.namespace.directories) or any(
        "/".join(name.split("/")[:depth]) in originals
        for name in paths
        for depth in range(1, len(name.split("/")) + 1)
    ):
        raise ValueError("Runtime record source collides with reserved coordinates")
    if record["directories"] != _planned_directories(
        before.namespace.directories, paths
    ):
        raise ValueError("Runtime publication directory plan differs")
    content = record["diagnostic_content"]
    if (
        not isinstance(content, str)
        or not content.endswith(" ")
        or not 1 < len(content.encode()) <= 16385
    ):
        raise ValueError("Runtime diagnostic content is invalid")
    diagnostic = json.loads(content[:-1])
    if (
        not isinstance(diagnostic, dict)
        or set(diagnostic) != {"operation", "pid", "hostname", "started_at", "protocol"}
        or diagnostic["protocol"] != _OWNER_PROTOCOL
        or type(diagnostic["pid"]) is not int
        or diagnostic["pid"] <= 0
    ):
        raise ValueError("Runtime diagnostic protocol differs")
    entries, groups = record["metadata"], record["groups"]
    if (
        not isinstance(entries, list)
        or len(entries) != 2
        or not isinstance(groups, list)
    ):
        raise ValueError("Runtime publication payload membership differs")
    directories = {row["path"] for row in record["directories"]}
    roots = sorted(
        name for name in directories if name.rpartition("/")[0] not in directories
    )
    if len(groups) != len(roots) or len(groups) > 1:
        raise ValueError("Runtime publication group membership differs")
    previous = dict(before.namespace.stamps)
    for group, name in zip(groups, roots, strict=True):
        parent = name.rpartition("/")[0]
        expected_parent = (
            previous[parent][:3] if parent else before.namespace.root_stamp[:3]
        )
        relative = [
            ".",
            *sorted(
                n[len(name) + 1 :] for n in directories if n.startswith(name + "/")
            ),
        ]
        if (
            set(group) != {"path", "payload", "parent_node", "directories"}
            or group["path"] != name
            or group["payload"] != "d000000"
            or decode_stat_stamp(group["parent_node"]) != expected_parent
            or len(group["directories"]) != len(relative)
        ):
            raise ValueError("Runtime publication group coordinates differ")
        for row, relative_path in zip(group["directories"], relative, strict=True):
            if (
                set(row) != {"path", "mode", "physical"}
                or row["path"] != relative_path
                or row["mode"] != 0o755
            ):
                raise ValueError("Runtime publication group geometry differs")
            physical = _physical(row["physical"], directory=True)
            if (
                physical[0] != before.namespace.root_stamp[0]
                or stat.S_IMODE(physical[2]) != 0o755
            ):
                raise ValueError("Runtime publication group filesystem or mode differs")
    for index, (entry, name, raw) in enumerate(
        zip(entries, paths, (b"\0", content.encode()), strict=True)
    ):
        group = groups[0] if groups else None
        fields = {
            "path",
            "payload",
            "mode",
            "size",
            "sha256",
            "physical",
            "group",
            "relative",
        } | ({"parent_node"} if group is None else set())
        if (
            set(entry) != fields
            or entry["path"] != name
            or entry["payload"] != f"f{index:06d}"
            or entry["mode"] != 0o600
            or entry["size"] != len(raw)
            or entry["sha256"] != hashlib.sha256(raw).hexdigest()
        ):
            raise ValueError("Runtime publication payload coordinates or bytes differ")
        physical = _physical(entry["physical"])
        if (
            physical[0] != before.namespace.root_stamp[0]
            or physical[3] != len(raw)
            or stat.S_IMODE(physical[2]) != 0o600
        ):
            raise ValueError("Runtime publication payload physical frame differs")
        if entry["group"] != (None if group is None else group["payload"]) or entry[
            "relative"
        ] != (entry["payload"] if group is None else name[len(group["path"]) + 1 :]):
            raise ValueError("Runtime publication payload grouping differs")
        if (
            group is None
            and decode_stat_stamp(entry["parent_node"])
            != previous[name.rpartition("/")[0]][:3]
        ):
            raise ValueError("Runtime publication payload parent differs")
    return before


@dataclass(frozen=True, slots=True)
class StoredRuntimePublication:
    path: Path
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def read_initial_runtime_publication(
    path: Path, *, project_root: Path, expected_identity: str
):
    """Read canonical historical data without restoring leases or ownership."""
    if os.name == "nt":
        raise ValueError("Initial runtime publication requires POSIX")
    root, path = _root(Path(project_root)), _root(Path(path))
    if (
        path != _bucket(root, path.parent)
        or root.is_relative_to(path.parent)
        or path.parent.is_relative_to(root)
    ):
        raise ValueError("Runtime publication coordinates disagree")
    with _directory_access(path) as access:
        descriptor = access.directory(())[0]
        raw, physical = _read_file(descriptor, "runtime.json", _RECORD_BYTES)
        record = json.loads(raw)
        if (
            canonical_json_bytes(record) != raw
            or canonical_identity(record).uri != expected_identity
        ):
            raise ValueError("Runtime publication content identity differs")
        _validate_record(record, root, path, physical)
        if _names(descriptor, 2) != {"runtime.json", "files"} or directory_node(
            path / "files"
        ) != decode_stat_stamp(record["files_node"]):
            raise ValueError("Runtime publication store membership differs")
        if _read_file(descriptor, "runtime.json", _RECORD_BYTES) != (raw, physical):
            raise ValueError("Runtime publication record changed while reading")
        access.directory(())
    return StoredRuntimePublication(path, expected_identity, raw)


def inspect_initial_runtime_publication(
    path: Path, *, project_root: Path, expected_identity: str
):
    """Observe staged/published/conflicting nodes twice; acquire no leases."""
    root = _root(Path(project_root))

    def observe():
        saved = read_initial_runtime_publication(
            path, project_root=root, expected_identity=expected_identity
        )
        record = saved.to_dict()
        before = _original(record["source"])
        steps = _steps(root, saved.path, record, "finish")
        with _directory_access(saved.path / "files") as access:
            expected = {
                row["payload"] for row in record["metadata"] if row["group"] is None
            } | {row["payload"] for row in record["groups"]}
            foreign = sorted(_names(access.directory(())[0], 4) - expected)
        source = _current_source(root, before, record, steps, [])
        return {
            "schema": "literate-ai/initial-runtime-publication-observation@1",
            "record_identity": saved.identity,
            "steps": steps,
            "source": source,
            "foreign_staging": foreign,
            "live_custody_checked": False,
            "mutation_authorized": False,
            "lifecycle_custody_returned": False,
        }

    result = observe()
    if observe() != result:
        raise ValueError("Runtime publication state changed during observation")
    return result


@dataclass(slots=True)
class _PublicationState:
    active: bool = True
    started: bool = False
    completed: bool = False
    handoff_started: bool = False
    custody: object = None
    diagnostic: object = None
    origin: object = None
    observation: object = None


class InitialRuntimePublication:
    __slots__ = (
        "root",
        "saved",
        "record",
        "descriptor",
        "lease",
        "lease_stamp",
        "files",
        "pid",
        "_state",
    )

    def __setattr__(self, name, value):
        raise AttributeError("Initial runtime publication bindings are immutable")

    def __init__(self, key, root, saved, descriptor, lease, files):
        if key is not _KEY:
            raise TypeError("Initial runtime publication must be acquired live")
        for name, value in {
            "root": root,
            "saved": saved,
            "record": _freeze(saved.to_dict()),
            "descriptor": descriptor,
            "lease": lease,
            "lease_stamp": _file_stamp(os.fstat(lease)),
            "files": tuple(files),
            "pid": os.getpid(),
            "_state": _PublicationState(),
        }.items():
            object.__setattr__(self, name, value)

    def __reduce__(self):
        raise TypeError("Live runtime publication cannot be serialized")

    @property
    def origin(self):
        if self._state.origin is None:
            raise ValueError("Runtime lifecycle handoff has not completed")
        return self._state.origin

    @property
    def observation(self):
        if self._state.observation is None:
            raise ValueError("Runtime lifecycle handoff has not completed")
        return self._state.observation

    def handoff(self):
        from .retained_layout_runtime_handoff import complete_initial_runtime_handoff

        return complete_initial_runtime_handoff(self)

    def inspect(self):
        if not self._state.active or self.pid != os.getpid():
            raise ValueError("Initial runtime publication is no longer live")
        if _file_stamp(os.fstat(self.lease)) != self.lease_stamp or _read_file(
            self.descriptor, "runtime.json", _RECORD_BYTES
        ) != (self.saved.canonical_bytes, self.lease_stamp):
            raise ValueError("Initial runtime record lease or bytes changed")
        observed = inspect_initial_runtime_publication(
            self.saved.path,
            project_root=self.root,
            expected_identity=self.saved.identity,
        )
        for entry, descriptor in zip(self.record["metadata"], self.files, strict=True):
            step = next(
                row
                for row in observed["steps"]
                if row["path"]
                == (
                    entry["path"]
                    if entry["group"] is None
                    else self.record["groups"][0]["path"]
                )
            )
            side = step["stage"] if step["state"] == "staged" else step["target"]
            expected = (
                side.get("physical")
                if entry["group"] is None
                else side.get("files", {}).get(entry["path"])
            )
            if expected is None or decode_stat_stamp(expected) != _file_stamp(
                os.fstat(descriptor)
            ):
                raise ValueError(
                    "Initial runtime leased payload differs from current node"
                )
        return observed

    def publish_all(self):
        observed = self.inspect()
        if self._state.started:
            raise ValueError(
                "Initial runtime publication already started; recovery required"
            )
        self._state.started = True
        items = {
            row["path"]: row for row in self.record["metadata"] if row["group"] is None
        }
        items.update({row["path"]: row for row in self.record["groups"]})
        for name in sorted(items):
            observed = self.inspect()
            previous = {row["path"]: row["state"] for row in observed["steps"]}
            if (
                observed["source"]["original_unchanged"] is not True
                or observed["foreign_staging"]
                or any(
                    row["state"] not in {"staged", "published"}
                    for row in observed["steps"]
                )
            ):
                raise ValueError(
                    "Initial runtime source or publication state is unresolved"
                )
            step = next(row for row in observed["steps"] if row["path"] == name)
            if step["state"] != "staged":
                raise ValueError("Initial runtime effect is not a new publication")
            entry = items[name]
            arguments = {
                "expected_source_parent": decode_stat_stamp(
                    step["stage"]["parent"][:3]
                ),
                "expected_destination_parent": decode_stat_stamp(
                    step["target"]["parent"][:3]
                ),
            }
            source, target = (
                self.saved.path / "files" / entry["payload"],
                self.root / name,
            )
            if step["kind"] == "directory-group":
                publish_directory_between_owned_parents_exclusive(
                    source,
                    target,
                    expected_source=decode_stat_stamp(step["stage"]["physical"][:3]),
                    **arguments,
                )
                for parent_path, expected in (
                    (source.parent, arguments["expected_source_parent"]),
                    (target.parent, arguments["expected_destination_parent"]),
                ):
                    with _directory_access(parent_path) as access:
                        parent_fd = access.directory(())[0]
                        node = os.fstat(parent_fd)
                        if (node.st_dev, node.st_ino, node.st_mode) != expected:
                            raise ValueError("Runtime publication sync parent changed")
                        os.fsync(parent_fd)
                        access.directory(())
            else:
                publish_file_between_owned_parents_exclusive(
                    source,
                    target,
                    expected_source=decode_stat_stamp(step["stage"]["physical"]),
                    expected_identity="sha256:" + entry["sha256"],
                    maximum_bytes=entry["size"],
                    **arguments,
                )
            observed = self.inspect()
            previous[name] = "published"
            if (
                observed["source"]["original_unchanged"] is not True
                or observed["foreign_staging"]
                or next(
                    row["state"] for row in observed["steps"] if row["path"] == name
                )
                != "published"
                or {row["path"]: row["state"] for row in observed["steps"]} != previous
            ):
                raise ValueError(
                    "Initial runtime closing publication state is unresolved"
                )
        self._state.completed = True
        return observed


@contextmanager
def acquire_initial_runtime_publication(
    project_root,
    original,
    *,
    recovery_root,
    expected_original_identity,
    expected_plan_identity,
    acknowledge,
):
    """Stage and durably record exact runtime nodes before any project effect."""
    if os.name == "nt":
        raise ValueError("Initial runtime publication requires POSIX")
    if acknowledge is not True:
        raise ValueError("Initial runtime publication requires acknowledgement")
    if type(original) is not RetainedOriginalNamespace:
        raise TypeError("Typed original source observation required")
    root, store = _root(Path(project_root)), _root(Path(recovery_root))
    before = _original(_source_record(original))
    if len(canonical_json_bytes(_source_record(original))) > _RECORD_BYTES // 2:
        raise ValueError("Initial runtime source record exceeds its byte bound")
    if before != original or original.namespace.identity != expected_original_identity:
        raise ValueError("Initial runtime original observation identity differs")
    ContentIdentity.parse_uri(expected_plan_identity)
    if store.is_relative_to(root) or root.is_relative_to(store):
        raise ValueError("Initial runtime recovery store must be outside the project")
    store_node = _private_directory(store)
    if store_node[0] != original.namespace.root_stamp[0]:
        raise OSError(
            errno.EXDEV, "Initial runtime publication requires one filesystem"
        )
    _unchanged(root, original)
    paths = _coordinates(root)
    _source_boundaries(original, paths)
    for name in paths:
        if original_source_occupies_coordinate(root, name):
            raise ValueError(
                "Original source collides with a canonical runtime reservation"
            )
    path = _bucket(root, store)
    if os.path.lexists(path):
        raise FileExistsError(
            "Initial runtime record exists; explicit recovery required"
        )
    directories = _planned_directories(original.namespace.directories, paths)
    content = (
        json.dumps(
            {
                **LifecycleLockHolder(
                    "onboard-adopt",
                    os.getpid(),
                    socket.gethostname() or platform.node(),
                    time.time(),
                ).to_dict(),
                "protocol": _OWNER_PROTOCOL,
            }
        ).encode()
        + b" "
    )
    payloads = (b"\0", content)
    metadata = [
        {
            "path": name,
            "payload": f"f{index:06d}",
            "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "mode": 0o600,
        }
        for index, (name, raw) in enumerate(zip(paths, payloads, strict=True))
    ]
    with ExitStack() as stack:
        access = stack.enter_context(_directory_access(store))
        parent = access.directory(())[0]
        name = "runtime-prepare-" + secrets.token_hex(12)
        os.mkdir(name, mode=0o700, dir_fd=parent)
        stage = store / name
        descriptor = _open_directory(parent, name)
        stack.callback(os.close, descriptor)
        os.mkdir("files", mode=0o700, dir_fd=descriptor)
        files = _open_directory(descriptor, "files")
        stack.callback(os.close, files)
        groups = prepare_group_directories(root, stage / "files", directories, metadata)
        for entry, raw in zip(metadata, payloads, strict=True):
            if entry["group"] is None:
                entry["parent_node"] = encode_stat_stamp(
                    directory_node((root / entry["path"]).parent)
                )
                entry["physical"] = encode_stat_stamp(
                    _write_file(files, entry["payload"], raw, 0o600)
                )
            else:
                with _directory_access(
                    stage / "files" / entry["group"]
                ) as group_access:
                    parts = entry["relative"].split("/")
                    entry["physical"] = encode_stat_stamp(
                        _write_file(
                            group_access.directory(tuple(parts[:-1]))[0],
                            parts[-1],
                            raw,
                            0o600,
                        )
                    )
        seal_group_directories(stage / "files", groups)
        os.fsync(files)
        record_fd = os.open(
            "runtime.json",
            os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=descriptor,
        )
        stack.callback(os.close, record_fd)
        os.fchmod(record_fd, 0o600)
        from .retained_layout_recovery import _fill_file

        record = {
            "schema": _SCHEMA,
            "project_root": str(root),
            "store_node": encode_stat_stamp(store_node),
            "action_node": encode_stat_stamp(directory_node(stage)),
            "files_node": encode_stat_stamp(directory_node(stage / "files")),
            "record_node": encode_stat_stamp(_file_stamp(os.fstat(record_fd))[:3]),
            "reviewed_plan_identity": expected_plan_identity,
            "source": _source_record(original),
            "directories": directories,
            "diagnostic_content": content.decode(),
            "metadata": metadata,
            "groups": groups,
            "mutation_authorized": False,
        }
        raw = canonical_json_bytes(record)
        if len(raw) > _RECORD_BYTES:
            raise ValueError("Initial runtime record exceeds its bound")
        _fill_file(record_fd, descriptor, "runtime.json", raw, 0o600)
        os.fsync(descriptor)
        held = []
        for entry in metadata:
            source = (
                stage
                / "files"
                / (
                    entry["payload"]
                    if entry["group"] is None
                    else entry["group"] + "/" + entry["relative"]
                )
            )
            with _directory_access(source.parent) as source_access:
                fd = os.open(
                    source.name,
                    os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                    dir_fd=source_access.directory(())[0],
                )
            stack.callback(os.close, fd)
            if _file_stamp(os.fstat(fd)) != decode_stat_stamp(entry["physical"]):
                raise ValueError("Initial runtime staged payload changed")
            held.append(fd)
        acquire_file_lock(held[0], paths[0], timeout_seconds=0)
        stack.callback(release_file_lock, held[0])
        acquire_file_lock(record_fd, stage / "runtime.json", timeout_seconds=0)
        stack.callback(release_file_lock, record_fd)
        acquire_file_lock(held[1], paths[1], timeout_seconds=0, offset=len(content) - 1)
        stack.callback(release_file_lock, held[1], offset=len(content) - 1)
        _unchanged(root, original)
        access.directory(())
        publish_directory_exclusive(
            stage,
            path,
            expected_parent=store_node,
            expected_source=directory_node(stage),
        )
        os.fsync(parent)
        access.directory(())
        saved = read_initial_runtime_publication(
            path, project_root=root, expected_identity=canonical_identity(record).uri
        )
        owner = InitialRuntimePublication(
            _KEY, root, saved, descriptor, record_fd, held
        )
        try:
            state = owner.inspect()
            if (
                state["source"]["original_unchanged"] is not True
                or any(row["state"] != "staged" for row in state["steps"])
                or state["foreign_staging"]
            ):
                raise ValueError("Initial runtime preparation state is unresolved")
            yield owner
        finally:
            owner._state.active = False
            if owner._state.custody is not None:
                owner._state.custody.active = False
            if owner._state.diagnostic is not None:
                if owner._state.observation is not None:
                    owner._state.diagnostic.close()
                else:
                    from .retained_layout_runtime_handoff import _discard_diagnostic

                    _discard_diagnostic(owner._state.diagnostic)
