"""Compose current host mutex births with supported initial/runtime observations."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from literate_ai.contracts import canonical_identity

from .retained_layout_runtime_origin import InitialRuntimeOrigin
from .runtime_mutex_origins import (
    RuntimeMutexOriginError,
    _read,
    read_host_mutex_origins,
)

_KEY = object()


@dataclass(frozen=True, init=False)
class RetainedRuntimeOrigin:
    root: Path
    initial: InitialRuntimeOrigin | None
    host: object
    diagnostic: object

    def __init__(self, key, root, initial, host, diagnostic):
        if key is not _KEY:
            raise TypeError("Runtime provenance requires actual owner observations")
        for name, value in (
            ("root", root),
            ("initial", initial),
            ("host", host),
            ("diagnostic", diagnostic),
        ):
            object.__setattr__(self, name, value)

    def __reduce__(self):
        raise TypeError("Runtime provenance requires fresh host observation")

    @property
    def identity(self):
        return canonical_identity(
            {
                "schema": "literate-ai/retained-runtime-observation@1",
                "project_root": str(self.root),
                "initial": self.initial.identity if self.initial is not None else None,
                "host": self.host.identity if self.host is not None else None,
                "diagnostic": self.diagnostic.to_dict()
                if self.diagnostic is not None
                else None,
            }
        ).uri

    def current_paths(self, project_root):
        from .lifecycle_lock import project_lifecycle_lock_path

        root = Path(project_root).absolute()
        if root != self.root:
            raise RuntimeMutexOriginError("Runtime provenance names another project")
        paths = set(
            self.initial.current_paths(root) if self.initial is not None else ()
        )
        if self.host is not None:
            paths.update(self.host.current_paths(root))
        primary = project_lifecycle_lock_path(root)
        owner = Path(str(primary) + ".owner.json")
        if (
            os.path.lexists(primary)
            and primary.relative_to(root).as_posix() not in paths
        ):
            raise RuntimeMutexOriginError(
                "Root source capture requires current runtime provenance"
            )
        if self.diagnostic is not None and os.path.lexists(owner):
            raw, physical, _ = _read(owner, 65536)
            if (
                physical != self.diagnostic.physical
                or hashlib.sha256(raw).hexdigest() != self.diagnostic.sha256
            ):
                raise RuntimeMutexOriginError(
                    "Runtime diagnostic is foreign or changed"
                )
            paths.add(owner.relative_to(root).as_posix())
        elif os.path.lexists(owner) and owner.relative_to(root).as_posix() not in paths:
            raise RuntimeMutexOriginError(
                "Runtime diagnostic needs live provenance or recovery"
            )
        return frozenset(paths)


def compose_runtime_origin(project_root, origin=None):
    from .lifecycle_lock import current_lifecycle_custody, project_lifecycle_lock_path

    root = Path(project_root).absolute()
    if type(origin) is RetainedRuntimeOrigin:
        origin.current_paths(root)
        return origin
    if origin is not None and type(origin) is not InitialRuntimeOrigin:
        raise TypeError("Typed runtime provenance required")
    host = read_host_mutex_origins(root)
    if host is None:
        return origin
    if origin is not None and host.current_paths(root).issubset(
        origin.current_paths(root)
    ):
        return origin
    diagnostic = None
    if origin is None:
        custody = current_lifecycle_custody(root)
        if custody is not None:
            observations = custody.recovery_observations(root)
            primary = project_lifecycle_lock_path(root).relative_to(root).as_posix()
            if primary not in host.current_paths(root):
                raise RuntimeMutexOriginError(
                    "Live primary has no host creation provenance"
                )
            diagnostic = observations[1]
    result = RetainedRuntimeOrigin(_KEY, root, origin, host, diagnostic)
    result.current_paths(root)
    return result
