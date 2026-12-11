"""Linux ELF closure observation and readelf/ldconfig output parsers."""

from __future__ import annotations

import re
import shutil
import sys
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from literate_ai.adapters.linux_loader_paths import LinuxLoaderPaths
from literate_ai.adapters.user_paths import resolve_host_system_paths
from literate_ai.contracts import canonical_identity

from .observation_common import (
    _artifact_root,
    _explicit_artifact_files,
    _explicit_library_roots,
    _facade_attr,
    _file_component,
    _file_component_ref,
    _file_digest,
    _is_elf,
    _native_artifact_files,
    _native_dependency_edges,
    _normalized_observation,
    _ordered_unique,
    _resolve_command,
    _resolved_bound_tool,
    _run_bounded_tool,
)
from .observation_facts import (
    _INSPECTION_FACTS,
    _content_fact_key,
    _forget_inspection_facts,
    _remember_inspection_fact,
    _save_persistent_dependency_facts,
)
from .observation_npm_launcher import (
    _npm_launcher_dependencies,
    _npm_toolchain_launcher_dependencies,
)
from .types import DependencyObservationError, HostDependencyObservation


@dataclass(frozen=True, slots=True)
class _ElfImage:
    path: str
    exact_identity: str
    architecture: tuple[str, str]
    needed: tuple[str, ...]
    search_paths: tuple[str, ...]
    interpreter: str | None
    runpath_present: bool = False


