"""Passive authored metadata for initial placement, without source movement.

The input owners resolve catalogs and supply retained wrapper authority. This
renderer grants no custody, execution, passed parity, current review or receipt.
Its bounded bytes are consumed by the separately acknowledged transaction.
"""

from __future__ import annotations

from literate_ai.contracts import (
    ProjectDefinition,
    ProjectInitializationOrigin,
    RepositoryLineage,
    RepositoryParentSelection,
    canonical_json_bytes,
)
from literate_ai.projects import (
    DEFAULT_MAXIMUM_PROJECT_CONFIGURATION_BYTES,
    PROJECT_FILENAME,
    ProjectError,
    serialize_project_configuration,
)

from .project_initialization import (
    INITIALIZATION_BASELINE_FILE,
    INITIALIZATION_EMPTY_ROOTS,
    INITIALIZATION_ORIGIN_FILE,
    initialization_baseline_for_files,
    initialization_flavor_directories,
    render_initialization_document_files,
    render_initialization_template_files,
)
from .repository_catalogs import InheritedCatalogPlan, render_inherited_catalogs
from .repository_lineage import (
    REPOSITORY_LINEAGE_FILE,
    REPOSITORY_PARENT_FILE,
    serialize_repository_lineage,
)
from .retained_layout import (
    RETAINED_LAYOUT_PATH,
    RETAINED_LAYOUT_SCHEMA,
    RetainedLayoutDeclaration,
    RetainedLayoutSelection,
)
from .retained_layout_recovery import (
    RetainedLayoutMetadataIntent,
    _planned_directories,
    validate_initial_layout_metadata,
)


def render_initial_layout_metadata(
    *,
    definition: ProjectDefinition,
    origin: ProjectInitializationOrigin,
    parent_selection: RepositoryParentSelection,
    lineage: RepositoryLineage,
    catalogs: InheritedCatalogPlan,
    selection: RetainedLayoutSelection,
    retained_metadata: tuple[RetainedLayoutMetadataIntent, ...],
    materialized_at: str,
) -> tuple[RetainedLayoutMetadataIntent, ...]:
    """Compose one exact initial authored snapshot with pending qualification.

    Inherited catalog files replace the same packaged template coordinates as in
    legacy initialization. Every other duplicate refuses. Root ownership contains
    only final file coordinates, including its declaration and provisional
    baseline; canonical runtime provenance remains outside portable author intent.
    """

    if not isinstance(origin, ProjectInitializationOrigin):
        raise TypeError("Initial layout requires a typed initialization origin")
    if not isinstance(catalogs, InheritedCatalogPlan):
        raise TypeError("Initial layout requires a typed inherited catalog plan")
    manifest = serialize_project_configuration(definition)
    if len(manifest) > DEFAULT_MAXIMUM_PROJECT_CONFIGURATION_BYTES:
        raise ProjectError(
            "project.manifest_too_large", "project manifest exceeds the byte limit"
        )
    parent_content, lineage_content = serialize_repository_lineage(
        parent_selection, lineage
    )
    if catalogs.lineage != lineage:
        raise ValueError("Initial layout catalogs differ from repository lineage")
    if not isinstance(selection, RetainedLayoutSelection):
        raise TypeError("Initial layout requires a typed placement selection")
    RetainedLayoutSelection.from_values(
        selection.wrapper_component, selection.implementation_directory
    )
    if not isinstance(materialized_at, str) or not materialized_at:
        raise ValueError("Initial layout requires an explicit provenance timestamp")
    retained_metadata = validate_initial_layout_metadata(retained_metadata)
    if not any(
        item.path == selection.wrapper_component + "/component.md"
        for item in retained_metadata
    ):
        raise ValueError("Initial layout lacks selected wrapper authority")

    result: dict[str, RetainedLayoutMetadataIntent] = {}

    def add(item, *, replace_template=False):
        if item.path in result and not replace_template:
            raise ValueError("Initial layout metadata has duplicate coordinates")
        result[item.path] = item

    templates = render_initialization_template_files(
        initialization_flavor_directories(definition.default_flavor_selectors)
    )
    for item in templates:
        add(item)
    replaceable = {item.path for item in templates}
    if lineage.nodes:
        for item in render_inherited_catalogs(
            catalogs, materialized_at=materialized_at
        ):
            add(
                RetainedLayoutMetadataIntent(
                    item.destination, item.content, 0o755 if item.executable else 0o644
                ),
                replace_template=item.destination in replaceable,
            )
            replaceable.discard(item.destination)
    elif catalogs.items or catalogs.decisions:
        raise ValueError("Root lineage cannot supply inherited catalog items")

    for item in render_initialization_document_files(converted=True):
        add(item)
    for path, content in (
        (PROJECT_FILENAME, manifest),
        (REPOSITORY_PARENT_FILE, parent_content),
        (REPOSITORY_LINEAGE_FILE, lineage_content),
        (INITIALIZATION_ORIGIN_FILE, canonical_json_bytes(origin.to_dict()) + b"\n"),
    ):
        add(RetainedLayoutMetadataIntent(path, content))
    for item in retained_metadata:
        add(item)

    # The ordinary initializer preserves these potentially empty roots in Git.
    # Render their markers before ownership and baseline hashing so placement,
    # collisions and interrupted recovery all use the same finite file intents.
    for relative in INITIALIZATION_EMPTY_ROOTS:
        if not any(path.startswith(relative + "/") for path in result):
            add(RetainedLayoutMetadataIntent(relative + "/.gitkeep", b""))

    declaration = RetainedLayoutDeclaration.from_dict(
        {
            "schema": RETAINED_LAYOUT_SCHEMA,
            "wrapper_component": selection.wrapper_component,
            "implementation_directory": selection.implementation_directory,
            "framework_owned_paths": sorted(
                {*result, RETAINED_LAYOUT_PATH, INITIALIZATION_BASELINE_FILE}
            )
            if selection.implementation_directory == "."
            else [],
            "lineage": {"kind": "initial"},
        }
    )
    add(
        RetainedLayoutMetadataIntent(
            RETAINED_LAYOUT_PATH, canonical_json_bytes(declaration.to_dict()) + b"\n"
        )
    )
    files = validate_initial_layout_metadata(tuple(result.values()))
    baseline = initialization_baseline_for_files(
        origin, ((item.path, item.content) for item in files)
    )
    add(
        RetainedLayoutMetadataIntent(
            INITIALIZATION_BASELINE_FILE,
            canonical_json_bytes(baseline.to_dict()) + b"\n",
        )
    )
    files = validate_initial_layout_metadata(tuple(result.values()))
    _planned_directories((), (item.path for item in files))
    return files
