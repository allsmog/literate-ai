"""Reviewed native unit packaging CLI adapter over typed execution owners."""

from __future__ import annotations

from literate_ai._lazy import load_symbol
from literate_ai.adapters.execution_worker_selection import (
    ExecutionWorkerSelectionError,
)
from literate_ai.adapters.retained_unit_execution import (
    _CANONICAL_AUTHORITY_PLAN,
    EXECUTION_PLAN_SCHEMA,
    EXECUTION_SCHEMA,
    RetainedUnitExecutionRequest,
    _CanonicalRetainedAuthorityPlan,
    _PreparedRetainedUnitExecution,
    _worker_selection_identity,
    execute_retained_unit_package,
    prepare_retained_unit_execution,
)

from .errors import CliFailure
from .execution_workers import (
    admit_execution_worker_health,
    dispatch_with_worker_health_poll,
    select_execution_worker,
)


def _request_from_args(args) -> RetainedUnitExecutionRequest:
    if isinstance(args, RetainedUnitExecutionRequest):
        return args
    return RetainedUnitExecutionRequest.from_args(args)


def _prepare_retained_unit_execution(
    args, *, receiver_context=None, verification_selection=None
):
    from .rebuild import _resolve_standard_binding

    request = _request_from_args(args)
    try:
        return prepare_retained_unit_execution(
            request,
            receiver_context=receiver_context,
            verification_selection=verification_selection,
            binding_resolver=_resolve_standard_binding,
            worker_selector=lambda *, project_root, target_profile: (
                select_execution_worker(
                    args,
                    project_root=project_root,
                    target_profile=target_profile,
                )
            ),
        )
    except ExecutionWorkerSelectionError as exc:
        raise CliFailure(exc.code, exc.message) from exc


def execute_retained_unit_package_from_args(
    args, *, receiver_context=None, verification_selection=None
):
    from .rebuild import _resolve_standard_binding

    request = _request_from_args(args)

    def _remote_executor(**kwargs):
        execute_remote_retained_unit_package = load_symbol(
            "literate_ai.cli.retained_unit_remote_execution",
            "execute_remote_retained_unit_package",
        )
        return execute_remote_retained_unit_package(args, **kwargs)

    try:
        return execute_retained_unit_package(
            request,
            receiver_context=receiver_context,
            verification_selection=verification_selection,
            binding_resolver=_resolve_standard_binding,
            worker_selector=lambda *, project_root, target_profile: (
                select_execution_worker(
                    args,
                    project_root=project_root,
                    target_profile=target_profile,
                )
            ),
            remote_executor=_remote_executor,
            health_admitter=lambda selected, authorization: (
                admit_execution_worker_health(args, selected, authorization)
            ),
            health_poller=lambda selected, authorization, execute: (
                dispatch_with_worker_health_poll(args, selected, authorization, execute)
            ),
        )
    except ExecutionWorkerSelectionError as exc:
        raise CliFailure(exc.code, exc.message) from exc


__all__ = [
    "EXECUTION_PLAN_SCHEMA",
    "EXECUTION_SCHEMA",
    "_CANONICAL_AUTHORITY_PLAN",
    "_CanonicalRetainedAuthorityPlan",
    "_PreparedRetainedUnitExecution",
    "_prepare_retained_unit_execution",
    "_worker_selection_identity",
    "execute_retained_unit_package_from_args",
]
