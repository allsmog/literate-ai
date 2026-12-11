"""Typed, versioned contracts for composing sealed Component libraries into Node SDKs.

Implements the pure contract boundary defined by accepted ADR 0073:
- Opt-in versioned CommonJS provider declaration surfaces (`NodeSdkProviderSurface`)
- Explicit dual-format CJS/ESM SDK public exports (`NodeSdkPublicExport`)
- One shared composition plan (`NodeSdkCompositionPlan`) and result
  (`NodeSdkCompositionResult`) binding exact consumer authority, toolchains,
  direct sealed provider bindings, declaration closures, optional separately
  admitted registry closure, and complete distributable tarball inventory.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, ClassVar

from ._validation import (
    bool_value,
    contract_fields,
    fail,
    int_value,
    parse_tuple,
    string_tuple,
    string_value,
)
from .blobs import BlobRef
from .executable_components._common import (
    identity,
    portable_name,
    tuple_value,
    unique,
)
from .executable_components.commands import (
    LibraryConsumerBinding,
    LibraryImportSurface,
)
from .identity import ContentIdentity, contract_identity
from .paths import canonical_relative_posix_path
from .versioning import SemanticVersion

NODE_SDK_PROVIDER_MODULE_SCHEMA = "literate-ai/node-sdk-provider-module@1"
NODE_SDK_PROVIDER_SURFACE_SCHEMA = "literate-ai/node-sdk-provider-surface@1"
NODE_SDK_PUBLIC_EXPORT_SCHEMA = "literate-ai/node-sdk-public-export@1"
NODE_SDK_PROVIDER_BINDING_SCHEMA = "literate-ai/node-sdk-provider-binding@1"
NODE_SDK_DISTRIBUTION_ENTRY_SCHEMA = "literate-ai/node-sdk-distribution-entry@1"
NODE_SDK_COMPOSITION_PLAN_SCHEMA = "literate-ai/node-sdk-composition-plan@1"
NODE_SDK_COMPOSITION_RESULT_SCHEMA = "literate-ai/node-sdk-composition-result@1"

NODE_SDK_MATERIALIZATION_VERSION = "node-sdk-composition@1"
NODE_SDK_PROVIDERS_DIR = "_litai_providers"
NODE_SDK_SUPPORTED_PROVIDER_FORMAT = "commonjs"

_NPM_PACKAGE_NAME = re.compile(
    r"^(?:@[a-z0-9][a-z0-9._-]{0,127}/)?[a-z0-9][a-z0-9._-]{0,127}$"
)
_PROVIDER_PACKAGE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
_JS_IDENTIFIER = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]{0,127}$")
_SUBPATH_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_DISTRIBUTION_ROLES = frozenset(
    {
        "boundary",
        "consumer-cjs",
        "consumer-esm",
        "consumer-types-cjs",
        "consumer-types-esm",
        "license",
        "manifest",
        "provenance",
        "provider-asset",
        "provider-boundary",
        "provider-declaration",
        "provider-runtime",
    }
)


def _require_npm_package_name(value: object, path: str) -> str:
    text = string_value(value, path, max_length=214)
    if _NPM_PACKAGE_NAME.fullmatch(text) is None or ".." in text:
        fail(path, "must be a canonical lowercase npm package name")
    return text


def _require_provider_package_name(value: object, path: str) -> str:
    text = string_value(value, path, max_length=128)
    canonical_relative_posix_path(text, label=path)
    if _PROVIDER_PACKAGE_NAME.fullmatch(text) is None or text.casefold() == (
        "node_modules"
    ):
        fail(path, "must be a portable provider package name")
    return text


def _require_canonical_rel_path(
    value: object, path: str, *, forbid_node_modules: bool = True
) -> str:
    text = string_value(value, path, max_length=512)
    try:
        parsed = canonical_relative_posix_path(text, label=path)
    except ValueError as exc:
        fail(path, str(exc))
    if parsed.as_posix() != text:
        fail(path, "must be a canonical relative POSIX path")
    if forbid_node_modules and any(
        part.casefold() == "node_modules" for part in parsed.parts
    ):
        fail(path, "cannot contain a node_modules path segment")
    return text


def _require_export_subpath(value: object, path: str) -> str:
    text = string_value(value, path, max_length=256)
    if text == ".":
        return text
    if not text.startswith("./") or any(ch in text for ch in "*%#?\\"):
        fail(path, "must be '.' or an exact './subpath' without wildcards")
    tail = text[2:]
    if not tail or tail.endswith("/") or "//" in tail:
        fail(path, "must be a canonical export subpath")
    parts = tail.split("/")
    for part in parts:
        if (
            part in {".", ".."}
            or part.casefold() == "node_modules"
            or _SUBPATH_SEGMENT.fullmatch(part) is None
        ):
            fail(path, f"contains unsafe export subpath segment {part!r}")
    return text


def _require_declaration_closure(
    value: object, path: str
) -> tuple[tuple[str, BlobRef], ...]:
    items = tuple_value(value, path)
    if not items or len(items) > 4096:
        fail(path, "must contain between 1 and 4096 declaration closure entries")
    seen: list[str] = []
    normalized: list[tuple[str, BlobRef]] = []
    for index, entry in enumerate(items):
        if (
            not isinstance(entry, tuple)
            or len(entry) != 2
            or not isinstance(entry[1], BlobRef)
        ):
            fail(f"{path}[{index}]", "must be a (relative_path, BlobRef) pair")
        rel = _require_canonical_rel_path(entry[0], f"{path}[{index}][0]")
        if not rel.endswith((".d.ts", ".d.cts")):
            fail(
                f"{path}[{index}][0]",
                "declaration closure entries must be .d.ts or .d.cts files",
            )
        seen.append(rel)
        normalized.append((rel, entry[1]))
    unique(seen, path, "declaration closure paths")
    if seen != sorted(seen):
        fail(path, "must be sorted by canonical relative path")
    return tuple(normalized)


@dataclass(frozen=True, slots=True)
class NodeSdkProviderModule:
    """One public CommonJS provider module with exact runtime and declaration paths."""

    capability: str
    interface_identity: ContentIdentity
    module: str
    runtime_file: str
    declaration_file: str
    symbols: tuple[str, ...]
    module_format: str = NODE_SDK_SUPPORTED_PROVIDER_FORMAT

    SCHEMA: ClassVar[str] = NODE_SDK_PROVIDER_MODULE_SCHEMA

    def __post_init__(self) -> None:
        portable_name(self.capability, "NodeSdkProviderModule.capability")
        identity(self.interface_identity, "NodeSdkProviderModule.interface_identity")
        module = _require_canonical_rel_path(
            self.module, "NodeSdkProviderModule.module"
        )
        if any(ch in module for ch in "*%#?"):
            fail("NodeSdkProviderModule.module", "must be an exact module path")
        runtime = _require_canonical_rel_path(
            self.runtime_file, "NodeSdkProviderModule.runtime_file"
        )
        if not runtime.endswith((".js", ".cjs")):
            fail(
                "NodeSdkProviderModule.runtime_file",
                "version 1 requires a CommonJS .js or .cjs runtime file",
            )
        declaration = _require_canonical_rel_path(
            self.declaration_file, "NodeSdkProviderModule.declaration_file"
        )
        if not declaration.endswith((".d.ts", ".d.cts")):
            fail(
                "NodeSdkProviderModule.declaration_file",
                "version 1 requires a .d.ts or .d.cts declaration file",
            )
        if self.module_format != NODE_SDK_SUPPORTED_PROVIDER_FORMAT:
            fail(
                "NodeSdkProviderModule.module_format",
                "version 1 supports only dependency-free CommonJS providers",
            )
        symbols = string_tuple(self.symbols, "NodeSdkProviderModule.symbols")
        if not symbols or len(symbols) > 256:
            fail(
                "NodeSdkProviderModule.symbols",
                "must declare between 1 and 256 exported symbols",
            )
        for index, symbol in enumerate(symbols):
            if _JS_IDENTIFIER.fullmatch(symbol) is None:
                fail(
                    f"NodeSdkProviderModule.symbols[{index}]",
                    "must be a portable JavaScript/TypeScript export identifier",
                )
        unique(symbols, "NodeSdkProviderModule.symbols")
        if symbols != tuple(sorted(symbols)):
            fail("NodeSdkProviderModule.symbols", "must be canonically sorted")

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "capability": self.capability,
            "interface_identity": self.interface_identity.to_dict(),
            "module": self.module,
            "runtime_file": self.runtime_file,
            "declaration_file": self.declaration_file,
            "module_format": self.module_format,
            "symbols": list(self.symbols),
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "NodeSdkProviderModule"
    ) -> NodeSdkProviderModule:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "capability",
                    "interface_identity",
                    "module",
                    "runtime_file",
                    "declaration_file",
                    "module_format",
                    "symbols",
                }
            ),
        )
        return cls(
            capability=portable_name(data["capability"], f"{path}.capability"),
            interface_identity=ContentIdentity.from_dict(
                data["interface_identity"], path=f"{path}.interface_identity"
            ),
            module=string_value(data["module"], f"{path}.module", max_length=512),
            runtime_file=string_value(
                data["runtime_file"], f"{path}.runtime_file", max_length=512
            ),
            declaration_file=string_value(
                data["declaration_file"], f"{path}.declaration_file", max_length=512
            ),
            module_format=string_value(data["module_format"], f"{path}.module_format"),
            symbols=string_tuple(data["symbols"], f"{path}.symbols"),
        )


@dataclass(frozen=True, slots=True)
class NodeSdkProviderSurface:
    """Opt-in versioned import/declaration surface for one sealed CJS JS provider."""

    import_surface: LibraryImportSurface
    modules: tuple[NodeSdkProviderModule, ...]
    module_format: str = NODE_SDK_SUPPORTED_PROVIDER_FORMAT

    SCHEMA: ClassVar[str] = NODE_SDK_PROVIDER_SURFACE_SCHEMA

    def __post_init__(self) -> None:
        if not isinstance(self.import_surface, LibraryImportSurface):
            fail(
                "NodeSdkProviderSurface.import_surface",
                "must be a LibraryImportSurface",
            )
        if self.import_surface.language != "javascript":
            fail(
                "NodeSdkProviderSurface.import_surface",
                "version 1 requires a sealed JavaScript library import surface",
            )
        _require_provider_package_name(
            self.import_surface.package, "NodeSdkProviderSurface.package"
        )
        if self.module_format != NODE_SDK_SUPPORTED_PROVIDER_FORMAT:
            fail(
                "NodeSdkProviderSurface.module_format",
                "version 1 supports only CommonJS provider surfaces",
            )
        modules = tuple_value(self.modules, "NodeSdkProviderSurface.modules")
        if not modules or any(
            not isinstance(item, NodeSdkProviderModule) for item in modules
        ):
            fail(
                "NodeSdkProviderSurface.modules",
                "must contain at least one NodeSdkProviderModule",
            )
        names = tuple(item.capability for item in modules)
        unique(names, "NodeSdkProviderSurface.modules", "capability names")
        if names != tuple(sorted(names)):
            fail("NodeSdkProviderSurface.modules", "must use canonical order")
        expected = {item.capability: item for item in self.import_surface.capabilities}
        if set(names) != set(expected):
            fail(
                "NodeSdkProviderSurface.modules",
                "must cover every capability declared by the import surface",
            )
        pkg = self.import_surface.package
        runtime_files: list[str] = []
        declaration_files: list[str] = []
        for item in modules:
            cap = expected[item.capability]
            if (
                item.interface_identity != cap.interface_identity
                or item.module != cap.module
                or item.symbols != cap.symbols
            ):
                fail(
                    "NodeSdkProviderSurface.modules",
                    f"module {item.capability!r} differs from LibraryImportSurface",
                )
            if item.module != pkg and not item.module.startswith(pkg + "/"):
                fail(
                    "NodeSdkProviderSurface.modules",
                    f"module {item.module!r} leaves declared package {pkg!r}",
                )
            runtime_stem = PurePosixPath(item.runtime_file).with_suffix("").as_posix()
            expected_decl_suffix = (
                ".d.cts" if item.runtime_file.endswith(".cjs") else ".d.ts"
            )
            if item.declaration_file != runtime_stem + expected_decl_suffix:
                fail(
                    "NodeSdkProviderSurface.modules",
                    "declaration file must pair directly beside its runtime file "
                    f"({runtime_stem + expected_decl_suffix})",
                )
            runtime_files.append(item.runtime_file)
            declaration_files.append(item.declaration_file)
        unique(runtime_files, "NodeSdkProviderSurface.runtime_files")
        unique(declaration_files, "NodeSdkProviderSurface.declaration_files")

    @property
    def package(self) -> str:
        return self.import_surface.package

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def module_for_capability(self, capability: str) -> NodeSdkProviderModule:
        for item in self.modules:
            if item.capability == capability:
                return item
        fail(
            "NodeSdkProviderSurface.module_for_capability",
            f"no declaration module for capability {capability!r}",
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "import_surface": self.import_surface.to_dict(),
            "module_format": self.module_format,
            "modules": [item.to_dict() for item in self.modules],
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "NodeSdkProviderSurface"
    ) -> NodeSdkProviderSurface:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset({"import_surface", "module_format", "modules"}),
        )
        return cls(
            import_surface=LibraryImportSurface.from_dict(
                data["import_surface"], path=f"{path}.import_surface"
            ),
            module_format=string_value(data["module_format"], f"{path}.module_format"),
            modules=parse_tuple(
                data["modules"], f"{path}.modules", NodeSdkProviderModule.from_dict
            ),
        )


@dataclass(frozen=True, slots=True)
class NodeSdkPublicExport:
    """Explicit dual-format CJS/ESM root or subpath export for a TypeScript Node SDK."""

    subpath: str
    source_entry: str
    cjs_js: str
    cjs_types: str
    esm_js: str
    esm_types: str

    SCHEMA: ClassVar[str] = NODE_SDK_PUBLIC_EXPORT_SCHEMA

    def __post_init__(self) -> None:
        _require_export_subpath(self.subpath, "NodeSdkPublicExport.subpath")
        source = _require_canonical_rel_path(
            self.source_entry, "NodeSdkPublicExport.source_entry"
        )
        if not source.endswith(".ts") or source.endswith(".d.ts"):
            fail(
                "NodeSdkPublicExport.source_entry",
                "must name a TypeScript implementation .ts file",
            )
        cjs_js = _require_canonical_rel_path(self.cjs_js, "NodeSdkPublicExport.cjs_js")
        cjs_types = _require_canonical_rel_path(
            self.cjs_types, "NodeSdkPublicExport.cjs_types"
        )
        esm_js = _require_canonical_rel_path(self.esm_js, "NodeSdkPublicExport.esm_js")
        esm_types = _require_canonical_rel_path(
            self.esm_types, "NodeSdkPublicExport.esm_types"
        )
        if not cjs_js.startswith("dist/cjs/") or not cjs_js.endswith(".js"):
            fail("NodeSdkPublicExport.cjs_js", "must be a .js file under dist/cjs/")
        if cjs_types != cjs_js[:-3] + ".d.ts":
            fail(
                "NodeSdkPublicExport.cjs_types",
                "must pair a .d.ts file directly with dist/cjs .js output",
            )
        if not esm_js.startswith("dist/esm/") or not esm_js.endswith(".js"):
            fail("NodeSdkPublicExport.esm_js", "must be a .js file under dist/esm/")
        if esm_types != esm_js[:-3] + ".d.ts":
            fail(
                "NodeSdkPublicExport.esm_types",
                "must pair a .d.ts file directly with dist/esm .js output",
            )
        if cjs_js.removeprefix("dist/cjs/") != esm_js.removeprefix("dist/esm/"):
            fail(
                "NodeSdkPublicExport",
                "CJS and ESM outputs must share the same relative module path",
            )

    @classmethod
    def from_source_entry(
        cls, subpath: str, source_entry: str, *, source_root_prefix: str = "source/"
    ) -> NodeSdkPublicExport:
        """Derive paired CJS/ESM outputs from one consumer TypeScript entry."""
        canonical = _require_canonical_rel_path(
            source_entry, "NodeSdkPublicExport.source_entry"
        )
        if not canonical.startswith(source_root_prefix) or not canonical.endswith(
            ".ts"
        ):
            fail(
                "NodeSdkPublicExport.source_entry",
                f"must live beneath {source_root_prefix!r} and end in '.ts'",
            )
        stem = canonical.removeprefix(source_root_prefix)[:-3]
        return cls(
            subpath=subpath,
            source_entry=canonical,
            cjs_js=f"dist/cjs/{stem}.js",
            cjs_types=f"dist/cjs/{stem}.d.ts",
            esm_js=f"dist/esm/{stem}.js",
            esm_types=f"dist/esm/{stem}.d.ts",
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_package_export_entry(self) -> dict[str, dict[str, str]]:
        return {
            "import": {
                "types": "./" + self.esm_types,
                "default": "./" + self.esm_js,
            },
            "require": {
                "types": "./" + self.cjs_types,
                "default": "./" + self.cjs_js,
            },
        }

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "subpath": self.subpath,
            "source_entry": self.source_entry,
            "cjs_js": self.cjs_js,
            "cjs_types": self.cjs_types,
            "esm_js": self.esm_js,
            "esm_types": self.esm_types,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "NodeSdkPublicExport"
    ) -> NodeSdkPublicExport:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "subpath",
                    "source_entry",
                    "cjs_js",
                    "cjs_types",
                    "esm_js",
                    "esm_types",
                }
            ),
        )
        return cls(
            subpath=string_value(data["subpath"], f"{path}.subpath"),
            source_entry=string_value(data["source_entry"], f"{path}.source_entry"),
            cjs_js=string_value(data["cjs_js"], f"{path}.cjs_js"),
            cjs_types=string_value(data["cjs_types"], f"{path}.cjs_types"),
            esm_js=string_value(data["esm_js"], f"{path}.esm_js"),
            esm_types=string_value(data["esm_types"], f"{path}.esm_types"),
        )


@dataclass(frozen=True, slots=True)
class NodeSdkProviderBinding:
    """One direct dependency-free sealed CommonJS provider bound into an SDK plan."""

    package_name: str
    provider_component_revision: ContentIdentity
    artifact_identity: ContentIdentity
    artifact_blob: BlobRef
    target_identity: ContentIdentity
    import_surface_identity: ContentIdentity
    provider_surface_identity: ContentIdentity
    bindings: tuple[LibraryConsumerBinding, ...]
    private_provider_dir: str
    module_paths: tuple[tuple[str, str, str], ...]
    declaration_closure: tuple[tuple[str, BlobRef], ...]

    SCHEMA: ClassVar[str] = NODE_SDK_PROVIDER_BINDING_SCHEMA

    def __post_init__(self) -> None:
        pkg = _require_provider_package_name(
            self.package_name, "NodeSdkProviderBinding.package_name"
        )
        for field_name in (
            "provider_component_revision",
            "artifact_identity",
            "target_identity",
            "import_surface_identity",
            "provider_surface_identity",
        ):
            identity(getattr(self, field_name), f"NodeSdkProviderBinding.{field_name}")
        if not isinstance(self.artifact_blob, BlobRef):
            fail("NodeSdkProviderBinding.artifact_blob", "must be a BlobRef")
        bindings = tuple_value(self.bindings, "NodeSdkProviderBinding.bindings")
        if not bindings or any(
            not isinstance(item, LibraryConsumerBinding) for item in bindings
        ):
            fail(
                "NodeSdkProviderBinding.bindings",
                "must contain at least one LibraryConsumerBinding",
            )
        uris = tuple(item.identity.uri for item in bindings)
        unique(uris, "NodeSdkProviderBinding.bindings")
        if uris != tuple(sorted(uris)):
            fail("NodeSdkProviderBinding.bindings", "must use canonical order")
        for item in bindings:
            if (
                item.provider_component_revision != self.provider_component_revision
                or item.artifact_identity != self.artifact_identity
                or item.import_surface_identity != self.import_surface_identity
                or item.target_identity != self.target_identity
            ):
                fail(
                    "NodeSdkProviderBinding.bindings",
                    "binding disagrees with provider revision/artifact/surface/target",
                )
            if item.dependency_artifact_identities:
                fail(
                    "NodeSdkProviderBinding.bindings",
                    "version 1 rejects providers with dependency artifacts",
                )
        expected_dir = f"{NODE_SDK_PROVIDERS_DIR}/{pkg}"
        if self.private_provider_dir != expected_dir:
            fail(
                "NodeSdkProviderBinding.private_provider_dir",
                f"must equal {expected_dir!r}",
            )
        module_paths = tuple_value(
            self.module_paths, "NodeSdkProviderBinding.module_paths"
        )
        if not module_paths:
            fail(
                "NodeSdkProviderBinding.module_paths",
                "must declare at least one module mapping",
            )
        seen_modules: list[str] = []
        for index, entry in enumerate(module_paths):
            if not isinstance(entry, tuple) or len(entry) != 3:
                fail(
                    f"NodeSdkProviderBinding.module_paths[{index}]",
                    "must be a (module, runtime_file, declaration_file) triple",
                )
            mod, rt, decl = entry
            _require_canonical_rel_path(
                mod, f"NodeSdkProviderBinding.module_paths[{index}][0]"
            )
            _require_canonical_rel_path(
                rt, f"NodeSdkProviderBinding.module_paths[{index}][1]"
            )
            _require_canonical_rel_path(
                decl, f"NodeSdkProviderBinding.module_paths[{index}][2]"
            )
            seen_modules.append(mod)
        unique(seen_modules, "NodeSdkProviderBinding.module_paths")
        if seen_modules != sorted(seen_modules):
            fail("NodeSdkProviderBinding.module_paths", "must be sorted by module")
        _require_declaration_closure(
            self.declaration_closure, "NodeSdkProviderBinding.declaration_closure"
        )
        declared_set = {path for path, _blob in self.declaration_closure}
        for _mod, _rt, decl in module_paths:
            if decl not in declared_set:
                fail(
                    "NodeSdkProviderBinding.declaration_closure",
                    f"missing declared file {decl!r} in declaration closure",
                )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "package_name": self.package_name,
            "provider_component_revision": self.provider_component_revision.to_dict(),
            "artifact_identity": self.artifact_identity.to_dict(),
            "artifact_blob": self.artifact_blob.to_dict(),
            "target_identity": self.target_identity.to_dict(),
            "import_surface_identity": self.import_surface_identity.to_dict(),
            "provider_surface_identity": self.provider_surface_identity.to_dict(),
            "bindings": [item.to_dict() for item in self.bindings],
            "private_provider_dir": self.private_provider_dir,
            "module_paths": [
                {
                    "module": mod,
                    "runtime_file": rt,
                    "declaration_file": decl,
                }
                for mod, rt, decl in self.module_paths
            ],
            "declaration_closure": [
                {"path": path, "blob": blob.to_dict()}
                for path, blob in self.declaration_closure
            ],
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "NodeSdkProviderBinding"
    ) -> NodeSdkProviderBinding:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "package_name",
                    "provider_component_revision",
                    "artifact_identity",
                    "artifact_blob",
                    "target_identity",
                    "import_surface_identity",
                    "provider_surface_identity",
                    "bindings",
                    "private_provider_dir",
                    "module_paths",
                    "declaration_closure",
                }
            ),
        )
        raw_modules = data["module_paths"]
        if not isinstance(raw_modules, list):
            fail(f"{path}.module_paths", "must be a list")
        module_paths = tuple(
            (
                string_value(
                    item.get("module") if isinstance(item, dict) else None,
                    f"{path}.module_paths[{i}].module",
                ),
                string_value(
                    item.get("runtime_file") if isinstance(item, dict) else None,
                    f"{path}.module_paths[{i}].runtime_file",
                ),
                string_value(
                    item.get("declaration_file") if isinstance(item, dict) else None,
                    f"{path}.module_paths[{i}].declaration_file",
                ),
            )
            for i, item in enumerate(raw_modules)
        )
        raw_closure = data["declaration_closure"]
        if not isinstance(raw_closure, list):
            fail(f"{path}.declaration_closure", "must be a list")
        closure = tuple(
            (
                string_value(
                    item.get("path") if isinstance(item, dict) else None,
                    f"{path}.declaration_closure[{i}].path",
                ),
                BlobRef.from_dict(
                    item.get("blob") if isinstance(item, dict) else None,
                    path=f"{path}.declaration_closure[{i}].blob",
                ),
            )
            for i, item in enumerate(raw_closure)
        )
        return cls(
            package_name=string_value(data["package_name"], f"{path}.package_name"),
            provider_component_revision=ContentIdentity.from_dict(
                data["provider_component_revision"],
                path=f"{path}.provider_component_revision",
            ),
            artifact_identity=ContentIdentity.from_dict(
                data["artifact_identity"], path=f"{path}.artifact_identity"
            ),
            artifact_blob=BlobRef.from_dict(
                data["artifact_blob"], path=f"{path}.artifact_blob"
            ),
            target_identity=ContentIdentity.from_dict(
                data["target_identity"], path=f"{path}.target_identity"
            ),
            import_surface_identity=ContentIdentity.from_dict(
                data["import_surface_identity"], path=f"{path}.import_surface_identity"
            ),
            provider_surface_identity=ContentIdentity.from_dict(
                data["provider_surface_identity"],
                path=f"{path}.provider_surface_identity",
            ),
            bindings=parse_tuple(
                data["bindings"], f"{path}.bindings", LibraryConsumerBinding.from_dict
            ),
            private_provider_dir=string_value(
                data["private_provider_dir"], f"{path}.private_provider_dir"
            ),
            module_paths=module_paths,
            declaration_closure=closure,
        )


@dataclass(frozen=True, slots=True)
class NodeSdkDistributionEntry:
    """One exact expected file in the closed npm SDK tarball."""

    path: str
    blob: BlobRef
    mode: int
    role: str

    SCHEMA: ClassVar[str] = NODE_SDK_DISTRIBUTION_ENTRY_SCHEMA

    def __post_init__(self) -> None:
        _require_canonical_rel_path(self.path, "NodeSdkDistributionEntry.path")
        if not isinstance(self.blob, BlobRef):
            fail("NodeSdkDistributionEntry.blob", "must be a BlobRef")
        mode = int_value(self.mode, "NodeSdkDistributionEntry.mode", minimum=0)
        if mode not in {0o644, 0o755}:
            fail("NodeSdkDistributionEntry.mode", "must be 0o644 or 0o755")
        role = string_value(self.role, "NodeSdkDistributionEntry.role")
        if role not in _DISTRIBUTION_ROLES:
            fail("NodeSdkDistributionEntry.role", f"unsupported role {role!r}")

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "path": self.path,
            "blob": self.blob.to_dict(),
            "mode": self.mode,
            "role": self.role,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "NodeSdkDistributionEntry"
    ) -> NodeSdkDistributionEntry:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset({"path", "blob", "mode", "role"}),
        )
        return cls(
            path=string_value(data["path"], f"{path}.path"),
            blob=BlobRef.from_dict(data["blob"], path=f"{path}.blob"),
            mode=int_value(data["mode"], f"{path}.mode", minimum=0),
            role=string_value(data["role"], f"{path}.role"),
        )


@dataclass(frozen=True, slots=True)
class NodeSdkCompositionPlan:
    """One shared typed composition plan for generated and retained Node SDKs."""

    consumer_component_revision: ContentIdentity
    consumer_source_tree_identity: ContentIdentity
    target_identity: ContentIdentity
    package_name: str
    package_version: str
    description: str
    license: str
    node_toolchain_identity: ContentIdentity
    typescript_toolchain_identity: ContentIdentity
    npm_toolchain_identity: ContentIdentity
    node_builtin_modules: tuple[str, ...]
    exports: tuple[NodeSdkPublicExport, ...]
    providers: tuple[NodeSdkProviderBinding, ...]
    registry_authority_identity: ContentIdentity | None = None
    registry_package_names: tuple[str, ...] = ()
    license_files: tuple[str, ...] = ()
    materialization_version: str = NODE_SDK_MATERIALIZATION_VERSION

    SCHEMA: ClassVar[str] = NODE_SDK_COMPOSITION_PLAN_SCHEMA

    def __post_init__(self) -> None:
        for field_name in (
            "consumer_component_revision",
            "consumer_source_tree_identity",
            "target_identity",
            "node_toolchain_identity",
            "typescript_toolchain_identity",
            "npm_toolchain_identity",
        ):
            identity(getattr(self, field_name), f"NodeSdkCompositionPlan.{field_name}")
        pkg_name = _require_npm_package_name(
            self.package_name, "NodeSdkCompositionPlan.package_name"
        )
        version_text = string_value(
            self.package_version, "NodeSdkCompositionPlan.package_version"
        )
        try:
            parsed_version = SemanticVersion.parse(version_text)
        except ValueError as exc:
            fail(
                "NodeSdkCompositionPlan.package_version",
                "must be canonical SemVer",
            )
            raise AssertionError from exc
        if str(parsed_version) != version_text:
            fail(
                "NodeSdkCompositionPlan.package_version",
                "must be canonical SemVer",
            )
        string_value(
            self.description, "NodeSdkCompositionPlan.description", max_length=1024
        )
        string_value(self.license, "NodeSdkCompositionPlan.license", max_length=128)
        if self.materialization_version != NODE_SDK_MATERIALIZATION_VERSION:
            fail(
                "NodeSdkCompositionPlan.materialization_version",
                f"unsupported materialization version {self.materialization_version!r}",
            )
        builtins = string_tuple(
            self.node_builtin_modules, "NodeSdkCompositionPlan.node_builtin_modules"
        )
        if not builtins or len(builtins) > 1024:
            fail(
                "NodeSdkCompositionPlan.node_builtin_modules",
                "requires the pinned Node builtin module namespace",
            )
        unique(builtins, "NodeSdkCompositionPlan.node_builtin_modules")
        if builtins != tuple(sorted(builtins)):
            fail("NodeSdkCompositionPlan.node_builtin_modules", "must be sorted")
        builtin_folded = {item.casefold() for item in builtins}

        exports = tuple_value(self.exports, "NodeSdkCompositionPlan.exports")
        if not exports or any(
            not isinstance(item, NodeSdkPublicExport) for item in exports
        ):
            fail(
                "NodeSdkCompositionPlan.exports",
                "must declare at least one NodeSdkPublicExport",
            )
        subpaths = tuple(item.subpath for item in exports)
        unique(subpaths, "NodeSdkCompositionPlan.exports", "export subpaths")
        if subpaths != tuple(sorted(subpaths)):
            fail("NodeSdkCompositionPlan.exports", "must be sorted by subpath")
        if "." not in subpaths:
            fail("NodeSdkCompositionPlan.exports", "must declare a root '.' export")
        unique(
            tuple(item.cjs_js for item in exports),
            "NodeSdkCompositionPlan.exports.cjs_js",
        )
        unique(
            tuple(item.esm_js for item in exports),
            "NodeSdkCompositionPlan.exports.esm_js",
        )
        unique(
            tuple(item.source_entry for item in exports),
            "NodeSdkCompositionPlan.exports.source_entry",
        )

        if self.registry_authority_identity is None:
            if self.registry_package_names:
                fail(
                    "NodeSdkCompositionPlan.registry_package_names",
                    "cannot name registry packages without registry_authority_identity",
                )
        else:
            identity(
                self.registry_authority_identity,
                "NodeSdkCompositionPlan.registry_authority_identity",
            )
            reg_names = string_tuple(
                self.registry_package_names,
                "NodeSdkCompositionPlan.registry_package_names",
            )
            if not reg_names:
                fail(
                    "NodeSdkCompositionPlan.registry_package_names",
                    "registry authority requires at least one admitted package name",
                )
            for index, reg in enumerate(reg_names):
                _require_npm_package_name(
                    reg, f"NodeSdkCompositionPlan.registry_package_names[{index}]"
                )
            unique(reg_names, "NodeSdkCompositionPlan.registry_package_names")
            if reg_names != tuple(sorted(reg_names)):
                fail(
                    "NodeSdkCompositionPlan.registry_package_names",
                    "must be canonically sorted",
                )
        reg_folded = {item.casefold() for item in self.registry_package_names}

        providers = tuple_value(self.providers, "NodeSdkCompositionPlan.providers")
        if any(not isinstance(item, NodeSdkProviderBinding) for item in providers):
            fail(
                "NodeSdkCompositionPlan.providers",
                "must contain NodeSdkProviderBinding instances",
            )
        provider_names = tuple(item.package_name for item in providers)
        if provider_names != tuple(sorted(provider_names)):
            fail("NodeSdkCompositionPlan.providers", "must be sorted by package_name")
        seen_folded: set[str] = set()
        for item in providers:
            folded = item.package_name.casefold()
            if folded in seen_folded:
                fail(
                    "NodeSdkCompositionPlan.providers",
                    f"ambiguous provider package name {item.package_name!r}",
                )
            seen_folded.add(folded)
            if folded in builtin_folded:
                fail(
                    "NodeSdkCompositionPlan.providers",
                    f"provider {item.package_name!r} collides with a Node builtin",
                )
            if folded == pkg_name.casefold():
                fail(
                    "NodeSdkCompositionPlan.providers",
                    f"provider {item.package_name!r} collides with SDK package name",
                )
            if folded in reg_folded or f"@types/{folded}" in reg_folded:
                fail(
                    "NodeSdkCompositionPlan.providers",
                    f"sealed provider {item.package_name!r} collides with an admitted "
                    "registry package or @types package",
                )
            if item.target_identity != self.target_identity:
                fail(
                    "NodeSdkCompositionPlan.providers",
                    f"provider {item.package_name!r} target differs from SDK plan",
                )
            for binding in item.bindings:
                if binding.consumer_component_revision != (
                    self.consumer_component_revision
                ):
                    fail(
                        "NodeSdkCompositionPlan.providers",
                        "provider binding belongs to a different consumer revision",
                    )

        licenses = string_tuple(
            self.license_files, "NodeSdkCompositionPlan.license_files"
        )
        for index, rel in enumerate(licenses):
            _require_canonical_rel_path(
                rel, f"NodeSdkCompositionPlan.license_files[{index}]"
            )
        unique(licenses, "NodeSdkCompositionPlan.license_files")
        if licenses != tuple(sorted(licenses)):
            fail("NodeSdkCompositionPlan.license_files", "must be canonically sorted")

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "materialization_version": self.materialization_version,
            "consumer_component_revision": self.consumer_component_revision.to_dict(),
            "consumer_source_tree_identity": (
                self.consumer_source_tree_identity.to_dict()
            ),
            "target_identity": self.target_identity.to_dict(),
            "package_name": self.package_name,
            "package_version": self.package_version,
            "description": self.description,
            "license": self.license,
            "node_toolchain_identity": self.node_toolchain_identity.to_dict(),
            "typescript_toolchain_identity": (
                self.typescript_toolchain_identity.to_dict()
            ),
            "npm_toolchain_identity": self.npm_toolchain_identity.to_dict(),
            "node_builtin_modules": list(self.node_builtin_modules),
            "exports": [item.to_dict() for item in self.exports],
            "providers": [item.to_dict() for item in self.providers],
            "registry_authority_identity": (
                None
                if self.registry_authority_identity is None
                else self.registry_authority_identity.to_dict()
            ),
            "registry_package_names": list(self.registry_package_names),
            "license_files": list(self.license_files),
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "NodeSdkCompositionPlan"
    ) -> NodeSdkCompositionPlan:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "materialization_version",
                    "consumer_component_revision",
                    "consumer_source_tree_identity",
                    "target_identity",
                    "package_name",
                    "package_version",
                    "description",
                    "license",
                    "node_toolchain_identity",
                    "typescript_toolchain_identity",
                    "npm_toolchain_identity",
                    "node_builtin_modules",
                    "exports",
                    "providers",
                    "registry_authority_identity",
                    "registry_package_names",
                    "license_files",
                }
            ),
        )
        raw_reg = data["registry_authority_identity"]
        return cls(
            materialization_version=string_value(
                data["materialization_version"], f"{path}.materialization_version"
            ),
            consumer_component_revision=ContentIdentity.from_dict(
                data["consumer_component_revision"],
                path=f"{path}.consumer_component_revision",
            ),
            consumer_source_tree_identity=ContentIdentity.from_dict(
                data["consumer_source_tree_identity"],
                path=f"{path}.consumer_source_tree_identity",
            ),
            target_identity=ContentIdentity.from_dict(
                data["target_identity"], path=f"{path}.target_identity"
            ),
            package_name=string_value(data["package_name"], f"{path}.package_name"),
            package_version=string_value(
                data["package_version"], f"{path}.package_version"
            ),
            description=string_value(data["description"], f"{path}.description"),
            license=string_value(data["license"], f"{path}.license"),
            node_toolchain_identity=ContentIdentity.from_dict(
                data["node_toolchain_identity"], path=f"{path}.node_toolchain_identity"
            ),
            typescript_toolchain_identity=ContentIdentity.from_dict(
                data["typescript_toolchain_identity"],
                path=f"{path}.typescript_toolchain_identity",
            ),
            npm_toolchain_identity=ContentIdentity.from_dict(
                data["npm_toolchain_identity"], path=f"{path}.npm_toolchain_identity"
            ),
            node_builtin_modules=string_tuple(
                data["node_builtin_modules"], f"{path}.node_builtin_modules"
            ),
            exports=parse_tuple(
                data["exports"], f"{path}.exports", NodeSdkPublicExport.from_dict
            ),
            providers=parse_tuple(
                data["providers"], f"{path}.providers", NodeSdkProviderBinding.from_dict
            ),
            registry_authority_identity=(
                None
                if raw_reg is None
                else ContentIdentity.from_dict(
                    raw_reg, path=f"{path}.registry_authority_identity"
                )
            ),
            registry_package_names=string_tuple(
                data["registry_package_names"], f"{path}.registry_package_names"
            ),
            license_files=string_tuple(data["license_files"], f"{path}.license_files"),
        )


@dataclass(frozen=True, slots=True)
class NodeSdkCompositionResult:
    """Verified closed npm SDK tarball result and complete inventory evidence."""

    plan_identity: ContentIdentity
    tarball_filename: str
    tarball_blob: BlobRef
    distribution_entries: tuple[NodeSdkDistributionEntry, ...]
    package_json_blob: BlobRef
    source_bom_identity: ContentIdentity
    resolved_bom_identity: ContentIdentity
    cjs_compile_observation: ContentIdentity
    esm_compile_observation: ContentIdentity
    pack_observation: ContentIdentity
    cache_hit: bool = False

    SCHEMA: ClassVar[str] = NODE_SDK_COMPOSITION_RESULT_SCHEMA

    def __post_init__(self) -> None:
        for field_name in (
            "plan_identity",
            "source_bom_identity",
            "resolved_bom_identity",
            "cjs_compile_observation",
            "esm_compile_observation",
            "pack_observation",
        ):
            identity(
                getattr(self, field_name), f"NodeSdkCompositionResult.{field_name}"
            )
        filename = string_value(
            self.tarball_filename,
            "NodeSdkCompositionResult.tarball_filename",
            max_length=255,
        )
        if "/" in filename or "\\" in filename or not filename.endswith(".tgz"):
            fail(
                "NodeSdkCompositionResult.tarball_filename",
                "must be a bare .tgz filename",
            )
        if not isinstance(self.tarball_blob, BlobRef):
            fail("NodeSdkCompositionResult.tarball_blob", "must be a BlobRef")
        if not isinstance(self.package_json_blob, BlobRef):
            fail("NodeSdkCompositionResult.package_json_blob", "must be a BlobRef")
        entries = tuple_value(
            self.distribution_entries, "NodeSdkCompositionResult.distribution_entries"
        )
        if not entries or any(
            not isinstance(item, NodeSdkDistributionEntry) for item in entries
        ):
            fail(
                "NodeSdkCompositionResult.distribution_entries",
                "must contain at least one NodeSdkDistributionEntry",
            )
        paths = tuple(item.path for item in entries)
        unique(paths, "NodeSdkCompositionResult.distribution_entries")
        if paths != tuple(sorted(paths)):
            fail(
                "NodeSdkCompositionResult.distribution_entries",
                "must be canonically sorted by path",
            )
        if "package.json" not in paths:
            fail(
                "NodeSdkCompositionResult.distribution_entries",
                "must include package.json",
            )
        bool_value(self.cache_hit, "NodeSdkCompositionResult.cache_hit")

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "plan_identity": self.plan_identity.to_dict(),
            "tarball_filename": self.tarball_filename,
            "tarball_blob": self.tarball_blob.to_dict(),
            "distribution_entries": [
                item.to_dict() for item in self.distribution_entries
            ],
            "package_json_blob": self.package_json_blob.to_dict(),
            "source_bom_identity": self.source_bom_identity.to_dict(),
            "resolved_bom_identity": self.resolved_bom_identity.to_dict(),
            "cjs_compile_observation": self.cjs_compile_observation.to_dict(),
            "esm_compile_observation": self.esm_compile_observation.to_dict(),
            "pack_observation": self.pack_observation.to_dict(),
            "cache_hit": self.cache_hit,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "NodeSdkCompositionResult"
    ) -> NodeSdkCompositionResult:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "plan_identity",
                    "tarball_filename",
                    "tarball_blob",
                    "distribution_entries",
                    "package_json_blob",
                    "source_bom_identity",
                    "resolved_bom_identity",
                    "cjs_compile_observation",
                    "esm_compile_observation",
                    "pack_observation",
                    "cache_hit",
                }
            ),
        )
        return cls(
            plan_identity=ContentIdentity.from_dict(
                data["plan_identity"], path=f"{path}.plan_identity"
            ),
            tarball_filename=string_value(
                data["tarball_filename"], f"{path}.tarball_filename"
            ),
            tarball_blob=BlobRef.from_dict(
                data["tarball_blob"], path=f"{path}.tarball_blob"
            ),
            distribution_entries=parse_tuple(
                data["distribution_entries"],
                f"{path}.distribution_entries",
                NodeSdkDistributionEntry.from_dict,
            ),
            package_json_blob=BlobRef.from_dict(
                data["package_json_blob"], path=f"{path}.package_json_blob"
            ),
            source_bom_identity=ContentIdentity.from_dict(
                data["source_bom_identity"], path=f"{path}.source_bom_identity"
            ),
            resolved_bom_identity=ContentIdentity.from_dict(
                data["resolved_bom_identity"], path=f"{path}.resolved_bom_identity"
            ),
            cjs_compile_observation=ContentIdentity.from_dict(
                data["cjs_compile_observation"], path=f"{path}.cjs_compile_observation"
            ),
            esm_compile_observation=ContentIdentity.from_dict(
                data["esm_compile_observation"], path=f"{path}.esm_compile_observation"
            ),
            pack_observation=ContentIdentity.from_dict(
                data["pack_observation"], path=f"{path}.pack_observation"
            ),
            cache_hit=bool_value(data["cache_hit"], f"{path}.cache_hit"),
        )


__all__ = [
    "NODE_SDK_COMPOSITION_PLAN_SCHEMA",
    "NODE_SDK_COMPOSITION_RESULT_SCHEMA",
    "NODE_SDK_DISTRIBUTION_ENTRY_SCHEMA",
    "NODE_SDK_MATERIALIZATION_VERSION",
    "NODE_SDK_PROVIDERS_DIR",
    "NODE_SDK_PROVIDER_BINDING_SCHEMA",
    "NODE_SDK_PROVIDER_MODULE_SCHEMA",
    "NODE_SDK_PROVIDER_SURFACE_SCHEMA",
    "NODE_SDK_PUBLIC_EXPORT_SCHEMA",
    "NODE_SDK_SUPPORTED_PROVIDER_FORMAT",
    "NodeSdkCompositionPlan",
    "NodeSdkCompositionResult",
    "NodeSdkDistributionEntry",
    "NodeSdkProviderBinding",
    "NodeSdkProviderModule",
    "NodeSdkProviderSurface",
    "NodeSdkPublicExport",
]
