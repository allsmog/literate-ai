"""Pre-recorded runtime recovery effects under real process-local leases.

Keep the canonical primary permanently. Archive only an exactly recorded old
canonical diagnostic, then publish a separately staged current-process hint.
Historical records remain inspectable after interruption but restore no owner.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import socket
import stat
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai._portable_lock import acquire_file_lock, release_file_lock
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .exclusive_directory import publish_directory_between_owned_parents_exclusive
from .exclusive_file import publish_file_between_owned_parents_exclusive
from .lifecycle_lock import _OWNER_PROTOCOL
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _fill_file,
    _names,
    _private_directory,
    _read_file,
)
from .retained_layout_recovery_custody import _pin
from .retained_layout_recovery_plan import _current_source, _original, _physical
from .retained_layout_runtime_action import read_initial_runtime_publication
from .retained_layout_runtime_handoff import _OBSERVATION_BYTES, _observation_path
from .retained_layout_runtime_recovery_plan import (
    InitialRuntimeRecoveryPlan,
    _published_directories,
    _record_frame,
    plan_initial_runtime_recovery,
)
from .retained_project_inputs import _directory_access, _root

_KEY = object()
_SCHEMA = "literate-ai/initial-runtime-recovery@1"
_SUCCESSOR_SCHEMA = "literate-ai/initial-runtime-recovery@2"
_MAXIMUM = 256 * 1024


@dataclass(frozen=True, slots=True)
class StoredRuntimeRecovery:
    path: Path
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _stage_path(saved, entry):
    return (
        saved.path
        / "files"
        / (
            entry["payload"]
            if entry["group"] is None
            else entry["group"] + "/" + entry["relative"]
        )
    )


def _starting_frames(root, saved, plan):
    record = saved.to_dict()
    if plan.get("schema") == "literate-ai/initial-runtime-recovery-plan@2":
        frames = plan["runtime_frames"]
        if not isinstance(frames, list) or len(frames) != 2:
            raise ValueError("Successor runtime frames differ")
        for index, (frame, entry) in enumerate(
            zip(frames, record["metadata"], strict=True)
        ):
            state = frame["state"]
            if (
                set(frame) != {"state", "path", "physical", "sha256"}
                or state not in {"staged", "published", "absent"}
                or (index == 0 and state == "absent")
            ):
                raise ValueError("Successor runtime frame is invalid")
            if frame["path"] != str(
                _stage_path(saved, entry) if state == "staged" else root / entry["path"]
            ):
                raise ValueError("Successor runtime coordinates differ")
            if state == "absent":
                if frame["physical"] is not None:
                    raise ValueError("Absent successor runtime node is invalid")
            else:
                _physical(frame["physical"])
            if not isinstance(frame["sha256"], str) or not re.fullmatch(
                "[0-9a-f]{64}", frame["sha256"]
            ):
                raise ValueError("Successor runtime digest is invalid")
        return frames
    result = []
    for index, entry in enumerate(record["metadata"]):
        if plan["handoff_observation_identity"] is not None:
            side = plan["runtime"][index]
            state = "published" if side["state"] == "matching" else "absent"
            physical = side.get("physical") if state != "absent" else None
        else:
            step = next(
                row
                for row in plan["publication_steps"]
                if row["path"]
                == (
                    entry["path"]
                    if entry["group"] is None
                    else record["groups"][0]["path"]
                )
            )
            state = step["state"]
            side = step["stage"] if state == "staged" else step["target"]
            physical = (
                side["physical"]
                if entry["group"] is None
                else side["files"][entry["path"]]
            )
        if state not in {"staged", "published", "absent"} or (
            index == 0 and state == "absent"
        ):
            raise ValueError("Runtime recovery starting state is unresolved")
        if physical is not None:
            if _physical(physical) != decode_stat_stamp(entry["physical"]):
                raise ValueError(
                    "Runtime recovery starting node differs from publication"
                )
        result.append(
            {
                "state": state,
                "path": str(
                    _stage_path(saved, entry)
                    if state == "staged"
                    else root / entry["path"]
                ),
                "physical": physical,
                "sha256": entry["sha256"],
            }
        )
    return result


def _fresh(root, saved, plan):
    document = plan.to_dict()
    if document["schema"] == "literate-ai/initial-runtime-recovery-plan@2":
        from .retained_layout_runtime_recovery_history import (
            plan_runtime_recovery_successor,
        )

        prior = document["history"][-1]
        current = plan_runtime_recovery_successor(
            root,
            saved.path,
            prior["path"],
            expected_publication_identity=saved.identity,
            expected_recovery_identity=prior["identity"],
            expected_observation_identity=document.get(
                "acknowledged_recovered_observation_identity"
            ),
        )
    else:
        current = plan_initial_runtime_recovery(
            root,
            saved.path,
            expected_publication_identity=saved.identity,
            expected_observation_identity=document["handoff_observation_identity"],
        )
    if current != plan:
        raise ValueError("Acknowledged runtime recovery plan is stale")


def _pin_moving_file(stack, frame, *, primary=False):
    """Keep the FD lease after validating and closing its original ancestry.

    Subsequent inspection binds the same FD to its recorded current location.
    Each native move independently pins both parents for that effect.
    """
    path = Path(frame["path"])
    with _directory_access(path.parent) as access:
        parent = access.directory(())[0]
        descriptor = os.open(
            path.name,
            (os.O_RDWR if primary else os.O_RDONLY)
            | os.O_NOFOLLOW
            | os.O_NONBLOCK
            | os.O_CLOEXEC,
            dir_fd=parent,
        )
        stack.callback(os.close, descriptor)
        raw, physical = _read_file(parent, path.name, 16385)
        if (
            physical != decode_stat_stamp(frame["physical"])
            or physical != _file_stamp(os.fstat(descriptor))
            or hashlib.sha256(raw).hexdigest() != frame["sha256"]
            or (primary and raw != b"\0")
        ):
            raise ValueError("Runtime recovery moving lease node differs")
        acquire_file_lock(descriptor, path, timeout_seconds=0)
        stack.callback(release_file_lock, descriptor)
        if _read_file(parent, path.name, 16385) != (raw, physical):
            raise ValueError("Runtime recovery moving lease changed during acquisition")
    return None, descriptor, path.name, physical, raw


def _read_runtime_record(
    path,
    *,
    root,
    publication,
    publication_frame,
    expected_identity,
):
    """Read one record using the caller's bracketed immutable publication."""
    path, saved = _root(Path(path)), publication
    prefix = "runtime-recover-" + ContentIdentity.parse_uri(saved.identity).digest + "-"
    if path.parent != saved.path.parent or not re.fullmatch(
        re.escape(prefix) + "[0-9a-f]{24}", path.name
    ):
        raise ValueError("Runtime recovery path is not canonical")
    store_node, bucket_node = _private_directory(path.parent), _private_directory(path)
    with _directory_access(path) as access:
        parent = access.directory(())[0]
        raw, physical = _read_file(parent, "recovery.json", _MAXIMUM)
        document = json.loads(raw)
        if (
            not isinstance(document, dict)
            or set(document)
            != {
                "schema",
                "project_root",
                "publication_path",
                "publication_identity",
                "store_node",
                "recovery_node",
                "record_node",
                "reviewed_plan_identity",
                "reviewed_plan",
                "runtime_before",
                "fresh_physical",
                "diagnostic_content",
                "mutation_authorized",
            }
            or document["schema"] not in {_SCHEMA, _SUCCESSOR_SCHEMA}
            or document["project_root"] != str(root)
            or document["publication_path"] != str(saved.path)
            or document["publication_identity"] != saved.identity
            or decode_stat_stamp(document["store_node"]) != store_node
            or decode_stat_stamp(document["recovery_node"]) != bucket_node
            or decode_stat_stamp(document["record_node"]) != physical[:3]
            or physical[7] != os.getuid()
            or stat.S_IMODE(physical[2]) != 0o600
            or canonical_json_bytes(document) != raw
            or canonical_identity(document).uri != expected_identity
            or document["mutation_authorized"] is not False
        ):
            raise ValueError(
                "Runtime recovery record identity or physical binding differs"
            )
        plan = document["reviewed_plan"]
        if (
            not isinstance(plan, dict)
            or canonical_identity(plan).uri != document["reviewed_plan_identity"]
            or plan.get("schema")
            != (
                "literate-ai/initial-runtime-recovery-plan@1"
                if document["schema"] == _SCHEMA
                else "literate-ai/initial-runtime-recovery-plan@2"
            )
            or plan.get("project_root") != str(root)
            or plan.get("publication_path") != str(saved.path)
            or plan.get("publication_identity") != saved.identity
            or plan.get("original_observation_identity")
            != saved.to_dict()["source"]["observation_identity"]
            or plan.get("blocked_reasons") != []
            or plan.get("source", {}).get("original_unchanged") is not True
            or plan.get("mutation_authorized") is not False
            or plan.get("live_custody_checked") is not False
            or canonical_json_bytes(document["runtime_before"])
            != canonical_json_bytes(_starting_frames(root, saved, plan))
        ):
            raise ValueError("Runtime recovery reviewed plan binding differs")
        if canonical_json_bytes(publication_frame) != canonical_json_bytes(
            plan["publication_record"]
        ):
            raise ValueError("Runtime publication physical record changed")
        if plan["handoff_observation_identity"] is not None:
            observed_path = _observation_path(saved)
            if canonical_json_bytes(
                _record_frame(
                    observed_path.parent, observed_path.name, _OBSERVATION_BYTES
                )
            ) != canonical_json_bytes(plan["handoff_observation"]):
                raise ValueError("Runtime handoff physical record changed")
        fresh = _physical(document["fresh_physical"])
        content = document["diagnostic_content"].encode()
        holder = json.loads(content[:-1])
        if (
            not content.endswith(b" ")
            or not 1 < len(content) <= 16385
            or not isinstance(holder, dict)
            or set(holder) != {"operation", "pid", "hostname", "started_at", "protocol"}
            or holder["operation"] != "initial-layout-recovery"
            or holder["protocol"] != _OWNER_PROTOCOL
            or type(holder["pid"]) is not int
            or holder["pid"] <= 0
            or not isinstance(holder["hostname"], str)
            or not 0 < len(holder["hostname"]) <= 512
            or type(holder["started_at"]) not in {int, float}
            or not math.isfinite(holder["started_at"])
            or holder["started_at"] <= 0
            or fresh[0] != root.lstat().st_dev
            or fresh[3] != len(content)
            or stat.S_IMODE(fresh[2]) != 0o600
            or fresh[7] != os.getuid()
        ):
            raise ValueError("Runtime recovery fresh diagnostic binding differs")
        if _read_file(parent, "recovery.json", _MAXIMUM) != (raw, physical):
            raise ValueError("Runtime recovery record changed during read")
        access.directory(())
    return StoredRuntimeRecovery(path, expected_identity, raw)


