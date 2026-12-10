"""Freshly acknowledged continuation with new durable evidence and native custody.

Previous journals remain frozen. This is cooperative native filesystem custody,
not isolation from a hostile process with the operator's own privileges.
"""

from __future__ import annotations

import hashlib
import json
import os
import weakref
from contextlib import ExitStack, contextmanager
from pathlib import Path

from literate_ai._cache_lock import cache_lock_path, exclusive_cache_lock
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from . import html_tree_render as render
from .exclusive_directory import _native_rename
from .html_publication import OutputSnapshot, _signature, read_output
from .html_tree_continuation_plan import (
    _STEPS,
    _continuation_record,
    _observe_html_tree_continuation_candidate,
    plan_html_tree_continuation,
)
from .html_tree_file_custody import custody_reservations
from .html_tree_intent import (
    MAX_HTML_TREE_INTENT_BYTES,
    observe_initial_html_tree_intent,
    retain_initial_html_tree_intent,
)
from .html_tree_journal import JOURNAL_STORAGE_RESERVATION, initial_html_tree_journal
from .html_tree_journal_observation import (
    JOURNAL_OBSERVATION_MEMORY_RESERVATION,
    _private_directory,
    observe_html_tree_journal,
)
from .html_tree_output_initialization import _node
from .html_tree_recovery_apply import _attempt
from .html_tree_recovery_plan import _candidate_record
from .html_tree_restart_observation import _members
from .repository_refresh import _local_identity_wire
from .retained_project_inputs import _root

_ISSUER = object()
_TRANSACTIONS = weakref.WeakKeyDictionary()


def _transaction(value):
    if type(value) is not HtmlTreeContinuationTransaction or value not in _TRANSACTIONS:
        raise ValueError("html.tree.continuation-transaction-ended")
    record = _TRANSACTIONS[value]
    record["current"]()
    return record


