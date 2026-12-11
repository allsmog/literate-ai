"""npm distribution authority and reachable package-graph observation."""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import stat
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

import semantic_version

from literate_ai._filesystem import name_or_magic_is_native_or_wasm
from literate_ai.contracts import ContentIdentity, canonical_identity

from .javascript_imports import (
    NODE_BUILTIN_MODULES,
    has_computed_dynamic_import,
    javascript_dynamic_import_specifiers,
    javascript_esm_import_specifiers,
    javascript_import_specifiers,
    javascript_package_name,
)
from .observation_common import (
    _MAX_OBSERVED_FILES,
    _file_digest,
    _normalized_observation,
    _stable_file_bytes,
)
from .types import DependencyObservationError, HostDependencyObservation

_MAX_NPM_OWNERSHIP_MANIFEST_BYTES = 1024 * 1024

_MAX_NPM_GRAPH_PACKAGES = 4_096

_MAX_NPM_GRAPH_FILES = 200_000

_MAX_NPM_GRAPH_BYTES = 2 * 1024 * 1024 * 1024

_MAX_NPM_GRAPH_MANIFEST_BYTES = 64 * 1024 * 1024

_MAX_NPM_FILE_BYTES = 256 * 1024 * 1024

_NPM_PACKAGE_NAME = re.compile(
    r"^(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*$", re.IGNORECASE
)


@dataclass(frozen=True, slots=True)
class _NpmDependencyDeclaration:
    name: str
    target_name: str
    selector: str
    kind: str
    optional: bool


@dataclass(frozen=True, slots=True)
class NpmDistributionAuthority:
    """Exact root tree and resolved package closure for one npm implementation."""

    package_root: str
    version: str
    directories: tuple[str, ...]
    files: tuple[tuple[str, int, str], ...]
    package_roots: tuple[str, ...]
    root_package_ref: str
    dependency_graph: HostDependencyObservation

    def __post_init__(self) -> None:
        root = Path(self.package_root)
        if not root.is_absolute() or str(root) != self.package_root:
            raise ValueError("npm distribution root must be one absolute host path")
        if not isinstance(self.version, str) or not self.version:
            raise ValueError("npm distribution version must be nonempty")
        if self.directories != tuple(sorted(set(self.directories))):
            raise ValueError("npm distribution directories must be sorted and unique")
        for path in self.directories:
            relative = PurePosixPath(path)
            if (
                relative.is_absolute()
                or not relative.parts
                or any(part in {"", ".", ".."} for part in relative.parts)
                or relative.as_posix() != path
            ):
                raise ValueError("npm distribution directory path must be canonical")
        file_paths = tuple(record[0] for record in self.files)
        if file_paths != tuple(sorted(set(file_paths))):
            raise ValueError("npm distribution files must be sorted and unique")
        for path, size, digest in self.files:
            relative = PurePosixPath(path)
            if (
                relative.is_absolute()
                or not relative.parts
                or any(part in {"", ".", ".."} for part in relative.parts)
                or relative.as_posix() != path
            ):
                raise ValueError("npm distribution file path must be canonical")
            if type(size) is not int or size < 0:
                raise ValueError("npm distribution file size must be nonnegative")
            if not isinstance(digest, str) or not re.fullmatch(
                r"sha256:[0-9a-f]{64}", digest
            ):
                raise ValueError("npm distribution file digest must be sha256")
        if self.package_roots != tuple(sorted(set(self.package_roots))):
            raise ValueError("npm distribution package roots must be sorted and unique")
        if self.package_root not in self.package_roots:
            raise ValueError("npm distribution roots must include the npm package")
        for path in self.package_roots:
            try:
                resolved = Path(path).resolve(strict=True)
            except OSError as exc:
                raise ValueError(
                    "npm distribution package root is unavailable"
                ) from exc
            if (
                not Path(path).is_absolute()
                or str(resolved) != path
                or not resolved.is_dir()
            ):
                raise ValueError(
                    "npm distribution package roots must be resolved directories"
                )
        if not isinstance(self.root_package_ref, str) or not self.root_package_ref:
            raise ValueError("npm distribution root package ref must be nonempty")
        if not isinstance(self.dependency_graph, HostDependencyObservation):
            raise TypeError("npm distribution dependency graph must be observed")

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(
            {
                "schema": "literate-ai/npm-distribution-authority@1",
                "package_root": self.package_root,
                "version": self.version,
                "directories": list(self.directories),
                "files": [
                    {"path": path, "size": size, "digest": digest}
                    for path, size, digest in self.files
                ],
                "package_roots": list(self.package_roots),
                "root_package_ref": self.root_package_ref,
                "dependency_graph": {
                    "components": list(self.dependency_graph.components),
                    "edges": [list(edge) for edge in self.dependency_graph.edges],
                },
            }
        )


NpmDependencyResolver = Callable[[Path, str], Path | None]
NpmLiteralDependencyResolver = Callable[
    [tuple[tuple[Path, str], ...]], Mapping[tuple[Path, str], Path | None]
]


