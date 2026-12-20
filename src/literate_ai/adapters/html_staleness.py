"""Observe declared HTML without cache access, publication, network, or new clocks.

A current input hash is necessary but insufficient: compare completed bytes with
the existing pure emitter at the retained timestamp. Old provenance is parsed
independently of current markup so an older renderer can be reported as stale.
These are snapshot/race checks, not isolation from another privileged process.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from literate_ai._filesystem import (
    UnsafeFilesystemPathError,
    require_safe_directory,
    stat_is_link_or_reparse,
)
from literate_ai.adapters import html_dag_view, html_emitter, html_source_excerpts
from literate_ai.adapters.component_lock_planning import (
    ComponentLockPlanningError,
    component_catalog_manifest_paths,
)
from literate_ai.adapters.html_emitter import (
    HtmlRenderInputs,
    _emit_inputs,
    load_html_inputs,
)
from literate_ai.adapters.html_framework import (
    HtmlFrameworkObservation,
    _file_signature,
    _verify_bound_file,
    html_framework_observation_scope,
    observe_html_framework,
    require_current_html_framework,
)
from literate_ai.adapters.html_publication import (
    OutputSnapshot,
    html_output_path,
    read_output,
)
from literate_ai.adapters.legacy_generation_catalog import (
    _READ_ONLY_FLAVOR_OBSERVATIONS,
    LegacyFlavorGraphObservation,
    read_only_flavor_graph_observations,
    scoped_flavor_graph_observation,
)
from literate_ai.contracts.catalog_imports import CatalogImportsFile
from literate_ai.contracts.html_observability import (
    HtmlProvenance,
    HtmlRenderRefusal,
    HtmlRenderRequest,
    HtmlStalenessReport,
    render_inputs_identity,
)
from literate_ai.projects import (
    ProjectConfigurationStore,
    ProjectError,
    discover_project,
)
from literate_ai.schema_catalog import SchemaCatalogError, schema_path

_BINDABLE_SURFACES = frozenset({"authority-graph", "workflow-routing"})
_MAXIMUM_SCAN_ENTRIES = 65536
_OPTIONAL_METADATA_FILES = (
    ".literate/repository-parent.json",
    ".literate/repository-lineage.json",
    ".literate/initialization-baseline.json",
    ".literate/catalog-imports.json",
    ".literate/skill-mixins.json",
)


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate provenance JSON field")
        value[key] = item
    return value


def _capture_bound_file(path: Path) -> tuple[str, int, tuple[int, ...]]:
    require_safe_directory(path.parent)
    before = path.lstat()
    if stat_is_link_or_reparse(before) or not stat.S_ISREG(before.st_mode):
        raise ValueError("HTML verification input is not a direct regular file")
    before_sig = _file_signature(before)
    flags = os.O_RDONLY
    for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_BINARY", "O_CLOEXEC"):
        flags |= getattr(os, name, 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or _file_signature(opened) != before_sig:
            raise ValueError("HTML verification input changed before reading")
        hasher = hashlib.sha256()
        total = 0
        remaining = before.st_size + 1
        while remaining:
            chunk = os.read(descriptor, min(remaining, 1024 * 1024))
            if not chunk:
                break
            hasher.update(chunk)
            total += len(chunk)
            remaining -= len(chunk)
        after = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    require_safe_directory(path.parent)
    named = path.lstat()
    if (
        total != before.st_size
        or stat_is_link_or_reparse(named)
        or not stat.S_ISREG(named.st_mode)
        or _file_signature(after) != before_sig
        or _file_signature(named) != before_sig
    ):
        raise ValueError("HTML verification input changed while reading")
    return f"sha256:{hasher.hexdigest()}", total, before_sig


def _scan_named_files(
    roots: Sequence[Path],
    names: tuple[str, ...],
    *,
    boundary: Path,
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    target_names = frozenset(names)
    discovered: list[Path] = []
    missing_roots: list[Path] = []
    scanned = 0
    for configured in roots:
        if not os.path.lexists(configured):
            missing_roots.append(configured)
            continue
        require_safe_directory(configured)
        root = configured.resolve(strict=True)
        if not root.is_relative_to(boundary):
            raise ValueError("declared catalog root escapes the selected project")
        pending = [root]
        while pending:
            directory = pending.pop()
            require_safe_directory(directory)
            with os.scandir(directory) as entries:
                for entry in sorted(entries, key=lambda item: item.name):
                    scanned += 1
                    if scanned > _MAXIMUM_SCAN_ENTRIES:
                        raise ValueError("catalog scan exceeded observability bound")
                    entry_path = Path(entry.path)
                    if entry.is_symlink():
                        if entry.name in target_names or entry_path.is_dir():
                            raise ValueError(
                                "declared catalog contains a symbolic link"
                            )
                        continue
                    node = entry.stat(follow_symlinks=False)
                    if stat_is_link_or_reparse(node):
                        if entry.name in target_names or stat.S_ISDIR(node.st_mode):
                            raise ValueError(
                                "declared catalog contains a reparse point"
                            )
                        continue
                    if stat.S_ISDIR(node.st_mode):
                        pending.append(entry_path)
                    elif stat.S_ISREG(node.st_mode) and entry.name in target_names:
                        discovered.append(entry_path)
    return tuple(sorted(discovered)), tuple(sorted(missing_roots))


def _record_optional_path(
    path: Path,
    bound: dict[Path, tuple[str, int, tuple[int, ...]]],
    absent: set[Path],
) -> None:
    if os.path.lexists(path):
        if path not in bound:
            bound[path] = _capture_bound_file(path)
    else:
        absent.add(path)


def _nearer_manifest_absences(selected: Path, project_root: Path) -> tuple[Path, ...]:
    absent: list[Path] = []
    current = selected
    while current != project_root and current.parent != current:
        for candidate in (
            current / "literate.project.json",
            current / "litai" / "literate.project.json",
        ):
            if os.path.lexists(candidate):
                raise ValueError("nearer project manifest appeared")
            absent.append(candidate)
        current = current.parent
    return tuple(absent)


@dataclass(frozen=True, slots=True, init=False)
class _BoundHtmlInputsObservation:
    """Operation-scoped input snapshot; every reuse verifies exact current bytes."""

    inputs: HtmlRenderInputs
    _selected_root: Path
    _project_root: Path
    _surface_id: str
    _scale_limits: Any
    _bound_files: tuple[tuple[Path, str, int, tuple[int, ...]], ...]
    _absent_paths: tuple[Path, ...]
    _component_roots: tuple[Path, ...]
    _component_manifests: tuple[Path, ...]
    _catalog_scans: tuple[
        tuple[
            tuple[Path, ...],
            tuple[str, ...],
            tuple[tuple[Path, ...], tuple[Path, ...]],
        ],
        ...,
    ]
    _flavor_roots: tuple[Path, ...]
    _flavor_observation: LegacyFlavorGraphObservation | None

    def __init__(self) -> None:
        raise TypeError("HTML input observations require filesystem capture")

    def __reduce__(self) -> tuple[Any, ...]:
        raise TypeError("HTML input observations cannot be transported")

    @classmethod
    def capture(
        cls,
        selected_root: Path,
        request: HtmlRenderRequest,
        inputs: HtmlRenderInputs,
        framework: HtmlFrameworkObservation,
    ) -> _BoundHtmlInputsObservation:
        del framework
        project = discover_project(selected_root)
        if project is None:
            raise ValueError("project is unavailable")
        project_root = project.root.resolve(strict=True)
        framework_root = project.framework_root.resolve(strict=True)
        require_safe_directory(project_root)
        require_safe_directory(framework_root)

        bound: dict[Path, tuple[str, int, tuple[int, ...]]] = {}
        absent: set[Path] = set(_nearer_manifest_absences(selected_root, project_root))

        for candidate in (
            project_root / "literate.project.json",
            project_root / "litai" / "literate.project.json",
        ):
            _record_optional_path(candidate, bound, absent)
        manifest_path = ProjectConfigurationStore.manifest_path(project_root).resolve(
            strict=True
        )
        if manifest_path not in bound:
            bound[manifest_path] = _capture_bound_file(manifest_path)

        for template_module in (html_emitter, html_dag_view, html_source_excerpts):
            template_path = Path(template_module.__file__).resolve(strict=True)
            if template_path not in bound:
                bound[template_path] = _capture_bound_file(template_path)

        component_roots: tuple[Path, ...] = ()
        component_manifests: tuple[Path, ...] = ()
        catalog_scans: list[
            tuple[
                tuple[Path, ...],
                tuple[str, ...],
                tuple[tuple[Path, ...], tuple[Path, ...]],
            ]
        ] = []
        flavor_roots: tuple[Path, ...] = ()
        flavor_observation: LegacyFlavorGraphObservation | None = None

        if request.surface_id == "authority-graph":
            schema_file = schema_path(
                "authority-graph.schema.json", catalog_version="v2"
            ).resolve(strict=True)
            bound[schema_file] = _capture_bound_file(schema_file)

            for base in dict.fromkeys((project_root, framework_root)):
                for relative in _OPTIONAL_METADATA_FILES:
                    _record_optional_path(base / relative, bound, absent)
            if project.definition.agent_skill:
                for candidate in dict.fromkeys(
                    (
                        project.agent_skill,
                        framework_root / project.definition.agent_skill,
                    )
                ):
                    _record_optional_path(candidate, bound, absent)
            imports = CatalogImportsFile.load(framework_root)
            for item in imports.imports:
                for file_entry in item.files:
                    _record_optional_path(project_root / file_entry.path, bound, absent)

            component_roots = project.roots("component")
            if component_roots:
                try:
                    component_manifests = component_catalog_manifest_paths(
                        component_roots,
                        boundary=project_root,
                        scale_limits=project.definition.scale_limits,
                        manifest_names=("component.md", "component.lock.json"),
                    )
                except ComponentLockPlanningError as exc:
                    raise ValueError(exc.message) from exc
                for path in component_manifests:
                    if path not in bound:
                        bound[path] = _capture_bound_file(path)

            flavor_roots = project.roots("flavor")
            if flavor_roots:
                flavor_observation = scoped_flavor_graph_observation(flavor_roots)
                flavor_scan = _scan_named_files(
                    flavor_roots, ("flavor.md",), boundary=project_root
                )
                catalog_scans.append((flavor_roots, ("flavor.md",), flavor_scan))
                for path in flavor_scan[0]:
                    if path not in bound:
                        bound[path] = _capture_bound_file(path)

            for kind, sentinel in (("skill", "SKILL.md"), ("mcp", "mcp.md")):
                roots = project.roots(kind)
                if roots:
                    found_scan = _scan_named_files(
                        roots, (sentinel,), boundary=project_root
                    )
                    catalog_scans.append((roots, (sentinel,), found_scan))
                    for path in found_scan[0]:
                        if path not in bound:
                            bound[path] = _capture_bound_file(path)

            if inputs.excerpts is not None:
                for excerpt in inputs.excerpts:
                    if excerpt.path is not None:
                        excerpt_path = project_root / excerpt.path
                        if excerpt_path not in bound:
                            bound[excerpt_path] = _capture_bound_file(excerpt_path)
        elif request.surface_id == "workflow-routing":
            schema_file = schema_path(
                "html-observability-sources.schema.json", catalog_version="v2"
            ).resolve(strict=True)
            bound[schema_file] = _capture_bound_file(schema_file)
            for kind, sentinel in (
                ("workflow", "workflow.md"),
                ("routing", "routing.json"),
            ):
                roots = project.roots(kind)
                if roots:
                    found_scan = _scan_named_files(
                        roots, (sentinel,), boundary=project_root
                    )
                    catalog_scans.append((roots, (sentinel,), found_scan))
                    for path in found_scan[0]:
                        if path not in bound:
                            bound[path] = _capture_bound_file(path)
        else:
            raise ValueError(f"surface {request.surface_id!r} cannot be bound")

        result = object.__new__(cls)
        for name, value in (
            ("inputs", inputs),
            ("_selected_root", selected_root),
            ("_project_root", project_root),
            ("_surface_id", request.surface_id),
            ("_scale_limits", project.definition.scale_limits),
            (
                "_bound_files",
                tuple(
                    (path, digest, size, sig)
                    for path, (digest, size, sig) in sorted(bound.items())
                ),
            ),
            ("_absent_paths", tuple(sorted(absent))),
            ("_component_roots", component_roots),
            ("_component_manifests", component_manifests),
            ("_catalog_scans", tuple(catalog_scans)),
            ("_flavor_roots", flavor_roots),
            ("_flavor_observation", flavor_observation),
        ):
            object.__setattr__(result, name, value)
        result.require_current()
        return result

    def _require_structure(self) -> None:
        require_safe_directory(self._project_root)
        if not self._selected_root.resolve(strict=True).is_relative_to(
            self._project_root
        ):
            raise ValueError("selected project root drifted")
        for path in self._absent_paths:
            if os.path.lexists(path):
                raise ValueError("new authority input appeared during verification")
        if self._component_roots:
            try:
                current_components = component_catalog_manifest_paths(
                    self._component_roots,
                    boundary=self._project_root,
                    scale_limits=self._scale_limits,
                    manifest_names=("component.md", "component.lock.json"),
                )
            except ComponentLockPlanningError as exc:
                raise ValueError(exc.message) from exc
            if current_components != self._component_manifests:
                raise ValueError("Component catalog membership changed")
        for roots, names, expected in self._catalog_scans:
            if _scan_named_files(roots, names, boundary=self._project_root) != expected:
                raise ValueError("catalog membership changed during verification")

    def require_current(self) -> HtmlRenderInputs:
        self._require_structure()
        if self._flavor_observation is not None:
            self._flavor_observation.require_current(self._flavor_roots)
        for path, digest, size, sig in self._bound_files:
            _verify_bound_file(path, digest, size, expected_signature=sig)
        self._require_structure()
        return self.inputs


@dataclass(slots=True)
class _HtmlVerificationScope:
    framework: HtmlFrameworkObservation | None = None
    framework_bound: bool = False
    inputs: dict[tuple[Any, ...], _BoundHtmlInputsObservation] = field(
        default_factory=dict
    )
    outputs: list[tuple[Path, OutputSnapshot | None]] = field(default_factory=list)
    drift_detected: str | None = None

    def require_current(self, *, verify_all_member_bytes: bool = False) -> None:
        if self.drift_detected is not None:
            raise ValueError(self.drift_detected)
        if self.framework is not None and self.framework_bound:
            current_framework = require_current_html_framework(
                verify_all_member_bytes=verify_all_member_bytes
            )
            if current_framework != self.framework:
                raise ValueError("HTML framework changed during verification")
        for bound in tuple(self.inputs.values()):
            bound.require_current()
        for target, snapshot in tuple(self.outputs):
            if read_output(target) != snapshot:
                raise ValueError("HTML artifact changed during verification")


_VERIFICATION_SCOPE: ContextVar[_HtmlVerificationScope | None] = ContextVar(
    "html_verification_observation_scope", default=None
)


@contextmanager
def html_verification_observation_scope() -> Iterator[None]:
    """Share revalidated framework, Flavor, and surface observations within one pass.

    Nested scopes start independent and never inherit parent observations. On normal
    exit every reused observation and verified output snapshot is re-checked against
    current bytes and directory membership before returning; any drift raises and
    all scoped state is cleared on every exit.
    """
    scope = _HtmlVerificationScope()
    token = _VERIFICATION_SCOPE.set(scope)
    try:
        with ExitStack() as stack:
            stack.enter_context(html_framework_observation_scope())
            stack.enter_context(read_only_flavor_graph_observations())
            yield
            scope.require_current(verify_all_member_bytes=True)
    finally:
        scope.framework = None
        scope.framework_bound = False
        scope.inputs.clear()
        scope.outputs.clear()
        scope.drift_detected = None
        _VERIFICATION_SCOPE.reset(token)


class _ProvenanceParser(HTMLParser):
    """Read exactly one inline JSON provenance block, not arbitrary script text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.blocks = 0
        self.capturing = False
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        if any(key == "id" and value == "litai-provenance" for key, value in attrs):
            attributes = dict(attrs)
            if (
                tag != "script"
                or self.blocks
                or len(attributes) != len(attrs)
                or attributes.get("type") != "application/json"
                or "src" in attributes
            ):
                raise ValueError("provenance must be one inline JSON script")
            self.blocks += 1
            self.capturing = True

    def handle_endtag(self, tag) -> None:
        if tag == "script":
            self.capturing = False

    def handle_data(self, data) -> None:
        if self.capturing:
            self.parts.append(data)

    def provenance(self, content: bytes) -> HtmlProvenance:
        self.feed(content.decode("utf-8"))
        self.close()
        if self.blocks != 1 or self.capturing:
            raise ValueError("missing or incomplete provenance block")
        return HtmlProvenance.from_dict(
            json.loads("".join(self.parts), object_pairs_hook=_unique_object)
        )


