"""Shared typed planner, materializer, packer, and verifier for Node SDK composition.

Implements accepted ADR 0073:
- One composition plan and materializer shared by generated-library packaging and
  retained-SDK build adapters.
- Version 1 admits dependency-free sealed CommonJS JavaScript providers with explicit
  declaration surfaces and composes them into dual-format (CJS/ESM) TypeScript npm SDK
  tarballs packed offline with scripts disabled.
- Optional coexistence with a separately admitted npm registry closure keeps sealed
  providers and registry packages strictly disjoint and revalidates both inventories.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import stat
import tarfile
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from literate_ai._filesystem import (
    name_or_magic_is_native_or_wasm,
    path_is_link_or_reparse,
    require_safe_directory,
)
from literate_ai.adapters.action_build_limits import (
    MAX_BUILD_ARCHIVE_BYTES,
    MAX_BUILD_ARCHIVE_FILES,
)
from literate_ai.adapters.builders._process import (
    run_bounded_process as _run_bounded_process,
)
from literate_ai.adapters.builders.javascript import (
    NodeToolchain,
    NpmToolchain,
)
from literate_ai.adapters.builders.python import BuildError, canonical_tree_digest
from literate_ai.adapters.directory_artifacts import (
    DirectoryExportFile,
    read_directory_export,
)
from literate_ai.adapters.lifecycle.javascript_libraries import (
    JavaScriptLibraryImports,
    JavaScriptLibraryPackage,
    _require_written_provider,
    require_javascript_library_source_bom,
)
from literate_ai.adapters.lifecycle.standard_npm import (
    StandardNpmLifecycleError,
    StandardNpmSourceAuthority,
    validate_npm_inventory,
)
from literate_ai.adapters.node_sdk_tools import (
    TypeScriptToolchain,
    node_sdk_tool_environment,
    probe_node_builtin_modules,
)
from literate_ai.contracts import (
    ArtifactExport,
    BlobRef,
    ComponentCommandContract,
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.contracts.executable_components.commands import LibraryConsumerBinding
from literate_ai.contracts.node_sdk_composition import (
    NODE_SDK_MATERIALIZATION_VERSION,
    NODE_SDK_PROVIDERS_DIR,
    NODE_SDK_SUPPORTED_PROVIDER_FORMAT,
    NodeSdkCompositionPlan,
    NodeSdkCompositionResult,
    NodeSdkDistributionEntry,
    NodeSdkProviderBinding,
    NodeSdkProviderSurface,
    NodeSdkPublicExport,
)
from literate_ai.contracts.paths import canonical_relative_posix_path

_MAX_PROCESS_OUTPUT_BYTES = 4 * 1024 * 1024
_MAX_METADATA_BYTES = 65536
_TS_TRIPLE_SLASH_RE = re.compile(
    r"""///\s*<reference\s+(path|types|lib)\s*=\s*["']([^"']+)["']\s*/?>"""
)
_TS_IMPORT_FROM_RE = re.compile(
    r"""\b(?:import|export)\s+(?:type\s+)?(?:[\s\S]*?\s+from\s+)?["']([^"']+)["']"""
)
_TS_DYNAMIC_IMPORT_RE = re.compile(r"""\bimport\s*\(\s*["']([^"']+)["']\s*\)""")
_JS_REQUIRE_RE = re.compile(r"""\brequire\s*\(\s*["']([^"']+)["']\s*\)""")
_BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
_WINDOWS_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
_DEPENDENCY_FIELDS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
    "bundledDependencies",
    "bundleDependencies",
)


