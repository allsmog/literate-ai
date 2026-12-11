"""Windows PE closure observation and dumpbin/llvm-readobj import parsers."""

from __future__ import annotations

import os
import re
import shutil
import stat
import sys
from collections import deque
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import (
    UnsafeFilesystemPathError,
    require_safe_directory,
    stat_is_link_or_reparse,
)
from literate_ai.contracts import canonical_identity, canonical_json_bytes

from .observation_common import (
    _MAX_OBSERVED_FILES,
    _artifact_root,
    _explicit_artifact_files,
    _explicit_library_roots,
    _facade_attr,
    _file_component,
    _file_component_ref,
    _file_digest,
    _is_pe,
    _native_artifact_files,
    _native_dependency_edges,
    _normalized_observation,
    _resolve_command,
    _resolved_bound_tool,
    _run_bounded_tool,
)
from .observation_facts import (
    _INSPECTION_FACTS,
    _INSPECTION_WORKERS,
    _PE_IMPORT_FACT_KIND,
    _content_fact_key,
    _forget_inspection_facts,
    _remember_inspection_fact,
    _save_persistent_dependency_facts,
)
from .observation_npm_launcher import (
    _npm_launcher_dependencies,
    _npm_toolchain_launcher_dependencies,
)
from .observation_windows_apiset import (
    _is_windows_api_set_contract,
    _load_windows_api_set_schema,
    _pe_api_set_component,
    _pe_api_set_ref,
    _PeApiSetBinding,
    _WindowsApiSetSchema,
)
from .types import DependencyObservationError, HostDependencyObservation


def _windows_environment_snapshot(environment):
    if environment is None:
        return None
    if not isinstance(environment, Mapping) or len(environment) > 2048:
        raise ValueError("Windows dependency environment must be a bounded mapping")
    result = {}
    for key, value in environment.items():
        if (
            not isinstance(key, str)
            or not key
            or len(key) > 128
            or not isinstance(value, str)
            or len(value) > 65536
            or "\x00" in key + value
            or "=" in key
            or key.upper() in result
        ):
            raise ValueError("Windows dependency environment is invalid or ambiguous")
        result[key.upper()] = value
    return result


@dataclass(frozen=True, slots=True)
class _PeImage:
    path: str
    digest: str
    imports: tuple[tuple[str, bool], ...]


@dataclass(frozen=True, slots=True)
class _PeInspector:
    path: Path
    kind: str
    version: str
    version_output_identity: str
    digest: str


@dataclass(frozen=True, slots=True)
class _PeUnavailableDelayImport:
    importer_path: str
    name: str


