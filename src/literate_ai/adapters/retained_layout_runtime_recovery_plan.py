"""Current runtime crash observations, without leases or recovery authority.

The immutable initial publication remains the source of coordinates and physical
frames. A completed handoff additionally permits its exact diagnostic to have
been retired normally. Neither saved data nor a stale diagnostic establishes a
current lifecycle owner.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes

from .retained_layout_recovery import _RECORD_BYTES, _file_stamp, _names, _read_file
from .retained_layout_recovery_plan import _current_source, _original, _runtime
from .retained_layout_runtime_action import (
    inspect_initial_runtime_publication,
    read_initial_runtime_publication,
)
from .retained_layout_runtime_handoff import (
    _OBSERVATION_BYTES,
    _observation_path,
    read_initial_runtime_origin,
)
from .retained_project_inputs import _directory_access, _root


@dataclass(frozen=True, slots=True)
class InitialRuntimeRecoveryPlan:
    """Immutable observation data; cannot restore an owner or authorize effects."""

    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _record_frame(path, name, maximum):
    with _directory_access(path) as access:
        raw, physical = _read_file(access.directory(())[0], name, maximum)
        access.directory(())
    return {
        "physical": tuple(encode_stat_stamp(physical)),
        "identity": canonical_identity(json.loads(raw)).uri,
    }


def _published_directories(root, record):
    """Keep the actual pre-publication parent nodes after diagnostic cleanup.

    Removing a known diagnostic can change directory size, timestamps, and
    entry-count-based st_nlink (such as APFS). It cannot replace a directory
    or change its mode or owner. Complete namespace inspection separately
    checks all names and geometry.
    """
    rows = []
    with _directory_access(root) as access:
        for group in record["groups"]:
            for entry in group["directories"]:
                name = group["path"]
                if entry["path"] != ".":
                    name += "/" + entry["path"]
                descriptor = access.directory(tuple(name.split("/")))[0]
                actual = _file_stamp(os.fstat(descriptor))
                expected = decode_stat_stamp(entry["physical"])
                rows.append(
                    {
                        "path": name,
                        "physical": tuple(encode_stat_stamp(actual)),
                        "matches_recorded_node": actual[:3] + actual[7:]
                        == expected[:3] + expected[7:],
                    }
                )
        access.directory(())
    return rows


def plan_initial_runtime_recovery(
    project_root: Path,
    publication_path: Path,
    *,
    expected_publication_identity: str,
    expected_observation_identity: str | None = None,
):
    """Reobserve both locations, whole source and acknowledged handoff twice.

    A future mutator must acquire the actual primary (or staged primary), record
    and old diagnostic leases, revalidate this plan, and durably record fresh
    current-owner diagnostic transitions before effects. No lease is probed here.
    """
    root, publication_path = _root(Path(project_root)), _root(Path(publication_path))

    def observe():
        saved = read_initial_runtime_publication(
            publication_path,
            project_root=root,
            expected_identity=expected_publication_identity,
        )
        record = saved.to_dict()
        before = _original(record["source"])
        observation_path = _observation_path(saved)
        blocked = []
        observation_frame = None
        directories = []
        runtime = []
        if expected_observation_identity is None:
            if os.path.lexists(observation_path):
                blocked.append("unacknowledged-handoff-observation")
            current = inspect_initial_runtime_publication(
                saved.path, project_root=root, expected_identity=saved.identity
            )
            # These describe original publication locations. Its old finish
            # operations are not a recovery prescription: a staged old hint
            # must never be adopted as the fresh recovery process's diagnostic.
            steps = [
                {
                    key: value
                    for key, value in step.items()
                    if key != "proposed_operation"
                }
                for step in current["steps"]
            ]
            source = current["source"]
            foreign = current["foreign_staging"]
            if any(step["state"] not in {"staged", "published"} for step in steps):
                blocked.append("unresolved-runtime-publication")
        else:
            origin = read_initial_runtime_origin(
                saved.path,
                project_root=root,
                expected_publication_identity=saved.identity,
                expected_observation_identity=expected_observation_identity,
            )
            observation_frame = _record_frame(
                observation_path.parent, observation_path.name, _OBSERVATION_BYTES
            )
            if observation_frame["identity"] != expected_observation_identity:
                raise ValueError("Runtime handoff observation changed during planning")
            with _directory_access(saved.path / "files") as access:
                # All original payloads were published before a handoff. Even a
                # name from the old payload set is foreign if it reappears now.
                foreign = sorted(_names(access.directory(())[0], 4))
                access.directory(())
            runtime = _runtime(root, [item.to_dict() for item in origin.runtime])
            steps = []
            if runtime[0]["state"] != "matching" or runtime[1]["state"] not in {
                "matching",
                "absent",
            }:
                blocked.append("unresolved-runtime-publication")
            directories = _published_directories(root, record)
            if any(not row["matches_recorded_node"] for row in directories):
                blocked.append("runtime-directory-node-changed")
            source = _current_source(root, before, record, [], runtime)
            # The reader also closes its exact runtime and observation checks.
            if (
                read_initial_runtime_origin(
                    saved.path,
                    project_root=root,
                    expected_publication_identity=saved.identity,
                    expected_observation_identity=expected_observation_identity,
                )
                != origin
            ):
                raise ValueError("Runtime origin changed during recovery planning")
        if source["original_unchanged"] is not True:
            blocked.append("original-source-changed")
        if foreign:
            blocked.append("foreign-runtime-staging")
        frame = _record_frame(saved.path, "runtime.json", _RECORD_BYTES)
        if frame["identity"] != saved.identity:
            raise ValueError("Runtime publication changed during recovery planning")
        if (
            read_initial_runtime_publication(
                saved.path, project_root=root, expected_identity=saved.identity
            )
            != saved
        ):
            raise ValueError("Runtime publication changed during recovery planning")
        return {
            "schema": "literate-ai/initial-runtime-recovery-plan@1",
            "project_root": str(root),
            "publication_path": str(saved.path),
            "publication_identity": saved.identity,
            "publication_record": frame,
            "handoff_observation_identity": expected_observation_identity,
            "handoff_observation": observation_frame,
            "original_observation_identity": before.namespace.identity,
            "publication_steps": steps,
            "runtime": runtime,
            "runtime_directories": directories,
            "source": source,
            "foreign_staging": foreign,
            "blocked_reasons": sorted(blocked),
            "live_custody_checked": False,
            "mutation_authorized": False,
        }

    result = observe()
    if observe() != result:
        raise ValueError("Runtime recovery state changed during observation")
    return InitialRuntimeRecoveryPlan(
        canonical_identity(result).uri, canonical_json_bytes(result)
    )
