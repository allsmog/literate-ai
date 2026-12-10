"""Complete bounded semantic audit for Git worktrees under ADR 0046.

Builds on top of ``capture_worktree_audit_inputs`` (which retains raw source/Git
custody without running content filters) and adds semantic commit ancestry,
patch-equivalence, working-tree/index/untracked/ignored classification,
submodule and nested-repository inspection, and active process/session custody.
Audit alone never mutates checkouts and never authorizes retirement.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from literate_ai._filesystem import require_safe_directory
from literate_ai.adapters.builders._process import BuildError, run_bounded_process
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.projects import discover_project

from .project_worktree_audit_inputs import (
    PreparedWorktreeAuditInputs,
    WorktreeAuditLimits,
    capture_worktree_audit_inputs,
)
from .project_worktrees import ProjectWorktreeError, resolve_project_worktree_location
from .repository_orchestration import _read_document

WORKTREE_AUDIT_SCHEMA = "literate-ai/project-worktree-audit@1"
_MAX_REFLOG_COMMITS = 128
_MAX_STASH_ENTRIES = 64
_MAX_PROC_PIDS = 4096
_MAX_PROC_FDS = 256
_PROC_SCAN_SECONDS = 5.0
_LOCK_REASON_MAX_BYTES = 4096
_EVIDENCE_MARKERS = (
    "verification/",
    "reports/",
    "_build/",
    "receipt",
    "evidence",
    ".litai",
)


@dataclass(frozen=True, slots=True)
class ActivityProbeResult:
    mechanism: str
    active_pids: tuple[int, ...] = ()
    details: tuple[str, ...] = ()
    unavailable_reason: str | None = None


ProcessProbe = Callable[[Path], ActivityProbeResult]


@dataclass(frozen=True, slots=True)
class WorktreeUsefulItem:
    item_id: str
    kind: str
    path_or_ref: str
    digest: str
    description: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class SubmoduleAuditRecord:
    path: str
    gitlink_commit: str
    initialized: bool
    head_commit: str | None
    commit_matches_gitlink: bool
    dirty: bool
    staged_count: int
    modified_count: int
    untracked_count: int
    ignored_count: int
    state_identity: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class WorktreeAuditReport:
    schema: str
    repository: str
    canonical_checkout: str
    candidate_path: str
    classification: str
    target_branch: str
    target_revision: str
    input_observation_identity: dict[str, object]
    registered_ownership_identity: dict[str, object]
    common_directory_observation_identity: dict[str, object]
    filesystem_observation_identity: dict[str, object]
    candidate_state_identity: dict[str, object]
    git_state: dict[str, object]
    working_tree: dict[str, object]
    submodules: tuple[SubmoduleAuditRecord, ...]
    nested_repositories: tuple[dict[str, object], ...]
    activity: dict[str, object]
    useful_items: tuple[WorktreeUsefulItem, ...]
    blockers: tuple[str, ...]
    proposed_disposition: str
    audit_complete: bool
    retirement_authorized: bool

    @property
    def identity(self) -> ContentIdentity:
        return canonical_identity(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "repository": self.repository,
            "canonical_checkout": self.canonical_checkout,
            "candidate_path": self.candidate_path,
            "classification": self.classification,
            "target_branch": self.target_branch,
            "target_revision": self.target_revision,
            "input_observation_identity": self.input_observation_identity,
            "registered_ownership_identity": self.registered_ownership_identity,
            "common_directory_observation_identity": (
                self.common_directory_observation_identity
            ),
            "filesystem_observation_identity": self.filesystem_observation_identity,
            "candidate_state_identity": self.candidate_state_identity,
            "git_state": self.git_state,
            "working_tree": self.working_tree,
            "submodules": [item.to_dict() for item in self.submodules],
            "nested_repositories": list(self.nested_repositories),
            "activity": self.activity,
            "useful_items": [item.to_dict() for item in self.useful_items],
            "blockers": list(self.blockers),
            "proposed_disposition": self.proposed_disposition,
            "audit_complete": self.audit_complete,
            "retirement_authorized": self.retirement_authorized,
        }


@dataclass(frozen=True, slots=True)
class PreparedWorktreeAudit:
    prepared_inputs: PreparedWorktreeAuditInputs
    report: WorktreeAuditReport

    @property
    def identity(self) -> ContentIdentity:
        return self.report.identity

    @property
    def canonical_bytes(self) -> bytes:
        return canonical_json_bytes(self.report.to_dict())


def _git_raw(
    root: Path,
    *arguments: str,
    timeout_seconds: float = 30.0,
) -> tuple[int, bytes]:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    environment.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_OPTIONAL_LOCKS="0",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
    )
    try:
        completed = run_bounded_process(
            (
                "git",
                "--no-pager",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.autocrlf=false",
                *arguments,
            ),
            cwd=root,
            environment=environment,
            timeout_seconds=timeout_seconds,
            stdout_limit_bytes=8 * 1024 * 1024,
            stderr_limit_bytes=64 * 1024,
            error_prefix="worktree.audit.git",
        )
    except BuildError as exc:
        raise ProjectWorktreeError(
            f"bounded Git audit command failed ({exc.code})"
        ) from exc
    return completed.returncode, completed.stdout


def _git_ok(root: Path, *arguments: str, timeout_seconds: float = 30.0) -> bytes:
    code, stdout = _git_raw(root, *arguments, timeout_seconds=timeout_seconds)
    if code != 0:
        raise ProjectWorktreeError(
            f"Git audit command failed: git {' '.join(arguments[:3])}"
        )
    return stdout


def _resolve_target_branch(canonical: Path, explicit: str | None) -> tuple[str, str]:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    else:
        project = discover_project(canonical)
        policy = (
            getattr(project.definition, "repository_policy", None)
            if project is not None
            else None
        )
        configured = getattr(policy, "default_branch", None)
        if isinstance(configured, str) and configured:
            candidates.append(configured)
        rc, sym = _git_raw(canonical, "symbolic-ref", "--quiet", "--short", "HEAD")
        if rc == 0 and sym.strip():
            candidates.append(sym.decode("utf-8").strip())
        candidates.extend(("main", "master", "HEAD"))

    for name in candidates:
        for ref in (f"refs/heads/{name}", name):
            rc, out = _git_raw(canonical, "rev-parse", "--verify", f"{ref}^{{commit}}")
            if rc == 0 and out.strip():
                return name, out.decode("ascii").strip()
    raise ProjectWorktreeError("could not resolve target branch revision for audit")


def _parse_index_entries(
    wire: bytes,
) -> tuple[dict[str, tuple[str, str]], list[dict[str, str]]]:
    entries: dict[str, tuple[str, str]] = {}
    conflicts: list[dict[str, str]] = []
    if not wire:
        return entries, conflicts
    for record in wire.split(b"\0"):
        if not record:
            continue
        meta, sep, path_bytes = record.partition(b"\t")
        if not sep:
            continue
        parts = meta.split(b" ")
        if len(parts) != 3:
            continue
        mode = parts[0].decode("ascii")
        oid = parts[1].decode("ascii")
        stage = parts[2].decode("ascii")
        path = path_bytes.decode("utf-8")
        if stage == "0":
            entries[path] = (mode, oid)
        else:
            conflicts.append({"path": path, "stage": stage, "mode": mode, "oid": oid})
    return entries, conflicts


def _parse_index_flags(wire: bytes) -> tuple[list[str], list[str]]:
    assume_unchanged: list[str] = []
    skip_worktree: list[str] = []
    if not wire:
        return assume_unchanged, skip_worktree
    for record in wire.split(b"\0"):
        if len(record) < 2 or record[1:2] != b" ":
            continue
        tag = chr(record[0])
        path = record[2:].decode("utf-8")
        if tag == "S":
            skip_worktree.append(path)
        elif tag.islower():
            assume_unchanged.append(path)
    return sorted(assume_unchanged), sorted(skip_worktree)


def _parse_staged_changes(wire: bytes) -> list[dict[str, str]]:
    if not wire:
        return []
    tokens = wire.split(b"\0")
    results: list[dict[str, str]] = []
    index = 0
    while index < len(tokens):
        header = tokens[index]
        if not header:
            index += 1
            continue
        if not header.startswith(b":") or index + 1 >= len(tokens):
            raise ProjectWorktreeError("staged diff-index wire format is invalid")
        fields = header[1:].decode("ascii").split(" ")
        if len(fields) != 5:
            raise ProjectWorktreeError("staged diff-index metadata is malformed")
        old_mode, new_mode, old_oid, new_oid, status = fields
        path = tokens[index + 1].decode("utf-8")
        index += 2
        if status.startswith(("R", "C")) and index < len(tokens):
            path = tokens[index].decode("utf-8")
            index += 1
        results.append(
            {
                "path": path,
                "status": status,
                "old_mode": old_mode,
                "new_mode": new_mode,
                "old_oid": old_oid,
                "new_oid": new_oid,
            }
        )
    return sorted(results, key=lambda item: item["path"])


def _git_blob_oid_from_bytes(payload: bytes, object_format: str) -> str:
    hasher = hashlib.sha256() if object_format == "sha256" else hashlib.sha1()
    hasher.update(f"blob {len(payload)}\0".encode("ascii"))
    hasher.update(payload)
    return hasher.hexdigest()


def _git_blob_oid_from_file(
    path: Path, object_format: str, maximum_bytes: int
) -> tuple[str, int]:
    hasher = hashlib.sha256() if object_format == "sha256" else hashlib.sha1()
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    descriptor = os.open(path, flags)
    try:
        st = os.fstat(descriptor)
        if not stat.S_ISREG(st.st_mode):
            raise ProjectWorktreeError(f"tracked path is not a regular file: {path}")
        if st.st_size > maximum_bytes:
            raise ProjectWorktreeError("worktree audit per-file byte limit exceeded")
        hasher.update(f"blob {st.st_size}\0".encode("ascii"))
        total = 0
        while True:
            chunk = os.read(descriptor, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > maximum_bytes:
                raise ProjectWorktreeError(
                    "worktree audit per-file byte limit exceeded"
                )
            hasher.update(chunk)
        if total != st.st_size:
            raise ProjectWorktreeError("tracked file size changed during audit")
        return hasher.hexdigest(), total
    finally:
        os.close(descriptor)


def _filemode_enabled(checkout: Path) -> bool:
    if os.name == "nt":
        return False
    rc, out = _git_raw(checkout, "config", "--bool", "--get", "core.filemode")
    if rc == 0:
        return out.strip().lower() == b"true"
    return True


def _parse_nul_paths(wire: bytes) -> set[str]:
    return {entry.decode("utf-8") for entry in wire.split(b"\0") if entry}


def _is_evidence_path(relative: str) -> bool:
    lowered = relative.casefold()
    return any(marker in lowered for marker in _EVIDENCE_MARKERS)


def _audit_submodule(
    checkout: Path,
    relative: str,
    gitlink_commit: str,
) -> SubmoduleAuditRecord:
    sub_dir = checkout / relative
    initialized = sub_dir.is_dir() and os.path.lexists(sub_dir / ".git")
    if not initialized:
        state_payload = {
            "path": relative,
            "gitlink_commit": gitlink_commit,
            "initialized": False,
        }
        return SubmoduleAuditRecord(
            path=relative,
            gitlink_commit=gitlink_commit,
            initialized=False,
            head_commit=None,
            commit_matches_gitlink=True,
            dirty=False,
            staged_count=0,
            modified_count=0,
            untracked_count=0,
            ignored_count=0,
            state_identity=canonical_identity(state_payload).uri,
        )
    require_safe_directory(sub_dir)
    rc_head, out_head = _git_raw(sub_dir, "rev-parse", "--verify", "HEAD^{commit}")
    head_commit = (
        out_head.decode("ascii").strip() if rc_head == 0 and out_head.strip() else None
    )
    commit_matches = head_commit == gitlink_commit
    _, staged_raw = _git_raw(
        sub_dir,
        "diff-index",
        "--cached",
        "--raw",
        "-z",
        "--no-ext-diff",
        "--no-textconv",
        "HEAD",
        "--",
    )
    _, mod_raw = _git_raw(
        sub_dir,
        "diff-files",
        "--raw",
        "-z",
        "--no-ext-diff",
        "--no-textconv",
    )
    _, untracked_raw = _git_raw(
        sub_dir, "ls-files", "--others", "--exclude-standard", "-z"
    )
    _, ignored_raw = _git_raw(
        sub_dir, "ls-files", "--others", "--ignored", "--exclude-standard", "-z"
    )
    staged_count = len(_parse_staged_changes(staged_raw))
    modified_count = len(_parse_staged_changes(mod_raw))
    untracked_count = len(_parse_nul_paths(untracked_raw))
    ignored_count = len(_parse_nul_paths(ignored_raw))
    dirty = (
        not commit_matches
        or staged_count > 0
        or modified_count > 0
        or untracked_count > 0
        or ignored_count > 0
    )
    state_payload = {
        "path": relative,
        "gitlink_commit": gitlink_commit,
        "initialized": True,
        "head_commit": head_commit,
        "commit_matches_gitlink": commit_matches,
        "staged_count": staged_count,
        "modified_count": modified_count,
        "untracked_count": untracked_count,
        "ignored_count": ignored_count,
    }
    return SubmoduleAuditRecord(
        path=relative,
        gitlink_commit=gitlink_commit,
        initialized=True,
        head_commit=head_commit,
        commit_matches_gitlink=commit_matches,
        dirty=dirty,
        staged_count=staged_count,
        modified_count=modified_count,
        untracked_count=untracked_count,
        ignored_count=ignored_count,
        state_identity=canonical_identity(state_payload).uri,
    )


def _audit_nested_repository(checkout: Path, relative_git: str) -> dict[str, object]:
    repo_rel = relative_git[:-5] if relative_git.endswith("/.git") else relative_git
    repo_dir = checkout / repo_rel
    head_commit: str | None = None
    dirty = True
    if repo_dir.is_dir():
        rc_head, out_head = _git_raw(repo_dir, "rev-parse", "--verify", "HEAD^{commit}")
        if rc_head == 0 and out_head.strip():
            head_commit = out_head.decode("ascii").strip()
        rc_status, out_status = _git_raw(
            repo_dir, "status", "--porcelain=v1", "--ignored"
        )
        dirty = rc_status != 0 or bool(out_status.strip())
    payload: dict[str, object] = {
        "path": repo_rel,
        "git_dir": relative_git,
        "head_commit": head_commit,
        "dirty": dirty,
    }
    payload["state_identity"] = canonical_identity(payload).uri
    return payload


def _default_process_probe(checkout: Path) -> ActivityProbeResult:
    resolved_checkout = checkout.resolve()
    if sys.platform.startswith("linux"):
        proc_root = os.path.join(os.sep, "proc")
        if os.path.isdir(proc_root):
            my_pid = os.getpid()
            my_uid = os.getuid()
            deadline = time.monotonic() + _PROC_SCAN_SECONDS
            active: list[int] = []
            details: list[str] = []
            scanned = 0
            try:
                with os.scandir(proc_root) as entries:
                    for entry in entries:
                        if time.monotonic() >= deadline or scanned >= _MAX_PROC_PIDS:
                            break
                        if not entry.name.isdigit():
                            continue
                        pid = int(entry.name)
                        if pid == my_pid:
                            continue
                        scanned += 1
                        try:
                            if entry.stat(follow_symlinks=False).st_uid != my_uid:
                                continue
                        except OSError:
                            continue
                        matched = False
                        try:
                            cwd_target = Path(
                                os.readlink(os.path.join(entry.path, "cwd"))
                            )
                            if cwd_target.is_relative_to(resolved_checkout):
                                active.append(pid)
                                details.append(f"pid {pid} cwd inside checkout")
                                matched = True
                        except OSError:
                            pass
                        if matched:
                            continue
                        fd_dir = os.path.join(entry.path, "fd")
                        try:
                            with os.scandir(fd_dir) as fds:
                                for idx, fd_entry in enumerate(fds):
                                    if idx >= _MAX_PROC_FDS:
                                        break
                                    try:
                                        target = Path(os.readlink(fd_entry.path))
                                    except OSError:
                                        continue
                                    if target.is_relative_to(resolved_checkout):
                                        active.append(pid)
                                        details.append(
                                            f"pid {pid} holds open file inside checkout"
                                        )
                                        break
                        except OSError:
                            continue
            except OSError as exc:
                return ActivityProbeResult(
                    mechanism="linux-proc",
                    unavailable_reason=f"proc scan failed: {exc}",
                )
            return ActivityProbeResult(
                mechanism="linux-proc",
                active_pids=tuple(sorted(set(active))),
                details=tuple(details),
            )
    return ActivityProbeResult(mechanism="git-and-session-custody")


def _read_lock_reason(checkout: Path, locked: bool) -> str | None:
    if not locked:
        return None
    rc, out = _git_raw(checkout, "rev-parse", "--absolute-git-dir")
    if rc != 0 or not out.strip():
        return None
    lock_file = Path(out.decode("utf-8").strip()) / "locked"
    if not os.path.lexists(lock_file):
        return None
    try:
        raw = _read_document(
            lock_file,
            label="worktree lock reason",
            maximum_bytes=_LOCK_REASON_MAX_BYTES,
        )
    except Exception:
        return None
    return raw.decode("utf-8", errors="replace").strip()


def _inspect_per_worktree_refs(checkout: Path) -> list[dict[str, str]]:
    rc, out = _git_raw(checkout, "rev-parse", "--absolute-git-dir")
    if rc != 0 or not out.strip():
        return []
    admin = Path(out.decode("utf-8").strip())
    refs_dir = admin / "refs"
    results: list[dict[str, str]] = []
    if not refs_dir.is_dir():
        return results
    for prefix in ("refs/worktree/", "refs/bisect/", "refs/rewritten/"):
        rc_refs, raw = _git_raw(
            checkout, "for-each-ref", "--format=%(refname) %(objectname)", prefix
        )
        if rc_refs != 0:
            continue
        for line in raw.decode("utf-8", errors="replace").splitlines():
            name, sep, oid = line.partition(" ")
            if sep and name and oid:
                results.append({"ref": name, "oid": oid})
    return sorted(results, key=lambda item: item["ref"])


def _inspect_stashes(canonical: Path, references_wire: bytes) -> list[dict[str, str]]:
    if b"refs/stash " not in references_wire:
        return []
    rc, out = _git_raw(
        canonical,
        "log",
        "-g",
        "-n",
        str(_MAX_STASH_ENTRIES),
        "--format=%H\t%gd\t%s",
        "refs/stash",
    )
    if rc != 0:
        return []
    stashes: list[dict[str, str]] = []
    for line in out.decode("utf-8", errors="replace").splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3:
            stashes.append({"oid": parts[0], "selector": parts[1], "subject": parts[2]})
    return stashes


def _inspect_reflog_unmerged(
    canonical: Path,
    checkout: Path,
    *,
    head_commit: str,
    target_revision: str,
    ahead_set: set[str],
    own_branch: str | None,
) -> list[str]:
    rc, out = _git_raw(
        checkout, "log", "-g", "-n", str(_MAX_REFLOG_COMMITS), "--format=%H", "HEAD"
    )
    if rc != 0:
        return []
    seen: set[str] = {head_commit, target_revision, *ahead_set}
    rc_branches, branches_raw = _git_raw(
        canonical, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads"
    )
    other_branch_tips: list[str] = []
    if rc_branches == 0:
        for line in branches_raw.decode("utf-8", errors="replace").splitlines():
            ref, sep, oid = line.partition(" ")
            if sep and ref != own_branch:
                other_branch_tips.append(oid)
    unmerged: list[str] = []
    for raw_oid in out.decode("ascii", errors="replace").splitlines():
        oid = raw_oid.strip()
        if not oid or oid in seen:
            continue
        seen.add(oid)
        rc_type, obj_type = _git_raw(canonical, "cat-file", "-t", oid)
        if rc_type != 0 or obj_type.strip() != b"commit":
            continue
        rc_anc, _ = _git_raw(
            canonical, "merge-base", "--is-ancestor", oid, target_revision
        )
        if rc_anc == 0:
            continue
        if any(
            _git_raw(canonical, "merge-base", "--is-ancestor", oid, tip)[0] == 0
            for tip in other_branch_tips
        ):
            continue
        # Check patch equivalence against target_revision
        rc_cherry, cherry_out = _git_raw(canonical, "cherry", target_revision, oid)
        if rc_cherry == 0:
            plus_lines = [
                line.split(" ", 1)[1]
                for line in cherry_out.decode("ascii", errors="replace").splitlines()
                if line.startswith("+ ")
            ]
            if not plus_lines:
                continue
        unmerged.append(oid)
    return sorted(unmerged)


def audit_project_worktree(
    repository: Path,
    checkout: Path,
    *,
    target_branch: str | None = None,
    limits: WorktreeAuditLimits | None = None,
    process_probe: ProcessProbe | None = None,
    active_sessions: Iterable[str] = (),
) -> PreparedWorktreeAudit:
    """Perform a complete, double-observed, filter-free semantic audit of a worktree."""

    effective_limits = WorktreeAuditLimits() if limits is None else limits
    prepared = capture_worktree_audit_inputs(
        repository, checkout, limits=effective_limits
    )
    raw_doc = json.loads(prepared.canonical_bytes)
    location = resolve_project_worktree_location(repository)
    canonical = location.canonical_checkout
    resolved_checkout = prepared.checkout
    registered_state = raw_doc["registered_state"]
    classification = str(registered_state["classification"])
    git_obs = raw_doc["git_observations"]

    target_name, target_rev = _resolve_target_branch(canonical, target_branch)
    object_format = (
        base64.b64decode(git_obs["object_format"]["wire_base64"])
        .decode("ascii")
        .strip()
    )
    head_commit = (
        base64.b64decode(git_obs["head"]["wire_base64"]).decode("ascii").strip()
    )
    branch_ref = registered_state.get("registered_reference")
    detached = branch_ref is None
    locked = bool(registered_state.get("locked"))
    prunable = bool(registered_state.get("prunable"))
    lock_reason = _read_lock_reason(resolved_checkout, locked)

    # 1. History: ancestry, ahead commits, patch equivalence, reflog, stashes, refs
    rc_anc, _ = _git_raw(
        canonical, "merge-base", "--is-ancestor", head_commit, target_rev
    )
    is_ancestor = rc_anc == 0
    ahead_commits: list[str] = []
    patch_equivalent_commits: list[str] = []
    unmerged_commits: list[str] = []
    if not is_ancestor:
        ahead_raw = _git_ok(
            canonical, "rev-list", "--reverse", f"{target_rev}..{head_commit}"
        )
        ahead_commits = [
            line.strip()
            for line in ahead_raw.decode("ascii").splitlines()
            if line.strip()
        ]
        cherry_raw = _git_ok(canonical, "cherry", target_rev, head_commit)
        for line in cherry_raw.decode("ascii").splitlines():
            if line.startswith("- "):
                patch_equivalent_commits.append(line[2:].strip())
            elif line.startswith("+ "):
                unmerged_commits.append(line[2:].strip())

    reflog_unmerged = _inspect_reflog_unmerged(
        canonical,
        resolved_checkout,
        head_commit=head_commit,
        target_revision=target_rev,
        ahead_set=set(ahead_commits),
        own_branch=branch_ref if isinstance(branch_ref, str) else None,
    )
    references_wire = base64.b64decode(git_obs["references"]["wire_base64"])
    stash_entries = _inspect_stashes(canonical, references_wire)
    per_worktree_refs = _inspect_per_worktree_refs(resolved_checkout)
    active_git_operations = tuple(
        f"{item['name']}" for item in git_obs.get("observed_operation_markers", ())
    )

    # 2. Index & working tree (zero content filters!)
    index_entries, index_conflicts = _parse_index_entries(
        base64.b64decode(git_obs["index_entries"]["wire_base64"])
    )
    assume_unchanged, skip_worktree = _parse_index_flags(
        base64.b64decode(git_obs["index_flags"]["wire_base64"])
    )
    staged_files = _parse_staged_changes(
        base64.b64decode(git_obs["staged_changes"]["wire_base64"])
    )
    for conflict in index_conflicts:
        staged_files.append(
            {
                "path": conflict["path"],
                "status": f"U{conflict['stage']}",
                "old_mode": conflict["mode"],
                "new_mode": conflict["mode"],
                "old_oid": conflict["oid"],
                "new_oid": conflict["oid"],
            }
        )
    staged_files.sort(key=lambda item: (item["path"], item["status"]))

    source_map = {entry["path"]: entry for entry in raw_doc["source"]}
    gitlink_entries = {
        path: oid for path, (mode, oid) in index_entries.items() if mode == "160000"
    }
    tracked_files = {
        path: (mode, oid)
        for path, (mode, oid) in index_entries.items()
        if mode != "160000"
    }

    check_filemode = _filemode_enabled(resolved_checkout)
    modified_files: list[dict[str, object]] = []
    for rel_path, (index_mode, index_oid) in sorted(tracked_files.items()):
        source_entry = source_map.get(rel_path)
        if source_entry is None:
            modified_files.append(
                {
                    "path": rel_path,
                    "status": "D",
                    "index_mode": index_mode,
                    "index_oid": index_oid,
                    "working_oid": None,
                    "content_identity": f"deleted:{index_oid}",
                }
            )
            continue
        kind = source_entry.get("kind")
        if index_mode == "120000":
            if kind != "symlink":
                modified_files.append(
                    {
                        "path": rel_path,
                        "status": "T",
                        "index_mode": index_mode,
                        "index_oid": index_oid,
                        "working_oid": None,
                        "content_identity": str(
                            source_entry.get("content_identity", "type-changed")
                        ),
                    }
                )
            else:
                target_bytes = base64.b64decode(source_entry["target_base64"])
                working_oid = _git_blob_oid_from_bytes(target_bytes, object_format)
                if working_oid != index_oid:
                    modified_files.append(
                        {
                            "path": rel_path,
                            "status": "M",
                            "index_mode": index_mode,
                            "index_oid": index_oid,
                            "working_oid": working_oid,
                            "content_identity": "sha256:"
                            + hashlib.sha256(target_bytes).hexdigest(),
                        }
                    )
        elif kind != "file":
            modified_files.append(
                {
                    "path": rel_path,
                    "status": "T",
                    "index_mode": index_mode,
                    "index_oid": index_oid,
                    "working_oid": None,
                    "content_identity": canonical_identity(source_entry).uri,
                }
            )
        else:
            working_oid, _ = _git_blob_oid_from_file(
                resolved_checkout / rel_path,
                object_format,
                effective_limits.maximum_file_bytes,
            )
            mode_changed = False
            if check_filemode:
                sig_mode = int(source_entry["signature"][2])
                is_exec = bool(sig_mode & 0o111)
                expected_exec = index_mode == "100755"
                mode_changed = is_exec != expected_exec
            if working_oid != index_oid or mode_changed:
                modified_files.append(
                    {
                        "path": rel_path,
                        "status": "M",
                        "index_mode": index_mode,
                        "index_oid": index_oid,
                        "working_oid": working_oid,
                        "content_identity": str(source_entry["content_identity"]),
                    }
                )

    # Untracked and ignored files (filter-free)
    untracked_set = _parse_nul_paths(
        _git_ok(resolved_checkout, "ls-files", "--others", "--exclude-standard", "-z")
    )
    ignored_set = _parse_nul_paths(
        _git_ok(
            resolved_checkout,
            "ls-files",
            "--others",
            "--ignored",
            "--exclude-standard",
            "-z",
        )
    )

    nested_prefixes = tuple(
        sorted(
            {
                *gitlink_entries.keys(),
                *(
                    finding["path"][:-5]
                    for finding in raw_doc.get("pending_findings", ())
                    if finding.get("code") == "nested-repository-audit-required"
                    and str(finding.get("path", "")).endswith("/.git")
                ),
            }
        )
    )

    def _inside_nested(path: str) -> bool:
        return any(
            path == prefix or path.startswith(prefix + "/")
            for prefix in nested_prefixes
        )

    untracked_files: list[dict[str, object]] = []
    ignored_files: list[dict[str, object]] = []
    symlinks: list[dict[str, object]] = []
    special_files: list[dict[str, object]] = []
    reparse_entries: list[dict[str, object]] = []

    for rel_path, entry in sorted(source_map.items()):
        if rel_path == ".git" or _inside_nested(rel_path):
            continue
        kind = entry.get("kind")
        if kind == "directory":
            continue
        if kind == "unsupported-special-file":
            special_files.append({"path": rel_path, "kind": kind})
            continue
        if kind == "unsupported-reparse":
            reparse_entries.append({"path": rel_path, "kind": kind})
            continue
        if kind == "symlink":
            target_bytes = base64.b64decode(entry["target_base64"])
            digest = "sha256:" + hashlib.sha256(target_bytes).hexdigest()
            symlinks.append(
                {
                    "path": rel_path,
                    "target_base64": entry["target_base64"],
                    "content_identity": digest,
                }
            )
            file_record = {
                "path": rel_path,
                "kind": "symlink",
                "bytes": len(target_bytes),
                "content_identity": digest,
            }
        else:
            file_record = {
                "path": rel_path,
                "kind": "file",
                "bytes": int(entry["bytes"]),
                "content_identity": str(entry["content_identity"]),
            }
        if rel_path in tracked_files:
            continue
        if rel_path in ignored_set and rel_path not in untracked_set:
            ignored_files.append(file_record)
        else:
            untracked_files.append(file_record)

    # Also catch ignored files inside ignored directories; source_map walks all
    # directories recursively and `ls-files --others --ignored --exclude-standard`
    # lists every ignored file individually.
    retained_evidence_paths = sorted(
        {
            *(item["path"] for item in staged_files if _is_evidence_path(item["path"])),
            *(
                str(item["path"])
                for item in modified_files
                if _is_evidence_path(str(item["path"]))
            ),
            *(
                str(item["path"])
                for item in untracked_files
                if _is_evidence_path(str(item["path"]))
            ),
            *(
                str(item["path"])
                for item in ignored_files
                if _is_evidence_path(str(item["path"]))
            ),
        }
    )

    # 3. Submodules and nested repositories
    submodules = tuple(
        _audit_submodule(resolved_checkout, sub_path, oid)
        for sub_path, oid in sorted(gitlink_entries.items())
    )
    nested_repositories = tuple(
        _audit_nested_repository(resolved_checkout, str(finding["path"]))
        for finding in sorted(
            raw_doc.get("pending_findings", ()), key=lambda f: str(f.get("path", ""))
        )
        if finding.get("code") == "nested-repository-audit-required"
        and str(finding.get("path", "")).removesuffix("/.git") not in gitlink_entries
    )

    # 4. Activity & session custody
    probe_result = (process_probe or _default_process_probe)(resolved_checkout)
    session_list = tuple(
        sorted({str(s).strip() for s in active_sessions if str(s).strip()})
    )
    try:
        cwd_inside = Path.cwd().resolve().is_relative_to(resolved_checkout)
    except OSError:
        cwd_inside = False
    reservation_active = False
    reservations_dir = location.worktree_root / ".reservations"
    if (
        resolved_checkout.parent == location.worktree_root
        and reservations_dir.is_dir()
        and os.path.lexists(reservations_dir / resolved_checkout.name)
    ):
        reservation_active = True

    activity_reasons: list[str] = []
    if locked:
        activity_reasons.append("locked-worktree")
    if active_git_operations:
        activity_reasons.append("active-git-operation")
    if probe_result.active_pids:
        activity_reasons.append("active-process")
    if session_list:
        activity_reasons.append("active-session")
    if cwd_inside:
        activity_reasons.append("cwd-inside-checkout")
    if reservation_active:
        activity_reasons.append("active-reservation")
    if probe_result.unavailable_reason:
        activity_reasons.append("process-probe-unavailable")

    activity_active = bool(activity_reasons)
    activity_dict: dict[str, object] = {
        "active": activity_active,
        "reasons": activity_reasons,
        "probe_mechanism": probe_result.mechanism,
        "active_pids": list(probe_result.active_pids),
        "probe_details": list(probe_result.details),
        "probe_unavailable_reason": probe_result.unavailable_reason,
        "active_sessions": list(session_list),
        "locked": locked,
        "lock_reason": lock_reason,
        "active_git_operations": list(active_git_operations),
        "cwd_inside_checkout": cwd_inside,
        "reservation_active": reservation_active,
    }

    # 5. Revalidate live inputs so concurrent drift during semantic audit fails closed
    try:
        prepared = prepared.require_current()
    except ProjectWorktreeError as exc:
        raise ProjectWorktreeError(
            "worktree audit inputs changed during semantic observation"
        ) from exc

    # 6. Collect useful items requiring explicit disposition and hard blockers
    useful_items: list[WorktreeUsefulItem] = []
    for commit in unmerged_commits:
        useful_items.append(
            WorktreeUsefulItem(
                item_id=f"commit:{commit}",
                kind="unmerged-commit",
                path_or_ref=commit,
                digest=commit,
                description=f"Unmerged non-patch-equivalent commit {commit[:12]}",
            )
        )
    for commit in reflog_unmerged:
        useful_items.append(
            WorktreeUsefulItem(
                item_id=f"reflog-commit:{commit}",
                kind="reflog-unmerged-commit",
                path_or_ref=commit,
                digest=commit,
                description=(
                    f"Worktree reflog commit {commit[:12]} not in target branch"
                ),
            )
        )
    for ref_item in per_worktree_refs:
        useful_items.append(
            WorktreeUsefulItem(
                item_id=f"worktree-ref:{ref_item['ref']}",
                kind="per-worktree-ref",
                path_or_ref=ref_item["ref"],
                digest=ref_item["oid"],
                description=f"Per-worktree Git ref {ref_item['ref']}",
            )
        )
    for item in staged_files:
        useful_items.append(
            WorktreeUsefulItem(
                item_id=f"staged:{item['path']}",
                kind="staged-change",
                path_or_ref=item["path"],
                digest=f"{item['status']}:{item['new_oid']}",
                description=f"Staged {item['status']} change at {item['path']}",
            )
        )
    for item in modified_files:
        useful_items.append(
            WorktreeUsefulItem(
                item_id=f"modified:{item['path']}",
                kind="modified-tracked-file",
                path_or_ref=str(item["path"]),
                digest=str(item["content_identity"]),
                description=(
                    f"Working-tree {item['status']} modification at {item['path']}"
                ),
            )
        )
    for item in untracked_files:
        useful_items.append(
            WorktreeUsefulItem(
                item_id=f"untracked:{item['path']}",
                kind="untracked-file",
                path_or_ref=str(item["path"]),
                digest=str(item["content_identity"]),
                description=f"Untracked {item['kind']} at {item['path']}",
            )
        )
    for item in ignored_files:
        useful_items.append(
            WorktreeUsefulItem(
                item_id=f"ignored:{item['path']}",
                kind="ignored-file",
                path_or_ref=str(item["path"]),
                digest=str(item["content_identity"]),
                description=f"Ignored {item['kind']} at {item['path']}",
            )
        )
    for sub in submodules:
        if sub.initialized or sub.dirty:
            useful_items.append(
                WorktreeUsefulItem(
                    item_id=f"submodule:{sub.path}",
                    kind="submodule",
                    path_or_ref=sub.path,
                    digest=sub.state_identity,
                    description=(
                        f"Initialized submodule at {sub.path} "
                        f"({'dirty/drifted' if sub.dirty else 'clean'})"
                    ),
                )
            )
    for nested in nested_repositories:
        useful_items.append(
            WorktreeUsefulItem(
                item_id=f"nested-repo:{nested['path']}",
                kind="nested-repository",
                path_or_ref=str(nested["path"]),
                digest=str(nested["state_identity"]),
                description=f"Nested Git repository at {nested['path']}",
            )
        )

    blockers: list[str] = list(activity_reasons)
    if classification == "canonical-checkout":
        blockers.append("canonical-checkout-protected")
    if index_conflicts:
        blockers.append("unmerged-index-conflict")
    if assume_unchanged or skip_worktree:
        blockers.append("index-worktree-flags-present")
    if special_files:
        blockers.append("special-file-present")
    if reparse_entries:
        blockers.append("reparse-entry-present")
    blockers = sorted(set(blockers))

    is_clean = not (
        staged_files
        or modified_files
        or untracked_files
        or ignored_files
        or index_conflicts
        or any(sub.dirty for sub in submodules)
        or nested_repositories
    )

    if classification == "canonical-checkout":
        proposed = "report-only-canonical"
    elif blockers:
        proposed = "defer-blocked"
    elif useful_items:
        proposed = "retain-or-land-useful-state"
    else:
        proposed = "retire-clean"

    rc_git_dir, raw_git_dir = _git_raw(
        resolved_checkout, "rev-parse", "--absolute-git-dir"
    )
    candidate_git_dir = (
        str(Path(raw_git_dir.decode("utf-8").strip()).resolve())
        if rc_git_dir == 0 and raw_git_dir.strip()
        else ""
    )
    candidate_operation_inputs = [
        entry
        for entry in git_obs.get("operation_inputs", ())
        if isinstance(entry, dict)
        and (not candidate_git_dir or str(entry.get("anchor", "")) == candidate_git_dir)
    ]

    candidate_state_identity = canonical_identity(
        {
            "schema": "literate-ai/worktree-candidate-state@1",
            "repository": str(location.common_directory),
            "candidate_path": str(resolved_checkout),
            "registered_state": registered_state,
            "head_commit": head_commit,
            "branch": branch_ref,
            "detached": detached,
            "locked": locked,
            "lock_reason": lock_reason,
            "prunable": prunable,
            "index": git_obs["index"],
            "index_entries": git_obs["index_entries"]["content_identity"],
            "index_flags": git_obs["index_flags"]["content_identity"],
            "staged_changes": git_obs["staged_changes"]["content_identity"],
            "active_git_operations": list(active_git_operations),
            "operation_inputs": candidate_operation_inputs,
            "per_worktree_refs": per_worktree_refs,
            "source": raw_doc["source"],
            "submodules": [item.to_dict() for item in submodules],
            "nested_repositories": list(nested_repositories),
        }
    ).to_dict()

    report = WorktreeAuditReport(
        schema=WORKTREE_AUDIT_SCHEMA,
        repository=str(location.common_directory),
        canonical_checkout=str(canonical),
        candidate_path=str(resolved_checkout),
        classification=classification,
        target_branch=target_name,
        target_revision=target_rev,
        input_observation_identity=prepared.identity.to_dict(),
        registered_ownership_identity=raw_doc["registered_ownership_identity"],
        common_directory_observation_identity=raw_doc[
            "common_directory_observation_identity"
        ],
        filesystem_observation_identity=raw_doc["filesystem_observation_identity"],
        candidate_state_identity=candidate_state_identity,
        git_state={
            "head_commit": head_commit,
            "branch": branch_ref,
            "detached": detached,
            "locked": locked,
            "lock_reason": lock_reason,
            "prunable": prunable,
            "object_format": object_format,
            "is_ancestor_of_target": is_ancestor,
            "ahead_commits": ahead_commits,
            "patch_equivalent_commits": patch_equivalent_commits,
            "unmerged_commits": unmerged_commits,
            "reflog_unmerged_commits": reflog_unmerged,
            "stash_entries": stash_entries,
            "per_worktree_refs": per_worktree_refs,
            "active_git_operations": list(active_git_operations),
        },
        working_tree={
            "is_clean": is_clean,
            "staged_files": staged_files,
            "modified_files": modified_files,
            "untracked_files": untracked_files,
            "ignored_files": ignored_files,
            "assume_unchanged_files": assume_unchanged,
            "skip_worktree_files": skip_worktree,
            "symlinks": symlinks,
            "special_files": special_files,
            "reparse_entries": reparse_entries,
            "retained_evidence_paths": retained_evidence_paths,
        },
        submodules=submodules,
        nested_repositories=nested_repositories,
        activity=activity_dict,
        useful_items=tuple(useful_items),
        blockers=tuple(blockers),
        proposed_disposition=proposed,
        audit_complete=True,
        retirement_authorized=False,
    )
    return PreparedWorktreeAudit(prepared_inputs=prepared, report=report)


__all__ = [
    "WORKTREE_AUDIT_SCHEMA",
    "ActivityProbeResult",
    "PreparedWorktreeAudit",
    "ProcessProbe",
    "SubmoduleAuditRecord",
    "WorktreeAuditReport",
    "WorktreeUsefulItem",
    "audit_project_worktree",
]
