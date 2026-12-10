"""Bounded cold replay history joined to original, current native custody."""

from __future__ import annotations

import json
import os
import re
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace

from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes

from .html_tree_cleanup_replay_plan import _cleanup_replay_additions
from .html_tree_file_custody import _integer_wire
from .html_tree_intent import (
    HTML_TREE_INTENT_MEMORY_RESERVATION,
    MAX_HTML_TREE_INTENT_BYTES,
    observe_initial_html_tree_intent,
)
from .html_tree_journal import JOURNAL_STORAGE_RESERVATION
from .html_tree_journal_observation import (
    JOURNAL_OBSERVATION_MEMORY_RESERVATION,
    _private_directory,
    observe_html_tree_journal,
)
from .html_tree_output_initialization import _node
from .html_tree_recovery_status import _StatusEvidence
from .html_tree_restart_observation import _members
from .repository_refresh import _local_identity_wire

_RANK = {
    ("linked", "empty"): 0,
    ("linked", "with-file"): 1,
    ("committed-unrecorded", "empty"): 2,
    ("committed-unrecorded", "absent"): 3,
}
# Reserve independent frozen intent/journal witnesses for a future acknowledged
# writer as well as the active reader. A status observation never issues them.
_FROZEN_MEMORY = (
    HTML_TREE_INTENT_MEMORY_RESERVATION + JOURNAL_OBSERVATION_MEMORY_RESERVATION
)
_NODE_STORAGE = MAX_HTML_TREE_INTENT_BYTES + JOURNAL_STORAGE_RESERVATION


def _historical_cleanup(retained, current, historical_index, current_index):
    if type(retained) is not dict:
        raise ValueError("html.tree.cleanup-replay-retained-cleanup-invalid")
    past = _RANK.get((historical_index["index_state"], retained.get("state")))
    actual = _RANK.get((current_index["index_state"], current["state"]))
    expected = dict(
        current,
        state=retained.get("state"),
        directory_signature=retained.get("directory_signature"),
        directory_link_count=retained.get("directory_link_count"),
    )
    if (
        past is None
        or actual is None
        or past > actual
        or canonical_json_bytes(expected) != canonical_json_bytes(retained)
    ):
        raise ValueError("html.tree.cleanup-replay-retained-cleanup-differs")
    if retained["state"] == "absent":
        if (
            retained["directory_signature"] is not None
            or retained["directory_link_count"] is not None
        ):
            raise ValueError("html.tree.cleanup-replay-retained-cleanup-invalid")
    else:
        signature = retained["directory_signature"]
        links = retained["directory_link_count"]
        if (
            type(signature) is not list
            or len(signature) != 6
            or not all(_integer_wire(value) for value in signature)
            or canonical_json_bytes([signature[0], signature[1], signature[5]])
            != canonical_json_bytes(current["node"][:3])
            or type(links) is not int
            or links < 2
        ):
            raise ValueError("html.tree.cleanup-replay-retained-cleanup-invalid")
        size = signature[2]
        if (size if type(size) is int else int(size["integer_decimal"])) < 0:
            raise ValueError("html.tree.cleanup-replay-retained-cleanup-invalid")
    if past == actual and canonical_json_bytes(retained) != canonical_json_bytes(
        current
    ):
        raise ValueError("html.tree.cleanup-replay-retained-cleanup-differs")
    return retained


