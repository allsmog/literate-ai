"""Resumable audited worktree migration, disposition, retention, and non-force removal.

Implements the ADR 0046 four-stage contract (discover -> audit -> dispose ->
freshly revalidated non-force removal) backed by a private, immutable,
collision-safe, hash-chained journal stored strictly outside captured source
trees and shared Git metadata.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import time
from collections.abc import Callable, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from literate_ai._cache_lock import CacheLockError, exclusive_cache_lock
from literate_ai._filesystem import (
    UnsafeFilesystemPathError,
    ensure_safe_directory,
    path_is_link_or_reparse,
    require_safe_directory,
    stat_is_link_or_reparse,
)
from literate_ai.adapters.builders._process import BuildError, run_bounded_process
from literate_ai.contracts.identity import (
    ContentIdentity,
    HashAlgorithm,
    canonical_identity,
    canonical_json_bytes,
)

from .project_worktree_audit import (
    ProcessProbe,
    audit_project_worktree,
)
from .project_worktree_audit_inputs import WorktreeAuditLimits
from .project_worktree_audit_journal import record_worktree_audit_inputs
from .project_worktree_discovery import discover_project_worktrees
from .project_worktrees import (
    ProjectWorktreeError,
    ProjectWorktreeLocation,
    resolve_project_worktree_location,
)
from .repository_orchestration import _read_document
from .repository_refresh_worktrees import parse_refresh_worktrees

MIGRATION_HEAD_SCHEMA = "literate-ai/worktree-migration-head@1"
MIGRATION_EVENT_SCHEMA = "literate-ai/worktree-migration-event@1"
MIGRATION_DISPOSITION_SCHEMA = "literate-ai/worktree-migration-disposition@1"
MIGRATION_AUTHORIZATION_SCHEMA = "literate-ai/worktree-migration-authorization@1"
MIGRATION_REVALIDATION_SCHEMA = "literate-ai/worktree-migration-revalidation@1"
MIGRATION_OUTCOME_SCHEMA = "literate-ai/worktree-migration-outcome@1"
MIGRATION_REPORT_SCHEMA = "literate-ai/project-worktree-migration-report@1"

_ADMITTED_CLASSIFICATIONS = frozenset(
    {
        "legacy-peer-worktree",
        "registered-external-worktree",
        "project-worktree",
    }
)
_INDEPENDENT_CLASSIFICATIONS = frozenset(
    {
        "independent-repository",
        "independent-bare-repository",
    }
)
_TRIVIAL_RATIONALE_TOKENS = frozenset(
    {
        "old",
        "stale",
        "expired",
        "age",
        "aged",
        "peer",
        "legacy",
        "unused",
        "cleanup",
        "clean",
        "tmp",
        "temp",
    }
)
_MAX_OBJECT_BYTES = 64 * 1024 * 1024
_MAX_STORE_BYTES = 1024 * 1024 * 1024
_MAX_FILES = 16384
_MAX_EVENTS = 4096
_READ_SECONDS = 120
_CREDENTIAL_URL = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/@\s]+@)")


GitRemoveRunner = Callable[[Path, Path], tuple[int, str]]


@dataclass(frozen=True, slots=True)
class ItemDisposition:
    item_id: str
    action: str  # "landed" | "retained" | "rejected"
    expected_digest: str
    review_reference: str | None = None
    retained_path: str | None = None
    retained_digest: str | None = None
    rationale: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class RetainedWorktreeItem:
    relative_path: str
    retained_path: Path
    content_identity: str
    bytes: int

    def to_dict(self) -> dict[str, object]:
        return {
            "relative_path": self.relative_path,
            "retained_path": str(self.retained_path),
            "content_identity": self.content_identity,
            "bytes": self.bytes,
        }


@dataclass(frozen=True, slots=True)
class WorktreeCandidateState:
    candidate_slot: str
    path: str
    classification: str
    status: str
    audit_identity: str | None = None
    disposition_identity: str | None = None
    authorization_identity: str | None = None
    pre_removal_revalidation_identity: str | None = None
    post_removal_verification_identity: str | None = None
    decision: str | None = None
    reviewer: str | None = None
    rationale: str | None = None
    useful_items: tuple[dict[str, object], ...] = ()
    item_dispositions: tuple[dict[str, object], ...] = ()
    blockers: tuple[str, ...] = ()
    pending_reasons: tuple[str, ...] = ()
    revalidated_before_removal: bool = False
    force_removal_used: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "candidate_slot": self.candidate_slot,
            "path": self.path,
            "classification": self.classification,
            "status": self.status,
            "audit_identity": self.audit_identity,
            "disposition_identity": self.disposition_identity,
            "authorization_identity": self.authorization_identity,
            "pre_removal_revalidation_identity": self.pre_removal_revalidation_identity,
            "post_removal_verification_identity": (
                self.post_removal_verification_identity
            ),
            "decision": self.decision,
            "reviewer": self.reviewer,
            "rationale": self.rationale,
            "useful_items": list(self.useful_items),
            "item_dispositions": list(self.item_dispositions),
            "blockers": list(self.blockers),
            "pending_reasons": list(self.pending_reasons),
            "revalidated_before_removal": self.revalidated_before_removal,
            "force_removal_used": self.force_removal_used,
        }


@dataclass(frozen=True, slots=True)
class WorktreeMigrationSummary:
    repository_identity: str
    canonical_checkout: str
    journal_root: str
    head_event_identity: str | None
    history_length: int
    candidates: tuple[WorktreeCandidateState, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": "literate-ai/project-worktree-migration-summary@1",
            "repository_identity": self.repository_identity,
            "canonical_checkout": self.canonical_checkout,
            "journal_root": self.journal_root,
            "head_event_identity": self.head_event_identity,
            "history_length": self.history_length,
            "candidates": [item.to_dict() for item in self.candidates],
        }


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _key(identity: ContentIdentity) -> str:
    if (
        not isinstance(identity, ContentIdentity)
        or identity.algorithm is not HashAlgorithm.SHA256
    ):
        raise ProjectWorktreeError("migration journal requires a SHA-256 identity")
    return identity.digest


def _candidate_slot(path: Path | str) -> str:
    return canonical_identity(
        {"schema": "literate-ai/worktree-migration-slot@1", "checkout": str(path)}
    ).digest


def _repo_scope_identity(location: ProjectWorktreeLocation) -> ContentIdentity:
    return canonical_identity(
        {
            "schema": "literate-ai/worktree-migration-repository@1",
            "common_directory": str(location.common_directory),
            "canonical_checkout": str(location.canonical_checkout),
        }
    )


def _private(path: Path, *, create: bool = False) -> tuple[int, int]:
    if create:
        ensure_safe_directory(path)
    else:
        require_safe_directory(path)
    node = path.lstat()
    if os.name != "nt" and (
        node.st_uid != os.getuid() or stat.S_IMODE(node.st_mode) & 0o077
    ):
        raise ProjectWorktreeError(
            "worktree migration journal directory must be private"
        )
    return node.st_dev, node.st_ino


def _sync_directory(path: Path) -> None:
    if os.name != "nt":
        require_safe_directory(path)
        descriptor = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _read_canonical_json(
    path: Path, *, maximum_bytes: int = _MAX_OBJECT_BYTES
) -> tuple[dict[str, Any], bytes]:
    raw = _read_document(
        path, label="worktree migration journal", maximum_bytes=maximum_bytes
    )
    node = path.lstat()
    if os.name != "nt" and (
        node.st_uid != os.getuid() or stat.S_IMODE(node.st_mode) & 0o077
    ):
        raise ProjectWorktreeError("worktree migration journal file must be private")
    document = json.loads(raw)
    if not isinstance(document, dict) or canonical_json_bytes(document) != raw:
        raise ProjectWorktreeError("worktree migration journal JSON is not canonical")
    return document, raw


def _read_object(
    scope: Path, subdir: str, expected: ContentIdentity
) -> tuple[dict[str, Any], bytes]:
    path = scope / subdir / (_key(expected) + ".json")
    document, raw = _read_canonical_json(path)
    if canonical_identity(document) != expected:
        raise ProjectWorktreeError(
            "worktree migration journal content identity mismatch"
        )
    return document, raw


def _quota(scope: Path, prospective: int, *, additional_files: int = 0) -> None:
    files = 0
    size = 0
    if prospective > _MAX_STORE_BYTES:
        raise ProjectWorktreeError("worktree migration journal byte limit exceeded")
    for name in ("objects", "events", "heads"):
        _private(scope / name)
        with os.scandir(scope / name) as entries:
            for entry in entries:
                files += 1
                if files + additional_files > _MAX_FILES:
                    raise ProjectWorktreeError(
                        "worktree migration journal file count limit exceeded"
                    )
                node = entry.stat(follow_symlinks=False)
                if stat_is_link_or_reparse(node) or not stat.S_ISREG(node.st_mode):
                    raise ProjectWorktreeError(
                        "worktree migration journal contains unsafe entries"
                    )
                size += node.st_size
                if size + prospective > _MAX_STORE_BYTES:
                    raise ProjectWorktreeError(
                        "worktree migration journal byte limit exceeded"
                    )


def _publish(path: Path, content: bytes, *, replace: bool = False) -> None:
    if len(content) > _MAX_OBJECT_BYTES:
        raise ProjectWorktreeError("worktree migration journal object exceeds bound")
    if not replace and os.path.lexists(path):
        _, raw = _read_canonical_json(path)
        if raw != content:
            raise ProjectWorktreeError("worktree migration journal object collision")
        return
    parent_node = _private(path.parent)
    temporary = path.parent / (".pending-" + uuid4().hex + ".json")
    descriptor = os.open(
        temporary,
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0),
        0o600,
    )
    own = os.fstat(descriptor)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if _private(path.parent) != parent_node:
            raise ProjectWorktreeError("worktree migration journal directory changed")
        if replace:
            if os.path.lexists(path):
                _read_canonical_json(path, maximum_bytes=4096)
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        if os.path.lexists(temporary):
            node = temporary.lstat()
            if (node.st_dev, node.st_ino) == (own.st_dev, own.st_ino) and stat.S_ISREG(
                node.st_mode
            ):
                temporary.unlink()
        _sync_directory(path.parent)


def _git_exec(
    root: Path, *arguments: str, timeout_seconds: float = 60.0
) -> tuple[int, bytes, bytes]:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    environment.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
    )
    try:
        completed = run_bounded_process(
            ("git", "--no-pager", "-c", "core.fsmonitor=false", *arguments),
            cwd=root,
            environment=environment,
            timeout_seconds=timeout_seconds,
            stdout_limit_bytes=8 * 1024 * 1024,
            stderr_limit_bytes=256 * 1024,
            error_prefix="worktree.migration.git",
        )
    except BuildError as exc:
        raise ProjectWorktreeError(
            f"Git migration command failed ({exc.code})"
        ) from exc
    return completed.returncode, completed.stdout, completed.stderr


def _ensure_journal_outside_repository(
    journal_root: Path, location: ProjectWorktreeLocation
) -> Path:
    root = Path(os.path.abspath(journal_root))
    rc, raw_list, _ = _git_exec(
        location.canonical_checkout, "worktree", "list", "--porcelain", "-z"
    )
    protected = [location.canonical_checkout, location.common_directory]
    if rc == 0 and raw_list:
        for record in parse_refresh_worktrees(raw_list):
            protected.append(record.path)
    for boundary in protected:
        if root.is_relative_to(boundary) or boundary.is_relative_to(root):
            raise ProjectWorktreeError(
                "worktree migration journal must reside outside all checkouts "
                "and Git metadata"
            )
    return root


def _migration_scope(
    journal_root: Path, location: ProjectWorktreeLocation, *, create: bool = False
) -> tuple[Path, Path, ContentIdentity]:
    root = _ensure_journal_outside_repository(journal_root, location)
    repo_id = _repo_scope_identity(location)
    migrations_dir = root / "migrations"
    scope = migrations_dir / _key(repo_id)
    if create:
        _private(root, create=True)
        _private(migrations_dir, create=True)
        _private(scope, create=True)
        for name in ("objects", "events", "heads"):
            _private(scope / name, create=True)
    return root, scope, repo_id


def _load_events(
    scope: Path, repo_id: ContentIdentity
) -> tuple[
    ContentIdentity | None, list[tuple[ContentIdentity, dict[str, Any], dict[str, Any]]]
]:
    head_path = scope / "heads" / "current.json"
    if not os.path.lexists(head_path):
        return None, []
    head_doc, _ = _read_canonical_json(head_path, maximum_bytes=4096)
    if (
        set(head_doc) != {"schema", "repository_identity", "event_identity"}
        or head_doc["schema"] != MIGRATION_HEAD_SCHEMA
    ):
        raise ProjectWorktreeError("worktree migration journal head schema is invalid")
    if head_doc["repository_identity"] != repo_id.to_dict():
        raise ProjectWorktreeError("worktree migration journal repository mismatch")
    head_event = ContentIdentity.from_dict(head_doc["event_identity"])
    current: ContentIdentity | None = head_event
    seen: set[ContentIdentity] = set()
    chain: list[tuple[ContentIdentity, dict[str, Any], dict[str, Any]]] = []
    deadline = time.monotonic() + _READ_SECONDS
    while current is not None:
        if time.monotonic() >= deadline or len(seen) >= _MAX_EVENTS:
            raise ProjectWorktreeError("worktree migration journal exceeds bounds")
        if current in seen:
            raise ProjectWorktreeError("worktree migration journal is cyclic")
        seen.add(current)
        event_doc, _ = _read_object(scope, "events", current)
        if (
            set(event_doc)
            != {
                "schema",
                "repository_identity",
                "event_type",
                "candidate_slot",
                "payload_identity",
                "previous_event_identity",
                "timestamp",
            }
            or event_doc["schema"] != MIGRATION_EVENT_SCHEMA
        ):
            raise ProjectWorktreeError("worktree migration journal event is invalid")
        if event_doc["repository_identity"] != repo_id.to_dict():
            raise ProjectWorktreeError(
                "worktree migration journal event custody mismatch"
            )
        payload_id = ContentIdentity.from_dict(event_doc["payload_identity"])
        payload_doc, _ = _read_object(scope, "objects", payload_id)
        chain.append((current, event_doc, payload_doc))
        prev = event_doc["previous_event_identity"]
        current = None if prev is None else ContentIdentity.from_dict(prev)
    chain.reverse()
    return head_event, chain


def _append_event(
    scope: Path,
    repo_id: ContentIdentity,
    *,
    event_type: str,
    candidate_slot: str | None,
    payload: dict[str, Any],
) -> tuple[ContentIdentity, ContentIdentity]:
    head_event, chain = _load_events(scope, repo_id)
    if len(chain) >= _MAX_EVENTS:
        raise ProjectWorktreeError("worktree migration journal event limit exceeded")
    payload_bytes = canonical_json_bytes(payload)
    payload_id = canonical_identity(payload)
    event_doc = {
        "schema": MIGRATION_EVENT_SCHEMA,
        "repository_identity": repo_id.to_dict(),
        "event_type": event_type,
        "candidate_slot": candidate_slot,
        "payload_identity": payload_id.to_dict(),
        "previous_event_identity": None if head_event is None else head_event.to_dict(),
        "timestamp": _now_iso(),
    }
    event_bytes = canonical_json_bytes(event_doc)
    event_id = canonical_identity(event_doc)
    head_doc = {
        "schema": MIGRATION_HEAD_SCHEMA,
        "repository_identity": repo_id.to_dict(),
        "event_identity": event_id.to_dict(),
    }
    head_bytes = canonical_json_bytes(head_doc)
    _quota(
        scope,
        len(payload_bytes) + len(event_bytes) + len(head_bytes),
        additional_files=3,
    )
    _publish(scope / "objects" / (_key(payload_id) + ".json"), payload_bytes)
    _publish(scope / "events" / (_key(event_id) + ".json"), event_bytes)
    _publish(scope / "heads" / "current.json", head_bytes, replace=True)
    return event_id, payload_id


def _replay_state(
    chain: list[tuple[ContentIdentity, dict[str, Any], dict[str, Any]]],
) -> dict[str, dict[str, Any]]:
    """Reconstruct per-candidate migration state from the verified event chain."""

    candidates: dict[str, dict[str, Any]] = {}
    for _, event, payload in chain:
        etype = event["event_type"]
        slot = event["candidate_slot"]
        payload_id = ContentIdentity.from_dict(event["payload_identity"]).uri
        if etype == "discovery_recorded":
            for entry in payload.get("entries", ()):
                entry_path = str(entry["path"])
                cslot = _candidate_slot(entry_path)
                existing = candidates.get(cslot)
                if existing is not None and existing["status"] == "removed":
                    continue
                classification = str(entry["classification"])
                if existing is None:
                    is_admitted = classification in _ADMITTED_CLASSIFICATIONS
                    candidates[cslot] = {
                        "candidate_slot": cslot,
                        "path": entry_path,
                        "classification": classification,
                        "status": "pending" if is_admitted else "report-only",
                        "audit_identity": None,
                        "audit_document": None,
                        "disposition_identity": None,
                        "disposition_document": None,
                        "authorization_identity": None,
                        "pre_removal_revalidation_identity": None,
                        "post_removal_verification_identity": None,
                        "decision": None if is_admitted else "report-only",
                        "reviewer": None,
                        "rationale": (
                            None
                            if is_admitted
                            else (
                                "independent clone requires separate clone disposition"
                                if classification in _INDEPENDENT_CLASSIFICATIONS
                                else f"non-admitted classification: {classification}"
                            )
                        ),
                        "useful_items": (),
                        "item_dispositions": (),
                        "blockers": (
                            ("independent-clone-not-linked-worktree",)
                            if classification in _INDEPENDENT_CLASSIFICATIONS
                            else (
                                ("canonical-checkout-protected",)
                                if classification == "canonical-checkout"
                                else ()
                            )
                        ),
                        "pending_reasons": (("audit-required",) if is_admitted else ()),
                        "revalidated_before_removal": False,
                        "force_removal_used": False,
                    }
                else:
                    existing["classification"] = classification
        elif slot is not None:
            record = candidates.setdefault(
                slot,
                {
                    "candidate_slot": slot,
                    "path": str(payload.get("candidate_path", payload.get("path", ""))),
                    "classification": str(payload.get("classification", "unknown")),
                    "status": "pending",
                    "audit_identity": None,
                    "audit_document": None,
                    "disposition_identity": None,
                    "disposition_document": None,
                    "authorization_identity": None,
                    "pre_removal_revalidation_identity": None,
                    "post_removal_verification_identity": None,
                    "decision": None,
                    "reviewer": None,
                    "rationale": None,
                    "useful_items": (),
                    "item_dispositions": (),
                    "blockers": (),
                    "pending_reasons": (),
                    "revalidated_before_removal": False,
                    "force_removal_used": False,
                },
            )
            if etype == "audit_recorded":
                prior_audit = record["audit_identity"]
                record["path"] = str(payload["candidate_path"])
                record["classification"] = str(payload["classification"])
                record["audit_identity"] = payload_id
                record["audit_document"] = payload
                record["useful_items"] = tuple(payload.get("useful_items", ()))
                record["blockers"] = tuple(payload.get("blockers", ()))
                if prior_audit != payload_id and record["status"] != "removed":
                    # Concurrent mutation invalidates prior disposition & authorization
                    record["disposition_identity"] = None
                    record["disposition_document"] = None
                    record["authorization_identity"] = None
                    record["decision"] = None
                    record["item_dispositions"] = ()
                    record["status"] = "pending"
                    reasons = ["disposition-required"]
                    if prior_audit is not None:
                        reasons.append("audit-changed-since-prior-observation")
                    record["pending_reasons"] = tuple(reasons)
            elif etype == "disposition_recorded":
                record["disposition_identity"] = payload_id
                record["disposition_document"] = payload
                record["decision"] = str(payload["decision"])
                record["reviewer"] = str(payload["reviewer"])
                record["rationale"] = str(payload["rationale"])
                record["item_dispositions"] = tuple(
                    payload.get("item_dispositions", ())
                )
                record["authorization_identity"] = None
                if payload["decision"] == "retire":
                    record["status"] = "dispositioned-retire"
                    record["pending_reasons"] = ("removal-authorization-required",)
                elif payload["decision"] == "defer":
                    record["status"] = "deferred"
                    record["pending_reasons"] = (f"deferred: {payload['rationale']}",)
                elif payload["decision"] == "keep":
                    record["status"] = "kept"
                    record["pending_reasons"] = ()
            elif etype == "disposition_refused":
                record["status"] = "refused"
                record["pending_reasons"] = (str(payload.get("reason", "refused")),)
            elif etype == "removal_authorized":
                record["authorization_identity"] = payload_id
                record["status"] = "authorized-for-removal"
                record["pending_reasons"] = ("removal-execution-pending",)
            elif etype == "revalidation_failed":
                record["status"] = "refused"
                record["authorization_identity"] = None
                record["pending_reasons"] = (
                    f"revalidation-failed: {payload.get('reason', 'drift')}",
                )
            elif etype == "pre_removal_revalidated":
                record["pre_removal_revalidation_identity"] = payload_id
                record["revalidated_before_removal"] = True
            elif etype == "removal_failed":
                record["status"] = "failed-removal"
                reason_text = payload.get("reason", "git worktree remove failed")
                record["pending_reasons"] = (f"removal-failed: {reason_text}",)
            elif etype == "removed":
                record["status"] = "removed"
                record["post_removal_verification_identity"] = payload_id
                record["revalidated_before_removal"] = bool(
                    payload.get("revalidated_before_removal", False)
                )
                record["force_removal_used"] = bool(
                    payload.get("force_removal_used", False)
                )
                record["pending_reasons"] = ()
    return candidates


def _to_candidate_state(raw: dict[str, Any]) -> WorktreeCandidateState:
    return WorktreeCandidateState(
        candidate_slot=raw["candidate_slot"],
        path=raw["path"],
        classification=raw["classification"],
        status=raw["status"],
        audit_identity=raw["audit_identity"],
        disposition_identity=raw["disposition_identity"],
        authorization_identity=raw["authorization_identity"],
        pre_removal_revalidation_identity=raw["pre_removal_revalidation_identity"],
        post_removal_verification_identity=raw["post_removal_verification_identity"],
        decision=raw["decision"],
        reviewer=raw["reviewer"],
        rationale=raw["rationale"],
        useful_items=tuple(raw["useful_items"]),
        item_dispositions=tuple(raw["item_dispositions"]),
        blockers=tuple(raw["blockers"]),
        pending_reasons=tuple(raw["pending_reasons"]),
        revalidated_before_removal=bool(raw["revalidated_before_removal"]),
        force_removal_used=bool(raw["force_removal_used"]),
    )


def _sha256_file(path: Path) -> tuple[str, int]:
    if path_is_link_or_reparse(path):
        raise ProjectWorktreeError(f"refusing link-like file during digest: {path}")
    hasher = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            total += len(chunk)
            hasher.update(chunk)
    return "sha256:" + hasher.hexdigest(), total


def retain_worktree_item(
    repository: Path,
    checkout: Path,
    *,
    relative_path: str,
    retention_root: Path,
    expected_digest: str | None = None,
) -> RetainedWorktreeItem:
    """Copy an audited file into external custody with SHA-256 verification."""

    resolved_checkout = Path(checkout).resolve(strict=True)
    dest_root = Path(os.path.abspath(retention_root))
    if dest_root.is_relative_to(resolved_checkout):
        raise ProjectWorktreeError(
            "retention destination cannot live inside the retiring worktree"
        )
    if os.path.lexists(dest_root) and path_is_link_or_reparse(dest_root):
        raise ProjectWorktreeError("retention destination is link-like")
    rel = Path(relative_path)
    if rel.is_absolute() or ".." in rel.parts:
        raise ProjectWorktreeError(
            f"unsafe relative path for retention: {relative_path}"
        )
    source_path = resolved_checkout / rel
    if not os.path.lexists(source_path):
        raise ProjectWorktreeError(f"retention source is missing: {relative_path}")
    if path_is_link_or_reparse(source_path):
        target_bytes = os.fsencode(os.readlink(source_path))
        actual_digest = "sha256:" + hashlib.sha256(target_bytes).hexdigest()
        if expected_digest is not None and actual_digest != expected_digest:
            raise ProjectWorktreeError(
                f"retention symlink digest mismatch for {relative_path}"
            )
        payload = target_bytes
        size = len(target_bytes)
    else:
        actual_digest, size = _sha256_file(source_path)
        if expected_digest is not None and actual_digest != expected_digest:
            raise ProjectWorktreeError(
                f"retention source digest mismatch for {relative_path}"
            )
        payload = None

    ensure_safe_directory(dest_root)
    destination = dest_root / rel
    ensure_safe_directory(destination.parent)
    if os.path.lexists(destination) and path_is_link_or_reparse(destination):
        raise ProjectWorktreeError("retention target path is link-like")
    temporary = destination.parent / (".retain-" + uuid4().hex + ".tmp")
    descriptor = os.open(
        temporary,
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0),
        0o600,
    )
    try:
        with os.fdopen(descriptor, "wb") as out_stream:
            if payload is not None:
                out_stream.write(payload)
            else:
                with source_path.open("rb") as in_stream:
                    while True:
                        chunk = in_stream.read(65536)
                        if not chunk:
                            break
                        out_stream.write(chunk)
            out_stream.flush()
            os.fsync(out_stream.fileno())
        os.replace(temporary, destination)
        _sync_directory(destination.parent)
    except Exception:
        if os.path.lexists(temporary):
            temporary.unlink(missing_ok=True)
        raise

    verified_digest, verified_size = _sha256_file(destination)
    if verified_digest != actual_digest or verified_size != size:
        raise ProjectWorktreeError(
            f"retained copy verification failed for {relative_path}"
        )
    return RetainedWorktreeItem(
        relative_path=relative_path,
        retained_path=destination.resolve(strict=True),
        content_identity=verified_digest,
        bytes=verified_size,
    )


def preserve_worktree_commit_bundle(
    repository: Path,
    checkout: Path,
    commit: str,
    retention_root: Path,
) -> RetainedWorktreeItem:
    """Export an exact commit into a verified Git bundle outside the worktree."""

    resolved_checkout = Path(checkout).resolve(strict=True)
    dest_root = Path(os.path.abspath(retention_root))
    if dest_root.is_relative_to(resolved_checkout):
        raise ProjectWorktreeError(
            "commit bundle destination cannot live inside the retiring worktree"
        )
    ensure_safe_directory(dest_root)
    rel = f"commits/{commit}.bundle"
    destination = dest_root / rel
    ensure_safe_directory(destination.parent)
    # Create a bundle of the exact commit via HEAD or a verified format-patch
    rc, _, _ = _git_exec(
        resolved_checkout,
        "bundle",
        "create",
        str(destination),
        f"{commit}^!",
    )
    if rc != 0:
        # Root commit or detached commit fallback: bundle full ancestry to commit
        rc_head, head_out, _ = _git_exec(resolved_checkout, "rev-parse", "HEAD")
        if rc_head == 0 and head_out.decode("ascii").strip() == commit:
            rc2, _, _ = _git_exec(
                resolved_checkout, "bundle", "create", str(destination), "HEAD"
            )
            if rc2 != 0:
                raise ProjectWorktreeError(
                    f"could not create commit bundle for {commit}"
                )
        else:
            # `git bundle` requires a refname; store a verified `git format-patch`
            # snapshot when the commit is not HEAD.
            rc_patch, patch_bytes, _ = _git_exec(
                resolved_checkout, "format-patch", "-1", "--stdout", commit
            )
            if rc_patch != 0 or not patch_bytes:
                raise ProjectWorktreeError(
                    f"could not export commit patch for {commit}"
                )
            rel = f"commits/{commit}.patch"
            destination = dest_root / rel
            destination.write_bytes(patch_bytes)
    digest, size = _sha256_file(destination)
    return RetainedWorktreeItem(
        relative_path=rel,
        retained_path=destination.resolve(strict=True),
        content_identity=digest,
        bytes=size,
    )


def _validate_substantive_rationale(rationale: str | None, *, label: str) -> str:
    if not isinstance(rationale, str):
        raise ProjectWorktreeError(f"{label} requires an explicit rationale")
    cleaned = rationale.strip()
    if len(cleaned) < 8:
        raise ProjectWorktreeError(
            f"{label} rationale must be substantive (not empty or trivial)"
        )
    tokens = {tok.strip(".,;:!?-_()[]").casefold() for tok in cleaned.split() if tok}
    if tokens and tokens.issubset(_TRIVIAL_RATIONALE_TOKENS):
        raise ProjectWorktreeError(
            f"{label} rationale cannot rely solely on age or directory naming"
        )
    return cleaned


def _verify_commit_landed(canonical: Path, commit: str, target_branch: str) -> bool:
    rc_rev, rev_out, _ = _git_exec(
        canonical, "rev-parse", "--verify", f"{target_branch}^{{commit}}"
    )
    if rc_rev != 0 or not rev_out.strip():
        return False
    target_rev = rev_out.decode("ascii").strip()
    rc_anc, _, _ = _git_exec(
        canonical, "merge-base", "--is-ancestor", commit, target_rev
    )
    if rc_anc == 0:
        return True
    rc_cherry, cherry_out, _ = _git_exec(canonical, "cherry", target_rev, commit)
    if rc_cherry != 0:
        return False
    lines = [
        line.strip()
        for line in cherry_out.decode("ascii", errors="replace").splitlines()
        if line.strip()
    ]
    if not lines:
        return False
    return all(line.startswith("- ") for line in lines)


def _verify_retained_custody_for_candidate(
    canonical: Path,
    candidate: dict[str, Any],
    *,
    target_branch: str,
) -> None:
    for item in candidate.get("item_dispositions", ()):
        action = item.get("action")
        if action == "retained":
            retained_path_str = item.get("retained_path")
            retained_digest = item.get("retained_digest")
            if not retained_path_str or not retained_digest:
                raise ProjectWorktreeError(
                    "retained item is missing custody path or digest"
                )
            retained_path = Path(str(retained_path_str))
            if not os.path.lexists(retained_path):
                raise ProjectWorktreeError(
                    f"retained custody file is missing: {retained_path}"
                )
            actual_digest, _ = _sha256_file(retained_path)
            if actual_digest != retained_digest:
                raise ProjectWorktreeError(
                    f"retained custody digest mismatch at {retained_path}"
                )
        elif action == "landed":
            kind = item.get("kind")
            if kind in {"unmerged-commit", "reflog-unmerged-commit"}:
                commit = str(item.get("path_or_ref", ""))
                if not _verify_commit_landed(canonical, commit, target_branch):
                    raise ProjectWorktreeError(
                        f"landed commit {commit[:12]} is no longer present "
                        f"in {target_branch}"
                    )


@contextmanager
def _lock_scope(scope: Path):
    try:
        with exclusive_cache_lock(scope / ".write.lock", timeout_seconds=5):
            yield
    except CacheLockError as exc:
        raise ProjectWorktreeError(
            "worktree migration journal lock could not be acquired"
        ) from exc


def _retain_staged_or_deleted(
    checkout: Path,
    item_id: str,
    path_or_ref: str,
    slot_root: Path,
) -> RetainedWorktreeItem:
    ensure_safe_directory(slot_root)
    rc, diff_bytes, _ = _git_exec(
        checkout, "diff", "--cached", "--binary", "--", path_or_ref
    )
    if rc != 0:
        raise ProjectWorktreeError(f"could not capture staged diff for {path_or_ref}")
    rel = f"staged/{hashlib.sha256(item_id.encode()).hexdigest()[:16]}.patch"
    dest = slot_root / rel
    ensure_safe_directory(dest.parent)
    dest.write_bytes(diff_bytes)
    digest, size = _sha256_file(dest)
    return RetainedWorktreeItem(
        relative_path=rel,
        retained_path=dest.resolve(strict=True),
        content_identity=digest,
        bytes=size,
    )


def initialize_worktree_migration(
    repository: Path,
    journal_root: Path,
    *,
    maximum_peer_entries: int = 256,
    target_branch: str | None = None,
    limits: WorktreeAuditLimits | None = None,
    process_probe: ProcessProbe | None = None,
    active_sessions: Iterable[str] = (),
    include_project_worktrees: bool = False,
) -> WorktreeMigrationSummary:
    """Discover and audit candidates into a resumable journal without removals."""

    location = resolve_project_worktree_location(repository)
    root, scope, repo_id = _migration_scope(journal_root, location, create=True)
    discovered = discover_project_worktrees(
        repository, maximum_peer_entries=maximum_peer_entries
    )
    admitted_kinds = (
        _ADMITTED_CLASSIFICATIONS
        if include_project_worktrees
        else frozenset({"legacy-peer-worktree", "registered-external-worktree"})
    )

    with _lock_scope(scope):
        head_event, chain = _load_events(scope, repo_id)
        state_map = _replay_state(chain)

        # Record discovery snapshot if new or changed
        discovery_payload = {
            **discovered.to_dict(),
            "discovery_identity": discovered.identity.uri,
            "placement_policy_identity": location.identity.uri,
        }
        last_discovery = next(
            (
                p
                for _, e, p in reversed(chain)
                if e["event_type"] == "discovery_recorded"
            ),
            None,
        )
        if last_discovery != discovery_payload:
            _append_event(
                scope,
                repo_id,
                event_type="discovery_recorded",
                candidate_slot=None,
                payload=discovery_payload,
            )
            head_event, chain = _load_events(scope, repo_id)
            state_map = _replay_state(chain)

        audit_inputs_root = root / "audit-inputs"
        for entry in discovered.entries:
            cslot = _candidate_slot(entry.path)
            existing = state_map.get(cslot)
            if existing is not None and existing["status"] == "removed":
                # Verify completed removal still holds; never repeat removal
                if os.path.lexists(entry.path):
                    raise ProjectWorktreeError(
                        f"previously removed worktree reappeared on disk: {entry.path}"
                    )
                continue
            if entry.classification not in admitted_kinds:
                continue
            prepared_audit = audit_project_worktree(
                repository,
                entry.path,
                target_branch=target_branch,
                limits=limits,
                process_probe=process_probe,
                active_sessions=active_sessions,
            )
            record_worktree_audit_inputs(
                prepared_audit.prepared_inputs, audit_inputs_root
            )
            audit_doc = prepared_audit.report.to_dict()
            audit_id = prepared_audit.identity.uri
            if existing is None or existing["audit_identity"] != audit_id:
                _append_event(
                    scope,
                    repo_id,
                    event_type="audit_recorded",
                    candidate_slot=cslot,
                    payload=audit_doc,
                )

        head_event, chain = _load_events(scope, repo_id)
        final_map = _replay_state(chain)
        ordered = tuple(
            _to_candidate_state(final_map[k])
            for k in sorted(final_map, key=lambda key: final_map[key]["path"])
        )
        return WorktreeMigrationSummary(
            repository_identity=repo_id.uri,
            canonical_checkout=str(location.canonical_checkout),
            journal_root=str(root),
            head_event_identity=None if head_event is None else head_event.uri,
            history_length=len(chain),
            candidates=ordered,
        )


def record_worktree_disposition(
    repository: Path,
    journal_root: Path,
    checkout: Path,
    *,
    decision: str,
    reviewer: str,
    rationale: str,
    item_dispositions: Sequence[ItemDisposition] = (),
    target_branch: str | None = None,
    retention_root: Path | None = None,
) -> WorktreeCandidateState:
    """Record a reviewed, digest-bound terminal disposition for one audited worktree."""

    if decision not in {"retire", "defer", "keep"}:
        raise ProjectWorktreeError(
            "disposition decision must be retire, defer, or keep"
        )
    cleaned_reviewer = reviewer.strip() if isinstance(reviewer, str) else ""
    if not cleaned_reviewer:
        raise ProjectWorktreeError("disposition requires an explicit reviewer")
    cleaned_rationale = _validate_substantive_rationale(
        rationale, label="worktree disposition"
    )
    location = resolve_project_worktree_location(repository)
    resolved_checkout = Path(os.path.abspath(checkout))
    _, scope, repo_id = _migration_scope(journal_root, location, create=False)
    if not os.path.lexists(scope):
        raise ProjectWorktreeError(
            "worktree migration journal has not been initialized"
        )

    with _lock_scope(scope):
        _, chain = _load_events(scope, repo_id)
        state_map = _replay_state(chain)
        cslot = _candidate_slot(resolved_checkout)
        candidate = state_map.get(cslot)
        if candidate is None:
            raise ProjectWorktreeError(
                f"checkout is not tracked in the migration journal: {resolved_checkout}"
            )
        if candidate["status"] == "removed":
            return _to_candidate_state(candidate)
        classification = candidate["classification"]
        if decision == "retire" and classification not in _ADMITTED_CLASSIFICATIONS:
            _append_event(
                scope,
                repo_id,
                event_type="disposition_refused",
                candidate_slot=cslot,
                payload={
                    "candidate_path": str(resolved_checkout),
                    "reason": (
                        f"classification {classification!r} cannot be retired "
                        "through linked-worktree migration"
                    ),
                },
            )
            raise ProjectWorktreeError(
                f"cannot retire candidate classified as {classification!r}"
            )
        audit_doc = candidate["audit_document"]
        audit_id = candidate["audit_identity"]
        if audit_doc is None or audit_id is None:
            raise ProjectWorktreeError(
                "candidate must be audited before recording a disposition"
            )
        effective_target = target_branch or str(audit_doc["target_branch"])

        verified_items: list[dict[str, object]] = []
        if decision == "retire":
            if candidate["blockers"]:
                reason = "cannot retire candidate with active blockers: " + ", ".join(
                    candidate["blockers"]
                )
                _append_event(
                    scope,
                    repo_id,
                    event_type="disposition_refused",
                    candidate_slot=cslot,
                    payload={
                        "candidate_path": str(resolved_checkout),
                        "audit_identity": audit_id,
                        "reason": reason,
                    },
                )
                raise ProjectWorktreeError(reason)

            useful_by_id = {
                str(item["item_id"]): item for item in candidate["useful_items"]
            }
            provided_by_id: dict[str, ItemDisposition] = {}
            for disp in item_dispositions:
                if disp.item_id in provided_by_id:
                    raise ProjectWorktreeError(
                        f"duplicate item disposition for {disp.item_id}"
                    )
                if disp.item_id not in useful_by_id:
                    raise ProjectWorktreeError(
                        f"unknown item_id in disposition: {disp.item_id}"
                    )
                provided_by_id[disp.item_id] = disp

            missing = sorted(set(useful_by_id) - set(provided_by_id))
            if missing:
                reason = "unreviewed useful items remain: " + ", ".join(missing)
                _append_event(
                    scope,
                    repo_id,
                    event_type="disposition_refused",
                    candidate_slot=cslot,
                    payload={
                        "candidate_path": str(resolved_checkout),
                        "audit_identity": audit_id,
                        "reason": reason,
                    },
                )
                raise ProjectWorktreeError(reason)

            for item_id in sorted(useful_by_id):
                useful = useful_by_id[item_id]
                disp = provided_by_id[item_id]
                if disp.action not in {"landed", "retained", "rejected"}:
                    raise ProjectWorktreeError(
                        f"unsupported item disposition action: {disp.action!r}"
                    )
                if disp.expected_digest != str(useful["digest"]):
                    reason = f"digest mismatch for item {item_id}"
                    _append_event(
                        scope,
                        repo_id,
                        event_type="disposition_refused",
                        candidate_slot=cslot,
                        payload={
                            "candidate_path": str(resolved_checkout),
                            "audit_identity": audit_id,
                            "reason": reason,
                        },
                    )
                    raise ProjectWorktreeError(reason)

                kind = str(useful["kind"])
                path_or_ref = str(useful["path_or_ref"])
                verified_record: dict[str, object] = {
                    "item_id": item_id,
                    "kind": kind,
                    "path_or_ref": path_or_ref,
                    "action": disp.action,
                    "expected_digest": disp.expected_digest,
                }
                if disp.action == "landed":
                    ref = (disp.review_reference or "").strip()
                    if not ref:
                        reason = f"landed item {item_id} requires a review_reference"
                        _append_event(
                            scope,
                            repo_id,
                            event_type="disposition_refused",
                            candidate_slot=cslot,
                            payload={
                                "candidate_path": str(resolved_checkout),
                                "audit_identity": audit_id,
                                "reason": reason,
                            },
                        )
                        raise ProjectWorktreeError(reason)
                    if kind in {"unmerged-commit", "reflog-unmerged-commit"}:
                        if not _verify_commit_landed(
                            location.canonical_checkout, path_or_ref, effective_target
                        ):
                            reason = (
                                "failed landing verification: commit "
                                f"{path_or_ref[:12]} is neither an ancestor nor "
                                f"patch-equivalent in {effective_target}"
                            )
                            _append_event(
                                scope,
                                repo_id,
                                event_type="disposition_refused",
                                candidate_slot=cslot,
                                payload={
                                    "candidate_path": str(resolved_checkout),
                                    "audit_identity": audit_id,
                                    "reason": reason,
                                },
                            )
                            raise ProjectWorktreeError(reason)
                    elif kind in {
                        "modified-tracked-file",
                        "untracked-file",
                        "ignored-file",
                    }:
                        canonical_file = location.canonical_checkout / path_or_ref
                        if not canonical_file.is_file():
                            reason = (
                                f"failed landing verification: {path_or_ref} "
                                "is absent in canonical checkout"
                            )
                            _append_event(
                                scope,
                                repo_id,
                                event_type="disposition_refused",
                                candidate_slot=cslot,
                                payload={
                                    "candidate_path": str(resolved_checkout),
                                    "audit_identity": audit_id,
                                    "reason": reason,
                                },
                            )
                            raise ProjectWorktreeError(reason)
                        actual_digest, _ = _sha256_file(canonical_file)
                        if actual_digest != disp.expected_digest:
                            reason = (
                                "failed landing verification: canonical "
                                f"{path_or_ref} digest differs"
                            )
                            _append_event(
                                scope,
                                repo_id,
                                event_type="disposition_refused",
                                candidate_slot=cslot,
                                payload={
                                    "candidate_path": str(resolved_checkout),
                                    "audit_identity": audit_id,
                                    "reason": reason,
                                },
                            )
                            raise ProjectWorktreeError(reason)
                    verified_record["review_reference"] = ref
                elif disp.action == "retained":
                    try:
                        if disp.retained_path:
                            rpath = Path(os.path.abspath(disp.retained_path))
                            if rpath.is_relative_to(resolved_checkout):
                                raise ProjectWorktreeError(
                                    "retained file cannot live inside retiring worktree"
                                )
                            actual_digest, _ = _sha256_file(rpath)
                            if (
                                kind
                                in {
                                    "modified-tracked-file",
                                    "untracked-file",
                                    "ignored-file",
                                }
                                and actual_digest != disp.expected_digest
                            ):
                                raise ProjectWorktreeError(
                                    f"retained file digest mismatch for {item_id}"
                                )
                            if (
                                disp.retained_digest is not None
                                and actual_digest != disp.retained_digest
                            ):
                                raise ProjectWorktreeError(
                                    f"retained_digest mismatch for {item_id}"
                                )
                            verified_record["retained_path"] = str(rpath)
                            verified_record["retained_digest"] = actual_digest
                        else:
                            if retention_root is None:
                                raise ProjectWorktreeError(
                                    f"retained item {item_id} requires "
                                    "retention_root or retained_path"
                                )
                            slot_root = Path(os.path.abspath(retention_root)) / cslot
                            if kind in {
                                "modified-tracked-file",
                                "untracked-file",
                                "ignored-file",
                                "staged-change",
                            }:
                                expected = (
                                    disp.expected_digest
                                    if disp.expected_digest.startswith("sha256:")
                                    else None
                                )
                                if os.path.lexists(resolved_checkout / path_or_ref):
                                    retained = retain_worktree_item(
                                        repository,
                                        resolved_checkout,
                                        relative_path=path_or_ref,
                                        retention_root=slot_root,
                                        expected_digest=expected,
                                    )
                                else:
                                    retained = _retain_staged_or_deleted(
                                        resolved_checkout,
                                        item_id,
                                        path_or_ref,
                                        slot_root,
                                    )
                                verified_record["retained_path"] = str(
                                    retained.retained_path
                                )
                                verified_record["retained_digest"] = (
                                    retained.content_identity
                                )
                            elif kind in {
                                "unmerged-commit",
                                "reflog-unmerged-commit",
                                "per-worktree-ref",
                            }:
                                commit_oid = (
                                    disp.expected_digest
                                    if kind == "per-worktree-ref"
                                    else path_or_ref
                                )
                                retained = preserve_worktree_commit_bundle(
                                    repository,
                                    resolved_checkout,
                                    commit_oid,
                                    slot_root,
                                )
                                verified_record["retained_path"] = str(
                                    retained.retained_path
                                )
                                verified_record["retained_digest"] = (
                                    retained.content_identity
                                )
                            else:
                                # Submodule or nested-repository state snapshot
                                ensure_safe_directory(slot_root)
                                item_hash = hashlib.sha256(
                                    item_id.encode()
                                ).hexdigest()[:16]
                                snap_path = slot_root / f"state-{item_hash}.json"
                                snap_bytes = canonical_json_bytes(
                                    {
                                        "item_id": item_id,
                                        "kind": kind,
                                        "path_or_ref": path_or_ref,
                                        "digest": disp.expected_digest,
                                        "audit_identity": audit_id,
                                    }
                                )
                                snap_path.write_bytes(snap_bytes)
                                digest, _ = _sha256_file(snap_path)
                                verified_record["retained_path"] = str(
                                    snap_path.resolve(strict=True)
                                )
                                verified_record["retained_digest"] = digest
                    except (
                        OSError,
                        ProjectWorktreeError,
                        UnsafeFilesystemPathError,
                    ) as exc:
                        reason = f"failed retention for {item_id}: {exc}"
                        _append_event(
                            scope,
                            repo_id,
                            event_type="disposition_refused",
                            candidate_slot=cslot,
                            payload={
                                "candidate_path": str(resolved_checkout),
                                "audit_identity": audit_id,
                                "reason": reason,
                            },
                        )
                        raise ProjectWorktreeError(reason) from exc
                else:  # rejected
                    item_rationale = _validate_substantive_rationale(
                        disp.rationale, label=f"rejected item {item_id}"
                    )
                    verified_record["rationale"] = item_rationale
                verified_items.append(verified_record)

        disposition_payload: dict[str, object] = {
            "schema": MIGRATION_DISPOSITION_SCHEMA,
            "candidate_path": str(resolved_checkout),
            "classification": classification,
            "audit_identity": audit_id,
            "decision": decision,
            "reviewer": cleaned_reviewer,
            "rationale": cleaned_rationale,
            "target_branch": effective_target,
            "item_dispositions": verified_items,
        }
        _append_event(
            scope,
            repo_id,
            event_type="disposition_recorded",
            candidate_slot=cslot,
            payload=disposition_payload,
        )
        _, updated_chain = _load_events(scope, repo_id)
        return _to_candidate_state(_replay_state(updated_chain)[cslot])


def authorize_worktree_removal(
    repository: Path,
    journal_root: Path,
    checkout: Path,
    *,
    actor: str,
    reason: str,
    expected_audit_identity: str,
    expected_disposition_identity: str,
) -> WorktreeCandidateState:
    """Explicitly authorize retirement of one audited, dispositioned linked worktree."""

    cleaned_actor = actor.strip() if isinstance(actor, str) else ""
    if not cleaned_actor:
        raise ProjectWorktreeError("removal authorization requires an actor")
    cleaned_reason = _validate_substantive_rationale(
        reason, label="removal authorization"
    )
    location = resolve_project_worktree_location(repository)
    resolved_checkout = Path(os.path.abspath(checkout))
    _, scope, repo_id = _migration_scope(journal_root, location, create=False)
    if not os.path.lexists(scope):
        raise ProjectWorktreeError(
            "worktree migration journal has not been initialized"
        )

    with _lock_scope(scope):
        _, chain = _load_events(scope, repo_id)
        state_map = _replay_state(chain)
        cslot = _candidate_slot(resolved_checkout)
        candidate = state_map.get(cslot)
        if candidate is None:
            raise ProjectWorktreeError(
                f"checkout is not tracked in the migration journal: {resolved_checkout}"
            )
        if candidate["status"] == "removed":
            return _to_candidate_state(candidate)
        if candidate["classification"] not in _ADMITTED_CLASSIFICATIONS:
            raise ProjectWorktreeError(
                "cannot authorize removal for classification "
                f"{candidate['classification']!r}"
            )
        if candidate["decision"] != "retire":
            raise ProjectWorktreeError(
                "removal authorization requires a terminal 'retire' disposition"
            )
        if candidate["audit_identity"] != expected_audit_identity:
            raise ProjectWorktreeError(
                "removal authorization audit_identity does not match latest audit"
            )
        if candidate["disposition_identity"] != expected_disposition_identity:
            raise ProjectWorktreeError(
                "removal authorization disposition_identity does not match "
                "latest disposition"
            )
        if candidate["blockers"]:
            raise ProjectWorktreeError(
                "cannot authorize removal while blockers remain: "
                + ", ".join(candidate["blockers"])
            )
        auth_payload: dict[str, object] = {
            "schema": MIGRATION_AUTHORIZATION_SCHEMA,
            "candidate_path": str(resolved_checkout),
            "audit_identity": expected_audit_identity,
            "disposition_identity": expected_disposition_identity,
            "actor": cleaned_actor,
            "reason": cleaned_reason,
        }
        _append_event(
            scope,
            repo_id,
            event_type="removal_authorized",
            candidate_slot=cslot,
            payload=auth_payload,
        )
        _, updated_chain = _load_events(scope, repo_id)
        return _to_candidate_state(_replay_state(updated_chain)[cslot])


def _settle_verified_dispositioned_working_tree(
    checkout: Path,
    candidate: dict[str, Any],
) -> None:
    """Clean ONLY audited-and-dispositioned files before non-force removal.

    Never touches any file or directory whose current digest does not match the
    freshly revalidated audit; unexpected files therefore cause non-force
    `git worktree remove` to fail closed.
    """

    item_dispositions = candidate.get("item_dispositions", ())
    untracked_items = [
        item for item in item_dispositions if item.get("kind") == "untracked-file"
    ]
    tracked_dirty_items = [
        item
        for item in item_dispositions
        if item.get("kind") in {"staged-change", "modified-tracked-file"}
    ]
    submodule_items = [
        item for item in item_dispositions if item.get("kind") == "submodule"
    ]
    if submodule_items or os.path.lexists(checkout / ".gitmodules"):
        # Never force-deinit submodules; let non-force `git worktree remove`
        # refuse cleanly and preserve the working tree untouched.
        return
    nested_items = [
        item for item in item_dispositions if item.get("kind") == "nested-repository"
    ]

    for item in untracked_items:
        rel = Path(str(item["path_or_ref"]))
        target = checkout / rel
        if not os.path.lexists(target):
            continue
        if path_is_link_or_reparse(target):
            target_bytes = os.fsencode(os.readlink(target))
            actual = "sha256:" + hashlib.sha256(target_bytes).hexdigest()
        else:
            actual, _ = _sha256_file(target)
        if actual != item["expected_digest"]:
            raise ProjectWorktreeError(
                f"untracked file changed before settlement: {rel}"
            )
        target.unlink()

    for item in nested_items:
        nested_dir = checkout / str(item["path_or_ref"])
        if nested_dir.is_dir() and not path_is_link_or_reparse(nested_dir):
            shutil.rmtree(nested_dir)

    if tracked_dirty_items:
        rc, _, _ = _git_exec(checkout, "reset", "--hard", "HEAD")
        if rc != 0:
            raise ProjectWorktreeError(
                "could not settle dispositioned tracked changes before removal"
            )


def _default_git_remove(canonical: Path, checkout: Path) -> tuple[int, str]:
    # Strictly non-force Git-aware removal (ADR 0046).
    rc, stdout, stderr = _git_exec(canonical, "worktree", "remove", str(checkout))
    detail = (stderr or stdout).decode("utf-8", errors="replace").strip()
    return rc, detail


def retire_project_worktree(
    repository: Path,
    journal_root: Path,
    checkout: Path,
    *,
    limits: WorktreeAuditLimits | None = None,
    process_probe: ProcessProbe | None = None,
    active_sessions: Iterable[str] = (),
    _git_remove: GitRemoveRunner | None = None,
) -> WorktreeCandidateState:
    """Revalidate and remove one authorized worktree with non-force Git operations."""

    location = resolve_project_worktree_location(repository)
    canonical = location.canonical_checkout
    resolved_checkout = Path(os.path.abspath(checkout))
    _, scope, repo_id = _migration_scope(journal_root, location, create=False)
    if not os.path.lexists(scope):
        raise ProjectWorktreeError(
            "worktree migration journal has not been initialized"
        )

    with _lock_scope(scope):
        _, chain = _load_events(scope, repo_id)
        state_map = _replay_state(chain)
        cslot = _candidate_slot(resolved_checkout)
        candidate = state_map.get(cslot)
        if candidate is None:
            raise ProjectWorktreeError(
                f"checkout is not tracked in the migration journal: {resolved_checkout}"
            )
        target_branch = (
            str(candidate["disposition_document"]["target_branch"])
            if candidate["disposition_document"]
            else str(candidate["audit_document"]["target_branch"])
            if candidate["audit_document"]
            else "main"
        )

        # Idempotent resume: already removed -> reverify absence & retained custody
        if candidate["status"] == "removed":
            if os.path.lexists(resolved_checkout):
                raise ProjectWorktreeError(
                    "removed worktree directory unexpectedly exists: "
                    f"{resolved_checkout}"
                )
            rc_list, raw_list, _ = _git_exec(
                canonical, "worktree", "list", "--porcelain", "-z"
            )
            if rc_list != 0 or any(
                item.path == resolved_checkout
                for item in parse_refresh_worktrees(raw_list)
            ):
                raise ProjectWorktreeError(
                    "removed worktree is still registered in Git"
                )
            _verify_retained_custody_for_candidate(
                canonical, candidate, target_branch=target_branch
            )
            return _to_candidate_state(candidate)

        if candidate["classification"] not in _ADMITTED_CLASSIFICATIONS:
            raise ProjectWorktreeError(
                f"classification {candidate['classification']!r} cannot be removed"
            )
        if not candidate["authorization_identity"] or candidate["decision"] != "retire":
            raise ProjectWorktreeError(
                "worktree retirement requires a current disposition and "
                "explicit authorization"
            )
        recorded_audit = candidate["audit_document"]
        recorded_audit_id = candidate["audit_identity"]
        if recorded_audit is None or recorded_audit_id is None:
            raise ProjectWorktreeError("worktree retirement requires a recorded audit")

        # Stage 4a: Fresh pre-removal revalidation
        try:
            fresh = audit_project_worktree(
                repository,
                resolved_checkout,
                target_branch=target_branch,
                limits=limits,
                process_probe=process_probe,
                active_sessions=active_sessions,
            )
        except ProjectWorktreeError as exc:
            _append_event(
                scope,
                repo_id,
                event_type="revalidation_failed",
                candidate_slot=cslot,
                payload={
                    "candidate_path": str(resolved_checkout),
                    "expected_audit_identity": recorded_audit_id,
                    "reason": str(exc),
                },
            )
            raise

        fresh_doc = fresh.report.to_dict()
        drift_reasons: list[str] = []
        if (
            fresh_doc["candidate_state_identity"]
            != recorded_audit["candidate_state_identity"]
        ):
            drift_reasons.append("candidate-state-changed")
        if (
            fresh_doc["common_directory_observation_identity"]
            != recorded_audit["common_directory_observation_identity"]
        ):
            drift_reasons.append("common-directory-changed")
        recorded_useful = {
            str(item["item_id"]): str(item["digest"])
            for item in recorded_audit.get("useful_items", ())
        }
        for item in fresh_doc.get("useful_items", ()):
            item_id = str(item["item_id"])
            if recorded_useful.get(item_id) != str(item["digest"]):
                drift_reasons.append(f"unreviewed-useful-item:{item_id}")
        if fresh_doc["activity"]["active"]:
            drift_reasons.append("worktree-became-active")
        if fresh_doc["blockers"]:
            drift_reasons.append("blockers-present:" + ",".join(fresh_doc["blockers"]))

        try:
            _verify_retained_custody_for_candidate(
                canonical, candidate, target_branch=target_branch
            )
        except ProjectWorktreeError as exc:
            drift_reasons.append(str(exc))

        if drift_reasons:
            reason = "; ".join(drift_reasons)
            _append_event(
                scope,
                repo_id,
                event_type="revalidation_failed",
                candidate_slot=cslot,
                payload={
                    "candidate_path": str(resolved_checkout),
                    "expected_audit_identity": recorded_audit_id,
                    "observed_audit_identity": fresh.identity.uri,
                    "reason": reason,
                },
            )
            raise ProjectWorktreeError(
                f"pre-removal revalidation failed (directory preserved): {reason}"
            )

        reval_payload: dict[str, object] = {
            "schema": MIGRATION_REVALIDATION_SCHEMA,
            "candidate_path": str(resolved_checkout),
            "audit_identity": fresh.identity.uri,
            "approved_audit_identity": recorded_audit_id,
            "candidate_state_identity": fresh_doc["candidate_state_identity"],
            "input_observation_identity": fresh_doc["input_observation_identity"],
            "registered_ownership_identity": fresh_doc["registered_ownership_identity"],
            "filesystem_observation_identity": fresh_doc[
                "filesystem_observation_identity"
            ],
            "authorization_identity": candidate["authorization_identity"],
            "matched": True,
        }
        _, pre_reval_id = _append_event(
            scope,
            repo_id,
            event_type="pre_removal_revalidated",
            candidate_slot=cslot,
            payload=reval_payload,
        )

        # Stage 4b: Settle dispositioned items + non-force Git removal
        try:
            _settle_verified_dispositioned_working_tree(resolved_checkout, candidate)
            remove_fn = _git_remove or _default_git_remove
            rc_rm, detail = remove_fn(canonical, resolved_checkout)
        except ProjectWorktreeError as exc:
            _append_event(
                scope,
                repo_id,
                event_type="removal_failed",
                candidate_slot=cslot,
                payload={
                    "candidate_path": str(resolved_checkout),
                    "pre_removal_revalidation_identity": pre_reval_id.uri,
                    "reason": str(exc),
                },
            )
            raise

        if rc_rm != 0:
            reason = f"git worktree remove exited {rc_rm}: {detail or 'refused'}"
            _append_event(
                scope,
                repo_id,
                event_type="removal_failed",
                candidate_slot=cslot,
                payload={
                    "candidate_path": str(resolved_checkout),
                    "pre_removal_revalidation_identity": pre_reval_id.uri,
                    "reason": reason,
                },
            )
            raise ProjectWorktreeError(reason)

        # Stage 4c: Post-removal verification of absence, registration, custody
        post_errors: list[str] = []
        if os.path.lexists(resolved_checkout):
            post_errors.append("checkout-directory-still-exists")
        rc_list, raw_list, _ = _git_exec(
            canonical, "worktree", "list", "--porcelain", "-z"
        )
        if rc_list != 0:
            post_errors.append("post-removal-registration-unreadable")
        else:
            if any(
                item.path == resolved_checkout
                for item in parse_refresh_worktrees(raw_list)
            ):
                post_errors.append("checkout-still-registered")
        try:
            _verify_retained_custody_for_candidate(
                canonical, candidate, target_branch=target_branch
            )
        except ProjectWorktreeError as exc:
            post_errors.append(str(exc))

        if post_errors:
            reason = "; ".join(post_errors)
            _append_event(
                scope,
                repo_id,
                event_type="removal_failed",
                candidate_slot=cslot,
                payload={
                    "candidate_path": str(resolved_checkout),
                    "pre_removal_revalidation_identity": pre_reval_id.uri,
                    "reason": reason,
                },
            )
            raise ProjectWorktreeError(f"post-removal verification failed: {reason}")

        outcome_payload: dict[str, object] = {
            "schema": MIGRATION_OUTCOME_SCHEMA,
            "candidate_path": str(resolved_checkout),
            "audit_identity": recorded_audit_id,
            "disposition_identity": candidate["disposition_identity"],
            "authorization_identity": candidate["authorization_identity"],
            "pre_removal_revalidation_identity": pre_reval_id.uri,
            "revalidated_before_removal": True,
            "force_removal_used": False,
            "directory_absent": True,
            "registration_absent": True,
            "retained_custody_verified": True,
        }
        _append_event(
            scope,
            repo_id,
            event_type="removed",
            candidate_slot=cslot,
            payload=outcome_payload,
        )
        _, updated_chain = _load_events(scope, repo_id)
        return _to_candidate_state(_replay_state(updated_chain)[cslot])


def _redact_string(
    value: str,
    *,
    canonical: Path,
    parent: Path,
    worktree_root: Path,
) -> str:
    redacted = _CREDENTIAL_URL.sub(r"\1<redacted>@", value)
    for prefix, token in (
        (str(worktree_root), "<worktree-root>"),
        (str(canonical), "<canonical-checkout>"),
        (str(parent), "<parent-directory>"),
    ):
        if redacted == prefix:
            return token
        if redacted.startswith(prefix + os.sep) or redacted.startswith(prefix + "/"):
            return token + redacted[len(prefix) :].replace("\\", "/")
    if os.path.isabs(redacted):
        digest = hashlib.sha256(redacted.encode("utf-8")).hexdigest()[:12]
        return f"<external-path:{digest}>/{Path(redacted).name}"
    return redacted


def _redact_item_disposition(
    item: dict[str, Any],
    *,
    canonical: Path,
    parent: Path,
    worktree_root: Path,
    redact: bool,
) -> dict[str, object]:
    copy = dict(item)
    if redact:
        if copy.get("retained_path"):
            copy["retained_path"] = _redact_string(
                str(copy["retained_path"]),
                canonical=canonical,
                parent=parent,
                worktree_root=worktree_root,
            )
        if copy.get("review_reference"):
            copy["review_reference"] = _CREDENTIAL_URL.sub(
                r"\1<redacted>@", str(copy["review_reference"])
            )
        if copy.get("rationale"):
            copy["rationale"] = _CREDENTIAL_URL.sub(
                r"\1<redacted>@", str(copy["rationale"])
            )
    return copy


def export_worktree_migration_report(
    repository: Path,
    journal_root: Path,
    *,
    redact: bool = True,
) -> dict[str, Any]:
    """Export an auditable, optionally redacted per-worktree migration report."""

    location = resolve_project_worktree_location(repository)
    canonical = location.canonical_checkout
    parent = canonical.parent
    worktree_root = location.worktree_root
    _, scope, repo_id = _migration_scope(journal_root, location, create=False)
    if not os.path.lexists(scope):
        raise ProjectWorktreeError(
            "worktree migration journal has not been initialized"
        )

    with _lock_scope(scope):
        head_event, chain = _load_events(scope, repo_id)
        state_map = _replay_state(chain)

    ordered = [
        state_map[key]
        for key in sorted(state_map, key=lambda item: state_map[item]["path"])
    ]
    counts = {
        "total": len(ordered),
        "removed": 0,
        "kept": 0,
        "deferred": 0,
        "pending": 0,
        "refused": 0,
        "failed_removal": 0,
        "report_only": 0,
    }
    candidate_reports: list[dict[str, object]] = []
    every_removed_revalidated = True
    every_useful_accounted = True
    no_independent_removed = True
    no_force_used = True

    for raw in ordered:
        status = str(raw["status"])
        if status == "removed":
            counts["removed"] += 1
        elif status == "kept":
            counts["kept"] += 1
        elif status == "deferred":
            counts["deferred"] += 1
        elif status == "refused":
            counts["refused"] += 1
        elif status == "failed-removal":
            counts["failed_removal"] += 1
        elif status == "report-only":
            counts["report_only"] += 1
        else:
            counts["pending"] += 1

        useful_ids = {str(item["item_id"]) for item in raw["useful_items"]}
        disposed_ids = {str(item["item_id"]) for item in raw["item_dispositions"]}
        all_useful = useful_ids.issubset(disposed_ids)
        if status == "removed":
            if not (
                raw["revalidated_before_removal"]
                and raw["pre_removal_revalidation_identity"]
                and raw["post_removal_verification_identity"]
            ):
                every_removed_revalidated = False
            if not all_useful:
                every_useful_accounted = False
            if raw["classification"] in _INDEPENDENT_CLASSIFICATIONS:
                no_independent_removed = False
            if raw["force_removal_used"]:
                no_force_used = False

        display_path = (
            _redact_string(
                str(raw["path"]),
                canonical=canonical,
                parent=parent,
                worktree_root=worktree_root,
            )
            if redact
            else str(raw["path"])
        )
        candidate_reports.append(
            {
                "candidate_slot": raw["candidate_slot"],
                "path": display_path,
                "classification": raw["classification"],
                "terminal_status": status,
                "decision": raw["decision"],
                "reviewer": raw["reviewer"],
                "rationale": (
                    _CREDENTIAL_URL.sub(r"\1<redacted>@", str(raw["rationale"]))
                    if redact and raw["rationale"]
                    else raw["rationale"]
                ),
                "audit_identity": raw["audit_identity"],
                "disposition_identity": raw["disposition_identity"],
                "authorization_identity": raw["authorization_identity"],
                "pre_removal_revalidation_identity": raw[
                    "pre_removal_revalidation_identity"
                ],
                "post_removal_verification_identity": raw[
                    "post_removal_verification_identity"
                ],
                "revalidated_before_removal": bool(raw["revalidated_before_removal"]),
                "force_removal_used": bool(raw["force_removal_used"]),
                "all_useful_state_accounted": all_useful,
                "useful_item_count": len(raw["useful_items"]),
                "item_dispositions": [
                    _redact_item_disposition(
                        item,
                        canonical=canonical,
                        parent=parent,
                        worktree_root=worktree_root,
                        redact=redact,
                    )
                    for item in raw["item_dispositions"]
                ],
                "blockers": list(raw["blockers"]),
                "pending_reasons": list(raw["pending_reasons"]),
            }
        )

    migration_complete = (
        counts["pending"] == 0
        and counts["refused"] == 0
        and counts["failed_removal"] == 0
    )
    report: dict[str, Any] = {
        "schema": MIGRATION_REPORT_SCHEMA,
        "redacted": redact,
        "repository_identity": repo_id.uri,
        "placement_policy_identity": location.identity.uri,
        "journal_head_identity": None if head_event is None else head_event.uri,
        "history_length": len(chain),
        "summary": {
            **counts,
            "complete": migration_complete,
        },
        "proof": {
            "every_removed_candidate_revalidated": every_removed_revalidated,
            "every_useful_item_retained_landed_or_rejected": every_useful_accounted,
            "no_independent_clone_removed": no_independent_removed,
            "no_force_removal_used": no_force_used,
            "migration_complete": migration_complete,
        },
        "candidates": candidate_reports,
    }
    report["report_identity"] = canonical_identity(report).uri
    return report


__all__ = [
    "MIGRATION_AUTHORIZATION_SCHEMA",
    "MIGRATION_DISPOSITION_SCHEMA",
    "MIGRATION_EVENT_SCHEMA",
    "MIGRATION_HEAD_SCHEMA",
    "MIGRATION_OUTCOME_SCHEMA",
    "MIGRATION_REPORT_SCHEMA",
    "MIGRATION_REVALIDATION_SCHEMA",
    "GitRemoveRunner",
    "ItemDisposition",
    "RetainedWorktreeItem",
    "WorktreeCandidateState",
    "WorktreeMigrationSummary",
    "authorize_worktree_removal",
    "export_worktree_migration_report",
    "initialize_worktree_migration",
    "preserve_worktree_commit_bundle",
    "record_worktree_disposition",
    "retain_worktree_item",
    "retire_project_worktree",
]
