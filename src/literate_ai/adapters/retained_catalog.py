"""Read-only catalog admission for an actual declared retained layout.

This selects authority inputs, never source exclusions for execution or writes.
Root ownership is exact-file intent; directory ownership never expands to all
files beneath a shared catalog directory. Undeclared projects keep their readers.
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import (
    UnsafeFilesystemPathError,
    path_is_link_or_reparse,
    require_safe_directory,
)
from literate_ai.contracts import canonical_identity
from literate_ai.projects import (
    PinnedInputClosure,
    ProjectConfigurationStore,
    ProjectError,
)

from .retained_layout import (
    RETAINED_LAYOUT_PATH,
    ResolvedRetainedLayout,
    read_retained_layout_declaration,
    resolve_structural_layout,
)


@dataclass(frozen=True)
class SelectedCatalogNamespace:
    root: Path
    layout: ResolvedRetainedLayout
    _closure: PinnedInputClosure
    _admitted: frozenset[Path]
    _lift_content: bytes

    @property
    def coordinate_identity(self) -> str:
        # Generated metadata may contain the authority graph's own hash. Its
        # finite ownership paths cannot feed that hash back into the graph.
        # Full declaration bytes still bind each discovery and source evidence.
        return canonical_identity(
            {
                "schema": "literate-ai/retained-catalog-coordinates@1",
                "wrapper_component": self.layout.wrapper_component,
                "implementation_directory": self.layout.implementation_directory,
            }
        ).uri

    def admits(self, path: Path) -> bool:
        """Decide before inspecting a node that may belong to original source."""
        path = Path(path).absolute()
        if not path.is_relative_to(self.root):
            return False
        if self.layout.implementation_directory == ".":
            return path in self._admitted
        implementation = self.layout.implementation_root
        return path != implementation and not path.is_relative_to(implementation)

    def require_current(self) -> None:
        self._closure.require_unchanged()
        if (
            resolve_structural_layout(self.root, json.loads(self._lift_content))
            != self.layout
        ):
            raise ProjectError(
                "project.catalog_layout_changed", "retained catalog layout changed"
            )
        self._closure.require_unchanged()

    def include_in(self, closure: PinnedInputClosure) -> None:
        """Keep catalog-role inputs current alongside a consumer's own files."""
        closure.include(self._closure)

    def walk(self, directory: Path):
        """Yield admitted direct nodes without entering retained subtrees."""
        directory = Path(directory).absolute()
        require_safe_directory(directory)
        self.require_current()
        pending = [directory]
        membership: dict[Path, tuple[str, ...]] = {}
        while pending:
            current = pending.pop()
            names = []
            with os.scandir(current) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    if not self.admits(path):
                        continue
                    names.append(entry.name)
                    metadata = entry.stat(follow_symlinks=False)
                    if path_is_link_or_reparse(path) or not (
                        stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode)
                    ):
                        raise ProjectError(
                            "project.catalog_unsafe",
                            "declared catalog authority must use direct regular nodes",
                        )
                    yield path
                    if stat.S_ISDIR(metadata.st_mode):
                        require_safe_directory(path)
                        pending.append(path)
            membership[current] = tuple(sorted(names))
        for current, expected in membership.items():
            require_safe_directory(current)
            with os.scandir(current) as entries:
                actual = tuple(
                    sorted(
                        entry.name for entry in entries if self.admits(Path(entry.path))
                    )
                )
            if actual != expected:
                raise ProjectError(
                    "project.catalog_membership_changed", "catalog membership changed"
                )
        self.require_current()


def selected_catalog_namespace(project_root: Path) -> SelectedCatalogNamespace | None:
    """Resolve actual author intent; missing/invalid evidence never downgrades it."""
    root = Path(project_root).absolute()
    try:
        context = ProjectConfigurationStore.context(root)
        declaration = read_retained_layout_declaration(root)
        if declaration is None:
            lift_path = context.framework_path(".literate/legacy-lift-shift.json")
            if lift_path.is_file() and not path_is_link_or_reparse(lift_path):
                try:
                    content = PinnedInputClosure().pin(
                        lift_path, boundary=root, label="legacy-lift"
                    )
                    legacy_lift = json.loads(content)
                except (ValueError, ProjectError):
                    legacy_lift = None
                if isinstance(legacy_lift, dict) and "layout_identity" in legacy_lift:
                    raise ValueError("declared retained layout is missing")
            return None
        closure = PinnedInputClosure(
            maximum_files=5,
            maximum_file_bytes=16 * 1024 * 1024,
            maximum_total_bytes=80 * 1024 * 1024,
        )
        closure.pin(
            context.framework_path(RETAINED_LAYOUT_PATH),
            boundary=root,
            label="retained-layout",
        )
        closure.pin(context.manifest_path, boundary=root, label="project")
        lift_content = closure.pin(
            context.framework_path(".literate/legacy-lift-shift.json"),
            boundary=root,
            label="retained-lift",
        )
        lift = json.loads(lift_content)
        if not isinstance(lift, dict):
            raise ValueError("retained lift record must be an object")
        if declaration.implementation_directory == ".":
            closure.pin(
                context.framework_path(".literate/initialization-baseline.json"),
                boundary=root,
                label="initialization-baseline",
            )
        layout = resolve_structural_layout(root, lift)
        closure.pin(
            layout.wrapper_root / "component.md",
            boundary=root,
            label="retained-wrapper",
        )
        if layout.layout_identity != declaration.identity:
            raise ValueError("retained catalog layout changed during capture")
        admitted: set[Path] = {root}
        for relative in layout.framework_owned_paths:
            path = root.joinpath(*relative.split("/"))
            admitted.add(path)
            admitted.update(
                parent for parent in path.parents if parent.is_relative_to(root)
            )
        closure.require_unchanged()
        result = SelectedCatalogNamespace(
            root, layout, closure, frozenset(admitted), lift_content
        )
        result.require_current()
        return result
    except (OSError, UnicodeError, ValueError, UnsafeFilesystemPathError) as exc:
        raise ProjectError(
            "project.catalog_layout_invalid",
            "declared retained catalog layout is unavailable or inconsistent",
        ) from exc
