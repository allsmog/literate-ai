"""Live initial-metadata publication with exclusively published directory groups.

This unfinished transaction owner does not enable public initial placement,
move original source or perform rollback/recovery.
Intent archives remain unchanged; physical action records precede every effect.
"""

from __future__ import annotations

import errno
import hashlib
import os
import secrets
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai._portable_lock import acquire_file_lock, release_file_lock
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_json_bytes,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits

from .exclusive_directory import (
    directory_node,
    publish_directory_between_owned_parents_exclusive,
    publish_directory_exclusive,
)
from .exclusive_file import publish_file_between_owned_parents_exclusive
from .lifecycle_lock import _LifecycleRuntimeCustody
from .retained_layout_directory_groups import (
    observe_directory_group,
    prepare_group_directories,
    seal_group_directories,
)
from .retained_layout_inventory import (
    RetainedOriginalNamespace,
    _observe_namespace,
    observe_original_namespace_under_lifecycle_lock,
)
from .retained_layout_recovery import (
    _RECORD_BYTES,
    RetainedLayoutMetadataIntent,
    StoredLayoutRecoveryIntent,
    _file_stamp,
    _names,
    _open_directory,
    _planned_directories,
    _private_directory,
    _read_file,
    _write_file,
    read_layout_recovery_intent,
)
from .retained_project_inputs import _directory_access, _root

_KEY = object()


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass(slots=True)
class _ActionState:
    active: bool = True
    started: bool = False
    published: dict = field(default_factory=dict)
    published_groups: set = field(default_factory=set)
    published_directories: dict = field(default_factory=dict)