def read_initial_runtime_recovery(
    path,
    *,
    project_root,
    publication_path,
    expected_publication_identity,
    expected_identity,
):
    """Read bounded data; inspect successor provenance separately."""
    if os.name == "nt":
        raise ValueError("Initial runtime recovery requires POSIX")
    root = _root(Path(project_root))
    publication = read_initial_runtime_publication(
        publication_path,
        project_root=root,
        expected_identity=expected_publication_identity,
    )
    frame = _record_frame(publication.path, "runtime.json", _RECORD_BYTES)
    result = _read_runtime_record(
        path,
        root=root,
        publication=publication,
        publication_frame=frame,
        expected_identity=expected_identity,
    )
    if _record_frame(publication.path, "runtime.json", _RECORD_BYTES) != frame:
        raise ValueError("Runtime publication changed during recovery record read")
    return result


def _location(path, expected, sha256, *, moved=False):
    result = {"path": str(path)}
    try:
        with _directory_access(path.parent) as access:
            parent = access.directory(())[0]
            result["parent"] = tuple(encode_stat_stamp(_file_stamp(os.fstat(parent))))
            try:
                raw, physical = _read_file(parent, path.name, 16385)
            except FileNotFoundError:
                return {**result, "state": "absent"}
            wanted = decode_stat_stamp(expected) if expected is not None else ()
            result.update(
                physical=tuple(encode_stat_stamp(physical)),
                sha256=hashlib.sha256(raw).hexdigest(),
                state="matching"
                if physical == wanted and hashlib.sha256(raw).hexdigest() == sha256
                else "different",
            )
            access.directory(())
            return result
    except FileNotFoundError:
        return {**result, "state": "absent"}
    except (OSError, ValueError) as error:
        return {**result, "state": "unavailable", "reason": str(error)}