def _npm_local_internal_import_targets(
    manifest: Mapping[str, object], specifier: str
) -> tuple[str, ...]:
    """Return every local target for one exact package ``imports`` key."""

    imports = manifest.get("imports")
    if not isinstance(imports, Mapping) or specifier not in imports:
        return ()
    targets: set[str] = set()
    valid = True

    def collect(value: object) -> None:
        nonlocal valid
        if isinstance(value, str):
            if not value.startswith("./"):
                valid = False
            else:
                targets.add(value)
        elif isinstance(value, Mapping):
            for nested in value.values():
                collect(nested)
        elif isinstance(value, list):
            for nested in value:
                collect(nested)
        else:
            valid = False

    collect(imports[specifier])
    return tuple(sorted(targets)) if valid and targets else ()


def _npm_entrypoint_specifiers(manifest: Mapping[str, object]) -> tuple[str, ...]:
    values: set[str] = {"index.js"}

    def collect(value: object) -> None:
        if isinstance(value, str):
            values.add(value)
        elif isinstance(value, Mapping):
            for nested in value.values():
                collect(nested)
        elif isinstance(value, list):
            for nested in value:
                collect(nested)

    collect(manifest.get("main"))
    exports = manifest.get("exports")
    if isinstance(exports, Mapping) and any(
        isinstance(key, str) and key.startswith(".") for key in exports
    ):
        collect(exports.get("."))
    else:
        collect(exports)
    collect(manifest.get("bin"))
    imports = manifest.get("imports")
    if isinstance(imports, Mapping):
        for key in imports:
            if isinstance(key, str):
                values.update(_npm_local_internal_import_targets(manifest, key))
    return tuple(sorted(values))


def _npm_runtime_javascript_sources(
    package_root: Path,
    manifest: Mapping[str, object],
    sources: Mapping[Path, str],
) -> frozenset[Path]:
    """Conservatively follow literal relative imports from public entrypoints."""

    by_relative = {path.relative_to(package_root).as_posix(): path for path in sources}
    pending: deque[Path] = deque()
    selected: set[Path] = set()

    def add(specifier: str, parent: PurePosixPath | None = None) -> None:
        clean = specifier.split("?", 1)[0].split("#", 1)[0]
        base = PurePosixPath() if parent is None else parent
        normalized = posixpath.normpath((base / clean).as_posix())
        if (
            normalized == ".."
            or normalized.startswith("../")
            or PurePosixPath(normalized).is_absolute()
            or PureWindowsPath(clean).is_absolute()
            or clean.startswith("file:")
        ):
            raise DependencyObservationError(
                "dependencies.npm-entrypoint-path-unsafe",
                f"npm package {package_root} declares an entrypoint outside its "
                "hashed package root",
            )
        if "*" in normalized:
            matches = (
                path
                for relative, path in by_relative.items()
                if PurePosixPath(relative).match(normalized)
            )
        else:
            candidates = [normalized]
            if not PurePosixPath(normalized).suffix:
                candidates.extend(
                    f"{normalized}{suffix}" for suffix in (".js", ".cjs", ".mjs")
                )
                candidates.extend(
                    f"{normalized}/index{suffix}" for suffix in (".js", ".cjs", ".mjs")
                )
            matches = (by_relative[item] for item in candidates if item in by_relative)
        for path in matches:
            if path not in selected:
                selected.add(path)
                pending.append(path)

    for specifier in _npm_entrypoint_specifiers(manifest):
        add(specifier)
    while pending:
        source = pending.popleft()
        parent = PurePosixPath(source.relative_to(package_root).as_posix()).parent
        for specifier in javascript_import_specifiers(sources[source]):
            if specifier.startswith("."):
                add(specifier, parent)
    return frozenset(selected)


def _npm_component_ref(root: Path, name: str, version: str) -> str:
    identity = canonical_identity(
        {"npm_package": name, "version": version, "path": str(root.resolve())}
    )
    return f"urn:literate-ai:npm:{identity.digest}"