class InitialLayoutMetadataAction:
    """Only the live factory can create this owner; JSON is observation data."""

    __slots__ = (
        "root",
        "original",
        "custody",
        "path",
        "descriptor",
        "lease",
        "record",
        "content",
        "source_access",
        "store_access",
        "files",
        "pid",
        "lease_stamp",
        "_state",
    )

    def __setattr__(self, name, value):
        raise AttributeError("Live metadata action bindings are immutable")

    def __init__(
        self,
        key,
        *,
        root,
        original,
        custody,
        path,
        descriptor,
        lease,
        record,
        content,
        source_access,
        store_access,
        files,
    ):
        if key is not _KEY:
            raise TypeError("Metadata action ownership must be acquired live")
        values = {
            "root": root,
            "original": original,
            "custody": custody,
            "path": path,
            "descriptor": descriptor,
            "lease": lease,
            "record": _freeze(record),
            "content": content,
            "source_access": source_access,
            "store_access": store_access,
            "files": files,
            "pid": os.getpid(),
            "lease_stamp": _file_stamp(os.fstat(lease)),
            "_state": _ActionState(),
        }
        for name, value in values.items():
            object.__setattr__(self, name, value)

    @property
    def published(self):
        return MappingProxyType(self._state.published)

    def __reduce__(self):
        raise TypeError("Live metadata action ownership cannot be serialized")

    def _current(self, *, verify_record=False, verify_stage=False):
        if not self._state.active or self.pid != os.getpid():
            raise ValueError("Metadata action ownership is no longer live")
        self.custody.snapshot(self.root)
        self.source_access.directory(())
        self.store_access.directory(())
        if directory_node(self.path) != decode_stat_stamp(self.record["action_node"]):
            raise ValueError("Metadata action directory changed")
        physical = _file_stamp(
            os.stat("action.json", dir_fd=self.descriptor, follow_symlinks=False)
        )
        if (
            physical != self.lease_stamp
            or _file_stamp(os.fstat(self.lease)) != self.lease_stamp
        ):
            raise ValueError("Metadata action record or lease changed")
        if (
            verify_record
            and _read_file(self.descriptor, "action.json", _RECORD_BYTES)[0]
            != self.content
        ):
            raise ValueError("Metadata action record bytes changed")
        if (
            verify_record
            and tuple(
                item.to_dict() for item in self.custody.recovery_observations(self.root)
            )
            != self.record["runtime"]
        ):
            raise ValueError("Metadata action runtime bindings changed")
        if _names(self.descriptor, 2) != {"action.json", "files"}:
            raise ValueError("Metadata action has foreign entries")
        named_files = os.stat("files", dir_fd=self.descriptor, follow_symlinks=False)
        opened_files = os.fstat(self.files)
        if (
            named_files.st_dev,
            named_files.st_ino,
            named_files.st_mode,
        ) != decode_stat_stamp(self.record["files_node"]) or (
            opened_files.st_dev,
            opened_files.st_ino,
            opened_files.st_mode,
        ) != decode_stat_stamp(self.record["files_node"]):
            raise ValueError("Metadata action staging directory changed")
        if verify_stage:
            remaining = {
                entry["payload"]
                for entry in self.record["metadata"]
                if entry["group"] is None and entry["path"] not in self.published
            }
            remaining.update(
                group["payload"]
                for group in self.record["groups"]
                if group["path"] not in self._state.published_groups
            )
            if _names(self.files, len(remaining)) != remaining:
                raise ValueError("Metadata action staging membership changed")
            for group in self.record["groups"]:
                if group["path"] not in self._state.published_groups:
                    observe_directory_group(
                        self.path / "files" / group["payload"],
                        group,
                        self.record["metadata"],
                    )

    def _source_current(self):
        self._current(verify_record=True, verify_stage=True)
        if not self.published:
            observe_original_namespace_under_lifecycle_lock(
                self.root, self.original, self.custody
            )
            self._current(verify_record=True, verify_stage=True)
            return
        runtime = self.custody.snapshot(self.root)
        before = self.original.namespace
        entries = {entry["path"]: entry for entry in self.record["metadata"]}
        roots = set()
        for name in [*(item.relative_path for item in runtime), *self.published]:
            parent = name.rpartition("/")[0]
            while parent:
                roots.add(parent)
                parent = parent.rpartition("/")[0]
        limits = RetainedProjectLimits(
            before.limits.max_entries
            + 4
            + len(self.published)
            + len(self._state.published_directories),
            max(
                before.limits.max_file_bytes,
                *(item.stamp[3] for item in runtime),
                *(entries[name]["size"] for name in self.published),
            ),
            before.limits.max_total_bytes
            + sum(item.stamp[3] for item in runtime)
            + sum(entries[name]["size"] for name in self.published),
        )
        observed = _observe_namespace(
            self.root,
            frozenset(self.published),
            before.layout_identity,
            limits,
            preserve_project_git_administration=True,
        )
        expected_files = {member.path: member for member in before.members}
        members = {member.path: member for member in observed.members}
        runtime_names = {item.relative_path for item in runtime}
        if (
            set(members) != set(expected_files) | runtime_names | set(self.published)
            or set(observed.directories) != set(before.directories) | roots
        ):
            raise ValueError("Original/action namespace membership changed")
        if observed.root_stamp[:3] != before.root_stamp[:3]:
            raise ValueError("Original action root changed")
        previous, current, modes = (
            dict(before.stamps),
            dict(observed.stamps),
            dict(observed.modes),
        )
        for name, member in expected_files.items():
            if members[name] != member or current[name] != previous[name]:
                raise ValueError("Original source changed during metadata publication")
        for name in before.directories:
            expected, actual = previous[name], current[name]
            unchanged = (
                expected[:3] == actual[:3] if name in roots else expected == actual
            )
            if not unchanged:
                raise ValueError(
                    "Original directory changed during metadata publication"
                )
        for name, stamp in self.published.items():
            member, entry = members[name], entries[name]
            if (
                current[name] != stamp[:7]
                or modes[name] != entry["mode"]
                or member.sha256 != entry["sha256"]
                or member.size != entry["size"]
            ):
                raise ValueError("Published metadata changed during the action")
        for name, physical in self._state.published_directories.items():
            if (
                current[name] != physical[:7]
                or _file_stamp(self.source_access.metadata(self.root / name))
                != physical
            ):
                raise ValueError(
                    "Published metadata directory changed during the action"
                )
        for item in runtime:
            if current[item.relative_path] != item.stamp:
                raise ValueError("Live runtime file changed during the action")
        if self.custody.snapshot(self.root) != runtime:
            raise ValueError("Runtime custody changed during metadata observation")
        self._current(verify_record=True, verify_stage=True)

    def publish_all(self):
        """Publish once; on any error preserve all nodes for explicit recovery."""
        self._current()
        if self._state.started:
            raise ValueError("Metadata action was already attempted; recovery required")
        self._state.started = True
        self._source_current()
        steps = [
            (entry["path"], "file", entry)
            for entry in self.record["metadata"]
            if entry["group"] is None
        ]
        steps.extend((group["path"], "group", group) for group in self.record["groups"])
        for _path, kind, entry in sorted(steps):
            self._current()
            if kind == "group":
                self._publish_group(entry)
                continue
            result = publish_file_between_owned_parents_exclusive(
                self.path / "files" / entry["payload"],
                self.root / entry["path"],
                expected_source=decode_stat_stamp(entry["physical"]),
                expected_source_parent=decode_stat_stamp(self.record["files_node"]),
                expected_destination_parent=decode_stat_stamp(entry["parent_node"]),
                expected_identity="sha256:" + entry["sha256"],
                maximum_bytes=entry["size"] or 1,
            )
            self._state.published[entry["path"]] = result.after
        self._source_current()
        return tuple(sorted(self.published))

    def _publish_group(self, group):
        source, target = (
            self.path / "files" / group["payload"],
            self.root / group["path"],
        )
        observe_directory_group(source, group, self.record["metadata"])
        publish_directory_between_owned_parents_exclusive(
            source,
            target,
            expected_source=decode_stat_stamp(group["directories"][0]["physical"][:3]),
            expected_source_parent=decode_stat_stamp(self.record["files_node"]),
            expected_destination_parent=decode_stat_stamp(group["parent_node"]),
        )
        parent_parts = tuple(group["path"].split("/")[:-1])
        descriptor = self.source_access.directory(parent_parts)[0]
        os.fsync(self.files)
        os.fsync(descriptor)
        files, directories = observe_directory_group(
            target, group, self.record["metadata"], moved=True
        )
        if os.path.lexists(source):
            raise ValueError("Metadata group stage was recreated during publication")
        self._state.published.update(files)
        self._state.published_directories.update(directories)
        self._state.published_groups.add(group["path"])


