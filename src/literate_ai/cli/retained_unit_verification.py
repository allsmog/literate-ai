"""Explicit original-byte selection and bounded custody for fresh verification."""

from __future__ import annotations

from literate_ai.adapters.retained_unit_execution import (
    RetainedUnitExecutionRequest,
    original_context_for_verification,
    receive_selected_unit_packages,
    verification_selection_from_request,
    write_original_verification_evidence,
)


def verification_selection_from_args(args, policy):
    """Bind private custody and a complete root reference without host execution."""
    request = RetainedUnitExecutionRequest(
        project=getattr(args, "project", "."),
        worker_config=getattr(args, "worker_config", None),
        worker=getattr(args, "worker", None),
        target=getattr(args, "target", "host"),
        retained_project=getattr(args, "retained_project", ""),
        retained_project_profile=getattr(args, "retained_project_profile", ""),
        policy=getattr(args, "policy", ""),
        tools=getattr(args, "tools", ""),
        command="verify",
        custody_root=getattr(args, "custody_root", None),
        result=getattr(args, "result", None),
        verification_timeout_seconds=getattr(
            args, "verification_timeout_seconds", None
        ),
        original_evidence=getattr(args, "original_evidence", None),
    )
    return verification_selection_from_request(request, policy)


__all__ = [
    "original_context_for_verification",
    "receive_selected_unit_packages",
    "verification_selection_from_args",
    "write_original_verification_evidence",
]
