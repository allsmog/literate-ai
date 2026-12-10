"""Read-only joins for new continuation intent/journals and current original output.

Incomplete cleanup custody refuses. This reader does not grant cleanup, restore
the transaction, or admit continued journals as inputs to another writer.
"""

from __future__ import annotations

import json
import os
import re
import stat
from contextlib import ExitStack, contextmanager

from literate_ai.contracts.identity import (
    canonical_identity,
    canonical_json_bytes,
)

from .html_tree_cleanup_observation import (
    CLEANUP_OBSERVATION_MEMORY_RESERVATION,
    _observe_recorded_html_tree_cleanup,
)
from .html_tree_continuation_plan import _STEPS, _continuation_body
from .html_tree_file_custody import _integer_wire
from .html_tree_intent import (
    HTML_TREE_INTENT_MEMORY_RESERVATION,
    observe_initial_html_tree_intent,
)
from .html_tree_journal_observation import (
    JOURNAL_OBSERVATION_MEMORY_RESERVATION,
    _private_directory,
    observe_html_tree_journal,
)
from .html_tree_output_initialization import _node
from .html_tree_recovery_status import _status_index_factory, _StatusEvidence
from .html_tree_restart_observation import _members
from .repository_refresh import _local_identity_wire

CONTINUATION_STATUS_MEMORY_RESERVATION = (
    3 * HTML_TREE_INTENT_MEMORY_RESERVATION
    + JOURNAL_OBSERVATION_MEMORY_RESERVATION
    + 2 * 65536
    + CLEANUP_OBSERVATION_MEMORY_RESERVATION
)
_RANK = {"pending": 0, "linked": 1, "committed-unrecorded": 2}


def _historical_observation(retained, current, *, allow_link_clock_transition=False):
    if type(retained) is not dict or retained.get("index_state") not in _RANK:
        raise ValueError("html.tree.continuation-retained-index-invalid")
    state, actual = retained["index_state"], current["index_state"]
    expected = dict(
        current,
        current_signature=retained.get("current_signature"),
        index_state=state,
        link_count=2 if state == "linked" else 1,
    )
    signature = retained.get("current_signature")
    if (
        canonical_json_bytes(retained) != canonical_json_bytes(expected)
        or type(signature) is not list
        or len(signature) != 6
        or not all(_integer_wire(value) for value in signature)
        or _RANK[state] > _RANK[actual]
        or signature[:4] != current["current_signature"][:4]
        or signature[-1] != current["current_signature"][-1]
        or state == "pending"
        and signature != current["original_signature"]
        or state == actual
        and signature != current["current_signature"]
        and not (allow_link_clock_transition and state == "linked")
    ):
        raise ValueError("html.tree.continuation-retained-index-differs")
    return retained


class _ContinuationStatusEvidence(_StatusEvidence):
    allows_continuation_plan = False
    additional_memory_bytes = CONTINUATION_STATUS_MEMORY_RESERVATION

    def result(self, plan):
        result = super().result(plan)
        if self.cleanup is not None:
            result["cleanup_observation"] = self.cleanup.to_dict()
        return result

    def validate(self, plan, staged):
        self.current()
        self.previous.validate(plan, staged)
        actual = self.index.to_dict()
        allow_clock = (
            self.cleanup is not None and self.cleanup.to_dict()["state"] == "with-file"
        )
        historical = _historical_observation(
            self.intent["index_observation"],
            actual,
            allow_link_clock_transition=allow_clock,
        )
        expected = _continuation_body(
            plan, self.previous, self.intent["recovery_attempt"], historical
        )
        if canonical_json_bytes(expected) != self.intent_bytes:
            raise ValueError("html.tree.continuation-retained-plan-differs")
        rows = [
            json.loads(raw)["data"] for raw in self.journal.complete_record_contents
        ]
        if len(rows) > 1 and canonical_json_bytes(rows[1]) != canonical_json_bytes(
            {
                "namespace_node": self.checkpoint["namespace_node"],
                "index_observation": historical,
            }
        ):
            raise ValueError("html.tree.continuation-reservation-differs")
        if len(rows) > 2:
            stage = rows[2]
            if (
                set(stage) != {"generation_manifest", "index_observation", "cleanup"}
                or stage["generation_manifest"] != plan["generation_manifest"]
            ):
                raise ValueError("html.tree.continuation-stage-differs")
            observed = _historical_observation(
                stage["index_observation"],
                actual,
                allow_link_clock_transition=allow_clock,
            )
            cleanup = stage["cleanup"]
            if historical["index_state"] == "committed-unrecorded":
                if (
                    cleanup is not None
                    or observed["index_state"] != "committed-unrecorded"
                ):
                    raise ValueError("html.tree.continuation-cleanup-record-invalid")
            elif (
                type(cleanup) is not dict
                or set(cleanup) != {"name", "node", "file"}
                or cleanup["name"] != ".litai-html-cleanup-" + self.attempt
                or cleanup["file"] != "index"
                or type(cleanup["node"]) is not list
                or len(cleanup["node"]) != 5
                or cleanup["node"][0] != self.checkpoint["namespace_node"][0]
                or cleanup["node"][3] != os.geteuid()
                or cleanup["node"][2]
                not in {stat.S_IFDIR | 0o700, stat.S_IFDIR | 0o2700}
                or observed["index_state"] != "linked"
            ):
                raise ValueError("html.tree.continuation-cleanup-record-invalid")
        if self.published is not None:
            expected = {
                "schema": "literate-ai/retained-tree-html-continuation-result@1",
                "plan_identity": self.prepared["continuation_plan_identity"],
                "original_plan_identity": plan["original_plan_identity"],
                "previous_recovery_attempt": self.intent["recovery_attempt"],
                "recovery_attempt": self.attempt,
                "request_identity": plan["request_identity"],
                "source_identity": plan["source_identity"],
                "generation_manifest": plan["generation_manifest"],
                "index_path": self.request.index_path,
                "index_identity": actual["identity"],
                "index_signature": actual["current_signature"],
                "page_count": staged.page_count,
                "page_bytes": staged.page_bytes,
                "published": True,
                "continued": True,
                "original_journal_preserved": True,
                "previous_attempt_preserved": True,
                "current_state_verified": True,
            }
            if actual["index_state"] != "committed-unrecorded" or canonical_json_bytes(
                self.published
            ) != canonical_json_bytes(expected):
                raise ValueError("html.tree.continuation-completed-result-differs")
        self.current()