def _inputs(
    root: Path, request: HtmlRenderRequest, framework: HtmlFrameworkObservation
) -> HtmlRenderInputs | HtmlRenderRefusal:
    return load_html_inputs(
        root,
        request,
        framework_distribution_identity=framework.framework_distribution_identity,
        schema_catalog_release=framework.schema_catalog_release,
    )


def _evaluate_artifact(
    root: Path,
    request: HtmlRenderRequest,
    inputs: HtmlRenderInputs,
) -> tuple[HtmlStalenessReport | HtmlRenderRefusal, Path | None, OutputSnapshot | None]:
    source, renderer = inputs.source, inputs.renderer
    expected = render_inputs_identity((source.binding,), request.view, renderer)

    def report(status, observed=None, labels=()):
        return HtmlStalenessReport(
            request.output_path, status, expected, observed, labels
        )

    try:
        target = html_output_path(root, request.output_path)
        snapshot = read_output(target)
    except (OSError, ValueError, RuntimeError, UnsafeFilesystemPathError):
        return report("unreadable"), None, None
    if snapshot is None:
        return report("missing"), target, None
    try:
        provenance = _ProvenanceParser().provenance(snapshot.content)
    except (ValueError, TypeError, KeyError, RecursionError):
        provenance = None
    if provenance is None:
        return report("unpinned"), target, snapshot
    if provenance.render_inputs_identity != expected:
        labels = []
        if provenance.source_bindings != (source.binding,):
            labels.append(source.binding.source_label)
        if provenance.renderer != renderer:
            labels.append("renderer")
        if provenance.view != request.view:
            labels.append("view")
        return (
            report("stale", provenance.render_inputs_identity, tuple(labels)),
            target,
            snapshot,
        )
    # Reconstruct from this exact immutable observation. The complete inputs
    # and installation are independently verified before returning; another
    # discovery inside the pure emitter adds no boundary.
    emitted = _emit_inputs(inputs, request, provenance.generated_at)
    if isinstance(emitted, HtmlRenderRefusal):
        return emitted, target, snapshot
    if emitted.artifact.provenance.render_inputs_identity != expected:
        raise ValueError("HTML inputs changed during verification")
    result = (
        report("current", expected)
        if emitted.content == snapshot.content
        else report("unpinned")
    )
    return result, target, snapshot