def inspect_initial_runtime_recovery(
    path,
    *,
    project_root,
    publication_path,
    expected_publication_identity,
    expected_identity,
):
    """Observe native effect positions twice without recreating live ownership."""
    root = _root(Path(project_root))
    initial = read_initial_runtime_recovery(
        path,
        project_root=root,
        publication_path=publication_path,
        expected_publication_identity=expected_publication_identity,
        expected_identity=expected_identity,
    )
    if initial.to_dict()["schema"] == _SUCCESSOR_SCHEMA:
        from .retained_layout_runtime_recovery_history import (
            inspect_runtime_recovery_history,
        )

        return inspect_runtime_recovery_history(
            root,
            publication_path,
            path,
            expected_publication_identity=expected_publication_identity,
            expected_recovery_identity=expected_identity,
        )

    def observe():
        recovery = read_initial_runtime_recovery(
            path,
            project_root=root,
            publication_path=publication_path,
            expected_publication_identity=expected_publication_identity,
            expected_identity=expected_identity,
        )
        document = recovery.to_dict()
        saved = read_initial_runtime_publication(
            publication_path,
            project_root=root,
            expected_identity=expected_publication_identity,
        )
        record, starting = saved.to_dict(), document["runtime_before"]
        entries = record["metadata"]
        primary_stage = _location(
            _stage_path(saved, entries[0]), entries[0]["physical"], entries[0]["sha256"]
        )
        primary_target = _location(
            root / entries[0]["path"],
            starting[0]["physical"],
            entries[0]["sha256"],
            moved=starting[0]["state"] == "staged" and entries[0]["group"] is None,
        )
        primary_state = (
            "staged"
            if primary_stage["state"] == "matching"
            and primary_target["state"] == "absent"
            else "published"
            if primary_stage["state"] == "absent"
            and primary_target["state"] == "matching"
            else "conflict"
        )
        old = starting[1]
        old_stage = _location(
            _stage_path(saved, entries[1]), entries[1]["physical"], entries[1]["sha256"]
        )
        old_target = _location(
            root / entries[1]["path"], old["physical"], entries[1]["sha256"]
        )
        archive = _location(
            recovery.path / "archive", old["physical"], entries[1]["sha256"], moved=True
        )
        fresh_hash = hashlib.sha256(document["diagnostic_content"].encode()).hexdigest()
        fresh_stage = _location(
            recovery.path / "fresh", document["fresh_physical"], fresh_hash
        )
        fresh_target = _location(
            root / entries[1]["path"],
            document["fresh_physical"],
            fresh_hash,
            moved=True,
        )
        canonical_absent = old_target["state"] == fresh_target["state"] == "absent"
        if old["state"] == "absent":
            old_state = (
                "absent"
                if archive["state"] == old_stage["state"] == "absent"
                and (canonical_absent or fresh_target["state"] == "matching")
                else "conflict"
            )
        elif (
            old_stage["state"] == "matching"
            and archive["state"] == "absent"
            and (canonical_absent or fresh_target["state"] == "matching")
        ):
            old_state = "staged"
        elif (
            old_stage["state"] == archive["state"] == "absent"
            and old_target["state"] == "matching"
        ):
            old_state = "published"
        elif (
            old_stage["state"] == "absent"
            and archive["state"] == "matching"
            and (canonical_absent or fresh_target["state"] == "matching")
        ):
            old_state = "archived"
        else:
            old_state = "conflict"
        fresh_state = (
            "staged"
            if fresh_stage["state"] == "matching"
            and fresh_target["state"] in {"absent", "different"}
            and (canonical_absent or old_target["state"] == "matching")
            else "published"
            if fresh_stage["state"] == "absent" and fresh_target["state"] == "matching"
            else "conflict"
        )
        known = []
        if primary_target["state"] == "matching":
            known.append({**primary_target, "path": entries[0]["path"]})
        for candidate in (old_target, fresh_target):
            if candidate["state"] == "matching":
                known.append({**candidate, "path": entries[1]["path"]})
        source = _current_source(root, _original(record["source"]), record, [], known)
        blocked = []
        if "conflict" in (primary_state, old_state, fresh_state):
            blocked.append("unresolved-runtime-node")
        if primary_state == "staged" and (
            old_state != "staged" or fresh_state != "staged"
        ):
            blocked.append("runtime-effect-order-differs")
        if fresh_state == "published" and (
            primary_state != "published" or old_state == "published"
        ):
            blocked.append("runtime-effect-order-differs")
        with _directory_access(recovery.path) as access:
            foreign = sorted(
                _names(access.directory(())[0], 8)
                - {"recovery.json", "fresh", "archive"}
            )
        with _directory_access(saved.path / "files") as access:
            expected = {row["payload"] for row in entries if row["group"] is None} | {
                row["payload"] for row in record["groups"]
            }
            foreign_original = sorted(_names(access.directory(())[0], 4) - expected)
        directories = []
        if primary_state == "staged" and record["groups"]:
            from .retained_layout_directory_groups import observe_directory_group

            group = record["groups"][0]
            observe_directory_group(
                saved.path / "files" / group["payload"], group, entries
            )
        elif primary_state == "published":
            directories = _published_directories(root, record)
            if any(not row["matches_recorded_node"] for row in directories):
                blocked.append("runtime-directory-node-changed")
            # Published directory groups must not reappear in their old slot.
            for group in record["groups"]:
                if os.path.lexists(saved.path / "files" / group["payload"]):
                    blocked.append("foreign-runtime-staging")
        if foreign or foreign_original:
            blocked.append("foreign-runtime-staging")
        if source["original_unchanged"] is not True:
            blocked.append("original-source-changed")
        return {
            "schema": "literate-ai/initial-runtime-recovery-observation@1",
            "recovery_identity": recovery.identity,
            "primary": {
                "state": primary_state,
                "stage": primary_stage,
                "target": primary_target,
            },
            "old_diagnostic": {
                "state": old_state,
                "stage": old_stage,
                "target": old_target,
                "archive": archive,
            },
            "fresh_diagnostic": {
                "state": fresh_state,
                "stage": fresh_stage,
                "target": fresh_target,
            },
            "directories": directories,
            "source": source,
            "foreign_staging": foreign,
            "foreign_original_staging": foreign_original,
            "blocked_reasons": sorted(set(blocked)),
            "live_custody_checked": False,
            "mutation_authorized": False,
        }

    result = observe()
    if observe() != result:
        raise ValueError("Runtime recovery state changed during inspection")
    return result


