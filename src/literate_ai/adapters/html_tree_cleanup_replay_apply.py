"""Finish exact recorded cleanup through a newly acknowledged live transaction.

Only the caller's freshly issued transaction record reaches this code. Retained
plans and journals remain descriptive; no former publisher is restored.
"""

from __future__ import annotations

import hashlib
import os

from .exclusive_directory import _native_rename
from .html_tree_output_initialization import _node
from .repository_refresh import _local_identity_wire


def _complete_cleanup_replay(record):
    record["verify_source"]()
    record["append"](
        "generation-staged",
        {
            "generation_manifest": record["plan"]["generation_manifest"],
            "index_observation": record["observation"](),
            "cleanup_observation": record["cleanup_observation"](),
        },
    )
    if record["state"] == "linked":
        record["current"]()
        descriptor = record["cleanup"][1]
        _native_rename(
            record["namespace_fd"],
            os.fsencode(record["temporary_name"]),
            b"index",
            descriptor,
        )
        os.fsync(descriptor)
        os.fsync(record["namespace_fd"])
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
                pass  # Preserve both names if no-clobber restoration collides.
            raise ValueError("html.tree.cleanup-replay-temporary-replaced")
        record["refresh"]("quarantined")
    if record["state"] == "quarantined":
        record["current"]()
        descriptor = record["cleanup"][1]
        os.unlink("index", dir_fd=descriptor)
        os.fsync(descriptor)
        record["refresh"]("cleanup-empty")
    if record["state"] == "cleanup-empty":
        record["current"]()
        os.rmdir(record["cleanup_path"].name, dir_fd=record["namespace_fd"])
        record["cleanup"] = None
        os.fsync(record["namespace_fd"])
        record["refresh"]("committed-unrecorded")
    record["verify_source"]()
    plan, snapshot, staged = record["plan"], record["snapshot"], record["staged"]
    result = {
        "schema": "literate-ai/retained-tree-html-cleanup-replay-result@1",
        "plan_identity": record["acknowledgement"].uri,
        "original_plan_identity": plan["original_plan_identity"],
        "previous_recovery_attempt": plan["recovery_attempt"],
        "bootstrap_recovery_attempt": plan["bootstrap_recovery_attempt"],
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
        "cleanup_replayed": True,
        "cleanup_removed": True,
        "original_journal_preserved": True,
        "previous_attempt_preserved": True,
        "current_state_verified": True,
    }
    record["append"]("published", result)
    record["completed"] = True
    return result
