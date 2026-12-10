"""Distinct read-only replay intent from actual cleanup and original index custody."""

from __future__ import annotations

from .repository_refresh import _local_identity_wire


def _cleanup_replay_steps(index_state, cleanup_state):
    if index_state == "linked" and cleanup_state == "empty":
        return [
            "move-exact-temporary-to-recorded-cleanup",
            "remove-exact-quarantined-link",
            "remove-exact-empty-cleanup-directory",
            "verify-current-source-and-index",
            "record-recovery-completion",
        ]
    if index_state == "linked" and cleanup_state == "with-file":
        return [
            "remove-exact-quarantined-link",
            "remove-exact-empty-cleanup-directory",
            "verify-current-source-and-index",
            "record-recovery-completion",
        ]
    if index_state == "committed-unrecorded" and cleanup_state == "empty":
        return [
            "remove-exact-empty-cleanup-directory",
            "verify-current-source-and-index",
            "record-recovery-completion",
        ]
    if index_state == "committed-unrecorded" and cleanup_state == "absent":
        return ["verify-current-source-and-index", "record-recovery-completion"]
    raise ValueError("html.tree.cleanup-replay-state-unsupported")


def _cleanup_replay_additions(evidence, attempt, index, *, cleanup_observation=None):
    cleanup = (
        evidence.cleanup.to_dict()
        if cleanup_observation is None
        else cleanup_observation
    )
    return dict(
        schema="literate-ai/retained-tree-html-cleanup-replay-plan@1",
        action="finish-interrupted-cleanup",
        recovery_attempt=attempt,
        recovery_journal_record_identities=list(evidence.journal.record_identities),
        recovery_recorded_phase=evidence.journal.recorded_phase,
        recovery_complete_records=evidence.journal.complete_records,
        recovery_incomplete_record=evidence.journal.incomplete_or_corrupt_record,
        recovery_intent={
            "identity": evidence.retained_intent.identity.uri,
            "signature": _local_identity_wire(evidence.retained_intent.signature),
        },
        bootstrap_recovery_attempt=getattr(
            evidence, "bootstrap_recovery_attempt", evidence.intent["recovery_attempt"]
        ),
        bootstrap_recovery_journal_record_identities=list(
            evidence.previous.journal.record_identities
        ),
        index_observation=index,
        cleanup_observation=cleanup,
        steps=_cleanup_replay_steps(index["index_state"], cleanup["state"]),
        preserves_previous_attempt=True,
    )
