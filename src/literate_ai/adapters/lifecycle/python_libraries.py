"""Artifact-local native imports for exact generic Python library bindings."""

from __future__ import annotations

import hashlib
import json
import keyword
import os
import re
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import path_is_link_or_reparse, require_safe_directory
from literate_ai.adapters.action_build_limits import (
    MAX_BUILD_ARCHIVE_BYTES,
    MAX_BUILD_ARCHIVE_FILES,
)
from literate_ai.adapters.directory_artifacts import (
    DirectoryExportFile,
    read_directory_export,
)
from literate_ai.application.library_artifacts import python_library_managed_properties
from literate_ai.contracts import (
    ArtifactExport,
    BlobRef,
    ComponentCommandContract,
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
    component_bom_ref,
)
from literate_ai.contracts.executable_components.commands import (
    LibraryConsumerBinding,
    LibraryImportSurface,
)
from literate_ai.contracts.paths import canonical_relative_posix_path
from literate_ai.contracts.sbom import (
    LITERATE_COMPONENT_REVISION_PROPERTY,
    LITERATE_LIBRARY_IMPORT_SURFACE_PROPERTY,
    LITERATE_PYTHON_TOP_LEVEL_IMPORT_PROPERTY,
)

SCHEMA = "literate-ai/python-library-imports@1"
MANIFEST_SCHEMA = "literate-ai/python-library-imports-manifest@1"
IMPORTS_ROOT_DIR = ".litai-python-imports"
IMPORTS_SITE_DIR = "site"
IMPORTS_MANIFEST_FILE = "manifest.json"
_MAX_MANIFEST_BYTES = 4 * 1024 * 1024
_RESERVED_MODULES = frozenset({"builtins", "main", "site", "tests", "__main__"})


def _normalized_alias(value: str) -> str:
    return re.sub(r"[-_.]+", "-", value.casefold())


def _is_valid_python_identifier(value: object) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 128
        and value.isascii()
        and value.isidentifier()
        and not keyword.iskeyword(value)
    )


def _top_level_site_name(relative_path: str) -> str:
    parts = canonical_relative_posix_path(
        relative_path, label="Python provider site file"
    ).parts
    first = parts[0]
    if len(parts) == 1:
        if not first.endswith(".py"):
            raise ValueError("Python top-level site file must be a .py module")
        name = first[:-3]
    else:
        name = first
    if not _is_valid_python_identifier(name):
        raise ValueError("Python provider site namespace is invalid")
    return name