class WindowsPeDependencyObserver:
    """Recursively inspect PE imports without launching candidate binaries."""

    def __init__(
        self,
        *,
        toolchain_commands: Sequence[Sequence[str]] = (),
        lifecycle_commands: Sequence[str] = (),
        library_roots: Sequence[Path] = (),
        environment: Mapping[str, str] | None = None,
        artifact_files: Sequence[Path] | None = None,
    ) -> None:
        self.toolchain_commands = tuple(tuple(item) for item in toolchain_commands)
        self.lifecycle_commands = tuple(lifecycle_commands)
        self.library_roots = _explicit_library_roots(library_roots)
        self.environment = _windows_environment_snapshot(environment)
        self.artifact_files = _explicit_artifact_files(artifact_files)

    def observe(
        self, build: Mapping[str, object], *, root_ref: str
    ) -> HostDependencyObservation:
        if sys.platform not in {"win32", "cygwin"}:
            raise DependencyObservationError(
                "dependencies.windows-host-required",
                "PE dependency observation requires a Windows host",
            )
        environment = self.environment
        if environment is None:
            environment = {key.upper(): value for key, value in os.environ.items()}
        system_root = environment.get("SYSTEMROOT")
        if not system_root:
            raise DependencyObservationError(
                "dependencies.windows-system-root-missing",
                "SystemRoot is required to resolve the PE system closure",
            )
        path_value = environment.get("PATH", "")
        search_paths = path_value.split(os.pathsep) if path_value else []
        if self.environment is not None and (
            not Path(system_root).is_absolute()
            or ".." in Path(system_root).parts
            or len(search_paths) > 128
            or any(
                not value or not Path(value).is_absolute() or ".." in Path(value).parts
                for value in search_paths
            )
        ):
            raise ValueError(
                "Windows dependency environment requires absolute search paths"
            )
        inspector = _facade_attr(
            "_find_windows_pe_inspector", _find_windows_pe_inspector
        )()
        api_set_schema = _facade_attr(
            "_load_windows_api_set_schema", _load_windows_api_set_schema
        )(Path(system_root) / "System32" / "apisetschema.dll")
        artifact_root = _artifact_root(build)
        seeds: dict[str, set[str]] = {}
        direct_seed_paths: set[str] = set()
        for path in _native_artifact_files(artifact_root, self.artifact_files, _is_pe):
            artifact_path = str(path.resolve())
            seeds.setdefault(artifact_path, set()).update({"runtime", "system"})
            direct_seed_paths.add(artifact_path)
        command_paths: list[Path] = []
        package_components: list[dict[str, object]] = []
        package_edges: list[tuple[str, str]] = []
        native_owners: dict[str, str] = {}
        launcher_runtime_edges: list[tuple[str, str]] = []
        for command in self.toolchain_commands:
            path = _resolve_pe_toolchain_input(command)
            command_paths.append(path)
            if not _is_pe(path):
                observed = _npm_toolchain_launcher_dependencies(
                    path,
                    command[0],
                    root_ref=root_ref,
                    native_predicate=_is_pe,
                )
                if observed is None:
                    raise DependencyObservationError(
                        "dependencies.windows-toolchain-not-pe",
                        f"toolchain command {path} is not a direct PE binary",
                    )
                observation, owners, runtime_edges = observed
                package_components.extend(observation.components)
                package_edges.extend(observation.edges)
                native_owners.update(owners)
                launcher_runtime_edges.extend(runtime_edges)
                for native in (*owners, *(edge[1] for edge in runtime_edges)):
                    seeds.setdefault(native, set()).update({"build", "toolchain"})
                    command_paths.append(Path(native))
                continue
            path_text = str(path)
            seeds.setdefault(path_text, set()).update({"build", "toolchain"})
            direct_seed_paths.add(path_text)
        inspector_path = str(inspector.path)
        seeds.setdefault(inspector_path, set()).update({"build", "toolchain"})
        direct_seed_paths.add(inspector_path)
        seeds.setdefault(api_set_schema.path, set()).update(
            {"runtime", "system", "toolchain"}
        )
        direct_seed_paths.add(api_set_schema.path)
        for command in self.lifecycle_commands:
            launcher = _resolve_command((command,))
            if _is_pe(launcher):
                launcher_ref = _file_component_ref(
                    launcher, prefix="lifecycle-launcher"
                )
                package_components.append(
                    _file_component(
                        launcher,
                        launcher_ref,
                        name=f"{command}-launcher",
                        scopes=("build", "toolchain"),
                    )
                )
                package_edges.append((root_ref, launcher_ref))
                seeds.setdefault(str(launcher), set()).update({"build", "toolchain"})
                direct_seed_paths.add(str(launcher))
                continue
            observation, owners, runtime_edges = _npm_launcher_dependencies(
                launcher,
                command,
                root_ref=root_ref,
                prefix="lifecycle-launcher",
                native_predicate=_is_pe,
            )
            package_components.extend(observation.components)
            package_edges.extend(observation.edges)
            native_owners.update(owners)
            launcher_runtime_edges.extend(runtime_edges)
            for native in (*owners, *(edge[1] for edge in runtime_edges)):
                seeds.setdefault(native, set()).update({"build", "toolchain"})
        roots = [
            artifact_root,
            Path(system_root) / "System32",
            Path(system_root) / "System32" / "downlevel",
            *(path.parent for path in command_paths),
            *self.library_roots,
            *(Path(item) for item in search_paths if item),
        ]
        pe_closure_fn = _facade_attr("_pe_closure", _pe_closure)
        try:
            images, image_edges, api_set_bindings, unavailable_delay_imports = (
                pe_closure_fn(
                    inspector,
                    seeds,
                    roots,
                    api_set_schema=api_set_schema,
                )
            )
            if _file_digest(inspector.path) != inspector.digest:
                raise DependencyObservationError(
                    "dependencies.windows-inspector-changed",
                    "the PE dependency inspector changed during observation",
                )
            if _file_digest(Path(api_set_schema.path)) != api_set_schema.digest:
                raise DependencyObservationError(
                    "dependencies.pe-api-set-changed",
                    "the Windows API-set schema changed during dependency observation",
                )
        except BaseException:
            # Failed captures may already have published facts before discovering
            # a changed inspector or an unresolved import. None may outlive the
            # failed capture under the originally bound inspector identity.
            _forget_inspection_facts(inspector.digest)
            raise
        refs = {image.path: _pe_ref(image) for image in images}
        unavailable_by_importer: dict[str, list[str]] = {}
        for item in unavailable_delay_imports:
            unavailable_by_importer.setdefault(item.importer_path, []).append(item.name)
        api_set_keys = {
            (binding.contract, binding.target_path) for binding in api_set_bindings
        }
        api_set_schema_contracts: dict[tuple[str, str | None], set[str | None]] = {
            key: set() for key in api_set_keys
        }
        api_set_expected_hosts: dict[tuple[str, str | None], set[str]] = {
            key: set() for key in api_set_keys
        }
        for binding in api_set_bindings:
            key = (binding.contract, binding.target_path)
            api_set_schema_contracts[key].add(binding.schema_contract)
            api_set_expected_hosts[key].add(binding.expected_host)
        if any(
            len(values) != 1
            for values in (
                *api_set_schema_contracts.values(),
                *api_set_expected_hosts.values(),
            )
        ):
            raise DependencyObservationError(
                "dependencies.pe-api-set-ambiguous",
                "one Windows API-set contract resolved through conflicting "
                "schema entries",
            )
        api_set_refs = {
            key: _pe_api_set_ref(
                key[0],
                schema=api_set_schema,
                schema_contract=next(iter(api_set_schema_contracts[key])),
                expected_host=next(iter(api_set_expected_hosts[key])),
                target_ref=(None if key[1] is None else refs[key[1]]),
            )
            for key in sorted(api_set_keys, key=lambda item: (item[0], item[1] or ""))
        }
        components = [*package_components]
        for image in images:
            component = _pe_component(
                image,
                refs[image.path],
                scopes=tuple(sorted(seeds.get(image.path, {"system"}))),
                unavailable_delay_imports=tuple(
                    sorted(unavailable_by_importer.get(image.path, ()))
                ),
            )
            properties = component["properties"]
            assert isinstance(properties, list)
            if image.path == str(inspector.path):
                properties.extend(
                    [
                        {
                            "name": "literate-ai:pe-inspector-kind",
                            "value": inspector.kind,
                        },
                        {
                            "name": "literate-ai:pe-inspector-version",
                            "value": inspector.version,
                        },
                        {
                            "name": "literate-ai:pe-inspector-version-output-identity",
                            "value": inspector.version_output_identity,
                        },
                    ]
                )
            if image.path == api_set_schema.path:
                properties.extend(
                    [
                        {
                            "name": "literate-ai:pe-api-set-namespace-version",
                            "value": str(api_set_schema.namespace_version),
                        },
                        {
                            "name": "literate-ai:pe-api-set-contract-count",
                            "value": str(len(api_set_schema.contracts)),
                        },
                        {
                            "name": "literate-ai:pe-api-set-mapping-identity",
                            "value": api_set_schema.mapping_identity,
                        },
                    ]
                )
            components.append(component)
        api_set_scopes: dict[tuple[str, str | None], set[str]] = {
            key: {"runtime", "system"} for key in api_set_keys
        }
        api_set_delayed = {key: True for key in api_set_keys}
        for binding in api_set_bindings:
            api_set_scopes[(binding.contract, binding.target_path)].update(
                seeds.get(binding.importer_path, {"system"})
            )
            api_set_delayed[(binding.contract, binding.target_path)] &= binding.delayed
        components.extend(
            _pe_api_set_component(
                contract,
                api_set_refs[(contract, target_path)],
                schema=api_set_schema,
                schema_contract=next(
                    iter(api_set_schema_contracts[(contract, target_path)])
                ),
                expected_host=next(
                    iter(api_set_expected_hosts[(contract, target_path)])
                ),
                target_path=target_path,
                scopes=tuple(sorted(api_set_scopes[(contract, target_path)])),
                delayed=api_set_delayed[(contract, target_path)],
            )
            for contract, target_path in sorted(
                api_set_keys, key=lambda item: (item[0], item[1] or "")
            )
        )
        edges = [*package_edges]
        edges.extend(
            _native_dependency_edges(
                root_ref,
                refs=refs,
                direct_seed_paths=direct_seed_paths,
                image_edges=image_edges,
                native_owners=native_owners,
                launcher_runtime_edges=launcher_runtime_edges,
            )
        )
        for binding in api_set_bindings:
            contract_ref = api_set_refs[(binding.contract, binding.target_path)]
            edges.extend(
                (
                    (refs[binding.importer_path], contract_ref),
                    (contract_ref, refs[api_set_schema.path]),
                )
            )
            if binding.target_path is not None:
                edges.append((contract_ref, refs[binding.target_path]))
        _save_persistent_dependency_facts()
        return _normalized_observation(components, edges)


