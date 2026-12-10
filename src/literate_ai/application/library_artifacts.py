"""Pure projection of reviewed library capability authority into import names."""

from __future__ import annotations

import keyword

from literate_ai.contracts import ContentIdentity, CppLibraryLayout
from literate_ai.contracts.elixir_libraries import elixir_namespace
from literate_ai.contracts.executable_components.commands import (
    LibraryCapabilityImport,
    LibraryImportSurface,
)
from literate_ai.contracts.library_imports import AuthoredLibraryImport
from literate_ai.contracts.sbom import (
    LITERATE_LIBRARY_IMPORT_SURFACE_PROPERTY,
    LITERATE_PYTHON_TOP_LEVEL_IMPORT_PROPERTY,
)


def project_library_import_surface(
    component_name: str,
    language: str,
    capabilities: tuple[tuple[str, ContentIdentity], ...],
    *,
    declarations: tuple[AuthoredLibraryImport, ...] = (),
) -> LibraryImportSurface:
    """Project reviewed imports or the established convention shared by adapters."""

    if not isinstance(declarations, tuple) or any(
        not isinstance(item, AuthoredLibraryImport) for item in declarations
    ):
        raise ValueError("native imports require typed declarations")
    selected = tuple(item for item in declarations if item.language == language)
    if selected:
        interfaces = dict(capabilities)
        if (
            len(interfaces) != len(capabilities)
            or tuple(item.capability for item in selected) != tuple(sorted(interfaces))
            or len({item.package for item in selected}) != 1
        ):
            raise ValueError(
                "native import declarations must cover every current interface"
            )
        return LibraryImportSurface(
            language,
            selected[0].package,
            tuple(
                LibraryCapabilityImport(
                    item.capability,
                    interfaces[item.capability],
                    item.module,
                    item.symbols,
                )
                for item in selected
            ),
        )
    package = component_name.replace("-", "_")
    imports = []
    for capability, interface_identity in capabilities:
        prefix = f"{component_name}."
        qualified = capability.startswith(prefix)
        relative = capability.removeprefix(prefix)
        segments = tuple(part.replace("-", "_") for part in relative.split("."))
        symbol = segments[-1]
        if language == "elixir":
            module = (
                elixir_namespace(package)
                + "."
                + "".join(part[:1].upper() + part[1:] for part in symbol.split("_"))
            )
        elif language == "python":
            module = f"{package}.{symbol}"
        elif language == "javascript":
            module = f"{package}/{symbol}"
        elif language == "rust":
            if qualified and len(segments) > 1:
                module = "::".join((package, *segments[:-1]))
                raw_symbol = relative.rsplit(".", 1)[-1]
                if raw_symbol.startswith("type-"):
                    symbol = "".join(
                        part.title()
                        for part in raw_symbol.removeprefix("type-").split("-")
                    )
                elif raw_symbol.startswith("fn-"):
                    symbol = raw_symbol.removeprefix("fn-").replace("-", "_")
            else:
                module = f"{package}::{symbol}"
        else:
            raise ValueError(f"importable libraries do not yet support {language!r}")
        imports.append(
            LibraryCapabilityImport(capability, interface_identity, module, (symbol,))
        )
    return LibraryImportSurface(language, package, tuple(imports))


def project_cpp_library_layout(
    surface: LibraryImportSurface, *, kind: str, platform: str
) -> CppLibraryLayout:
    """Resolve the selected product kind into the target's native file roles."""
    if surface.language != "cpp":
        raise ValueError("native C++ layout requires C++ import authority")
    if platform not in {"linux", "macos", "windows"}:
        raise ValueError("unsupported C++ native product platform")
    if kind not in {"static", "shared"}:
        raise ValueError("C++ product kind must be static or shared")
    headers = tuple(sorted({"include/" + item.module for item in surface.capabilities}))
    package = surface.package
    if platform == "windows":
        link = f"lib/{package}.lib"
        runtime = (f"bin/{package}.dll",) if kind == "shared" else ()
    else:
        suffix = (
            ".a" if kind == "static" else ".dylib" if platform == "macos" else ".so"
        )
        link = f"lib/lib{package}{suffix}"
        runtime = (link,) if kind == "shared" else ()
    return CppLibraryLayout(kind, headers, (link,), runtime)


__all__ = [
    "project_library_import_surface",
    "project_cpp_library_layout",
    "python_library_managed_properties",
]


def _require_python_identifier(value: object, *, label: str) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 128
        or not value.isascii()
        or not value.isidentifier()
        or keyword.iskeyword(value)
    ):
        raise ValueError(f"{label} must be a portable ASCII Python identifier")
    return value


def python_library_managed_properties(
    provider_revision: ContentIdentity,
    surface: LibraryImportSurface,
    *,
    selected_capabilities: tuple[tuple[str, ContentIdentity], ...] | None = None,
) -> tuple[tuple[str, str], ...]:
    """Derive exact managed-component SBOM properties for a Python library provider."""

    if (
        not isinstance(provider_revision, ContentIdentity)
        or not isinstance(surface, LibraryImportSurface)
        or surface.language != "python"
    ):
        raise ValueError(
            "Python managed library properties require typed Python import authority"
        )
    package = _require_python_identifier(surface.package, label="Python package")
    for capability in surface.capabilities:
        parts = capability.module.split(".")
        if not parts or parts[0] != package:
            raise ValueError("Python library module leaves its declared package")
        for part in parts:
            _require_python_identifier(part, label="Python module segment")
    if selected_capabilities is not None:
        if not isinstance(selected_capabilities, tuple) or not selected_capabilities:
            raise ValueError(
                "Python managed library properties require selected capabilities"
            )
        for capability_name, interface_identity in selected_capabilities:
            if not isinstance(interface_identity, ContentIdentity):
                raise ValueError("Python library capability interface is invalid")
            mapping = surface.capability(capability_name)
            if mapping.interface_identity != interface_identity:
                raise ValueError(
                    "Python library capability interface differs from import surface"
                )
    return (
        (LITERATE_LIBRARY_IMPORT_SURFACE_PROPERTY, surface.identity.uri),
        (LITERATE_PYTHON_TOP_LEVEL_IMPORT_PROPERTY, package),
    )


def javascript_library_source_component(
    provider_revision: ContentIdentity, surface: LibraryImportSurface
) -> dict[str, object]:
    """Exact pre-generation source-BOM declaration; not artifact admission."""
    if (
        not isinstance(provider_revision, ContentIdentity)
        or not isinstance(surface, LibraryImportSurface)
        or surface.language != "javascript"
    ):
        raise ValueError(
            "JavaScript source library declaration requires typed authority"
        )
    return {
        "type": "library",
        ("bom-ref"): (
            f"urn:project:library-import:{provider_revision.digest}:"
            f"{surface.identity.digest}"
        ),
        "name": surface.package,
        "version": provider_revision.uri,
        "purl": (
            f"pkg:generic/project-library/{surface.package}@{provider_revision.digest}"
        ),
        "properties": [
            {"name": "literate-ai:dependency-kind", "value": "package"},
            {"name": "literate-ai:dependency-scope", "value": "runtime"},
            {
                "name": "project:library-provider-revision",
                "value": provider_revision.uri,
            },
            {
                "name": "project:library-import-surface",
                "value": surface.identity.uri,
            },
        ],
    }
