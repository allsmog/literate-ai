"""Attempt-owned Python materialization and isolated -I -S -B runtime launcher.

Materializes verified provider packages into private directories with exact
RetainedPackageTree custody, verifies zero consumer/stdlib shadowing, and
launches Python commands through a manifest-verified -I -S -B bootstrap that
blocks ambient site-packages, user-site, .pth files, and PYTHONPATH escapes.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from literate_ai._filesystem import (
    path_is_link_or_reparse,
    require_safe_directory,
    stat_is_link_or_reparse,
)
from literate_ai.adapters.exclusive_directory import (
    directory_node,
    publish_directory_exclusive,
)
from literate_ai.adapters.retained_package_tree import (
    RetainedPackageTree,
    write_staged_package,
)
from literate_ai.adapters.retained_python_authority import (
    RetainedPythonBridgeError,
    VerifiedPythonBridgeAuthority,
    VerifiedPythonProvider,
    _fail,
)
from literate_ai.contracts import ContentIdentity, canonical_identity
from literate_ai.contracts.identity import canonical_json_bytes
from literate_ai.contracts.repositories import RepositoryBuildEnvironment
from literate_ai.contracts.retained_python import (
    FORBIDDEN_AMBIENT_PYTHON_ENV_VARS,
    RetainedPythonImportOriginObservation,
    RetainedPythonInterpreterSpec,
)

_INTERPRETER_PROBE_CODE = """
import json, platform, sys
print(json.dumps({
    "implementation": sys.implementation.name,
    "major": sys.version_info.major,
    "minor": sys.version_info.minor,
    "micro": sys.version_info.micro,
    "platform_system": platform.system(),
    "machine": platform.machine(),
    "isolated": bool(sys.flags.isolated),
    "no_site": bool(sys.flags.no_site),
    "dont_write_bytecode": bool(sys.flags.dont_write_bytecode),
    "stdlib_paths": list(sys.path),
}))
""".strip()

_BOOTSTRAP_SOURCE = r'''"""Framework-owned sealed Python launcher (-I -S -B)."""

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import runpy
import stat
import sys
from pathlib import Path

_MANIFEST_PATH = __MANIFEST_PATH__
_MANIFEST_SHA256 = __MANIFEST_SHA256__


def _abort(message: str) -> None:
    sys.stderr.write(f"retained_python.launcher_refused: {message}\n")
    raise SystemExit(125)


def _is_link(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode)


def _load_verified_manifest() -> dict:
    if not (
        sys.flags.isolated
        and sys.flags.no_site
        and sys.flags.dont_write_bytecode
    ):
        _abort("interpreter was not started with -I -S -B isolation flags")
    manifest_file = Path(_MANIFEST_PATH)
    if _is_link(manifest_file) or not manifest_file.is_file():
        _abort("launcher manifest missing or unsafe")
    raw = manifest_file.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _MANIFEST_SHA256:
        _abort("launcher manifest digest mismatch")
    return json.loads(raw.decode("utf-8"))


def _verify_provider_roots(
    providers: list[dict],
) -> tuple[list[str], dict[str, set[str]], dict[str, set[str]]]:
    abs_roots: list[str] = []
    package_roots: dict[str, set[str]] = {}
    namespace_roots: dict[str, set[str]] = {}
    for entry in providers:
        root = Path(entry["abs_root"])
        if _is_link(root) or not root.is_dir():
            _abort(f"provider root unavailable: {entry['package_root']}")
        resolved_root = str(root.resolve(strict=True))
        expected_files: dict[str, str] = entry["files"]
        seen: set[str] = set()
        for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
            current_dir = Path(dirpath)
            if _is_link(current_dir):
                _abort(f"provider directory is a symlink: {dirpath}")
            for dname in dirnames:
                child = current_dir / dname
                if _is_link(child):
                    _abort(f"provider contains symlink directory: {child}")
            for fname in filenames:
                fpath = current_dir / fname
                if _is_link(fpath) or not fpath.is_file():
                    _abort(f"provider contains unsafe file: {fpath}")
                rel = fpath.relative_to(resolved_root).as_posix()
                if rel not in expected_files:
                    _abort(f"provider contains unexpected file: {rel}")
                digest = hashlib.sha256(fpath.read_bytes()).hexdigest()
                if digest != expected_files[rel]:
                    _abort(f"provider file mutated: {rel}")
                seen.add(rel)
        if seen != set(expected_files):
            _abort(f"provider missing verified files in {entry['package_root']}")
        abs_roots.append(resolved_root)
        for pkg in entry["top_level_packages"]:
            package_roots.setdefault(pkg, set()).add(resolved_root)
        for ns in entry.get("namespace_packages", []):
            namespace_roots.setdefault(ns, set()).add(resolved_root)
    return abs_roots, package_roots, namespace_roots


def _path_within_any(candidate: str, allowed_roots: set[str]) -> bool:
    try:
        resolved = str(Path(candidate).resolve(strict=True))
    except OSError:
        return False
    for root in allowed_roots:
        if resolved == root or resolved.startswith(root + os.sep):
            return True
    return False


class _SealedOriginMetaFinder:
    """Enforce that bound provider packages resolve ONLY from sealed roots."""

    def __init__(
        self,
        package_roots: dict[str, set[str]],
        namespace_roots: dict[str, set[str]],
        delegate,
    ) -> None:
        self._package_roots = package_roots
        self._namespace_roots = namespace_roots
        self._delegate = delegate

    def find_spec(self, fullname, path=None, target=None):
        spec = self._delegate.find_spec(fullname, path, target)
        if spec is None:
            return None
        top = fullname.split(".", 1)[0]
        allowed = self._package_roots.get(top)
        if allowed is None:
            return spec
        origin = spec.origin
        if origin and origin not in {"namespace", "built-in", "frozen"}:
            if not _path_within_any(origin, allowed):
                raise ImportError(
                    f"retained_python.origin_escape: module {fullname!r} "
                    f"resolved to {origin!r} outside sealed provider roots"
                )
        locs = spec.submodule_search_locations
        if locs:
            for loc in locs:
                if not _path_within_any(str(loc), allowed):
                    raise ImportError(
                        f"retained_python.origin_escape: package {fullname!r} "
                        f"search location {loc!r} escapes sealed provider roots"
                    )
        return spec


def _configure_sealed_runtime(manifest: dict) -> None:
    abs_roots, package_roots, namespace_roots = _verify_provider_roots(
        manifest["providers"]
    )
    execution_root = str(Path(manifest["execution_root"]).resolve(strict=True))
    stdlib_roots = [
        p
        for p in manifest["stdlib_roots"]
        if "site-packages" not in p and "dist-packages" not in p
    ]
    sys.path[:] = [execution_root, *abs_roots, *stdlib_roots]
    new_meta_path = []
    for finder in sys.meta_path:
        if finder is importlib.machinery.PathFinder:
            new_meta_path.append(
                _SealedOriginMetaFinder(package_roots, namespace_roots, finder)
            )
        else:
            new_meta_path.append(finder)
    sys.meta_path[:] = new_meta_path


def _dispatch(argv: list[str]) -> None:
    idx = 0
    while idx < len(argv):
        arg = argv[idx]
        if arg in {"-I", "-S", "-B", "-E", "-s", "-u", "-O", "-OO"}:
            idx += 1
            continue
        if arg in {"-V", "--version"}:
            print(f"Python {sys.version.split()[0]}")
            return
        if arg == "-W" and idx + 1 < len(argv):
            idx += 2
            continue
        if arg == "-X" and idx + 1 < len(argv):
            idx += 2
            continue
        if arg == "-c":
            if idx + 1 >= len(argv):
                _abort("-c requires a command string")
            code = argv[idx + 1]
            sys.argv = ["-c", *argv[idx + 2 :]]
            namespace = {"__name__": "__main__", "__package__": None}
            exec(compile(code, "<string>", "exec"), namespace)
            return
        if arg == "-m":
            if idx + 1 >= len(argv):
                _abort("-m requires a module name")
            mod_name = argv[idx + 1]
            sys.argv = [mod_name, *argv[idx + 2 :]]
            runpy.run_module(mod_name, run_name="__main__", alter_sys=True)
            return
        if arg.startswith("-"):
            _abort(f"unsupported interpreter option: {arg}")
        script = argv[idx]
        sys.argv = [script, *argv[idx + 1 :]]
        runpy.run_path(script, run_name="__main__")
        return
    _abort("interactive stdin mode is unsupported in sealed Python launcher")


def main() -> None:
    manifest = _load_verified_manifest()
    _configure_sealed_runtime(manifest)
    _dispatch(sys.argv[1:])


if __name__ == "__main__":
    main()
'''


@dataclass(frozen=True, slots=True)
class ObservedPythonInterpreter:
    """Verified observation of the selected host Python interpreter under -I -S -B."""

    executable: Path
    executable_sha256: str
    implementation: str
    major: int
    minor: int
    micro: int
    platform_system: str
    machine: str
    stdlib_paths: tuple[str, ...]

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(
            {
                "schema": "literate-ai/retained-python-interpreter-observation@1",
                "executable_sha256": self.executable_sha256,
                "implementation": self.implementation,
                "major": self.major,
                "minor": self.minor,
                "micro": self.micro,
                "platform_system": self.platform_system,
                "machine": self.machine,
            }
        )


def observe_retained_python_interpreter(
    python_executable: Path | str | None = None,
    *,
    expected: RetainedPythonInterpreterSpec | None = None,
) -> ObservedPythonInterpreter:
    """Inspect the selected Python interpreter under strict -I -S -B isolation."""

    exe = Path(sys.executable if python_executable is None else python_executable)
    try:
        resolved_exe = exe.resolve(strict=True)
        exe_stat = resolved_exe.stat()
    except OSError as exc:
        raise RetainedPythonBridgeError(
            "retained_python.interpreter_missing",
            f"selected Python interpreter is unavailable: {exe}",
        ) from exc
    if not stat.S_ISREG(exe_stat.st_mode):
        _fail(
            "retained_python.interpreter_invalid",
            f"selected Python interpreter is not a regular file: {resolved_exe}",
        )
    digest = hashlib.sha256(resolved_exe.read_bytes()).hexdigest()

    clean_env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in FORBIDDEN_AMBIENT_PYTHON_ENV_VARS
    }
    try:
        completed = subprocess.run(
            [str(resolved_exe), "-I", "-S", "-B", "-c", _INTERPRETER_PROBE_CODE],
            capture_output=True,
            text=True,
            check=False,
            env=clean_env,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RetainedPythonBridgeError(
            "retained_python.interpreter_probe_failed",
            f"failed to probe selected Python interpreter: {exc}",
        ) from exc
    if completed.returncode != 0:
        _fail(
            "retained_python.interpreter_probe_failed",
            f"Python interpreter probe exited {completed.returncode}: "
            f"{completed.stderr.strip()}",
        )
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise RetainedPythonBridgeError(
            "retained_python.interpreter_probe_failed",
            f"malformed Python interpreter probe output: {exc}",
        ) from exc

    if not (
        payload.get("isolated")
        and payload.get("no_site")
        and payload.get("dont_write_bytecode")
    ):
        _fail(
            "retained_python.interpreter_isolation_failed",
            "selected Python interpreter did not honor -I -S -B isolation flags",
        )
    stdlib_paths = tuple(
        str(item)
        for item in payload.get("stdlib_paths", [])
        if isinstance(item, str)
        and item
        and "site-packages" not in item
        and "dist-packages" not in item
    )
    if not stdlib_paths:
        _fail(
            "retained_python.interpreter_stdlib_missing",
            "selected Python interpreter reported no isolated stdlib paths",
        )
    observed = ObservedPythonInterpreter(
        executable=resolved_exe,
        executable_sha256=digest,
        implementation=str(payload["implementation"]),
        major=int(payload["major"]),
        minor=int(payload["minor"]),
        micro=int(payload["micro"]),
        platform_system=str(payload["platform_system"]),
        machine=str(payload["machine"]),
        stdlib_paths=stdlib_paths,
    )
    if expected is not None:
        if (
            observed.implementation != expected.implementation
            or observed.major != expected.major
            or observed.minor != expected.minor
            or observed.platform_system != expected.platform_system
            or observed.machine != expected.machine
        ):
            _fail(
                "retained_python.interpreter_mismatch",
                f"host Python ({observed.implementation} "
                f"{observed.major}.{observed.minor} "
                f"{observed.platform_system}/{observed.machine}) "
                "differs from workspace plan "
                f"({expected.implementation} {expected.major}.{expected.minor} "
                f"{expected.platform_system}/{expected.machine})",
            )
    return observed


def current_interpreter_spec() -> RetainedPythonInterpreterSpec:
    """Return the RetainedPythonInterpreterSpec matching the current host Python."""

    return RetainedPythonInterpreterSpec(
        implementation=sys.implementation.name,
        major=sys.version_info.major,
        minor=sys.version_info.minor,
        platform_system=platform.system(),
        machine=platform.machine(),
    )


@dataclass(frozen=True, slots=True)
class MaterializedPythonWorkspace:
    """Attempt-owned materialized Python provider roots with tree custody."""

    workspace_root: Path
    providers: tuple[tuple[VerifiedPythonProvider, RetainedPackageTree], ...]
    materialization_identity: ContentIdentity

    def require_unchanged(self) -> None:
        for _provider, tree in self.providers:
            try:
                tree.require_unchanged()
            except (OSError, ValueError) as exc:
                raise RetainedPythonBridgeError(
                    "retained_python.materialized_custody_changed",
                    f"materialized provider package changed on disk: {exc}",
                ) from exc


def materialize_verified_python_providers(
    workspace_root: Path,
    authority: VerifiedPythonBridgeAuthority,
) -> MaterializedPythonWorkspace:
    """Materialize every verified provider into its private workspace root."""

    require_safe_directory(workspace_root)
    resolved_workspace = workspace_root.resolve(strict=True)
    provider_trees: list[tuple[VerifiedPythonProvider, RetainedPackageTree]] = []
    manifest_entries: list[dict[str, object]] = []
    for provider in authority.providers:
        dest = resolved_workspace.joinpath(
            *PurePosixPath(provider.binding.package_root).parts
        )
        if not dest.resolve(strict=False).is_relative_to(resolved_workspace):
            _fail(
                "retained_python.package_root_escape",
                f"package_root escapes workspace: {provider.binding.package_root!r}",
            )
        if dest.exists() or dest.is_symlink():
            _fail(
                "retained_python.package_root_occupied",
                "private package root is already occupied: "
                f"{provider.binding.package_root!r}",
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        require_safe_directory(dest.parent)
        dest.mkdir(mode=0o700)
        try:
            tree = write_staged_package(dest, provider.files)
        except (OSError, ValueError) as exc:
            raise RetainedPythonBridgeError(
                "retained_python.materialization_failed",
                f"failed to materialize provider "
                f"{provider.binding.provider_project_id!r}: {exc}",
            ) from exc
        provider_trees.append((provider, tree))
        manifest_entries.append(
            {
                "provider_project_id": provider.binding.provider_project_id,
                "package_root": provider.binding.package_root,
                "provider_identity": provider.identity.uri,
                "package_files_identity": provider.package_files_identity.uri,
            }
        )

    materialization_identity = canonical_identity(
        {
            "schema": "literate-ai/retained-python-materialization@1",
            "authority_identity": authority.authority_identity.uri,
            "providers": manifest_entries,
        }
    )
    materialized = MaterializedPythonWorkspace(
        workspace_root=resolved_workspace,
        providers=tuple(provider_trees),
        materialization_identity=materialization_identity,
    )
    materialized.require_unchanged()
    return materialized


def materialize_retained_python_destinations(
    destination_root: Path,
    authority: VerifiedPythonBridgeAuthority,
) -> MaterializedPythonWorkspace:
    """Transactionally publish verified providers under a disposable destination root.

    Uses exclusive directory publication and rolls back ONLY unchanged
    attempt-owned directories on error, preserving pre-existing foreign files.
    """

    require_safe_directory(destination_root)
    resolved_root = destination_root.resolve(strict=True)
    published: list[tuple[VerifiedPythonProvider, Path, RetainedPackageTree]] = []
    stage_parent = Path(tempfile.mkdtemp(prefix=".litai-py-stage-", dir=resolved_root))
    try:
        for index, provider in enumerate(authority.providers):
            target = resolved_root.joinpath(
                *PurePosixPath(provider.binding.package_root).parts
            )
            if target.exists() or target.is_symlink():
                _fail(
                    "retained_python.destination_occupied",
                    f"destination already exists: {provider.binding.package_root!r}",
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            require_safe_directory(target.parent)
            parent_node = directory_node(target.parent)
            stage_dir = target.parent / f".litai-stage-{os.getpid()}-{index}"
            stage_dir.mkdir(mode=0o700)
            try:
                tree = write_staged_package(stage_dir, provider.files)
                source_node = directory_node(stage_dir)
                publish_directory_exclusive(
                    stage_dir,
                    target,
                    expected_source=source_node,
                    expected_parent=parent_node,
                )
                relocated = tree.relocated(target)
                published.append((provider, target, relocated))
            except Exception:
                if stage_dir.exists() and not stage_dir.is_symlink():
                    shutil.rmtree(stage_dir, ignore_errors=True)
                raise
    except Exception as exc:
        # Roll back ONLY unchanged directories owned by this attempt.
        for _provider, target, tree in reversed(published):
            try:
                tree.require_unchanged()
            except Exception:
                # Foreign or concurrent modification detected: preserve it!
                continue
            shutil.rmtree(target, ignore_errors=True)
        if isinstance(exc, RetainedPythonBridgeError):
            raise
        raise RetainedPythonBridgeError(
            "retained_python.destination_publish_failed",
            f"failed to publish materialized Python packages: {exc}",
        ) from exc
    finally:
        if stage_parent.exists() and not stage_parent.is_symlink():
            shutil.rmtree(stage_parent, ignore_errors=True)

    manifest_entries = [
        {
            "provider_project_id": provider.binding.provider_project_id,
            "package_root": provider.binding.package_root,
            "provider_identity": provider.identity.uri,
            "package_files_identity": provider.package_files_identity.uri,
        }
        for provider, _target, _tree in published
    ]
    materialization_identity = canonical_identity(
        {
            "schema": "literate-ai/retained-python-materialization@1",
            "authority_identity": authority.authority_identity.uri,
            "providers": manifest_entries,
        }
    )
    return MaterializedPythonWorkspace(
        workspace_root=resolved_root,
        providers=tuple((provider, tree) for provider, _target, tree in published),
        materialization_identity=materialization_identity,
    )


def verify_consumer_no_shadowing(
    implementation_root: Path,
    authority: VerifiedPythonBridgeAuthority,
) -> None:
    """Refuse consumer trees that shadow bound Python packages or ship .pth files."""

    require_safe_directory(implementation_root)
    bound_top_packages: dict[str, VerifiedPythonProvider] = {}
    bound_namespaces: set[str] = set()
    bound_relpaths: set[str] = set()
    for provider in authority.providers:
        for top in provider.top_level_packages:
            bound_top_packages[top.casefold()] = provider
        for ns in provider.binding.namespace_packages:
            bound_namespaces.add(ns.split(".", 1)[0].casefold())
        for item in provider.files:
            bound_relpaths.add(item.path.casefold())

    # Check both implementation_root and implementation_root/src as Python search roots.
    search_roots = [implementation_root]
    src_child = implementation_root / "src"
    if (
        src_child.exists()
        and not path_is_link_or_reparse(src_child)
        and src_child.is_dir()
    ):
        search_roots.append(src_child)

    for search_root in search_roots:
        with os.scandir(search_root) as entries:
            for entry in entries:
                entry_path = search_root / entry.name
                meta = entry_path.lstat()
                if stat_is_link_or_reparse(meta):
                    _fail(
                        "retained_python.consumer_symlink_forbidden",
                        "consumer implementation contains symlink: "
                        f"{entry_path.relative_to(implementation_root).as_posix()!r}",
                    )
                name = entry.name
                if stat.S_ISREG(meta.st_mode) and name.endswith(".py"):
                    mod_name = name[:-3].casefold()
                elif stat.S_ISDIR(meta.st_mode):
                    mod_name = name.casefold()
                else:
                    continue
                if mod_name in bound_top_packages:
                    if mod_name not in bound_namespaces:
                        owner = bound_top_packages[mod_name]
                        _fail(
                            "retained_python.consumer_shadowing",
                            "consumer implementation shadows bound provider "
                            f"package {name!r} "
                            f"owned by {owner.binding.provider_project_id!r}",
                        )
                    init_file = entry_path / "__init__.py"
                    if init_file.exists() or init_file.is_symlink():
                        _fail(
                            "retained_python.consumer_shadowing",
                            "consumer implementation ships __init__.py inside "
                            f"bound namespace {name!r}",
                        )

    # Reject any .pth file anywhere in the consumer implementation tree.
    for dirpath, dirnames, filenames in os.walk(implementation_root, followlinks=False):
        current = Path(dirpath)
        for dname in list(dirnames):
            if dname in {".git", "__pycache__"}:
                dirnames.remove(dname)
                continue
            if path_is_link_or_reparse(current / dname):
                rel = (current / dname).relative_to(implementation_root).as_posix()
                _fail(
                    "retained_python.consumer_symlink_forbidden",
                    f"consumer implementation contains symlink directory: {rel!r}",
                )
        for fname in filenames:
            if fname.lower().endswith(".pth"):
                rel = (current / fname).relative_to(implementation_root).as_posix()
                _fail(
                    "retained_python.pth_forbidden",
                    f"consumer implementation contains forbidden .pth file: {rel!r}",
                )


@dataclass(frozen=True, slots=True)
class IsolatedPythonLauncher:
    """Attempt-owned -I -S -B Python launcher bound to materialized packages."""

    bin_dir: Path
    python3_shim: Path
    manifest_path: Path
    manifest_sha256: str
    bootstrap_path: Path
    interpreter: ObservedPythonInterpreter
    environment_overrides: dict[str, str]
    removed_environment_keys: tuple[str, ...]


def build_isolated_python_launcher(
    workspace_root: Path,
    *,
    execution_root: Path,
    materialized: MaterializedPythonWorkspace,
    interpreter: ObservedPythonInterpreter,
    runtime_environment: tuple[RepositoryBuildEnvironment, ...] = (),
) -> IsolatedPythonLauncher:
    """Create a manifest-verified -I -S -B launcher inside workspace_root."""

    resolved_workspace = workspace_root.resolve(strict=True)
    resolved_execution = execution_root.resolve(strict=True)
    bin_dir = resolved_workspace / ".litai-py-bin"
    if bin_dir.exists() or bin_dir.is_symlink():
        _fail(
            "retained_python.launcher_dir_occupied", "launcher directory already exists"
        )
    bin_dir.mkdir(mode=0o700)

    manifest_providers: list[dict[str, object]] = []
    for provider, tree in materialized.providers:
        manifest_providers.append(
            {
                "provider_project_id": provider.binding.provider_project_id,
                "package_root": provider.binding.package_root,
                "abs_root": str(tree.root.resolve(strict=True)),
                "top_level_packages": list(provider.top_level_packages),
                "namespace_packages": list(provider.binding.namespace_packages),
                "files": {
                    item.path: hashlib.sha256(item.content).hexdigest()
                    for item in provider.files
                },
            }
        )

    manifest_doc = {
        "schema": "literate-ai/retained-python-launcher-manifest@1",
        "execution_root": str(resolved_execution),
        "stdlib_roots": list(interpreter.stdlib_paths),
        "providers": manifest_providers,
    }
    manifest_bytes = canonical_json_bytes(manifest_doc) + b"\n"
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    manifest_path = bin_dir / f"manifest.{manifest_sha256[:16]}.json"
    with manifest_path.open("xb") as handle:
        handle.write(manifest_bytes)
    if os.name != "nt":
        os.chmod(manifest_path, 0o400)

    bootstrap_source = _BOOTSTRAP_SOURCE.replace(
        "__MANIFEST_PATH__", repr(str(manifest_path))
    ).replace("__MANIFEST_SHA256__", repr(manifest_sha256))
    bootstrap_path = bin_dir / "bootstrap.py"
    with bootstrap_path.open("xb") as handle:
        handle.write(bootstrap_source.encode("utf-8"))
    if os.name != "nt":
        os.chmod(bootstrap_path, 0o400)

    unset_clause = " ".join(sorted(FORBIDDEN_AMBIENT_PYTHON_ENV_VARS))
    shim_script = (
        "#!/bin/sh\n"
        f"unset {unset_clause}\n"
        f"exec {shlex.quote(str(interpreter.executable))} -I -S -B "
        f'{shlex.quote(str(bootstrap_path))} "$@"\n'
    )
    python3_posix = bin_dir / "python3"
    python_posix = bin_dir / "python"
    for shim in (python3_posix, python_posix):
        with shim.open("xb") as handle:
            handle.write(shim_script.encode("utf-8"))
        if os.name != "nt":
            os.chmod(shim, 0o700)

    if os.name == "nt":
        clear_lines = "\r\n".join(
            f'set "{name}="' for name in sorted(FORBIDDEN_AMBIENT_PYTHON_ENV_VARS)
        )
        cmd_script = (
            "@echo off\r\n"
            "setlocal\r\n"
            f"{clear_lines}\r\n"
            f'"{interpreter.executable}" -I -S -B "{bootstrap_path}" %*\r\n'
            "exit /b %ERRORLEVEL%\r\n"
        )
        python3_shim = bin_dir / "python3.cmd"
        python_cmd_shim = bin_dir / "python.cmd"
        for shim in (python3_shim, python_cmd_shim):
            with shim.open("xb") as handle:
                handle.write(cmd_script.encode("utf-8"))
    else:
        python3_shim = python3_posix

    current_path = os.environ.get("PATH", "")
    if os.name == "nt" and current_path:
        filtered_entries: list[str] = []
        for entry in current_path.split(os.pathsep):
            if not entry:
                continue
            entry_dir = Path(entry)
            has_python_exe = (entry_dir / "python.exe").exists() or (
                entry_dir / "python3.exe"
            ).exists()
            has_system_tools = (entry_dir / "cmd.exe").exists() or (
                entry_dir / "make.exe"
            ).exists()
            if has_python_exe and not has_system_tools:
                continue
            filtered_entries.append(entry)
        effective_path = os.pathsep.join(filtered_entries)
    else:
        effective_path = current_path
    env_overrides: dict[str, str] = {
        "PATH": f"{bin_dir}{os.pathsep}{effective_path}"
        if effective_path
        else str(bin_dir),
        "PYTHON": str(python3_shim),
        "LITAI_PYTHON_LAUNCHER": str(python3_shim),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for item in runtime_environment:
        env_overrides[item.name] = item.value

    return IsolatedPythonLauncher(
        bin_dir=bin_dir,
        python3_shim=python3_shim,
        manifest_path=manifest_path,
        manifest_sha256=manifest_sha256,
        bootstrap_path=bootstrap_path,
        interpreter=interpreter,
        environment_overrides=env_overrides,
        removed_environment_keys=tuple(sorted(FORBIDDEN_AMBIENT_PYTHON_ENV_VARS)),
    )


def verify_sealed_python_import_origins(
    launcher: IsolatedPythonLauncher,
    authority: VerifiedPythonBridgeAuthority,
    *,
    materialized: MaterializedPythonWorkspace,
) -> tuple[RetainedPythonImportOriginObservation, ...]:
    """Probe every bound Python capability module under -I -S -B and hostile PYTHONPATH.

    Proves:
    1. Ambient PYTHONPATH (including an injected canary/shadow) is ignored.
    2. Stdlib imports resolve strictly inside isolated stdlib paths.
    3. Every declared provider capability module and symbol resolves strictly
       beneath its assigned sealed private package root with matching SHA-256.
    """

    targets: list[dict[str, object]] = []
    expected_digests: dict[tuple[str, str], dict[str, str]] = {}
    root_by_provider: dict[str, Path] = {}
    for provider, tree in materialized.providers:
        pid = provider.binding.provider_project_id
        root_by_provider[pid] = tree.root.resolve(strict=True)
        expected_digests[(pid, provider.binding.package_root)] = {
            item.path: hashlib.sha256(item.content).hexdigest()
            for item in provider.files
        }
        for cap in provider.binding.import_surface.capabilities:
            targets.append(
                {
                    "provider_project_id": pid,
                    "package_root": provider.binding.package_root,
                    "module": cap.module,
                    "symbols": list(cap.symbols),
                }
            )

    probe_code = """
