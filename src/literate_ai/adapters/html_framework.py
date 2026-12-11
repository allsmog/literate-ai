"""Bind HTML rendering to the imported wheel and the catalog actually in use.

The existing Standard observer owns wheel inventory and distribution identity.
This adapter adds import-location and catalog-byte correspondence; it does not
invent an identity for source checkouts or editable installations. Call again
before publication and require the same observation. Like other in-process
observers, this trusts the interpreter and installed code, not an OS sandbox.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.metadata
import io
import os
import stat
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any

from literate_ai._filesystem import (
    UnsafeFilesystemPathError,
    cross_api_mode,
    require_safe_directory,
    stat_is_link_or_reparse,
)
from literate_ai.adapters.html_source_excerpts import _read_bound_source
from literate_ai.adapters.standard_lifecycle_binding import (
    InstalledFrameworkDistributionMember,
    StandardLifecycleBindingError,
    observe_installed_framework_distribution,
)
from literate_ai.contracts.html_observability import HtmlRenderRefusal
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.diagnostics import debug_stage
from literate_ai.schema_catalog import SchemaCatalogError, schema_catalog_root
from literate_ai.version import SCHEMA_CATALOG_RELEASES


@dataclass(frozen=True, slots=True)
class HtmlFrameworkObservation:
    framework_distribution_identity: ContentIdentity
    schema_catalog_release: str


def _file_signature(node: os.stat_result) -> tuple[int, ...]:
    return (
        node.st_dev,
        node.st_ino,
        node.st_size,
        node.st_mtime_ns,
        cross_api_mode(node),
    )


def _verify_bound_file(
    path: Path,
    expected_digest: str,
    expected_size: int,
    *,
    expected_signature: tuple[int, ...] | None = None,
) -> tuple[int, ...]:
    require_safe_directory(path.parent)
    before = path.lstat()
    if (
        stat_is_link_or_reparse(before)
        or not stat.S_ISREG(before.st_mode)
        or before.st_size != expected_size
    ):
        raise ValueError("bound framework file is unsafe or changed")
    before_sig = _file_signature(before)
    if expected_signature is not None and (
        before_sig[:2] != expected_signature[:2]
        or before_sig[-1] != expected_signature[-1]
    ):
        raise ValueError("bound framework file identity changed")
    flags = os.O_RDONLY
    for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_BINARY", "O_CLOEXEC"):
        flags |= getattr(os, name, 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or _file_signature(opened) != before_sig:
            raise ValueError("bound framework file changed before reading")
        hasher = hashlib.sha256()
        total = 0
        remaining = expected_size + 1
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
        total != expected_size
        or stat_is_link_or_reparse(named)
        or not stat.S_ISREG(named.st_mode)
        or _file_signature(after) != before_sig
        or _file_signature(named) != before_sig
        or f"sha256:{hasher.hexdigest()}" != expected_digest
    ):
        raise ValueError("bound framework file changed during verification")
    return before_sig


def _imported_framework_files() -> tuple[Path, ...]:
    paths = []
    for name, module in tuple(sys.modules.items()):
        if name == "literate_ai" or name.startswith("literate_ai."):
            if module is None:
                continue
            filename = getattr(module, "__file__", None)
            if not filename:
                raise ValueError("imported framework module has no file binding")
            paths.append(Path(filename).resolve(strict=True))
    return tuple(paths)


def _select_imported_distribution() -> tuple[Path, Any]:
    package = sys.modules["literate_ai"]
    imported_init = Path(package.__file__).resolve(strict=True)
    candidates = tuple(
        distribution
        for distribution in importlib.metadata.distributions(name="literate-ai")
        if Path(distribution.locate_file("literate_ai/__init__.py")).resolve(
            strict=True
        )
        == imported_init
    )
    # Ambiguous metadata remains an error even when it names the same files.
    if len(candidates) != 1:
        raise ValueError("one distribution must supply the imported framework")
    return imported_init, candidates[0]


def _record_raw_paths(record_text: str | None) -> tuple[str, ...]:
    if not isinstance(record_text, str):
        return ()
    paths: list[str] = []
    for row in csv.reader(io.StringIO(record_text, newline=""), strict=True):
        if len(row) != 3 or not row[0]:
            raise ValueError("invalid wheel inventory row")
        paths.append(row[0])
    return tuple(paths)


def _locate_member_path(
    distribution: Any,
    logical: str,
    record_paths: tuple[str, ...],
    schema_files: Mapping[str, Path],
) -> Path:
    if logical in schema_files:
        return schema_files[logical]
    direct = Path(distribution.locate_file(logical))
    if os.path.lexists(direct):
        return direct
    for raw in record_paths:
        normalized = PurePosixPath(raw).as_posix()
        if normalized == logical or normalized.endswith("/" + logical):
            located = Path(distribution.locate_file(raw))
            if os.path.lexists(located):
                return located
    raise ValueError(f"wheel member is unavailable: {logical}")


def _capture_member_bindings(
    distribution: Any,
    members: Mapping[str, InstalledFrameworkDistributionMember],
    record_text: str | None,
    schema_files: Mapping[str, Path],
) -> tuple[tuple[Path, str, int, tuple[int, ...]], ...]:
    record_paths = _record_raw_paths(record_text)
    bindings: list[tuple[Path, str, int, tuple[int, ...]]] = []
    for logical, member in sorted(members.items()):
        located = _locate_member_path(distribution, logical, record_paths, schema_files)
        require_safe_directory(located.parent)
        node = located.lstat()
        if (
            stat_is_link_or_reparse(node)
            or not stat.S_ISREG(node.st_mode)
            or node.st_size != member.size
        ):
            raise ValueError("installed framework member is unsafe or changed")
        bindings.append((located, member.digest, member.size, _file_signature(node)))
    return tuple(bindings)


@dataclass(frozen=True, slots=True, init=False)
class BoundHtmlFrameworkObservation:
    """Operation-scoped wheel observation; never caches unverified currentness."""

    observation: HtmlFrameworkObservation
    _imported_init: Path
    _package_parent: Path
    _record_text: str | None
    _direct_url_text: str | None
    _members: Mapping[str, tuple[str, int]]
    _member_files: tuple[tuple[Path, str, int, tuple[int, ...]], ...]
    _schema_roots: tuple[tuple[str, Path, tuple[tuple[str, str, int], ...]], ...]

    def __init__(self) -> None:
        raise TypeError("HTML framework observations require installation capture")

    def __reduce__(self) -> tuple[Any, ...]:
        raise TypeError("HTML framework observations cannot be transported")

    @classmethod
    def capture(cls) -> BoundHtmlFrameworkObservation:
        imported_init, distribution = _select_imported_distribution()
        with debug_stage("html.framework.distribution"):
            observed = observe_installed_framework_distribution(
                distribution_finder=lambda _name: (distribution,)
            )
        members = {member.path: member for member in observed.members}
        package_parent = imported_init.parent.parent
        for imported in _imported_framework_files():
            logical = imported.relative_to(package_parent).as_posix()
            if (
                logical not in members
                or Path(distribution.locate_file(logical)).resolve(strict=True)
                != imported
            ):
                raise ValueError("imported module is not in the observed wheel")

        schema_roots: list[tuple[str, Path, tuple[tuple[str, str, int], ...]]] = []
        schema_files: dict[str, Path] = {}
        for version in ("v1", "v2"):
            root = schema_catalog_root(version).resolve(strict=True)
            prefix = f"share/literate-ai/schemas/{version}/"
            selected = {
                name.removeprefix(prefix): member
                for name, member in members.items()
                if name.startswith(prefix)
            }
            if not selected or set(selected) != {path.name for path in root.iterdir()}:
                raise ValueError("active catalog differs from the wheel inventory")
            entries: list[tuple[str, str, int]] = []
            with debug_stage("html.framework.catalog", version=version):
                for relative, member in sorted(selected.items()):
                    _read_bound_source(
                        root,
                        relative,
                        ContentIdentity.parse_uri(member.digest),
                        member.size,
                    )
                    entries.append((relative, member.digest, member.size))
                    schema_files[prefix + relative] = root / relative
            schema_roots.append((version, root, tuple(entries)))

        record_text = distribution.read_text("RECORD")
        direct_url_text = distribution.read_text("direct_url.json")
        member_files = _capture_member_bindings(
            distribution, members, record_text, schema_files
        )
        observation = HtmlFrameworkObservation(
            observed.identity, SCHEMA_CATALOG_RELEASES["v2"]
        )
        result = object.__new__(cls)
        for name, value in (
            ("observation", observation),
            ("_imported_init", imported_init),
            ("_package_parent", package_parent),
            ("_record_text", record_text),
            ("_direct_url_text", direct_url_text),
            (
                "_members",
                MappingProxyType(
                    {
                        logical: (member.digest, member.size)
                        for logical, member in members.items()
                    }
                ),
            ),
            ("_member_files", member_files),
            ("_schema_roots", tuple(schema_roots)),
        ):
            object.__setattr__(result, name, value)
        result.require_current(verify_all_member_bytes=False)
        return result

    def require_current(
        self, *, verify_all_member_bytes: bool = False
    ) -> HtmlFrameworkObservation:
        imported_init, distribution = _select_imported_distribution()
        if imported_init != self._imported_init:
            raise ValueError("imported framework location changed")
        if (
            distribution.read_text("RECORD") != self._record_text
            or distribution.read_text("direct_url.json") != self._direct_url_text
        ):
            raise ValueError("installed framework metadata changed")

        for imported in _imported_framework_files():
            logical = imported.relative_to(self._package_parent).as_posix()
            expected = self._members.get(logical)
            if (
                expected is None
                or Path(distribution.locate_file(logical)).resolve(strict=True)
                != imported
            ):
                raise ValueError("imported module is not in the observed wheel")
            digest, size = expected
            _verify_bound_file(imported, digest, size)

        for version, expected_root, entries in self._schema_roots:
            root = schema_catalog_root(version).resolve(strict=True)
            require_safe_directory(root)
            if root != expected_root or {path.name for path in root.iterdir()} != {
                relative for relative, _, _ in entries
            }:
                raise ValueError("active catalog differs from the wheel inventory")
            with debug_stage("html.framework.catalog", version=version):
                for relative, digest, size in entries:
                    _read_bound_source(
                        root, relative, ContentIdentity.parse_uri(digest), size
                    )

        for path, digest, size, expected_sig in self._member_files:
            if verify_all_member_bytes:
                _verify_bound_file(path, digest, size, expected_signature=expected_sig)
            else:
                require_safe_directory(path.parent)
                node = path.lstat()
                if (
                    stat_is_link_or_reparse(node)
                    or not stat.S_ISREG(node.st_mode)
                    or _file_signature(node) != expected_sig
                ):
                    raise ValueError("installed framework member changed")

        return self.observation


_FRAMEWORK_OBSERVATION_SCOPE: ContextVar[
    dict[str, BoundHtmlFrameworkObservation] | None
] = ContextVar("html_framework_observation_scope", default=None)


@contextmanager
def html_framework_observation_scope() -> Iterator[None]:
    """Share one bound installation capture within one operation and revalidate on exit.

    Nested scopes start empty and never inherit parent state. Every captured
    wheel observation is re-verified byte-for-byte before normal exit and
    cleared on every exit.
    """
    scope: dict[str, BoundHtmlFrameworkObservation] = {}
    token = _FRAMEWORK_OBSERVATION_SCOPE.set(scope)
    try:
        yield
        bound = scope.get("bound")
        if bound is not None:
            bound.require_current(verify_all_member_bytes=True)
    finally:
        scope.clear()
        _FRAMEWORK_OBSERVATION_SCOPE.reset(token)


def require_current_html_framework(
    *, verify_all_member_bytes: bool = False
) -> HtmlFrameworkObservation | None:
    """Re-verify the active scope's bound installation observation, if one exists."""
    scope = _FRAMEWORK_OBSERVATION_SCOPE.get()
    if scope is None:
        return None
    bound = scope.get("bound")
    if bound is None:
        return None
    return bound.require_current(verify_all_member_bytes=verify_all_member_bytes)


def observe_html_framework() -> HtmlFrameworkObservation | HtmlRenderRefusal:
    """Observe real installation authority without fetching or writing anything."""
    scope = _FRAMEWORK_OBSERVATION_SCOPE.get()
    try:
        if scope is not None:
            bound = scope.get("bound")
            if bound is not None:
                return bound.require_current(verify_all_member_bytes=False)
            captured = BoundHtmlFrameworkObservation.capture()
            scope["bound"] = captured
            return captured.observation
        return BoundHtmlFrameworkObservation.capture().observation
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        csv.Error,
        StandardLifecycleBindingError,
        SchemaCatalogError,
        UnsafeFilesystemPathError,
    ):
        if scope is not None:
            scope.pop("bound", None)
        return HtmlRenderRefusal(
            "render.surface_unavailable",
            "HTML rendering requires the imported non-editable framework wheel "
            "and its exact schema catalog; installation authority is unavailable "
            "or changed.",
        )
