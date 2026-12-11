"""Installed Python distribution closure observation and optional declarations."""

from __future__ import annotations

import importlib.metadata
import re
from collections import deque
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from packaging.markers import default_environment
from packaging.requirements import InvalidRequirement, Requirement

from literate_ai.contracts import canonical_identity, canonical_json_bytes

from .observation_common import (
    _MAX_OBSERVED_FILES,
    _file_digest,
    _normalized_observation,
)
from .types import (
    DependencyObservationError,
    HostDependencyObservation,
    _normalized_package_name,
)


def observe_installed_python_distributions(
    requirements: Sequence[str], *, root_ref: str
) -> HostDependencyObservation:
    """Resolve exact installed Python distributions, files, and parent edges.

    This is intentionally an installed-environment observation rather than a package
    index query.  It is usable before a build to populate a SOURCE BOM and again at
    resolution time to prove that the exact package closure did not drift.
    """

    environment = default_environment()
    pending: deque[tuple[str, Requirement]] = deque()
    direct_requirements: dict[str, set[str]] = {}
    for raw in requirements:
        try:
            requirement = Requirement(raw)
        except InvalidRequirement as exc:
            raise DependencyObservationError(
                "dependencies.python-requirement-invalid",
                f"Python dependency requirement is invalid: {raw!r}",
            ) from exc
        if requirement.marker is not None and not requirement.marker.evaluate(
            {**environment, "extra": ""}
        ):
            continue
        direct_requirements.setdefault(
            _normalized_package_name(requirement.name), set()
        ).add(str(requirement))
        pending.append((root_ref, requirement))

    components: dict[str, dict[str, object]] = {}
    edges: set[tuple[str, str]] = set()
    activated_extras: dict[str, set[str]] = {}
    processed_states: set[tuple[str, tuple[str, ...]]] = set()
    distributions: dict[str, importlib.metadata.Distribution] = {}
    while pending:
        parent_ref, requirement = pending.popleft()
        coordinate = _normalized_package_name(requirement.name)
        try:
            distribution = distributions.setdefault(
                coordinate, importlib.metadata.distribution(requirement.name)
            )
        except importlib.metadata.PackageNotFoundError as exc:
            raise DependencyObservationError(
                "dependencies.python-distribution-missing",
                f"required Python distribution {requirement.name!r} is not installed",
            ) from exc
        if requirement.specifier and not requirement.specifier.contains(
            distribution.version, prereleases=True
        ):
            raise DependencyObservationError(
                "dependencies.python-distribution-version-mismatch",
                f"installed Python distribution {requirement.name!r} "
                f"at {distribution.version} does not satisfy {requirement.specifier}",
            )
        metadata_name = distribution.metadata.get("Name")
        if not isinstance(metadata_name, str) or not metadata_name.strip():
            raise DependencyObservationError(
                "dependencies.python-distribution-name-missing",
                "installed Python distribution metadata lacks its package name",
            )
        canonical_name = _normalized_package_name(metadata_name)
        if canonical_name != coordinate:
            raise DependencyObservationError(
                "dependencies.python-distribution-name-mismatch",
                "installed Python distribution metadata names another package",
            )
        ref = f"pkg:pypi/{canonical_name}"
        edges.add((parent_ref, ref))
        component = _python_distribution_component(distribution, ref=ref)
        existing = components.get(ref)
        if existing is not None and existing != component:
            raise DependencyObservationError(
                "dependencies.python-distribution-drift",
                f"Python distribution {canonical_name!r} changed during observation",
            )
        components[ref] = component

        extras = activated_extras.setdefault(canonical_name, set())
        extras.update(str(item) for item in requirement.extras)
        state = (canonical_name, tuple(sorted(extras)))
        if state in processed_states:
            continue
        processed_states.add(state)
        marker_extras = tuple(sorted(extras)) or ("",)
        for raw_child in distribution.requires or ():
            try:
                child = Requirement(raw_child)
            except InvalidRequirement as exc:
                raise DependencyObservationError(
                    "dependencies.python-metadata-invalid",
                    f"installed Python distribution {canonical_name!r} has an "
                    "invalid dependency requirement",
                ) from exc
            if child.marker is not None and not any(
                child.marker.evaluate({**environment, "extra": extra})
                for extra in marker_extras
            ):
                continue
            pending.append((ref, child))

    for coordinate, declared in direct_requirements.items():
        ref = f"pkg:pypi/{coordinate}"
        component = components.get(ref)
        if component is None:
            raise DependencyObservationError(
                "dependencies.python-direct-distribution-missing",
                "declared Python dependency is absent from the installed closure",
            )
        properties = component.get("properties")
        if not isinstance(properties, list):
            raise DependencyObservationError(
                "dependencies.python-distribution-evidence-invalid",
                "installed Python dependency lacks typed evidence properties",
            )
        component["properties"] = [
            *properties,
            *(
                {
                    "name": "literate-ai:python-declared-requirement",
                    "value": requirement,
                }
                for requirement in sorted(declared)
            ),
        ]

    return _normalized_observation(tuple(components.values()), tuple(edges))