def _refusal() -> HtmlRenderRefusal:
    return HtmlRenderRefusal(
        "render.surface_unavailable",
        "Current HTML inputs or artifact are unavailable, unsafe, "
        "or changed during verification.",
    )


def verify_html_artifact(
    root: Path, request: HtmlRenderRequest
) -> HtmlStalenessReport | HtmlRenderRefusal:
    """Verify one explicit declaration; a refusal cannot invent an expected hash."""
    scope = _VERIFICATION_SCOPE.get()
    if scope is not None:
        return _verify_in_scope(root, request, scope)
    try:
        with ExitStack() as stack:
            stack.enter_context(html_framework_observation_scope())
            if _READ_ONLY_FLAVOR_OBSERVATIONS.get() is None:
                stack.enter_context(read_only_flavor_graph_observations())
            resolved_root = root.resolve(strict=True)
            framework = observe_html_framework()
            if isinstance(framework, HtmlRenderRefusal):
                return framework
            inputs = _inputs(resolved_root, request, framework)
            if isinstance(inputs, HtmlRenderRefusal):
                return inputs
            result, target, snapshot = _evaluate_artifact(
                resolved_root, request, inputs
            )
            if isinstance(result, HtmlRenderRefusal) or target is None:
                return result
            if (
                observe_html_framework() != framework
                or _inputs(resolved_root, request, framework) != inputs
                or read_output(target) != snapshot
            ):
                raise ValueError("HTML inputs or artifact changed during verification")
        return result
    except (
        OSError,
        ValueError,
        RuntimeError,
        ProjectError,
        SchemaCatalogError,
        UnsafeFilesystemPathError,
    ):
        return _refusal()


