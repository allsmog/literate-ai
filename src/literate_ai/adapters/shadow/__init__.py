"""Non-CLI shadow repository transport, isolation, and lifecycle adapters."""

from __future__ import annotations

from .errors import ShadowError
from .git_transport import (
    apply_shadow_sync,
    capture_shadow_pr,
    create_shadow,
    plan_shadow,
    plan_shadow_pr,
    plan_shadow_pr_operations,
    plan_shadow_pr_source,
    plan_shadow_sync,
    read_lifecycle_summary,
    stage_shadow_pr_source,
    status_shadow,
    status_shadow_pr,
    status_shadow_pr_source,
)
from .lifecycle import (
    apply_shadow_qualify,
    apply_shadow_repair,
    apply_shadow_repair_export,
    plan_shadow_qualify,
    plan_shadow_repair,
    plan_shadow_repair_export,
    reconcile_shadow_accept,
    reconcile_shadow_reject,
)

__all__ = [
    "ShadowError",
    "apply_shadow_qualify",
    "apply_shadow_repair",
    "apply_shadow_repair_export",
    "apply_shadow_sync",
    "capture_shadow_pr",
    "create_shadow",
    "plan_shadow",
    "plan_shadow_pr",
    "plan_shadow_pr_operations",
    "plan_shadow_pr_source",
    "plan_shadow_qualify",
    "plan_shadow_repair",
    "plan_shadow_repair_export",
    "plan_shadow_sync",
    "read_lifecycle_summary",
    "reconcile_shadow_accept",
    "reconcile_shadow_reject",
    "stage_shadow_pr_source",
    "status_shadow",
    "status_shadow_pr",
    "status_shadow_pr_source",
]