def parse_dumpbin_dependents(text: str) -> tuple[str, ...]:
    """Parse case-insensitive direct PE imports from dumpbin output."""

    return tuple(name for name, _delayed in _parse_dumpbin_import_records(text))


def _parse_dumpbin_import_records(text: str) -> tuple[tuple[str, bool], ...]:
    delayed = False
    result: dict[str, bool] = {}
    for line in text.splitlines():
        normalized_line = line.casefold()
        if "delay load dependencies" in normalized_line:
            delayed = True
            continue
        if "dependencies" in normalized_line:
            delayed = False
            continue
        match = re.fullmatch(r"\s*([A-Za-z0-9_.-]+\.dll)\s*", line, flags=re.IGNORECASE)
        if match is None:
            continue
        name = match.group(1).casefold()
        result[name] = result.get(name, True) and delayed
    return tuple(sorted(result.items()))


def parse_llvm_readobj_imports(text: str) -> tuple[str, ...]:
    """Parse direct and delay-load PE imports from ``llvm-readobj`` output."""

    return tuple(name for name, _delayed in _parse_llvm_readobj_import_records(text))


def _parse_llvm_readobj_import_records(
    text: str,
) -> tuple[tuple[str, bool], ...]:
    pending_delay: bool | None = None
    result: dict[str, bool] = {}
    for line in text.splitlines():
        if line == "Import {":
            pending_delay = False
            continue
        if line == "DelayImport {":
            pending_delay = True
            continue
        if pending_delay is None:
            continue
        match = re.fullmatch(
            r"\s*Name:\s*([A-Za-z0-9_.-]+\.dll)\s*",
            line,
            flags=re.IGNORECASE,
        )
        if match is None:
            continue
        name = match.group(1).casefold()
        result[name] = result.get(name, True) and pending_delay
        pending_delay = None
    return tuple(sorted(result.items()))


