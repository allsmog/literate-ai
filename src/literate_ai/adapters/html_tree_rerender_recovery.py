"""Cold recovery, continuation, cleanup-replay, and status for interrupted rerenders.

Every recovery action is read-only planned first and requires exact
``--ack-plan`` confirmation before touching the output namespace or index.
Unlinking only touches verified provisional files via ``dir_fd`` with
``O_NOFOLLOW`` and never uses ``shutil.rmtree``.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
from contextlib import ExitStack
from pathlib import Path

from literate_ai._cache_lock import cache_lock_path, exclusive_cache_lock
from literate_ai._filesystem import require_safe_directory
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.html_trees import HtmlTreeViewDeclaration
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.storage import FileSystemCAS

from . import html_tree_render as render
from .exclusive_directory import publish_directory_between_owned_parents_exclusive
from .html_publication import publish_html, read_output
from .html_tree_file_custody import (
    CUSTODY_MEMORY_RESERVATION,
    visit_html_tree_file_custody,
)
from .html_tree_intent import retain_initial_html_tree_intent
from .html_tree_journal import (
    initial_html_tree_journal,
)
from .html_tree_output_initialization import (
    MAX_INITIAL_TREE_INDEX_BYTES,
    _initial_index,
    _node,
    _read_at,
)
from .html_tree_published_generation import observe_published_html_tree_generation
from .html_tree_published_output import _control, _signature
from .html_tree_rerender_state import (
    MAX_RERENDER_ATTEMPTS,
    _observe_current_published_state,
    _prepared_for_rerender,
    _private_directory,
    _reserve_bounded_attempt,
)
from .native_sdk_tree_custody import _capture_composed_native_tree
from .repository_refresh import _local_identity_wire
from .retained_project_inputs import _root

_WRAPPER_RE = re.compile(r"^\.staging-[0-9a-f]{32}$")
_GEN_RE = re.compile(r"^g-[0-9a-f]{64}$")
_TEMP_INDEX_RE = re.compile(r"^\.litai-html-[A-Za-z0-9._-]{1,110}$")
_PAYLOAD_FILE_RE = re.compile(
    r"^(?:manifest\.json|d-[0-9a-f]{64}-[0-9]+\.html|u-index-[0-9]+\.html|u-[0-9a-f]{64}-[0-9]+\.html)$"
)
_METADATA_FILE_RE = re.compile(r"^[0-9a-f]{64}\.json$")
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class _RerenderRecoverySourceCustody:
    """Internal read-only capture exclusion for rerender-recovery source checks."""

    __slots__ = ("_source", "_namespace", "_index_path", "_require_current")

    def __init__(self, *, source, namespace, index_path, require_current):
        self._source = source
        self._namespace = namespace
        self._index_path = index_path
        self._require_current = require_current


def _rerender_recovery_capture_exclusions(
    owner, source_root, *, reserved_memory_bytes=0
):
    if type(owner) is not _RerenderRecoverySourceCustody:
        raise TypeError("html.tree.rerender-recovery-custody-required")
    selected = _root(Path(source_root))
    if selected != owner._source:
        raise ValueError("html.tree.output-owner-source-selection-mismatch")
    owner._require_current()
    directories = frozenset(
        (owner._namespace.relative_to(selected).as_posix(),)
        if owner._namespace.is_relative_to(selected)
        else ()
    )
    files = frozenset(
        (owner._index_path.relative_to(selected).as_posix(),)
        if owner._index_path.is_relative_to(selected)
        else ()
    )

    def current(*, reserved_memory_bytes=0):
        owner._require_current()

    return directories, files, current


def _verify_file_at(dir_fd: int, name: str, expected_record: dict) -> None:
    """Verify one file under dir_fd matches its CAS custody record."""
    expected_size = expected_record["size"]
    sig, content = _read_at(dir_fd, name, expected_size)
    if (
        len(content) != expected_size
        or _local_identity_wire(sig) != expected_record["signature"]
        or ("sha256:" + hashlib.sha256(content).hexdigest())
        != expected_record["identity"]
    ):
        raise ValueError("html.tree.rerender-recovery-file-custody-differs")


def _verify_generation_custody(
    store: FileSystemCAS,
    custody_root: BlobRef,
    *,
    request_identity: ContentIdentity,
    generation_manifest: BlobRef,
    checkpoint: dict,
    wrapper_fd: int,
    payload_fd: int,
    maximum_records: int,
    max_memory_bytes: int,
) -> int:
    """Verify every file in wrapper + payload/generation matches CAS custody."""
    metadata_fd = None
    expected_control = set()
    expected_payload = set()
    expected_metadata = set()
    try:
        try:
            metadata_fd = os.open("metadata", _DIR_FLAGS, dir_fd=payload_fd)
        except FileNotFoundError:
            metadata_fd = None

        def visit(record: dict) -> None:
            group = record["group"]
            name = record["name"]
            if group == "control":
                expected_control.add(name)
                _verify_file_at(wrapper_fd, name, record)
            elif group == "payload":
                expected_payload.add(name)
                _verify_file_at(payload_fd, name, record)
            elif group == "metadata":
                if metadata_fd is None:
                    raise ValueError("html.tree.rerender-recovery-metadata-missing")
                expected_metadata.add(name)
                _verify_file_at(metadata_fd, name, record)
            else:
                raise ValueError("html.tree.custody-file-record-invalid")

        count = visit_html_tree_file_custody(
            store,
            custody_root,
            request_identity=request_identity,
            generation_manifest=generation_manifest,
            checkpoint_identity=canonical_identity(checkpoint),
            maximum_records=maximum_records,
            max_memory_bytes=max(max_memory_bytes, CUSTODY_MEMORY_RESERVATION),
            visit=visit,
        )
        # Ensure no foreign files exist in payload or metadata.
        with os.scandir(payload_fd) as entries:
            actual_payload = {e.name for e in entries}
        expected_payload_dir = set(expected_payload)
        if metadata_fd is not None:
            expected_payload_dir.add("metadata")
        if actual_payload != expected_payload_dir:
            raise ValueError("html.tree.foreign-rerender-recovery-member")
        if metadata_fd is not None:
            with os.scandir(metadata_fd) as entries:
                actual_meta = {e.name for e in entries}
            if actual_meta != expected_metadata:
                raise ValueError("html.tree.foreign-rerender-recovery-member")
        return count
    finally:
        if metadata_fd is not None:
            os.close(metadata_fd)


def _audit_provisional_wrapper_for_abort(
    namespace_fd: int, wrapper_name: str, request_identity_uri: str
) -> dict:
    """Audit an aborted .staging-<nonce> directory before safe dir_fd unlink."""
    if _WRAPPER_RE.fullmatch(wrapper_name) is None:
        raise ValueError("html.tree.rerender-abort-wrapper-invalid")
    wrapper_fd = os.open(wrapper_name, _DIR_FLAGS, dir_fd=namespace_fd)
    try:
        wrapper_st = os.fstat(wrapper_fd)
        if (
            wrapper_st.st_uid != os.geteuid()
            or stat.S_IMODE(wrapper_st.st_mode) & ~stat.S_ISGID != 0o700
        ):
            raise ValueError("html.tree.rerender-abort-wrapper-invalid")
        entries = {}
        with os.scandir(wrapper_fd) as it:
            for item in it:
                if item.name not in {"owner.json", "payload"} or item.name in entries:
                    raise ValueError("html.tree.foreign-rerender-abort-member")
                entries[item.name] = item
        if "owner.json" not in entries:
            raise ValueError("html.tree.rerender-abort-owner-missing")
        owner_sig, owner_bytes = _read_at(wrapper_fd, "owner.json", 4096)
        provisional = _control(
            owner_bytes,
            "literate-ai/provisional-tree-html-files@1",
            {
                "schema",
                "request_identity",
                "manifest",
                "nonce",
                "source_currentness_claimed",
                "published",
            },
        )
        if (
            provisional["request_identity"] != request_identity_uri
            or provisional["nonce"] != wrapper_name.removeprefix(".staging-")
            or provisional["source_currentness_claimed"] is not False
            or provisional["published"] is not False
        ):
            raise ValueError("html.tree.rerender-abort-owner-differs")
        payload_files: list[tuple[str, list]] = []
        metadata_files: list[tuple[str, list]] = []
        has_payload = "payload" in entries
        has_metadata = False
        if has_payload:
            payload_fd = os.open("payload", _DIR_FLAGS, dir_fd=wrapper_fd)
            try:
                p_st = os.fstat(payload_fd)
                if p_st.st_uid != os.geteuid():
                    raise ValueError("html.tree.rerender-abort-payload-invalid")
                with os.scandir(payload_fd) as p_it:
                    for item in p_it:
                        if item.name == "metadata":
                            has_metadata = True
                            meta_fd = os.open("metadata", _DIR_FLAGS, dir_fd=payload_fd)
                            try:
                                m_st = os.fstat(meta_fd)
                                if m_st.st_uid != os.geteuid():
                                    raise ValueError(
                                        "html.tree.rerender-abort-metadata-invalid"
                                    )
                                with os.scandir(meta_fd) as m_it:
                                    for m_item in m_it:
                                        if (
                                            _METADATA_FILE_RE.fullmatch(m_item.name)
                                            is None
                                        ):
                                            raise ValueError(
                                                "html.tree.foreign-rerender-abort-member"
                                            )
                                        m_stat = os.stat(
                                            m_item.name,
                                            dir_fd=meta_fd,
                                            follow_symlinks=False,
                                        )
                                        if (
                                            not stat.S_ISREG(m_stat.st_mode)
                                            or m_stat.st_uid != os.geteuid()
                                            or m_stat.st_nlink != 1
                                        ):
                                            raise ValueError(
                                                "html.tree.foreign-rerender-abort-member"
                                            )
                                        metadata_files.append(
                                            (
                                                m_item.name,
                                                _local_identity_wire(
                                                    _signature(m_stat)
                                                ),
                                            )
                                        )
                            finally:
                                os.close(meta_fd)
                        else:
                            if _PAYLOAD_FILE_RE.fullmatch(item.name) is None:
                                raise ValueError(
                                    "html.tree.foreign-rerender-abort-member"
                                )
                            f_stat = os.stat(
                                item.name, dir_fd=payload_fd, follow_symlinks=False
                            )
                            if (
                                not stat.S_ISREG(f_stat.st_mode)
                                or f_stat.st_uid != os.geteuid()
                                or f_stat.st_nlink != 1
                            ):
                                raise ValueError(
                                    "html.tree.foreign-rerender-abort-member"
                                )
                            payload_files.append(
                                (
                                    item.name,
                                    _local_identity_wire(_signature(f_stat)),
                                )
                            )
            finally:
                os.close(payload_fd)
        return {
            "wrapper_name": wrapper_name,
            "wrapper_signature": _local_identity_wire(_signature(wrapper_st)),
            "owner_signature": _local_identity_wire(owner_sig),
            "has_payload": has_payload,
            "has_metadata": has_metadata,
            "payload_files": sorted(payload_files),
            "metadata_files": sorted(metadata_files),
        }
    finally:
        os.close(wrapper_fd)


def _unlink_verified_provisional_wrapper(
    namespace_fd: int, audit: dict, request_identity_uri: str
) -> None:
    """Safely remove an audited provisional .staging-<nonce> bottom-up via dir_fd."""
    wrapper_name = audit["wrapper_name"]
    recheck = _audit_provisional_wrapper_for_abort(
        namespace_fd, wrapper_name, request_identity_uri
    )
    if recheck != audit:
        raise ValueError("html.tree.rerender-abort-stage-changed")
    wrapper_fd = os.open(wrapper_name, _DIR_FLAGS, dir_fd=namespace_fd)
    try:
        if audit["has_payload"]:
            payload_fd = os.open("payload", _DIR_FLAGS, dir_fd=wrapper_fd)
            try:
                if audit["has_metadata"]:
                    meta_fd = os.open("metadata", _DIR_FLAGS, dir_fd=payload_fd)
                    try:
                        for name, expected_sig in audit["metadata_files"]:
                            st = os.stat(name, dir_fd=meta_fd, follow_symlinks=False)
                            if _local_identity_wire(_signature(st)) != expected_sig:
                                raise ValueError(
                                    "html.tree.rerender-abort-stage-changed"
                                )
                            os.unlink(name, dir_fd=meta_fd)
                        os.fsync(meta_fd)
                    finally:
                        os.close(meta_fd)
                    os.rmdir("metadata", dir_fd=payload_fd)
                for name, expected_sig in audit["payload_files"]:
                    st = os.stat(name, dir_fd=payload_fd, follow_symlinks=False)
                    if _local_identity_wire(_signature(st)) != expected_sig:
                        raise ValueError("html.tree.rerender-abort-stage-changed")
                    os.unlink(name, dir_fd=payload_fd)
                os.fsync(payload_fd)
            finally:
                os.close(payload_fd)
            os.rmdir("payload", dir_fd=wrapper_fd)
        owner_st = os.stat("owner.json", dir_fd=wrapper_fd, follow_symlinks=False)
        if _local_identity_wire(_signature(owner_st)) != audit["owner_signature"]:
            raise ValueError("html.tree.rerender-abort-stage-changed")
        os.unlink("owner.json", dir_fd=wrapper_fd)
        os.fsync(wrapper_fd)
    finally:
        os.close(wrapper_fd)
    os.rmdir(wrapper_name, dir_fd=namespace_fd)
    os.fsync(namespace_fd)


def _inspect_interrupted_rerender(context: dict, attempt_id: str | None = None) -> dict:
    """Inspect an interrupted rerender attempt and classify exact recovery action."""
    history = context["history"]
    if history.unresolved_collections:
        raise ValueError("html.tree.interrupted-collection-requires-recovery")
    if not history.unresolved_rerenders:
        raise ValueError("html.tree.no-interrupted-rerender")
    if attempt_id is not None:
        matches = [r for r in history.unresolved_rerenders if r.attempt == attempt_id]
        if len(matches) != 1:
            raise ValueError("html.tree.rerender-recovery-attempt-not-found")
        interrupted = matches[0]
    else:
        if len(history.unresolved_rerenders) != 1:
            raise ValueError("html.tree.multiple-interrupted-rerenders")
        interrupted = history.unresolved_rerenders[0]

    if (
        interrupted.intent_body.get("schema")
        != "literate-ai/retained-tree-html-rerender-plan@1"
    ):
        raise ValueError("html.tree.interrupted-rerender-intent-invalid")

    root = context["root"]
    source = context["source"]
    output = context["output"]
    request = context["request"]
    active = history.active
    namespace = output / (".litai-tree-" + request.request_id)
    index_path = root / request.index_path
    max_index_bytes = min(MAX_INITIAL_TREE_INDEX_BYTES, request.limits.max_page_bytes)

    expected_preserved = {"owner.json"}
    for gen in history.retained_generations:
        expected_preserved.add(gen.wrapper_name)
        expected_preserved.add("g-" + gen.manifest_digest)

    complete_records = (
        0 if interrupted.journal is None else interrupted.journal.complete_records
    )

    with ExitStack() as stack:
        output_fd = os.open(output, _DIR_FLAGS)
        stack.callback(os.close, output_fd)
        namespace_fd = os.open(namespace.name, _DIR_FLAGS, dir_fd=output_fd)
        stack.callback(os.close, namespace_fd)
        ns_st = os.fstat(namespace_fd)
        if (
            ns_st.st_uid != os.geteuid()
            or stat.S_IMODE(ns_st.st_mode) & ~stat.S_ISGID != 0o700
        ):
            raise ValueError("html.tree.private-direct-output-namespace-required")
        with os.scandir(namespace_fd) as entries:
            ns_names = {e.name for e in entries}
        if not expected_preserved.issubset(ns_names):
            raise ValueError("html.tree.preserved-generations-missing")
        extras = ns_names - expected_preserved

        current_index = read_output(index_path, maximum_bytes=max_index_bytes)
        if current_index is None:
            raise ValueError("html.tree.rerender-recovery-index-missing")
        idx_stat = index_path.lstat()
        if idx_stat.st_uid != os.geteuid() or idx_stat.st_nlink != 1:
            raise ValueError("html.tree.rerender-recovery-index-invalid")
        index_matches_previous = (
            _local_identity_wire(current_index.signature) == active.index_signature
            and ("sha256:" + hashlib.sha256(current_index.content).hexdigest())
            == active.index_identity
        )

        # Case A: Interrupted before 0002.json (generation-staged).
        if complete_records < 3:
            if not index_matches_previous:
                raise ValueError("html.tree.rerender-recovery-index-mismatch")
            provisional_audit = None
            if len(extras) > 1:
                raise ValueError("html.tree.foreign-rerender-recovery-member")
            if len(extras) == 1:
                extra_name = next(iter(extras))
                provisional_audit = _audit_provisional_wrapper_for_abort(
                    namespace_fd, extra_name, request.identity.uri
                )
            plan = {
                "schema": "literate-ai/retained-tree-html-rerender-recovery-plan@1",
                "action": "cleanup-aborted-rerender-stage",
                "root": str(root),
                "declaration": interrupted.intent_body["declaration"],
                "request_identity": request.identity.uri,
                "renderer_identity": context["renderer"].uri,
                "framework_distribution_identity": (
                    context["framework"].framework_distribution_identity.uri
                ),
                "target_identity": context["target_identity"].uri,
                "original_plan_identity": context["original_plan_identity"].uri,
                "interrupted_attempt": interrupted.attempt,
                "interrupted_plan_identity": interrupted.intent_identity.uri,
                "interrupted_complete_records": complete_records,
                "previous_generation_manifest": active.generation_manifest,
                "previous_index": {
                    "index_path": request.index_path,
                    "node": _local_identity_wire(_node(idx_stat)),
                    "signature": active.index_signature,
                    "identity": active.index_identity,
                    "link_count": 1,
                },
                "provisional_wrapper": (
                    None
                    if provisional_audit is None
                    else provisional_audit["wrapper_name"]
                ),
                "writes_authorized": False,
                "requires_acknowledgement": True,
            }
            return {
                "plan": plan,
                "interrupted": interrupted,
                "provisional_audit": provisional_audit,
                "current_index_snapshot": current_index,
            }

        # Case B: Interrupted at/after 0002.json (generation-staged).
        stage_data = interrupted.record_data[2]
        checkpoint = stage_data["output_checkpoint"]
        wrapper_name = checkpoint["stage"]["name"]
        new_manifest = BlobRef.from_dict(stage_data["generation_manifest"])
        gen_name = "g-" + new_manifest.digest
        custody_root = BlobRef.from_dict(stage_data["file_custody_root"])
        recorded_source_identity = stage_data["source_identity"]
        store = FileSystemCAS(context["cas_root"])

        if wrapper_name not in extras:
            raise ValueError("html.tree.rerender-recovery-wrapper-missing")
        remaining_extras = set(extras)
        remaining_extras.remove(wrapper_name)

        generation_visible = gen_name in remaining_extras
        if generation_visible:
            remaining_extras.remove(gen_name)

        pending_temps = [n for n in remaining_extras if _TEMP_INDEX_RE.fullmatch(n)]
        if len(pending_temps) != len(remaining_extras) or len(pending_temps) > 1:
            raise ValueError("html.tree.foreign-rerender-recovery-member")
        pending_temp = pending_temps[0] if pending_temps else None
        pending_temp_signature = None

        wrapper_fd = os.open(wrapper_name, _DIR_FLAGS, dir_fd=namespace_fd)
        stack.callback(os.close, wrapper_fd)
        maximum_records = (
            stage_data["page_count"] + stage_data["metadata_record_count"] + 2
        )

        if not generation_visible:
            if not index_matches_previous or pending_temp is not None:
                raise ValueError("html.tree.rerender-recovery-state-inconsistent")
            payload_fd = os.open("payload", _DIR_FLAGS, dir_fd=wrapper_fd)
            stack.callback(os.close, payload_fd)
            _verify_generation_custody(
                store,
                custody_root,
                request_identity=request.identity,
                generation_manifest=new_manifest,
                checkpoint=checkpoint,
                wrapper_fd=wrapper_fd,
                payload_fd=payload_fd,
                maximum_records=maximum_records,
                max_memory_bytes=request.limits.max_metadata_memory_bytes,
            )
            action = "finish-rerender-publication"
            index_state = "previous-committed"
        else:
            gen_fd = os.open(gen_name, _DIR_FLAGS, dir_fd=namespace_fd)
            stack.callback(os.close, gen_fd)
            with os.scandir(wrapper_fd) as w_entries:
                if {e.name for e in w_entries} != {"owner.json"}:
                    raise ValueError("html.tree.foreign-rerender-recovery-member")
            _verify_generation_custody(
                store,
                custody_root,
                request_identity=request.identity,
                generation_manifest=new_manifest,
                checkpoint=checkpoint,
                wrapper_fd=wrapper_fd,
                payload_fd=gen_fd,
                maximum_records=maximum_records,
                max_memory_bytes=request.limits.max_metadata_memory_bytes,
            )
            with observe_published_html_tree_generation(
                namespace / gen_name,
                new_manifest,
                request,
                revalidate_parent_paths=context["history_current"],
                reserved_memory_bytes=65536,
            ) as (_obs_tree, obs_staged, _obs_files):
                expected_new_index = _initial_index(request, obs_staged)
            if pending_temp is not None:
                temp_sig, temp_content = _read_at(
                    namespace_fd, pending_temp, max_index_bytes
                )
                if temp_content != expected_new_index:
                    raise ValueError("html.tree.rerender-recovery-temp-index-differs")
                pending_temp_signature = _local_identity_wire(temp_sig)
            if current_index.content == expected_new_index:
                action = "replay-rerender-cleanup"
                index_state = "new-committed-unrecorded"
            elif index_matches_previous:
                action = "continue-rerender-index"
                index_state = "previous-committed"
            else:
                raise ValueError("html.tree.rerender-recovery-index-mismatch")

        # Verify source currentness when publication has not yet committed index.html.
        source_verified = False
        if index_state == "previous-committed":
            limits = request.limits
            custody_helper = _RerenderRecoverySourceCustody(
                source=source,
                namespace=namespace,
                index_path=index_path,
                require_current=context["history_current"],
            )
            captured_source = _capture_composed_native_tree(
                source,
                store=None,
                limits=limits.source,
                case_sensitive=request.case_sensitive,
                max_descriptor_bytes=limits.max_descriptor_bytes,
                max_descriptor_total_bytes=limits.max_descriptor_total_bytes,
                max_index_bytes=limits.max_index_bytes,
                max_metadata_memory_bytes=limits.max_metadata_memory_bytes,
                output_custody=custody_helper,
                reserved_memory_bytes=65536,
                budget_capture=True,
                retain_payloads=False,
            )
            if captured_source.identity.uri != recorded_source_identity:
                raise ValueError("html.tree.recovery-source-stale")
            source_verified = True

        plan = {
            "schema": "literate-ai/retained-tree-html-rerender-recovery-plan@1",
            "action": action,
            "root": str(root),
            "declaration": interrupted.intent_body["declaration"],
            "request_identity": request.identity.uri,
            "renderer_identity": context["renderer"].uri,
            "framework_distribution_identity": (
                context["framework"].framework_distribution_identity.uri
            ),
            "target_identity": context["target_identity"].uri,
            "original_plan_identity": context["original_plan_identity"].uri,
            "interrupted_attempt": interrupted.attempt,
            "interrupted_plan_identity": interrupted.intent_identity.uri,
            "interrupted_complete_records": complete_records,
            "previous_generation_manifest": active.generation_manifest,
            "previous_index": {
                "index_path": request.index_path,
                "node": _local_identity_wire(_node(idx_stat)),
                "signature": active.index_signature,
                "identity": active.index_identity,
                "link_count": 1,
            },
            "generation_manifest": new_manifest.to_dict(),
            "source_identity": recorded_source_identity,
            "wrapper_name": wrapper_name,
            "generation_state": (
                "generation-visible" if generation_visible else "staged"
            ),
            "index_state": index_state,
            "pending_temp_index": pending_temp,
            "pending_temp_signature": pending_temp_signature,
            "current_source_verified": source_verified,
            "writes_authorized": False,
            "requires_acknowledgement": True,
        }
        return {
            "plan": plan,
            "interrupted": interrupted,
            "stage_data": stage_data,
            "current_index_snapshot": current_index,
        }


def plan_html_tree_rerender_recovery(
    root,
    declaration,
    *,
    state_root,
    require_declaration_current,
    attempt=None,
):
    """Build a read-only recovery plan for an interrupted rerender attempt."""
    with _observe_current_published_state(
        root,
        declaration,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
        require_source_unchanged=False,
        observe_changed_source=False,
        allow_unresolved_rerender=True,
    ) as context:
        inspected = _inspect_interrupted_rerender(context, attempt_id=attempt)
        return inspected["plan"]


def observe_html_tree_rerender_recovery_status(
    root,
    declaration,
    *,
    attempt,
    state_root,
    require_declaration_current,
):
    """Return read-only status of a recorded rerender or rerender-recovery attempt."""
    with _observe_current_published_state(
        root,
        declaration,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
        require_source_unchanged=False,
        observe_changed_source=False,
        allow_unresolved_rerender=True,
    ) as context:
        history = context["history"]
        rec = history.rerender_attempts.get(attempt)
        if rec is None:
            raise ValueError("html.tree.recovery-attempt-not-found")
        complete_records = 0 if rec.journal is None else rec.journal.complete_records
        recorded_phase = None if rec.journal is None else rec.journal.recorded_phase
        unresolved = any(u.attempt == attempt for u in history.unresolved_rerenders)
        published = False
        if complete_records == 4 and len(rec.record_data) == 4:
            published = bool(rec.record_data[3].get("published", False))
        return {
            "schema": "literate-ai/retained-tree-html-rerender-recovery-status@1",
            "attempt": attempt,
            "original_plan_identity": context["original_plan_identity"].uri,
            "request_identity": context["request"].identity.uri,
            "intent_schema": rec.intent_body.get("schema"),
            "intent_identity": rec.intent_identity.uri,
            "complete_records": complete_records,
            "recorded_phase": recorded_phase,
            "unresolved": unresolved,
            "published": published,
            "writes_authorized": False,
            "grants_output_ownership": False,
        }


def apply_html_tree_rerender_recovery(
    root,
    declaration,
    *,
    acknowledged_plan_identity,
    state_root,
    require_declaration_current,
    attempt=None,
):
    """Apply an acknowledged recovery plan for an interrupted rerender attempt."""
    if os.name != "posix":
        raise ValueError("html.tree.native-rerender-recovery-unsupported")
    if (
        not isinstance(declaration, HtmlTreeViewDeclaration)
        or not isinstance(acknowledged_plan_identity, ContentIdentity)
        or not callable(require_declaration_current)
    ):
        raise TypeError("html.tree.typed-rerender-recovery-required")
    require_declaration_current()
    root = _root(Path(root))
    plan = plan_html_tree_rerender_recovery(
        root,
        declaration,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
        attempt=attempt,
    )
    if canonical_identity(plan) != acknowledged_plan_identity:
        raise ValueError("html.tree.rerender-recovery-plan-acknowledgement-mismatch")
    framework = render._framework()
    renderer = render._renderer_identity(framework)
    request = declaration.resolve(renderer)
    target_identity = ContentIdentity.parse_uri(plan["target_identity"])
    state = _root(Path(state_root))
    state_node = _private_directory(state)
    lock = cache_lock_path(
        state, root / request.index_path, target_identity.digest, "publication.lock"
    )
    lock_descriptor = None
    lock_node = None

    def locked(descriptor):
        nonlocal lock_descriptor, lock_node
        lock_descriptor = descriptor
        lock_node = _node(os.fstat(descriptor))

    with exclusive_cache_lock(lock, timeout_seconds=0, on_locked=locked):
        with _observe_current_published_state(
            root,
            declaration,
            state_root=state_root,
            require_declaration_current=require_declaration_current,
            require_source_unchanged=False,
            observe_changed_source=False,
            allow_unresolved_rerender=True,
        ) as context:
            inspected = _inspect_interrupted_rerender(context, attempt_id=attempt)
            current_plan = inspected["plan"]
            if (
                canonical_identity(current_plan) != acknowledged_plan_identity
                or current_plan != plan
            ):
                raise ValueError("html.tree.rerender-recovery-plan-stale")
            plan_bytes = canonical_json_bytes(current_plan)
            plan_identity = canonical_identity(current_plan)
            target = context["target"]
            cas_root = context["cas_root"]
            output = context["output"]
            namespace = output / (".litai-tree-" + request.request_id)
            index_path = root / request.index_path
            original_plan_identity = context["original_plan_identity"]
            target_node = _private_directory(target)
            cas_node = _private_directory(cas_root)
            current_index_snapshot = inspected["current_index_snapshot"]
            action = current_plan["action"]
            stage_data = inspected.get("stage_data")
            provisional_audit = inspected.get("provisional_audit")

        def require_lock_and_state():
            require_declaration_current()
            if _private_directory(state) != state_node:
                raise ValueError("html.tree.state-custody-changed")
            require_safe_directory(lock.parent)
            held = os.fstat(lock_descriptor)
            named = lock.lstat()
            if (
                _node(held) != lock_node
                or _node(named) != lock_node
                or not stat.S_ISREG(named.st_mode)
                or held.st_uid != os.geteuid()
                or stat.S_IMODE(held.st_mode) != 0o600
                or named.st_nlink != 1
                or named.st_size != held.st_size
            ):
                raise ValueError("html.tree.publication-lock-changed")
            if (
                _private_directory(target) != target_node
                or _private_directory(cas_root) != cas_node
            ):
                raise ValueError("html.tree.state-custody-changed")
            if render._framework() != framework:
                raise ValueError("html.tree.rerender-authority-changed")

        recovery_attempt, attempt_dir = _reserve_bounded_attempt(
            target / "rerenders",
            kind="rerender",
            maximum_attempts=MAX_RERENDER_ATTEMPTS,
            maximum_bytes=request.limits.max_retained_generation_bytes,
            require_current=require_lock_and_state,
            new_intent_bytes=len(plan_bytes),
        )
        attempt_node = _private_directory(attempt_dir)

        def require_attempt_state():
            require_lock_and_state()
            if _private_directory(attempt_dir) != attempt_node:
                raise ValueError("html.tree.rerender-attempt-changed")

        with retain_initial_html_tree_intent(
            attempt_dir / "intent.json",
            plan_bytes,
            expected_identity=plan_identity,
            require_current=require_attempt_state,
        ) as (intent, intent_guard):
            prepared_data = _prepared_for_rerender(
                intent.identity,
                intent.signature,
                current_plan,
                original_plan_identity=original_plan_identity,
                target_identity=target_identity,
            )
            with initial_html_tree_journal(
                attempt_dir / "journal",
                prepared_data=prepared_data,
                require_current=intent_guard,
            ) as (append, require_all_state):
                output_fd = os.open(output, _DIR_FLAGS)
                namespace_fd = None
                try:
                    namespace_fd = os.open(namespace.name, _DIR_FLAGS, dir_fd=output_fd)
                    namespace_node = _node(os.fstat(namespace_fd))
                    append(
                        "output-reserved",
                        {
                            "namespace_node": _local_identity_wire(namespace_node),
                            "action": action,
                            "interrupted_attempt": current_plan["interrupted_attempt"],
                        },
                    )

                    if action == "cleanup-aborted-rerender-stage":
                        cleaned = False
                        if provisional_audit is not None:
                            _unlink_verified_provisional_wrapper(
                                namespace_fd,
                                provisional_audit,
                                request.identity.uri,
                            )
                            cleaned = True
                        append(
                            "generation-staged",
                            {
                                "action": action,
                                "aborted_stage_cleaned": cleaned,
                                "provisional_wrapper": current_plan[
                                    "provisional_wrapper"
                                ],
                            },
                        )
                        result = {
                            "schema": (
                                "literate-ai/retained-tree-html-rerender-recovery-result@1"
                            ),
                            "plan_identity": plan_identity.uri,
                            "original_plan_identity": original_plan_identity.uri,
                            "request_identity": request.identity.uri,
                            "attempt": recovery_attempt,
                            "interrupted_attempt": current_plan["interrupted_attempt"],
                            "action": action,
                            "aborted_stage_cleaned": True,
                            "published": False,
                        }
                        append("published", result)
                        return {
                            "schema": (
                                "literate-ai/retained-tree-html-rerender-recovery-result@1"
                            ),
                            "attempt": recovery_attempt,
                            "interrupted_attempt": current_plan["interrupted_attempt"],
                            "plan_identity": plan_identity.uri,
                            "action": action,
                            "aborted_stage_cleaned": True,
                            "published": False,
                        }

                    # Publishing / continuation / cleanup-replay actions.
                    wrapper_name = current_plan["wrapper_name"]
                    new_manifest = BlobRef.from_dict(
                        current_plan["generation_manifest"]
                    )
                    gen_name = "g-" + new_manifest.digest
                    wrapper_path = namespace / wrapper_name
                    gen_path = namespace / gen_name

                    if action == "finish-rerender-publication":
                        wrapper_fd = os.open(
                            wrapper_name, _DIR_FLAGS, dir_fd=namespace_fd
                        )
                        try:
                            wrapper_node = _node(os.fstat(wrapper_fd))
                            payload_path = wrapper_path / "payload"
                            expected_payload = _node(payload_path.lstat())
                            publish_directory_between_owned_parents_exclusive(
                                payload_path,
                                gen_path,
                                expected_source=expected_payload[:3],
                                expected_source_parent=wrapper_node[:3],
                                expected_destination_parent=namespace_node[:3],
                            )
                            os.fsync(wrapper_fd)
                            os.fsync(namespace_fd)
                        finally:
                            os.close(wrapper_fd)

                    # Clean up verified leftover temp index file if present.
                    pending_temp = current_plan.get("pending_temp_index")
                    if pending_temp is not None:
                        st = os.stat(
                            pending_temp, dir_fd=namespace_fd, follow_symlinks=False
                        )
                        if (
                            _local_identity_wire(_signature(st))
                            != current_plan["pending_temp_signature"]
                        ):
                            raise ValueError(
                                "html.tree.rerender-recovery-temp-index-changed"
                            )
                        os.unlink(pending_temp, dir_fd=namespace_fd)
                        os.fsync(namespace_fd)

                    with observe_published_html_tree_generation(
                        gen_path,
                        new_manifest,
                        request,
                        revalidate_parent_paths=require_all_state,
                        reserved_memory_bytes=65536,
                    ) as (_obs_tree, obs_staged, _obs_files):
                        expected_index_content = _initial_index(request, obs_staged)
                        page_count = obs_staged.page_count
                        page_bytes = obs_staged.page_bytes

                    append(
                        "generation-staged",
                        {
                            "action": action,
                            "interrupted_attempt": current_plan["interrupted_attempt"],
                            "generation_manifest": new_manifest.to_dict(),
                            "wrapper_name": wrapper_name,
                            "output_checkpoint": stage_data["output_checkpoint"],
                        },
                    )

                    max_index_bytes = min(
                        MAX_INITIAL_TREE_INDEX_BYTES, request.limits.max_page_bytes
                    )
                    if action in {
                        "finish-rerender-publication",
                        "continue-rerender-index",
                    }:
                        published_snapshot = publish_html(
                            index_path,
                            expected_index_content,
                            current_index_snapshot,
                            revalidate=require_all_state,
                            maximum_bytes=max_index_bytes,
                            return_snapshot=True,
                            temporary_parent=namespace,
                        )
                        os.fsync(output_fd)
                    else:
                        published_snapshot = read_output(
                            index_path, maximum_bytes=max_index_bytes
                        )
                        if (
                            published_snapshot is None
                            or published_snapshot.content != expected_index_content
                        ):
                            raise ValueError(
                                "html.tree.rerender-recovery-index-mismatch"
                            )

                    result = {
                        "schema": (
                            "literate-ai/retained-tree-html-rerender-recovery-result@1"
                        ),
                        "plan_identity": plan_identity.uri,
                        "original_plan_identity": original_plan_identity.uri,
                        "request_identity": request.identity.uri,
                        "attempt": recovery_attempt,
                        "interrupted_attempt": current_plan["interrupted_attempt"],
                        "action": action,
                        "source_identity": current_plan["source_identity"],
                        "generation_manifest": new_manifest.to_dict(),
                        "index_path": request.index_path,
                        "index_identity": "sha256:"
                        + hashlib.sha256(published_snapshot.content).hexdigest(),
                        "index_signature": _local_identity_wire(
                            published_snapshot.signature
                        ),
                        "page_count": page_count,
                        "page_bytes": page_bytes,
                        "published": True,
                    }
                    append("published", result)
                    return {
                        "schema": (
                            "literate-ai/retained-tree-html-rerender-recovery-result@1"
                        ),
                        "attempt": recovery_attempt,
                        "interrupted_attempt": current_plan["interrupted_attempt"],
                        "plan_identity": plan_identity.uri,
                        "action": action,
                        "generation_manifest": new_manifest.to_dict(),
                        "index_path": request.index_path,
                        "index_identity": result["index_identity"],
                        "page_count": page_count,
                        "page_bytes": page_bytes,
                        "published": True,
                    }
                finally:
                    if namespace_fd is not None:
                        os.close(namespace_fd)
                    os.close(output_fd)