import importlib, json, sys
from pathlib import Path

payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
targets = payload["targets"]
stdlib_roots = [
    str(Path(p).resolve()) for p in payload["stdlib_paths"] if Path(p).exists()
]

# 1. Confirm ambient canary cannot be imported.
try:
    import litai_ambient_canary_probe_9f3a  # noqa: F401
    raise RuntimeError("ambient PYTHONPATH canary leaked into isolated launcher")
except ModuleNotFoundError:
    pass

# 2. Confirm stdlib imports resolve inside stdlib_roots.
for std_name in ("json", "fractions", "pathlib"):
    mod = importlib.import_module(std_name)
    origin = str(Path(mod.__file__).resolve(strict=True))
    if not any(
        origin == r or origin.startswith(r + "/") or origin.startswith(r + "\\\\")
        for r in stdlib_roots
    ):
        raise RuntimeError(
            f"stdlib module {std_name!r} resolved outside stdlib: {origin!r}"
        )

# 3. Import every declared capability module and verify every symbol + origin.
observations = []
for item in targets:
    mod = importlib.import_module(item["module"])
    for sym in item["symbols"]:
        if not hasattr(mod, sym):
            raise RuntimeError(
                f"module {item['module']!r} missing declared symbol {sym!r}"
            )
    origin = getattr(mod, "__file__", None)
    if not origin:
        raise RuntimeError(f"module {item['module']!r} has no concrete __file__ origin")
    observations.append({
        "provider_project_id": item["provider_project_id"],
        "package_root": item["package_root"],
        "module": item["module"],
        "origin": str(Path(origin).resolve(strict=True)),
    })