def _find_windows_pe_inspector() -> _PeInspector:
    candidates = (
        (
            "dumpbin",
            "dumpbin",
            ("/?",),
            r"Version\s+([0-9]+(?:\.[0-9]+)+)",
            frozenset({0, 1100}),
        ),
        (
            "llvm-readobj",
            "llvm-readobj",
            ("--version",),
            r"LLVM version\s+([0-9]+(?:\.[0-9]+)+)",
            frozenset({0}),
        ),
    )
    resolved_tool = _facade_attr("_resolved_bound_tool", _resolved_bound_tool)
    run_tool = _facade_attr("_run_bounded_tool", _run_bounded_tool)
    for kind, command, arguments, version_pattern, allowed_returncodes in candidates:
        if shutil.which(command) is None:
            continue
        path = resolved_tool(command)
        digest = _file_digest(path)
        output = run_tool(
            path,
            arguments,
            code=f"dependencies.{kind}-version-failed",
            allowed_returncodes=allowed_returncodes,
        )
        match = re.search(version_pattern, output, flags=re.IGNORECASE)
        if match is None:
            raise DependencyObservationError(
                "dependencies.pe-inspector-version-invalid",
                f"PE dependency inspector {path} did not report an exact version",
            )
        if _file_digest(path) != digest:
            raise DependencyObservationError(
                "dependencies.windows-inspector-changed",
                "the PE dependency inspector changed while binding its version",
            )
        version = match.group(1)
        version_output_identity = canonical_identity(
            {
                "schema": "urn:literate-ai:windows-pe-inspector-version@1",
                "kind": kind,
                "version": version,
                "output": output,
            }
        ).uri
        return _PeInspector(
            path=path,
            kind=kind,
            version=version,
            version_output_identity=version_output_identity,
            digest=digest,
        )
    raise DependencyObservationError(
        "dependencies.inspector-missing",
        "Windows PE observation requires dumpbin or llvm-readobj on PATH",
    )


