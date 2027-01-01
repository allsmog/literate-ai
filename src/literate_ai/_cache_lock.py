"""Cross-process locks for immutable local-cache publication."""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from literate_ai._portable_lock import FileLockError, exclusive_file_lock

_LOCK_TIMEOUT_SECONDS = 30.0

CacheLockError = FileLockError


def _lock_cleanup_allowed(
    path: Path, require_path: Callable[[Path], None] | None
) -> bool:
    """Recheck mutable path custody while retaining any existing operation error."""
    if require_path is None:
        return True
    active_error = sys.exception()
    try:
        require_path(path)
    except Exception as refusal:
        if active_error is None:
            raise
        active_error.add_note(str(refusal))
        return False
    return True


def cache_lock_path(
    project_root: Path,
    cache_root: Path,
    *parts: str,
) -> Path:
    """Return a stable lock path outside every removable cache root."""

    project = Path(project_root).resolve(strict=True)
    cache = Path(cache_root).resolve(strict=False)
    if not parts or any(
        not part or part in {".", ".."} or "/" in part or "\\" in part for part in parts
    ):
        raise CacheLockError("cache lock path components are invalid")
    identity = hashlib.sha256(str(cache).encode("utf-8")).hexdigest()
    from literate_ai.projects import ProjectConfigurationStore

    framework = ProjectConfigurationStore.context(project).framework_root
    return framework / ".litai-cache-locks" / identity / Path(*parts)


@contextmanager
def exclusive_cache_lock(
    path: Path,
    *,
    timeout_seconds: float = _LOCK_TIMEOUT_SECONDS,
    on_locked: Callable[[int], None] | None = None,
    _on_locked_creation: Callable[[int, bool], None] | None = None,
    _require_new: bool = False,
    _preserve_existing_empty: bool = False,
) -> Iterator[None]:
    """Hold one same-host advisory lock until the publication decision is complete."""

    with exclusive_file_lock(
        path,
        timeout_seconds=timeout_seconds,
        on_locked=on_locked,
        _on_locked_creation=_on_locked_creation,
        _require_new=_require_new,
        _preserve_existing_empty=_preserve_existing_empty,
        error_type=CacheLockError,
    ):
        yield


__all__ = ["CacheLockError", "cache_lock_path", "exclusive_cache_lock"]