def declare_optional_python_distributions(
    requirements_by_group: Mapping[str, Sequence[str]],
    *,
    imported_names: Sequence[str],
    root_ref: str,
    import_names_by_distribution: Mapping[str, Sequence[str]] | None = None,
) -> HostDependencyObservation:
    """Describe exact optional distributions imported by a source tree.

    Optional imports belong in SOURCE authority even when the corresponding extra is
    not installed in the core verification environment. Only exact requirements can
    make that claim without querying an index or inventing a resolved version.
    """

    environment = default_environment()
    imported = {_normalized_package_name(item) for item in imported_names}
    declared_aliases: dict[str, set[str]] = {}
    for raw_coordinate, raw_aliases in (import_names_by_distribution or {}).items():
        if (
            not isinstance(raw_coordinate, str)
            or not raw_coordinate.strip()
            or isinstance(raw_aliases, (str, bytes))
            or any(
                not isinstance(item, str) or not item.strip() for item in raw_aliases
            )
        ):
            raise DependencyObservationError(
                "dependencies.python-optional-import-alias-invalid",
                "optional Python distribution import aliases are invalid",
            )
        declared_aliases[_normalized_package_name(raw_coordinate)] = {
            _normalized_package_name(item) for item in raw_aliases
        }
    selected: dict[str, dict[str, object]] = {}
    declarations: dict[str, set[tuple[str, str]]] = {}
    import_aliases: dict[str, set[str]] = {}
    installed_aliases: dict[str, tuple[importlib.metadata.Distribution, set[str]]] = {}
    for group, raw_requirements in sorted(requirements_by_group.items()):
        if not isinstance(group, str) or not group.strip():
            raise DependencyObservationError(
                "dependencies.python-optional-group-invalid",
                "Python optional dependency group name is invalid",
            )
        if isinstance(raw_requirements, (str, bytes)):
            raise DependencyObservationError(
                "dependencies.python-optional-group-invalid",
                f"Python optional dependency group {group!r} is not a list",
            )
        for raw in raw_requirements:
            if not isinstance(raw, str) or not raw.strip():
                raise DependencyObservationError(
                    "dependencies.python-optional-requirement-invalid",
                    f"Python optional dependency group {group!r} contains an "
                    "invalid requirement",
                )
            try:
                requirement = Requirement(raw)
            except InvalidRequirement as exc:
                raise DependencyObservationError(
                    "dependencies.python-optional-requirement-invalid",
                    f"Python optional dependency requirement is invalid: {raw!r}",
                ) from exc
            if requirement.marker is not None and not requirement.marker.evaluate(
                {**environment, "extra": group}
            ):
                continue
            coordinate = _normalized_package_name(requirement.name)
            distribution: importlib.metadata.Distribution | None = None
            matched_imports = (
                {coordinate} | declared_aliases.get(coordinate, set())
            ).intersection(imported)
            if not matched_imports:
                installed = installed_aliases.get(coordinate)
                if installed is None:
                    try:
                        distribution = importlib.metadata.distribution(requirement.name)
                    except importlib.metadata.PackageNotFoundError:
                        distribution = None
                    aliases = (
                        set()
                        if distribution is None
                        else _installed_python_import_aliases(distribution, imported)
                    )
                    if distribution is not None:
                        installed_aliases[coordinate] = (distribution, aliases)
                else:
                    distribution, aliases = installed
                if distribution is not None:
                    metadata_name = distribution.metadata.get("Name")
                    if (
                        not isinstance(metadata_name, str)
                        or _normalized_package_name(metadata_name) != coordinate
                    ):
                        raise DependencyObservationError(
                            "dependencies.python-distribution-name-mismatch",
                            "installed optional Python distribution metadata names "
                            "another package",
                        )
                    matched_imports.update(
                        _normalized_package_name(item) for item in aliases
                    )
                    matched_imports.intersection_update(imported)
            if not matched_imports:
                continue
            specifiers = tuple(requirement.specifier)
            if (
                len(specifiers) != 1
                or specifiers[0].operator != "=="
                or "*" in specifiers[0].version
            ):
                raise DependencyObservationError(
                    "dependencies.python-optional-requirement-unpinned",
                    f"imported optional Python distribution {requirement.name!r} "
                    "must have one exact == version",
                )
            version = specifiers[0].version
            if distribution is not None and distribution.version != version:
                raise DependencyObservationError(
                    "dependencies.python-distribution-version-mismatch",
                    f"installed optional Python distribution {requirement.name!r} "
                    f"at {distribution.version} does not satisfy "
                    f"{requirement.specifier}",
                )
            ref = f"pkg:pypi/{coordinate}"
            existing = selected.get(ref)
            if existing is not None and existing["version"] != version:
                raise DependencyObservationError(
                    "dependencies.python-optional-requirement-conflict",
                    f"optional Python distribution {requirement.name!r} has "
                    "conflicting exact versions",
                )
            selected.setdefault(
                ref,
                {
                    "type": "library",
                    "bom-ref": ref,
                    "name": coordinate,
                    "version": version,
                    "purl": f"pkg:pypi/{coordinate}@{version}",
                    "isExternal": True,
                    "scope": "optional",
                },
            )
            declarations.setdefault(ref, set()).add((group, str(requirement)))
            import_aliases.setdefault(ref, set()).update(matched_imports)

    components: list[dict[str, object]] = []
    for ref, component in sorted(selected.items()):
        records = sorted(declarations[ref])
        component["properties"] = [
            {"name": "literate-ai:dependency-kind", "value": "package"},
            {"name": "literate-ai:dependency-scope", "value": "runtime"},
            *(
                {
                    "name": "literate-ai:python-declared-requirement",
                    "value": requirement,
                }
                for _group, requirement in records
            ),
            *(
                {
                    "name": "literate-ai:python-optional-requirement",
                    "value": canonical_json_bytes(
                        {"group": group, "requirement": requirement}
                    ).decode("utf-8"),
                }
                for group, requirement in records
            ),
            *(
                {
                    "name": "literate-ai:python-top-level-import",
                    "value": alias,
                }
                for alias in sorted(import_aliases[ref])
            ),
        ]
        components.append(component)
    return _normalized_observation(
        components, tuple((root_ref, str(item["bom-ref"])) for item in components)
    )


