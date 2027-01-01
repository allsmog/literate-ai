"""Flavor-neutral atomic publication for guarded builder artifact directories."""

from __future__ import annotations

import errno
import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path

from literate_ai._filesystem import is_windows
from literate_ai.adapters.builders._errors import BuildError

_DIRECTORY_REPLACE_RETRY_SECONDS = 2.0
_DIRECTORY_EXISTS_ERRNOS = frozenset(
    code
    for code in (
        getattr(errno, "EEXIST", None),
        getattr(errno, "ENOTEMPTY", None),
        getattr(errno, "EACCES", None),
    )
    if code is not None
)


def publish_guarded_artifact(
    staging: Path,
    destination_root: Path,
    artifact_digest: str,
    *,
    matches: Callable[[Path], bool],
    invalid_code: str = "builder.artifact_invalid",
    invalid_message: str = "Built artifact differs from its exact manifest",
    collision_code: str = "builder.artifact_collision",
    collision_message: str = "Existing artifact differs",
    windows_retry_seconds: float = _DIRECTORY_REPLACE_RETRY_SECONDS,
) -> Path:
    """Verify ``staging`` and atomically publish it under ``destination_root``.

    Eliminates the TOCTOU check-then-replace race between concurrent builders:
    if a peer publishes the same content-addressed directory between existence
    checks and ``os.replace``, the loser verifies the winner's directory with
    ``matches(final)`` and cleanly removes ``staging`` on an exact match or
    raises ``BuildError(collision_code, collision_message)`` on any mismatch.
    """

    if not matches(staging):
        raise BuildError(invalid_code, invalid_message)
    final = destination_root / artifact_digest.removeprefix("sha256:")
    if final.exists():
        if not matches(final):
            raise BuildError(collision_code, collision_message)
        shutil.rmtree(staging)
        return final

    deadline = time.monotonic() + max(0.0, windows_retry_seconds)
    delay = 0.005
    while True:
        try:
            os.replace(staging, final)
            return final
        except OSError as exc:
            if final.exists():
                if matches(final):
                    shutil.rmtree(staging, ignore_errors=True)
                    return final
                raise BuildError(collision_code, collision_message) from exc
            if (
                is_windows()
                and (
                    isinstance(exc, PermissionError)
                    or exc.errno in _DIRECTORY_EXISTS_ERRNOS
                )
                and time.monotonic() < deadline
            ):
                time.sleep(delay)
                delay = min(delay * 2, 0.05)
                continue
            raise


__all__ = ["publish_guarded_artifact"]