class LinuxElfDependencyObserver:
    """Recursively inspect ELF imports without executing generated binaries."""

    def __init__(
        self,
        *,
        toolchain_commands: Sequence[Sequence[str]] = (),
        lifecycle_commands: Sequence[str] = (),
        library_roots: Sequence[Path] = (),
        loader_paths: LinuxLoaderPaths | None = None,
        artifact_files: Sequence[Path] | None = None,
        toolchain_runtime_paths: bool = False,
    ) -> None:
        self.toolchain_commands = tuple(tuple(item) for item in toolchain_commands)
        self.lifecycle_commands = tuple(lifecycle_commands)
        self.library_roots = _explicit_library_roots(library_roots)
        if loader_paths is not None and not isinstance(loader_paths, LinuxLoaderPaths):
            raise ValueError("Linux loader paths must be a typed projection")
        self.loader_paths = loader_paths
        if type(toolchain_runtime_paths) is not bool or (
            toolchain_runtime_paths and loader_paths is None
        ):
            raise ValueError(
                "Toolchain runtime paths require explicit loader authority"
            )
        self.toolchain_runtime_paths = toolchain_runtime_paths
        self._inspector_paths = ()
        self.artifact_files = _explicit_artifact_files(artifact_files)

    def observe(
        self, build: Mapping[str, object], *, root_ref: str
    ) -> HostDependencyObservation:
        if not sys.platform.startswith("linux"):
            raise DependencyObservationError(
                "dependencies.linux-host-required",
                "ELF dependency observation requires a Linux host",
            )
        readelf = _facade_attr("_resolved_bound_tool", _resolved_bound_tool)("readelf")
        self._inspector_paths = (str(readelf),)
        readelf_digest = _file_digest(readelf)
        ldconfig = _find_linux_ldconfig()
        ldconfig_digest = _file_digest(ldconfig)
        run_tool = _facade_attr("_run_bounded_tool", _run_bounded_tool)
        loader_cache = parse_ldconfig_cache(
            run_tool(ldconfig, ("-p",), code="dependencies.ldconfig-failed")
        )
        artifact_root = _artifact_root(build)
        seeds: dict[str, set[str]] = {}
        direct_seed_paths: set[str] = set()
        for path in _native_artifact_files(artifact_root, self.artifact_files, _is_elf):
            artifact_path = str(path.resolve())
            seeds.setdefault(artifact_path, set()).update({"runtime", "system"})
            direct_seed_paths.add(artifact_path)
        package_components: list[dict[str, object]] = []
        package_edges: list[tuple[str, str]] = []
        native_owners: dict[str, str] = {}
        launcher_runtime_edges: list[tuple[str, str]] = []
        for command in self.toolchain_commands:
            path = _resolve_command(command)
            if not _is_elf(path):
                observed = _npm_toolchain_launcher_dependencies(
                    path,
                    command[0],
                    root_ref=root_ref,
                    native_predicate=_is_elf,
                )
                if observed is None:
                    raise DependencyObservationError(
                        "dependencies.linux-toolchain-not-elf",
                        f"toolchain command {path} is not a direct ELF binary",
                    )
                observation, owners, runtime_edges = observed
                package_components.extend(observation.components)
                package_edges.extend(observation.edges)
                native_owners.update(owners)
                launcher_runtime_edges.extend(runtime_edges)
                for native in (*owners, *(edge[1] for edge in runtime_edges)):
                    seeds.setdefault(native, set()).update({"build", "toolchain"})
                continue
            path_text = str(path)
            seeds.setdefault(path_text, set()).update({"build", "toolchain"})
            direct_seed_paths.add(path_text)
        readelf_path = str(readelf)
        seeds.setdefault(readelf_path, set()).update({"build", "toolchain"})
        direct_seed_paths.add(readelf_path)
        ldconfig_ref = _file_component_ref(ldconfig, prefix="linux-loader-cache-tool")
        package_components.append(
            _file_component(
                ldconfig,
                ldconfig_ref,
                name="ldconfig-loader-cache-tool",
                scopes=("build", "toolchain"),
            )
        )
        package_edges.append((root_ref, ldconfig_ref))
        for command in self.lifecycle_commands:
            launcher = _resolve_command((command,))
            if _is_elf(launcher):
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
                native_predicate=_is_elf,
            )
            package_components.extend(observation.components)
            package_edges.extend(observation.edges)
            native_owners.update(owners)
            launcher_runtime_edges.extend(runtime_edges)
            for native in (*owners, *(edge[1] for edge in runtime_edges)):
                seeds.setdefault(native, set()).update({"build", "toolchain"})
        if not seeds:
            raise DependencyObservationError(
                "dependencies.linux-seed-missing",
                "no generated, runtime, compiler, or lifecycle ELF binary was observed",
            )
        images, image_edges = self._closure(
            readelf, seeds, loader_cache, readelf_digest=readelf_digest
        )
        if (
            _file_digest(readelf) != readelf_digest
            or _file_digest(ldconfig) != ldconfig_digest
        ):
            _forget_inspection_facts(readelf_digest)
            raise DependencyObservationError(
                "dependencies.linux-inspector-changed",
                "readelf or ldconfig changed during dependency observation",
            )
        refs = {image.path: _elf_ref(image) for image in images}
        components = [*package_components]
        components.extend(
            _elf_component(
                image,
                refs[image.path],
                scopes=tuple(sorted(seeds.get(image.path, {"system"}))),
            )
            for image in images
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
        _save_persistent_dependency_facts()
        return _normalized_observation(components, edges)

    def _closure(
        self,
        readelf: Path,
        seeds: Mapping[str, set[str]],
        loader_cache: Mapping[str, tuple[str, ...]],
        *,
        readelf_digest: str | None = None,
    ) -> tuple[tuple[_ElfImage, ...], tuple[tuple[str, str], ...]]:
        images: dict[str, _ElfImage] = {}
        edges: set[tuple[str, str]] = set()
        processed: set[tuple[str, str, bool]] = set()
        pending: deque[tuple[str, str, tuple[str, ...], bool]] = deque()
        for path, scopes in sorted(seeds.items()):
            selected_tool = (
                getattr(self, "toolchain_runtime_paths", False)
                and path not in getattr(self, "_inspector_paths", ())
                and "build" in scopes
            )
            runtime = self.loader_paths is not None and (
                "runtime" in scopes or selected_tool
            )
            pending.append((path, path, (), runtime))
            if runtime and "build" in scopes and not selected_tool:
                pending.append((path, path, (), False))
        while pending:
            path, seed, inherited, runtime = pending.popleft()
            context = (path, seed, runtime)
            if context in processed:
                continue
            processed.add(context)
            image = images.get(path)
            if image is None:
                image = _inspect_elf(readelf, Path(path), readelf_digest=readelf_digest)
                images[path] = image
            own_paths: list[str] = []
            for raw in image.search_paths:
                directory = re.sub(
                    r"\$(?:\{ORIGIN\}|ORIGIN(?![A-Za-z0-9_]))",
                    lambda _match, origin=str(Path(path).parent): origin,
                    raw,
                )
                if "$" in directory or not Path(directory).is_absolute():
                    raise DependencyObservationError(
                        "dependencies.elf-search-path-unsafe",
                        f"ELF image {path} declares an unmodeled loader search path",
                    )
                own_paths.append(directory)
            search_paths = _ordered_unique(
                (*own_paths, *(() if image.runpath_present else inherited))
            )
            child_inherited = inherited if image.runpath_present else search_paths
            environment_paths = (
                self.loader_paths.library
                if runtime and self.loader_paths is not None
                else ()
            )
            search_paths = (
                (*environment_paths, *search_paths)
                if image.runpath_present
                else (*search_paths, *environment_paths)
            )
            targets: list[str] = []
            if image.interpreter is not None:
                interpreter = _resolve_exact_elf_candidate(
                    (image.interpreter,),
                    image.architecture,
                    readelf,
                    readelf_digest=readelf_digest,
                )
                edges.add((path, interpreter))
                pending.append((interpreter, interpreter, (), runtime))
            for name in image.needed:
                expanded = re.sub(
                    r"\$(?:\{ORIGIN\}|ORIGIN(?![A-Za-z0-9_]))",
                    lambda _match, origin=str(Path(path).parent): origin,
                    name,
                )
                if "$" in expanded:
                    raise DependencyObservationError(
                        "dependencies.elf-import-token-unsupported",
                        f"ELF image {path} requires an unmodeled import token",
                    )
                if "/" in expanded or Path(expanded).is_absolute():
                    direct = Path(expanded)
                    if not direct.is_absolute():
                        raise DependencyObservationError(
                            "dependencies.elf-import-path-unsafe",
                            f"ELF image {path} requires an import relative to cwd",
                        )
                    targets.append(
                        _resolve_exact_elf_candidate(
                            (str(direct),),
                            image.architecture,
                            readelf,
                            readelf_digest=readelf_digest,
                        )
                    )
                    continue
                candidates = [str(Path(directory, name)) for directory in search_paths]
                candidates.extend(loader_cache.get(name, ()))
                if self.loader_paths is None:
                    candidates.extend(str(root / name) for root in self.library_roots)
                targets.append(
                    _resolve_exact_elf_candidate(
                        tuple(candidates),
                        image.architecture,
                        readelf,
                        readelf_digest=readelf_digest,
                    )
                )
            for target in targets:
                edges.add((path, target))
                if (target, seed, runtime) not in processed:
                    pending.append((target, seed, child_inherited, runtime))
        return tuple(images[path] for path in sorted(images)), tuple(sorted(edges))


def parse_readelf_dynamic(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Parse direct imports and this image's effective loader path tag."""

    needed = _ordered_unique(re.findall(r"\(NEEDED\).*?\[([^]]+)]", text))
    runpaths = re.findall(r"\(RUNPATH\).*?\[([^]]*)]", text)
    selected = runpaths if runpaths else re.findall(r"\(RPATH\).*?\[([^]]*)]", text)
    paths: list[str] = []
    for value in selected:
        if not value:
            continue
        entries = value.split(":")
        if any(not item for item in entries):
            raise DependencyObservationError(
                "dependencies.elf-search-path-unsafe",
                "ELF loader paths require an unmodeled current-directory entry",
            )
        paths.extend(entries)
    return needed, _ordered_unique(paths)


def parse_ldconfig_cache(text: str) -> dict[str, tuple[str, ...]]:
    """Parse ldconfig's loader-cache view without consulting target binaries."""

    result: dict[str, list[str]] = {}
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or "=>" not in stripped:
            continue
        match = re.fullmatch(r"([^\s]+)\s+\([^)]*\)\s+=>\s+(/\S+)", stripped)
        if match is None:
            raise DependencyObservationError(
                "dependencies.ldconfig-output-invalid",
                "ldconfig emitted an unrecognized cache entry",
            )
        name, path = match.groups()
        result.setdefault(name, []).append(path)
    if not result:
        raise DependencyObservationError(
            "dependencies.ldconfig-output-invalid",
            "ldconfig did not expose any loader-cache entries",
        )
    return {name: _ordered_unique(paths) for name, paths in sorted(result.items())}


def _find_linux_ldconfig() -> Path:
    candidates = [
        Path(item) for item in resolve_host_system_paths().linux_ldconfig_candidates
    ]
    found = shutil.which("ldconfig")
    if found is not None:
        candidates.append(Path(found))
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        if resolved.is_absolute() and not resolved.is_symlink() and resolved.is_file():
            return resolved
    raise DependencyObservationError(
        "dependencies.ldconfig-missing",
        "a safe exact ldconfig executable is required to prove the ELF closure",
    )


def _inspect_elf(
    readelf: Path, path: Path, *, readelf_digest: str | None = None
) -> _ElfImage:
    try:
        exact_path = path.resolve(strict=True)
    except OSError as exc:
        raise DependencyObservationError(
            "dependencies.elf-image-missing", f"ELF image {path} is unavailable"
        ) from exc
    if exact_path.is_symlink() or not exact_path.is_file() or not _is_elf(exact_path):
        raise DependencyObservationError(
            "dependencies.elf-image-invalid", f"ELF image {path} is unsafe or invalid"
        )
    image_digest = _file_digest(exact_path)
    key = _content_fact_key("elf-image", readelf_digest, exact_path, image_digest)
    cached = _INSPECTION_FACTS.get(key) if key is not None else None
    if cached is None:
        run_tool = _facade_attr("_run_bounded_tool", _run_bounded_tool)
        header = run_tool(
            readelf, ("-h", str(exact_path)), code="dependencies.readelf-header-failed"
        )
        architecture = _parse_readelf_architecture(header)
        if architecture is None:
            raise DependencyObservationError(
                "dependencies.readelf-header-invalid",
                f"readelf omitted the architecture of {exact_path}",
            )
        dynamic = run_tool(
            readelf, ("-d", str(exact_path)), code="dependencies.readelf-dynamic-failed"
        )
        needed, search_paths = parse_readelf_dynamic(dynamic)
        program_headers = run_tool(
            readelf, ("-l", str(exact_path)), code="dependencies.readelf-program-failed"
        )
        interpreter_match = re.search(
            r"\[Requesting program interpreter:\s*([^]]+)]", program_headers
        )
        notes = run_tool(
            readelf, ("-n", str(exact_path)), code="dependencies.readelf-notes-failed"
        )
        build_id = re.search(r"^\s*Build ID:\s*([0-9A-Fa-f]+)\s*$", notes, re.MULTILINE)
        cached = (
            build_id.group(1).casefold() if build_id is not None else None,
            architecture,
            needed,
            search_paths,
            bool(re.search(r"\(RUNPATH\)", dynamic)),
            (
                interpreter_match.group(1).strip()
                if interpreter_match is not None
                else None
            ),
        )
        if _file_digest(exact_path) != image_digest:
            raise DependencyObservationError(
                "dependencies.elf-image-changed",
                f"ELF image changed during inspection: {exact_path}",
            )
        if key is not None:
            _remember_inspection_fact(key, cached)
    build_id, architecture, needed, search_paths, runpath_present, interpreter = cached
    return _ElfImage(
        path=str(exact_path),
        exact_identity=(
            f"build-id:{build_id}" if build_id is not None else image_digest
        ),
        architecture=architecture,
        needed=needed,
        search_paths=search_paths,
        runpath_present=runpath_present,
        interpreter=interpreter,
    )


def _parse_readelf_architecture(header: str) -> tuple[str, str] | None:
    elf_class = re.search(r"^\s*Class:\s*(\S+)\s*$", header, re.MULTILINE)
    machine = re.search(r"^\s*Machine:\s*(.+?)\s*$", header, re.MULTILINE)
    if elf_class is None or machine is None:
        return None
    return (elf_class.group(1), machine.group(1))


def _resolve_exact_elf_candidate(
    candidates: Sequence[str],
    architecture: tuple[str, str],
    readelf: Path,
    *,
    readelf_digest: str | None = None,
) -> str:
    run_tool = _facade_attr("_run_bounded_tool", _run_bounded_tool)
    for raw in _ordered_unique(candidates):
        candidate = Path(raw)
        if not candidate.is_absolute() or not candidate.exists():
            continue
        try:
            exact = candidate.resolve(strict=True)
        except OSError:
            continue
        if exact.is_symlink() or not exact.is_file() or not _is_elf(exact):
            continue
        # A candidate's architecture is a fact of its bytes, so a cached header
        # is reused only for the same resolved path and content digest.
        key = _content_fact_key(
            "elf-header", readelf_digest, exact, _file_digest(exact)
        )
        if key is not None and key in _INSPECTION_FACTS:
            observed = _INSPECTION_FACTS[key]
        else:
            observed = _parse_readelf_architecture(
                run_tool(
                    readelf,
                    ("-h", str(exact)),
                    code="dependencies.readelf-header-failed",
                )
            )
            if key is not None and key == _content_fact_key(
                "elf-header", readelf_digest, exact, _file_digest(exact)
            ):
                _remember_inspection_fact(key, observed)
        if observed == architecture:
            return str(exact)
    raise DependencyObservationError(
        "dependencies.elf-import-unresolved",
        "no architecture-compatible exact ELF image satisfies a required import",
    )


def _elf_ref(image: _ElfImage) -> str:
    identity = canonical_identity(
        {
            "elf_path": image.path,
            "elf_identity": image.exact_identity,
            "architecture": list(image.architecture),
        }
    )
    return f"urn:literate-ai:elf:{identity.digest}"


def _elf_component(
    image: _ElfImage, ref: str, *, scopes: Sequence[str]
) -> dict[str, object]:
    digest = _file_digest(Path(image.path)).removeprefix("sha256:")
    return {
        "type": "file",
        "bom-ref": ref,
        "name": Path(image.path).name,
        "version": image.exact_identity.replace(":", "-"),
        "hashes": [{"alg": "SHA-256", "content": digest}],
        "properties": [
            {"name": "literate-ai:dependency-kind", "value": "system"},
            *(
                {"name": "literate-ai:dependency-scope", "value": scope}
                for scope in sorted(set(scopes) | {"system"})
            ),
            {"name": "literate-ai:elf-path", "value": image.path},
            {
                "name": "literate-ai:elf-architecture",
                "value": "/".join(image.architecture),
            },
        ],
    }