class NodeSdkCompositionError(RuntimeError):
    """Fail-closed refusal for Node SDK composition, packing, or readback."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True, slots=True)
class PreparedNodeSdkProvider:
    binding: NodeSdkProviderBinding
    artifact: ArtifactExport
    surface: NodeSdkProviderSurface
    files: tuple[DirectoryExportFile, ...]


@dataclass(frozen=True, slots=True)
class PreparedNodeSdkComposition:
    plan: NodeSdkCompositionPlan
    source_root: Path
    source_files: tuple[tuple[str, bytes, int], ...]
    providers: tuple[PreparedNodeSdkProvider, ...]
    source_bom_bytes: bytes | None
    source_bom_identity: ContentIdentity
    registry_authority: StandardNpmSourceAuthority | None = None
    registry_dependencies: Mapping[str, str] | None = None
    registry_node_modules: Path | None = None
    registry_manifest_bytes: bytes | None = None
    registry_lockfile_bytes: bytes | None = None


def _blob_for_bytes(content: bytes, *, media_type: str) -> BlobRef:
    return BlobRef(
        hashlib.sha256(content).hexdigest(),
        len(content),
        media_type=media_type,
    )


def _content_identity(content: bytes) -> ContentIdentity:
    return ContentIdentity.parse_uri("sha256:" + hashlib.sha256(content).hexdigest())


def _strip_comments(text: str) -> str:
    without_blocks = _BLOCK_COMMENT_RE.sub(" ", text)
    return _LINE_COMMENT_RE.sub(" ", without_blocks)


def _is_host_absolute_or_url(specifier: str) -> bool:
    return (
        specifier.startswith("/")
        or specifier.startswith("\\")
        or specifier.startswith("file:")
        or bool(_WINDOWS_ABS_RE.match(specifier))
    )


def _package_name_from_bare_specifier(specifier: str) -> str:
    if specifier.startswith("@"):
        parts = specifier.split("/")
        if len(parts) < 2 or not parts[1]:
            return specifier
        return f"{parts[0]}/{parts[1]}"
    return specifier.split("/", 1)[0]


def _resolve_relative_posix(base_file: str, target: str) -> str | None:
    """Resolve relative POSIX *target* against *base_file* without escaping root."""
    base_dir = PurePosixPath(base_file).parent
    joined = PurePosixPath(base_dir, target)
    parts: list[str] = []
    for part in joined.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not parts:
                return None
            parts.pop()
            continue
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


def _extract_ts_references(
    text: str, *, file_label: str
) -> tuple[tuple[str, str], tuple[str, ...]]:
    """Return triple-slash directives and import/export specifiers."""
    directives: list[tuple[str, str]] = []
    for match in _TS_TRIPLE_SLASH_RE.finditer(text):
        directives.append((match.group(1), match.group(2)))
    code = _strip_comments(text)
    specifiers: list[str] = []
    for pattern in (_TS_IMPORT_FROM_RE, _TS_DYNAMIC_IMPORT_RE):
        for match in pattern.finditer(code):
            spec = match.group(1).strip()
            if not spec:
                raise NodeSdkCompositionError(
                    "node_sdk.declaration_invalid",
                    f"{file_label} contains an empty import specifier",
                )
            specifiers.append(spec)
    return tuple(directives), tuple(specifiers)


def _resolve_declaration_candidates(resolved: str) -> tuple[str, ...]:
    if resolved.endswith((".d.ts", ".d.cts")):
        return (resolved,)
    if resolved.endswith(".js"):
        stem = resolved[:-3]
        return (stem + ".d.ts", stem + ".d.cts")
    if resolved.endswith(".cjs"):
        return (resolved[:-4] + ".d.cts", resolved[:-4] + ".d.ts")
    if resolved.endswith(".mjs"):
        return ()
    return (
        resolved + ".d.ts",
        resolved + ".d.cts",
        resolved + "/index.d.ts",
        resolved + "/index.d.cts",
    )


def verify_provider_declaration_closure(
    package_name: str,
    files: tuple[DirectoryExportFile, ...],
    entry_declarations: tuple[str, ...],
) -> tuple[tuple[str, BlobRef], ...]:
    """Reopen and validate the complete dependency-free provider .d.ts closure."""
    by_path = {item.path: item for item in files}
    visited: dict[str, BlobRef] = {}
    pending = list(entry_declarations)

    while pending:
        current = pending.pop()
        if current in visited:
            continue
        entry = by_path.get(current)
        if entry is None:
            raise NodeSdkCompositionError(
                "node_sdk.provider_declaration_missing",
                f"provider {package_name!r} declaration {current!r} is absent from "
                "sealed bytes",
            )
        if not current.endswith((".d.ts", ".d.cts")):
            raise NodeSdkCompositionError(
                "node_sdk.provider_declaration_format",
                f"provider {package_name!r} declaration {current!r} must be .d.ts or "
                ".d.cts",
            )
        try:
            text = entry.content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise NodeSdkCompositionError(
                "node_sdk.provider_declaration_invalid",
                f"provider {package_name!r} declaration {current!r} is not UTF-8",
            ) from exc
        visited[current] = _blob_for_bytes(
            entry.content, media_type="application/typescript"
        )
        directives, specifiers = _extract_ts_references(
            text, file_label=f"{package_name}:{current}"
        )
        for kind, ref in directives:
            if kind in {"types", "lib"}:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_ambient_type_reference",
                    f"provider {package_name!r} declaration {current!r} uses "
                    f"forbidden triple-slash {kind} reference {ref!r}",
                )
            if _is_host_absolute_or_url(ref):
                raise NodeSdkCompositionError(
                    "node_sdk.provider_declaration_escape",
                    f"provider {package_name!r} declaration {current!r} references "
                    f"host-absolute path {ref!r}",
                )
            resolved = _resolve_relative_posix(current, ref)
            if resolved is None or "node_modules" in {
                p.casefold() for p in PurePosixPath(resolved).parts
            }:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_declaration_escape",
                    f"provider {package_name!r} declaration {current!r} escapes "
                    f"provider root via {ref!r}",
                )
            if resolved not in by_path:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_declaration_missing",
                    f"provider {package_name!r} declaration {current!r} references "
                    f"missing file {ref!r}",
                )
            pending.append(resolved)

        for spec in specifiers:
            if _is_host_absolute_or_url(spec):
                raise NodeSdkCompositionError(
                    "node_sdk.provider_declaration_escape",
                    f"provider {package_name!r} declaration {current!r} imports "
                    f"host-absolute specifier {spec!r}",
                )
            if not (spec.startswith("./") or spec.startswith("../")):
                raise NodeSdkCompositionError(
                    "node_sdk.provider_declaration_undeclared_import",
                    f"provider {package_name!r} declaration {current!r} imports "
                    f"external or ambient package {spec!r}",
                )
            resolved = _resolve_relative_posix(current, spec)
            if resolved is None or "node_modules" in {
                p.casefold() for p in PurePosixPath(resolved).parts
            }:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_declaration_escape",
                    f"provider {package_name!r} declaration {current!r} escapes "
                    f"provider root via {spec!r}",
                )
            candidates = _resolve_declaration_candidates(resolved)
            target = next((cand for cand in candidates if cand in by_path), None)
            if target is None:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_declaration_missing",
                    f"provider {package_name!r} declaration {current!r} imports "
                    f"missing declaration {spec!r}",
                )
            pending.append(target)

    return tuple(sorted(visited.items(), key=lambda item: item[0]))


def _validate_sealed_cjs_provider_files(
    package_name: str,
    files: tuple[DirectoryExportFile, ...],
    surface: NodeSdkProviderSurface,
) -> tuple[tuple[str, BlobRef], ...]:
    """Enforce v1 dependency-free CommonJS rules and declaration closure."""
    by_path = {item.path: item for item in files}
    for item in files:
        parts = canonical_relative_posix_path(item.path, label="provider file").parts
        if any(part.casefold() == "node_modules" for part in parts):
            raise NodeSdkCompositionError(
                "node_sdk.provider_nested_node_modules",
                f"provider {package_name!r} contains forbidden nested node_modules",
            )
        if item.path.endswith((".mjs", ".d.mts")):
            raise NodeSdkCompositionError(
                "node_sdk.provider_format_unsupported",
                f"provider {package_name!r} contains ESM file {item.path!r}; "
                "version 1 requires CommonJS providers only",
            )
        if parts[-1].casefold() == "package.json":
            if len(item.content) > _MAX_METADATA_BYTES:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_manifest_oversized",
                    f"provider {package_name!r} manifest {item.path!r} is oversized",
                )
            try:
                manifest = json.loads(item.content)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_manifest_invalid",
                    f"provider {package_name!r} manifest {item.path!r} is invalid JSON",
                ) from exc
            if not isinstance(manifest, dict):
                raise NodeSdkCompositionError(
                    "node_sdk.provider_manifest_invalid",
                    f"provider {package_name!r} manifest {item.path!r} "
                    "is not an object",
                )
            if manifest.get("type") == "module":
                raise NodeSdkCompositionError(
                    "node_sdk.provider_format_unsupported",
                    f"provider {package_name!r} declares type=module in {item.path!r}",
                )
            for dep_field in _DEPENDENCY_FIELDS:
                if manifest.get(dep_field) not in (None, {}, []):
                    raise NodeSdkCompositionError(
                        "node_sdk.provider_registry_dependency_forbidden",
                        f"provider {package_name!r} declares {dep_field} in "
                        f"{item.path!r}; version 1 requires dependency-free providers",
                    )
        if item.path.endswith((".js", ".cjs")):
            try:
                js_text = item.content.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_runtime_invalid",
                    f"provider {package_name!r} file {item.path!r} is not UTF-8",
                ) from exc
            code = _strip_comments(js_text)
            for match in _JS_REQUIRE_RE.finditer(code):
                spec = match.group(1).strip()
                if _is_host_absolute_or_url(spec):
                    raise NodeSdkCompositionError(
                        "node_sdk.provider_runtime_escape",
                        f"provider {package_name!r} file {item.path!r} requires "
                        f"host-absolute path {spec!r}",
                    )
                if spec.startswith("./") or spec.startswith("../"):
                    resolved = _resolve_relative_posix(item.path, spec)
                    if resolved is None or "node_modules" in {
                        p.casefold() for p in PurePosixPath(resolved).parts
                    }:
                        raise NodeSdkCompositionError(
                            "node_sdk.provider_runtime_escape",
                            f"provider {package_name!r} file {item.path!r} escapes "
                            f"provider root via {spec!r}",
                        )
                elif not spec.startswith("node:"):
                    # Only Node builtins may be required externally in v1; bare
                    # non-builtin requires indicate an undeclared registry dep.
                    pass

    entry_declarations: list[str] = []
    for module in surface.modules:
        if module.runtime_file not in by_path:
            raise NodeSdkCompositionError(
                "node_sdk.provider_runtime_missing",
                f"provider {package_name!r} runtime file {module.runtime_file!r} is "
                "absent from sealed bytes",
            )
        if module.declaration_file not in by_path:
            raise NodeSdkCompositionError(
                "node_sdk.provider_declaration_missing",
                f"provider {package_name!r} declaration file "
                f"{module.declaration_file!r} is absent from sealed bytes",
            )
        entry_declarations.append(module.declaration_file)
    return verify_provider_declaration_closure(
        package_name, files, tuple(entry_declarations)
    )


def _validate_provider_runtime_builtins(
    package_name: str,
    files: tuple[DirectoryExportFile, ...],
    *,
    builtin_modules: frozenset[str],
) -> None:
    """Reject provider require() calls to non-builtin external npm packages."""
    for item in files:
        if not item.path.endswith((".js", ".cjs")):
            continue
        code = _strip_comments(item.content.decode("utf-8"))
        for match in _JS_REQUIRE_RE.finditer(code):
            spec = match.group(1).strip()
            if spec.startswith("./") or spec.startswith("../"):
                continue
            bare = spec.removeprefix("node:").split("/", 1)[0]
            if bare not in builtin_modules:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_external_dependency_forbidden",
                    f"provider {package_name!r} file {item.path!r} requires "
                    f"non-builtin external package {spec!r}",
                )


def _scan_bounded_source_tree(
    source_root: Path, *, allow_root_node_modules: bool
) -> tuple[tuple[str, bytes, int], ...]:
    """Read consumer source files within cumulative byte/entry bounds, no links."""
    require_safe_directory(source_root)
    files: list[tuple[str, bytes, int]] = []
    total_bytes = 0
    total_entries = 0
    pending = [source_root]
    while pending:
        directory = pending.pop()
        require_safe_directory(directory)
        with os.scandir(directory) as entries:
            for entry in sorted(entries, key=lambda item: item.name):
                path = Path(entry.path)
                rel = path.relative_to(source_root).as_posix()
                total_entries += 1
                if total_entries > MAX_BUILD_ARCHIVE_FILES:
                    raise NodeSdkCompositionError(
                        "node_sdk.source_oversized",
                        "consumer source tree exceeds file count bound",
                    )
                if path_is_link_or_reparse(path):
                    raise NodeSdkCompositionError(
                        "node_sdk.source_link_forbidden",
                        f"consumer source contains link or reparse point {rel!r}",
                    )
                if entry.name.casefold() == ".npmrc":
                    raise NodeSdkCompositionError(
                        "node_sdk.source_npmrc_forbidden",
                        f"consumer source contains unauthorized .npmrc at {rel!r}",
                    )
                if entry.name.casefold() == "node_modules":
                    if allow_root_node_modules and directory == source_root:
                        continue
                    raise NodeSdkCompositionError(
                        "node_sdk.source_node_modules_forbidden",
                        f"consumer source contains forbidden node_modules at {rel!r}",
                    )
                if entry.is_dir(follow_symlinks=False):
                    pending.append(path)
                elif entry.is_file(follow_symlinks=False):
                    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(fd, "rb") as stream:
                        before = os.fstat(stream.fileno())
                        if not stat.S_ISREG(before.st_mode):
                            raise NodeSdkCompositionError(
                                "node_sdk.source_special_file",
                                f"consumer source {rel!r} is not a regular file",
                            )
                        if before.st_size > MAX_BUILD_ARCHIVE_BYTES - total_bytes:
                            raise NodeSdkCompositionError(
                                "node_sdk.source_oversized",
                                "consumer source tree exceeds byte bound",
                            )
                        content = stream.read(before.st_size + 1)
                        if len(content) != before.st_size:
                            raise NodeSdkCompositionError(
                                "node_sdk.source_changed",
                                f"consumer source {rel!r} changed during read",
                            )
                    mode = 0o755 if (stat.S_IMODE(before.st_mode) & 0o111) else 0o644
                    total_bytes += len(content)
                    files.append((rel, content, mode))
                else:
                    raise NodeSdkCompositionError(
                        "node_sdk.source_special_file",
                        f"consumer source {rel!r} is not a regular file or directory",
                    )
    files.sort(key=lambda item: item[0])
    return tuple(files)


def _validate_consumer_typescript_imports(
    source_files: tuple[tuple[str, bytes, int], ...],
    *,
    source_root_prefix: str,
    allowed_provider_paths: frozenset[str],
    builtin_modules: frozenset[str],
    allowed_registry_packages: frozenset[str],
    sealed_provider_names: frozenset[str],
) -> None:
    """Reject host-absolute, ambient, undeclared-subpath, or escaping TS imports."""
    for rel, content, _mode in source_files:
        if not rel.startswith(source_root_prefix) or not rel.endswith(
            (".ts", ".cts", ".mts")
        ):
            continue
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise NodeSdkCompositionError(
                "node_sdk.consumer_source_invalid",
                f"consumer TypeScript file {rel!r} is not UTF-8",
            ) from exc
        directives, specifiers = _extract_ts_references(text, file_label=rel)
        for kind, ref in directives:
            if kind in {"types", "lib"}:
                raise NodeSdkCompositionError(
                    "node_sdk.consumer_ambient_type_reference",
                    f"consumer file {rel!r} uses forbidden triple-slash {kind} "
                    f"reference {ref!r}",
                )
            if _is_host_absolute_or_url(ref):
                raise NodeSdkCompositionError(
                    "node_sdk.consumer_import_escape",
                    f"consumer file {rel!r} references host-absolute path {ref!r}",
                )
        # Logical path inside compiler projection: dist/src/<stem>
        logical_file = "dist/src/" + rel.removeprefix(source_root_prefix)
        for spec in specifiers:
            if _is_host_absolute_or_url(spec):
                raise NodeSdkCompositionError(
                    "node_sdk.consumer_import_escape",
                    f"consumer file {rel!r} imports host-absolute path {spec!r}",
                )
            if spec.startswith("./") or spec.startswith("../"):
                resolved = _resolve_relative_posix(logical_file, spec)
                if resolved is None:
                    raise NodeSdkCompositionError(
                        "node_sdk.consumer_import_escape",
                        f"consumer file {rel!r} escapes package root via {spec!r}",
                    )
                if "node_modules" in {
                    part.casefold() for part in PurePosixPath(resolved).parts
                }:
                    raise NodeSdkCompositionError(
                        "node_sdk.consumer_import_escape",
                        f"consumer file {rel!r} directly traverses node_modules "
                        f"via {spec!r}",
                    )
                if resolved.startswith(NODE_SDK_PROVIDERS_DIR + "/"):
                    if resolved not in allowed_provider_paths:
                        raise NodeSdkCompositionError(
                            "node_sdk.undeclared_provider_subpath",
                            f"consumer file {rel!r} imports undeclared provider path "
                            f"{spec!r} (resolved {resolved!r})",
                        )
                elif not resolved.startswith("dist/src/"):
                    raise NodeSdkCompositionError(
                        "node_sdk.consumer_import_escape",
                        f"consumer file {rel!r} leaves consumer source tree via "
                        f"{spec!r}",
                    )
                continue
            # Bare specifier: Node builtin or separately admitted registry dep.
            bare_root = spec.removeprefix("node:").split("/", 1)[0]
            if spec.startswith("node:") and bare_root in builtin_modules:
                continue
            if bare_root in builtin_modules:
                continue
            pkg = _package_name_from_bare_specifier(spec)
            if pkg.casefold() in sealed_provider_names:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_bare_import_forbidden",
                    f"consumer file {rel!r} imports sealed provider {pkg!r} via "
                    "bare specifier instead of its declared artifact-relative path",
                )
            if pkg in allowed_registry_packages:
                continue
            raise NodeSdkCompositionError(
                "node_sdk.undeclared_external_import",
                f"consumer file {rel!r} imports undeclared external package {spec!r}",
            )


def verify_sdk_declaration_closure(
    package_files: Mapping[str, bytes],
    *,
    entry_declarations: tuple[str, ...],
    allowed_provider_declarations: frozenset[str],
    allowed_registry_packages: frozenset[str],
    sealed_provider_names: frozenset[str],
) -> tuple[str, ...]:
    """Reopen every emitted SDK .d.ts and prove zero escaping or ambient references."""
    visited: set[str] = set()
    pending = list(entry_declarations)
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        raw = package_files.get(current)
        if raw is None:
            raise NodeSdkCompositionError(
                "node_sdk.sdk_declaration_missing",
                f"emitted SDK declaration {current!r} is missing",
            )
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise NodeSdkCompositionError(
                "node_sdk.sdk_declaration_invalid",
                f"emitted SDK declaration {current!r} is not UTF-8",
            ) from exc
        visited.add(current)
        directives, specifiers = _extract_ts_references(text, file_label=current)
        for kind, ref in directives:
            if kind in {"types", "lib"}:
                raise NodeSdkCompositionError(
                    "node_sdk.sdk_ambient_type_reference",
                    f"emitted SDK declaration {current!r} contains forbidden "
                    f"triple-slash {kind} reference {ref!r}",
                )
            if _is_host_absolute_or_url(ref):
                raise NodeSdkCompositionError(
                    "node_sdk.sdk_declaration_escape",
                    f"emitted SDK declaration {current!r} references host path {ref!r}",
                )
            resolved = _resolve_relative_posix(current, ref)
            if resolved is None or resolved not in package_files:
                raise NodeSdkCompositionError(
                    "node_sdk.sdk_declaration_missing",
                    f"emitted SDK declaration {current!r} references missing {ref!r}",
                )
            pending.append(resolved)

        for spec in specifiers:
            if _is_host_absolute_or_url(spec):
                raise NodeSdkCompositionError(
                    "node_sdk.sdk_declaration_escape",
                    f"emitted SDK declaration {current!r} imports host path {spec!r}",
                )
            if spec.startswith("./") or spec.startswith("../"):
                resolved = _resolve_relative_posix(current, spec)
                if resolved is None or "node_modules" in {
                    p.casefold() for p in PurePosixPath(resolved).parts
                }:
                    raise NodeSdkCompositionError(
                        "node_sdk.sdk_declaration_escape",
                        f"emitted SDK declaration {current!r} escapes package via "
                        f"{spec!r}",
                    )
                candidates = _resolve_declaration_candidates(resolved)
                target = next(
                    (cand for cand in candidates if cand in package_files), None
                )
                if target is None:
                    raise NodeSdkCompositionError(
                        "node_sdk.sdk_declaration_missing",
                        f"emitted SDK declaration {current!r} imports missing "
                        f"declaration {spec!r}",
                    )
                if target.startswith(NODE_SDK_PROVIDERS_DIR + "/"):
                    if target not in allowed_provider_declarations:
                        raise NodeSdkCompositionError(
                            "node_sdk.sdk_undeclared_provider_type",
                            f"emitted SDK declaration {current!r} references "
                            f"undeclared provider declaration {target!r}",
                        )
                elif not target.startswith(("dist/cjs/", "dist/esm/")):
                    raise NodeSdkCompositionError(
                        "node_sdk.sdk_declaration_escape",
                        f"emitted SDK declaration {current!r} references outside "
                        f"declaration {target!r}",
                    )
                pending.append(target)
                continue
            pkg = _package_name_from_bare_specifier(spec)
            if pkg.casefold() in sealed_provider_names:
                raise NodeSdkCompositionError(
                    "node_sdk.sdk_provider_bare_type_forbidden",
                    f"emitted SDK declaration {current!r} imports sealed provider "
                    f"{pkg!r} via bare specifier",
                )
            if pkg in allowed_registry_packages:
                continue
            raise NodeSdkCompositionError(
                "node_sdk.sdk_ambient_type_import",
                f"emitted SDK declaration {current!r} imports undeclared or ambient "
                f"package {spec!r}",
            )
    return tuple(sorted(visited))


def _require_regular_tree(root: Path) -> None:
    """Verify a directory tree contains only regular files/dirs within bounds."""
    if path_is_link_or_reparse(root) or not root.is_dir():
        raise NodeSdkCompositionError(
            "node_sdk.tree_unsafe", f"directory {root} is missing or unsafe"
        )
    entries = 0
    total_bytes = 0
    for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        admitted: list[str] = []
        for name in sorted(dirs):
            path = current_path / name
            entries += 1
            if entries > MAX_BUILD_ARCHIVE_FILES:
                raise NodeSdkCompositionError(
                    "node_sdk.tree_oversized", "registry tree exceeds entry limit"
                )
            if path_is_link_or_reparse(path):
                raise NodeSdkCompositionError(
                    "node_sdk.tree_link_forbidden",
                    f"directory contains link or reparse point {path}",
                )
            admitted.append(name)
        dirs[:] = admitted
        for name in sorted(files):
            path = current_path / name
            entries += 1
            if entries > MAX_BUILD_ARCHIVE_FILES:
                raise NodeSdkCompositionError(
                    "node_sdk.tree_oversized", "registry tree exceeds entry limit"
                )
            st = os.lstat(path)
            if path_is_link_or_reparse(path) or not stat.S_ISREG(st.st_mode):
                raise NodeSdkCompositionError(
                    "node_sdk.tree_link_forbidden",
                    f"directory contains non-regular file {path}",
                )
            total_bytes += st.st_size
            if total_bytes > MAX_BUILD_ARCHIVE_BYTES:
                raise NodeSdkCompositionError(
                    "node_sdk.tree_oversized", "registry tree exceeds byte limit"
                )
            with path.open("rb") as stream:
                magic = stream.read(8)
            if name_or_magic_is_native_or_wasm(path.name, magic):
                raise NodeSdkCompositionError(
                    "node_sdk.native_payload_forbidden",
                    "registry dependency tree contains native/wasm payload "
                    f"{path.name}",
                )


def _compute_canonical_source_identity(
    source_files: tuple[tuple[str, bytes, int], ...],
) -> ContentIdentity:
    return canonical_identity(
        {
            "schema": "literate-ai/node-sdk-source-tree@1",
            "files": [
                {
                    "path": rel,
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "size": len(content),
                    "mode": mode,
                }
                for rel, content, mode in source_files
            ],
        }
    )


def prepare_node_sdk_composition(
    *,
    consumer_component_revision: ContentIdentity,
    target_identity: ContentIdentity,
    source_root: Path,
    package_name: str,
    package_version: str,
    description: str,
    license_name: str,
    exports: tuple[NodeSdkPublicExport, ...],
    providers: tuple[ArtifactExport, ...],
    bindings: tuple[LibraryConsumerBinding, ...],
    provider_contracts: Mapping[str, ComponentCommandContract],
    provider_surfaces: Mapping[str, NodeSdkProviderSurface],
    read_blob: Callable[[BlobRef], bytes],
    node_toolchain: NodeToolchain,
    typescript_toolchain: TypeScriptToolchain,
    npm_toolchain: NpmToolchain,
    source_root_prefix: str = "source/",
    source_bom_bytes: bytes | None = None,
    license_files: tuple[str, ...] = (),
    registry_authority: StandardNpmSourceAuthority | None = None,
    registry_node_modules: Path | None = None,
    registry_manifest_bytes: bytes | None = None,
    registry_lockfile_bytes: bytes | None = None,
    environment: Mapping[str, str] | None = None,
) -> PreparedNodeSdkComposition:
    """Validate all live inputs and construct one immutable NodeSdkCompositionPlan."""
    if not isinstance(consumer_component_revision, ContentIdentity) or not isinstance(
        target_identity, ContentIdentity
    ):
        raise NodeSdkCompositionError(
            "node_sdk.invalid_authority",
            "consumer revision and target identity must be ContentIdentity values",
        )
    if (
        not isinstance(node_toolchain, NodeToolchain)
        or not isinstance(typescript_toolchain, TypeScriptToolchain)
        or not isinstance(npm_toolchain, NpmToolchain)
    ):
        raise NodeSdkCompositionError(
            "node_sdk.invalid_toolchain",
            "Node, TypeScript, and npm toolchains must be typed bound instances",
        )
    if (
        typescript_toolchain.node.identity != node_toolchain.identity
        or npm_toolchain.node.identity != node_toolchain.identity
    ):
        raise NodeSdkCompositionError(
            "node_sdk.toolchain_node_mismatch",
            "TypeScript and npm toolchains must bind the same selected Node runtime",
        )
    if (
        not isinstance(providers, tuple)
        or any(not isinstance(item, ArtifactExport) for item in providers)
        or not isinstance(bindings, tuple)
        or any(not isinstance(item, LibraryConsumerBinding) for item in bindings)
    ):
        raise NodeSdkCompositionError(
            "node_sdk.invalid_provider_inputs",
            "providers and bindings must be typed tuples",
        )

    configured = dict(os.environ if environment is None else environment)
    try:
        builtin_modules = probe_node_builtin_modules(node_toolchain, configured)
    except BuildError as exc:
        raise NodeSdkCompositionError("node_sdk.node_probe_failed", str(exc)) from exc

    allow_root_nm = registry_authority is not None
    source_files = _scan_bounded_source_tree(
        source_root, allow_root_node_modules=allow_root_nm
    )
    source_map = {rel: content for rel, content, _mode in source_files}
    source_tree_identity = _compute_canonical_source_identity(source_files)

    # Ensure consumer source has TypeScript files and every declared export entry.
    ts_files = [
        rel
        for rel in source_map
        if rel.startswith(source_root_prefix)
        and rel.endswith(".ts")
        and not rel.endswith(".d.ts")
    ]
    if not ts_files:
        raise NodeSdkCompositionError(
            "node_sdk.typescript_source_missing",
            "version 1 accepts TypeScript SDK consumer source only; no .ts files found",
        )
    for export_item in exports:
        if export_item.source_entry not in source_map:
            raise NodeSdkCompositionError(
                "node_sdk.export_source_missing",
                f"declared export source entry {export_item.source_entry!r} is absent",
            )
    for lic in license_files:
        if lic not in source_map:
            raise NodeSdkCompositionError(
                "node_sdk.license_file_missing",
                f"declared license file {lic!r} is absent from consumer source",
            )

    # Validate optional separately admitted registry closure (retained SDK coexistence).
    registry_dependencies: dict[str, str] | None = None
    registry_package_names: tuple[str, ...] = ()
    registry_authority_identity: ContentIdentity | None = None
    if registry_authority is not None:
        if (
            not isinstance(registry_authority, StandardNpmSourceAuthority)
            or registry_node_modules is None
            or registry_manifest_bytes is None
            or registry_lockfile_bytes is None
        ):
            raise NodeSdkCompositionError(
                "node_sdk.registry_authority_incomplete",
                "retained registry coexistence requires complete "
                "StandardNpmSourceAuthority, manifest, lockfile, and verified "
                "node_modules",
            )
        if (
            _content_identity(registry_manifest_bytes)
            != registry_authority.manifest_identity
            or _content_identity(registry_lockfile_bytes)
            != registry_authority.lockfile_identity
        ):
            raise NodeSdkCompositionError(
                "node_sdk.registry_authority_drift",
                "registry manifest or lockfile bytes differ from admitted authority",
            )
        try:
            manifest_doc = json.loads(registry_manifest_bytes)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise NodeSdkCompositionError(
                "node_sdk.registry_manifest_invalid",
                "registry package.json is invalid JSON",
            ) from exc
        raw_deps = (
            manifest_doc.get("dependencies", {})
            if isinstance(manifest_doc, dict)
            else {}
        )
        if not isinstance(raw_deps, dict) or tuple(sorted(raw_deps)) != (
            registry_authority.root_dependencies
        ):
            raise NodeSdkCompositionError(
                "node_sdk.registry_dependencies_mismatch",
                "registry package.json dependencies differ from admitted authority",
            )
        registry_dependencies = {str(k): str(v) for k, v in sorted(raw_deps.items())}
        registry_package_names = tuple(
            sorted({item.name for item in registry_authority.packages})
        )
        registry_authority_identity = registry_authority.identity

    # Validate sealed direct providers.
    exports_by_id = {item.identity.uri: item for item in providers}
    if len(exports_by_id) != len(providers):
        raise NodeSdkCompositionError(
            "node_sdk.duplicate_provider_artifact",
            "duplicate sealed provider artifact supplied",
        )
    grouped: dict[str, list[LibraryConsumerBinding]] = {}
    for binding in bindings:
        if binding.consumer_component_revision != consumer_component_revision:
            raise NodeSdkCompositionError(
                "node_sdk.foreign_consumer_binding",
                "library binding belongs to a different consumer Component revision",
            )
        if binding.dependency_artifact_identities:
            raise NodeSdkCompositionError(
                "node_sdk.provider_dependencies_unsupported",
                "version 1 rejects sealed providers with dependency artifacts",
            )
        grouped.setdefault(binding.artifact_identity.uri, []).append(binding)

    expected_library_artifacts = {
        p.identity.uri
        for p in providers
        if provider_contracts.get(p.component_revision.uri) is not None
        and provider_contracts[p.component_revision.uri].is_library
    }
    if set(grouped) != expected_library_artifacts:
        raise NodeSdkCompositionError(
            "node_sdk.binding_coverage_mismatch",
            "direct sealed library bindings do not match the supplied "
            "library providers",
        )

    total_provider_bytes = sum(len(content) for _rel, content, _mode in source_files)
    total_provider_entries = len(source_files)
    prepared_providers: list[PreparedNodeSdkProvider] = []
    js_bom_packages: list[JavaScriptLibraryPackage] = []
    allowed_provider_paths: set[str] = set()
    sealed_provider_names: set[str] = set()

    for artifact_uri, selected in sorted(grouped.items()):
        artifact = exports_by_id.get(artifact_uri)
        if artifact is None:
            raise NodeSdkCompositionError(
                "node_sdk.provider_unavailable",
                f"sealed provider artifact {artifact_uri} is unavailable",
            )
        if artifact.dependency_artifact_identities:
            raise NodeSdkCompositionError(
                "node_sdk.provider_dependencies_unsupported",
                "version 1 rejects sealed providers with dependency artifacts",
            )
        contract = provider_contracts.get(selected[0].provider_component_revision.uri)
        if contract is None or not isinstance(contract, ComponentCommandContract):
            raise NodeSdkCompositionError(
                "node_sdk.provider_contract_unavailable",
                "sealed provider command contract is unavailable",
            )
        import_surface = contract.library_import_surface
        if (
            not contract.is_library
            or import_surface is None
            or import_surface.language != "javascript"
            or artifact.role != "library"
            or artifact.component_revision != contract.component_revision
            or artifact.target_identity != target_identity
            or artifact.target_identity != contract.artifact_export.target_identity
        ):
            raise NodeSdkCompositionError(
                "node_sdk.provider_contract_mismatch",
                "sealed provider contract or target differs from SDK plan",
            )
        provider_surface = provider_surfaces.get(artifact.component_revision.uri)
        if (
            provider_surface is None
            or not isinstance(provider_surface, NodeSdkProviderSurface)
            or provider_surface.import_surface != import_surface
            or provider_surface.module_format != NODE_SDK_SUPPORTED_PROVIDER_FORMAT
        ):
            raise NodeSdkCompositionError(
                "node_sdk.provider_declaration_surface_missing",
                f"provider {import_surface.package!r} lacks a current opt-in "
                "CommonJS declaration surface",
            )

        pkg_name = import_surface.package
        if pkg_name.casefold() in sealed_provider_names:
            raise NodeSdkCompositionError(
                "node_sdk.provider_name_collision",
                f"duplicate sealed provider package name {pkg_name!r}",
            )
        if pkg_name.casefold() in {item.casefold() for item in builtin_modules}:
            raise NodeSdkCompositionError(
                "node_sdk.provider_builtin_collision",
                f"sealed provider {pkg_name!r} shadows Node builtin module",
            )
        if pkg_name.casefold() == package_name.casefold():
            raise NodeSdkCompositionError(
                "node_sdk.provider_sdk_name_collision",
                f"sealed provider {pkg_name!r} collides with SDK package name",
            )
        if pkg_name.casefold() in {
            item.casefold() for item in registry_package_names
        } or f"@types/{pkg_name.casefold()}" in {
            item.casefold() for item in registry_package_names
        }:
            raise NodeSdkCompositionError(
                "node_sdk.provider_registry_collision",
                f"sealed provider {pkg_name!r} collides with admitted registry closure",
            )
        sealed_provider_names.add(pkg_name.casefold())

        seen_capabilities: set[str] = set()
        module_paths: list[tuple[str, str, str]] = []
        bom_exports: dict[str, str] = {}
        for binding in selected:
            if (
                binding.provider_component_revision != artifact.component_revision
                or binding.import_surface_identity != import_surface.identity
                or binding.target_identity != artifact.target_identity
                or binding.capability in seen_capabilities
            ):
                raise NodeSdkCompositionError(
                    "node_sdk.binding_mismatch",
                    f"binding for {pkg_name!r} disagrees with sealed provider",
                )
            cap = import_surface.capability(binding.capability)
            if binding.interface_identity != cap.interface_identity:
                raise NodeSdkCompositionError(
                    "node_sdk.interface_mismatch",
                    f"binding interface differs for capability {binding.capability!r}",
                )
            mod_decl = provider_surface.module_for_capability(binding.capability)
            if mod_decl.module_format != NODE_SDK_SUPPORTED_PROVIDER_FORMAT:
                raise NodeSdkCompositionError(
                    "node_sdk.provider_format_unsupported",
                    f"module {mod_decl.module!r} is not CommonJS",
                )
            seen_capabilities.add(binding.capability)
            module_paths.append(
                (mod_decl.module, mod_decl.runtime_file, mod_decl.declaration_file)
            )
            subpath = (
                "."
                if mod_decl.module == pkg_name
                else "./" + mod_decl.module[len(pkg_name) + 1 :]
            )
            bom_exports[subpath] = "./.litai-provider/" + mod_decl.runtime_file
            allowed_provider_paths.add(
                f"{NODE_SDK_PROVIDERS_DIR}/{pkg_name}/.litai-provider/"
                f"{mod_decl.runtime_file}"
            )

        if artifact.blob.size > MAX_BUILD_ARCHIVE_BYTES - total_provider_bytes:
            raise NodeSdkCompositionError(
                "node_sdk.provider_bytes_exceed_bound",
                "sealed providers exceed cumulative byte bound",
            )
        try:
            raw_archive = read_blob(artifact.blob)
            provider_files = read_directory_export(
                raw_archive,
                artifact.blob,
                max_bytes=MAX_BUILD_ARCHIVE_BYTES - total_provider_bytes,
                max_entries=MAX_BUILD_ARCHIVE_FILES - total_provider_entries,
            )
        except Exception as exc:
            raise NodeSdkCompositionError(
                "node_sdk.provider_blob_invalid",
                f"sealed provider {pkg_name!r} bytes failed custody verification: "
                f"{exc}",
            ) from exc
        total_provider_bytes += len(raw_archive)
        total_provider_entries += len(provider_files)

        declaration_closure = _validate_sealed_cjs_provider_files(
            pkg_name, provider_files, provider_surface
        )
        _validate_provider_runtime_builtins(
            pkg_name, provider_files, builtin_modules=builtin_modules
        )

        sorted_bindings = tuple(sorted(selected, key=lambda item: item.identity.uri))
        sorted_module_paths = tuple(sorted(module_paths, key=lambda item: item[0]))
        provider_binding = NodeSdkProviderBinding(
            package_name=pkg_name,
            provider_component_revision=artifact.component_revision,
            artifact_identity=artifact.identity,
            artifact_blob=artifact.blob,
            target_identity=artifact.target_identity,
            import_surface_identity=import_surface.identity,
            provider_surface_identity=provider_surface.identity,
            bindings=sorted_bindings,
            private_provider_dir=f"{NODE_SDK_PROVIDERS_DIR}/{pkg_name}",
            module_paths=sorted_module_paths,
            declaration_closure=declaration_closure,
        )
        prepared_providers.append(
            PreparedNodeSdkProvider(
                binding=provider_binding,
                artifact=artifact,
                surface=provider_surface,
                files=provider_files,
            )
        )
        js_bom_packages.append(
            JavaScriptLibraryPackage(
                name=pkg_name,
                provider=artifact,
                surface=import_surface,
                bindings=sorted_bindings,
                files=provider_files,
                exports=tuple(sorted(bom_exports.items())),
            )
        )

    prepared_providers.sort(key=lambda item: item.binding.package_name)
    js_bom_packages.sort(key=lambda item: item.name)

    # Validate consumer TypeScript source imports strictly against declared surfaces.
    _validate_consumer_typescript_imports(
        source_files,
        source_root_prefix=source_root_prefix,
        allowed_provider_paths=frozenset(allowed_provider_paths),
        builtin_modules=builtin_modules,
        allowed_registry_packages=(
            frozenset(registry_authority.root_dependencies)
            if registry_authority is not None
            else frozenset()
        ),
        sealed_provider_names=frozenset(sealed_provider_names),
    )

    # Verify consumer CycloneDX source BOM truthfully declares all sealed providers.
    if source_bom_bytes is not None:
        if js_bom_packages:
            js_imports = JavaScriptLibraryImports(
                consumer=consumer_component_revision,
                packages=tuple(js_bom_packages),
                builtin_modules=tuple(sorted(builtin_modules)),
            )
            try:
                require_javascript_library_source_bom(js_imports, source_bom_bytes)
            except (ValueError, json.JSONDecodeError) as exc:
                raise NodeSdkCompositionError(
                    "node_sdk.source_bom_mismatch",
                    f"consumer source BOM differs from exact sealed providers: {exc}",
                ) from exc
        source_bom_identity = _content_identity(source_bom_bytes)
    else:
        if js_bom_packages:
            raise NodeSdkCompositionError(
                "node_sdk.source_bom_missing",
                "consumer with sealed providers requires exact source BOM evidence",
            )
        source_bom_identity = canonical_identity(
            {"schema": "literate-ai/node-sdk-empty-source-bom@1"}
        )

    try:
        plan = NodeSdkCompositionPlan(
            consumer_component_revision=consumer_component_revision,
            consumer_source_tree_identity=source_tree_identity,
            target_identity=target_identity,
            package_name=package_name,
            package_version=package_version,
            description=description,
            license=license_name,
            node_toolchain_identity=ContentIdentity.parse_uri(node_toolchain.identity),
            typescript_toolchain_identity=typescript_toolchain.identity,
            npm_toolchain_identity=ContentIdentity.parse_uri(npm_toolchain.identity),
            node_builtin_modules=tuple(sorted(builtin_modules)),
            exports=tuple(sorted(exports, key=lambda item: item.subpath)),
            providers=tuple(item.binding for item in prepared_providers),
            registry_authority_identity=registry_authority_identity,
            registry_package_names=registry_package_names,
            license_files=tuple(sorted(license_files)),
            materialization_version=NODE_SDK_MATERIALIZATION_VERSION,
        )
    except Exception as exc:
        raise NodeSdkCompositionError(
            "node_sdk.plan_invalid", f"composition plan rejected: {exc}"
        ) from exc

    return PreparedNodeSdkComposition(
        plan=plan,
        source_root=source_root.resolve(strict=True),
        source_files=source_files,
        providers=tuple(prepared_providers),
        source_bom_bytes=source_bom_bytes,
        source_bom_identity=source_bom_identity,
        registry_authority=registry_authority,
        registry_dependencies=registry_dependencies,
        registry_node_modules=(
            None
            if registry_node_modules is None
            else registry_node_modules.resolve(strict=True)
        ),
        registry_manifest_bytes=registry_manifest_bytes,
        registry_lockfile_bytes=registry_lockfile_bytes,
    )


def _npm_pack_environment(
    base_env: Mapping[str, str], *, work_dir: Path
) -> dict[str, str]:
    npm_cache = work_dir / "npm-cache"
    npm_cache.mkdir(parents=True, exist_ok=True)
    user_cfg = work_dir / "npm-userconfig"
    global_cfg = work_dir / "npm-globalconfig"
    user_cfg.write_text("", encoding="utf-8")
    global_cfg.write_text("", encoding="utf-8")
    env = node_sdk_tool_environment(base_env)
    env.update(
        {
            "NPM_CONFIG_CACHE": str(npm_cache.resolve()),
            "NPM_CONFIG_GLOBALCONFIG": str(global_cfg.resolve()),
            "NPM_CONFIG_USERCONFIG": str(user_cfg.resolve()),
            "NPM_CONFIG_OFFLINE": "true",
            "NPM_CONFIG_IGNORE_SCRIPTS": "true",
            "NPM_CONFIG_AUDIT": "false",
            "NPM_CONFIG_FUND": "false",
            "NPM_CONFIG_UPDATE_NOTIFIER": "false",
        }
    )
    return env


def _verify_registry_inventory(
    npm_toolchain: NpmToolchain,
    authority: StandardNpmSourceAuthority,
    *,
    manifest_bytes: bytes,
    lockfile_bytes: bytes,
    node_modules: Path,
    work_dir: Path,
    environment: Mapping[str, str],
) -> ContentIdentity:
    """Validate complete registry inventory via offline npm ls + regular tree check."""
    _require_regular_tree(node_modules)
    tree_id = ContentIdentity.parse_uri(canonical_tree_digest(node_modules))
    probe_dir = work_dir / f"registry-ls-{uuid.uuid4().hex[:8]}"
    probe_dir.mkdir(parents=True)
    try:
        (probe_dir / "package.json").write_bytes(manifest_bytes)
        (probe_dir / "package-lock.json").write_bytes(lockfile_bytes)
        shutil.copytree(node_modules, probe_dir / "node_modules", symlinks=False)
        env = _npm_pack_environment(environment, work_dir=work_dir)
        npm_toolchain.require_unchanged(environment)
        result = _run_bounded_process(
            (*npm_toolchain.command, "ls", "--all", "--json"),
            cwd=probe_dir,
            environment=env,
            timeout_seconds=120,
            stdout_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
            stderr_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
            error_prefix="node_sdk.registry_inventory",
        )
        npm_toolchain.require_unchanged(environment)
        if result.returncode != 0:
            raise NodeSdkCompositionError(
                "node_sdk.registry_inventory_failed",
                "npm ls failed for retained registry closure: "
                + result.stderr.decode("utf-8", errors="replace").strip(),
            )
        try:
            validate_npm_inventory(result.stdout, authority)
        except StandardNpmLifecycleError as exc:
            raise NodeSdkCompositionError(
                "node_sdk.registry_inventory_mismatch", str(exc)
            ) from exc
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)
    return tree_id


def _build_sdk_package_json(
    plan: NodeSdkCompositionPlan,
    *,
    registry_dependencies: Mapping[str, str] | None,
) -> bytes:
    exports_map = {
        item.subpath: item.to_package_export_entry() for item in plan.exports
    }
    root_export = next(item for item in plan.exports if item.subpath == ".")
    files_list = ["dist", NODE_SDK_PROVIDERS_DIR, "literate-ai", *plan.license_files]
    document: dict[str, Any] = {
        "name": plan.package_name,
        "version": plan.package_version,
        "description": plan.description,
        "license": plan.license,
        "main": "./" + root_export.cjs_js,
        "types": "./" + root_export.cjs_types,
        "exports": exports_map,
        "files": files_list,
    }
    if registry_dependencies:
        document["dependencies"] = dict(sorted(registry_dependencies.items()))
    return canonical_json_bytes(document)


def _build_resolved_cyclonedx_bom(
    plan: NodeSdkCompositionPlan,
    *,
    cjs_compile_observation: ContentIdentity,
    esm_compile_observation: ContentIdentity,
    registry_authority: StandardNpmSourceAuthority | None,
) -> bytes:
    root_ref = f"urn:literate-ai:node-sdk:{plan.identity.digest}"
    components: list[dict[str, Any]] = []
    root_depends: list[str] = []
    dependencies_graph: list[dict[str, Any]] = []

    for provider in plan.providers:
        prov_ref = (
            f"urn:project:sealed-provider:{provider.provider_component_revision.digest}:"
            f"{provider.artifact_identity.digest}"
        )
        root_depends.append(prov_ref)
        components.append(
            {
                "type": "library",
                "bom-ref": prov_ref,
                "name": provider.package_name,
                "version": provider.provider_component_revision.uri,
                "purl": (
                    f"pkg:generic/project-library/{provider.package_name}"
                    f"@{provider.provider_component_revision.digest}"
                ),
                "hashes": [
                    {"alg": "SHA-256", "content": provider.artifact_blob.digest}
                ],
                "properties": [
                    {"name": "literate-ai:dependency-kind", "value": "sealed-library"},
                    {"name": "literate-ai:dependency-scope", "value": "runtime"},
                    {
                        "name": "project:library-provider-revision",
                        "value": provider.provider_component_revision.uri,
                    },
                    {
                        "name": "project:library-artifact-identity",
                        "value": provider.artifact_identity.uri,
                    },
                    {
                        "name": "project:library-import-surface",
                        "value": provider.import_surface_identity.uri,
                    },
                    {
                        "name": "project:library-provider-surface",
                        "value": provider.provider_surface_identity.uri,
                    },
                    {
                        "name": "project:library-target-identity",
                        "value": provider.target_identity.uri,
                    },
                ],
            }
        )
        dependencies_graph.append({"ref": prov_ref, "dependsOn": []})

    if registry_authority is not None:
        reg_refs: dict[str, str] = {}
        for pkg in registry_authority.packages:
            ref = f"pkg:npm/{pkg.name}@{pkg.version}"
            reg_refs[pkg.name] = ref
            components.append(
                {
                    "type": "library",
                    "bom-ref": ref,
                    "name": pkg.name,
                    "version": pkg.version,
                    "purl": ref,
                    "properties": [
                        {
                            "name": "literate-ai:dependency-kind",
                            "value": "npm-registry",
                        },
                        {"name": "literate-ai:dependency-scope", "value": "runtime"},
                    ],
                }
            )
        for direct in registry_authority.root_dependencies:
            root_depends.append(reg_refs[direct])
        for pkg in registry_authority.packages:
            dependencies_graph.append(
                {
                    "ref": reg_refs[pkg.name],
                    "dependsOn": sorted(reg_refs[child] for child in pkg.dependencies),
                }
            )

    bom = {
        "$schema": "http://cyclonedx.org/schema/bom-1.7.schema.json",
        "bomFormat": "CycloneDX",
        "specVersion": "1.7",
        "serialNumber": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, plan.identity.uri)}",
        "version": 1,
        "metadata": {
            "component": {
                "type": "library",
                "bom-ref": root_ref,
                "name": plan.package_name,
                "version": plan.package_version,
                "purl": f"pkg:npm/{plan.package_name}@{plan.package_version}",
                "properties": [
                    {
                        "name": "literate-ai:node-sdk-plan-identity",
                        "value": plan.identity.uri,
                    },
                    {
                        "name": "literate-ai:consumer-component-revision",
                        "value": plan.consumer_component_revision.uri,
                    },
                    {
                        "name": "literate-ai:consumer-source-tree-identity",
                        "value": plan.consumer_source_tree_identity.uri,
                    },
                    {
                        "name": "literate-ai:cjs-compile-observation",
                        "value": cjs_compile_observation.uri,
                    },
                    {
                        "name": "literate-ai:esm-compile-observation",
                        "value": esm_compile_observation.uri,
                    },
                ],
            }
        },
        "components": sorted(components, key=lambda item: item["bom-ref"]),
        "dependencies": [
            {"ref": root_ref, "dependsOn": sorted(root_depends)},
            *sorted(dependencies_graph, key=lambda item: item["ref"]),
        ],
    }
    return canonical_json_bytes(bom)


def _expected_tarball_filename(package_name: str, package_version: str) -> str:
    # Matches npm pack's deterministic filename convention for scoped & unscoped names.
    if package_name.startswith("@"):
        normalized = package_name[1:].replace("/", "-")
    else:
        normalized = package_name
    return f"{normalized}-{package_version}.tgz"


def verify_node_sdk_tarball(
    plan: NodeSdkCompositionPlan,
    result: NodeSdkCompositionResult,
    tarball_bytes: bytes,
    *,
    registry_dependencies: Mapping[str, str] | None = None,
) -> None:
    """Reopen a packed npm SDK tarball and prove exact byte/inventory/type closure."""
    if result.plan_identity != plan.identity:
        raise NodeSdkCompositionError(
            "node_sdk.result_plan_mismatch",
            "composition result binds a different plan identity",
        )
    expected_name = _expected_tarball_filename(plan.package_name, plan.package_version)
    if result.tarball_filename != expected_name:
        raise NodeSdkCompositionError(
            "node_sdk.tarball_name_mismatch",
            f"expected tarball {expected_name!r}, got {result.tarball_filename!r}",
        )
    if (
        not isinstance(tarball_bytes, bytes)
        or len(tarball_bytes) != result.tarball_blob.size
        or hashlib.sha256(tarball_bytes).hexdigest() != result.tarball_blob.digest
    ):
        raise NodeSdkCompositionError(
            "node_sdk.tarball_digest_mismatch",
            "packed tarball bytes differ from bound result blob",
        )

    expected_entries = {item.path: item for item in result.distribution_entries}
    observed_files: dict[str, bytes] = {}
    total_unpacked = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(tarball_bytes), mode="r:gz") as archive:
            members = archive.getmembers()
            if len(members) > MAX_BUILD_ARCHIVE_FILES:
                raise NodeSdkCompositionError(
                    "node_sdk.tarball_oversized",
                    "packed tarball exceeds file count bound",
                )
            for member in members:
                if member.isdir():
                    continue
                if not member.isfile() or member.issym() or member.islnk():
                    raise NodeSdkCompositionError(
                        "node_sdk.tarball_unsafe_member",
                        f"packed tarball contains non-regular member {member.name!r}",
                    )
                if not member.name.startswith("package/"):
                    raise NodeSdkCompositionError(
                        "node_sdk.tarball_unsafe_member",
                        f"packed tarball member {member.name!r} is outside package/",
                    )
                rel = member.name.removeprefix("package/")
                try:
                    canonical = canonical_relative_posix_path(
                        rel, label="tarball entry"
                    ).as_posix()
                except ValueError as exc:
                    raise NodeSdkCompositionError(
                        "node_sdk.tarball_unsafe_member",
                        f"packed tarball contains unsafe path {rel!r}",
                    ) from exc
                if canonical != rel or rel in observed_files:
                    raise NodeSdkCompositionError(
                        "node_sdk.tarball_duplicate_member",
                        f"packed tarball has non-canonical or duplicate entry {rel!r}",
                    )
                if "node_modules" in {p.casefold() for p in PurePosixPath(rel).parts}:
                    raise NodeSdkCompositionError(
                        "node_sdk.tarball_node_modules_forbidden",
                        f"packed tarball leaked node_modules entry {rel!r}",
                    )
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise NodeSdkCompositionError(
                        "node_sdk.tarball_unreadable",
                        f"packed tarball entry {rel!r} is unreadable",
                    )
                data = extracted.read(MAX_BUILD_ARCHIVE_BYTES - total_unpacked + 1)
                total_unpacked += len(data)
                if total_unpacked > MAX_BUILD_ARCHIVE_BYTES:
                    raise NodeSdkCompositionError(
                        "node_sdk.tarball_oversized",
                        "packed tarball exceeds unpacked byte bound",
                    )
                observed_files[rel] = data
    except tarfile.TarError as exc:
        raise NodeSdkCompositionError(
            "node_sdk.tarball_corrupt", f"tarball is not a valid gzip tar: {exc}"
        ) from exc

    if set(observed_files) != set(expected_entries):
        missing = sorted(set(expected_entries) - set(observed_files))
        extra = sorted(set(observed_files) - set(expected_entries))
        raise NodeSdkCompositionError(
            "node_sdk.tarball_inventory_mismatch",
            f"packed tarball inventory differs from plan (missing={missing}, "
            f"extra={extra})",
        )

    for rel, expected in expected_entries.items():
        actual = observed_files[rel]
        if (
            len(actual) != expected.blob.size
            or hashlib.sha256(actual).hexdigest() != expected.blob.digest
        ):
            raise NodeSdkCompositionError(
                "node_sdk.tarball_entry_digest_mismatch",
                f"packed tarball entry {rel!r} bytes differ from planned distribution",
            )

    # Verify manifest, CJS/ESM boundaries, and provider boundaries directly from bytes.
    expected_pkg_json = _build_sdk_package_json(
        plan, registry_dependencies=registry_dependencies
    )
    if observed_files.get("package.json") != expected_pkg_json:
        raise NodeSdkCompositionError(
            "node_sdk.manifest_mutated",
            "packed package.json differs from planned SDK manifest",
        )
    if _blob_for_bytes(expected_pkg_json, media_type="application/json") != (
        result.package_json_blob
    ):
        raise NodeSdkCompositionError(
            "node_sdk.manifest_mutated",
            "result package_json_blob disagrees with packed package.json",
        )
    if observed_files.get("dist/cjs/package.json") != canonical_json_bytes(
        {"type": "commonjs"}
    ):
        raise NodeSdkCompositionError(
            "node_sdk.cjs_boundary_missing",
            "dist/cjs/package.json CommonJS boundary manifest drifted",
        )
    if observed_files.get("dist/esm/package.json") != canonical_json_bytes(
        {"type": "module"}
    ):
        raise NodeSdkCompositionError(
            "node_sdk.esm_boundary_missing",
            "dist/esm/package.json ESM boundary manifest drifted",
        )

    allowed_provider_decls: set[str] = set()
    for provider in plan.providers:
        boundary_path = f"{provider.private_provider_dir}/package.json"
        if observed_files.get(boundary_path) != canonical_json_bytes(
            {"private": True, "type": "commonjs"}
        ):
            raise NodeSdkCompositionError(
                "node_sdk.provider_boundary_missing",
                f"provider boundary {boundary_path!r} drifted",
            )
        for decl_rel, decl_blob in provider.declaration_closure:
            full_decl = f"{provider.private_provider_dir}/.litai-provider/{decl_rel}"
            decl_bytes = observed_files.get(full_decl)
            if (
                decl_bytes is None
                or len(decl_bytes) != decl_blob.size
                or hashlib.sha256(decl_bytes).hexdigest() != decl_blob.digest
            ):
                raise NodeSdkCompositionError(
                    "node_sdk.provider_declaration_tampered",
                    f"packed provider declaration {full_decl!r} drifted from sealed "
                    "bytes",
                )
            allowed_provider_decls.add(full_decl)

    for lic in plan.license_files:
        if lic not in observed_files:
            raise NodeSdkCompositionError(
                "node_sdk.license_omitted",
                f"declared license file {lic!r} was omitted from tarball",
            )

    entry_decls = tuple(
        path for item in plan.exports for path in (item.cjs_types, item.esm_types)
    )
    verify_sdk_declaration_closure(
        observed_files,
        entry_declarations=entry_decls,
        allowed_provider_declarations=frozenset(allowed_provider_decls),
        allowed_registry_packages=frozenset(plan.registry_package_names),
        sealed_provider_names=frozenset(
            item.package_name.casefold() for item in plan.providers
        ),
    )


def _require_live_inputs_unchanged(
    prepared: PreparedNodeSdkComposition,
    *,
    read_blob: Callable[[BlobRef], bytes],
    node_toolchain: NodeToolchain,
    typescript_toolchain: TypeScriptToolchain,
    npm_toolchain: NpmToolchain,
    environment: Mapping[str, str],
) -> None:
    try:
        node_toolchain.require_unchanged(environment)
        typescript_toolchain.require_unchanged(environment)
        npm_toolchain.require_unchanged(environment)
    except BuildError as exc:
        raise NodeSdkCompositionError(
            "node_sdk.toolchain_drifted", f"toolchain drifted: {exc}"
        ) from exc
    current_source = _scan_bounded_source_tree(
        prepared.source_root,
        allow_root_node_modules=prepared.registry_authority is not None,
    )
    if (
        _compute_canonical_source_identity(current_source)
        != prepared.plan.consumer_source_tree_identity
    ):
        raise NodeSdkCompositionError(
            "node_sdk.source_drifted",
            "consumer source tree changed during composition",
        )
    for provider in prepared.providers:
        try:
            content = read_blob(provider.artifact.blob)
            read_directory_export(
                content,
                provider.artifact.blob,
                max_bytes=MAX_BUILD_ARCHIVE_BYTES,
                max_entries=MAX_BUILD_ARCHIVE_FILES,
            )
        except Exception as exc:
            raise NodeSdkCompositionError(
                "node_sdk.provider_drifted",
                f"sealed provider {provider.binding.package_name!r} bytes changed: "
                f"{exc}",
            ) from exc


def materialize_and_pack_node_sdk(
    prepared: PreparedNodeSdkComposition,
    *,
    object_root: Path,
    read_blob: Callable[[BlobRef], bytes],
    node_toolchain: NodeToolchain,
    typescript_toolchain: TypeScriptToolchain,
    npm_toolchain: NpmToolchain,
    source_root_prefix: str = "source/",
    environment: Mapping[str, str] | None = None,
) -> tuple[NodeSdkCompositionResult, Path]:
    """Compile dual-format CJS/ESM SDK, pack offline with scripts disabled, verify."""
    if not isinstance(prepared, PreparedNodeSdkComposition):
        raise TypeError("prepared must be a PreparedNodeSdkComposition")
    configured = dict(os.environ if environment is None else environment)
    object_root = object_root.resolve()
    object_root.mkdir(parents=True, exist_ok=True)
    require_safe_directory(object_root)

    _require_live_inputs_unchanged(
        prepared,
        read_blob=read_blob,
        node_toolchain=node_toolchain,
        typescript_toolchain=typescript_toolchain,
        npm_toolchain=npm_toolchain,
        environment=configured,
    )

    plan = prepared.plan
    cache_dir = object_root / plan.identity.digest
    if cache_dir.exists():
        if path_is_link_or_reparse(cache_dir) or not cache_dir.is_dir():
            raise NodeSdkCompositionError(
                "node_sdk.cache_corrupt", "cache entry is not a safe directory"
            )
        result_file = cache_dir / "composition-result.json"
        if not result_file.is_file() or path_is_link_or_reparse(result_file):
            raise NodeSdkCompositionError(
                "node_sdk.cache_corrupt", "cached composition-result.json is missing"
            )
        try:
            cached = NodeSdkCompositionResult.from_dict(
                json.loads(result_file.read_bytes())
            )
        except Exception as exc:
            raise NodeSdkCompositionError(
                "node_sdk.cache_corrupt",
                f"cached composition-result.json is invalid: {exc}",
            ) from exc
        tarball_path = cache_dir / cached.tarball_filename
        if not tarball_path.is_file() or path_is_link_or_reparse(tarball_path):
            raise NodeSdkCompositionError(
                "node_sdk.cache_corrupt", "cached tarball is missing"
            )
        tarball_bytes = tarball_path.read_bytes()
        verify_node_sdk_tarball(
            plan,
            cached,
            tarball_bytes,
            registry_dependencies=prepared.registry_dependencies,
        )
        _require_live_inputs_unchanged(
            prepared,
            read_blob=read_blob,
            node_toolchain=node_toolchain,
            typescript_toolchain=typescript_toolchain,
            npm_toolchain=npm_toolchain,
            environment=configured,
        )
        reused = NodeSdkCompositionResult(
            plan_identity=cached.plan_identity,
            tarball_filename=cached.tarball_filename,
            tarball_blob=cached.tarball_blob,
            distribution_entries=cached.distribution_entries,
            package_json_blob=cached.package_json_blob,
            source_bom_identity=cached.source_bom_identity,
            resolved_bom_identity=cached.resolved_bom_identity,
            cjs_compile_observation=cached.cjs_compile_observation,
            esm_compile_observation=cached.esm_compile_observation,
            pack_observation=cached.pack_observation,
            cache_hit=True,
        )
        return reused, tarball_path

    staging = Path(tempfile.mkdtemp(prefix="node-sdk-stage-", dir=object_root))
    try:
        projection = staging / "projection"
        pack_stage = staging / "pack"
        pack_out = staging / "pack-out"
        work_dir = staging / "work"
        sealed_stage = staging / "sealed"
        for directory in (projection, pack_stage, pack_out, work_dir, sealed_stage):
            directory.mkdir()

        # Pre-composition registry inventory validation (retained SDK coexistence).
        pre_registry_tree_id: ContentIdentity | None = None
        if prepared.registry_authority is not None:
            assert prepared.registry_node_modules is not None
            assert prepared.registry_manifest_bytes is not None
            assert prepared.registry_lockfile_bytes is not None
            pre_registry_tree_id = _verify_registry_inventory(
                npm_toolchain,
                prepared.registry_authority,
                manifest_bytes=prepared.registry_manifest_bytes,
                lockfile_bytes=prepared.registry_lockfile_bytes,
                node_modules=prepared.registry_node_modules,
                work_dir=work_dir,
                environment=configured,
            )

        # Populate consumer source under projection/dist/src/ so relative depth matches
        # both dist/cjs/ and dist/esm/.
        src_root = projection / "dist" / "src"
        src_root.mkdir(parents=True)
        for rel, content, mode in prepared.source_files:
            if not rel.startswith(source_root_prefix):
                continue
            sub = rel.removeprefix(source_root_prefix)
            dest = src_root.joinpath(*PurePosixPath(sub).parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            require_safe_directory(dest.parent)
            with dest.open("xb") as stream:
                stream.write(content)
            dest.chmod(mode)

        # Materialize sealed providers untouched into projection/_litai_providers/<pkg>.
        providers_root = projection / NODE_SDK_PROVIDERS_DIR
        providers_root.mkdir()
        provider_boundary_bytes = canonical_json_bytes(
            {"private": True, "type": "commonjs"}
        )
        for provider in prepared.providers:
            pkg_dir = providers_root / provider.binding.package_name
            pkg_dir.mkdir()
            retained = pkg_dir / ".litai-provider"
            retained.mkdir()
            for item in provider.files:
                dest = retained.joinpath(
                    *canonical_relative_posix_path(
                        item.path, label="provider file"
                    ).parts
                )
                dest.parent.mkdir(parents=True, exist_ok=True)
                require_safe_directory(dest.parent)
                with dest.open("xb") as stream:
                    stream.write(item.content)
                dest.chmod(item.mode)
            with (pkg_dir / "package.json").open("xb") as stream:
                stream.write(provider_boundary_bytes)
            _require_written_provider(retained, provider.files)

        # Copy verified registry node_modules into projection for compilation ONLY.
        if prepared.registry_node_modules is not None:
            shutil.copytree(
                prepared.registry_node_modules,
                projection / "node_modules",
                symlinks=False,
            )

        # Compile CJS and ESM passes using exact selected TypeScript compiler.
        compile_observations: dict[str, ContentIdentity] = {}
        tool_env = node_sdk_tool_environment(configured)
        for fmt, pkg_type in (("cjs", "commonjs"), ("esm", "module")):
            out_dir = projection / "dist" / fmt
            out_dir.mkdir(parents=True, exist_ok=True)
            (src_root / "package.json").write_bytes(
                canonical_json_bytes({"type": pkg_type})
            )
            tsconfig_path = projection / f"tsconfig.{fmt}.json"
            compiler_options: dict[str, Any] = {
                "target": "ES2022",
                "module": "Node16",
                "moduleResolution": "Node16",
                "strict": True,
                "declaration": True,
                "skipLibCheck": False,
                "rootDir": "./dist/src",
                "outDir": f"./dist/{fmt}",
                "types": [],
                "typeRoots": [],
            }
            tsconfig_path.write_bytes(
                canonical_json_bytes(
                    {
                        "compilerOptions": compiler_options,
                        "include": ["./dist/src/**/*.ts"],
                    }
                )
            )
            typescript_toolchain.require_unchanged(configured)
            compiled = _run_bounded_process(
                (*typescript_toolchain.command, "-p", str(tsconfig_path)),
                cwd=projection,
                environment=tool_env,
                timeout_seconds=180,
                stdout_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
                stderr_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
                error_prefix=f"node_sdk.tsc_{fmt}",
            )
            typescript_toolchain.require_unchanged(configured)
            if compiled.returncode != 0:
                details = (
                    compiled.stdout.decode("utf-8", errors="replace").strip()
                    + "\n"
                    + compiled.stderr.decode("utf-8", errors="replace").strip()
                ).strip()
                raise NodeSdkCompositionError(
                    f"node_sdk.tsc_{fmt}_failed",
                    f"TypeScript {fmt.upper()} compilation failed: {details}",
                )
            (out_dir / "package.json").write_bytes(
                canonical_json_bytes({"type": pkg_type})
            )
            compile_observations[fmt] = canonical_identity(
                {
                    "schema": "literate-ai/node-sdk-tsc-observation@1",
                    "format": fmt,
                    "plan_identity": plan.identity.uri,
                    "typescript_toolchain_identity": (
                        typescript_toolchain.identity.uri
                    ),
                    "returncode": compiled.returncode,
                }
            )

        # Prove compilation did not alter a single provider byte.
        for provider in prepared.providers:
            retained = (
                providers_root / provider.binding.package_name / ".litai-provider"
            )
            _require_written_provider(retained, provider.files)

        # Post-composition registry inventory validation (retained SDK coexistence).
        if prepared.registry_authority is not None:
            assert prepared.registry_node_modules is not None
            assert prepared.registry_manifest_bytes is not None
            assert prepared.registry_lockfile_bytes is not None
            post_registry_tree_id = _verify_registry_inventory(
                npm_toolchain,
                prepared.registry_authority,
                manifest_bytes=prepared.registry_manifest_bytes,
                lockfile_bytes=prepared.registry_lockfile_bytes,
                node_modules=projection / "node_modules",
                work_dir=work_dir,
                environment=configured,
            )
            if post_registry_tree_id != pre_registry_tree_id:
                raise NodeSdkCompositionError(
                    "node_sdk.registry_tree_mutated",
                    "registry node_modules tree changed during SDK composition",
                )

        # Build clean packing directory with ONLY planned distribution files.
        dist_entries: dict[str, tuple[bytes, int, str]] = {}

        def _stage_pack_file(rel: str, content: bytes, mode: int, role: str) -> None:
            canonical = canonical_relative_posix_path(
                rel, label="distribution entry"
            ).as_posix()
            if canonical in dist_entries:
                raise NodeSdkCompositionError(
                    "node_sdk.distribution_collision",
                    f"duplicate distribution entry {canonical!r}",
                )
            dest = pack_stage.joinpath(*PurePosixPath(canonical).parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            require_safe_directory(dest.parent)
            with dest.open("xb") as stream:
                stream.write(content)
            dest.chmod(mode)
            dist_entries[canonical] = (content, mode, role)

        # Collect emitted dist/cjs and dist/esm files.
        for fmt in ("cjs", "esm"):
            out_dir = projection / "dist" / fmt
            for path in sorted(out_dir.rglob("*")):
                if path_is_link_or_reparse(path):
                    raise NodeSdkCompositionError(
                        "node_sdk.emitted_link_forbidden",
                        f"compiler emitted unsafe link {path}",
                    )
                if path.is_dir():
                    continue
                rel = path.relative_to(projection).as_posix()
                data = path.read_bytes()
                if rel == f"dist/{fmt}/package.json":
                    role = "boundary"
                elif rel.endswith(".d.ts"):
                    role = f"consumer-types-{fmt}"
                elif rel.endswith(".js"):
                    role = f"consumer-{fmt}"
                else:
                    raise NodeSdkCompositionError(
                        "node_sdk.unexpected_emitted_file",
                        f"unexpected compiler output {rel!r}",
                    )
                _stage_pack_file(rel, data, 0o644, role)

        # Ensure every declared public export output exists.
        for export_item in plan.exports:
            for required_path in (
                export_item.cjs_js,
                export_item.cjs_types,
                export_item.esm_js,
                export_item.esm_types,
            ):
                if required_path not in dist_entries:
                    raise NodeSdkCompositionError(
                        "node_sdk.export_output_missing",
                        f"declared SDK output {required_path!r} was not emitted",
                    )

        # Stage untouched sealed providers into pack_stage/_litai_providers/<pkg>.
        allowed_provider_decls: set[str] = set()
        for provider in prepared.providers:
            pkg_prefix = provider.binding.private_provider_dir
            _stage_pack_file(
                f"{pkg_prefix}/package.json",
                provider_boundary_bytes,
                0o644,
                "provider-boundary",
            )
            runtime_set = {rt for _m, rt, _d in provider.binding.module_paths}
            decl_set = {path for path, _b in provider.binding.declaration_closure}
            for item in provider.files:
                full_rel = f"{pkg_prefix}/.litai-provider/{item.path}"
                if item.path in runtime_set:
                    role = "provider-runtime"
                elif item.path in decl_set:
                    role = "provider-declaration"
                    allowed_provider_decls.add(full_rel)
                else:
                    role = "provider-asset"
                mode = 0o755 if (item.mode & 0o111) else 0o644
                _stage_pack_file(full_rel, item.content, mode, role)

        # Stage declared license files.
        source_map = {
            rel: (content, mode) for rel, content, mode in prepared.source_files
        }
        for lic in plan.license_files:
            content, _mode = source_map[lic]
            _stage_pack_file(lic, content, 0o644, "license")

        # Validate complete SDK declaration closure before packing.
        entry_decls = tuple(
            path for item in plan.exports for path in (item.cjs_types, item.esm_types)
        )
        verify_sdk_declaration_closure(
            {rel: data for rel, (data, _m, _r) in dist_entries.items()},
            entry_declarations=entry_decls,
            allowed_provider_declarations=frozenset(allowed_provider_decls),
            allowed_registry_packages=frozenset(plan.registry_package_names),
            sealed_provider_names=frozenset(
                item.package_name.casefold() for item in plan.providers
            ),
        )

        # Stage CycloneDX resolved BOM and provenance inside literate-ai/.
        resolved_bom_bytes = _build_resolved_cyclonedx_bom(
            plan,
            cjs_compile_observation=compile_observations["cjs"],
            esm_compile_observation=compile_observations["esm"],
            registry_authority=prepared.registry_authority,
        )
        resolved_bom_identity = _content_identity(resolved_bom_bytes)
        _stage_pack_file(
            "literate-ai/resolved.cdx.json", resolved_bom_bytes, 0o644, "provenance"
        )
        provenance_bytes = canonical_json_bytes(
            {
                "schema": "literate-ai/node-sdk-provenance@1",
                "plan_identity": plan.identity.uri,
                "consumer_component_revision": plan.consumer_component_revision.uri,
                "consumer_source_tree_identity": plan.consumer_source_tree_identity.uri,
                "source_bom_identity": prepared.source_bom_identity.uri,
                "resolved_bom_identity": resolved_bom_identity.uri,
                "cjs_compile_observation": compile_observations["cjs"].uri,
                "esm_compile_observation": compile_observations["esm"].uri,
                "providers": [
                    {
                        "package_name": item.package_name,
                        "provider_component_revision": (
                            item.provider_component_revision.uri
                        ),
                        "artifact_identity": item.artifact_identity.uri,
                        "artifact_blob": item.artifact_blob.to_dict(),
                        "import_surface_identity": item.import_surface_identity.uri,
                        "provider_surface_identity": item.provider_surface_identity.uri,
                    }
                    for item in plan.providers
                ],
            }
        )
        _stage_pack_file(
            "literate-ai/composition-provenance.json",
            provenance_bytes,
            0o644,
            "provenance",
        )

        package_json_bytes = _build_sdk_package_json(
            plan, registry_dependencies=prepared.registry_dependencies
        )
        package_json_blob = _blob_for_bytes(
            package_json_bytes, media_type="application/json"
        )
        _stage_pack_file("package.json", package_json_bytes, 0o644, "manifest")

        # Pack offline with lifecycle scripts disabled using exact npm_toolchain.
        pack_args = (
            "pack",
            "--offline",
            "--ignore-scripts",
            "--pack-destination",
            str(pack_out.resolve()),
        )
        pack_env = _npm_pack_environment(configured, work_dir=work_dir)
        npm_toolchain.require_unchanged(configured)
        packed = _run_bounded_process(
            (*npm_toolchain.command, *pack_args),
            cwd=pack_stage,
            environment=pack_env,
            timeout_seconds=180,
            stdout_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
            stderr_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
            error_prefix="node_sdk.npm_pack",
        )
        npm_toolchain.require_unchanged(configured)
        if packed.returncode != 0:
            raise NodeSdkCompositionError(
                "node_sdk.npm_pack_failed",
                "npm pack failed: "
                + packed.stderr.decode("utf-8", errors="replace").strip(),
            )
        expected_tarball = _expected_tarball_filename(
            plan.package_name, plan.package_version
        )
        produced = sorted(item.name for item in pack_out.iterdir())
        if produced != [expected_tarball]:
            raise NodeSdkCompositionError(
                "node_sdk.npm_pack_unexpected_output",
                f"npm pack produced {produced!r}, expected {[expected_tarball]!r}",
            )
        tarball_file = pack_out / expected_tarball
        if path_is_link_or_reparse(tarball_file) or not tarball_file.is_file():
            raise NodeSdkCompositionError(
                "node_sdk.npm_pack_unsafe_output",
                "packed tarball is not a regular file",
            )
        tarball_bytes = tarball_file.read_bytes()
        tarball_blob = _blob_for_bytes(tarball_bytes, media_type="application/gzip")

        distribution_entries = tuple(
            NodeSdkDistributionEntry(
                path=rel,
                blob=_blob_for_bytes(
                    data,
                    media_type=(
                        "application/json"
                        if rel.endswith(".json")
                        else "application/typescript"
                        if rel.endswith((".d.ts", ".d.cts"))
                        else "application/javascript"
                        if rel.endswith((".js", ".cjs"))
                        else "application/octet-stream"
                    ),
                ),
                mode=mode,
                role=role,
            )
            for rel, (data, mode, role) in sorted(dist_entries.items())
        )
        pack_observation = canonical_identity(
            {
                "schema": "literate-ai/node-sdk-pack-observation@1",
                "plan_identity": plan.identity.uri,
                "npm_toolchain_identity": npm_toolchain.identity,
                "arguments": list(pack_args[:3]),
                "tarball_filename": expected_tarball,
                "tarball_blob": tarball_blob.to_dict(),
            }
        )
        result = NodeSdkCompositionResult(
            plan_identity=plan.identity,
            tarball_filename=expected_tarball,
            tarball_blob=tarball_blob,
            distribution_entries=distribution_entries,
            package_json_blob=package_json_blob,
            source_bom_identity=prepared.source_bom_identity,
            resolved_bom_identity=resolved_bom_identity,
            cjs_compile_observation=compile_observations["cjs"],
            esm_compile_observation=compile_observations["esm"],
            pack_observation=pack_observation,
            cache_hit=False,
        )

        # Complete readback verification of packed tarball against planned inventory.
        verify_node_sdk_tarball(
            plan,
            result,
            tarball_bytes,
            registry_dependencies=prepared.registry_dependencies,
        )

        # Recheck current source, providers, and toolchains before sealing cache.
        _require_live_inputs_unchanged(
            prepared,
            read_blob=read_blob,
            node_toolchain=node_toolchain,
            typescript_toolchain=typescript_toolchain,
            npm_toolchain=npm_toolchain,
            environment=configured,
        )

        (sealed_stage / expected_tarball).write_bytes(tarball_bytes)
        (sealed_stage / "resolved.cdx.json").write_bytes(resolved_bom_bytes)
        (sealed_stage / "composition-result.json").write_bytes(
            canonical_json_bytes(result.to_dict())
        )
        if cache_dir.exists():
            # Another concurrent run sealed the same content-addressed directory.
            existing = cache_dir / expected_tarball
            if not existing.is_file() or existing.read_bytes() != tarball_bytes:
                raise NodeSdkCompositionError(
                    "node_sdk.cache_collision",
                    "existing cache directory has conflicting tarball bytes",
                )
        else:
            os.replace(sealed_stage, cache_dir)
        return result, cache_dir / expected_tarball
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def verify_relocated_node_sdk_consumer(
    *,
    package_name: str,
    tarball_bytes: bytes,
    node_toolchain: NodeToolchain,
    typescript_toolchain: TypeScriptToolchain,
    cjs_runtime_script: str,
    esm_runtime_script: str,
    valid_cts_source: str,
    valid_mts_source: str,
    invalid_cts_source: str,
    invalid_mts_source: str,
    registry_node_modules: Path | None = None,
    environment: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Relocate only the packed tarball into an isolated consumer and prove CJS/ESM/TS.

    Exercises real Node CJS and ESM runtime execution plus real TypeScript compilation
    of `.cts` and `.mts` consumers under both `Node16` and `NodeNext` resolution with
    isolated `types: []` and `typeRoots: []`. Invalid-type fixtures MUST fail to compile
    (preventing declarations weakened to `any` from passing acceptance).
    """
    configured = dict(os.environ if environment is None else environment)
    tool_env = node_sdk_tool_environment(configured)

    with tempfile.TemporaryDirectory(prefix="litai-node-sdk-relocated-") as tmp:
        consumer_root = Path(tmp).resolve()
        nm_root = consumer_root / "node_modules"
        nm_root.mkdir()
        if registry_node_modules is not None:
            shutil.copytree(registry_node_modules, nm_root, dirs_exist_ok=True)
        sdk_dest = nm_root.joinpath(*PurePosixPath(package_name).parts)
        sdk_dest.mkdir(parents=True)

        with tarfile.open(fileobj=io.BytesIO(tarball_bytes), mode="r:gz") as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                rel = member.name.removeprefix("package/")
                dest = sdk_dest.joinpath(
                    *canonical_relative_posix_path(rel, label="tarball member").parts
                )
                dest.parent.mkdir(parents=True, exist_ok=True)
                extracted = archive.extractfile(member)
                assert extracted is not None
                dest.write_bytes(extracted.read())

        cjs_path = consumer_root / "verify.cjs"
        esm_path = consumer_root / "verify.mjs"
        cjs_path.write_text(cjs_runtime_script, encoding="utf-8")
        esm_path.write_text(esm_runtime_script, encoding="utf-8")

        node_toolchain.require_unchanged(configured)
        cjs_run = _run_bounded_process(
            (*node_toolchain.command, str(cjs_path)),
            cwd=consumer_root,
            environment=tool_env,
            timeout_seconds=60,
            stdout_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
            stderr_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
            error_prefix="node_sdk.relocated_cjs",
        )
        if cjs_run.returncode != 0:
            raise NodeSdkCompositionError(
                "node_sdk.relocated_cjs_failed",
                "relocated CJS consumer failed: "
                + cjs_run.stderr.decode("utf-8", errors="replace").strip(),
            )
        esm_run = _run_bounded_process(
            (*node_toolchain.command, str(esm_path)),
            cwd=consumer_root,
            environment=tool_env,
            timeout_seconds=60,
            stdout_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
            stderr_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
            error_prefix="node_sdk.relocated_esm",
        )
        node_toolchain.require_unchanged(configured)
        if esm_run.returncode != 0:
            raise NodeSdkCompositionError(
                "node_sdk.relocated_esm_failed",
                "relocated ESM consumer failed: "
                + esm_run.stderr.decode("utf-8", errors="replace").strip(),
            )

        type_checks: list[dict[str, Any]] = []
        fixtures = (
            ("valid.cts", valid_cts_source, True),
            ("valid.mts", valid_mts_source, True),
            ("invalid.cts", invalid_cts_source, False),
            ("invalid.mts", invalid_mts_source, False),
        )
        for filename, content, _should_pass in fixtures:
            (consumer_root / filename).write_text(content, encoding="utf-8")

        typescript_toolchain.require_unchanged(configured)
        for module_mode in ("Node16", "NodeNext"):
            for filename, _content, should_pass in fixtures:
                cfg_path = consumer_root / f"tsconfig.{module_mode}.{filename}.json"
                cfg_path.write_bytes(
                    canonical_json_bytes(
                        {
                            "compilerOptions": {
                                "target": "ES2022",
                                "module": module_mode,
                                "moduleResolution": module_mode,
                                "strict": True,
                                "noEmit": True,
                                "types": [],
                                "typeRoots": [],
                                "skipLibCheck": False,
                            },
                            "files": [filename],
                        }
                    )
                )
                checked = _run_bounded_process(
                    (*typescript_toolchain.command, "-p", str(cfg_path)),
                    cwd=consumer_root,
                    environment=tool_env,
                    timeout_seconds=60,
                    stdout_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
                    stderr_limit_bytes=_MAX_PROCESS_OUTPUT_BYTES,
                    error_prefix=f"node_sdk.relocated_ts_{module_mode}",
                )
                if should_pass and checked.returncode != 0:
                    details = (
                        checked.stdout.decode("utf-8", errors="replace").strip()
                        + "\n"
                        + checked.stderr.decode("utf-8", errors="replace").strip()
                    ).strip()
                    raise NodeSdkCompositionError(
                        "node_sdk.relocated_ts_valid_failed",
                        f"relocated {module_mode} {filename} failed: {details}",
                    )
                if not should_pass and checked.returncode == 0:
                    raise NodeSdkCompositionError(
                        "node_sdk.relocated_ts_invalid_accepted",
                        f"relocated {module_mode} {filename} unexpectedly compiled "
                        "(possible weakened `any` declaration)",
                    )
                type_checks.append(
                    {
                        "module": module_mode,
                        "file": filename,
                        "expected_pass": should_pass,
                        "returncode": checked.returncode,
                    }
                )
        typescript_toolchain.require_unchanged(configured)

        return {
            "schema": "literate-ai/node-sdk-relocated-acceptance@1",
            "package_name": package_name,
            "cjs_stdout": cjs_run.stdout.decode("utf-8", errors="replace").strip(),
            "esm_stdout": esm_run.stdout.decode("utf-8", errors="replace").strip(),
            "type_checks": type_checks,
        }


__all__ = [
    "NodeSdkCompositionError",
    "PreparedNodeSdkComposition",
    "PreparedNodeSdkProvider",
    "materialize_and_pack_node_sdk",
    "prepare_node_sdk_composition",
    "verify_node_sdk_tarball",
    "verify_provider_declaration_closure",
    "verify_relocated_node_sdk_consumer",
    "verify_sdk_declaration_closure",
]