def _extract_provider_site_files(
    name: str,
    files: tuple[DirectoryExportFile, ...],
    *,
    stdlib_modules: frozenset[str],
) -> tuple[DirectoryExportFile, ...]:
    """Extract only the provider's own package and verified transitive closure."""

    package_prefix = f"source/{name}/"
    module_path = f"source/{name}.py"
    own_package_files = [f for f in files if f.path.startswith(package_prefix)]
    own_module_files = [f for f in files if f.path == module_path]
    if own_package_files and own_module_files:
        raise ValueError("Python provider defines both package directory and module")
    own_raw = own_package_files or own_module_files
    if not own_raw:
        raise ValueError("Python provider package is absent from sealed bytes")

    site_files: dict[str, DirectoryExportFile] = {}
    for item in own_raw:
        rel = item.path.removeprefix("source/")
        parts = canonical_relative_posix_path(
            rel, label="Python provider package file"
        ).parts
        if "__pycache__" in parts or rel.endswith((".pyc", ".pyo")):
            raise ValueError("Python provider package contains bytecode artifacts")
        site_files[rel] = DirectoryExportFile(rel, item.content, item.mode)

    imports_prefix = f"{IMPORTS_ROOT_DIR}/"
    nested_files = {
        f.path.removeprefix(imports_prefix): f
        for f in files
        if f.path.startswith(imports_prefix)
    }
    if nested_files:
        manifest_entry = nested_files.get(IMPORTS_MANIFEST_FILE)
        if manifest_entry is None or len(manifest_entry.content) > _MAX_MANIFEST_BYTES:
            raise ValueError("transitive Python provider imports lack valid manifest")
        try:
            manifest = json.loads(manifest_entry.content.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("transitive Python provider manifest is invalid") from exc
        if (
            not isinstance(manifest, dict)
            or manifest.get("schema") != MANIFEST_SCHEMA
            or canonical_json_bytes(manifest) != manifest_entry.content
            or not isinstance(manifest.get("files"), dict)
        ):
            raise ValueError("transitive Python provider manifest is malformed")
        expected_manifest_files = manifest["files"]
        site_prefix = f"{IMPORTS_SITE_DIR}/"
        observed_nested: dict[str, DirectoryExportFile] = {}
        for nested_rel, item in nested_files.items():
            if nested_rel == IMPORTS_MANIFEST_FILE:
                continue
            if not nested_rel.startswith(site_prefix):
                raise ValueError("transitive Python provider has foreign imports file")
            rel = nested_rel.removeprefix(site_prefix)
            parts = canonical_relative_posix_path(
                rel, label="transitive Python provider file"
            ).parts
            if "__pycache__" in parts or rel.endswith((".pyc", ".pyo")):
                raise ValueError("transitive Python provider contains bytecode")
            top = _top_level_site_name(rel)
            if (
                top in stdlib_modules
                or top in _RESERVED_MODULES
                or top.casefold() == name.casefold()
            ):
                raise ValueError("transitive Python provider package name is unsafe")
            observed_nested[rel] = DirectoryExportFile(rel, item.content, item.mode)
        if set(observed_nested) != set(expected_manifest_files):
            raise ValueError("transitive Python provider manifest file set differs")
        for rel, item in observed_nested.items():
            meta = expected_manifest_files.get(rel)
            if (
                not isinstance(meta, dict)
                or meta.get("mode") != item.mode
                or meta.get("size") != len(item.content)
                or meta.get("sha256") != hashlib.sha256(item.content).hexdigest()
            ):
                raise ValueError("transitive Python provider file digest differs")
            site_files[rel] = item

    return tuple(site_files[path] for path in sorted(site_files))


@dataclass(frozen=True, slots=True)
class PythonLibraryPackage:
    name: str
    provider: ArtifactExport
    surface: LibraryImportSurface
    bindings: tuple[LibraryConsumerBinding, ...]
    site_files: tuple[DirectoryExportFile, ...]
    module_paths: tuple[tuple[str, str], ...]

    @property
    def surface_identity(self) -> ContentIdentity:
        return self.surface.identity


@dataclass(frozen=True, slots=True)
class PythonLibraryImports:
    consumer: ContentIdentity
    packages: tuple[PythonLibraryPackage, ...]
    stdlib_modules: tuple[str, ...]

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(
            {
                "schema": SCHEMA,
                "consumer": self.consumer.to_dict(),
                "stdlib_modules": list(self.stdlib_modules),
                "packages": [
                    {
                        "name": p.name,
                        "artifact": p.provider.identity.to_dict(),
                        "surface": p.surface_identity.to_dict(),
                        "bindings": [b.to_dict() for b in p.bindings],
                        "module_paths": dict(p.module_paths),
                        "site_files": [
                            {
                                "path": f.path,
                                "mode": f.mode,
                                "size": len(f.content),
                                "sha256": hashlib.sha256(f.content).hexdigest(),
                            }
                            for f in p.site_files
                        ],
                    }
                    for p in self.packages
                ],
            }
        )

    @property
    def managed_component_properties(self) -> dict[str, tuple[tuple[str, str], ...]]:
        return {
            component_bom_ref(p.provider.component_revision): (
                python_library_managed_properties(
                    p.provider.component_revision,
                    p.surface,
                    selected_capabilities=tuple(
                        (b.capability, b.interface_identity) for b in p.bindings
                    ),
                )
            )
            for p in self.packages
        }

    def merged_site_files(self) -> tuple[DirectoryExportFile, ...]:
        """Merge direct and diamond transitive site files with exact byte checks."""

        by_top_level: dict[str, dict[str, DirectoryExportFile]] = {}
        for package in self.packages:
            grouped: dict[str, dict[str, DirectoryExportFile]] = {}
            for item in package.site_files:
                top = _top_level_site_name(item.path).casefold()
                grouped.setdefault(top, {})[item.path] = item
            for top, entries in grouped.items():
                existing = by_top_level.get(top)
                if existing is None:
                    by_top_level[top] = entries
                elif existing != entries:
                    raise ValueError(
                        "conflicting Python library provider files for top-level "
                        f"package {top!r}"
                    )
        merged: dict[str, DirectoryExportFile] = {}
        for entries in by_top_level.values():
            merged.update(entries)
        return tuple(merged[path] for path in sorted(merged))


def prepare_python_library_imports(
    consumer: ComponentCommandContract,
    providers: tuple[ArtifactExport, ...],
    bindings: tuple[LibraryConsumerBinding, ...],
    contracts: Mapping[str, ComponentCommandContract],
    read_blob: Callable[[BlobRef], bytes],
    *,
    stdlib_modules: frozenset[str],
) -> PythonLibraryImports:
    """Validate closed direct bindings and reopen bounded sealed provider bytes.

    The caller retains current lifecycle admission. This adapter never admits a
    provider, selects a package from an ambient checkout or authorizes execution.
    """

    if (
        not isinstance(consumer, ComponentCommandContract)
        or not isinstance(providers, tuple)
        or any(not isinstance(p, ArtifactExport) for p in providers)
        or not isinstance(bindings, tuple)
        or any(not isinstance(b, LibraryConsumerBinding) for b in bindings)
    ):
        raise ValueError("Python imports require typed current build inputs")
    if (
        not isinstance(stdlib_modules, frozenset)
        or not stdlib_modules
        or len(stdlib_modules) > 2048
        or any(
            not isinstance(n, str) or not 1 <= len(n) <= 128 or not n.isascii()
            for n in stdlib_modules
        )
    ):
        raise ValueError("Python imports require the current pinned stdlib namespace")
    exports = {p.identity.uri: p for p in providers}
    if len(exports) != len(providers):
        raise ValueError("duplicate Python provider artifact")
    grouped: dict[str, list[LibraryConsumerBinding]] = {}
    for b in bindings:
        if b.consumer_component_revision != consumer.component_revision:
            raise ValueError("foreign Python consumer binding")
        grouped.setdefault(b.artifact_identity.uri, []).append(b)
    packages: list[PythonLibraryPackage] = []
    direct_names: set[str] = set()
    direct_aliases: set[str] = set()
    total_bytes, total_entries = 0, 0
    for artifact_id, selected in sorted(grouped.items()):
        provider = exports.get(artifact_id)
        contract = contracts.get(selected[0].provider_component_revision.uri)
        if provider is None or not isinstance(contract, ComponentCommandContract):
            raise ValueError("Python provider or contract unavailable")
        surface = contract.library_import_surface
        if (
            not contract.is_library
            or surface is None
            or surface.language != "python"
            or provider.role != "library"
            or provider.component_revision != contract.component_revision
            or provider.target_identity != consumer.artifact_export.target_identity
            or provider.target_identity != contract.artifact_export.target_identity
        ):
            raise ValueError("Python provider contract differs")
        name = surface.package
        if (
            not _is_valid_python_identifier(name)
            or name in stdlib_modules
            or name in _RESERVED_MODULES
            or name.casefold() in direct_names
            or _normalized_alias(name) in direct_aliases
        ):
            raise ValueError("unsafe or ambiguous Python package name")
        direct_names.add(name.casefold())
        direct_aliases.add(_normalized_alias(name))

        requested_modules: dict[str, tuple[str, ...]] = {}
        capabilities: set[str] = set()
        for b in selected:
            if (
                b.provider_component_revision != provider.component_revision
                or b.import_surface_identity != surface.identity
                or b.target_identity != provider.target_identity
                or b.dependency_artifact_identities
                != provider.dependency_artifact_identities
                or b.capability in capabilities
            ):
                raise ValueError("Python binding differs from sealed provider")
            capability = surface.capability(b.capability)
            if b.interface_identity != capability.interface_identity:
                raise ValueError("Python public interface differs")
            capabilities.add(b.capability)
            parts = tuple(capability.module.split("."))
            if (
                not parts
                or parts[0] != name
                or any(not _is_valid_python_identifier(part) for part in parts)
                or "__pycache__" in parts
            ):
                raise ValueError("Python module leaves its declared package")
            requested_modules[capability.module] = parts

        if provider.blob.size > MAX_BUILD_ARCHIVE_BYTES - total_bytes:
            raise ValueError("Python provider imports exceed byte bound")
        content = read_blob(provider.blob)
        files = read_directory_export(
            content,
            provider.blob,
            max_bytes=MAX_BUILD_ARCHIVE_BYTES - total_bytes,
            max_entries=MAX_BUILD_ARCHIVE_FILES - total_entries,
        )
        total_bytes += len(content)
        total_entries += len(files)
        site_files = _extract_provider_site_files(
            name, files, stdlib_modules=stdlib_modules
        )
        site_paths = {f.path for f in site_files}
        module_paths: dict[str, str] = {}
        for module_name, parts in sorted(requested_modules.items()):
            py_candidate = "/".join(parts) + ".py"
            pkg_candidate = "/".join(parts) + "/__init__.py"
            if py_candidate in site_paths and pkg_candidate in site_paths:
                raise ValueError("Python provider module path is ambiguous")
            if py_candidate in site_paths:
                module_paths[module_name] = py_candidate
            elif pkg_candidate in site_paths:
                module_paths[module_name] = pkg_candidate
            else:
                raise ValueError("Python provider module is absent from sealed bytes")
        packages.append(
            PythonLibraryPackage(
                name,
                provider,
                surface,
                tuple(sorted(selected, key=lambda b: b.identity.uri)),
                site_files,
                tuple(sorted(module_paths.items())),
            )
        )
    expected = {
        p.identity.uri
        for p in providers
        if contracts.get(p.component_revision.uri) is not None
        and contracts[p.component_revision.uri].is_library
    }
    if set(grouped) != expected:
        raise ValueError("Python direct library binding coverage differs")
    imports = PythonLibraryImports(
        consumer.component_revision,
        tuple(sorted(packages, key=lambda p: p.name)),
        tuple(sorted(stdlib_modules)),
    )
    # Validate merged closure eagerly (including diamond consistency and bounds).
    merged = imports.merged_site_files()
    if (
        len(merged) > MAX_BUILD_ARCHIVE_FILES
        or sum(len(item.content) for item in merged) > MAX_BUILD_ARCHIVE_BYTES
    ):
        raise ValueError("merged Python library import closure exceeds bounds")
    return imports


def materialize_python_library_imports(
    imports: PythonLibraryImports, export: Path
) -> None:
    """Write only inside a fresh private consumer artifact; never edit providers."""

    if not isinstance(imports, PythonLibraryImports):
        raise TypeError("Python imports require the prepared typed plan")
    require_safe_directory(export)
    if not imports.packages:
        return
    merged_files = imports.merged_site_files()
    claimed_top_levels = {_top_level_site_name(item.path) for item in merged_files}
    _require_unshadowed_consumer(export, claimed_top_levels)
    root = export / IMPORTS_ROOT_DIR
    if root.exists() or path_is_link_or_reparse(root):
        raise ValueError("Python import destination already exists")
    root.mkdir()
    site_root = root / IMPORTS_SITE_DIR
    site_root.mkdir()
    for item in merged_files:
        path = site_root.joinpath(
            *canonical_relative_posix_path(
                item.path, label="Python provider file"
            ).parts
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        require_safe_directory(path.parent)
        with path.open("xb") as stream:
            stream.write(item.content)
        path.chmod(item.mode)
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "consumer": imports.consumer.uri,
        "packages": [
            {
                "name": p.name,
                "provider_revision": p.provider.component_revision.uri,
                "blob_digest": p.provider.blob.digest,
                "surface_identity": p.surface_identity.uri,
            }
            for p in imports.packages
        ],
        "files": {
            item.path: {
                "mode": item.mode,
                "size": len(item.content),
                "sha256": hashlib.sha256(item.content).hexdigest(),
            }
            for item in merged_files
        },
    }
    manifest_bytes = canonical_json_bytes(manifest)
    with (root / IMPORTS_MANIFEST_FILE).open("xb") as stream:
        stream.write(manifest_bytes)
    _require_written_provider(site_root, merged_files)
    if not verify_materialized_python_library_imports(export):
        raise ValueError("materialized Python library imports failed verification")


def verify_materialized_python_library_imports(export: Path) -> bool:
    """Verify sealed artifact-local Python provider imports, including after replay.

    Returns ``False`` when the export has no ``.litai-python-imports`` directory,
    ``True`` when the directory exists and matches its canonical manifest
    byte-for-byte, and raises ``ValueError`` on any tampering or unsafe node.
    """

    require_safe_directory(export)
    root = export / IMPORTS_ROOT_DIR
    if not root.exists() and not path_is_link_or_reparse(root):
        return False
    require_safe_directory(root)
    site_root = root / IMPORTS_SITE_DIR
    require_safe_directory(site_root)
    manifest_path = root / IMPORTS_MANIFEST_FILE
    if path_is_link_or_reparse(manifest_path):
        raise ValueError("Python imports manifest is a symlink")
    fd = os.open(manifest_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > _MAX_MANIFEST_BYTES:
            raise ValueError("Python imports manifest is not a bounded regular file")
        raw = stream.read(_MAX_MANIFEST_BYTES + 1)
        if len(raw) != before.st_size:
            raise ValueError("Python imports manifest changed during read")
        after = os.fstat(stream.fileno())
        if (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
            before.st_ctime_ns,
        ) != (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ):
            raise ValueError("Python imports manifest changed during read")
    with os.scandir(root) as entries:
        top_entries = {entry.name for entry in entries}
    if top_entries != {IMPORTS_SITE_DIR, IMPORTS_MANIFEST_FILE}:
        raise ValueError("Python imports root contains unexpected nodes")
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Python imports manifest is invalid JSON") from exc
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != MANIFEST_SCHEMA
        or canonical_json_bytes(manifest) != raw
        or not isinstance(manifest.get("files"), dict)
        or not isinstance(manifest.get("packages"), list)
        or not manifest["packages"]
    ):
        raise ValueError("Python imports manifest is malformed")
    ContentIdentity.parse_uri(manifest.get("consumer"))
    for entry in manifest["packages"]:
        if (
            not isinstance(entry, dict)
            or set(entry)
            != {"name", "provider_revision", "blob_digest", "surface_identity"}
            or not _is_valid_python_identifier(entry.get("name"))
            or not isinstance(entry.get("blob_digest"), str)
            or len(entry["blob_digest"]) != 64
        ):
            raise ValueError("Python imports manifest package entry is malformed")
        ContentIdentity.parse_uri(entry.get("provider_revision"))
        ContentIdentity.parse_uri(entry.get("surface_identity"))
    expected_files: dict[str, dict[str, object]] = manifest["files"]
    if not expected_files or len(expected_files) > MAX_BUILD_ARCHIVE_FILES:
        raise ValueError("Python imports manifest file count is invalid")

    directories: set[str] = set()
    for name in expected_files:
        parts = canonical_relative_posix_path(
            name, label="Python imports manifest file"
        ).parts
        if "__pycache__" in parts or name.endswith((".pyc", ".pyo")):
            raise ValueError("Python imports manifest names bytecode")
        _top_level_site_name(name)
        directories.update(p.as_posix() for p in Path(name).parents if str(p) != ".")

    seen: set[str] = set()
    total_bytes = 0
    pending = [site_root]
    while pending:
        directory = pending.pop()
        require_safe_directory(directory)
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                name = path.relative_to(site_root).as_posix()
                if name in seen or path_is_link_or_reparse(path):
                    raise ValueError("materialized Python provider has a foreign node")
                seen.add(name)
                if name in directories:
                    if not entry.is_dir(follow_symlinks=False):
                        raise ValueError("materialized Python directory differs")
                    pending.append(path)
                    continue
                meta = expected_files.get(name)
                if (
                    not isinstance(meta, dict)
                    or not isinstance(meta.get("size"), int)
                    or not isinstance(meta.get("mode"), int)
                    or not isinstance(meta.get("sha256"), str)
                    or not entry.is_file(follow_symlinks=False)
                ):
                    raise ValueError("materialized Python provider has a foreign file")
                expected_size = meta["size"]
                if (
                    expected_size < 0
                    or expected_size > MAX_BUILD_ARCHIVE_BYTES - total_bytes
                ):
                    raise ValueError("materialized Python provider exceeds byte bound")
                file_fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(file_fd, "rb") as stream:
                    before = os.fstat(stream.fileno())
                    if (
                        not stat.S_ISREG(before.st_mode)
                        or before.st_size != expected_size
                        or stat.S_IMODE(before.st_mode) != meta["mode"]
                    ):
                        raise ValueError(
                            "materialized Python provider metadata differs"
                        )
                    content = stream.read(expected_size + 1)
                    if (
                        len(content) != expected_size
                        or hashlib.sha256(content).hexdigest() != meta["sha256"]
                    ):
                        raise ValueError("materialized Python provider bytes differ")
                    after = os.fstat(stream.fileno())
                    if (
                        before.st_dev,
                        before.st_ino,
                        before.st_size,
                        before.st_mtime_ns,
                        before.st_ctime_ns,
                    ) != (
                        after.st_dev,
                        after.st_ino,
                        after.st_size,
                        after.st_mtime_ns,
                        after.st_ctime_ns,
                    ):
                        raise ValueError(
                            "materialized Python provider changed during read"
                        )
                total_bytes += expected_size
    if seen != set(expected_files) | directories:
        raise ValueError("materialized Python provider namespace differs")
    return True


def _require_written_provider(
    root: Path, files: tuple[DirectoryExportFile, ...]
) -> None:
    expected = {item.path: item for item in files}
    directories: set[str] = set()
    for name in expected:
        directories.update(p.as_posix() for p in Path(name).parents if str(p) != ".")
    seen: set[str] = set()
    pending = [root]
    while pending:
        directory = pending.pop()
        require_safe_directory(directory)
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                name = path.relative_to(root).as_posix()
                if name in seen or path_is_link_or_reparse(path):
                    raise ValueError("materialized Python provider has a foreign node")
                seen.add(name)
                if name in directories:
                    if not entry.is_dir(follow_symlinks=False):
                        raise ValueError("materialized Python directory differs")
                    pending.append(path)
                    continue
                item = expected.get(name)
                if item is None or not entry.is_file(follow_symlinks=False):
                    raise ValueError("materialized Python provider has a foreign file")
                fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, "rb") as stream:
                    before = os.fstat(stream.fileno())
                    if (
                        not stat.S_ISREG(before.st_mode)
                        or before.st_size != len(item.content)
                        or stat.S_IMODE(before.st_mode) != item.mode
                        or stream.read(len(item.content) + 1) != item.content
                    ):
                        raise ValueError("materialized Python provider bytes differ")
                    after = os.fstat(stream.fileno())
                    if (
                        before.st_dev,
                        before.st_ino,
                        before.st_size,
                        before.st_mtime_ns,
                        before.st_ctime_ns,
                    ) != (
                        after.st_dev,
                        after.st_ino,
                        after.st_size,
                        after.st_mtime_ns,
                        after.st_ctime_ns,
                    ):
                        raise ValueError(
                            "materialized Python provider changed during read"
                        )
    if seen != set(expected) | directories:
        raise ValueError("materialized Python provider namespace differs")