@dataclass(slots=True)
class _State:
    active: bool = True
    started: bool = False
    completed: bool = False
    handoff_started: bool = False
    pending_custody: object = None
    custody: object = None
    diagnostic: object = None
    origin: object = None
    observation: object = None


class InitialRuntimeRecovery:
    __slots__ = (
        "root",
        "publication",
        "saved",
        "pins",
        "fresh",
        "record_pin",
        "pid",
        "_state",
    )

    def __setattr__(self, name, value):
        raise AttributeError("Runtime recovery bindings are immutable")

    def __init__(self, key, root, publication, saved, pins, fresh, record_pin):
        if key is not _KEY:
            raise TypeError("Runtime recovery must be acquired live")
        for name, value in dict(
            root=root,
            publication=publication,
            saved=saved,
            pins=tuple(pins),
            fresh=fresh,
            record_pin=record_pin,
            pid=os.getpid(),
            _state=_State(),
        ).items():
            object.__setattr__(self, name, value)

    def __reduce__(self):
        raise TypeError("Live runtime recovery cannot be serialized")

    @property
    def origin(self):
        if self._state.origin is None:
            raise ValueError("Recovered runtime handoff has not completed")
        return self._state.origin

    @property
    def observation(self):
        if self._state.observation is None:
            raise ValueError("Recovered runtime handoff has not completed")
        return self._state.observation

    def handoff(self):
        from .retained_layout_runtime_recovery_handoff import (
            complete_runtime_recovery_handoff,
        )

        return complete_runtime_recovery_handoff(self)

    def _require_original_source(self, custody, root, original_identity):
        if (
            custody is None
            or root != self.root
            or original_identity
            != self.publication.to_dict()["source"]["observation_identity"]
            or custody not in (self._state.pending_custody, self._state.custody)
            or not self._state.completed
        ):
            raise ValueError("Recovered initial-source provenance differs")
        observed = self.inspect()
        if (
            observed["blocked_reasons"]
            or observed["primary"]["state"] != "published"
            or observed["fresh_diagnostic"]["state"] != "published"
        ):
            raise ValueError("Recovered initial-source scope is unresolved")

    def inspect(self):
        if not self._state.active or self.pid != os.getpid():
            raise ValueError("Runtime recovery is no longer live")
        observed = inspect_initial_runtime_recovery(
            self.saved.path,
            project_root=self.root,
            publication_path=self.publication.path,
            expected_publication_identity=self.publication.identity,
            expected_identity=self.saved.identity,
        )
        for access, descriptor, name, physical, content in (
            self.pins[1],
            self.record_pin,
            *self.pins[3:],
        ):
            parent = access.directory(())[0]
            if _file_stamp(os.fstat(descriptor)) != physical or _read_file(
                parent, name, _MAXIMUM
            ) != (content, physical):
                raise ValueError("Runtime recovery immutable record lease changed")
        for descriptor, parts, content in (
            (self.pins[0][1], observed["primary"], b"\0"),
            (
                self.fresh,
                observed["fresh_diagnostic"],
                self.saved.to_dict()["diagnostic_content"].encode(),
            ),
        ):
            location = parts["stage"] if parts["state"] == "staged" else parts["target"]
            if (
                location.get("physical")
                != tuple(encode_stat_stamp(_file_stamp(os.fstat(descriptor))))
                or os.pread(descriptor, len(content) + 1, 0) != content
            ):
                raise ValueError(
                    "Runtime recovery leased file differs from current location"
                )
        if self.pins[2] is not None:
            old = observed["old_diagnostic"]
            side = {
                "staged": "stage",
                "published": "target",
                "archived": "archive",
            }.get(old["state"])
            descriptor = self.pins[2][1]
            raw = self.pins[2][4]
            if (
                side is None
                or old[side].get("physical")
                != tuple(encode_stat_stamp(_file_stamp(os.fstat(descriptor))))
                or os.pread(descriptor, len(raw) + 1, 0) != raw
            ):
                raise ValueError("Runtime recovery old diagnostic lease changed")
        return observed

    def recover_all(self):
        observed = self.inspect()
        if self._state.started:
            raise ValueError(
                "Runtime recovery already started; fresh recovery required"
            )
        self._state.started = True
        if observed["blocked_reasons"]:
            raise ValueError("Runtime recovery observation is unresolved")
        record = self.publication.to_dict()
        for kind in ("primary", "archive", "fresh"):
            observed = self.inspect()
            if observed["blocked_reasons"]:
                raise ValueError("Runtime recovery observation is unresolved")
            descriptors = [self.pins[0][1], self.fresh]
            if self.pins[2] is not None:
                descriptors.append(self.pins[2][1])
            before = {fd: _file_stamp(os.fstat(fd)) for fd in descriptors}
            historical_before = {
                row["key"]: tuple(row["location"]["physical"])
                for row in observed.get("artifacts", [])
                if row["location"] is not None
            }
            if kind == "primary":
                if observed["primary"]["state"] == "published":
                    continue
                if record["groups"]:
                    group = record["groups"][0]
                    source = self.publication.path / "files" / group["payload"]
                    target = self.root / group["path"]
                    publish_directory_between_owned_parents_exclusive(
                        source,
                        target,
                        expected_source=decode_stat_stamp(
                            group["directories"][0]["physical"][:3]
                        ),
                        expected_source_parent=decode_stat_stamp(record["files_node"]),
                        expected_destination_parent=decode_stat_stamp(
                            group["parent_node"]
                        ),
                    )
                    for parent_path in (source.parent, target.parent):
                        with _directory_access(parent_path) as access:
                            os.fsync(access.directory(())[0])
                else:
                    self._move(
                        observed["primary"]["stage"],
                        self.root / record["metadata"][0]["path"],
                        record["metadata"][0]["sha256"],
                        observed["primary"]["target"]["parent"][:3],
                    )
            elif kind == "archive":
                if observed["old_diagnostic"]["state"] != "published":
                    continue
                self._move(
                    observed["old_diagnostic"]["target"],
                    self.saved.path / "archive",
                    self.saved.to_dict()["runtime_before"][1]["sha256"],
                    self.saved.to_dict()["recovery_node"],
                )
            else:
                if observed["fresh_diagnostic"]["state"] == "published":
                    continue
                self._move(
                    observed["fresh_diagnostic"]["stage"],
                    self.root / record["metadata"][1]["path"],
                    hashlib.sha256(
                        self.saved.to_dict()["diagnostic_content"].encode()
                    ).hexdigest(),
                    observed["fresh_diagnostic"]["target"]["parent"][:3],
                )
            for descriptor, expected in before.items():
                actual = _file_stamp(os.fstat(descriptor))
                if actual != expected:
                    raise ValueError(
                        "Runtime recovery changed an unrelated leased node"
                    )
            closing = self.inspect()
            if closing["blocked_reasons"]:
                raise ValueError("Runtime recovery closing observation is unresolved")
            historical_after = {
                row["key"]: tuple(row["location"]["physical"])
                for row in closing.get("artifacts", [])
                if row["location"] is not None
            }
            if historical_before.keys() != historical_after.keys():
                raise ValueError(
                    "Runtime recovery historical artifact membership changed"
                )
            for key, expected in historical_before.items():
                actual = historical_after[key]
                if actual != expected:
                    raise ValueError(
                        "Runtime recovery changed an unrelated historical node"
                    )
            if (
                closing["primary"]["state"] != "published"
                or (
                    kind == "archive"
                    and closing["old_diagnostic"]["state"] != "archived"
                )
                or (
                    kind == "fresh"
                    and closing["fresh_diagnostic"]["state"] != "published"
                )
            ):
                raise ValueError(
                    "Runtime recovery effect did not reach its recorded location"
                )
        closing = self.inspect()
        if (
            closing["blocked_reasons"]
            or closing["fresh_diagnostic"]["state"] != "published"
        ):
            raise ValueError("Runtime recovery did not complete")
        self._state.completed = True
        return closing

    def _move(self, side, target, sha256, destination_parent):
        publish_file_between_owned_parents_exclusive(
            Path(side["path"]),
            target,
            expected_source=decode_stat_stamp(side["physical"]),
            expected_source_parent=decode_stat_stamp(side["parent"][:3]),
            expected_destination_parent=decode_stat_stamp(destination_parent),
            expected_identity="sha256:" + sha256,
            maximum_bytes=side["physical"][3],
        )