class _CleanupReplayStatusEvidence(_StatusEvidence):
    allows_continuation_plan = False
    allows_replay_prefix = True

    def result(self, plan):
        result = super().result(plan)
        result["cleanup_observation"] = self.cleanup.to_dict()
        return result

    def validate(self, plan, staged):
        from .html_tree_continuation_status import _historical_observation

        self.current()
        self.origin.validate(plan, staged)
        actual = self.index.to_dict()
        cleanup = self.cleanup.to_dict()
        predecessor = self.origin
        for node in reversed(self.nodes):
            if predecessor.published is not None:
                raise ValueError("html.tree.cleanup-replay-completed-predecessor")
            historical = _historical_observation(
                node.intent.get("index_observation"),
                actual,
                allow_link_clock_transition=cleanup["state"] == "with-file",
            )
            historical_cleanup = _historical_cleanup(
                node.intent.get("cleanup_observation"),
                cleanup,
                historical,
                actual,
            )
            expected = dict(plan)
            expected.update(
                _cleanup_replay_additions(
                    predecessor,
                    predecessor.attempt,
                    historical,
                    cleanup_observation=historical_cleanup,
                )
            )
            if canonical_json_bytes(expected) != node.intent_bytes:
                raise ValueError("html.tree.cleanup-replay-retained-plan-differs")
            rows = [
                json.loads(raw)["data"] for raw in node.journal.complete_record_contents
            ]
            if len(rows) > 1 and canonical_json_bytes(rows[1]) != canonical_json_bytes(
                {
                    "namespace_node": self.checkpoint["namespace_node"],
                    "index_observation": historical,
                    "cleanup_observation": historical_cleanup,
                }
            ):
                raise ValueError("html.tree.cleanup-replay-reservation-differs")
            if len(rows) > 2 and canonical_json_bytes(rows[2]) != canonical_json_bytes(
                {
                    "generation_manifest": plan["generation_manifest"],
                    "index_observation": historical,
                    "cleanup_observation": historical_cleanup,
                }
            ):
                raise ValueError("html.tree.cleanup-replay-stage-differs")
            if node.published is not None:
                expected_result = {
                    "schema": "literate-ai/retained-tree-html-cleanup-replay-result@1",
                    "plan_identity": node.retained_intent.identity.uri,
                    "original_plan_identity": plan["original_plan_identity"],
                    "previous_recovery_attempt": node.intent["recovery_attempt"],
                    "bootstrap_recovery_attempt": self.bootstrap_recovery_attempt,
                    "recovery_attempt": node.attempt,
                    "request_identity": plan["request_identity"],
                    "source_identity": plan["source_identity"],
                    "generation_manifest": plan["generation_manifest"],
                    "index_path": self.request.index_path,
                    "index_identity": actual["identity"],
                    "index_signature": actual["current_signature"],
                    "page_count": staged.page_count,
                    "page_bytes": staged.page_bytes,
                    "published": True,
                    "cleanup_replayed": True,
                    "cleanup_removed": True,
                    "original_journal_preserved": True,
                    "previous_attempt_preserved": True,
                    "current_state_verified": True,
                }
                if (
                    cleanup["state"] != "absent"
                    or actual["index_state"] != "committed-unrecorded"
                    or canonical_json_bytes(node.published)
                    != canonical_json_bytes(expected_result)
                ):
                    raise ValueError(
                        "html.tree.cleanup-replay-completed-result-differs"
                    )
            predecessor = node
        self.current()


@contextmanager
def _peek_intent(target, attempt, require_evidence_current):
    selected = target / "recoveries" / attempt
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    with ExitStack() as stack:
        node = _private_directory(selected)
        fd = os.open(selected, flags)
        stack.callback(os.close, fd)

        def local_current():
            if _private_directory(selected) != node or _node(os.fstat(fd)) != node:
                raise ValueError("html.tree.cleanup-replay-history-path-changed")
            _members(fd, {"intent.json", "journal"})

        require_evidence_current()
        retained, retained_current = stack.enter_context(
            observe_initial_html_tree_intent(
                selected / "intent.json",
                require_current=local_current,
            )
        )
        try:
            body = json.loads(retained.content)
        except (ValueError, TypeError, RecursionError):
            raise ValueError("html.tree.cleanup-replay-intent-invalid") from None
        if type(body) is not dict:
            raise ValueError("html.tree.cleanup-replay-intent-invalid")
        yield retained, body, retained_current