def _inspect_pe_imports(
    inspector: _PeInspector, path: Path
) -> tuple[tuple[str, bool], ...]:
    run_tool = _facade_attr("_run_bounded_tool", _run_bounded_tool)
    if inspector.kind == "dumpbin":
        output = run_tool(
            inspector.path,
            ("/NOLOGO", "/DEPENDENTS", str(path)),
            code="dependencies.dumpbin-failed",
        )
        return _parse_dumpbin_import_records(output)
    if inspector.kind == "llvm-readobj":
        output = run_tool(
            inspector.path,
            ("--coff-imports", str(path)),
            code="dependencies.llvm-readobj-failed",
        )
        return _parse_llvm_readobj_import_records(output)
    raise DependencyObservationError(
        "dependencies.pe-inspector-invalid",
        f"unsupported PE dependency inspector kind {inspector.kind!r}",
    )


def _pe_closure(
    inspector: _PeInspector,
    seeds: Mapping[str, set[str]],
    roots: Sequence[Path],
    *,
    api_set_schema: _WindowsApiSetSchema,
) -> tuple[
    tuple[_PeImage, ...],
    tuple[tuple[str, str], ...],
    tuple[_PeApiSetBinding, ...],
    tuple[_PeUnavailableDelayImport, ...],
]:
    images: dict[str, _PeImage] = {}
    edges: set[tuple[str, str]] = set()
    api_set_bindings: set[_PeApiSetBinding] = set()
    unavailable_delay_imports: set[_PeUnavailableDelayImport] = set()
    directory_entries: dict[Path, dict[str, Path]] = {}
    pe_validity: dict[Path, bool] = {}
    pending = deque(sorted(seeds))
    inspect_pe_imports = _facade_attr("_inspect_pe_imports", _inspect_pe_imports)

    def inspect(raw_path):
        try:
            path = Path(raw_path).resolve(strict=True)
        except OSError as exc:
            raise DependencyObservationError(
                "dependencies.pe-image-missing", f"PE image {raw_path} is unavailable"
            ) from exc
        path_string = str(path)
        if path_string in images:
            return None
        if path.is_symlink() or not path.is_file() or not _is_pe(path):
            raise DependencyObservationError(
                "dependencies.pe-image-invalid", f"PE image {path} is unsafe or invalid"
            )
        image_digest = _file_digest(path)
        key = _content_fact_key(
            _PE_IMPORT_FACT_KIND, inspector.digest, path, image_digest
        )
        imports = _INSPECTION_FACTS.get(key)
        if imports is None:
            imports = inspect_pe_imports(inspector, path)
            if _file_digest(path) != image_digest:
                raise DependencyObservationError(
                    "dependencies.pe-image-changed",
                    f"PE image changed during inspection: {path}",
                )
        return _PeImage(path_string, image_digest, imports), key

    workers = _facade_attr("_INSPECTION_WORKERS", _INSPECTION_WORKERS)
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        while pending:
            # Inspect independent images together; resolve their loader edges in
            # queue order. The existing hash-bound memo never admits path-only facts.
            frontier = tuple(dict.fromkeys(pending))
            pending.clear()
            for entry in pool.map(inspect, frontier):
                if entry is None:
                    continue
                image, key = entry
                if image.path in images:
                    continue
                if key not in _INSPECTION_FACTS:
                    _remember_inspection_fact(key, image.imports)
                path = Path(image.path)
                path_string = image.path
                images[path_string] = image
                for name, delayed in image.imports:
                    contract = name.casefold()
                    virtual_contract = False
                    schema_contract: str | None = None
                    if _is_windows_api_set_contract(contract):
                        try:
                            api_set_resolution = api_set_schema.resolve(
                                contract, importer=path_string
                            )
                        except DependencyObservationError as exc:
                            if exc.code != "dependencies.pe-api-set-unresolved":
                                raise
                            # Older contracts may use exact System32/downlevel
                            # forwarder images instead of the current namespace map.
                        else:
                            name = api_set_resolution.host
                            schema_contract = api_set_resolution.schema_contract
                            virtual_contract = True
                    try:
                        target = _resolve_pe_import(
                            name,
                            (path.parent, *roots),
                            directory_entries=directory_entries,
                            pe_validity=pe_validity,
                        )
                    except DependencyObservationError as exc:
                        if (
                            delayed
                            and _is_windows_api_set_contract(contract)
                            and exc.code == "dependencies.pe-import-unresolved"
                        ):
                            api_set_bindings.add(
                                _PeApiSetBinding(
                                    path_string,
                                    contract,
                                    schema_contract,
                                    name,
                                    None,
                                    True,
                                )
                            )
                            continue
                        if (
                            delayed
                            and not virtual_contract
                            and not _is_windows_api_set_contract(contract)
                            and exc.code == "dependencies.pe-import-unresolved"
                        ):
                            unavailable_delay_imports.add(
                                _PeUnavailableDelayImport(path_string, name)
                            )
                            continue
                        raise DependencyObservationError(
                            exc.code,
                            f"PE image {path_string} has unresolved import {name!r}",
                        ) from exc
                    if virtual_contract:
                        api_set_bindings.add(
                            _PeApiSetBinding(
                                path_string,
                                contract,
                                schema_contract,
                                name,
                                target,
                                delayed,
                            )
                        )
                    else:
                        edges.add((path_string, target))
                    if target not in images:
                        pending.append(target)
    finally:
        # A loader/inspection refusal cancels queued work and joins the bounded
        # operations already running before returning the failure to the receiver.
        pool.shutdown(wait=True, cancel_futures=True)
    return (
        tuple(images[path] for path in sorted(images)),
        tuple(sorted(edges)),
        tuple(
            sorted(
                api_set_bindings,
                key=lambda item: (
                    item.importer_path,
                    item.contract,
                    item.schema_contract or "",
                    item.expected_host,
                    item.target_path or "",
                    item.delayed,
                ),
            )
        ),
        tuple(
            sorted(
                unavailable_delay_imports,
                key=lambda item: (item.importer_path, item.name),
            )
        ),
    )


