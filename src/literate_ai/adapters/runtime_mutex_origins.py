"""Host-only observations of mutexes born in actual native lock callbacks.

Records are read-only provenance, not leases or recovery authority. Unknown,
partial and replaced files remain intact. Nothing is inferred from PID or time.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai._cache_lock import CacheLockError, exclusive_cache_lock
from literate_ai._filesystem import (
    encode_stat_stamp,
    ensure_safe_directory,
    require_safe_directory,
)
from literate_ai.contracts import canonical_identity, canonical_json_bytes
from literate_ai.contracts.paths import canonical_relative_posix_path
from literate_ai.projects import discover_project

from .exclusive_file import file_observation_stamp
from .retained_catalog import selected_catalog_namespace
from .retained_layout import read_retained_layout_declaration
from .user_paths import resolve_user_paths

_SCHEMA = "literate-ai/host-runtime-mutex-origin@1"
_MAX_RECORDS = 4096
_MAX_BYTES = 16384
_KEY = object()


class RuntimeMutexOriginError(ValueError):
    """A runtime node has no current creation provenance."""


def _root_node(root):
    require_safe_directory(root)
    node = root.lstat()
    return node.st_dev, node.st_ino, stat.S_IFMT(node.st_mode), node.st_uid, node.st_gid


def _birth_node(node):
    return (
        node.st_dev,
        node.st_ino,
        node.st_mode,
        node.st_nlink,
        node.st_uid,
        node.st_gid,
    )


def _bucket(root):
    identity = hashlib.sha256(
        canonical_json_bytes(
            {"root": str(root), "node": encode_stat_stamp(_root_node(root))}
        )
    ).hexdigest()
    base = Path(resolve_user_paths().runtime_mutex_origins)
    bucket = base / identity
    if bucket == root or bucket.is_relative_to(root) or root.is_relative_to(bucket):
        raise RuntimeMutexOriginError("Runtime origin state overlaps the project")
    require_safe_directory(bucket, allow_missing=True)
    return bucket


def _private_directory(path):
    require_safe_directory(path)
    node = path.lstat()
    if stat.S_IMODE(node.st_mode) != 0o700 or node.st_uid != os.getuid():
        raise RuntimeMutexOriginError("Runtime origin directory is not private")


def _read(path, maximum, *, descriptor=None):
    require_safe_directory(path.parent)
    owned = descriptor is None
    if owned:
        descriptor = os.open(
            path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        )
    try:
        before = os.fstat(descriptor)
        physical = file_observation_stamp(before)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_size > maximum
            or file_observation_stamp(path.lstat()) != physical
        ):
            raise RuntimeMutexOriginError("Runtime origin file is unsafe or redirected")
        raw = os.pread(descriptor, maximum + 1, 0)
        if (
            len(raw) != before.st_size
            or os.pread(descriptor, maximum + 1, 0) != raw
            or file_observation_stamp(os.fstat(descriptor)) != physical
            or file_observation_stamp(path.lstat()) != physical
        ):
            raise RuntimeMutexOriginError("Runtime origin file changed during read")
        return raw, physical, _birth_node(before)
    finally:
        if owned:
            os.close(descriptor)


def _supported(root, path, namespace):
    from .lifecycle_lock import project_lifecycle_lock_path

    if path == project_lifecycle_lock_path(root):
        return True
    if not namespace.admits(path.parent / "component.md"):
        return False
    if path.name in {".component.operation.write.lock", ".component.lock.write.lock"}:
        return True
    from .component_resolution_audits import _PORTABLE_TARGET

    prefix, suffix = ".component.resolution-audit.", ".json.write.lock"
    return (
        path.name.startswith(prefix)
        and path.name.endswith(suffix)
        and _PORTABLE_TARGET.fullmatch(path.name[len(prefix) : -len(suffix)])
        is not None
    )


def _record_name(relative):
    return hashlib.sha256(relative.encode("utf-8")).hexdigest() + ".json"


def _document(root, path, physical, record_node):
    return {
        "schema": _SCHEMA,
        "project_root": str(root),
        "root_node": encode_stat_stamp(_root_node(root)),
        "mutex_relative_path": path.relative_to(root).as_posix(),
        "mutex_node": encode_stat_stamp(physical),
        "mutex_sha256": hashlib.sha256(b"\0").hexdigest(),
        "record_node": encode_stat_stamp(record_node),
        "mutation_authorized": False,
    }


def _record(root, record_path, namespace):
    raw, physical, node = _read(record_path, _MAX_BYTES)
    if stat.S_IMODE(node[2]) != 0o600:
        raise RuntimeMutexOriginError("Runtime origin record is not private")
    try:
        value = json.loads(raw)
        relative = value["mutex_relative_path"]
        parts = canonical_relative_posix_path(relative, label="runtime mutex")
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeMutexOriginError(
            "Runtime origin record is incomplete or invalid"
        ) from exc
    path = root.joinpath(*parts.parts)
    if record_path.name != _record_name(relative) or not _supported(
        root, path, namespace
    ):
        raise RuntimeMutexOriginError("Runtime origin names an unsupported mutex")
    mutex_raw, mutex_node, _ = _read(path, 1)
    if (
        mutex_raw != b"\0"
        or canonical_json_bytes(_document(root, path, mutex_node, node)) + b"\n" != raw
    ):
        raise RuntimeMutexOriginError("Runtime origin record or mutex was replaced")
    return relative, mutex_node, physical, hashlib.sha256(raw).hexdigest()


def _record_names(directory):
    with os.scandir(directory) as stream:
        names = []
        for entry in stream:
            if len(names) >= _MAX_RECORDS:
                raise RuntimeMutexOriginError(
                    "Runtime origin record count exceeds its bound"
                )
            if len(entry.name) != 69 or not entry.name.endswith(".json"):
                raise RuntimeMutexOriginError(
                    "Runtime origin directory has foreign entries"
                )
            names.append(entry.name)
    return tuple(sorted(names))


def _records(root, namespace):
    bucket = _bucket(root)
    directory = bucket / "records"
    if not os.path.lexists(directory):
        return ()
    _private_directory(bucket)
    _private_directory(directory)
    opening = _birth_node(directory.lstat())
    names = _record_names(directory)
    result = tuple(_record(root, directory / name, namespace) for name in sorted(names))
    if _record_names(directory) != names or _birth_node(directory.lstat()) != opening:
        raise RuntimeMutexOriginError(
            "Runtime origin membership changed during capture"
        )
    namespace.require_current()
    return result


@dataclass(frozen=True, init=False)
class HostMutexOrigins:
    root: Path
    records: tuple

    def __init__(self, key, root, records):
        if key is not _KEY:
            raise TypeError("Host mutex origins require current filesystem observation")
        object.__setattr__(self, "root", root)
        object.__setattr__(self, "records", records)

    def __reduce__(self):
        raise TypeError("Host mutex origins require fresh host read-back")

    @property
    def identity(self):
        return canonical_identity(
            {
                "schema": "literate-ai/host-mutex-observation@1",
                "project_root": str(self.root),
                "records": [
                    (name, encode_stat_stamp(mutex), encode_stat_stamp(record), digest)
                    for name, mutex, record, digest in self.records
                ],
            }
        ).uri

    def current_paths(self, root):
        if Path(root) != self.root:
            raise RuntimeMutexOriginError("Host mutex origins name another project")
        namespace = selected_catalog_namespace(self.root)
        if namespace is None or _records(self.root, namespace) != self.records:
            raise RuntimeMutexOriginError("Host mutex provenance changed")
        return frozenset(row[0] for row in self.records)


def read_host_mutex_origins(root):
    root = Path(root).absolute()
    if os.name == "nt":
        return None
    declaration = read_retained_layout_declaration(root)
    if (
        declaration is None
        or declaration.implementation_directory != "."
        or ".literate/initial-retained-source.json"
        not in declaration.framework_owned_paths
    ):
        return None
    namespace = selected_catalog_namespace(root)
    records = _records(root, namespace)
    return HostMutexOrigins(_KEY, root, records) if records else None


def _synchronize_ancestry(path):
    for current in (path, *path.parents):
        descriptor = os.open(current, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _write_record(descriptor, content):
    pending = memoryview(content)
    while pending:
        count = os.write(descriptor, pending)
        if count <= 0:
            raise OSError("Runtime origin record write made no progress")
        pending = pending[count:]


def runtime_mutex_creation_callback(root, path):
    """Only supported owners pass this callback to the native lock primitive."""
    root, path = Path(root).absolute(), Path(path).absolute()
    if os.name == "nt" or not path.is_relative_to(root):
        return None
    declaration = read_retained_layout_declaration(root)
    if (
        declaration is None
        or declaration.implementation_directory != "."
        or ".literate/initial-retained-source.json"
        not in declaration.framework_owned_paths
    ):
        return None
    namespace = selected_catalog_namespace(root)
    if not _supported(root, path, namespace):
        return None
    root_node = _root_node(root)

    def observed(descriptor, created):
        try:
            namespace.require_current()
            if _root_node(root) != root_node:
                raise RuntimeMutexOriginError("Runtime project root was replaced")
            relative = path.relative_to(root).as_posix()
            bucket = _bucket(root)
            record_path = bucket / "records" / _record_name(relative)
            if not created:
                if record_path.exists() or record_path.is_symlink():
                    _private_directory(bucket)
                    _private_directory(bucket / "records")
                    _record(root, record_path, namespace)
                namespace.require_current()
                return
            raw, physical, _ = _read(path, 1, descriptor=descriptor)
            if raw != b"\0":
                raise RuntimeMutexOriginError("New mutex has foreign content")
            os.fsync(descriptor)
            _synchronize_ancestry(path.parent)
            ensure_safe_directory(bucket / "records", mode=0o700)
            _private_directory(bucket)
            _private_directory(bucket / "records")
            with exclusive_cache_lock(bucket / "registry.lock"):
                records = _records(root, namespace)
                if len(records) >= _MAX_RECORDS:
                    raise RuntimeMutexOriginError(
                        "Runtime origin record capacity exhausted"
                    )
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                output = os.open(record_path, flags, 0o600)
                try:
                    os.fchmod(output, 0o600)
                    content = (
                        canonical_json_bytes(
                            _document(
                                root, path, physical, _birth_node(os.fstat(output))
                            )
                        )
                        + b"\n"
                    )
                    if len(content) > _MAX_BYTES:
                        raise RuntimeMutexOriginError(
                            "Runtime origin record exceeds byte bound"
                        )
                    _write_record(output, content)
                    os.fsync(output)
                finally:
                    os.close(output)
                _synchronize_ancestry(record_path.parent)
                _record(root, record_path, namespace)
            if _read(path, 1, descriptor=descriptor)[1] != physical:
                raise RuntimeMutexOriginError(
                    "New mutex changed during origin publication"
                )
            if _root_node(root) != root_node:
                raise RuntimeMutexOriginError(
                    "Runtime project root changed during publication"
                )
            namespace.require_current()
        except (OSError, ValueError) as exc:
            raise CacheLockError(
                "Runtime mutex creation provenance could not be established"
            ) from exc

    return observed


def record_created_lifecycle_primary(custody):
    """Persist only the actual initial handoff's still-live creation proof."""
    from .lifecycle_lock import _LifecycleRuntimeCustody

    if type(custody) is not _LifecycleRuntimeCustody:
        raise TypeError("Live canonical lifecycle creation custody required")
    custody.require_primary_creation(custody.root)
    callback = runtime_mutex_creation_callback(custody.root, custody.lock_path)
    if callback is not None:
        callback(custody.descriptor, True)
        custody.require_primary_creation(custody.root)


@contextmanager
def component_runtime_cache_lock(component_root, path):
    project = discover_project(component_root)
    callback = (
        runtime_mutex_creation_callback(project.root, path)
        if project is not None
        else None
    )
    # An unregistered empty file may be original source. Do not let the generic
    # mutex primitive initialize its byte before the origin callback can inspect it.
    if callback is not None and os.path.lexists(path) and path.lstat().st_size == 0:
        raise CacheLockError("Unproven empty runtime mutex remains retained source")
    with exclusive_cache_lock(
        path,
        _on_locked_creation=callback,
        _preserve_existing_empty=callback is not None,
    ):
        yield
