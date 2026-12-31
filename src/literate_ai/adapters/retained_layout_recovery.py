"""Durable initial-layout intent, without project mutation or recovery authority.

This POSIX foundation prepares private, bounded metadata outside the project.
The eventual transaction must separately acknowledge its reviewed plan, retain
live descriptor custody and implement exact publication and explicit recovery.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import unicodedata
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.contracts.paths import (
    canonical_relative_posix_path,
    canonical_relative_posix_paths,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits

from .exclusive_directory import directory_node, publish_directory_exclusive
from .exclusive_file import file_observation_stamp as _file_stamp
from .lifecycle_lock import _LifecycleRuntimeCustody, project_lifecycle_lock_path
from .retained_layout_inventory import (
    RetainedOriginalNamespace,
    observe_original_namespace_under_lifecycle_lock,
)
from .retained_project_inputs import _directory_access, _root

_SCHEMA_V1 = "literate-ai/retained-layout-prepared-intent@1"
_SCHEMA_V2 = "literate-ai/retained-layout-prepared-intent@2"
_SCHEMA = "literate-ai/retained-layout-prepared-intent@3"
_RECORD_BYTES = 64 * 1024 * 1024
_DIRECTORY_NAME_BYTES = 16 * 1024 * 1024
_METADATA_PATH_BYTES = 4096
_PAYLOAD_LIMITS = RetainedProjectLimits(8192, 16 * 1024 * 1024, 128 * 1024 * 1024)


def _metadata_path(value):
    if isinstance(value, str) and len(value.encode("utf-8")) > _METADATA_PATH_BYTES:
        raise ValueError("Layout metadata path exceeds its byte bound")
    return canonical_relative_posix_path(value, label="initial layout metadata")


def _validate_runtime_observations(root, values):
    primary = project_lifecycle_lock_path(root).relative_to(root).as_posix()
    if not isinstance(values, list) or len(values) != 2:
        raise ValueError("Layout recovery runtime observations are invalid")
    for path, value in zip((primary, primary + ".owner.json"), values, strict=True):
        if (
            not isinstance(value, dict)
            or set(value) != {"path", "physical", "sha256"}
            or value["path"] != path
        ):
            raise ValueError("Layout recovery runtime coordinates differ")
        physical = decode_stat_stamp(value["physical"])
        if (
            len(physical) != 9
            or any(type(item) is not int or item < 0 for item in physical)
            or not stat.S_ISREG(physical[2])
            or physical[6] != 1
            or not 0 < physical[3] <= 16 * 1024 + 1
            or (path == primary and physical[3] != 1)
        ):
            raise ValueError("Layout recovery runtime physical observation is invalid")
        if not isinstance(value["sha256"], str):
            raise ValueError("Layout recovery runtime byte identity is invalid")
        ContentIdentity.parse_uri("sha256:" + value["sha256"])


@dataclass(frozen=True, slots=True)
class RetainedLayoutMetadataIntent:
    path: str
    content: bytes
    mode: int = 0o644

    def __post_init__(self):
        _metadata_path(self.path)
        if not isinstance(self.content, bytes):
            raise TypeError("Layout metadata requires exact bytes")
        if (
            type(self.mode) is not int
            or not 0 <= self.mode <= 0o777
            or not self.mode & 0o400
        ):
            raise ValueError("Layout metadata requires readable ordinary permissions")


@dataclass(frozen=True, slots=True)
class StoredLayoutRecoveryIntent:
    """Read-back data, never reconstructed live custody or write authority."""

    path: Path
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _node(metadata):
    return metadata.st_dev, metadata.st_ino, metadata.st_mode


def _private_directory(path):
    node = directory_node(path)
    metadata = path.lstat()
    if metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
        raise ValueError("Layout recovery directories must be private")
    return node


def _open_directory(parent, name):
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)


def _write_file(parent, name, content, mode):
    descriptor = os.open(
        name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
        dir_fd=parent,
    )
    try:
        return _fill_file(descriptor, parent, name, content, mode)
    finally:
        os.close(descriptor)


def _fill_file(descriptor, parent, name, content, mode):
    opened = os.fstat(descriptor)
    if (
        not stat.S_ISREG(opened.st_mode)
        or opened.st_size != 0
        or opened.st_nlink != 1
        or _file_stamp(opened)
        != _file_stamp(os.stat(name, dir_fd=parent, follow_symlinks=False))
    ):
        raise ValueError("Layout recovery new file custody changed")
    os.set_inheritable(descriptor, False)
    view = memoryview(content)
    while view:
        count = os.write(descriptor, view)
        if count <= 0:
            raise OSError("Layout recovery write made no progress")
        view = view[count:]
    os.fchmod(descriptor, mode)
    os.fsync(descriptor)
    opened = os.fstat(descriptor)
    named = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if (
        not stat.S_ISREG(opened.st_mode)
        or opened.st_nlink != 1
        or _file_stamp(opened) != _file_stamp(named)
    ):
        raise ValueError("Layout recovery file changed while writing")
    return _file_stamp(opened)


def _names(descriptor, maximum):
    result = set()
    with os.scandir(descriptor) as entries:
        for entry in entries:
            result.add(entry.name)
            if len(result) > maximum:
                raise ValueError("Layout recovery directory exceeds its entry bound")
    return result


def _read_file(parent, name, maximum):
    before = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_nlink != 1
        or not 0 <= before.st_size <= maximum
    ):
        raise ValueError("Layout recovery file is unsafe or exceeds its bound")
    descriptor = os.open(
        name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent
    )
    try:
        opened = os.fstat(descriptor)
        if _file_stamp(opened) != _file_stamp(before):
            raise ValueError("Layout recovery file changed while opening")
        chunks, size = [], 0
        while True:
            chunk = os.read(descriptor, min(65536, maximum + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > maximum:
                raise ValueError("Layout recovery file exceeds its bound")
        content = b"".join(chunks)
        closing_digest = hashlib.sha256()
        closing_size = 0
        os.lseek(descriptor, 0, os.SEEK_SET)
        while chunk := os.read(descriptor, min(65536, maximum + 1 - closing_size)):
            closing_size += len(chunk)
            if closing_size > maximum:
                raise ValueError("Layout recovery file exceeds its bound")
            closing_digest.update(chunk)
        if (
            size != before.st_size
            or closing_size != size
            or closing_digest.digest() != hashlib.sha256(content).digest()
            or _file_stamp(os.fstat(descriptor)) != _file_stamp(opened)
            or _file_stamp(os.stat(name, dir_fd=parent, follow_symlinks=False))
            != _file_stamp(before)
        ):
            raise ValueError("Layout recovery file changed during reading")
        return content, _file_stamp(opened)
    finally:
        os.close(descriptor)


def _journal_name(root):
    return "project-" + canonical_identity({"project_root": str(root)}).digest


def _source_record(original):
    namespace = original.namespace
    return {
        "observation_identity": namespace.identity,
        "content_identity": namespace.content_identity,
        "layout_identity": namespace.layout_identity,
        "limits": namespace.limits.to_dict(),
        "root_stamp": encode_stat_stamp(namespace.root_stamp),
        "manifest": None
        if namespace.manifest is None
        else namespace.manifest.to_dict(),
        "modes": namespace.modes,
        "stamps": [
            (name, encode_stat_stamp(stamp)) for name, stamp in namespace.stamps
        ],
        "empty_roots": namespace.empty_roots,
        "empty_directories": namespace.empty_directories,
        "original_directory_geometry": original.directory_geometry,
    }


def _limits(value):
    if not isinstance(value, RetainedProjectLimits) or any(
        getattr(value, field) > getattr(_PAYLOAD_LIMITS, field)
        for field in value.__slots__
    ):
        raise ValueError("Layout recovery payload policy exceeds its hard bounds")
    return value


def _alias(path):
    return tuple(
        unicodedata.normalize("NFC", part.casefold()) for part in path.split("/")
    )


def _validate_metadata_destinations(destinations):
    values = tuple(destinations)
    for name in values:
        _metadata_path(name)
    canonical_relative_posix_paths(values, label="initial layout metadata")
    prefixes, prefix_bytes = {}, 0
    for name in values:
        parts = name.split("/")
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            alias = _alias(prefix)
            if alias not in prefixes:
                prefix_bytes += len(prefix.encode("utf-8"))
                if prefix_bytes > _DIRECTORY_NAME_BYTES:
                    raise ValueError("Metadata directory names exceed their byte bound")
            if prefixes.setdefault(alias, prefix) != prefix:
                raise ValueError("Layout metadata destinations have portable aliases")


_MAXIMUM_DIRECTORIES = 8192


def _planned_directories(existing, destinations):
    """Derive exact ordinary framework directory modes from acknowledged paths."""
    existing, files, result = set(existing), set(destinations), set()
    name_bytes = 0
    for name in files:
        parts = name.split("/")
        for depth in range(1, len(parts)):
            parent = "/".join(parts[:depth])
            if parent in files:
                raise ValueError("Metadata file overlaps a required directory")
            if parent not in existing and parent not in result:
                name_bytes += len(parent.encode("utf-8"))
                if name_bytes > _DIRECTORY_NAME_BYTES:
                    raise ValueError("Metadata directory names exceed their byte bound")
                result.add(parent)
                if len(result) > _MAXIMUM_DIRECTORIES:
                    raise ValueError("Metadata directory count exceeds its bound")
    return [{"path": name, "mode": 0o755} for name in sorted(result)]


def _original_collisions(original, metadata):
    files = {member.path for member in original.namespace.members}
    occupants = {}
    for path in (*files, *original.namespace.directories):
        occupants.setdefault(_alias(path), set()).add(path)
    for item in metadata:
        parts = item.path.split("/")
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            existing = occupants.get(_alias(prefix), set())
            if existing and (
                depth == len(parts)
                or existing != {prefix}
                or existing.intersection(files)
            ):
                raise ValueError("Original input collides with planned layout metadata")


def validate_initial_layout_metadata(
    metadata: tuple[RetainedLayoutMetadataIntent, ...],
    *,
    limits: RetainedProjectLimits = _PAYLOAD_LIMITS,
) -> tuple[RetainedLayoutMetadataIntent, ...]:
    """Bound passive metadata before storage or project custody is acquired."""

    policy = _limits(limits)
    if (
        not isinstance(metadata, tuple)
        or not 1 <= len(metadata) <= policy.max_entries
        or any(type(item) is not RetainedLayoutMetadataIntent for item in metadata)
    ):
        raise ValueError("Bounded typed layout metadata intent required")
    metadata = tuple(sorted(metadata, key=lambda item: item.path))
    _validate_metadata_destinations(item.path for item in metadata)
    if sum(len(item.path.encode("utf-8")) for item in metadata) > _RECORD_BYTES // 2:
        raise ValueError("Layout recovery destination names exceed their byte bound")
    total = 0
    for item in metadata:
        total += len(item.content)
        if len(item.content) > policy.max_file_bytes or total > policy.max_total_bytes:
            raise ValueError("Layout recovery metadata exceeds its byte bound")
    return metadata


def prepare_initial_layout_recovery_intent(
    project_root: Path,
    original: RetainedOriginalNamespace,
    custody: _LifecycleRuntimeCustody,
    *,
    recovery_root: Path,
    reviewed_plan_identity: str,
    metadata: tuple[RetainedLayoutMetadataIntent, ...],
    limits: RetainedProjectLimits = _PAYLOAD_LIMITS,
) -> StoredLayoutRecoveryIntent:
    """Durably reserve intent before any initial-layout source/metadata mutation.

    An existing per-project reservation always requires explicit recovery. On
    any preparation failure, retain private stages and never delete foreign
    nodes. No project file is created, replaced or moved by this function.
    """

    if os.name == "nt":
        raise ValueError("Layout recovery preparation requires POSIX")
    root, store = _root(Path(project_root)), _root(Path(recovery_root))
    if root.is_relative_to(store) or store.is_relative_to(root):
        raise ValueError("Layout recovery storage must be outside original source")
    policy = _limits(limits)
    ContentIdentity.parse_uri(reviewed_plan_identity)
    metadata = validate_initial_layout_metadata(metadata, limits=policy)
    observe_original_namespace_under_lifecycle_lock(root, original, custody)
    _original_collisions(original, metadata)
    directories = _planned_directories(
        original.namespace.directories, (item.path for item in metadata)
    )
    parent_node = _private_directory(store)
    destination = store / _journal_name(root)
    if os.path.lexists(destination):
        raise FileExistsError(
            "Layout recovery reservation exists; explicit recovery required"
        )
    # Serialize bounded source metadata before creating a stage. Payload bytes
    # are separately bounded above and written only into private owned storage.
    source = _source_record(original)
    if len(canonical_json_bytes(source)) > _RECORD_BYTES // 2:
        raise ValueError("Layout recovery source record exceeds its byte bound")
    stage_name = "prepare-" + secrets.token_hex(16)
    stage = store / stage_name
    with ExitStack() as stack:
        access = stack.enter_context(_directory_access(store))
        if access is None:
            raise ValueError("Layout recovery requires directory descriptors")
        parent = access.directory(())[0]
        os.mkdir(stage_name, mode=0o700, dir_fd=parent)
        stage_descriptor = _open_directory(parent, stage_name)
        stack.callback(os.close, stage_descriptor)
        stage_node = _private_directory(stage)
        if _node(os.fstat(stage_descriptor)) != stage_node:
            raise ValueError("Layout recovery stage changed")
        os.mkdir("files", mode=0o700, dir_fd=stage_descriptor)
        payload_descriptor = _open_directory(stage_descriptor, "files")
        stack.callback(os.close, payload_descriptor)
        payload_node = _node(os.fstat(payload_descriptor))
        entries = []
        for index, item in enumerate(metadata):
            name = f"f{index:06d}"
            physical = _write_file(payload_descriptor, name, item.content, item.mode)
            entries.append(
                {
                    "path": item.path,
                    "payload": name,
                    "size": len(item.content),
                    "sha256": hashlib.sha256(item.content).hexdigest(),
                    "mode": item.mode,
                    "physical": encode_stat_stamp(physical),
                }
            )
        intent_descriptor = os.open(
            "intent.json",
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=stage_descriptor,
        )
        stack.callback(os.close, intent_descriptor)
        document = {
            "schema": _SCHEMA,
            "project_root": str(root),
            "store_root": str(store),
            "store_node": encode_stat_stamp(parent_node),
            "journal_node": encode_stat_stamp(stage_node),
            "payload_directory_node": encode_stat_stamp(payload_node),
            "intent_node": encode_stat_stamp(_node(os.fstat(intent_descriptor))),
            "reviewed_plan_identity": reviewed_plan_identity,
            "source": source,
            "metadata_limits": policy.to_dict(),
            "metadata": entries,
            "directories": directories,
            "runtime": [item.to_dict() for item in custody.recovery_observations(root)],
            "mutation_authorized": False,
        }
        content = canonical_json_bytes(document)
        if len(content) > _RECORD_BYTES:
            raise ValueError("Layout recovery intent exceeds its byte bound")
        _fill_file(intent_descriptor, stage_descriptor, "intent.json", content, 0o600)
        os.fsync(payload_descriptor)
        os.fsync(stage_descriptor)
        os.fsync(parent)
        observe_original_namespace_under_lifecycle_lock(root, original, custody)
        access.directory(())
        if (
            _private_directory(store) != parent_node
            or _node(os.fstat(parent)) != parent_node
            or _private_directory(stage) != stage_node
        ):
            raise ValueError("Layout recovery storage changed before publication")
        publish_directory_exclusive(
            stage, destination, expected_source=stage_node, expected_parent=parent_node
        )
        os.fsync(parent)
        access.directory(())
    return read_layout_recovery_intent(
        destination,
        project_root=root,
        expected_identity=canonical_identity(document).uri,
    )


def read_layout_recovery_intent(
    path: Path, *, project_root: Path, expected_identity: str
) -> StoredLayoutRecoveryIntent:
    """Reopen exact bounded private intent; never restore a live capability."""

    if os.name == "nt":
        raise ValueError("Layout recovery observation requires POSIX")
    ContentIdentity.parse_uri(expected_identity)
    path, root = _root(Path(path)), _root(Path(project_root))
    if (
        path.name != _journal_name(root)
        or path.is_relative_to(root)
        or root.is_relative_to(path.parent)
    ):
        raise ValueError("Layout recovery coordinates disagree")
    parent_node, journal_node = (
        _private_directory(path.parent),
        _private_directory(path),
    )
    with ExitStack() as stack:
        access = stack.enter_context(_directory_access(path))
        if access is None:
            raise ValueError("Layout recovery requires directory descriptors")
        descriptor = access.directory(())[0]
        content, intent_stamp = _read_file(descriptor, "intent.json", _RECORD_BYTES)
        document = json.loads(content)
        schema = document.get("schema") if isinstance(document, dict) else None
        extra = {"directories"} if schema in {_SCHEMA, _SCHEMA_V2} else set()
        if schema == _SCHEMA:
            extra.add("runtime")
        if (
            not isinstance(document, dict)
            or canonical_json_bytes(document) != content
            or canonical_identity(document).uri != expected_identity
            or set(document)
            != {
                "schema",
                "project_root",
                "store_root",
                "store_node",
                "journal_node",
                "payload_directory_node",
                "intent_node",
                "reviewed_plan_identity",
                "source",
                "metadata_limits",
                "metadata",
                "mutation_authorized",
            }
            | extra
            or schema not in {_SCHEMA, _SCHEMA_V2, _SCHEMA_V1}
            or document["mutation_authorized"] is not False
            or document["project_root"] != str(root)
            or document["store_root"] != str(path.parent)
            or decode_stat_stamp(document["store_node"]) != parent_node
            or decode_stat_stamp(document["journal_node"]) != journal_node
            or decode_stat_stamp(document["intent_node"]) != intent_stamp[:3]
            or decode_stat_stamp(document["source"]["root_stamp"])[:3]
            != _node(root.lstat())
        ):
            raise ValueError("Layout recovery intent identity or custody differs")
        ContentIdentity.parse_uri(document["reviewed_plan_identity"])
        if schema == _SCHEMA:
            _validate_runtime_observations(root, document["runtime"])
        policy = _limits(RetainedProjectLimits.from_dict(document["metadata_limits"]))
        entries = document["metadata"]
        if not isinstance(entries, list) or not 1 <= len(entries) <= policy.max_entries:
            raise ValueError("Layout recovery metadata count exceeds its bound")
        if _names(descriptor, 2) != {"intent.json", "files"}:
            raise ValueError("Layout recovery journal has foreign entries")
        payload_descriptor = _open_directory(descriptor, "files")
        stack.callback(os.close, payload_descriptor)
        if _node(os.fstat(payload_descriptor)) != decode_stat_stamp(
            document["payload_directory_node"]
        ):
            raise ValueError("Layout recovery payload directory changed")
        total, names, destinations, observed = 0, set(), [], []
        for index, entry in enumerate(entries):
            if (
                not isinstance(entry, dict)
                or set(entry)
                != {"path", "payload", "size", "sha256", "mode", "physical"}
                or entry["payload"] != f"f{index:06d}"
            ):
                raise ValueError("Layout recovery metadata entry is invalid")
            _metadata_path(entry["path"])
            destinations.append(entry["path"])
            names.add(entry["payload"])
            raw, physical = _read_file(
                payload_descriptor, entry["payload"], policy.max_file_bytes
            )
            observed.append((entry["payload"], physical, entry["sha256"]))
            total += len(raw)
            if (
                total > policy.max_total_bytes
                or len(raw) != entry["size"]
                or hashlib.sha256(raw).hexdigest() != entry["sha256"]
                or physical != decode_stat_stamp(entry["physical"])
                or stat.S_IMODE(physical[2]) != entry["mode"]
            ):
                raise ValueError("Layout recovery metadata bytes or custody changed")
        if (
            destinations != sorted(set(destinations))
            or _names(payload_descriptor, policy.max_entries) != names
        ):
            raise ValueError("Layout recovery metadata membership changed")
        _validate_metadata_destinations(destinations)
        if schema in {_SCHEMA, _SCHEMA_V2} and document[
            "directories"
        ] != _planned_directories(
            (name for name, _mode in document["source"]["original_directory_geometry"]),
            destinations,
        ):
            raise ValueError("Layout recovery directory intent differs")
        closing, closing_stamp = _read_file(descriptor, "intent.json", _RECORD_BYTES)
        if closing != content or closing_stamp != intent_stamp:
            raise ValueError("Layout recovery intent changed during observation")
        for name, physical, digest in observed:
            raw, closing_physical = _read_file(
                payload_descriptor, name, policy.max_file_bytes
            )
            if (
                closing_physical != physical
                or hashlib.sha256(raw).hexdigest() != digest
            ):
                raise ValueError("Layout recovery payload changed during observation")
        if _names(descriptor, 2) != {"intent.json", "files"}:
            raise ValueError("Layout recovery journal membership changed")
        if _node(
            os.stat("files", dir_fd=descriptor, follow_symlinks=False)
        ) != decode_stat_stamp(document["payload_directory_node"]):
            raise ValueError(
                "Layout recovery payload directory changed during observation"
            )
        if (
            _private_directory(path.parent) != parent_node
            or _private_directory(path) != journal_node
            or _node(root.lstat())
            != decode_stat_stamp(document["source"]["root_stamp"])[:3]
        ):
            raise ValueError("Layout recovery directory changed during observation")
        access.directory(())
    return StoredLayoutRecoveryIntent(path, expected_identity, content)