@contextmanager
def acquire_initial_runtime_recovery(
    project_root, publication_path, *, plan, expected_plan_identity, acknowledge
):
    """Prepare a new current-process diagnostic and immutable pre-effect record.

    All project effects are explicit through recover_all. Every failure retains
    private records, original stages and project nodes. No source admission or
    lifecycle handoff is returned by this execution prerequisite.
    """
    if os.name == "nt":
        raise ValueError("Initial runtime recovery requires POSIX")
    if acknowledge is not True:
        raise ValueError("Runtime recovery requires explicit acknowledgement")
    if type(plan) is not InitialRuntimeRecoveryPlan:
        raise TypeError("Runtime recovery requires a typed current plan")
    reviewed = plan.to_dict()
    if (
        canonical_json_bytes(reviewed) != plan.canonical_bytes
        or canonical_identity(reviewed).uri != expected_plan_identity
        or plan.identity != expected_plan_identity
    ):
        raise ValueError("Runtime recovery plan acknowledgement differs")
    root = _root(Path(project_root))
    saved = read_initial_runtime_publication(
        publication_path,
        project_root=root,
        expected_identity=reviewed["publication_identity"],
    )
    if reviewed["blocked_reasons"] or reviewed["project_root"] != str(root):
        raise ValueError("Runtime recovery plan is blocked or names another root")
    if len(plan.canonical_bytes) > _MAXIMUM - 32768:
        raise ValueError("Runtime recovery plan exceeds its record bound")
    _fresh(root, saved, plan)
    frames = _starting_frames(root, saved, reviewed)
    with ExitStack() as stack:
        primary = _pin_moving_file(stack, frames[0], primary=True)
        publication_pin = _pin(
            stack,
            saved.path / "runtime.json",
            expected_physical=reviewed["publication_record"]["physical"],
            expected_identity=saved.identity,
        )
        old_pin = (
            None
            if frames[1]["state"] == "absent"
            else _pin_moving_file(stack, frames[1])
        )
        pins = [primary, publication_pin, old_pin]
        if reviewed["handoff_observation_identity"] is not None:
            pins.append(
                _pin(
                    stack,
                    _observation_path(saved),
                    expected_physical=reviewed["handoff_observation"]["physical"],
                    expected_identity=reviewed["handoff_observation_identity"],
                )
            )
        if reviewed["schema"] == "literate-ai/initial-runtime-recovery-plan@2":
            for previous in reviewed["history"]:
                pins.append(
                    _pin(
                        stack,
                        Path(previous["path"]) / "recovery.json",
                        expected_physical=previous["record_physical"],
                        expected_identity=previous["identity"],
                    )
                )
            for observation in reviewed.get("recovered_observations", []):
                path = saved.path.parent / (
                    "runtime-observed-"
                    + ContentIdentity.parse_uri(observation["recovery_identity"]).digest
                    + ".json"
                )
                pins.append(
                    _pin(
                        stack,
                        path,
                        expected_physical=observation["observation_physical"],
                        expected_identity=observation["observation_identity"],
                    )
                )
        _fresh(root, saved, plan)
        store_node = _private_directory(saved.path.parent)
        access = stack.enter_context(_directory_access(saved.path.parent))
        parent = access.directory(())[0]
        name = (
            "runtime-recover-"
            + ContentIdentity.parse_uri(saved.identity).digest
            + "-"
            + secrets.token_hex(12)
        )
        os.mkdir(name, mode=0o700, dir_fd=parent)
        bucket = saved.path.parent / name
        bucket_access = stack.enter_context(_directory_access(bucket))
        descriptor = bucket_access.directory(())[0]
        content = (
            json.dumps(
                {
                    "operation": "initial-layout-recovery",
                    "pid": os.getpid(),
                    "hostname": socket.gethostname(),
                    "started_at": time.time(),
                    "protocol": _OWNER_PROTOCOL,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
            + b" "
        )
        fresh = os.open(
            "fresh",
            os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=descriptor,
        )
        stack.callback(os.close, fresh)
        fresh_physical = _fill_file(fresh, descriptor, "fresh", content, 0o600)
        acquire_file_lock(
            fresh, bucket / "fresh", timeout_seconds=0, offset=len(content) - 1
        )
        stack.callback(release_file_lock, fresh, offset=len(content) - 1)
        record_fd = os.open(
            "recovery.json",
            os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=descriptor,
        )
        stack.callback(os.close, record_fd)
        os.fchmod(record_fd, 0o600)
        document = {
            "schema": _SCHEMA
            if reviewed["schema"] == "literate-ai/initial-runtime-recovery-plan@1"
            else _SUCCESSOR_SCHEMA,
            "project_root": str(root),
            "publication_path": str(saved.path),
            "publication_identity": saved.identity,
            "store_node": encode_stat_stamp(store_node),
            "recovery_node": encode_stat_stamp(_private_directory(bucket)),
            "record_node": encode_stat_stamp(_file_stamp(os.fstat(record_fd))[:3]),
            "reviewed_plan_identity": plan.identity,
            "reviewed_plan": reviewed,
            "runtime_before": frames,
            "fresh_physical": encode_stat_stamp(fresh_physical),
            "diagnostic_content": content.decode(),
            "mutation_authorized": False,
        }
        raw = canonical_json_bytes(document)
        if len(raw) > _MAXIMUM:
            raise ValueError("Runtime recovery exceeds its record bound")
        physical = _fill_file(record_fd, descriptor, "recovery.json", raw, 0o600)
        acquire_file_lock(record_fd, bucket / "recovery.json", timeout_seconds=0)
        stack.callback(release_file_lock, record_fd)
        os.fsync(descriptor)
        os.fsync(parent)
        _fresh(root, saved, plan)
        journal = read_initial_runtime_recovery(
            bucket,
            project_root=root,
            publication_path=saved.path,
            expected_publication_identity=saved.identity,
            expected_identity=canonical_identity(document).uri,
        )
        record_pin = (bucket_access, record_fd, "recovery.json", physical, raw)
        owner = InitialRuntimeRecovery(
            _KEY, root, saved, journal, pins, fresh, record_pin
        )
        try:
            if owner.inspect()["blocked_reasons"]:
                raise ValueError("Runtime recovery state changed before yielding")
            yield owner
        finally:
            owner._state.active = False
            if owner._state.custody is not None:
                owner._state.custody.active = False
            if owner._state.diagnostic is not None:
                owner._state.diagnostic.close()
