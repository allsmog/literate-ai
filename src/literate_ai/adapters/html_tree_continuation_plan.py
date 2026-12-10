"""Fresh read-only continuation intent, distinct from any previous publisher.

Plans bind the selected frozen recovery evidence and actual current index state.
No existing authorization accepts this candidate or its independently identified
plan. A mutator must separately authorize that exact plan under the target lock.
"""

from __future__ import annotations

import json
import weakref
from contextlib import contextmanager
from functools import partial

from literate_ai.contracts.identity import canonical_json_bytes

from .exclusive_directory import _native_rename_function
from .html_tree_intent import HTML_TREE_INTENT_MEMORY_RESERVATION
from .html_tree_journal import JOURNAL_MEMORY_RESERVATION
from .html_tree_journal_observation import JOURNAL_OBSERVATION_MEMORY_RESERVATION
from .html_tree_recovery_plan import (
    _candidate_record,
    _observe_html_tree_recovery_candidate,
)
from .html_tree_recovery_status import _status_index_factory

CONTINUATION_PLAN_MEMORY_RESERVATION = (
    2 * (16 * 65536 + 65536)
    + 4 * HTML_TREE_INTENT_MEMORY_RESERVATION
    + 3 * JOURNAL_OBSERVATION_MEMORY_RESERVATION
    + JOURNAL_MEMORY_RESERVATION
    + 2 * 65536
)
_ISSUER = object()
_CANDIDATES = weakref.WeakKeyDictionary()
_STEPS = {
    "pending": (
        "publish-index-link-exclusively",
        "remove-exact-temporary-link",
        "verify-current-source-and-index",
        "record-recovery-completion",
    ),
    "linked": (
        "remove-exact-temporary-link",
        "verify-current-source-and-index",
        "record-recovery-completion",
    ),
    "committed-unrecorded": (
        "verify-current-source-and-index",
        "record-recovery-completion",
    ),
}


def _continuation_body(base, evidence, attempt, observation):
    result = dict(base)
    result.update(
        schema="literate-ai/retained-tree-html-continuation-plan@1",
        action="finish-recovery-index",
        recovery_attempt=attempt,
        recovery_journal_record_identities=list(evidence.journal.record_identities),
        recovery_recorded_phase=evidence.journal.recorded_phase,
        recovery_complete_records=evidence.journal.complete_records,
        recovery_incomplete_record=evidence.journal.incomplete_or_corrupt_record,
        index_observation=observation,
        steps=list(_STEPS[observation["index_state"]]),
        preserves_previous_attempt=True,
    )
    return result


def _continuation_record(value):
    if type(value) is not HtmlTreeContinuationCandidate:
        raise TypeError("html.tree.original-continuation-candidate-required")
    record = _CANDIDATES.get(value)
    if record is None:
        raise ValueError("html.tree.continuation-candidate-context-ended")
    _candidate_record(record["base"])
    return record


class HtmlTreeContinuationCandidate:
    __slots__ = ("__weakref__",)

    def __init__(self, *, _issuer):
        if _issuer is not _ISSUER:
            raise TypeError("html.tree.original-continuation-candidate-required")

    @property
    def plan(self):
        return json.loads(_continuation_record(self)["plan_bytes"])

    def require_current(self):
        _continuation_record(self)["base"].require_current()

    def __copy__(self):
        raise TypeError("continuation candidates cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("continuation candidates cannot be copied")

    def __reduce__(self):
        raise TypeError("continuation candidates cannot be restored")


@contextmanager
def _observe_html_tree_continuation_candidate(
    root,
    declaration,
    *,
    attempt,
    state_root,
    require_declaration_current,
):
    with _observe_html_tree_recovery_candidate(
        root,
        declaration,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
        _index_factory=partial(_status_index_factory, attempt=attempt),
        _reserved_external_memory_bytes=CONTINUATION_PLAN_MEMORY_RESERVATION,
    ) as base:
        record = _candidate_record(base)
        evidence = record["status_evidence"]
        state = evidence.index_state
        if state not in _STEPS:
            raise ValueError(
                "html.tree.recovery-already-recorded"
                if state == "committed"
                else "html.tree.recovery-index-not-retained"
            )
        replay = not getattr(evidence, "allows_continuation_plan", True)
        if replay and (
            getattr(evidence, "cleanup", None) is None
            or not (
                1 <= evidence.journal.complete_records <= 3
                if getattr(evidence, "allows_replay_prefix", False)
                else evidence.journal.complete_records == 3
            )
        ):
            raise ValueError("html.tree.continuation-replay-unavailable")
        if state in {"pending", "linked"}:
            _native_rename_function()
        index = record["recorded"]._values[9]
        observation = index.to_dict()
        additions = {
            "recovery_attempt": attempt,
            "recovery_journal_record_identities": list(
                evidence.journal.record_identities
            ),
            "recovery_recorded_phase": evidence.journal.recorded_phase,
            "recovery_complete_records": evidence.journal.complete_records,
            "recovery_incomplete_record": evidence.journal.incomplete_or_corrupt_record,
            "index_observation": observation,
            "steps": list(_STEPS[state]),
            "preserves_previous_attempt": True,
        }
        if replay:
            from .html_tree_cleanup_replay_plan import _cleanup_replay_additions

            additions = _cleanup_replay_additions(evidence, attempt, observation)
        # Reject the combined wire bound before copying/decoding another plan.
        if (
            len(record["plan_bytes"]) + len(canonical_json_bytes(additions)) + 512
            > 65536
        ):
            raise ValueError("html.tree.continuation-plan-byte-policy-exceeded")
        if replay:
            plan = base.plan
            plan.update(additions)
        else:
            plan = _continuation_body(base.plan, evidence, attempt, observation)
        content = canonical_json_bytes(plan)
        if len(content) > 65536:
            raise ValueError("html.tree.continuation-plan-byte-policy-exceeded")
        issued = HtmlTreeContinuationCandidate(_issuer=_ISSUER)
        _CANDIDATES[issued] = {"base": base, "plan_bytes": content}
        plan = additions = observation = record = None
        try:
            yield issued
        finally:
            _CANDIDATES.pop(issued, None)


def plan_html_tree_continuation(
    root,
    declaration,
    *,
    attempt,
    state_root,
    require_declaration_current,
):
    with _observe_html_tree_continuation_candidate(
        root,
        declaration,
        attempt=attempt,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
    ) as candidate:
        result = candidate.plan
    return result