def _require_unshadowed_consumer(root: Path, packages: set[str]) -> None:
    folded = {p.casefold() for p in packages}
    pending, count = [root], 0
    while pending:
        directory = pending.pop()
        require_safe_directory(directory)
        with os.scandir(directory) as entries:
            for entry in entries:
                count += 1
                path = Path(entry.path)
                if count > MAX_BUILD_ARCHIVE_FILES or path_is_link_or_reparse(path):
                    raise ValueError("Python consumer namespace is unsafe or oversized")
                if entry.name.casefold() == IMPORTS_ROOT_DIR.casefold():
                    raise ValueError(
                        "Python consumer occupies the sealed import directory"
                    )
                if entry.is_dir(follow_symlinks=False):
                    pending.append(path)
    source = root / "source"
    if source.exists() or path_is_link_or_reparse(source):
        require_safe_directory(source)
        with os.scandir(source) as entries:
            for entry in entries:
                path = Path(entry.path)
                if path_is_link_or_reparse(path):
                    raise ValueError("Python consumer source contains a symlink")
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.casefold() in folded:
                        raise ValueError(
                            "Python consumer source directory shadows sealed provider"
                        )
                elif entry.is_file(follow_symlinks=False) and entry.name.endswith(
                    ".py"
                ):
                    if entry.name[:-3].casefold() in folded:
                        raise ValueError(
                            "Python consumer source module shadows sealed provider"
                        )