@contextmanager
def acquire_initial_metadata_action(
    project_root: Path,
    original: RetainedOriginalNamespace,
    custody: _LifecycleRuntimeCustody,
    intent: StoredLayoutRecoveryIntent,
    *,
    expected_intent_identity: str,
    expected_plan_identity: str,
    acknowledge: bool,
):
    """Prepare a durable one-shot action; stored data never bypasses live checks."""

    if acknowledge is not True:
        raise ValueError("Metadata action requires explicit acknowledgement")
    root = _root(Path(project_root))
    reopened = read_layout_recovery_intent(
        intent.path, project_root=root, expected_identity=expected_intent_identity
    )
    if reopened != intent:
        raise ValueError("Metadata action intent differs from the acknowledged record")
    document = reopened.to_dict()
    if (
        document["reviewed_plan_identity"] != expected_plan_identity
        or document["source"]["observation_identity"] != original.namespace.identity
    ):
        raise ValueError("Metadata action plan or original source differs")
    observe_original_namespace_under_lifecycle_lock(root, original, custody)
    store = intent.path.parent
    store_node = _private_directory(store)
    if store_node[0] != root.lstat().st_dev:
        raise OSError(errno.EXDEV, "Metadata action staging requires one filesystem")
    destination = store / (
        "action-" + ContentIdentity.parse_uri(intent.identity).digest
    )
    if os.path.lexists(destination):
        raise FileExistsError(
            "Metadata action already exists; explicit recovery required"
        )
    directories = document.get("directories", [])
    expected_directories = _planned_directories(
        original.namespace.directories,
        (entry["path"] for entry in document["metadata"]),
    )
    if directories != expected_directories:
        raise ValueError("Metadata action requires exact acknowledged new directories")
    new_directories = {item["path"] for item in directories}
    independent_roots = {
        member.path.rpartition("/")[0]
        for member in original.namespace.members
        if member.path.endswith("/literate.project.json")
    }
    for entry in document["metadata"]:
        parts = entry["path"].split("/")
        if (
            any(part.casefold() == ".git" for part in parts)
            or parts[0].casefold() == ".litai-locks"
        ):
            raise ValueError(
                "Metadata action cannot publish into administration or runtime storage"
            )
        if any(entry["path"].startswith(name + "/") for name in independent_roots):
            raise ValueError("Metadata action crosses an independent project boundary")
        parent_name = entry["path"].rpartition("/")[0]
        existing_parent = parent_name
        while existing_parent in new_directories:
            existing_parent = existing_parent.rpartition("/")[0]
        existing_parent_node = directory_node(_root(root / existing_parent))
        if existing_parent_node[0] != store_node[0]:
            raise OSError(errno.EXDEV, "Metadata destinations require one filesystem")
        if parent_name not in new_directories:
            entry["parent_node"] = encode_stat_stamp(existing_parent_node)
        if os.path.lexists(root / entry["path"]):
            raise FileExistsError("Metadata action target is occupied")
        for member in original.namespace.members:
            target = member.symlink_destination
            if target is not None and (
                entry["path"] == target or entry["path"].startswith(target + "/")
            ):
                raise ValueError(
                    "Metadata action would cross an original alias boundary"
                )
    with ExitStack() as stack:
        source_access = stack.enter_context(_directory_access(root))
        access = stack.enter_context(_directory_access(store))
        if access is None or source_access is None:
            raise ValueError("Metadata action requires directory descriptors")
        parent = access.directory(())[0]
        name = "action-prepare-" + secrets.token_hex(16)
        stage = store / name
        os.mkdir(name, mode=0o700, dir_fd=parent)
        descriptor = _open_directory(parent, name)
        stack.callback(os.close, descriptor)
        node = _private_directory(stage)
        os.mkdir("files", mode=0o700, dir_fd=descriptor)
        files = _open_directory(descriptor, "files")
        stack.callback(os.close, files)
        files_node = directory_node(stage / "files")
        groups = prepare_group_directories(
            root, stage / "files", directories, document["metadata"]
        )
        archive = stack.enter_context(_directory_access(intent.path / "files"))
        if archive is None:
            raise ValueError("Metadata intent archive requires directory descriptors")
        for entry in document["metadata"]:
            raw, physical = _read_file(
                archive.directory(())[0], entry["payload"], entry["size"]
            )
            if (
                physical != decode_stat_stamp(entry["physical"])
                or hashlib.sha256(raw).hexdigest() != entry["sha256"]
            ):
                raise ValueError("Metadata intent payload changed")
            RetainedLayoutMetadataIntent(entry["path"], raw, entry["mode"])
            if entry["group"] is None:
                entry["physical"] = encode_stat_stamp(
                    _write_file(files, entry["payload"], raw, entry["mode"])
                )
            else:
                with _directory_access(
                    stage / "files" / entry["group"]
                ) as group_access:
                    parts = entry["relative"].split("/")
                    group_parent = group_access.directory(tuple(parts[:-1]))[0]
                    entry["physical"] = encode_stat_stamp(
                        _write_file(group_parent, parts[-1], raw, entry["mode"])
                    )
        seal_group_directories(stage / "files", groups)
        record = {
            "schema": "literate-ai/initial-layout-metadata-action@3",
            "intent_identity": intent.identity,
            "reviewed_plan_identity": expected_plan_identity,
            "project_root": str(root),
            "original_observation_identity": original.namespace.identity,
            "action_node": encode_stat_stamp(node),
            "files_node": encode_stat_stamp(files_node),
            "metadata": document["metadata"],
            "groups": groups,
            "runtime": [item.to_dict() for item in custody.recovery_observations(root)],
        }
        content = canonical_json_bytes(record)
        if len(content) > _RECORD_BYTES:
            raise ValueError("Metadata action record exceeds its byte bound")
        _write_file(descriptor, "action.json", content, 0o600)
        os.fsync(files)
        os.fsync(descriptor)
        observe_original_namespace_under_lifecycle_lock(root, original, custody)
        access.directory(())
        publish_directory_exclusive(
            stage, destination, expected_source=node, expected_parent=store_node
        )
        os.fsync(parent)
        lease = os.open(
            "action.json",
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=descriptor,
        )
        stack.callback(os.close, lease)
        acquire_file_lock(lease, destination / "action.json", timeout_seconds=0.0)
        owner = InitialLayoutMetadataAction(
            _KEY,
            root=root,
            original=original,
            custody=custody,
            path=destination,
            descriptor=descriptor,
            lease=lease,
            record=record,
            content=content,
            source_access=source_access,
            store_access=access,
            files=files,
        )
        try:
            owner._current(verify_record=True, verify_stage=True)
            yield owner
        finally:
            owner._state.active = False
            release_file_lock(lease)
