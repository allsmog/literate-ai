"""Exact execution-worker selection and health polling shared by runtime and CLI."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from literate_ai.adapters.execution_dispatch import (
    ExecutionDispatchAdapterError,
    load_execution_worker_catalog,
)
from literate_ai.adapters.user_assets import (
    UserAssetPathError,
    resolve_worker_config_path,
)
from literate_ai.contracts import (
    ContentIdentity,
    ContractValidationError,
    ExecutionWorker,
    ExecutionWorkerKind,
    canonical_identity,
    resolve_worker_parameters,
)


class ExecutionWorkerSelectionError(ValueError):
    """Typed failure during exact execution-worker selection or health admission."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class ExecutionWorkerSelectionRequest:
    """Typed worker selection parameters, independent of CLI argument namespaces."""

    worker: str | None = None
    worker_config: Path | str | None = None
    worker_params: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SelectedExecutionWorker:
    """One exact worker and its bounded, resolved request parameters."""

    worker: ExecutionWorker
    parameters: tuple[tuple[str, str], ...]
    catalog_identity: ContentIdentity
    configuration: Path | None

    @property
    def implicit_local(self) -> bool:
        return self.configuration is None


def parse_worker_parameter_pairs(
    values: tuple[str, ...],
) -> tuple[tuple[str, str], ...]:
    """Validate and sort explicit ``NAME=VALUE`` worker parameters."""

    pairs: list[tuple[str, str]] = []
    for index, value in enumerate(values):
        if not isinstance(value, str):
            raise ExecutionWorkerSelectionError(
                "execution.worker_parameter_invalid",
                f"worker parameter {index} must be NAME=VALUE",
            )
        name, separator, selected = value.partition("=")
        if not separator or not name or not selected:
            raise ExecutionWorkerSelectionError(
                "execution.worker_parameter_invalid",
                f"worker parameter {index} must be a nonempty NAME=VALUE pair",
            )
        pairs.append((name, selected))
    return tuple(sorted(pairs))


def select_execution_worker(
    request: ExecutionWorkerSelectionRequest,
    *,
    project_root: Path,
    target_profile: str,
) -> SelectedExecutionWorker:
    """Resolve one exact worker without search, ranking, or provisioning policy."""

    worker_id = request.worker
    supplied = tuple(request.worker_params)
    if worker_id is None:
        if supplied:
            raise ExecutionWorkerSelectionError(
                "execution.worker_required",
                "--worker-param requires one explicit --worker ID",
            )
        worker = ExecutionWorker(
            "local", ExecutionWorkerKind.LOCAL, target_profile=target_profile
        )
        return SelectedExecutionWorker(
            worker,
            (),
            canonical_identity(
                {
                    "schema": "literate-ai/implicit-local-worker-catalog@1",
                    "worker": worker.to_dict(),
                }
            ),
            None,
        )

    try:
        configuration = resolve_worker_config_path(
            explicit=request.worker_config,
            project_root=project_root,
        )
        catalog = load_execution_worker_catalog(configuration)
        worker = catalog.worker(worker_id)
        parameters = resolve_worker_parameters(
            worker, parse_worker_parameter_pairs(supplied)
        )
    except ExecutionWorkerSelectionError:
        raise
    except (ExecutionDispatchAdapterError, UserAssetPathError) as exc:
        raise ExecutionWorkerSelectionError(exc.code, exc.message) from exc
    except ContractValidationError as exc:
        raise ExecutionWorkerSelectionError(
            "execution.worker_selection_invalid", str(exc)
        ) from exc
    if worker.target_profile != target_profile:
        raise ExecutionWorkerSelectionError(
            "execution.worker_target_profile_mismatch",
            f"worker {worker.worker_id!r} binds target profile "
            f"{worker.target_profile!r}, not requested {target_profile!r}",
        )
    return SelectedExecutionWorker(
        worker,
        parameters,
        catalog.identity,
        configuration,
    )


def admit_execution_worker_health(
    selected: SelectedExecutionWorker,
    job_identity: ContentIdentity,
    *,
    worker_health_config: Path | str | None,
    loader: Any = None,
    inspector: Any = None,
    active_job: bool = False,
) -> dict[str, Any] | None:
    """Bounded fresh preflight; inspection itself never authorizes dispatch."""

    if worker_health_config is None:
        return None
    if selected.configuration is None:
        raise ExecutionWorkerSelectionError(
            "execution.worker_health_catalog_required",
            "--worker-health-config requires an explicitly configured worker",
        )
    if loader is None or inspector is None:
        from literate_ai.adapters.worker_health import (
            inspect_worker_storage,
            load_worker_health_inputs,
        )

        loader = load_worker_health_inputs if loader is None else loader
        inspector = inspect_worker_storage if inspector is None else inspector
    try:
        inputs = loader(
            worker_health_config,
            selected.configuration,
            worker_id=selected.worker.worker_id,
        )
        result = None
        for attempt in range(inputs.policy.maximum_retries + 1):
            result, status = inspector(
                inputs,
                job_identity=job_identity,
                attempt=attempt,
            )
            if status == 0:
                return result
            if status != 2:
                break
        assert result is not None
        assessment = result["assessment"]
        if active_job:
            return {
                **result,
                "active_job_impact": (
                    "continue-current-job; hold only new task-owned work"
                ),
            }
        raise ExecutionWorkerSelectionError(
            "execution.worker_health_hold",
            f"worker {selected.worker.worker_id!r} health is "
            f"{assessment['health']}; {assessment['decision']}",
        )
    except ExecutionWorkerSelectionError:
        raise
    except (OSError, TypeError, ValueError) as exc:
        raise ExecutionWorkerSelectionError(
            "execution.worker_health_invalid",
            "worker health inputs or observations are invalid, unavailable, or changed",
        ) from exc


def dispatch_with_worker_health_poll(
    selected: SelectedExecutionWorker,
    job_identity: ContentIdentity,
    dispatch: Callable[[], Any],
    *,
    worker_health_config: Path | str | None = None,
    worker_health_poll_seconds: int = 30,
    admission: Callable[..., dict[str, Any] | None] = admit_execution_worker_health,
) -> tuple[Any, tuple[dict[str, Any], ...]]:
    """Poll explicit health policy while preserving the active job's ownership."""

    if worker_health_config is None:
        return dispatch(), ()
    polls: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="litai-dispatch") as pool:
        future = pool.submit(dispatch)
        while True:
            try:
                result = future.result(timeout=worker_health_poll_seconds)
                return result, tuple(polls)
            except TimeoutError:
                if future.done():
                    return future.result(), tuple(polls)
                try:
                    observed = admission(
                        selected,
                        job_identity,
                        worker_health_config=worker_health_config,
                        active_job=True,
                    )
                except ExecutionWorkerSelectionError as exc:
                    observed = {
                        "schema": "literate-ai/worker-health-poll-error@1",
                        "worker_id": selected.worker.worker_id,
                        "code": exc.code,
                        "active_job_impact": (
                            "continue-current-job; hold only new task-owned work"
                        ),
                    }
                if observed is not None:
                    polls.append(observed)


__all__ = [
    "ExecutionWorkerSelectionError",
    "ExecutionWorkerSelectionRequest",
    "SelectedExecutionWorker",
    "admit_execution_worker_health",
    "dispatch_with_worker_health_poll",
    "parse_worker_parameter_pairs",
    "select_execution_worker",
]