def installed_python_distribution_payload(
    distribution: importlib.metadata.Distribution,
) -> tuple[tuple[PurePosixPath, Path], ...]:
    """Return the exact installed package payload, excluding derived bytecode caches.

    ``pip`` can add interpreter-generated ``.pyc`` entries to ``RECORD``.  When
    ``PYTHONPYCACHEPREFIX`` is outside the environment those entries legitimately
    traverse beyond ``site-packages`` and are not portable installation payload.
    Source files and ``RECORD`` remain authoritative, so bytecode is regenerated by
    the selected interpreter.  Every other recorded path remains exact and bounded by
    the projection consumer; an unrelated escaping path is never silently admitted.
    """

    metadata_name = distribution.metadata.get("Name")
    if not isinstance(metadata_name, str) or not metadata_name.strip():
        raise DependencyObservationError(
            "dependencies.python-distribution-name-missing",
            "installed Python distribution metadata lacks its package name",
        )
    name = _normalized_package_name(metadata_name)
    recorded = tuple(
        (raw_entry, PurePosixPath(str(raw_entry)))
        for raw_entry in distribution.files or ()
    )
    source_entries = tuple(
        entry for _raw_entry, entry in recorded if entry.suffix.casefold() == ".py"
    )
    paths: list[tuple[PurePosixPath, Path]] = []
    for raw_entry, entry in recorded:
        if _is_derived_python_bytecode(entry, source_entries):
            continue
        if entry.is_absolute() or not entry.parts:
            raise DependencyObservationError(
                "dependencies.python-distribution-path-invalid",
                f"installed Python distribution {name!r} contains an invalid path",
            )
        path = Path(distribution.locate_file(raw_entry))
        if path.is_symlink() or not path.is_file():
            raise DependencyObservationError(
                "dependencies.python-distribution-file-unsafe",
                f"installed Python distribution {name!r} contains an unsafe file",
            )
        paths.append((entry, path.resolve(strict=True)))
    if not paths or len(paths) > _MAX_OBSERVED_FILES:
        raise DependencyObservationError(
            "dependencies.python-distribution-files-invalid",
            f"installed Python distribution {name!r} has no bounded file inventory",
        )
    return tuple(sorted(paths, key=lambda item: item[0].as_posix()))