print(json.dumps({"observations": observations}))
""".strip()

    with tempfile.TemporaryDirectory(prefix="litai-ambient-canary-") as canary_dir:
        canary_root = Path(canary_dir).resolve()
        (canary_root / "litai_ambient_canary_probe_9f3a.py").write_text(
            "LEAKED = True\n", encoding="utf-8"
        )
        # Also plant a hostile shadow of the first provider's top-level package!
        first_top = authority.providers[0].top_level_packages[0]
        shadow_pkg = canary_root / first_top
        shadow_pkg.mkdir(parents=True, exist_ok=True)
        (shadow_pkg / "__init__.py").write_text(
            "raise RuntimeError('ambient shadow leaked')\n", encoding="utf-8"
        )

        probe_dir = canary_root / ".litai-probe"
        probe_dir.mkdir(mode=0o700)
        probe_script = probe_dir / "probe.py"
        probe_script.write_text(probe_code + "\n", encoding="utf-8", newline="\n")
        probe_args = probe_dir / "args.json"
        probe_args.write_text(
            json.dumps(
                {
                    "targets": targets,
                    "stdlib_paths": list(launcher.interpreter.stdlib_paths),
                }
            ),
            encoding="utf-8",
            newline="\n",
        )

        probe_env = dict(os.environ)
        for key in launcher.removed_environment_keys:
            probe_env.pop(key, None)
        probe_env.update(launcher.environment_overrides)
        # Inject hostile PYTHONPATH to prove the shim strips it and -I ignores it.
        probe_env["PYTHONPATH"] = str(canary_root)

        completed = subprocess.run(
            [
                str(launcher.python3_shim),
                str(probe_script),
                str(probe_args),
            ],
            capture_output=True,
            text=True,
            check=False,
            env=probe_env,
            timeout=30,
        )
    if completed.returncode != 0:
        _fail(
            "retained_python.import_origin_verification_failed",
            "isolated import-origin verification failed "
            f"(exit {completed.returncode}): "
            f"{(completed.stderr or completed.stdout).strip()}",
        )
    try:
        parsed = json.loads(completed.stdout)
        raw_obs = parsed["observations"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise RetainedPythonBridgeError(
            "retained_python.import_origin_verification_failed",
            f"malformed import-origin verification output: {exc}",
        ) from exc

    observations: list[RetainedPythonImportOriginObservation] = []
    for item in raw_obs:
        pid = str(item["provider_project_id"])
        pkg_root = str(item["package_root"])
        module = str(item["module"])
        origin_path = Path(str(item["origin"]))
        expected_root = root_by_provider[pid]
        if path_is_link_or_reparse(origin_path) or not origin_path.is_file():
            _fail(
                "retained_python.origin_escape",
                f"module {module!r} resolved to unsafe origin {origin_path}",
            )
        try:
            rel_inside_provider = origin_path.relative_to(expected_root).as_posix()
        except ValueError as exc:
            raise RetainedPythonBridgeError(
                "retained_python.origin_escape",
                f"module {module!r} resolved to {origin_path} "
                f"outside sealed root {expected_root}",
            ) from exc
        actual_sha = hashlib.sha256(origin_path.read_bytes()).hexdigest()
        expected_sha = expected_digests[(pid, pkg_root)].get(rel_inside_provider)
        if expected_sha != actual_sha:
            _fail(
                "retained_python.origin_digest_mismatch",
                f"module {module!r} origin bytes differ from "
                "verified provider artifact",
            )
        observations.append(
            RetainedPythonImportOriginObservation(
                provider_project_id=pid,
                package_root=pkg_root,
                module=module,
                resolved_origin=f"{pkg_root}/{rel_inside_provider}",
                origin_sha256=actual_sha,
            )
        )

    observations.sort(key=lambda obs: (obs.provider_project_id, obs.module))
    return tuple(observations)