class HtmlTreeContinuationTransaction:
    __slots__ = ("__weakref__",)

    def __init__(self, *, _issuer):
        if _issuer is not _ISSUER:
            raise TypeError("html.tree.original-continuation-transaction-required")

    def require_current(self):
        _transaction(self)

    def __copy__(self):
        raise TypeError("continuation transactions cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("continuation transactions cannot be copied")

    def __reduce__(self):
        raise TypeError("continuation transactions cannot be restored")

    def complete(self):
        record = _transaction(self)
        if record["completed"]:
            raise ValueError("html.tree.continuation-already-completed")
        if record["cleanup_replay"]:
            from .html_tree_cleanup_replay_apply import _complete_cleanup_replay

            return _complete_cleanup_replay(record)
        record["verify_source"]()
        if record["state"] == "pending":
            record["current"]()
            os.link(
                record["temporary_name"],
                record["index"].name,
                src_dir_fd=record["namespace_fd"],
                dst_dir_fd=record["output_fd"],
                follow_symlinks=False,
            )
            record["refresh"]("linked")
            os.fsync(record["output_fd"])
            os.fsync(record["namespace_fd"])
            record["verify_source"]()
        if record["state"] == "linked":
            name = ".litai-html-cleanup-" + record["attempt"]
            os.mkdir(name, 0o700, dir_fd=record["namespace_fd"])
            descriptor = os.open(
                name, record["directory_flags"], dir_fd=record["namespace_fd"]
            )
            record["effects"].callback(os.close, descriptor)
            cleanup = record["namespace"] / name
            node = _private_directory(cleanup)
            if _node(os.fstat(descriptor)) != node:
                raise ValueError("html.tree.continuation-cleanup-directory-changed")
            _members(descriptor, set())
            record["cleanup"] = (cleanup, descriptor, node)
            os.fsync(record["namespace_fd"])
            record["append"](
                "generation-staged",
                {
                    "generation_manifest": record["plan"]["generation_manifest"],
                    "index_observation": record["observation"](),
                    "cleanup": {
                        "name": name,
                        "node": _local_identity_wire(node),
                        "file": "index",
                    },
                },
            )
            record["current"]()
            _native_rename(
                record["namespace_fd"],
                os.fsencode(record["temporary_name"]),
                b"index",
                descriptor,
            )
            os.fsync(descriptor)
            os.fsync(record["namespace_fd"])
            # The atomic move may have encountered a non-cooperative source-name
            # replacement. Restore it without replacement; never delete it.
            moved = os.stat("index", dir_fd=descriptor, follow_symlinks=False)
            if (
                _local_identity_wire(_node(moved))
                != record["plan"]["index_observation"]["node"]
            ):
                try:
                    _native_rename(
                        descriptor,
                        b"index",
                        os.fsencode(record["temporary_name"]),
                        record["namespace_fd"],
                    )
                    os.fsync(descriptor)
                    os.fsync(record["namespace_fd"])
                except OSError:
                    pass  # Both names remain preserved if restoration collides.
                raise ValueError("html.tree.continuation-temporary-replaced")
            record["refresh"]("quarantined")
            record["current"]()
            os.unlink("index", dir_fd=descriptor)
            os.fsync(descriptor)
            record["refresh"]("cleanup-empty")
            record["current"]()
            os.rmdir(name, dir_fd=record["namespace_fd"])
            record["cleanup"] = None
            os.fsync(record["namespace_fd"])
            record["refresh"]("committed-unrecorded")
        else:
            record["append"](
                "generation-staged",
                {
                    "generation_manifest": record["plan"]["generation_manifest"],
                    "index_observation": record["observation"](),
                    "cleanup": None,
                },
            )
        record["verify_source"]()
        plan, snapshot, staged = record["plan"], record["snapshot"], record["staged"]
        result = {
            "schema": "literate-ai/retained-tree-html-continuation-result@1",
            "plan_identity": record["acknowledgement"].uri,
            "original_plan_identity": plan["original_plan_identity"],
            "previous_recovery_attempt": plan["recovery_attempt"],
            "recovery_attempt": record["attempt"],
            "request_identity": plan["request_identity"],
            "source_identity": plan["source_identity"],
            "generation_manifest": plan["generation_manifest"],
            "index_path": record["request"].index_path,
            "index_identity": "sha256:" + hashlib.sha256(snapshot.content).hexdigest(),
            "index_signature": _local_identity_wire(snapshot.signature),
            "page_count": staged.page_count,
            "page_bytes": staged.page_bytes,
            "published": True,
            "continued": True,
            "original_journal_preserved": True,
            "previous_attempt_preserved": True,
            "current_state_verified": True,
        }
        record["append"]("published", result)
        record["completed"] = True
        return result


@contextmanager
def _open_continuation_transaction(
    root,
    declaration,
    *,
    attempt,
    acknowledged_plan_identity,
    state_root,
    require_declaration_current,
    _cleanup_replay=False,
):
    if not isinstance(acknowledged_plan_identity, ContentIdentity):
        raise TypeError("html.tree.typed-continuation-acknowledgement-required")
    root, state = _root(Path(root)), _root(Path(state_root))
    planned = plan_html_tree_continuation(
        root,
        declaration,
        attempt=attempt,
        state_root=state,
        require_declaration_current=require_declaration_current,
    )
    if canonical_identity(planned) != acknowledged_plan_identity:
        raise ValueError("html.tree.continuation-plan-acknowledgement-mismatch")
    if _cleanup_replay is None:
        _cleanup_replay = (
            planned["schema"] == "literate-ai/retained-tree-html-cleanup-replay-plan@1"
        )
    expected_schema = (
        "literate-ai/retained-tree-html-cleanup-replay-plan@1"
        if _cleanup_replay
        else "literate-ai/retained-tree-html-continuation-plan@1"
    )
    if planned["schema"] != expected_schema:
        raise ValueError("html.tree.cleanup-replay-apply-unavailable")
    target_identity = ContentIdentity.parse_uri(planned["target_identity"])
    request = declaration.resolve(render._renderer_identity(render._framework()))
    lock = cache_lock_path(
        state, root / request.index_path, target_identity.digest, "publication.lock"
    )
    held = []

    def locked(descriptor):
        held.append((descriptor, _node(os.fstat(descriptor))))

    issued = None
    with (
        exclusive_cache_lock(lock, timeout_seconds=0, on_locked=locked),
        ExitStack() as effects,
    ):
        framework = render._framework()
        project_node, source_node = (
            _node(root.lstat()),
            _node(_root(root / request.source_root).lstat()),
        )
        target = state / "tree-html" / target_identity.digest
        state_node, target_node = _private_directory(state), _private_directory(target)
        process = os.getpid()

        def lifecycle_current():
            require_declaration_current()
            if (
                os.getpid() != process
                or render._framework() != framework
                or _node(_root(root).lstat()) != project_node
                or _node(_root(root / request.source_root).lstat()) != source_node
                or _private_directory(state) != state_node
                or _private_directory(target) != target_node
                or _node(os.fstat(held[0][0])) != held[0][1]
                or _node(lock.lstat()) != held[0][1]
            ):
                raise ValueError("html.tree.continuation-lifecycle-custody-changed")

        with _observe_html_tree_continuation_candidate(
            root,
            declaration,
            attempt=attempt,
            state_root=state,
            require_declaration_current=require_declaration_current,
        ) as candidate:
            plan = candidate.plan
            if canonical_identity(plan) != acknowledged_plan_identity:
                raise ValueError("html.tree.continuation-plan-acknowledgement-mismatch")
            candidate.require_current()
            base = _candidate_record(_continuation_record(candidate)["base"])
            checkpoint, staged = base["checkpoint"], base["recorded"].staged
            original_intent, original_intent_current = effects.enter_context(
                observe_initial_html_tree_intent(
                    target / "intent.json",
                    require_current=lifecycle_current,
                    expected_identity=ContentIdentity.parse_uri(
                        plan["original_plan_identity"]
                    ),
                )
            )
            _original, original_journal_current = effects.enter_context(
                observe_html_tree_journal(
                    target / "journal",
                    expected_prepared_identity=base["prepared_identity"],
                    max_memory_bytes=JOURNAL_OBSERVATION_MEMORY_RESERVATION,
                )
            )
            evidence = base["status_evidence"]
            previous, previous_current = effects.enter_context(
                observe_html_tree_journal(
                    target / "recoveries" / attempt / "journal",
                    expected_prepared_identity=canonical_identity(evidence.prepared),
                    max_memory_bytes=JOURNAL_OBSERVATION_MEMORY_RESERVATION,
                )
            )
            if (
                list(previous.record_identities)
                != plan["recovery_journal_record_identities"]
            ):
                raise ValueError("html.tree.continuation-previous-journal-differs")

            frozen_checks = [
                original_intent_current,
                original_journal_current,
                previous_current,
            ]
            previous_directories = [
                (
                    target / "recoveries" / attempt,
                    {"journal", "intent.json"} if _cleanup_replay else {"journal"},
                )
            ]
            if _cleanup_replay:
                retained, retained_current = effects.enter_context(
                    observe_initial_html_tree_intent(
                        target / "recoveries" / attempt / "intent.json",
                        require_current=lifecycle_current,
                        expected_identity=ContentIdentity.parse_uri(
                            plan["recovery_intent"]["identity"]
                        ),
                    )
                )
                if canonical_json_bytes(_local_identity_wire(retained.signature)) != (
                    canonical_json_bytes(plan["recovery_intent"]["signature"])
                ):
                    raise ValueError("html.tree.cleanup-replay-intent-differs")
                bootstrap, bootstrap_current = effects.enter_context(
                    observe_html_tree_journal(
                        target
                        / "recoveries"
                        / plan["bootstrap_recovery_attempt"]
                        / "journal",
                        expected_prepared_identity=canonical_identity(
                            evidence.previous.prepared
                        ),
                        max_memory_bytes=JOURNAL_OBSERVATION_MEMORY_RESERVATION,
                    )
                )
                if (
                    list(bootstrap.record_identities)
                    != (plan["bootstrap_recovery_journal_record_identities"])
                ):
                    raise ValueError("html.tree.cleanup-replay-bootstrap-differs")
                frozen_checks.extend((retained_current, bootstrap_current))
                previous_directories.append(
                    (
                        target / "recoveries" / plan["bootstrap_recovery_attempt"],
                        {"journal"},
                    )
                )
                # A replay selected through a newer history still needs every
                # intermediate witness after the read-only candidate closes.
                for ancestor in getattr(evidence, "chain_evidence", ())[1:]:
                    ancestor_path = target / "recoveries" / ancestor.attempt
                    ancestor_intent, ancestor_intent_current = effects.enter_context(
                        observe_initial_html_tree_intent(
                            ancestor_path / "intent.json",
                            require_current=lifecycle_current,
                            expected_identity=ancestor.retained_intent.identity,
                        )
                    )
                    ancestor_journal, ancestor_journal_current = effects.enter_context(
                        observe_html_tree_journal(
                            ancestor_path / "journal",
                            expected_prepared_identity=canonical_identity(
                                ancestor.prepared
                            ),
                            max_memory_bytes=JOURNAL_OBSERVATION_MEMORY_RESERVATION,
                        )
                    )
                    if (
                        ancestor_intent.signature != ancestor.retained_intent.signature
                        or ancestor_journal.record_identities
                        != ancestor.journal.record_identities
                    ):
                        raise ValueError("html.tree.cleanup-replay-ancestor-differs")
                    frozen_checks.extend(
                        (ancestor_intent_current, ancestor_journal_current)
                    )
                    previous_directories.append(
                        (ancestor_path, {"intent.json", "journal"})
                    )

            frozen_paths = []
            for directory, members in previous_directories:
                fd = os.open(
                    directory,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                )
                effects.callback(os.close, fd)
                node = _private_directory(directory)
                if _node(os.fstat(fd)) != node:
                    raise ValueError(
                        "html.tree.continuation-previous-directory-changed"
                    )
                frozen_paths.append((directory, fd, node, members))

            def frozen_current():
                lifecycle_current()
                for check in frozen_checks:
                    check()
                for directory, fd, node, members in frozen_paths:
                    if (
                        _private_directory(directory) != node
                        or _node(os.fstat(fd)) != node
                    ):
                        raise ValueError(
                            "html.tree.continuation-previous-directory-changed"
                        )
                    _members(fd, members)

            controls = (
                checkpoint["namespace_owner"]["signature"][2]
                + checkpoint["stage"]["owner"]["signature"][2]
            )
            base_storage = (
                2 * (staged.page_bytes + staged.metadata_bytes)
                + custody_reservations(staged)[1]
                + JOURNAL_STORAGE_RESERVATION
                + len(original_intent.content)
                + controls
                + min(65536, request.limits.max_page_bytes)
            )
            name, path = _attempt(
                target / "recoveries",
                maximum_bytes=request.limits.max_retained_generation_bytes
                - base_storage,
                require_current=frozen_current,
                new_intent_bytes=MAX_HTML_TREE_INTENT_BYTES,
            )
            intent, intent_current = effects.enter_context(
                retain_initial_html_tree_intent(
                    path / "intent.json",
                    canonical_json_bytes(plan),
                    expected_identity=acknowledged_plan_identity,
                    require_current=frozen_current,
                )
            )

            def evidence_current():
                frozen_current()
                intent_current()

            append, journal_current = effects.enter_context(
                initial_html_tree_journal(
                    path / "journal",
                    prepared_data={
                        "operation": "replay-cleanup"
                        if _cleanup_replay
                        else "continue-recovery",
                        "continuation_plan_identity": acknowledged_plan_identity.uri,
                        "original_plan_identity": plan["original_plan_identity"],
                        "target_identity": plan["target_identity"],
                        "previous_recovery_attempt": attempt,
                        "intent_signature": _local_identity_wire(intent.signature),
                    },
                    require_current=evidence_current,
                )
            )
            reservation = {
                "namespace_node": checkpoint["namespace_node"],
                "index_observation": plan["index_observation"],
            }
            if _cleanup_replay:
                reservation["cleanup_observation"] = plan["cleanup_observation"]
            append("output-reserved", reservation)
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            attempt_fd = os.open(path, flags)
            effects.callback(os.close, attempt_fd)
            attempt_node = _private_directory(path)
            if _node(os.fstat(attempt_fd)) != attempt_node:
                raise ValueError("html.tree.continuation-attempt-directory-changed")
            namespace, index = root / request.namespace_path, root / request.index_path
            parents = {}
            for parent, expected in (
                (namespace, checkpoint["namespace_node"]),
                (index.parent, checkpoint["output_node"]),
            ):
                descriptor = os.open(_root(parent), flags)
                effects.callback(os.close, descriptor)
                if _local_identity_wire(_node(os.fstat(descriptor))) != expected:
                    raise ValueError("html.tree.continuation-index-parent-differs")
                parents[parent] = (descriptor, expected)
            temporary_name = plan["index_observation"]["temporary_name"]
            initial_path = (
                namespace / temporary_name
                if plan["index_observation"]["index_state"] == "pending"
                else index
            )
            descriptor = os.open(
                initial_path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                dir_fd=parents[initial_path.parent][0],
            )
            effects.callback(os.close, descriptor)
            snapshot = read_output(
                initial_path, maximum_bytes=min(65536, request.limits.max_page_bytes)
            )
            if (
                snapshot is None
                or _local_identity_wire(snapshot.signature)
                != plan["index_observation"]["current_signature"]
                or "sha256:" + hashlib.sha256(snapshot.content).hexdigest()
                != plan["index_observation"]["identity"]
                or _local_identity_wire(_node(os.fstat(descriptor)))
                != plan["index_observation"]["node"]
            ):
                raise ValueError("html.tree.continuation-index-snapshot-differs")
            record = {
                "plan": plan,
                "acknowledgement": acknowledged_plan_identity,
                "snapshot": snapshot,
                "state": plan["index_observation"]["index_state"],
                "attempt": name,
                "request": request,
                "staged": staged,
                "namespace": namespace,
                "index": index,
                "temporary_name": temporary_name,
                "namespace_fd": parents[namespace][0],
                "output_fd": parents[index.parent][0],
                "effects": effects,
                "append": append,
                "cleanup": None,
                "directory_flags": flags,
                "completed": False,
                "cleanup_replay": _cleanup_replay,
            }
            if _cleanup_replay:
                cleanup_description = plan["cleanup_observation"]
                record["cleanup_path"] = namespace / cleanup_description["name"]
                if cleanup_description["state"] != "absent":
                    cleanup_fd = os.open(
                        cleanup_description["name"],
                        flags,
                        dir_fd=parents[namespace][0],
                    )
                    effects.callback(os.close, cleanup_fd)
                    cleanup_stat = os.fstat(cleanup_fd)
                    if canonical_json_bytes(
                        _local_identity_wire(_node(cleanup_stat))
                    ) != (canonical_json_bytes(cleanup_description["node"])):
                        raise ValueError("html.tree.cleanup-replay-directory-differs")
                    record["cleanup"] = (
                        record["cleanup_path"],
                        cleanup_fd,
                        _node(cleanup_stat),
                    )
                    record["cleanup_signature"] = _signature(cleanup_stat)
                    record["cleanup_links"] = cleanup_stat.st_nlink
                    if (
                        _local_identity_wire(record["cleanup_signature"])
                        != cleanup_description["directory_signature"]
                        or record["cleanup_links"]
                        != cleanup_description["directory_link_count"]
                    ):
                        raise ValueError("html.tree.cleanup-replay-directory-differs")
                record["state"] = (
                    "quarantined"
                    if cleanup_description["state"] == "with-file"
                    else "cleanup-empty"
                    if record["state"] == "committed-unrecorded"
                    and cleanup_description["state"] == "empty"
                    else record["state"]
                )

            def native_current():
                journal_current()
                if (
                    _node(os.fstat(attempt_fd)) != attempt_node
                    or _private_directory(path) != attempt_node
                ):
                    raise ValueError("html.tree.continuation-attempt-directory-changed")
                _members(attempt_fd, {"intent.json", "journal"})
                for parent, (fd, expected) in parents.items():
                    if (
                        _local_identity_wire(_node(_root(parent).lstat())) != expected
                        or _local_identity_wire(_node(os.fstat(fd))) != expected
                    ):
                        raise ValueError("html.tree.continuation-index-parent-changed")
                current_state = record["state"]
                cleanup = record["cleanup"]
                if cleanup is not None:
                    cleanup_path, cleanup_fd, cleanup_node = cleanup
                    if (
                        _private_directory(cleanup_path) != cleanup_node
                        or _node(os.fstat(cleanup_fd)) != cleanup_node
                    ):
                        raise ValueError(
                            "html.tree.continuation-cleanup-directory-changed"
                        )
                    _members(
                        cleanup_fd,
                        {"index"} if current_state == "quarantined" else set(),
                    )
                    if _cleanup_replay and (
                        _signature(os.fstat(cleanup_fd)) != record["cleanup_signature"]
                        or _signature(cleanup_path.lstat())
                        != record["cleanup_signature"]
                        or os.fstat(cleanup_fd).st_nlink != record["cleanup_links"]
                        or cleanup_path.lstat().st_nlink != record["cleanup_links"]
                    ):
                        raise ValueError("html.tree.cleanup-replay-directory-changed")
                elif _cleanup_replay and os.path.lexists(record["cleanup_path"]):
                    raise ValueError("html.tree.cleanup-replay-directory-changed")
                temporary = (
                    cleanup[0] / "index"
                    if current_state == "quarantined"
                    else namespace / temporary_name
                )
                expected = record["snapshot"]
                links = 2 if current_state in {"linked", "quarantined"} else 1
                opened = os.fstat(descriptor)
                if (
                    _local_identity_wire(_node(opened))
                    != plan["index_observation"]["node"]
                    or _signature(opened) != expected.signature
                    or opened.st_nlink != links
                ):
                    raise ValueError("html.tree.continuation-index-custody-changed")
                for selected, wanted in (
                    (index, None if current_state == "pending" else expected),
                    (
                        temporary,
                        expected
                        if current_state in {"pending", "linked", "quarantined"}
                        else None,
                    ),
                ):
                    if (
                        read_output(
                            selected,
                            maximum_bytes=min(65536, request.limits.max_page_bytes),
                        )
                        != wanted
                    ):
                        raise ValueError("html.tree.continuation-index-custody-changed")
                if current_state == "quarantined" and os.path.lexists(
                    namespace / temporary_name
                ):
                    raise ValueError("html.tree.continuation-temporary-replaced")

            def refresh(new_state):
                previous_snapshot = record["snapshot"]
                value = os.fstat(descriptor)
                if (
                    _local_identity_wire(_node(value))
                    != plan["index_observation"]["node"]
                    or _signature(value)[:4] != previous_snapshot.signature[:4]
                    or _signature(value)[-1] != previous_snapshot.signature[-1]
                ):
                    raise ValueError("html.tree.continuation-index-inode-differs")
                record["state"] = new_state
                record["snapshot"] = OutputSnapshot(
                    _signature(value), previous_snapshot.content
                )
                if _cleanup_replay and record["cleanup"] is not None:
                    directory = os.fstat(record["cleanup"][1])
                    record["cleanup_signature"] = _signature(directory)
                    record["cleanup_links"] = directory.st_nlink
                native_current()

            def observation():
                result = json.loads(canonical_json_bytes(plan["index_observation"]))
                result.update(
                    current_signature=_local_identity_wire(
                        record["snapshot"].signature
                    ),
                    index_state="linked"
                    if record["state"] == "quarantined"
                    else "committed-unrecorded"
                    if record["state"] == "cleanup-empty"
                    else record["state"],
                    link_count=2 if record["state"] in {"linked", "quarantined"} else 1,
                )
                return result

            def cleanup_observation():
                result = json.loads(canonical_json_bytes(plan["cleanup_observation"]))
                cleanup = record["cleanup"]
                result.update(
                    state="absent"
                    if cleanup is None
                    else ("with-file" if record["state"] == "quarantined" else "empty"),
                    directory_signature=None
                    if cleanup is None
                    else _local_identity_wire(record["cleanup_signature"]),
                    directory_link_count=None
                    if cleanup is None
                    else record["cleanup_links"],
                )
                return result

            def verify_source():
                native_current()
                with _observe_html_tree_continuation_candidate(
                    root,
                    declaration,
                    attempt=attempt,
                    state_root=state,
                    require_declaration_current=require_declaration_current,
                ) as current:
                    expected = dict(plan, index_observation=observation())
                    if _cleanup_replay:
                        from .html_tree_cleanup_replay_plan import _cleanup_replay_steps

                        actual_cleanup = cleanup_observation()
                        expected.update(
                            cleanup_observation=actual_cleanup,
                            steps=_cleanup_replay_steps(
                                expected["index_observation"]["index_state"],
                                actual_cleanup["state"],
                            ),
                        )
                    else:
                        expected["steps"] = list(_STEPS[record["state"]])
                    if canonical_json_bytes(current.plan) != canonical_json_bytes(
                        expected
                    ):
                        raise ValueError(
                            "html.tree.continuation-source-transition-differs"
                        )
                native_current()

            record.update(
                current=native_current,
                refresh=refresh,
                observation=observation,
                verify_source=verify_source,
                cleanup_observation=cleanup_observation,
            )
            native_current()
            issued = HtmlTreeContinuationTransaction(_issuer=_ISSUER)
            # No closed source/generation graph is retained by the new operation.
            candidate = base = evidence = ancestor = None
        _TRANSACTIONS[issued] = record
        try:
            yield issued
            if record["completed"]:
                verify_source()
            native_current()
        finally:
            _TRANSACTIONS.pop(issued, None)


def apply_html_tree_continuation(
    root,
    declaration,
    *,
    attempt,
    acknowledged_plan_identity,
    state_root,
    require_declaration_current,
):
    with _open_continuation_transaction(
        root,
        declaration,
        attempt=attempt,
        acknowledged_plan_identity=acknowledged_plan_identity,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
    ) as transaction:
        result = transaction.complete()
    return result


def apply_html_tree_recovery_attempt(
    root,
    declaration,
    *,
    attempt,
    acknowledged_plan_identity,
    state_root,
    require_declaration_current,
):
    """Dispatch a freshly planned recovery kind without widening the old writer."""
    with _open_continuation_transaction(
        root,
        declaration,
        attempt=attempt,
        acknowledged_plan_identity=acknowledged_plan_identity,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
        _cleanup_replay=None,
    ) as transaction:
        result = transaction.complete()
    return result
