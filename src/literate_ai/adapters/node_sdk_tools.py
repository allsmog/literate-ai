"""Bounded tool discovery and environment isolation for Node SDK composition."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from literate_ai._filesystem import path_is_link_or_reparse
from literate_ai.adapters.builders._process import (
    run_bounded_process as _run_bounded_process,
)
from literate_ai.adapters.builders.javascript import (
    DEFAULT_NODE_VERSION_TIMEOUT_SECONDS,
    NodeToolchain,
)
from literate_ai.adapters.builders.python import (
    BuildError,
    canonical_tree_digest,
    executable_file_digest,
)
from literate_ai.contracts import ContentIdentity, SemanticVersion, canonical_identity

DEFAULT_TYPESCRIPT_MINIMUM_VERSION = (5, 0, 0)
DEFAULT_TYPESCRIPT_MAXIMUM_EXCLUSIVE_VERSION = (6, 0, 0)
_TSC_VERSION_RE = re.compile(r"^Version\s+(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)$")
_BUILTIN_MODULE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
_MAX_PROBE_OUTPUT_BYTES = 65536


def node_sdk_tool_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """Strip ambient Node/npm/provider environment controls for SDK tool runs."""
    cleaned: dict[str, str] = {}
    for name, value in environment.items():
        folded = name.casefold()
        if (
            folded.startswith("node_")
            or folded.startswith("npm_")
            or folded.startswith("litai_provider_")
        ):
            continue
        cleaned[name] = value
    cleaned["NODE_DISABLE_COMPILE_CACHE"] = "1"
    return cleaned


def _require_sha256(value: str, label: str) -> None:
    if not isinstance(value, str) or not value.startswith("sha256:"):
        raise ValueError(f"{label} must be a sha256 digest")
    digest = value.removeprefix("sha256:")
    if len(digest) != 64 or digest != digest.casefold():
        raise ValueError(f"{label} must be a sha256 digest")
    try:
        int(digest, 16)
    except ValueError as exc:
        raise ValueError(f"{label} must be a sha256 digest") from exc


@dataclass(frozen=True, slots=True)
class TypeScriptToolchain:
    """Exact TypeScript compiler distribution executed by one bound Node runtime."""

    node: NodeToolchain
    cli_path: str
    cli_digest: str
    package_root: str
    lib_dir: str
    distribution_identity: str
    version: str
    identity: ContentIdentity = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.node, NodeToolchain):
            raise TypeError("TypeScript toolchain requires a bound NodeToolchain")
        try:
            cli = Path(self.cli_path).resolve(strict=True)
        except OSError as exc:
            raise ValueError("TypeScript compiler CLI must be available") from exc
        if (
            not Path(self.cli_path).is_absolute()
            or str(cli) != self.cli_path
            or not cli.is_file()
            or path_is_link_or_reparse(cli)
        ):
            raise ValueError("TypeScript CLI must be one resolved regular file")
        _require_sha256(self.cli_digest, "TypeScript CLI identity")
        try:
            package_root = Path(self.package_root).resolve(strict=True)
            lib_dir = Path(self.lib_dir).resolve(strict=True)
        except OSError as exc:
            raise ValueError("TypeScript package root and lib dir must exist") from exc
        if (
            not Path(self.package_root).is_absolute()
            or str(package_root) != self.package_root
            or not package_root.is_dir()
            or path_is_link_or_reparse(package_root)
        ):
            raise ValueError("TypeScript package root must be a resolved directory")
        if (
            not Path(self.lib_dir).is_absolute()
            or str(lib_dir) != self.lib_dir
            or not lib_dir.is_dir()
            or path_is_link_or_reparse(lib_dir)
            or lib_dir != package_root / "lib"
        ):
            raise ValueError("TypeScript lib directory must lie directly under package")
        try:
            cli.relative_to(package_root)
        except ValueError as exc:
            raise ValueError(
                "TypeScript CLI must remain inside its bound package root"
            ) from exc
        _require_sha256(self.distribution_identity, "TypeScript distribution identity")
        try:
            parsed = SemanticVersion.parse(self.version)
        except ValueError as exc:
            raise ValueError("TypeScript version must be canonical SemVer") from exc
        if str(parsed) != self.version:
            raise ValueError("TypeScript version must be canonical SemVer")
        object.__setattr__(
            self,
            "identity",
            canonical_identity(
                {
                    "schema": "literate-ai/typescript-toolchain@1",
                    "node_toolchain_identity": self.node.identity,
                    "cli_path": self.cli_path,
                    "cli_digest": self.cli_digest,
                    "package_root": self.package_root,
                    "lib_dir": self.lib_dir,
                    "distribution_identity": self.distribution_identity,
                    "version": self.version,
                }
            ),
        )

    @property
    def command(self) -> tuple[str, ...]:
        return (self.node.runtime_executable, self.cli_path)

    def require_unchanged(
        self,
        environment: Mapping[str, str] | None = None,
        *,
        timeout_seconds: float = DEFAULT_NODE_VERSION_TIMEOUT_SECONDS,
    ) -> None:
        configured = dict(os.environ if environment is None else environment)
        self.node.require_unchanged(configured, timeout_seconds=timeout_seconds)
        try:
            cli = Path(self.cli_path).resolve(strict=True)
            package_root = Path(self.package_root).resolve(strict=True)
        except OSError as exc:
            raise BuildError(
                "builder.typescript_toolchain_changed",
                "TypeScript toolchain became unavailable after selection",
            ) from exc
        if (
            str(cli) != self.cli_path
            or str(package_root) != self.package_root
            or executable_file_digest(cli) != self.cli_digest
            or canonical_tree_digest(package_root) != self.distribution_identity
        ):
            raise BuildError(
                "builder.typescript_toolchain_changed",
                "TypeScript compiler bytes changed after toolchain selection",
            )
        probed = _probe_typescript_version(
            self.node,
            cli,
            configured,
            timeout_seconds=timeout_seconds,
        )
        if probed != self.version:
            raise BuildError(
                "builder.typescript_toolchain_changed",
                "TypeScript compiler version changed after toolchain selection",
            )
        if (
            executable_file_digest(cli) != self.cli_digest
            or canonical_tree_digest(package_root) != self.distribution_identity
        ):
            raise BuildError(
                "builder.typescript_toolchain_changed",
                "TypeScript compiler bytes changed during revalidation",
            )
        self.node.require_unchanged(configured, timeout_seconds=timeout_seconds)


def _probe_typescript_version(
    node: NodeToolchain,
    cli: Path,
    environment: Mapping[str, str],
    *,
    timeout_seconds: float,
) -> str:
    completed = _run_bounded_process(
        [node.runtime_executable, str(cli), "--version"],
        cwd=None,
        environment=node_sdk_tool_environment(environment),
        timeout_seconds=timeout_seconds,
        stdout_limit_bytes=4096,
        stderr_limit_bytes=4096,
        error_prefix="builder.typescript_version",
    )
    if completed.returncode != 0 or completed.stderr:
        raise BuildError(
            "builder.typescript_version_failed",
            "TypeScript compiler did not complete its isolated version probe",
        )
    text = completed.stdout.decode("utf-8", errors="strict").strip()
    match = _TSC_VERSION_RE.fullmatch(text)
    if match is None:
        raise BuildError(
            "builder.typescript_version_failed",
            f"TypeScript compiler reported unexpected version output {text!r}",
        )
    version = match.group(1)
    try:
        parsed = SemanticVersion.parse(version)
    except ValueError as exc:
        raise BuildError(
            "builder.typescript_version_failed",
            "TypeScript compiler reported non-SemVer version",
        ) from exc
    if str(parsed) != version:
        raise BuildError(
            "builder.typescript_version_failed",
            "TypeScript compiler reported noncanonical SemVer version",
        )
    return version


def _typescript_package_root(cli: Path) -> tuple[Path, Path, str]:
    """Locate and validate the owning `typescript` package directory for *cli*."""
    candidates = [cli.parent.parent, cli.parent]
    for root in candidates:
        manifest_path = root / "package.json"
        lib_dir = root / "lib"
        if (
            manifest_path.is_file()
            and not path_is_link_or_reparse(manifest_path)
            and lib_dir.is_dir()
            and not path_is_link_or_reparse(lib_dir)
            and (lib_dir / "typescript.js").is_file()
        ):
            try:
                manifest = json.loads(manifest_path.read_bytes())
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise BuildError(
                    "builder.typescript_toolchain_invalid",
                    "TypeScript package.json is unreadable",
                ) from exc
            if (
                isinstance(manifest, dict)
                and manifest.get("name") == "typescript"
                and isinstance(manifest.get("version"), str)
            ):
                return (
                    root.resolve(strict=True),
                    lib_dir.resolve(strict=True),
                    str(manifest["version"]),
                )
    raise BuildError(
        "builder.typescript_toolchain_invalid",
        "resolved tsc CLI does not belong to an exact typescript package",
    )


def _typescript_cli_candidates(
    node: NodeToolchain,
    environment: Mapping[str, str],
    *,
    pinned_cli: Path | str | None,
) -> Iterator[Path]:
    if pinned_cli is not None:
        yield Path(pinned_cli).resolve(strict=True)
        return
    seen: set[str] = set()
    launcher_names = ("tsc.cmd", "tsc") if os.name == "nt" else ("tsc",)
    for name in launcher_names:
        found = shutil.which(name, path=environment.get("PATH", os.defpath))
        if found is None:
            continue
        try:
            resolved = Path(found).resolve(strict=True)
        except OSError:
            continue
        if resolved.suffix.casefold() == ".cmd":
            candidate = resolved.parent / "node_modules" / "typescript" / "bin" / "tsc"
            try:
                resolved = candidate.resolve(strict=True)
            except OSError:
                continue
        key = os.path.normcase(str(resolved))
        if resolved.is_file() and key not in seen:
            seen.add(key)
            yield resolved
    node_roots = {
        Path(node.command[0]).resolve().parent,
        Path(node.runtime_executable).resolve().parent,
    }
    for root in sorted(node_roots, key=str):
        for candidate in (
            root / "node_modules" / "typescript" / "bin" / "tsc",
            root.parent / "lib" / "node_modules" / "typescript" / "bin" / "tsc",
        ):
            try:
                resolved = candidate.resolve(strict=True)
            except OSError:
                continue
            key = os.path.normcase(str(resolved))
            if resolved.is_file() and key not in seen:
                seen.add(key)
                yield resolved


def discover_typescript_toolchain(
    node: NodeToolchain,
    environment: Mapping[str, str] | None = None,
    *,
    minimum_version: tuple[int, ...] = DEFAULT_TYPESCRIPT_MINIMUM_VERSION,
    maximum_exclusive_version: tuple[int, ...] = (
        DEFAULT_TYPESCRIPT_MAXIMUM_EXCLUSIVE_VERSION
    ),
    pinned_cli: Path | str | None = None,
    timeout_seconds: float = DEFAULT_NODE_VERSION_TIMEOUT_SECONDS,
) -> TypeScriptToolchain:
    """Select and bind exact TypeScript compiler bytes for the selected Node runtime."""
    configured = dict(os.environ if environment is None else environment)
    min_core = minimum_version + (0,) * (3 - len(minimum_version))
    max_core = maximum_exclusive_version + (0,) * (3 - len(maximum_exclusive_version))
    min_semver = SemanticVersion(min_core[0], min_core[1], min_core[2])
    max_semver = SemanticVersion(max_core[0], max_core[1], max_core[2])

    last_error: Exception | None = None
    try:
        candidates = list(
            _typescript_cli_candidates(node, configured, pinned_cli=pinned_cli)
        )
    except OSError as exc:
        raise BuildError(
            "builder.typescript_toolchain_unavailable",
            "pinned TypeScript CLI is unavailable",
        ) from exc

    for cli in candidates:
        try:
            package_root, lib_dir, manifest_version = _typescript_package_root(cli)
            before_cli_digest = executable_file_digest(cli)
            before_tree_digest = canonical_tree_digest(package_root)
            version = _probe_typescript_version(
                node, cli, configured, timeout_seconds=timeout_seconds
            )
            parsed = SemanticVersion.parse(version)
            if version != manifest_version:
                raise BuildError(
                    "builder.typescript_version_mismatch",
                    "tsc --version differs from typescript package.json version",
                )
            if parsed < min_semver or parsed >= max_semver:
                raise BuildError(
                    "builder.typescript_version_unsupported",
                    f"TypeScript {version} is outside [{min_semver}, {max_semver})",
                )
            after_cli_digest = executable_file_digest(cli)
            after_tree_digest = canonical_tree_digest(package_root)
            if (
                before_cli_digest != after_cli_digest
                or before_tree_digest != after_tree_digest
            ):
                raise BuildError(
                    "builder.typescript_toolchain_changed",
                    "TypeScript compiler bytes changed during discovery",
                )
            return TypeScriptToolchain(
                node=node,
                cli_path=str(cli),
                cli_digest=before_cli_digest,
                package_root=str(package_root),
                lib_dir=str(lib_dir),
                distribution_identity=before_tree_digest,
                version=version,
            )
        except (BuildError, OSError, ValueError) as exc:
            if pinned_cli is not None:
                raise
            last_error = exc
    error = BuildError(
        "builder.typescript_toolchain_unavailable",
        "no supported TypeScript compiler was found for the selected Node runtime",
    )
    if last_error is not None:
        raise error from last_error
    raise error


def probe_node_builtin_modules(
    node: NodeToolchain,
    environment: Mapping[str, str] | None = None,
    *,
    timeout_seconds: float = DEFAULT_NODE_VERSION_TIMEOUT_SECONDS,
) -> frozenset[str]:
    """Capture the exact built-in module namespace from the selected Node runtime."""
    configured = dict(os.environ if environment is None else environment)
    node.require_unchanged(configured, timeout_seconds=timeout_seconds)
    completed = _run_bounded_process(
        [
            *node.command,
            "--input-type=commonjs",
            "--eval",
            "process.stdout.write(JSON.stringify(require('node:module').builtinModules))",
        ],
        cwd=None,
        environment=node_sdk_tool_environment(configured),
        timeout_seconds=timeout_seconds,
        stdout_limit_bytes=_MAX_PROBE_OUTPUT_BYTES,
        stderr_limit_bytes=4096,
        error_prefix="builder.node_builtins",
    )
    node.require_unchanged(configured, timeout_seconds=timeout_seconds)
    if completed.returncode != 0 or completed.stderr:
        raise BuildError(
            "builder.node_builtins_failed",
            "selected Node runtime did not report its built-in module namespace",
        )
    try:
        names = json.loads(completed.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BuildError(
            "builder.node_builtins_failed",
            "selected Node runtime reported invalid built-in module metadata",
        ) from exc
    if (
        not isinstance(names, list)
        or not 1 <= len(names) <= 1024
        or any(not isinstance(item, str) or len(item) > 128 for item in names)
    ):
        raise BuildError(
            "builder.node_builtins_failed",
            "selected Node built-in module namespace is outside bounds",
        )
    builtins = frozenset(item.removeprefix("node:").split("/", 1)[0] for item in names)
    if any(_BUILTIN_MODULE_RE.fullmatch(item) is None for item in builtins):
        raise BuildError(
            "builder.node_builtins_failed",
            "selected Node built-in module namespace contains invalid identifiers",
        )
    return builtins


def sha256_bytes(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


__all__ = [
    "DEFAULT_TYPESCRIPT_MAXIMUM_EXCLUSIVE_VERSION",
    "DEFAULT_TYPESCRIPT_MINIMUM_VERSION",
    "TypeScriptToolchain",
    "discover_typescript_toolchain",
    "node_sdk_tool_environment",
    "probe_node_builtin_modules",
    "sha256_bytes",
]
