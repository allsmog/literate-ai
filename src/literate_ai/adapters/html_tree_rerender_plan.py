"""A fresh read-only plan joining original publication and changed current source.

This candidate cannot restore an earlier publisher or authorize collection.
Mutation requires a separate implementation and a new exact acknowledgement.
"""

from __future__ import annotations

import json
import weakref
from contextlib import contextmanager

from literate_ai.contracts.identity import canonical_json_bytes

from .html_tree_publication_status import _initial_status_index_factory
from .html_tree_recovery_plan import (
    _candidate_record,
    _observe_html_tree_recovery_candidate,
)
from .html_tree_rerender_state import (
    _observe_current_published_state,
    _target_has_rerender_history,
)

RERENDER_PLAN_MEMORY_RESERVATION = 2 * (16 * 65536 + 65536)
_ISSUER = object()
_CANDIDATES = weakref.WeakKeyDictionary()


def _rerender_record(value):
    if type(value) is not HtmlTreeRerenderCandidate:
        raise TypeError("html.tree.original-rerender-candidate-required")
    record = _CANDIDATES.get(value)
    if record is None:
        raise ValueError("html.tree.rerender-candidate-context-ended")
    if record.get("base") is not None:
        _candidate_record(record["base"])
    return record


class HtmlTreeRerenderCandidate:
    __slots__ = ("__weakref__",)

    def __init__(self, *, _issuer):
        if _issuer is not _ISSUER:
            raise TypeError("html.tree.original-rerender-candidate-required")

    @property
    def plan(self):
        return json.loads(_rerender_record(self)["plan_bytes"])

    def require_current(self):
        record = _rerender_record(self)
        if record.get("base") is not None:
            record["base"].require_current()
        else:
            record["require_current"]()

    def __copy__(self):
        raise TypeError("rerender candidates cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("rerender candidates cannot be copied")

    def __reduce__(self):
        raise TypeError("rerender candidates cannot be restored")


@contextmanager
def _observe_html_tree_rerender_candidate(
    root, declaration, *, state_root, require_declaration_current
):
    if _target_has_rerender_history(root, declaration, state_root):
        with _observe_current_published_state(
            root,
            declaration,
            state_root=state_root,
            require_declaration_current=require_declaration_current,
            require_source_unchanged=False,
            observe_changed_source=True,
            reserved_external_memory_bytes=RERENDER_PLAN_MEMORY_RESERVATION,
        ) as context:
            context["require_current"]()
            active = context["history"].active
            current_source = context["source_tree"].identity.uri
            if active.source_identity == current_source:
                raise ValueError("html.tree.rerender-source-unchanged")
            plan = {
                "schema": "literate-ai/retained-tree-html-rerender-plan@1",
                "action": "publish-new-generation",
                "root": str(context["root"]),
                "declaration": declaration.to_dict(),
                "request_identity": context["request"].identity.uri,
                "renderer_identity": context["renderer"].uri,
                "framework_distribution_identity": (
                    context["framework"].framework_distribution_identity.uri
                ),
                "target_identity": context["target_identity"].uri,
                "original_plan_identity": context["original_plan_identity"].uri,
                "original_intent_signature": context["original_intent_signature"],
                "initial_journal_record_identities": list(
                    context["initial_journal"].record_identities
                ),
                "previous_generation_manifest": active.generation_manifest,
                "previous_source_identity": active.source_identity,
                "previous_index": {
                    "index_path": context["request"].index_path,
                    "node": context["active_index_node"],
                    "signature": active.index_signature,
                    "identity": active.index_identity,
                    "link_count": 1,
                },
                "source_identity": current_source,
                "source_member_count": context["source_tree"].index.member_count,
                "current_source_verified": True,
                "original_publication_verified": True,
                "preserves_previous_generation": True,
                "writes_authorized": False,
                "collection_authorized": False,
                "requires_acknowledgement": True,
            }
            content = canonical_json_bytes(plan)
            if len(content) > 65536:
                raise ValueError("html.tree.rerender-plan-byte-policy-exceeded")
            issued = HtmlTreeRerenderCandidate(_issuer=_ISSUER)
            _CANDIDATES[issued] = {
                "base": None,
                "require_current": context["require_current"],
                "plan_bytes": content,
            }
            try:
                yield issued
                context["require_current"]()
            finally:
                _CANDIDATES.pop(issued, None)
        return
    with _observe_html_tree_recovery_candidate(
        root,
        declaration,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
        _index_factory=_initial_status_index_factory,
        _completed_initial_publication=True,
        _observe_changed_source=True,
        _reserved_external_memory_bytes=RERENDER_PLAN_MEMORY_RESERVATION,
    ) as base:
        base.require_current()
        record = _candidate_record(base)
        previous_source = record["recorded"].tree.identity.uri
        current_source = record["source"].tree.identity.uri
        if previous_source == current_source:
            raise ValueError("html.tree.rerender-source-unchanged")
        index = record["status_evidence"].observation.to_dict()
        if index["index_state"] != "committed" or index["link_count"] != 1:
            raise ValueError("html.tree.rerender-complete-index-required")
        previous = base.plan
        plan = {
            "schema": "literate-ai/retained-tree-html-rerender-plan@1",
            "action": "publish-new-generation",
            "root": previous["root"],
            "declaration": previous["declaration"],
            "request_identity": previous["request_identity"],
            "renderer_identity": previous["renderer_identity"],
            "framework_distribution_identity": previous[
                "framework_distribution_identity"
            ],
            "target_identity": previous["target_identity"],
            "original_plan_identity": previous["original_plan_identity"],
            "original_intent_signature": record["original_intent_signature"],
            "initial_journal_record_identities": list(
                record["initial_journal_record_identities"]
            ),
            "previous_generation_manifest": record[
                "recorded"
            ].staged.manifest.to_dict(),
            "previous_source_identity": previous_source,
            "previous_index": {
                "index_path": index["index_path"],
                "node": index["node"],
                "signature": index["current_signature"],
                "identity": index["identity"],
                "link_count": 1,
            },
            "source_identity": current_source,
            "source_member_count": record["source"].tree.index.member_count,
            "current_source_verified": True,
            "original_publication_verified": True,
            "preserves_previous_generation": True,
            "writes_authorized": False,
            "collection_authorized": False,
            "requires_acknowledgement": True,
        }
        content = canonical_json_bytes(plan)
        if len(content) > 65536:
            raise ValueError("html.tree.rerender-plan-byte-policy-exceeded")
        issued = HtmlTreeRerenderCandidate(_issuer=_ISSUER)
        _CANDIDATES[issued] = {"base": base, "plan_bytes": content}
        plan = previous = record = index = None
        try:
            yield issued
            base.require_current()
        finally:
            _CANDIDATES.pop(issued, None)


def plan_html_tree_rerender(
    root, declaration, *, state_root, require_declaration_current
):
    with _observe_html_tree_rerender_candidate(
        root,
        declaration,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
    ) as candidate:
        result = candidate.plan
    return result