@contextmanager
def _cleanup_replay_status_index_factory(
    *,
    attempt,
    root,
    request,
    target,
    checkpoint,
    original_plan_identity,
    initial_data,
    require_evidence_current,
    available_memory_bytes,
    selected_intent,
    selected_body,
    selected_current,
):
    from .html_tree_continuation_status import (
        CONTINUATION_STATUS_MEMORY_RESERVATION,
        _continuation_status_index_factory,
    )
    from .html_tree_recovery_apply import MAX_RECOVERY_ATTEMPTS

    node_memory = CONTINUATION_STATUS_MEMORY_RESERVATION + _FROZEN_MEMORY
    # The outer dispatcher already charged/opened the selected intent.
    if available_memory_bytes <= node_memory:
        raise ValueError("html.tree.cleanup-replay-history-memory-policy-exceeded")
    nodes, visited = [], set()
    remaining = available_memory_bytes
    current_attempt = attempt
    with ExitStack() as stack:
        while True:
            if (
                current_attempt in visited
                or len(visited) >= MAX_RECOVERY_ATTEMPTS - 1
                or re.fullmatch(r"[0-9a-f]{32}", current_attempt) is None
            ):
                raise ValueError("html.tree.cleanup-replay-history-cycle-or-limit")
            visited.add(current_attempt)
            if (
                remaining <= node_memory
                or (len(nodes) + 1) * _NODE_STORAGE + JOURNAL_STORAGE_RESERVATION
                > request.limits.max_retained_generation_bytes
            ):
                raise ValueError("html.tree.cleanup-replay-history-budget-exceeded")
            if not nodes:
                retained, body, intent_current = (
                    selected_intent,
                    selected_body,
                    selected_current,
                )
            else:
                peek = ExitStack()
                try:
                    retained, body, intent_current = peek.enter_context(
                        _peek_intent(
                            target,
                            current_attempt,
                            require_evidence_current,
                        )
                    )
                    if (
                        body.get("schema")
                        == "literate-ai/retained-tree-html-continuation-plan@1"
                    ):
                        retained = body = intent_current = None
                        break
                    stack.enter_context(peek.pop_all())
                finally:
                    peek.close()
            if (
                body.get("schema")
                != "literate-ai/retained-tree-html-cleanup-replay-plan@1"
            ):
                raise ValueError("html.tree.cleanup-replay-intent-invalid")
            previous = body.get("recovery_attempt")
            if (
                type(previous) is not str
                or re.fullmatch(r"[0-9a-f]{32}", previous) is None
            ):
                raise ValueError("html.tree.cleanup-replay-intent-invalid")
            remaining -= node_memory
            prepared = {
                "operation": "replay-cleanup",
                "continuation_plan_identity": retained.identity.uri,
                "original_plan_identity": original_plan_identity.uri,
                "target_identity": canonical_identity(
                    {
                        "schema": "literate-ai/tree-html-publication-target@1",
                        "project_node": _local_identity_wire(_node(root.lstat())),
                        "index": str(root / request.index_path),
                    }
                ).uri,
                "previous_recovery_attempt": previous,
                "intent_signature": _local_identity_wire(retained.signature),
            }
            journal, journal_current = stack.enter_context(
                observe_html_tree_journal(
                    target / "recoveries" / current_attempt / "journal",
                    expected_prepared_identity=canonical_identity(prepared),
                    max_memory_bytes=JOURNAL_OBSERVATION_MEMORY_RESERVATION,
                )
            )
            nodes.append(
                SimpleNamespace(
                    attempt=current_attempt,
                    retained_intent=retained,
                    intent=body,
                    intent_bytes=retained.content,
                    prepared=prepared,
                    journal=journal,
                    guards=(intent_current, journal_current),
                    published=json.loads(journal.complete_record_contents[3])["data"]
                    if journal.complete_records == 4
                    else None,
                )
            )
            current_attempt = previous

        def history_current():
            for node in nodes:
                for guard in node.guards:
                    guard()

        index, origin = stack.enter_context(
            _continuation_status_index_factory(
                attempt=current_attempt,
                root=root,
                request=request,
                target=target,
                checkpoint=checkpoint,
                original_plan_identity=original_plan_identity,
                initial_data=initial_data,
                require_evidence_current=history_current,
                available_memory_bytes=remaining,
            )
        )
        bootstrap = origin.intent["recovery_attempt"]
        if (
            bootstrap in visited
            or origin.cleanup is None
            or origin.published is not None
            or origin.journal.complete_records != 3
        ):
            raise ValueError("html.tree.cleanup-replay-original-cleanup-required")
        for node in nodes:
            node.previous = origin.previous
            node.cleanup = origin.cleanup
            node.bootstrap_recovery_attempt = bootstrap
        selected = nodes[0]
        result = _CleanupReplayStatusEvidence(
            attempt=attempt,
            prepared=selected.prepared,
            journal=selected.journal,
            current=index.require_current,
            index_state="committed"
            if selected.published is not None
            else origin.index_state,
            published=selected.published,
            request=request,
        )
        result.origin, result.nodes, result.index = origin, tuple(nodes), index
        result.cleanup, result.previous = origin.cleanup, origin.previous
        result.intent, result.retained_intent = (
            selected.intent,
            selected.retained_intent,
        )
        result.bootstrap_recovery_attempt, result.checkpoint = bootstrap, checkpoint
        result.chain_evidence = (*nodes, origin)
        result.additional_memory_bytes = (
            len(nodes) * node_memory + origin.additional_memory_bytes
        )
        result.additional_storage_bytes = (
            len(nodes) + 1
        ) * _NODE_STORAGE + JOURNAL_STORAGE_RESERVATION
        yield index, result
        index.require_current()
