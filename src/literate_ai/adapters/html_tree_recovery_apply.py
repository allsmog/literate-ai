"""Acknowledged initial-publication recovery through fresh original contexts.

Original intent/journal and foreign changes remain intact. Each authorized
attempt retains its own bounded journal; historical bytes never restore an owner.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
import sys
from contextlib import ExitStack
from pathlib import Path

from literate_ai._cache_lock import cache_lock_path, exclusive_cache_lock
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from . import html_tree_render as render
from .exclusive_directory import publish_directory_between_owned_parents_exclusive
from .html_publication import publish_html
from .html_tree_file_custody import custody_reservations
from .html_tree_intent import (
    MAX_HTML_TREE_INTENT_BYTES,
    observe_initial_html_tree_intent,
)
from .html_tree_journal import JOURNAL_STORAGE_RESERVATION, initial_html_tree_journal
from .html_tree_journal_observation import (
    JOURNAL_OBSERVATION_MEMORY_RESERVATION,
    _private_directory,
    observe_html_tree_journal,
)
from .html_tree_output_initialization import _initial_index, _node
from .html_tree_recovery_index import (
    _authorize_recovery_publication,
    _observe_owned_recovery_index,
)
from .html_tree_recovery_plan import (
    _candidate_record,
    _observe_html_tree_recovery_candidate,
    plan_html_tree_recovery,
)
from .repository_refresh import _local_identity_wire
from .retained_project_inputs import _root

MAX_RECOVERY_ATTEMPTS = 16


def _same_transition_plan(original, candidate):
    expected = dict(original, generation_state="generation-visible")
    if canonical_json_bytes(candidate) != canonical_json_bytes(expected):
        raise ValueError("html.tree.recovery-plan-transition-differs")


def _attempt(path, *, maximum_bytes, require_current, new_intent_bytes=0):
    """Reserve one private append-only attempt with a finite retained bound."""
    require_current()
    if (
        type(new_intent_bytes) is not int
        or not 0 <= new_intent_bytes <= MAX_HTML_TREE_INTENT_BYTES
    ):
        raise ValueError("html.tree.recovery-attempt-storage-policy-exceeded")
    if not os.path.lexists(path):
        os.mkdir(path, 0o700)
    parent_node = _private_directory(path)
    count = 0
    retained_intents = 0
    with os.scandir(path) as entries:
        for entry in entries:
            if (
                count >= MAX_RECOVERY_ATTEMPTS
                or len(entry.name) != 32
                or any(c not in "0123456789abcdef" for c in entry.name)
            ):
                raise ValueError("html.tree.recovery-attempt-membership-invalid")
            _private_directory(Path(entry.path))
            # A previous attempt has only its four-record bounded journal. It
            # remains descriptive and is never reopened here for appending.
            with os.scandir(entry.path) as children:
                names = set()
                for item in children:
                    if (
                        item.name not in {"journal", "intent.json"}
                        or item.name in names
                    ):
                        raise ValueError("html.tree.foreign-recovery-attempt-member")
                    names.add(item.name)
                    if item.name == "intent.json":
                        value = item.stat(follow_symlinks=False)
                        if (
                            not stat.S_ISREG(value.st_mode)
                            or value.st_uid != os.geteuid()
                            or value.st_nlink != 1
                            or value.st_size > MAX_HTML_TREE_INTENT_BYTES
                            or stat.S_IMODE(value.st_mode) != 0o600
                        ):
                            raise ValueError(
                                "html.tree.foreign-recovery-attempt-member"
                            )
                        retained_intents += MAX_HTML_TREE_INTENT_BYTES
            if "journal" not in names:
                count += 1
                continue
            journal = Path(entry.path) / "journal"
            _private_directory(journal)
            records = 0
            with os.scandir(journal) as children:
                for child in children:
                    if records >= 4 or child.name not in {
                        f"{i:04d}.json" for i in range(4)
                    }:
                        raise ValueError("html.tree.foreign-recovery-attempt-member")
                    value = child.stat(follow_symlinks=False)
                    if (
                        not stat.S_ISREG(value.st_mode)
                        or value.st_uid != os.geteuid()
                        or value.st_nlink != 1
                        or value.st_size > 4096
                        or stat.S_IMODE(value.st_mode) != 0o600
                    ):
                        raise ValueError("html.tree.foreign-recovery-attempt-member")
                    records += 1
            count += 1
    if (
        count >= MAX_RECOVERY_ATTEMPTS
        or (count + 1) * JOURNAL_STORAGE_RESERVATION
        + retained_intents
        + new_intent_bytes
        > maximum_bytes
    ):
        raise ValueError("html.tree.recovery-attempt-storage-policy-exceeded")
    require_current()
    if _private_directory(path) != parent_node:
        raise ValueError("html.tree.recovery-attempt-parent-changed")
    name = secrets.token_hex(16)
    selected = path / name
    os.mkdir(selected, 0o700)
    _private_directory(selected)
    for directory in (path.parent, path):
        descriptor = os.open(
            directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    require_current()
    return name, selected


def apply_html_tree_recovery(
    root,
    declaration,
    *,
    acknowledged_plan_identity,
    state_root,
    require_declaration_current,
    recovery_attempt=None,
):
    """Finish one exact freshly acknowledged stage with model-free publication.

    The new authorization is issued from an actual live verified candidate under
    the original physical-target lock. A directory move is followed by complete
    new source/output observation. The canonical index writer's actual inode is
    journaled before commit and checked through final source/output guards.
    """
    from .html_tree_rerender_state import _target_has_rerender_history

    if _target_has_rerender_history(root, declaration, state_root):
        from .html_tree_rerender_recovery import apply_html_tree_rerender_recovery

        return apply_html_tree_rerender_recovery(
            root,
            declaration,
            acknowledged_plan_identity=acknowledged_plan_identity,
            state_root=state_root,
            require_declaration_current=require_declaration_current,
            attempt=recovery_attempt,
        )
    if recovery_attempt is not None:
        from .html_tree_continuation_apply import apply_html_tree_recovery_attempt

        return apply_html_tree_recovery_attempt(
            root,
            declaration,
            attempt=recovery_attempt,
            acknowledged_plan_identity=acknowledged_plan_identity,
            state_root=state_root,
            require_declaration_current=require_declaration_current,
        )
    if not isinstance(acknowledged_plan_identity, ContentIdentity):
        raise TypeError("html.tree.typed-recovery-acknowledgement-required")
    root = _root(Path(root))
    state = _root(Path(state_root))
    planned = plan_html_tree_recovery(
        root,
        declaration,
        state_root=state,
        require_declaration_current=require_declaration_current,
    )
    if canonical_identity(planned) != acknowledged_plan_identity:
        raise ValueError("html.tree.recovery-plan-acknowledgement-mismatch")
    target_identity = ContentIdentity.parse_uri(planned["target_identity"])
    request = declaration.resolve(render._renderer_identity(render._framework()))
    lock = cache_lock_path(
        state, root / request.index_path, target_identity.digest, "publication.lock"
    )
    held_lock = None
    lock_node = None

    def locked(descriptor):
        nonlocal held_lock, lock_node
        held_lock, lock_node = descriptor, _node(os.fstat(descriptor))

    with (
        exclusive_cache_lock(lock, timeout_seconds=0, on_locked=locked),
        ExitStack() as effects,
    ):
        framework = render._framework()
        project_node = _node(root.lstat())
        source = _root(root / request.source_root)
        source_node = _node(source.lstat())
        state_node = _private_directory(state)
        target = state / "tree-html" / target_identity.digest
        target_node = _private_directory(target)

        def lifecycle_current():
            require_declaration_current()
            if (
                render._framework() != framework
                or _node(_root(root).lstat()) != project_node
                or _node(_root(source).lstat()) != source_node
                or _private_directory(state) != state_node
                or _private_directory(target) != target_node
                or _node(os.fstat(held_lock)) != lock_node
                or _node(lock.lstat()) != lock_node
            ):
                raise ValueError("html.tree.recovery-lifecycle-custody-changed")

        with _observe_html_tree_recovery_candidate(
            root,
            declaration,
            state_root=state,
            require_declaration_current=require_declaration_current,
        ) as candidate:
            original = candidate.plan
            if canonical_identity(original) != acknowledged_plan_identity:
                raise ValueError("html.tree.recovery-plan-acknowledgement-mismatch")
            record = _candidate_record(candidate)
            _intent, intent_current = effects.enter_context(
                observe_initial_html_tree_intent(
                    target / "intent.json",
                    require_current=lifecycle_current,
                    expected_identity=ContentIdentity.parse_uri(
                        original["original_plan_identity"]
                    ),
                )
            )
            _journal, journal_current = effects.enter_context(
                observe_html_tree_journal(
                    target / "journal",
                    expected_prepared_identity=record["prepared_identity"],
                    max_memory_bytes=JOURNAL_OBSERVATION_MEMORY_RESERVATION,
                )
            )

            def evidence_current():
                lifecycle_current()
                intent_current()
                journal_current()

            authorization = effects.enter_context(
                _authorize_recovery_publication(
                    candidate,
                    acknowledged_plan_identity,
                    require_lifecycle_current=evidence_current,
                )
            )
            staged = record["recorded"].staged
            checkpoint = record["checkpoint"]
            controls = (
                checkpoint["namespace_owner"]["signature"][2]
                + checkpoint["stage"]["owner"]["signature"][2]
            )
            base_storage = (
                2 * (staged.page_bytes + staged.metadata_bytes)
                + custody_reservations(staged)[1]
                + JOURNAL_STORAGE_RESERVATION
                + record["intent_bytes"]
                + controls
                + min(65536, request.limits.max_page_bytes)
            )
            available = request.limits.max_retained_generation_bytes - base_storage
            if available < JOURNAL_STORAGE_RESERVATION:
                raise ValueError("html.tree.recovery-attempt-storage-policy-exceeded")
            attempt_name, attempt_path = _attempt(
                target / "recoveries",
                maximum_bytes=available,
                require_current=evidence_current,
            )
            append, recovery_current = effects.enter_context(
                initial_html_tree_journal(
                    attempt_path / "journal",
                    prepared_data={
                        "operation": "recover-initial",
                        "recovery_plan_identity": acknowledged_plan_identity.uri,
                        "original_plan_identity": original["original_plan_identity"],
                        "target_identity": target_identity.uri,
                        "checkpoint_identity": original["checkpoint_identity"],
                        "generation_state": original["generation_state"],
                    },
                    require_current=evidence_current,
                )
            )
            append(
                "output-reserved",
                {
                    "namespace_node": checkpoint["namespace_node"],
                    "generation_state": original["generation_state"],
                },
            )
            namespace = root / request.namespace_path
            wrapper = namespace / checkpoint["stage"]["name"]
            generation = namespace / ("g-" + staged.manifest.digest)
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            namespace_fd = os.open(namespace, flags)
            effects.callback(os.close, namespace_fd)
            wrapper_fd = os.open(wrapper, flags)
            effects.callback(os.close, wrapper_fd)
            record = None  # Only bounded metadata and real parent FDs survive.
        evidence_current()
        recovery_current()
        if original["generation_state"] == "staged":
            for descriptor, path, expected in (
                (namespace_fd, namespace, checkpoint["namespace_node"]),
                (wrapper_fd, wrapper, checkpoint["stage"]["node"]),
            ):
                if (
                    _local_identity_wire(_node(os.fstat(descriptor))) != expected
                    or _local_identity_wire(_node(_root(path).lstat())) != expected
                ):
                    raise ValueError("html.tree.recovery-move-parent-changed")
            expected = _node((wrapper / "payload").lstat())
            if _local_identity_wire(expected) != checkpoint["stage"]["payload_node"]:
                raise ValueError("html.tree.recovery-move-payload-changed")
            publish_directory_between_owned_parents_exclusive(
                wrapper / "payload",
                generation,
                expected_source=expected[:3],
                expected_source_parent=_node(os.fstat(wrapper_fd))[:3],
                expected_destination_parent=_node(os.fstat(namespace_fd))[:3],
            )
            os.fsync(wrapper_fd)
            os.fsync(namespace_fd)
        with _observe_html_tree_recovery_candidate(
            root,
            declaration,
            state_root=state,
            require_declaration_current=require_declaration_current,
        ) as current:
            _same_transition_plan(original, current.plan)
        content = _initial_index(request, staged)
        pending = None
        pending_contexts = ExitStack()

        def index_staged(path, written):
            nonlocal pending
            pending = pending_contexts.enter_context(
                _observe_owned_recovery_index(authorization, path, written)
            )
            append(
                "generation-staged",
                {
                    "generation_manifest": staged.manifest.to_dict(),
                    "generation_node": _local_identity_wire(_node(generation.lstat())),
                    "index": pending.to_dict(),
                },
            )
            os.fsync(namespace_fd)

        def before_commit():
            if pending is None:
                raise ValueError("html.tree.actual-recovery-index-required")
            recovery_current()
            with _observe_html_tree_recovery_candidate(
                root,
                declaration,
                state_root=state,
                require_declaration_current=require_declaration_current,
                _index_observation=pending,
            ) as current:
                _same_transition_plan(original, current.plan)
            evidence_current()
            pending.require_current()

        try:
            created = publish_html(
                root / request.index_path,
                content,
                None,
                revalidate=before_commit,
                maximum_bytes=min(65536, request.limits.max_page_bytes),
                return_snapshot=True,
                temporary_parent=namespace,
                revalidate_staged=index_staged,
            )
        finally:
            pending_contexts.__exit__(*sys.exc_info())
        output_fd = os.open(root / request.output_root, flags)
        try:
            os.fsync(output_fd)
        finally:
            os.close(output_fd)
        with _observe_owned_recovery_index(
            authorization, root / request.index_path, created, committed=True
        ) as committed:
            with _observe_html_tree_recovery_candidate(
                root,
                declaration,
                state_root=state,
                require_declaration_current=require_declaration_current,
                _index_observation=committed,
            ) as current:
                _same_transition_plan(original, current.plan)
                current.require_current()
                result = {
                    "schema": "literate-ai/retained-tree-html-recovery-result@1",
                    "plan_identity": acknowledged_plan_identity.uri,
                    "original_plan_identity": original["original_plan_identity"],
                    "request_identity": request.identity.uri,
                    "generation_manifest": staged.manifest.to_dict(),
                    "source_identity": current.plan["source_identity"],
                    "index_path": request.index_path,
                    "index_identity": "sha256:"
                    + hashlib.sha256(created.content).hexdigest(),
                    "index_signature": _local_identity_wire(created.signature),
                    "page_count": staged.page_count,
                    "page_bytes": staged.page_bytes,
                    "recovery_attempt": attempt_name,
                    "published": True,
                    "recovered": True,
                    "original_journal_preserved": True,
                    "current_state_verified": True,
                }
                append("published", result)
                current.require_current()
                committed.require_current()
            committed.require_current()
        evidence_current()
        recovery_current()
    return result