def _installed_python_import_aliases(
    distribution: importlib.metadata.Distribution, imported: set[str]
) -> set[str]:
    """Derive only relevant aliases from recorded, present distribution files."""

    aliases: set[str] = set()
    for raw_entry in distribution.files or ():
        entry = PurePosixPath(str(raw_entry))
        if entry.is_absolute() or not entry.parts:
            raise DependencyObservationError(
                "dependencies.python-distribution-path-invalid",
                "installed optional Python distribution contains an invalid path",
            )
        if entry.suffix not in {".py", ".so", ".pyd"}:
            continue
        candidate = (
            entry.parts[0] if len(entry.parts) > 1 else entry.name.split(".", 1)[0]
        )
        normalized = _normalized_package_name(candidate)
        if not candidate.isidentifier() or normalized not in imported:
            continue
        path = Path(distribution.locate_file(raw_entry))
        if path.is_symlink() or not path.is_file():
            raise DependencyObservationError(
                "dependencies.python-distribution-file-unsafe",
                "installed optional Python distribution contains an unsafe file",
            )
        aliases.add(normalized)
    return aliases


def _is_derived_python_bytecode(
    entry: PurePosixPath, source_entries: Sequence[PurePosixPath]
) -> bool:
    """Recognize cache bytecode only when its corresponding source is recorded."""

    if entry.suffix.casefold() not in {".pyc", ".pyo"}:
        return False
    filename = entry.name
    tagged = re.fullmatch(
        r"(?P<stem>.+)\.[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)*"
        r"(?:\.opt-[0-9]+)?\.py[co]",
        filename,
    )
    source_name = f"{tagged.group('stem')}.py" if tagged is not None else filename[:-1]
    bytecode_parts = tuple(
        part for part in (*entry.parts[:-1], source_name) if part != "__pycache__"
    )
    return any(
        len(source.parts) <= len(bytecode_parts)
        and bytecode_parts[-len(source.parts) :] == source.parts
        for source in source_entries
    )


def _python_import_names_from_payload(
    paths: Sequence[tuple[PurePosixPath, Path]],
) -> set[str]:
    import_names: set[str] = set()
    for relative, _path in paths:
        if relative.suffix not in {".py", ".so", ".pyd"}:
            continue
        candidate = (
            relative.parts[0]
            if len(relative.parts) > 1
            else relative.name.split(".", 1)[0]
        )
        if candidate.isidentifier():
            import_names.add(candidate)
    return import_names


def _python_distribution_component(
    distribution: importlib.metadata.Distribution, *, ref: str
) -> dict[str, object]:
    metadata_name = distribution.metadata.get("Name")
    if not isinstance(metadata_name, str) or not metadata_name.strip():
        raise DependencyObservationError(
            "dependencies.python-distribution-name-missing",
            "installed Python distribution metadata lacks its package name",
        )
    name = _normalized_package_name(metadata_name)
    paths = installed_python_distribution_payload(distribution)
    files = [(relative.as_posix(), _file_digest(path)) for relative, path in paths]
    # Derive import aliases from the exact captured payload, never from ambient
    # import lookup or unchecked top_level.txt claims. Namespace packages count;
    # metadata, data-only directories and type stubs do not establish imports.
    import_names = _python_import_names_from_payload(paths)
    tree_identity = canonical_identity(
        {"name": name, "version": distribution.version, "files": files}
    )
    for (relative, path), (recorded_relative, digest) in zip(paths, files, strict=True):
        if relative.as_posix() != recorded_relative or _file_digest(path) != digest:
            raise DependencyObservationError(
                "dependencies.python-distribution-changed",
                f"installed Python distribution {name!r} changed during observation",
            )
    return {
        "type": "library",
        "bom-ref": ref,
        "name": name,
        "version": distribution.version,
        "purl": f"pkg:pypi/{name}@{distribution.version}",
        "hashes": [{"alg": "SHA-256", "content": tree_identity.digest}],
        "properties": [
            {"name": "literate-ai:dependency-kind", "value": "package"},
            {"name": "literate-ai:dependency-scope", "value": "runtime"},
            {
                "name": "literate-ai:python-installed-tree-identity",
                "value": tree_identity.uri,
            },
            *(
                {"name": "literate-ai:python-top-level-import", "value": alias}
                for alias in sorted(import_names)
            ),
        ],
    }