def _verify_in_scope(
    root: Path,
    request: HtmlRenderRequest,
    scope: _HtmlVerificationScope,
) -> HtmlStalenessReport | HtmlRenderRefusal:
    if scope.drift_detected is not None:
        return _refusal()
    observed_bound = False
    try:
        resolved_root = root.resolve(strict=True)
        if scope.framework is None:
            framework = observe_html_framework()
            if isinstance(framework, HtmlRenderRefusal):
                return framework
            scope.framework = framework
            scope.framework_bound = require_current_html_framework() is not None
        else:
            if scope.framework_bound:
                observed_bound = True
                current_framework = require_current_html_framework(
                    verify_all_member_bytes=False
                )
                if current_framework != scope.framework:
                    raise ValueError("HTML framework changed during verification")
            framework = scope.framework

        bound_inputs: _BoundHtmlInputsObservation | None = None
        if request.surface_id in _BINDABLE_SURFACES:
            input_key = (
                resolved_root,
                request.surface_id,
                request.view,
                request.external_asset_policy,
                framework,
            )
            bound_inputs = scope.inputs.get(input_key)
            if bound_inputs is None:
                inputs = _inputs(resolved_root, request, framework)
                if isinstance(inputs, HtmlRenderRefusal):
                    return inputs
                bound_inputs = _BoundHtmlInputsObservation.capture(
                    resolved_root, request, inputs, framework
                )
                scope.inputs[input_key] = bound_inputs
                observed_bound = True
            else:
                observed_bound = True
                inputs = bound_inputs.require_current()
        else:
            inputs = _inputs(resolved_root, request, framework)
            if isinstance(inputs, HtmlRenderRefusal):
                return inputs

        result, target, snapshot = _evaluate_artifact(resolved_root, request, inputs)
        if isinstance(result, HtmlRenderRefusal) or target is None:
            return result

        observed_bound = True
        if scope.framework_bound:
            if (
                require_current_html_framework(verify_all_member_bytes=False)
                != framework
            ):
                raise ValueError("HTML framework changed during verification")
        if bound_inputs is not None:
            bound_inputs.require_current()
        elif _inputs(resolved_root, request, framework) != inputs:
            raise ValueError("HTML inputs changed during verification")
        if read_output(target) != snapshot:
            raise ValueError("HTML artifact changed during verification")
        scope.outputs.append((target, snapshot))
        return result
    except (
        OSError,
        ValueError,
        RuntimeError,
        ProjectError,
        SchemaCatalogError,
        UnsafeFilesystemPathError,
    ) as exc:
        if observed_bound or scope.inputs or scope.outputs:
            scope.drift_detected = str(exc) or "HTML verification observation drifted"
        return _refusal()


def verify_html_artifacts(
    root: Path, requests: Sequence[HtmlRenderRequest]
) -> tuple[HtmlStalenessReport | HtmlRenderRefusal, ...]:
    """Verify multiple declarations within one fail-closed observation scope."""
    items = tuple(requests)
    if not items:
        return ()
    try:
        with html_verification_observation_scope():
            results = tuple(verify_html_artifact(root, item) for item in items)
        return results
    except (
        OSError,
        ValueError,
        RuntimeError,
        ProjectError,
        SchemaCatalogError,
        UnsafeFilesystemPathError,
    ):
        return tuple(_refusal() for _ in items)