@contextmanager
def _continuation_status_index_factory(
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
):
    if (
        type(available_memory_bytes) is not int
        or available_memory_bytes <= CONTINUATION_STATUS_MEMORY_RESERVATION
    ):
        raise ValueError("html.tree.continuation-status-memory-policy-exceeded")
    selected = target / "recoveries" / attempt
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    with ExitStack() as stack:
        paths = {}
        for path in (selected.parent, selected):
            node = _private_directory(path)
            descriptor = os.open(path, flags)
            stack.callback(os.close, descriptor)
            paths[path] = (node, descriptor)

        def paths_current():
            require_evidence_current()
            for path, (node, descriptor) in paths.items():
                if (
                    _private_directory(path) != node
                    or _node(os.fstat(descriptor)) != node
                ):
                    raise ValueError("html.tree.continuation-status-path-changed")
            _members(paths[selected][1], {"intent.json", "journal"})

        paths_current()
        intent, intent_current = stack.enter_context(
            observe_initial_html_tree_intent(
                selected / "intent.json", require_current=paths_current
            )
        )
        try:
            body = json.loads(intent.content)
            previous = body["recovery_attempt"]
            historical = body["index_observation"]
        except (ValueError, TypeError, KeyError, RecursionError):
            raise ValueError("html.tree.continuation-intent-invalid") from None
        if (
            not isinstance(previous, str)
            or re.fullmatch(r"[0-9a-f]{32}", previous) is None
            or previous == attempt
            or type(historical) is not dict
            or historical.get("index_state") not in _STEPS
        ):
            raise ValueError("html.tree.continuation-intent-invalid")
        if body.get("schema") == "literate-ai/retained-tree-html-cleanup-replay-plan@1":
            from .html_tree_cleanup_replay_status import (
                _cleanup_replay_status_index_factory,
            )

            with _cleanup_replay_status_index_factory(
                attempt=attempt,
                root=root,
                request=request,
                target=target,
                checkpoint=checkpoint,
                original_plan_identity=original_plan_identity,
                initial_data=initial_data,
                require_evidence_current=require_evidence_current,
                available_memory_bytes=available_memory_bytes,
                selected_intent=intent,
                selected_body=body,
                selected_current=intent_current,
            ) as result:
                yield result
            return
        prepared = {
            "operation": "continue-recovery",
            "continuation_plan_identity": intent.identity.uri,
            "original_plan_identity": original_plan_identity.uri,
            "target_identity": canonical_identity(
                {
                    "schema": "literate-ai/tree-html-publication-target@1",
                    "project_node": _local_identity_wire(_node(root.lstat())),
                    "index": str(root / request.index_path),
                }
            ).uri,
            "previous_recovery_attempt": previous,
            "intent_signature": _local_identity_wire(intent.signature),
        }
        journal, journal_current = stack.enter_context(
            observe_html_tree_journal(
                selected / "journal",
                expected_prepared_identity=canonical_identity(prepared),
                max_memory_bytes=request.limits.max_metadata_memory_bytes,
            )
        )

        def evidence_current():
            intent_current()
            journal_current()

        cleanup = None
        if journal.complete_records > 2:
            stage = json.loads(journal.complete_record_contents[2])["data"]
            if set(stage) != {"generation_manifest", "index_observation", "cleanup"}:
                raise ValueError("html.tree.continuation-stage-differs")
            if stage["cleanup"] is not None:
                cleanup = stack.enter_context(
                    _observe_recorded_html_tree_cleanup(
                        root,
                        request,
                        checkpoint,
                        stage["cleanup"],
                        attempt=attempt,
                        require_evidence_current=evidence_current,
                    )
                )

        index, previous_evidence = stack.enter_context(
            _status_index_factory(
                attempt=previous,
                root=root,
                request=request,
                target=target,
                checkpoint=checkpoint,
                original_plan_identity=original_plan_identity,
                initial_data=initial_data,
                require_evidence_current=evidence_current,
                available_memory_bytes=available_memory_bytes
                - CONTINUATION_STATUS_MEMORY_RESERVATION,
                _allow_continuation=False,
                _cleanup_observation=cleanup,
            )
        )
        if index is None or previous_evidence.index_state not in _STEPS:
            raise ValueError("html.tree.continuation-original-index-required")
        published = (
            json.loads(journal.complete_record_contents[3])["data"]
            if journal.complete_records == 4
            else None
        )
        current = index.require_current
        result = _ContinuationStatusEvidence(
            attempt=attempt,
            prepared=prepared,
            journal=journal,
            current=current,
            index_state="committed"
            if published is not None
            else previous_evidence.index_state,
            published=published,
            request=request,
        )
        result.previous = previous_evidence
        result.index = index
        result.intent = body
        result.intent_bytes = intent.content
        result.retained_intent = intent
        result.checkpoint = checkpoint
        result.cleanup = cleanup
        yield index, result
        current()
