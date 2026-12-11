"""npm launcher ownership, Bazelisk host binaries, and Windows cmd-shims."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath

from .observation_common import (
    _normalized_observation,
    _resolve_command,
    _stable_file_bytes,
)
from .observation_npm import (
    _MAX_NPM_OWNERSHIP_MANIFEST_BYTES,
    _NPM_PACKAGE_NAME,
    _npm_package_graph,
)
from .types import DependencyObservationError, HostDependencyObservation

_MAX_NPM_CMD_SHIM_BYTES = 64 * 1024

_MAX_NPM_CMD_SHIM_LINES = 64

_MAX_NPM_CMD_SHIM_LINE_BYTES = 4 * 1024

_WINDOWS_NPM_CMD_SHIM_PREFIX = (
    "@ECHO off",
    "GOTO start",
    ":find_dp0",
    "SET dp0=%~dp0",
    "EXIT /b",
    ":start",
    "SETLOCAL",
    "CALL :find_dp0",
    "",
    'IF EXIST "%dp0%\\node.exe" (',
    '  SET "_prog=%dp0%\\node.exe"',
    ") ELSE (",
    '  SET "_prog=node"',
    "  SET PATHEXT=%PATHEXT:;.JS;=;%",
    ")",
    "",
)

_WINDOWS_NPM_CMD_SHIM_DISPATCH = re.compile(
    r'^endLocal & goto #_undefined_# 2>NUL \|\| title %COMSPEC% & "%_prog%"  '
    r'"(?P<target>%dp0%\\[^"]+)" %\*$'
)

_WINDOWS_NPM_CMD_SHIM_SEGMENT = re.compile(r"^[A-Za-z0-9@._~-]+$")

_BAZELISK_PLATFORM_BINARY = re.compile(
    r"bazelisk-(?:darwin|linux)_(?:amd64|arm64)|bazelisk-windows_(?:amd64|arm64)\.exe"
)


# Executable-header machine codes for the two architectures Bazelisk publishes.
_ELF_MACHINES = {0x3E: "amd64", 0xB7: "arm64"}
_MACHO_CPU_TYPES = {0x01000007: "amd64", 0x0100000C: "arm64"}
_PE_MACHINES = {0x8664: "amd64", 0xAA64: "arm64"}


def _nearest_package_root(path: Path) -> Path | None:
    for parent in (path.parent, *path.parents):
        if parent.joinpath("package.json").is_file():
            return parent.resolve()
    return None


def _npm_launcher_package_root(launcher: Path, command: str) -> Path | None:
    """Bind an exact launcher file to the package.json bin entry that owns it."""

    command_name = _npm_command_name(command)
    target = launcher.resolve(strict=True)
    if launcher.suffix.casefold() == ".cmd":
        target = resolve_windows_npm_cmd_target(launcher)
    package_root = _nearest_package_root(target)
    if package_root is None:
        return None
    declared_target = _npm_declared_bin_target(package_root, command_name)
    if declared_target != target:
        raise DependencyObservationError(
            "dependencies.npm-launcher-binding-invalid",
            f"lifecycle launcher {launcher} does not equal the declared npm bin "
            f"target for {command_name!r}",
        )
    return package_root


def _executable_architecture(path: Path) -> str | None:
    """The CPU architecture a single-architecture executable runs as, if known."""

    try:
        with path.open("rb") as stream:
            header = stream.read(4096)
    except OSError:
        return None
    if header[:4] == b"\x7fELF" and len(header) >= 20:
        order = "little" if header[5] == 1 else "big"
        return _ELF_MACHINES.get(int.from_bytes(header[18:20], order))
    if header[:4] in {b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"} and len(header) >= 8:
        return _MACHO_CPU_TYPES.get(int.from_bytes(header[4:8], "little"))
    if header[:2] == b"MZ" and len(header) >= 64:
        offset = int.from_bytes(header[60:64], "little")
        if header[offset : offset + 4] == b"PE\0\0":
            return _PE_MACHINES.get(
                int.from_bytes(header[offset + 4 : offset + 6], "little")
            )
    return None


def _bazelisk_host_binary_name(node: Path) -> str:
    """The prebuilt binary bazelisk.js selects for this host and Node runtime.

    bazelisk.js picks by ``process.platform`` and ``os.arch()``, the architecture
    Node itself runs as, which can differ from the CPU under emulation (x64 Node
    on Windows ARM64, Rosetta). The architecture therefore comes from the Node
    executable's header; a universal or unrecognized Node refuses.
    """

    system = {"darwin": "darwin", "linux": "linux", "win32": "windows"}.get(
        sys.platform
    )
    arch = _executable_architecture(node)
    if system is None or arch is None:
        raise DependencyObservationError(
            "dependencies.toolchain-launcher-unsupported",
            f"cannot tell which Bazelisk binary {node} selects on {sys.platform}",
        )
    return f"bazelisk-{system}_{arch}" + (".exe" if system == "windows" else "")


def _npm_toolchain_launcher_dependencies(
    launcher: Path,
    command: str,
    *,
    root_ref: str,
    native_predicate: Callable[[Path], bool],
) -> (
    tuple[
        HostDependencyObservation,
        dict[str, str],
        tuple[tuple[str, str], ...],
    ]
    | None
):
    """Resolve the reviewed Bazelisk npm launcher and its native Node runtime."""

    logical_command = command
    if (
        launcher.name.casefold() == "bazelisk.js"
        and _npm_command_name(command) == "bazelisk.js"
    ):
        # Toolchain discovery may retain the resolved npm bin target rather than
        # the user-facing shim. Bind that exact target back through the package's
        # canonical declared ``bazel`` bin entry.
        logical_command = "bazel"
    package_root = _npm_launcher_package_root(launcher, logical_command)
    if package_root is None:
        return None
    name, _version, manifest = _npm_manifest_document(package_root)
    if name != "@bazel/bazelisk":
        return None
    command_name = _npm_command_name(logical_command)
    if command_name not in {"bazel", "bazelisk"}:
        raise DependencyObservationError(
            "dependencies.toolchain-launcher-unsupported",
            "the Bazelisk npm package may bind only bazel or bazelisk",
        )
    del manifest  # exact package/bin ownership was validated above
    resolution_root = next(
        (
            ancestor
            for ancestor in package_root.parents
            if ancestor.name == "node_modules"
        ),
        package_root,
    )
    # bazelisk.js runs exactly one prebuilt binary chosen by platform and
    # architecture. That binary is the native owner whose closure is observed;
    # the package's other platform binaries are hashed as inert payload. Native
    # files anywhere else, including this package's dependencies, still refuse.
    node = _resolve_command(("node",))
    if not native_predicate(node):
        raise DependencyObservationError(
            "dependencies.toolchain-runtime-unbound",
            "the Bazelisk Node runtime is not an inspectable native binary",
        )
    payload_root = package_root.resolve(strict=True)
    host_binary = payload_root / _bazelisk_host_binary_name(node)
    if not host_binary.is_file() or host_binary.is_symlink():
        raise DependencyObservationError(
            "dependencies.toolchain-launcher-unsupported",
            f"the Bazelisk npm package has no {host_binary.name} binary for this host",
        )
    packages, native_owners, package_ref = _npm_package_graph(
        package_root,
        native_predicate=lambda path: (
            path.resolve() == host_binary and native_predicate(path)
        ),
        resolution_root=resolution_root,
        admitted_native_payload=lambda path: (
            path.parent.resolve() == payload_root
            and _BAZELISK_PLATFORM_BINARY.fullmatch(path.name) is not None
        ),
    )
    if str(host_binary) not in native_owners:
        raise DependencyObservationError(
            "dependencies.toolchain-runtime-unbound",
            f"the Bazelisk host binary {host_binary.name} is not an inspectable "
            "native binary",
        )
    observation = _normalized_observation(
        packages.components,
        ((root_ref, package_ref), *packages.edges),
    )
    return observation, native_owners, ((package_ref, str(node)),)


def _npm_launcher_dependencies(
    launcher: Path,
    command: str,
    *,
    root_ref: str,
    prefix: str,
    native_predicate: Callable[[Path], bool],
) -> tuple[HostDependencyObservation, dict[str, str], tuple[tuple[str, str], ...]]:
    """Reject npm lifecycle launchers; no reviewed execution-closure resolver
    remains."""

    del launcher, root_ref, prefix, native_predicate
    command_name = _npm_command_name(command)
    raise DependencyObservationError(
        "dependencies.lifecycle-launcher-unsupported",
        f"npm lifecycle launcher command {command_name!r} has no "
        "reviewed execution-closure resolver",
    )


def _npm_manifest_document(
    package_root: Path,
) -> tuple[str, str, Mapping[str, object]]:
    manifest = package_root / "package.json"
    content = _stable_file_bytes(manifest, limit=_MAX_NPM_OWNERSHIP_MANIFEST_BYTES + 1)
    if len(content) > _MAX_NPM_OWNERSHIP_MANIFEST_BYTES:
        raise DependencyObservationError(
            "dependencies.npm-manifest-size-invalid",
            f"npm manifest exceeds the byte limit: {manifest}",
        )
    try:
        value = json.loads(content.decode("utf-8"))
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
        or _NPM_PACKAGE_NAME.fullmatch(name) is None
        or not isinstance(version, str)
        or not version
    ):
        raise DependencyObservationError(
            "dependencies.npm-manifest-invalid",
            f"npm manifest lacks a valid exact identity: {manifest}",
        )
    return name, version, value


def resolve_windows_npm_cmd_target(launcher: Path) -> Path:
    """Parse only the bounded modern npm cmd-shim template and return its target."""

    content = _stable_file_bytes(launcher, limit=_MAX_NPM_CMD_SHIM_BYTES + 1)
    if len(content) > _MAX_NPM_CMD_SHIM_BYTES:
        raise DependencyObservationError(
            "dependencies.npm-launcher-oversized",
            f"npm command shim exceeds {_MAX_NPM_CMD_SHIM_BYTES} bytes: {launcher}",
        )
    try:
        text = content.decode("utf-8")
    except UnicodeError as exc:
        raise DependencyObservationError(
            "dependencies.npm-launcher-invalid",
            f"npm command shim is not UTF-8: {launcher}",
        ) from exc
    if "\x00" in text or "\r" in text.replace("\r\n", ""):
        raise DependencyObservationError(
            "dependencies.npm-launcher-invalid",
            f"npm command shim has invalid control bytes: {launcher}",
        )
    lines = text.replace("\r\n", "\n").splitlines()
    if (
        len(lines) > _MAX_NPM_CMD_SHIM_LINES
        or any(
            len(line.encode("utf-8")) > _MAX_NPM_CMD_SHIM_LINE_BYTES for line in lines
        )
        or tuple(lines[:-1]) != _WINDOWS_NPM_CMD_SHIM_PREFIX
    ):
        raise DependencyObservationError(
            "dependencies.npm-launcher-invalid",
            f"npm command shim does not match the required control flow: {launcher}",
        )
    dispatch = _WINDOWS_NPM_CMD_SHIM_DISPATCH.fullmatch(lines[-1])
    if dispatch is None:
        raise DependencyObservationError(
            "dependencies.npm-launcher-invalid",
            f"npm command shim does not have one exact dispatch: {launcher}",
        )
    raw_target = dispatch.group("target")
    prefix = "%dp0%\\"
    if not raw_target.startswith(prefix):
        raise DependencyObservationError(
            "dependencies.npm-launcher-invalid",
            f"npm command shim target is not relative to its exact prefix: {launcher}",
        )
    relative_text = raw_target.removeprefix(prefix)
    raw_parts = relative_text.split("\\")
    local_bin_shim = (
        len(raw_parts) > 1
        and raw_parts[0] == ".."
        and launcher.parent.name.casefold() == ".bin"
    )
    target_parts = raw_parts[1:] if local_bin_shim else raw_parts
    relative = PureWindowsPath(*target_parts)
    if (
        not target_parts
        or any(part in {"", ".", ".."} for part in target_parts)
        or (not local_bin_shim and relative.parts[0].casefold() != "node_modules")
        or relative.is_absolute()
        or relative.drive
        or relative.root
        or "/" in relative_text
        or "%" in relative_text
        or ":" in relative_text
        or any(
            _WINDOWS_NPM_CMD_SHIM_SEGMENT.fullmatch(part) is None
            for part in target_parts
        )
    ):
        raise DependencyObservationError(
            "dependencies.npm-launcher-invalid",
            f"npm command shim target is not a safe node_modules path: {launcher}",
        )
    prefix_root = launcher.parent.resolve(strict=True)
    modules = prefix_root.parent if local_bin_shim else prefix_root / "node_modules"
    target = (
        modules.joinpath(*relative.parts)
        if local_bin_shim
        else prefix_root.joinpath(*relative.parts)
    )
    try:
        resolved_modules = modules.resolve(strict=True)
        _require_no_link_components(target, modules if local_bin_shim else prefix_root)
        resolved_target = target.resolve(strict=True)
    except OSError as exc:
        raise DependencyObservationError(
            "dependencies.npm-launcher-invalid",
            f"npm command shim target is unavailable: {launcher}",
        ) from exc
    if (
        not resolved_modules.is_dir()
        or not resolved_target.is_file()
        or not resolved_target.is_relative_to(resolved_modules)
    ):
        raise DependencyObservationError(
            "dependencies.npm-launcher-invalid",
            f"npm command shim target escapes its exact package prefix: {launcher}",
        )
    return resolved_target


_windows_npm_cmd_target = resolve_windows_npm_cmd_target


def _npm_declared_bin_target(package_root: Path, command: str) -> Path:
    resolved_root = package_root.resolve(strict=True)
    manifest = resolved_root / "package.json"
    content = _stable_file_bytes(manifest, limit=_MAX_NPM_OWNERSHIP_MANIFEST_BYTES + 1)
    if len(content) > _MAX_NPM_OWNERSHIP_MANIFEST_BYTES:
        raise DependencyObservationError(
            "dependencies.npm-launcher-manifest-oversized",
            f"npm ownership manifest exceeds the limit: {manifest}",
        )
    try:
        value = json.loads(content.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise DependencyObservationError(
            "dependencies.npm-launcher-manifest-invalid",
            f"npm ownership manifest is invalid: {manifest}",
        ) from exc
    if not isinstance(value, Mapping):
        raise DependencyObservationError(
            "dependencies.npm-launcher-manifest-invalid",
            f"npm ownership manifest is not an object: {manifest}",
        )
    package_name = value.get("name")
    if (
        not isinstance(package_name, str)
        or _NPM_PACKAGE_NAME.fullmatch(package_name) is None
    ):
        raise DependencyObservationError(
            "dependencies.npm-launcher-manifest-invalid",
            f"npm ownership manifest has an invalid package name: {manifest}",
        )
    modules_root, expected_root = _npm_expected_package_root(
        resolved_root, package_name
    )
    if expected_root != resolved_root:
        raise DependencyObservationError(
            "dependencies.npm-launcher-binding-invalid",
            f"npm package name {package_name!r} does not match {resolved_root}",
        )
    declared = value.get("bin")
    target_value: object | None = None
    if isinstance(declared, str):
        if _npm_command_matches(package_name.rsplit("/", 1)[-1], command):
            target_value = declared
    elif isinstance(declared, Mapping):
        matching = [
            target
            for name, target in declared.items()
            if isinstance(name, str) and _npm_command_matches(name, command)
        ]
        if len(matching) == 1:
            target_value = matching[0]
        elif len(matching) > 1:
            raise DependencyObservationError(
                "dependencies.npm-launcher-binding-invalid",
                f"npm package {package_name!r} declares command {command!r} twice",
            )
    if not isinstance(target_value, str) or not target_value:
        raise DependencyObservationError(
            "dependencies.npm-launcher-binding-invalid",
            f"npm package {package_name!r} does not declare command {command!r}",
        )
    raw_parts = target_value.split("/")
    relative = PurePosixPath(*raw_parts)
    if (
        any(part in {"", ".", ".."} for part in raw_parts)
        or relative.is_absolute()
        or "\\" in target_value
        or "%" in target_value
        or ":" in target_value
    ):
        raise DependencyObservationError(
            "dependencies.npm-launcher-binding-invalid",
            f"npm package {package_name!r} declares an unsafe bin target",
        )
    target = resolved_root.joinpath(*relative.parts)
    try:
        _require_no_link_components(target, resolved_root)
        resolved_target = target.resolve(strict=True)
    except OSError as exc:
        raise DependencyObservationError(
            "dependencies.npm-launcher-binding-invalid",
            f"npm package {package_name!r} bin target is unavailable",
        ) from exc
    if (
        not resolved_target.is_file()
        or not resolved_target.is_relative_to(resolved_root)
        or not resolved_root.is_relative_to(modules_root)
    ):
        raise DependencyObservationError(
            "dependencies.npm-launcher-binding-invalid",
            f"npm package {package_name!r} bin target is not a safe package file",
        )
    return resolved_target


def _npm_expected_package_root(
    package_root: Path, package_name: str
) -> tuple[Path, Path]:
    if package_name.startswith("@"):
        scope, name = package_name.split("/", 1)
        modules_root = package_root.parent.parent
        expected = modules_root / scope / name
    else:
        modules_root = package_root.parent
        expected = modules_root / package_name
    if modules_root.name.casefold() != "node_modules":
        raise DependencyObservationError(
            "dependencies.npm-launcher-binding-invalid",
            f"npm package root is not installed below node_modules: {package_root}",
        )
    try:
        return modules_root.resolve(strict=True), expected.resolve(strict=True)
    except OSError as exc:
        raise DependencyObservationError(
            "dependencies.npm-launcher-binding-invalid",
            f"npm package name {package_name!r} does not identify {package_root}",
        ) from exc


def _require_no_link_components(path: Path, boundary: Path) -> None:
    current = boundary
    try:
        relative = path.relative_to(boundary)
    except ValueError as exc:
        raise DependencyObservationError(
            "dependencies.npm-launcher-binding-invalid",
            f"npm launcher path escaped its boundary: {path}",
        ) from exc
    for part in relative.parts:
        current = current / part
        try:
            metadata = current.lstat()
        except OSError as exc:
            raise DependencyObservationError(
                "dependencies.npm-launcher-binding-invalid",
                f"npm launcher path component is unavailable: {current}",
            ) from exc
        attributes = getattr(metadata, "st_file_attributes", 0)
        if stat.S_ISLNK(metadata.st_mode) or attributes & 0x0400:
            raise DependencyObservationError(
                "dependencies.npm-launcher-binding-invalid",
                f"npm launcher path contains a link or junction: {current}",
            )


def _npm_command_name(command: str) -> str:
    name = Path(command).name
    for suffix in (".cmd", ".bat", ".ps1", ".exe"):
        if name.casefold().endswith(suffix):
            name = name[: -len(suffix)]
            break
    if not name or "/" in name or "\\" in name or "%" in name or ":" in name:
        raise DependencyObservationError(
            "dependencies.npm-launcher-binding-invalid",
            "npm lifecycle command name is invalid",
        )
    return name


def _npm_command_matches(declared: str, requested: str) -> bool:
    return (
        declared.casefold() == requested.casefold()
        if os.name == "nt"
        else declared == requested
    )
