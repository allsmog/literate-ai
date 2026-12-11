"""Cold verification of completed normal publication, never a restored owner."""

from __future__ import annotations

from contextlib import contextmanager

from literate_ai.contracts.identity import canonical_identity

from .html_tree_recorded_recovery_index import _observe_completed_initial_index
from .html_tree_recovery_plan import (
    _candidate_record,
    _observe_html_tree_recovery_candidate,
)
from .html_tree_rerender_state import (
    _observe_current_published_state,
    _target_has_rerender_history,
)


class _InitialStatusEvidence:
    def __init__(
        self, published, observation, require_current, original_source_identity
    ):
        self.published = published
        self.observation = observation
        self.current = require_current
        self.original_source_identity = original_source_identity

    def validate(self, plan, staged):
        self.current()
        index = self.observation.to_dict()
        expected = {
            "schema": "literate-ai/retained-tree-html-initial-result@1",
            "plan_identity": plan["original_plan_identity"],
            "request_identity": plan["request_identity"],
            "source_identity": self.original_source_identity,
            "generation_manifest": staged.manifest.to_dict(),
            "index_path": index["index_path"],
            "index_identity": index["identity"],
            "index_signature": index["current_signature"],
            "page_count": staged.page_count,
            "page_bytes": staged.page_bytes,
            "published": True,
        }
        if plan["generation_state"] != "generation-visible" or canonical_identity(
            expected
        ) != canonical_identity(self.published):
            raise ValueError("html.tree.completed-initial-result-differs")

    def result(self, plan):
        self.current()
        return {
            "schema": "literate-ai/retained-tree-html-publication-status@1",
            "original_plan_identity": plan["original_plan_identity"],
            "request_identity": plan["request_identity"],
            "generation_manifest": plan["generation_manifest"],
            "source_identity": plan["source_identity"],
            "recorded_phase": "published",
            "complete_records": 4,
            "index_state": "committed",
            "current_source_verified": True,
            "original_generation_files_verified": True,
            "original_index_inode_verified": True,
            "completed_record_verified": True,
            "writes_authorized": False,
            "grants_output_ownership": False,
        }


@contextmanager
def _initial_status_index_factory(
    *,
    root,
    request,
    checkpoint,
    require_evidence_current,
    initial_published,
    target,
    original_plan_identity,
    initial_data,
    available_memory_bytes,
):
    if type(initial_published) is not dict:
        raise ValueError("html.tree.completed-initial-result-required")
    with _observe_completed_initial_index(
        root,
        request,
        checkpoint,
        initial_published,
        require_evidence_current=require_evidence_current,
    ) as observation:
        evidence = _InitialStatusEvidence(
            initial_published,
            observation,
            observation.require_current,
            initial_data["source_identity"],
        )
        yield observation, evidence


def observe_html_tree_publication_status(
    root, declaration, *, state_root, require_declaration_current
):
    """Return facts after native generation and source closing checks pass."""
    if _target_has_rerender_history(root, declaration, state_root):
        with _observe_current_published_state(
            root,
            declaration,
            state_root=state_root,
            require_declaration_current=require_declaration_current,
            require_source_unchanged=True,
            observe_changed_source=False,
        ) as context:
            context["require_current"]()
            active = context["history"].active
            return {
                "schema": "literate-ai/retained-tree-html-publication-status@1",
                "original_plan_identity": context["original_plan_identity"].uri,
                "request_identity": context["request"].identity.uri,
                "generation_manifest": active.generation_manifest,
                "source_identity": active.source_identity,
                "recorded_phase": "published",
                "complete_records": 4,
                "index_state": "committed",
                "current_source_verified": True,
                "original_generation_files_verified": True,
                "original_index_inode_verified": True,
                "completed_record_verified": True,
                "writes_authorized": False,
                "grants_output_ownership": False,
            }
    with _observe_html_tree_recovery_candidate(
        root,
        declaration,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
        _index_factory=_initial_status_index_factory,
        _completed_initial_publication=True,
    ) as candidate:
        candidate.require_current()
        record = _candidate_record(candidate)
        result = record["status_evidence"].result(candidate.plan)
    return result