def _npm_package_graph(
    root: Path,
    *,
    native_predicate: Callable[[Path], bool],
    resolution_root: Path | None = None,
    dependency_resolver: NpmDependencyResolver | None = None,
    literal_dependency_resolver: NpmLiteralDependencyResolver | None = None,
    builtin_modules: frozenset[str] = NODE_BUILTIN_MODULES,
    admitted_native_payload: Callable[[Path], bool] | None = None,
) -> tuple[HostDependencyObservation, dict[str, str], str]:
    root_package_root = root.resolve(strict=True)
    graph_root = (
        root_package_root
        if resolution_root is None
        else resolution_root.resolve(strict=True)
    )
    if root_package_root != graph_root and graph_root not in root_package_root.parents:
        raise DependencyObservationError(
            "dependencies.npm-dependency-path-unsafe",
            "npm root package escaped its dependency resolution boundary",
        )
    packages: dict[Path, tuple[str, str, str, Mapping[str, object]]] = {}
    components: dict[str, dict[str, object]] = {}
    manifest_digests: dict[Path, str] = {}
    observed_file_count = 0
    observed_byte_count = 0
    observed_manifest_bytes = 0
    literal_requests: set[tuple[Path, str]] = set()

    def load(package_root: Path) -> tuple[str, str, str, Mapping[str, object]]:
        nonlocal observed_manifest_bytes
        resolved_root = package_root.resolve(strict=True)
        existing = packages.get(resolved_root)
        if existing is not None:
            return existing
        if len(packages) >= _MAX_NPM_GRAPH_PACKAGES:
            raise DependencyObservationError(
                "dependencies.npm-package-limit",
                "reachable npm dependency graph exceeds the limit",
            )
        manifest = resolved_root / "package.json"
        if manifest.is_symlink() or not manifest.is_file():
            raise DependencyObservationError(
                "dependencies.npm-manifest-invalid",
                f"reachable npm package {resolved_root} lacks a safe manifest",
            )
        try:
            manifest_content = _stable_file_bytes(
                manifest, limit=_MAX_NPM_OWNERSHIP_MANIFEST_BYTES + 1
            )
            if len(manifest_content) > _MAX_NPM_OWNERSHIP_MANIFEST_BYTES:
                raise DependencyObservationError(
                    "dependencies.npm-manifest-size-invalid",
                    f"npm manifest exceeds the byte limit: {manifest}",
                )
            observed_manifest_bytes += len(manifest_content)
            if observed_manifest_bytes > _MAX_NPM_GRAPH_MANIFEST_BYTES:
                raise DependencyObservationError(
                    "dependencies.npm-graph-budget-exceeded",
                    "reachable npm manifests exceed the aggregate byte limit",
                )
            value = json.loads(manifest_content.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise DependencyObservationError(
                "dependencies.npm-manifest-invalid", f"invalid npm manifest {manifest}"
            ) from exc
        if not isinstance(value, Mapping):
            raise DependencyObservationError(
                "dependencies.npm-manifest-invalid", f"invalid npm manifest {manifest}"
            )
        name, version = value.get("name"), value.get("version")
        if (
            not isinstance(name, str)
            or not isinstance(version, str)
            or not name
            or not version
            or _NPM_PACKAGE_NAME.fullmatch(name) is None
        ):
            raise DependencyObservationError(
                "dependencies.npm-version-missing",
                f"npm package {resolved_root} lacks a valid name or exact version",
            )
        semantic_candidate = version[1:] if version.startswith("v") else version
        try:
            parsed_version = semantic_version.Version(semantic_candidate)
        except ValueError as exc:
            raise DependencyObservationError(
                "dependencies.npm-version-invalid",
                f"npm package {name!r} has an invalid exact version",
            ) from exc
        if str(parsed_version) != semantic_candidate or (
            version.startswith("v") and not semantic_candidate[:1].isdigit()
        ):
            raise DependencyObservationError(
                "dependencies.npm-version-invalid",
                f"npm package {name!r} has an invalid exact version",
            )
        ref = _npm_component_ref(resolved_root, name, version)
        package = (name, version, ref, value)
        packages[resolved_root] = package
        manifest_digests[resolved_root] = (
            "sha256:" + hashlib.sha256(manifest_content).hexdigest()
        )
        components[ref] = {
            "type": "library",
            "bom-ref": ref,
            "name": name,
            "version": version,
            "purl": f"pkg:npm/{name.replace('@', '%40')}@{version}",
            "properties": [
                {"name": "literate-ai:dependency-kind", "value": "toolchain"},
                {"name": "literate-ai:dependency-scope", "value": "build"},
                {
                    "name": "literate-ai:npm-package-root",
                    "value": str(resolved_root),
                },
            ],
        }
        return package

    root_package = load(root_package_root)
    edges: set[tuple[str, str]] = set()
    pending = deque((root_package_root,))
    traversed: set[Path] = set()
    while pending:
        package_root = pending.popleft()
        if package_root in traversed:
            continue
        traversed.add(package_root)
        package_name, _version, source_ref, manifest = load(package_root)
        for declaration in _npm_dependency_declarations(manifest):
            target_root = (
                _resolve_installed_npm_dependency(
                    package_root, graph_root, declaration.name
                )
                if dependency_resolver is None
                else dependency_resolver(package_root, declaration.name)
            )
            if target_root is not None and not isinstance(target_root, Path):
                raise DependencyObservationError(
                    "dependencies.npm-dependency-path-unsafe",
                    "npm dependency resolver returned an invalid package root",
                )
            if target_root is None:
                if declaration.optional:
                    _record_npm_edge_property(
                        components[source_ref], declaration, target_ref=None
                    )
                    continue
                raise DependencyObservationError(
                    "dependencies.npm-dependency-missing",
                    f"installed npm package {package_name} is missing "
                    f"{declaration.kind} dependency {declaration.name}",
                )
            target_package = load(target_root)
            if target_package[0] != declaration.target_name:
                raise DependencyObservationError(
                    "dependencies.npm-dependency-name-mismatch",
                    f"installed npm dependency {declaration.name!r} declares package "
                    f"name {target_package[0]!r}, expected "
                    f"{declaration.target_name!r}",
                )
            _require_npm_selector(
                declaration.selector,
                installed_version=target_package[1],
                dependency_name=declaration.name,
            )
            target_ref = target_package[2]
            _record_npm_edge_property(
                components[source_ref], declaration, target_ref=target_ref
            )
            if target_ref != source_ref:
                edges.add((source_ref, target_ref))
                pending.append(target_root)

    native_owners: dict[str, str] = {}
    for package_root in sorted(traversed):
        ref = packages[package_root][2]
        manifest = package_root / "package.json"
        if _file_digest(manifest) != manifest_digests[package_root]:
            raise DependencyObservationError(
                "dependencies.npm-manifest-changed",
                f"reachable npm manifest changed during observation: {manifest}",
            )
        files = _npm_package_own_files(package_root)
        observed_file_count += len(files)
        if observed_file_count > _MAX_NPM_GRAPH_FILES:
            raise DependencyObservationError(
                "dependencies.npm-graph-budget-exceeded",
                "reachable npm graph exceeds the aggregate file limit",
            )
        records: list[tuple[str, str]] = []
        javascript_sources: dict[Path, str] = {}
        for path in files:
            content = _stable_file_bytes(path, limit=_MAX_NPM_FILE_BYTES + 1)
            if len(content) > _MAX_NPM_FILE_BYTES:
                raise DependencyObservationError(
                    "dependencies.npm-graph-budget-exceeded",
                    f"reachable npm file exceeds the per-file byte limit: {path}",
                )
            observed_byte_count += len(content)
            if observed_byte_count > _MAX_NPM_GRAPH_BYTES:
                raise DependencyObservationError(
                    "dependencies.npm-graph-budget-exceeded",
                    "reachable npm graph exceeds the aggregate byte limit",
                )
            if name_or_magic_is_native_or_wasm(path.name, content[:8]) and not (
                admitted_native_payload is not None and admitted_native_payload(path)
            ):
                raise DependencyObservationError(
                    "dependencies.npm-native-payload-unsupported",
                    f"reachable npm implementation package contains a native or "
                    f"WebAssembly payload: {path}",
                )
            if path.suffix.casefold() in {".cjs", ".js", ".mjs"}:
                try:
                    javascript_source = content.decode("utf-8")
                except UnicodeError as exc:
                    raise DependencyObservationError(
                        "dependencies.npm-javascript-source-invalid",
                        f"reachable npm JavaScript source is not UTF-8: {path}",
                    ) from exc
                if has_computed_dynamic_import(javascript_source):
                    raise DependencyObservationError(
                        "dependencies.npm-computed-dynamic-import-unsupported",
                        f"reachable npm JavaScript source uses a computed dynamic "
                        f"import that cannot be bound statically: {path}",
                    )
                javascript_sources[path] = javascript_source
            records.append(
                (
                    path.relative_to(package_root).as_posix(),
                    "sha256:" + hashlib.sha256(content).hexdigest(),
                )
            )
        file_records = tuple(records)
        tree_identity = canonical_identity(
            {
                "npm_package": packages[package_root][0],
                "version": packages[package_root][1],
                "files": file_records,
            }
        )
        components[ref]["hashes"] = [
            {"alg": "SHA-256", "content": tree_identity.digest}
        ]
        properties = components[ref]["properties"]
        assert isinstance(properties, list)
        properties.append(
            {
                "name": "literate-ai:npm-installed-tree-identity",
                "value": tree_identity.uri,
            }
        )
        for path in files:
            if native_predicate(path):
                native_owners[str(path.resolve())] = ref
        repeated_records = tuple(
            (path.relative_to(package_root).as_posix(), _npm_bounded_file_digest(path))
            for path in _npm_package_own_files(package_root)
        )
        if repeated_records != file_records:
            raise DependencyObservationError(
                "dependencies.npm-package-changed",
                f"reachable npm package changed during observation: {package_root}",
            )
        runtime_sources = _npm_runtime_javascript_sources(
            package_root, packages[package_root][3], javascript_sources
        )
        for path, javascript_source in javascript_sources.items():
            specifiers = set(javascript_dynamic_import_specifiers(javascript_source))
            if path in runtime_sources:
                specifiers.update(javascript_esm_import_specifiers(javascript_source))
            for specifier in specifiers:
                if (
                    specifier.startswith(("/", "file:"))
                    or PureWindowsPath(specifier).is_absolute()
                ):
                    raise DependencyObservationError(
                        "dependencies.npm-literal-import-path-unsafe",
                        f"reachable npm JavaScript source uses an absolute literal "
                        f"import: {path}",
                    )
                if specifier.startswith("."):
                    relative_specifier = specifier.split("?", 1)[0].split("#", 1)[0]
                    candidate = Path(os.path.abspath(path.parent / relative_specifier))
                    if not candidate.is_relative_to(package_root):
                        raise DependencyObservationError(
                            "dependencies.npm-literal-import-path-unsafe",
                            f"reachable npm JavaScript source uses a literal import "
                            f"outside its hashed package root: {path}",
                        )
                imported = javascript_package_name(
                    specifier, builtin_modules=builtin_modules
                )
                if imported is not None:
                    internal_targets = (
                        _npm_local_internal_import_targets(
                            packages[package_root][3], imported
                        )
                        if imported.startswith("#")
                        else ()
                    )
                    if (imported.startswith("#") and not internal_targets) or (
                        not imported.startswith("#") and specifier != imported
                    ):
                        raise DependencyObservationError(
                            "dependencies.npm-esm-subpath-unsupported",
                            f"reachable npm JavaScript source imports ESM package "
                            f"subpath {specifier!r} without an exact entrypoint "
                            f"closure: {path}",
                        )
                    literal_requests.add((package_root, imported))

    ordered_literal_requests = tuple(
        sorted(literal_requests, key=lambda item: (str(item[0]), item[1]))
    )
    if literal_dependency_resolver is None:
        literal_resolutions = {
            request: (
                _resolve_installed_npm_dependency(request[0], graph_root, request[1])
                if dependency_resolver is None
                else dependency_resolver(*request)
            )
            for request in ordered_literal_requests
        }
    else:
        literal_resolutions = literal_dependency_resolver(ordered_literal_requests)
    if not isinstance(literal_resolutions, Mapping) or set(literal_resolutions) != set(
        ordered_literal_requests
    ):
        raise DependencyObservationError(
            "dependencies.npm-literal-resolution-invalid",
            "npm literal dependency resolver returned incomplete evidence",
        )
    for request in ordered_literal_requests:
        target = literal_resolutions[request]
        declared_targets = {
            declaration.name: declaration.target_name
            for declaration in _npm_dependency_declarations(packages[request[0]][3])
        }
        if target is None:
            raise DependencyObservationError(
                "dependencies.npm-literal-import-unresolved",
                f"reachable npm package {packages[request[0]][0]} imports "
                f"unresolved literal package {request[1]}",
            )
        if not isinstance(target, Path):
            raise DependencyObservationError(
                "dependencies.npm-literal-resolution-invalid",
                "npm literal dependency resolver returned an invalid package root",
            )
        try:
            target_root = target.resolve(strict=True)
        except OSError as exc:
            raise DependencyObservationError(
                "dependencies.npm-literal-resolution-invalid",
                "npm literal dependency resolver returned an unavailable package root",
            ) from exc
        if target_root not in traversed or (
            not request[1].startswith("#")
            and packages[target_root][0] != declared_targets.get(request[1], request[1])
        ):
            raise DependencyObservationError(
                "dependencies.npm-literal-import-unbound",
                f"reachable npm package {packages[request[0]][0]} imports literal "
                f"package {request[1]} outside the hashed dependency graph",
            )
    return (
        _normalized_observation(tuple(components.values()), tuple(edges)),
        native_owners,
        root_package[2],
    )


def _npm_bounded_file_digest(path: Path) -> str:
    content = _stable_file_bytes(path, limit=_MAX_NPM_FILE_BYTES + 1)
    if len(content) > _MAX_NPM_FILE_BYTES:
        raise DependencyObservationError(
            "dependencies.npm-graph-budget-exceeded",
            f"reachable npm file exceeds the per-file byte limit: {path}",
        )
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _npm_dependency_declarations(
    manifest: Mapping[str, object],
) -> tuple[_NpmDependencyDeclaration, ...]:
    fields: dict[str, Mapping[str, object]] = {}
    for field in ("dependencies", "optionalDependencies", "peerDependencies"):
        raw = manifest.get(field, {})
        if not isinstance(raw, Mapping):
            raise DependencyObservationError(
                "dependencies.npm-declarations-invalid",
                f"npm manifest {field} must be an object",
            )
        fields[field] = raw
    raw_peer_meta = manifest.get("peerDependenciesMeta", {})
    if not isinstance(raw_peer_meta, Mapping):
        raise DependencyObservationError(
            "dependencies.npm-peer-metadata-invalid",
            "npm peerDependenciesMeta must be an object",
        )
    peer_optional: dict[str, bool] = {}
    for name, raw in raw_peer_meta.items():
        if (
            not isinstance(name, str)
            or _NPM_PACKAGE_NAME.fullmatch(name) is None
            or not isinstance(raw, Mapping)
        ):
            raise DependencyObservationError(
                "dependencies.npm-peer-metadata-invalid",
                "npm peer dependency metadata entry is invalid",
            )
        optional = raw.get("optional", False)
        if not isinstance(optional, bool):
            raise DependencyObservationError(
                "dependencies.npm-peer-metadata-invalid",
                "npm peer dependency optionality must be boolean",
            )
        peer_optional[name] = optional

    result: list[_NpmDependencyDeclaration] = []
    optional_names = set(fields["optionalDependencies"])
    for field, kind in (
        ("dependencies", "runtime"),
        ("optionalDependencies", "optional"),
        ("peerDependencies", "peer"),
    ):
        for name, selector in sorted(fields[field].items()):
            if (
                not isinstance(name, str)
                or _NPM_PACKAGE_NAME.fullmatch(name) is None
                or not isinstance(selector, str)
            ):
                raise DependencyObservationError(
                    "dependencies.npm-declaration-invalid",
                    "npm dependency name and selector must be non-empty strings",
                )
            if field == "dependencies" and name in optional_names:
                continue
            target_name, target_selector = _npm_selector_target(name, selector)
            result.append(
                _NpmDependencyDeclaration(
                    name,
                    target_name,
                    target_selector,
                    kind,
                    field == "optionalDependencies"
                    or (field == "peerDependencies" and peer_optional.get(name, False)),
                )
            )
    return tuple(result)


def _npm_selector_target(name: str, selector: str) -> tuple[str, str]:
    if not selector.startswith("npm:"):
        return name, selector
    target_and_selector = selector.removeprefix("npm:")
    separator = target_and_selector.rfind("@")
    if separator == len(target_and_selector) - 1:
        raise DependencyObservationError(
            "dependencies.npm-selector-unsupported",
            f"npm dependency {name!r} uses a malformed package alias",
        )
    has_selector = separator > 0
    target_name = (
        target_and_selector[:separator] if has_selector else target_and_selector
    )
    target_selector = target_and_selector[separator + 1 :] if has_selector else "*"
    if _NPM_PACKAGE_NAME.fullmatch(target_name) is None:
        raise DependencyObservationError(
            "dependencies.npm-selector-unsupported",
            f"npm dependency {name!r} uses an invalid package alias target",
        )
    return target_name, target_selector


def _require_npm_selector(
    selector: str, *, installed_version: str, dependency_name: str
) -> None:
    if not selector.strip() or selector.startswith(
        ("file:", "git:", "git+", "http:", "https:", "link:", "workspace:")
    ):
        raise DependencyObservationError(
            "dependencies.npm-selector-unsupported",
            f"npm dependency {dependency_name!r} uses an unsupported selector",
        )
    normalized_selector = re.sub(
        r"(?P<operator><=|>=|<|>|=|~|\^)\s+(?=[vV]?\d)",
        r"\g<operator>",
        selector,
    )
    try:
        specification = semantic_version.NpmSpec(normalized_selector)
        version = semantic_version.Version(installed_version)
    except ValueError as exc:
        raise DependencyObservationError(
            "dependencies.npm-selector-unsupported",
            f"npm dependency {dependency_name!r} uses an unsupported selector",
        ) from exc
    if not specification.match(version):
        raise DependencyObservationError(
            "dependencies.npm-selector-mismatch",
            f"installed npm dependency {dependency_name!r} at {installed_version} "
            f"does not satisfy {selector!r}",
        )


def _record_npm_edge_property(
    component: dict[str, object],
    declaration: _NpmDependencyDeclaration,
    *,
    target_ref: str | None,
) -> None:
    properties = component.get("properties")
    if not isinstance(properties, list):
        raise DependencyObservationError(
            "dependencies.npm-component-invalid",
            "npm component lacks dependency evidence properties",
        )
    value = json.dumps(
        {
            "kind": declaration.kind,
            "name": declaration.name,
            "optional": declaration.optional,
            "selector": declaration.selector,
            "target_name": declaration.target_name,
            "target_ref": target_ref,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    property_value = {
        "name": "literate-ai:npm-dependency-edge",
        "value": value,
    }
    if property_value not in properties:
        properties.append(property_value)


def _resolve_installed_npm_dependency(
    package_root: Path, graph_root: Path, name: str
) -> Path | None:
    if _NPM_PACKAGE_NAME.fullmatch(name) is None:
        raise DependencyObservationError(
            "dependencies.npm-declaration-invalid",
            f"npm dependency name {name!r} is invalid",
        )
    parts = name.split("/") if name.startswith("@") else [name]
    try:
        graph_root = graph_root.resolve(strict=True)
        current = package_root.resolve(strict=True)
    except OSError as exc:
        raise DependencyObservationError(
            "dependencies.npm-dependency-path-unsafe",
            "npm dependency graph root is unavailable",
        ) from exc
    if current != graph_root and graph_root not in current.parents:
        raise DependencyObservationError(
            "dependencies.npm-dependency-path-unsafe",
            f"npm package {current} escaped dependency graph {graph_root}",
        )
    while True:
        candidate = current.joinpath("node_modules", *parts)
        resolved = _safe_installed_npm_candidate(candidate, graph_root)
        if resolved is not None:
            return resolved
        if current == graph_root or graph_root not in current.parents:
            return None
        current = current.parent


def _safe_installed_npm_candidate(candidate: Path, graph_root: Path) -> Path | None:
    """Resolve one expected npm location without accepting links or graph escape."""

    try:
        relative = candidate.relative_to(graph_root)
    except ValueError as exc:
        raise DependencyObservationError(
            "dependencies.npm-dependency-path-unsafe",
            f"npm dependency candidate escaped its graph: {candidate}",
        ) from exc
    current = graph_root
    for part in relative.parts:
        current = current / part
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise DependencyObservationError(
                "dependencies.npm-dependency-path-unsafe",
                f"npm dependency path is unavailable: {current}",
            ) from exc
        attributes = getattr(metadata, "st_file_attributes", 0)
        if stat.S_ISLNK(metadata.st_mode) or attributes & 0x0400:
            raise DependencyObservationError(
                "dependencies.npm-dependency-path-unsafe",
                f"npm dependency path contains a link or junction: {current}",
            )
    manifest = candidate / "package.json"
    try:
        manifest_metadata = manifest.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise DependencyObservationError(
            "dependencies.npm-dependency-path-unsafe",
            f"npm dependency manifest is unavailable: {manifest}",
        ) from exc
    manifest_attributes = getattr(manifest_metadata, "st_file_attributes", 0)
    if (
        stat.S_ISLNK(manifest_metadata.st_mode)
        or manifest_attributes & 0x0400
        or not stat.S_ISREG(manifest_metadata.st_mode)
    ):
        raise DependencyObservationError(
            "dependencies.npm-dependency-path-unsafe",
            f"npm dependency manifest is not a safe regular file: {manifest}",
        )
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise DependencyObservationError(
            "dependencies.npm-dependency-path-unsafe",
            f"npm dependency candidate is unavailable: {candidate}",
        ) from exc
    if resolved != candidate or (
        resolved != graph_root and graph_root not in resolved.parents
    ):
        raise DependencyObservationError(
            "dependencies.npm-dependency-path-unsafe",
            f"npm dependency candidate escaped or aliased its graph: {candidate}",
        )
    return resolved


def _safe_npm_package_tree(
    root: Path, *, include_node_modules: bool
) -> tuple[tuple[str, ...], tuple[Path, ...]]:
    """List one npm tree without following aliases, links, or reparse points."""

    requested_root = Path(os.path.abspath(root))
    try:
        root_metadata = requested_root.lstat()
        root = requested_root.resolve(strict=True)
    except OSError as exc:
        raise DependencyObservationError(
            "dependencies.npm-package-path-unsafe",
            f"npm package root is unavailable: {root}",
        ) from exc
    if (
        not stat.S_ISDIR(root_metadata.st_mode)
        or stat.S_ISLNK(root_metadata.st_mode)
        or getattr(root_metadata, "st_file_attributes", 0) & 0x0400
        or root != requested_root
    ):
        raise DependencyObservationError(
            "dependencies.npm-package-path-unsafe",
            f"npm package root is a link, junction, or non-directory: {root}",
        )

    def require_contained(path: Path, *, directory: bool) -> None:
        try:
            metadata = path.lstat()
            resolved = path.resolve(strict=True)
        except OSError as exc:
            raise DependencyObservationError(
                "dependencies.npm-package-path-unsafe",
                f"npm package path is unavailable: {path}",
            ) from exc
        expected_type = (
            stat.S_ISDIR(metadata.st_mode)
            if directory
            else stat.S_ISREG(metadata.st_mode)
        )
        if (
            not expected_type
            or stat.S_ISLNK(metadata.st_mode)
            or getattr(metadata, "st_file_attributes", 0) & 0x0400
            or resolved != path
            or (resolved != root and root not in resolved.parents)
        ):
            raise DependencyObservationError(
                "dependencies.npm-package-path-unsafe",
                f"npm package path is a link, junction, alias, or escape: {path}",
            )

    directories: list[str] = []
    files: list[Path] = []
    for directory, directory_names, file_names in os.walk(root, followlinks=False):
        current = Path(directory)
        require_contained(current, directory=True)
        kept_directories: list[str] = []
        for name in sorted(directory_names):
            child = current / name
            require_contained(child, directory=True)
            if name == "node_modules" and not include_node_modules:
                continue
            kept_directories.append(name)
            directories.append(child.relative_to(root).as_posix())
            if (
                include_node_modules
                and len(files) + len(directories) > _MAX_NPM_GRAPH_FILES
            ):
                raise DependencyObservationError(
                    "dependencies.file-limit",
                    "npm package file observation limit exceeded",
                )
        directory_names[:] = kept_directories
        for name in sorted(file_names):
            path = current / name
            require_contained(path, directory=False)
            files.append(path)
            observed_count = (
                len(files) + len(directories) if include_node_modules else len(files)
            )
            observed_limit = (
                _MAX_NPM_GRAPH_FILES if include_node_modules else _MAX_OBSERVED_FILES
            )
            if observed_count > observed_limit:
                raise DependencyObservationError(
                    "dependencies.file-limit",
                    "npm package file observation limit exceeded",
                )
    return tuple(sorted(directories)), tuple(sorted(files))


def _npm_package_own_files(root: Path) -> tuple[Path, ...]:
    return _safe_npm_package_tree(root, include_node_modules=False)[1]


def observe_npm_distribution(
    cli_path: Path,
    *,
    dependency_resolver: NpmDependencyResolver | None = None,
    literal_dependency_resolver: NpmLiteralDependencyResolver | None = None,
    builtin_modules: frozenset[str] = NODE_BUILTIN_MODULES,
) -> NpmDistributionAuthority:
    """Bind the complete npm package tree executed through one resolved CLI.

    The CLI can come from PATH or an operating-system package layout.  This binds
    the complete npm root tree, the manifest-declared production graph, and bare
    package names in statically quoted import/require forms. Computed, dynamic, and
    absolute module loads remain a trusted-tool boundary. This deliberately makes
    no claim that npm and Node share an installer or owner.
    """

    requested_cli = Path(os.path.abspath(cli_path))
    try:
        cli_metadata = requested_cli.lstat()
        cli = requested_cli.resolve(strict=True)
    except OSError as exc:
        raise DependencyObservationError(
            "dependencies.npm-distribution-path-unsafe",
            f"npm CLI is unavailable: {requested_cli}",
        ) from exc
    if (
        requested_cli != cli
        or cli.name != "npm-cli.js"
        or not stat.S_ISREG(cli_metadata.st_mode)
        or stat.S_ISLNK(cli_metadata.st_mode)
        or getattr(cli_metadata, "st_file_attributes", 0) & 0x0400
    ):
        raise DependencyObservationError(
            "dependencies.npm-distribution-path-unsafe",
            "npm CLI must be one resolved regular npm-cli.js file",
        )
    package_root = cli.parent.parent
    manifest = package_root / "package.json"
    try:
        manifest_content = _stable_file_bytes(
            manifest, limit=_MAX_NPM_OWNERSHIP_MANIFEST_BYTES + 1
        )
        if len(manifest_content) > _MAX_NPM_OWNERSHIP_MANIFEST_BYTES:
            raise DependencyObservationError(
                "dependencies.npm-distribution-manifest-invalid",
                "npm distribution manifest exceeds the size limit",
            )
        document = json.loads(manifest_content.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise DependencyObservationError(
            "dependencies.npm-distribution-manifest-invalid",
            f"npm distribution has an invalid package.json: {manifest}",
        ) from exc
    if not isinstance(document, Mapping) or document.get("name") != "npm":
        raise DependencyObservationError(
            "dependencies.npm-distribution-manifest-invalid",
            "npm distribution manifest must declare the npm package",
        )
    version = document.get("version")
    try:
        parsed_version = semantic_version.Version(version)
    except (TypeError, ValueError) as exc:
        raise DependencyObservationError(
            "dependencies.npm-distribution-manifest-invalid",
            "npm distribution manifest must declare an exact semantic version",
        ) from exc
    if str(parsed_version) != version:
        raise DependencyObservationError(
            "dependencies.npm-distribution-manifest-invalid",
            "npm distribution manifest version must be canonical",
        )
    declared_bin = document.get("bin")
    declared_target = (
        declared_bin.get("npm") if isinstance(declared_bin, Mapping) else None
    )
    if declared_target != cli.relative_to(package_root).as_posix():
        raise DependencyObservationError(
            "dependencies.npm-distribution-bin-invalid",
            "npm distribution manifest does not bind the resolved npm-cli.js",
        )

    directories, paths = _safe_npm_package_tree(package_root, include_node_modules=True)
    files: list[tuple[str, int, str]] = []
    observed_bytes = 0
    for path in paths:
        content = _stable_file_bytes(path, limit=_MAX_NPM_FILE_BYTES + 1)
        if len(content) > _MAX_NPM_FILE_BYTES:
            raise DependencyObservationError(
                "dependencies.npm-graph-budget-exceeded",
                f"npm distribution file exceeds the per-file limit: {path}",
            )
        observed_bytes += len(content)
        if observed_bytes > _MAX_NPM_GRAPH_BYTES:
            raise DependencyObservationError(
                "dependencies.npm-graph-budget-exceeded",
                "npm distribution exceeds the aggregate byte limit",
            )
        if name_or_magic_is_native_or_wasm(path.name, content[:8]):
            raise DependencyObservationError(
                "dependencies.npm-native-payload-unsupported",
                f"npm distribution contains a native or WebAssembly payload: {path}",
            )
        files.append(
            (
                path.relative_to(package_root).as_posix(),
                len(content),
                "sha256:" + hashlib.sha256(content).hexdigest(),
            )
        )
    files.sort(key=lambda item: item[0])
    resolution_root = next(
        (
            ancestor
            for ancestor in package_root.parents
            if ancestor.name.casefold() == "node_modules"
        ),
        package_root,
    )
    dependency_graph, _native_owners, root_package_ref = _npm_package_graph(
        package_root,
        native_predicate=lambda _path: False,
        resolution_root=resolution_root,
        dependency_resolver=dependency_resolver,
        literal_dependency_resolver=literal_dependency_resolver,
        builtin_modules=builtin_modules,
    )
    dependency_graph_package_roots = {
        str(property_["value"])
        for component in dependency_graph.components
        for property_ in component.get("properties", ())
        if isinstance(property_, Mapping)
        and property_.get("name") == "literate-ai:npm-package-root"
        and isinstance(property_.get("value"), str)
    }
    return NpmDistributionAuthority(
        package_root=str(package_root),
        version=version,
        directories=directories,
        files=tuple(files),
        package_roots=tuple(
            sorted(str(path) for path in dependency_graph_package_roots)
        ),
        root_package_ref=root_package_ref,
        dependency_graph=dependency_graph,
    )
