"""CLI presentation adapter for ``litai shadow`` subcommands."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import TypeVar

from literate_ai.adapters.shadow import (
    ShadowError,
    apply_shadow_qualify,
    apply_shadow_repair,
    apply_shadow_repair_export,
    plan_shadow_qualify,
    plan_shadow_repair,
    plan_shadow_repair_export,
    reconcile_shadow_accept,
    reconcile_shadow_reject,
)
from literate_ai.adapters.shadow import (
    apply_shadow_sync as _apply_shadow_sync,
)
from literate_ai.adapters.shadow import (
    capture_shadow_pr as _capture_shadow_pr,
)
from literate_ai.adapters.shadow import (
    create_shadow as _create_shadow,
)
from literate_ai.adapters.shadow import (
    plan_shadow as _plan_shadow,
)
from literate_ai.adapters.shadow import (
    plan_shadow_pr as _plan_shadow_pr,
)
from literate_ai.adapters.shadow import (
    plan_shadow_pr_operations as _plan_shadow_pr_operations,
)
from literate_ai.adapters.shadow import (
    plan_shadow_pr_source as _plan_shadow_pr_source,
)
from literate_ai.adapters.shadow import (
    plan_shadow_sync as _plan_shadow_sync,
)
from literate_ai.adapters.shadow import (
    stage_shadow_pr_source as _stage_shadow_pr_source,
)
from literate_ai.adapters.shadow import (
    status_shadow as _status_shadow,
)
from literate_ai.adapters.shadow import (
    status_shadow_pr as _status_shadow_pr,
)
from literate_ai.adapters.shadow import (
    status_shadow_pr_source as _status_shadow_pr_source,
)

from ._parsers import add_shadow_parser
from .errors import CliFailure

_T = TypeVar("_T")


def _translate_shadow_call(
    func: Callable[[argparse.Namespace], _T], args: argparse.Namespace
) -> _T:
    try:
        return func(args)
    except ShadowError as exc:
        raise CliFailure(exc.code, exc.message) from exc


def plan_shadow(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_plan_shadow, args)


def create_shadow(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_create_shadow, args)


def status_shadow(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_status_shadow, args)


def plan_shadow_sync(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_plan_shadow_sync, args)


def apply_shadow_sync(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_apply_shadow_sync, args)


def plan_shadow_pr(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_plan_shadow_pr, args)


def capture_shadow_pr(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_capture_shadow_pr, args)


def status_shadow_pr(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_status_shadow_pr, args)


def plan_shadow_pr_operations(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_plan_shadow_pr_operations, args)


def plan_shadow_pr_source(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_plan_shadow_pr_source, args)


def stage_shadow_pr_source(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_stage_shadow_pr_source, args)


def status_shadow_pr_source(args: argparse.Namespace) -> dict[str, object]:
    return _translate_shadow_call(_status_shadow_pr_source, args)


def _shadow_lifecycle_from_args(args: argparse.Namespace) -> dict[str, object]:
    if args.shadow_command == "qualify":
        if args.qualify_command == "apply":
            return apply_shadow_qualify(args)
        return plan_shadow_qualify(args)
    if args.shadow_command == "repair":
        if args.repair_command == "apply":
            return apply_shadow_repair(args)
        if args.repair_command == "export-plan":
            return plan_shadow_repair_export(args)
        if args.repair_command == "export":
            return apply_shadow_repair_export(args)
        return plan_shadow_repair(args)
    if args.shadow_command == "reconcile":
        if args.reconcile_command == "reject":
            return reconcile_shadow_reject(args)
        return reconcile_shadow_accept(args)
    raise ShadowError("shadow.command_invalid", "Unknown shadow lifecycle subcommand")


def shadow_from_args(args: argparse.Namespace) -> dict[str, object]:
    """Dispatch parsed ``litai shadow`` subcommands."""
    try:
        if args.shadow_command in {"qualify", "repair", "reconcile"}:
            return _shadow_lifecycle_from_args(args)
        if args.shadow_command == "pr-plan":
            return _plan_shadow_pr(args)
        if args.shadow_command == "pr-capture":
            return _capture_shadow_pr(args)
        if args.shadow_command == "pr-status":
            return _status_shadow_pr(args)
        if args.shadow_command == "pr-operations":
            return _plan_shadow_pr_operations(args)
        if args.shadow_command == "pr-source-plan":
            return _plan_shadow_pr_source(args)
        if args.shadow_command == "pr-source-stage":
            return _stage_shadow_pr_source(args)
        if args.shadow_command == "pr-source-status":
            return _status_shadow_pr_source(args)
        if args.shadow_command == "create":
            return _create_shadow(args)
        if args.shadow_command == "status":
            return _status_shadow(args)
        if args.shadow_command == "sync":
            if args.sync_command == "apply":
                return _apply_shadow_sync(args)
            return _plan_shadow_sync(args)
        return _plan_shadow(args)
    except ShadowError as exc:
        raise CliFailure(exc.code, exc.message) from exc


__all__ = [
    "add_shadow_parser",
    "apply_shadow_sync",
    "capture_shadow_pr",
    "create_shadow",
    "plan_shadow",
    "plan_shadow_pr",
    "plan_shadow_pr_operations",
    "plan_shadow_pr_source",
    "plan_shadow_sync",
    "shadow_from_args",
    "stage_shadow_pr_source",
    "status_shadow",
    "status_shadow_pr",
    "status_shadow_pr_source",
]