def _resolve_pe_import(
    name: str,
    roots: Sequence[Path],
    *,
    directory_entries: dict[Path, dict[str, Path]],
    pe_validity: dict[Path, bool] | None = None,
) -> str:
    validity = {} if pe_validity is None else pe_validity
    for raw_root in roots:
        try:
            root = raw_root.resolve(strict=True)
        except OSError:
            continue
        if not root.is_dir() or root.is_symlink():
            continue
        entries = directory_entries.get(root)
        if entries is None:
            entries = {}
            try:
                for index, child in enumerate(root.iterdir()):
                    if index >= _MAX_OBSERVED_FILES:
                        raise DependencyObservationError(
                            "dependencies.file-limit",
                            "PE library search directory exceeds the observation limit",
                        )
                    key = child.name.casefold()
                    if key in entries and entries[key] != child:
                        raise DependencyObservationError(
                            "dependencies.pe-import-ambiguous",
                            "PE library search directory has ambiguous name "
                            f"{child.name}",
                        )
                    entries[key] = child
            except OSError as exc:
                raise DependencyObservationError(
                    "dependencies.pe-root-unreadable",
                    f"cannot inspect PE library search directory {root}",
                ) from exc
            directory_entries[root] = entries
        candidate = entries.get(name.casefold())
        if candidate is None:
            continue
        try:
            exact = candidate.resolve(strict=True)
        except OSError:
            continue
        is_pe = validity.get(exact)
        if is_pe is None:
            is_pe = not exact.is_symlink() and exact.is_file() and _is_pe(exact)
            validity[exact] = is_pe
        if not is_pe:
            continue
        return str(exact)
    raise DependencyObservationError(
        "dependencies.pe-import-unresolved",
        f"no exact PE image satisfies required import {name!r}",
    )