def require_python_library_source_bom(
    imports: PythonLibraryImports, content: bytes
) -> None:
    """Require truthful exact managed Python provider aliases in the source BOM."""

    if not isinstance(content, bytes) or len(content) > 1048576:
        raise ValueError("Python source BOM exceeds its bound")
    document = json.loads(content)
    if not isinstance(document, dict) or not isinstance(
        document.get("components"), list
    ):
        raise ValueError("Python source BOM is invalid")
    root = document.get("metadata", {}).get("component", {}).get("bom-ref")
    edges = [
        d
        for d in document.get("dependencies", [])
        if isinstance(d, dict) and d.get("ref") == root
    ]
    if (
        not isinstance(root, str)
        or len(edges) != 1
        or not isinstance(edges[0].get("dependsOn"), list)
    ):
        raise ValueError("Python source BOM lacks its root dependency edges")
    root_depends_on = set(edges[0]["dependsOn"])
    expected_by_ref = imports.managed_component_properties
    components_by_ref: dict[str, list[dict[str, object]]] = {}
    for component in document["components"]:
        if isinstance(component, dict) and isinstance(component.get("bom-ref"), str):
            components_by_ref.setdefault(component["bom-ref"], []).append(component)

    claimed_aliases: set[str] = set()
    claimed_surfaces: set[str] = set()
    for package in imports.packages:
        expected_ref = component_bom_ref(package.provider.component_revision)
        expected_pairs = expected_by_ref[expected_ref]
        matches = components_by_ref.get(expected_ref, [])
        if len(matches) != 1 or expected_ref not in root_depends_on:
            raise ValueError(
                "Python source BOM omits exact direct managed library dependency"
            )
        props = matches[0].get("properties", [])
        if not isinstance(props, list):
            raise ValueError("Python source BOM managed component properties invalid")
        prop_pairs = [
            (item["name"], item["value"])
            for item in props
            if isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and isinstance(item.get("value"), str)
        ]
        revision_values = [
            value
            for name, value in prop_pairs
            if name == LITERATE_COMPONENT_REVISION_PROPERTY
        ]
        if revision_values != [package.provider.component_revision.uri]:
            raise ValueError(
                "Python source BOM managed component revision differs from provider"
            )
        actual_projection = tuple(
            sorted(
                (name, value)
                for name, value in prop_pairs
                if name
                in {
                    LITERATE_LIBRARY_IMPORT_SURFACE_PROPERTY,
                    LITERATE_PYTHON_TOP_LEVEL_IMPORT_PROPERTY,
                }
            )
        )
        if actual_projection != expected_pairs:
            raise ValueError(
                "Python source BOM managed import aliases differ from provider surface"
            )
        claimed_aliases.add(_normalized_alias(package.name))
        claimed_surfaces.add(package.surface_identity.uri)

    for ref, entries in components_by_ref.items():
        if ref in expected_by_ref:
            continue
        for component in entries:
            for item in component.get("properties", []):
                if not isinstance(item, dict):
                    continue
                prop_name = item.get("name")
                prop_value = item.get("value")
                if (
                    prop_name == LITERATE_LIBRARY_IMPORT_SURFACE_PROPERTY
                    and prop_value in claimed_surfaces
                ):
                    raise ValueError(
                        "Python source BOM duplicates managed library import surface"
                    )
                if (
                    prop_name == LITERATE_PYTHON_TOP_LEVEL_IMPORT_PROPERTY
                    and isinstance(prop_value, str)
                    and _normalized_alias(prop_value) in claimed_aliases
                ):
                    raise ValueError(
                        "Python source BOM has competing component for managed Python "
                        "import alias"
                    )
