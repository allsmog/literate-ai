"""Durable passive outer review before the first project effect."""

import json
import os
import stat
from contextlib import contextmanager
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp
from literate_ai._portable_lock import acquire_file_lock, release_file_lock
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .retained_layout_placement_plan import InitialLayoutPlacementPlan
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _fill_file,
    _names,
    _private_directory,
    _read_file,
)
from .retained_project_inputs import _directory_access, _root

_REVIEW_NAME = "placement-review.json"


def read_initial_layout_placement_plan(recovery_root, *, expected_identity):
    """Reopen bounded canonical review data; acquire no lease or live ownership."""
    ContentIdentity.parse_uri(expected_identity)
    store = _root(Path(recovery_root))
    _private_directory(store)
    with _directory_access(store) as access:
        parent = access.directory(())[0]
        raw, physical = _read_file(parent, _REVIEW_NAME, _RECORD_BYTES)
        document = json.loads(raw)
        if (
            not isinstance(document, dict)
            or canonical_json_bytes(document) != raw
            or canonical_identity(document).uri != expected_identity
            or document.get("schema") != "literate-ai/initial-layout-placement-plan@1"
            or document.get("recovery_root") != str(store)
            or document.get("mutation_authorized") is not False
            or document.get("qualified") is not False
            or document.get("acknowledgement_required") is not True
            or physical[7] != os.getuid()
            or stat.S_IMODE(physical[2]) != 0o600
        ):
            raise ValueError("Initial placement review bytes or custody differ")
        if _read_file(parent, _REVIEW_NAME, _RECORD_BYTES) != (raw, physical):
            raise ValueError("Initial placement review changed during reading")
        access.require_current()
    return InitialLayoutPlacementPlan(expected_identity, raw)


@contextmanager
def _publish_placement_review(plan):
    """Create once, sync before effects, retain even a partial failed record."""
    store = _root(Path(plan.to_dict()["recovery_root"]))
    with _directory_access(store) as access:
        parent = access.directory(())[0]
        if _private_directory(store) != decode_stat_stamp(
            plan.to_dict()["recovery_node"]
        ):
            raise ValueError("Initial placement recovery directory changed")
        if _names(parent, 1):
            raise ValueError("Initial placement recovery directory is no longer empty")
        descriptor = os.open(
            _REVIEW_NAME,
            os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=parent,
        )
        leased = False
        try:
            os.fchmod(descriptor, 0o600)
            acquire_file_lock(descriptor, store / _REVIEW_NAME, timeout_seconds=0)
            leased = True
            physical = _fill_file(
                descriptor, parent, _REVIEW_NAME, plan.canonical_bytes, 0o600
            )
            os.fsync(parent)

            def check():
                access.require_current()
                if (
                    _read_file(parent, _REVIEW_NAME, _RECORD_BYTES)
                    != (plan.canonical_bytes, physical)
                    or _file_stamp(os.fstat(descriptor)) != physical
                ):
                    raise ValueError("Initial placement review lease or bytes changed")

            check()
            yield check
        finally:
            try:
                if leased:
                    release_file_lock(descriptor)
            finally:
                os.close(descriptor)