def _pe_ref(image: _PeImage) -> str:
    identity = canonical_identity({"pe_path": image.path, "pe_digest": image.digest})
    return f"urn:literate-ai:pe:{identity.digest}"


def _pe_component(
    image: _PeImage,
    ref: str,
    *,
    scopes: Sequence[str],
    unavailable_delay_imports: Sequence[str] = (),
) -> dict[str, object]:
    digest = image.digest.removeprefix("sha256:")
    return {
        "type": "file",
        "bom-ref": ref,
        "name": Path(image.path).name,
        "version": image.digest.replace(":", "-"),
        "hashes": [{"alg": "SHA-256", "content": digest}],
        "properties": [
            {"name": "literate-ai:dependency-kind", "value": "system"},
            *(
                {"name": "literate-ai:dependency-scope", "value": scope}
                for scope in sorted(set(scopes) | {"system"})
            ),
            {"name": "literate-ai:pe-path", "value": image.path},
            *(
                {
                    "name": "literate-ai:pe-import-edge",
                    "value": canonical_json_bytes(
                        {"name": name, "delay_load": delayed}
                    ).decode("utf-8"),
                }
                for name, delayed in image.imports
            ),
            *(
                {
                    "name": "literate-ai:pe-delay-import-unavailable",
                    "value": name,
                }
                for name in sorted(set(unavailable_delay_imports))
            ),
        ],
    }


def _resolve_pe_toolchain_input(command: Sequence[str]) -> Path:
    """Observe an explicitly selected PE DLL without treating it as a command.

    Windows BEAM ships its native runtime as a DLL. PATH/PATHEXT command
    discovery cannot resolve that payload; it must be an exact absolute file
    selection, with no arguments, links or reparse points.
    """
    if command and isinstance(command[0], str):
        path = Path(command[0])
        if path.suffix.casefold() == ".dll":
            try:
                if len(command) != 1 or not path.is_absolute() or ".." in path.parts:
                    raise ValueError("PE DLL selection must be one absolute path")
                require_safe_directory(path.parent)
                node = path.lstat()
                if (
                    stat_is_link_or_reparse(node)
                    or not stat.S_ISREG(node.st_mode)
                    or not _is_pe(path)
                ):
                    raise ValueError("PE DLL selection must be a regular PE file")
            except (OSError, ValueError, UnsafeFilesystemPathError) as exc:
                raise DependencyObservationError(
                    "dependencies.windows-toolchain-invalid",
                    "selected PE toolchain DLL is missing, unsafe or invalid",
                ) from exc
            return path.resolve()
    return _resolve_command(command)
