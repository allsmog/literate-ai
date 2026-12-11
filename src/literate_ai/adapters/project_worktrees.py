"""Canonical project-scoped Git worktree placement and atomic reservation."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import (
    UnsafeFilesystemPathError,
    ensure_safe_directory,
    path_is_link_or_reparse,
    require_safe_directory,
)
from literate_ai.adapters.repository_orchestration import (
    OrchestrationInventoryError,
    _git,
)
from literate_ai.adapters.repository_refresh_worktrees import parse_refresh_worktrees
from literate_ai.contracts.identity import ContentIdentity, canonical_identity

_SLUG = re.compile(r"[^a-z0-9]+")
_MAX_PURPOSE_BYTES = 1024
_MAX_SEGMENT_LENGTH = 64
_MAX_PORTABLE_PATH_LENGTH = 260
_WINDOWS_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
_UNSAFE_SEGMENT_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class ProjectWorktreeError(ValueError):
    """Git custody cannot establish a safe project-scoped worktree location."""


def _git_text(
    root: Path,
    *arguments: str,
    run_git: Callable[..., bytes] | None = None,
) -> str:
    try:
        return (run_git or _git)(root, *arguments).decode("utf-8").strip()
    except (OrchestrationInventoryError, UnicodeDecodeError) as exc:
        raise ProjectWorktreeError("Git worktree custody observation failed") from exc


@dataclass(frozen=True, slots=True)
class ProjectWorktreeLocation:
    requested_checkout: Path
    canonical_checkout: Path
    common_directory: Path
    worktree_root: Path
    registration_identity: ContentIdentity

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": "literate-ai/project-worktree-location@1",
            "requested_checkout": str(self.requested_checkout),
            "canonical_checkout": str(self.canonical_checkout),
            "common_directory": str(self.common_directory),
            "worktree_root": str(self.worktree_root),
            "registration_identity": self.registration_identity.to_dict(),
        }


@dataclass(slots=True)
class ProjectWorktreeReservation:
    location: ProjectWorktreeLocation
    name: str
    path: Path
    reservation: Path
    _descriptor: int | None

    def release(self) -> None:
        descriptor, self._descriptor = self._descriptor, None
        if descriptor is None:
            return
        os.close(descriptor)
        try:
            self.reservation.unlink()
        except FileNotFoundError:
            pass

    def __enter__(self) -> ProjectWorktreeReservation:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def resolve_project_worktree_location(
    repository: Path, *, _git_command: Callable[..., bytes] | None = None
) -> ProjectWorktreeLocation:
    """Resolve the one in-repository placement root from exact Git custody."""

    supplied = Path(repository)
    try:
        if (
            _git_text(
                supplied, "rev-parse", "--is-bare-repository", run_git=_git_command
            )
            != "false"
        ):
            raise ProjectWorktreeError("bare repositories have no worktree placement")
        requested = Path(
            _git_text(supplied, "rev-parse", "--show-toplevel", run_git=_git_command)
        ).resolve(strict=True)
        common = Path(
            _git_text(
                requested,
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
                run_git=_git_command,
            )
        ).resolve(strict=True)
    except (OSError, UnsafeFilesystemPathError) as exc:
        raise ProjectWorktreeError("repository custody path is unavailable") from exc
    if common.name != ".git":
        raise ProjectWorktreeError(
            "Git common directory does not identify a canonical non-bare checkout"
        )
    canonical = common.parent.resolve(strict=True)
    try:
        require_safe_directory(requested)
        require_safe_directory(canonical)
        require_safe_directory(common)
    except UnsafeFilesystemPathError as exc:
        raise ProjectWorktreeError(
            "canonical Git custody cannot traverse a link"
        ) from exc
    if path_is_link_or_reparse(canonical) or path_is_link_or_reparse(common):
        raise ProjectWorktreeError("canonical Git custody cannot traverse a link")
    try:
        raw = (_git_command or _git)(requested, "worktree", "list", "--porcelain", "-z")
        registrations = parse_refresh_worktrees(raw)
    except OrchestrationInventoryError as exc:
        raise ProjectWorktreeError("registered worktree listing is invalid") from exc
    canonical_records = [
        item for item in registrations if not item.bare and item.path == canonical
    ]
    if len(canonical_records) != 1 or not any(
        not item.bare and item.path == requested for item in registrations
    ):
        raise ProjectWorktreeError(
            "canonical or requested checkout is absent from Git registration"
        )
    registration_identity = canonical_identity(
        {
            "schema": "literate-ai/project-worktree-registration@1",
            "common_directory": str(common),
            "worktrees": [
                {
                    "path": str(item.path),
                    "commit": item.commit,
                    "reference": item.reference,
                    "bare": item.bare,
                    "locked": item.locked,
                    "prunable": item.prunable,
                }
                for item in registrations
            ],
        }
    )
    worktree_root = canonical / ".worktrees"
    if os.path.lexists(worktree_root):
        try:
            require_safe_directory(worktree_root)
        except UnsafeFilesystemPathError as exc:
            raise ProjectWorktreeError(
                "project worktree root is link-like or unsafe"
            ) from exc
    return ProjectWorktreeLocation(
        requested,
        canonical,
        common,
        worktree_root,
        registration_identity,
    )


def _reservation_name(purpose: str, branch_or_revision: str) -> str:
    if (
        not isinstance(purpose, str)
        or not purpose.strip()
        or len(purpose.encode("utf-8")) > _MAX_PURPOSE_BYTES
        or not isinstance(branch_or_revision, str)
        or not branch_or_revision
        or len(branch_or_revision.encode("utf-8")) > _MAX_PURPOSE_BYTES
    ):
        raise ProjectWorktreeError("worktree purpose and branch must be bounded")
    slug = _SLUG.sub("-", purpose.casefold()).strip("-")[:40].rstrip("-")
    if not slug:
        slug = "work"
    digest = hashlib.sha256(
        (purpose + "\0" + branch_or_revision).encode("utf-8")
    ).hexdigest()[:12]
    return f"{slug}-{digest}"


def reserve_project_worktree(
    repository: Path, *, purpose: str, branch_or_revision: str
) -> ProjectWorktreeReservation:
    """Atomically reserve one canonical path without creating the Git worktree."""

    before = resolve_project_worktree_location(repository)
    try:
        ensure_safe_directory(before.worktree_root)
        reservations = ensure_safe_directory(before.worktree_root / ".reservations")
    except UnsafeFilesystemPathError as exc:
        raise ProjectWorktreeError("project worktree root is unsafe") from exc
    name = _reservation_name(purpose, branch_or_revision)
    path = before.worktree_root / name
    reservation = reservations / name
    aliases = {
        child.name.casefold()
        for child in before.worktree_root.iterdir()
        if child.name != ".reservations"
    }
    aliases.update(child.name.casefold() for child in reservations.iterdir())
    if name.casefold() in aliases or os.path.lexists(path):
        raise ProjectWorktreeError("project worktree path collides")
    try:
        descriptor = os.open(
            reservation,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
            0o600,
        )
    except FileExistsError as exc:
        raise ProjectWorktreeError("project worktree path is already reserved") from exc
    try:
        after = resolve_project_worktree_location(repository)
        if (
            after.common_directory != before.common_directory
            or after.canonical_checkout != before.canonical_checkout
            or after.registration_identity != before.registration_identity
            or os.path.lexists(path)
        ):
            raise ProjectWorktreeError(
                "Git custody or target path changed during worktree allocation"
            )
        return ProjectWorktreeReservation(before, name, path, reservation, descriptor)
    except Exception:
        os.close(descriptor)
        reservation.unlink(missing_ok=True)
        raise


def _validate_portable_segment(name: str) -> None:
    if (
        not name
        or name in {".", "..", ".reservations"}
        or len(name) > _MAX_SEGMENT_LENGTH
        or name.endswith((" ", "."))
        or _UNSAFE_SEGMENT_CHARS.search(name) is not None
    ):
        raise ProjectWorktreeError(f"worktree directory name is not portable: {name!r}")
    stem = name.split(".", 1)[0].casefold()
    if stem in _WINDOWS_RESERVED_NAMES:
        raise ProjectWorktreeError(
            f"worktree directory name uses a reserved device name: {name!r}"
        )


def validate_worktree_placement(
    repository: Path,
    target_path: Path,
    *,
    maximum_path_length: int | None = None,
) -> ProjectWorktreeLocation:
    """Enforce that a prospective worktree target sits safely under `.worktrees/`."""

    location = resolve_project_worktree_location(repository)
    raw_target = Path(target_path)
    candidate = (
        raw_target
        if raw_target.is_absolute()
        else Path(os.path.abspath(location.canonical_checkout / raw_target))
    )
    if path_is_link_or_reparse(candidate):
        raise ProjectWorktreeError("prospective worktree path is link-like")
    parent = candidate.parent
    if os.path.lexists(parent):
        try:
            require_safe_directory(parent)
        except UnsafeFilesystemPathError as exc:
            raise ProjectWorktreeError(
                "prospective worktree ancestor is link-like or unsafe"
            ) from exc
        resolved_parent = parent.resolve(strict=True)
    else:
        resolved_parent = Path(os.path.abspath(parent))
    if resolved_parent != location.worktree_root:
        raise ProjectWorktreeError(
            "worktrees must be placed directly beneath the canonical .worktrees/ root"
        )
    _validate_portable_segment(candidate.name)
    if (
        maximum_path_length is not None
        and len(str(location.worktree_root / candidate.name)) > maximum_path_length
    ):
        raise ProjectWorktreeError(
            f"prospective worktree path exceeds {maximum_path_length} characters"
        )
    if os.path.lexists(location.worktree_root):
        aliases = {
            child.name.casefold()
            for child in location.worktree_root.iterdir()
            if child.name != ".reservations"
        }
        reservations = location.worktree_root / ".reservations"
        if os.path.lexists(reservations):
            try:
                require_safe_directory(reservations)
            except UnsafeFilesystemPathError as exc:
                raise ProjectWorktreeError(
                    "project worktree reservations directory is unsafe"
                ) from exc
            aliases.update(child.name.casefold() for child in reservations.iterdir())
        if candidate.name.casefold() in aliases or os.path.lexists(candidate):
            raise ProjectWorktreeError("project worktree path collides")
    return location


def ensure_worktree_root_excluded(location: ProjectWorktreeLocation) -> None:
    """Exclude `/.worktrees/` via `.git/info/exclude` without touching `.gitignore`."""

    info_dir = location.common_directory / "info"
    try:
        ensure_safe_directory(info_dir)
    except UnsafeFilesystemPathError as exc:
        raise ProjectWorktreeError("Git info directory is unsafe") from exc
    exclude_path = info_dir / "exclude"
    if os.path.lexists(exclude_path) and path_is_link_or_reparse(exclude_path):
        raise ProjectWorktreeError("Git info/exclude file is link-like")
    existing = (
        exclude_path.read_text(encoding="utf-8") if exclude_path.is_file() else ""
    )
    entries = {line.strip() for line in existing.splitlines() if line.strip()}
    if "/.worktrees/" not in entries and ".worktrees/" not in entries:
        prefix = "" if not existing or existing.endswith("\n") else "\n"
        exclude_path.write_text(existing + prefix + "/.worktrees/\n", encoding="utf-8")


@dataclass(frozen=True, slots=True)
class CreatedProjectWorktree:
    location: ProjectWorktreeLocation
    name: str
    path: Path
    branch: str | None
    revision: str
    detached: bool

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": "literate-ai/project-worktree-created@1",
            "name": self.name,
            "path": str(self.path),
            "branch": self.branch,
            "revision": self.revision,
            "detached": self.detached,
            "location": self.location.to_dict(),
        }


def create_project_worktree(
    repository: Path,
    *,
    purpose: str,
    branch_or_revision: str,
    new_branch: str | None = None,
    detach: bool = False,
) -> CreatedProjectWorktree:
    """Create a linked Git worktree strictly under the canonical `.worktrees/` root."""

    if detach and new_branch:
        raise ProjectWorktreeError("cannot combine --detach with --branch")
    with reserve_project_worktree(
        repository, purpose=purpose, branch_or_revision=branch_or_revision
    ) as reservation:
        ensure_worktree_root_excluded(reservation.location)
        arguments: list[str] = ["worktree", "add"]
        if detach:
            arguments.extend(("--detach", str(reservation.path), branch_or_revision))
        elif new_branch:
            arguments.extend(
                ("-b", new_branch, str(reservation.path), branch_or_revision)
            )
        else:
            arguments.extend((str(reservation.path), branch_or_revision))
        try:
            _git(reservation.location.canonical_checkout, *arguments)
        except OrchestrationInventoryError as exc:
            raise ProjectWorktreeError(
                f"Git could not create project-scoped worktree: {exc}"
            ) from exc
        revision = _git_text(reservation.path, "rev-parse", "--verify", "HEAD^{commit}")
        updated_location = resolve_project_worktree_location(reservation.path)
        branch = (
            None
            if detach
            else new_branch
            if new_branch
            else _git_text(
                reservation.path, "symbolic-ref", "--quiet", "--short", "HEAD"
            )
            if _git_text(reservation.path, "rev-parse", "--abbrev-ref", "HEAD")
            != "HEAD"
            else None
        )
        return CreatedProjectWorktree(
            location=updated_location,
            name=reservation.name,
            path=reservation.path.resolve(strict=True),
            branch=branch,
            revision=revision,
            detached=branch is None,
        )


def enforce_no_peer_worktrees(
    repository: Path, *, maximum_peer_entries: int = 256
) -> dict[str, object]:
    """Fail closed when legacy or unregistered peer-directory worktrees exist."""

    from .project_worktree_discovery import discover_project_worktrees

    discovered = discover_project_worktrees(
        repository, maximum_peer_entries=maximum_peer_entries
    )
    disallowed = tuple(
        entry
        for entry in discovered.entries
        if entry.classification
        in {"legacy-peer-worktree", "unregistered-shared-repository"}
    )
    if disallowed:
        paths = ", ".join(str(item.path) for item in disallowed)
        raise ProjectWorktreeError(
            f"peer-directory worktrees violate canonical .worktrees/ placement: {paths}"
        )
    return {
        "schema": "literate-ai/project-worktree-placement-enforcement@1",
        "enforced": True,
        "location": discovered.location.to_dict(),
        "discovery_identity": discovered.identity.uri,
        "peer_violations": [],
    }


__all__ = [
    "CreatedProjectWorktree",
    "ProjectWorktreeError",
    "ProjectWorktreeLocation",
    "ProjectWorktreeReservation",
    "create_project_worktree",
    "enforce_no_peer_worktrees",
    "ensure_worktree_root_excluded",
    "reserve_project_worktree",
    "resolve_project_worktree_location",
    "validate_worktree_placement",
]
