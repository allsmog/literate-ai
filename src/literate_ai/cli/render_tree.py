"""Thin tree planning, checking and acknowledged publication front door."""

from __future__ import annotations

import json
import re
from pathlib import Path

from literate_ai._cache_lock import CacheLockError
from literate_ai._filesystem import UnsafeFilesystemPathError
from literate_ai.adapters.html_tree_apply import apply_initial_html_tree
from literate_ai.adapters.html_tree_collection import (
    apply_html_tree_collection,
    plan_html_tree_collection,
)
from literate_ai.adapters.html_tree_freshness import check_published_html_tree
from literate_ai.adapters.html_tree_publication_status import (
    observe_html_tree_publication_status,
)
from literate_ai.adapters.html_tree_recovery_apply import apply_html_tree_recovery
from literate_ai.adapters.html_tree_recovery_plan import plan_html_tree_recovery
from literate_ai.adapters.html_tree_recovery_status import (
    observe_html_tree_recovery_status,
)
from literate_ai.adapters.html_tree_render import (
    HtmlTreeRenderError,
    plan_html_tree_render,
)
from literate_ai.adapters.html_tree_rerender_apply import apply_html_tree_rerender
from literate_ai.adapters.html_tree_rerender_plan import plan_html_tree_rerender
from literate_ai.adapters.user_paths import resolve_user_paths
from literate_ai.cache_directories import CacheDirectoryError
from literate_ai.contracts.html_tree_unit_cards import HtmlTreeUnitJoinSelection
from literate_ai.contracts.html_trees import HtmlTreeViewDeclaration
from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from literate_ai.projects import PinnedInputClosure, ProjectError
from literate_ai.storage import StorageError

_MAXIMUM_DECLARATION_BYTES = 65536


def _pairs(values):
    result = {}
    for name, value in values:
        if name in result:
            raise ValueError("tree declaration contains duplicate JSON fields")
        result[name] = value
    return result


def _constant(_value):
    raise ValueError("tree declaration contains a non-JSON numeric constant")


def plan_tree_from_args(args):
    """Default to a read-only plan; apply only an exact fresh acknowledgement."""
    apply = bool(getattr(args, "apply", False))
    check = bool(getattr(args, "check", False))
    recovery = bool(getattr(args, "recovery_plan", False))
    recover = bool(getattr(args, "recover", False))
    recovery_status = getattr(args, "recovery_status", None)
    publication_status = bool(getattr(args, "publication_status", False))
    rerender_plan = bool(getattr(args, "rerender_plan", False))
    rerender = bool(getattr(args, "rerender", False))
    collect_plan = bool(getattr(args, "collect_plan", False))
    collect = bool(getattr(args, "collect", False))
    retain_generations = getattr(args, "retain_generations", None)
    attempt = getattr(args, "attempt", None)
    schema = (
        "literate-ai/retained-tree-html-collection-apply-result@1"
        if collect
        else "literate-ai/retained-tree-html-collection-plan-result@1"
        if collect_plan
        else "literate-ai/retained-tree-html-rerender-apply-result@1"
        if rerender
        else "literate-ai/retained-tree-html-rerender-plan-result@1"
        if rerender_plan
        else "literate-ai/retained-tree-html-publication-status-result@1"
        if publication_status
        else "literate-ai/retained-tree-html-recovery-status-result@1"
        if recovery_status is not None
        else "literate-ai/retained-tree-html-continuation-apply-result@1"
        if recover and attempt is not None
        else "literate-ai/retained-tree-html-recovery-apply-result@1"
        if recover
        else "literate-ai/retained-tree-html-continuation-plan-result@1"
        if recovery and attempt is not None
        else "literate-ai/retained-tree-html-recovery-plan-result@1"
        if recovery
        else "literate-ai/retained-tree-html-check-result@1"
        if check
        else "literate-ai/retained-tree-html-apply-result@1"
        if apply
        else "literate-ai/retained-tree-html-plan-result@1"
    )
    try:
        acknowledgement = getattr(args, "ack_plan", None)
        if retain_generations is not None and not (collect_plan or collect):
            raise ValueError("html.tree.retain-generations-requires-collection-action")
        if collect_plan and (
            apply
            or check
            or recovery
            or recover
            or publication_status
            or rerender_plan
            or rerender
            or collect
            or recovery_status is not None
            or attempt is not None
            or acknowledgement is not None
        ):
            raise ValueError("html.tree.collection-plan-is-read-only")
        if collect and (
            apply
            or check
            or recovery
            or recover
            or publication_status
            or rerender_plan
            or rerender
            or collect_plan
            or recovery_status is not None
            or attempt is not None
        ):
            raise ValueError("html.tree.collection-apply-is-separate-action")
        if rerender and (
            apply
            or check
            or recovery
            or recover
            or publication_status
            or rerender_plan
            or recovery_status is not None
            or attempt is not None
        ):
            raise ValueError("html.tree.rerender-apply-is-separate-action")
        if rerender_plan and (
            apply
            or check
            or recovery
            or recover
            or publication_status
            or recovery_status is not None
            or attempt is not None
            or acknowledgement is not None
        ):
            raise ValueError("html.tree.rerender-plan-is-read-only")
        if publication_status and (
            apply
            or check
            or recovery
            or recover
            or recovery_status is not None
            or attempt is not None
            or acknowledgement is not None
        ):
            raise ValueError("html.tree.publication-status-is-read-only")
        if attempt is not None and (
            not (recovery or recover) or recovery_status is not None
        ):
            raise ValueError("html.tree.recovery-attempt-requires-recovery-action")
        if recovery_status is not None and (apply or check or recovery or recover):
            raise ValueError("html.tree.recovery-status-is-read-only")
        if apply and check:
            raise ValueError("html.tree.check-cannot-authorize-publication")
        if recovery and (apply or check):
            raise ValueError("html.tree.recovery-plan-is-read-only")
        if recover and (apply or check or recovery):
            raise ValueError("html.tree.recovery-apply-is-separate-action")
        mutating = apply or recover or rerender or collect
        if mutating and acknowledgement is None:
            raise ValueError("html.tree.explicit-plan-acknowledgement-required")
        if not mutating and acknowledgement is not None:
            raise ValueError("html.tree.acknowledgement-requires-apply")
        acknowledged_identity = (
            ContentIdentity.parse_uri(acknowledgement) if mutating else None
        )
        source = Path(args.declaration).absolute()
        unit_join_path = getattr(args, "unit_join", None)
        unit_custody_root = getattr(args, "unit_custody_root", None)
        if unit_join_path is not None or unit_custody_root is not None:
            if (
                recovery
                or recover
                or recovery_status is not None
                or publication_status
                or rerender_plan
                or rerender
                or collect_plan
                or collect
            ):
                raise ValueError("html.tree.unit.join-unsupported-for-action")
            if (apply or check) and (
                unit_join_path is None or unit_custody_root is None
            ):
                raise ValueError(
                    "html.tree.unit.join-selection-and-custody-root-required"
                )
            if unit_join_path is None:
                raise ValueError(
                    "html.tree.unit.join-selection-and-custody-root-required"
                )
        inputs = PinnedInputClosure(
            maximum_files=2 if unit_join_path is not None else 1,
            maximum_file_bytes=_MAXIMUM_DECLARATION_BYTES,
            maximum_total_bytes=2 * _MAXIMUM_DECLARATION_BYTES
            if unit_join_path is not None
            else _MAXIMUM_DECLARATION_BYTES,
        )
        raw = inputs.pin(source, boundary=source.parent, label="tree-html-declaration")
        declaration = HtmlTreeViewDeclaration.from_dict(
            json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)
        )
        unit_join_selection = None
        if unit_join_path is not None:
            join_file = Path(unit_join_path).absolute()
            raw_join = inputs.pin(
                join_file, boundary=join_file.parent, label="tree-html-unit-join"
            )
            unit_join_selection = HtmlTreeUnitJoinSelection.from_dict(
                json.loads(raw_join, object_pairs_hook=_pairs, parse_constant=_constant)
            )
        if collect_plan:
            plan = plan_html_tree_collection(
                Path(args.root),
                declaration,
                state_root=Path(resolve_user_paths().state_root),
                require_declaration_current=inputs.require_unchanged,
                retain_generations=(
                    1 if retain_generations is None else retain_generations
                ),
            )
            inputs.require_unchanged()
            return {
                "schema": schema,
                "status": "planned",
                "plan": plan,
                "plan_identity": canonical_identity(plan).uri,
            }, 0
        if collect:
            collection = apply_html_tree_collection(
                Path(args.root),
                declaration,
                acknowledged_plan_identity=acknowledged_identity,
                state_root=Path(resolve_user_paths().state_root),
                require_declaration_current=inputs.require_unchanged,
                retain_generations=(
                    1 if retain_generations is None else retain_generations
                ),
            )
            inputs.require_unchanged()
            return {
                "schema": schema,
                "status": "collected",
                "collection": collection,
            }, 0
        if rerender:
            publication = apply_html_tree_rerender(
                Path(args.root),
                declaration,
                acknowledged_plan_identity=acknowledged_identity,
                state_root=Path(resolve_user_paths().state_root),
                require_declaration_current=inputs.require_unchanged,
            )
            inputs.require_unchanged()
            return {
                "schema": schema,
                "status": "published",
                "publication": publication,
            }, 0
        if rerender_plan:
            plan = plan_html_tree_rerender(
                Path(args.root),
                declaration,
                state_root=Path(resolve_user_paths().state_root),
                require_declaration_current=inputs.require_unchanged,
            )
            inputs.require_unchanged()
            return {
                "schema": schema,
                "status": "planned",
                "plan": plan,
                "plan_identity": canonical_identity(plan).uri,
            }, 0
        if publication_status:
            observation = observe_html_tree_publication_status(
                Path(args.root),
                declaration,
                state_root=Path(resolve_user_paths().state_root),
                require_declaration_current=inputs.require_unchanged,
            )
            inputs.require_unchanged()
            return {
                "schema": schema,
                "status": "observed",
                "observation": observation,
            }, 0
        if recovery_status is not None:
            observation = observe_html_tree_recovery_status(
                Path(args.root),
                declaration,
                attempt=recovery_status,
                state_root=Path(resolve_user_paths().state_root),
                require_declaration_current=inputs.require_unchanged,
            )
            inputs.require_unchanged()
            return {
                "schema": schema,
                "status": "observed",
                "observation": observation,
            }, 0
        if recover:
            publication = apply_html_tree_recovery(
                Path(args.root),
                declaration,
                acknowledged_plan_identity=acknowledged_identity,
                state_root=Path(resolve_user_paths().state_root),
                require_declaration_current=inputs.require_unchanged,
                recovery_attempt=attempt,
            )
            inputs.require_unchanged()
            if publication["schema"] == (
                "literate-ai/retained-tree-html-cleanup-replay-result@1"
            ):
                schema = "literate-ai/retained-tree-html-cleanup-replay-apply-result@1"
            elif publication["schema"] == (
                "literate-ai/retained-tree-html-rerender-recovery-result@1"
            ):
                schema = (
                    "literate-ai/retained-tree-html-rerender-recovery-apply-result@1"
                )
            return {
                "schema": schema,
                "status": (
                    "published" if publication.get("published", True) else "cleaned"
                ),
                "publication": publication,
            }, 0
        if recovery:
            plan = plan_html_tree_recovery(
                Path(args.root),
                declaration,
                state_root=Path(resolve_user_paths().state_root),
                require_declaration_current=inputs.require_unchanged,
                recovery_attempt=attempt,
            )
            inputs.require_unchanged()
            if plan["schema"] == "literate-ai/retained-tree-html-cleanup-replay-plan@1":
                schema = "literate-ai/retained-tree-html-cleanup-replay-plan-result@1"
            elif (
                plan["schema"]
                == "literate-ai/retained-tree-html-rerender-recovery-plan@1"
            ):
                schema = (
                    "literate-ai/retained-tree-html-rerender-recovery-plan-result@1"
                )
            return {
                "schema": schema,
                "status": "planned",
                "plan": plan,
                "plan_identity": canonical_identity(plan).uri,
            }, 0
        if check:
            freshness = check_published_html_tree(
                Path(args.root),
                declaration,
                require_declaration_current=inputs.require_unchanged,
                unit_join_selection=unit_join_selection,
                unit_custody_root=None
                if unit_custody_root is None
                else Path(unit_custody_root),
            )
            inputs.require_unchanged()
            return {"schema": schema, "status": "current", "freshness": freshness}, 0
        if apply:
            publication = apply_initial_html_tree(
                Path(args.root),
                declaration,
                acknowledged_plan_identity=acknowledged_identity,
                state_root=Path(resolve_user_paths().state_root),
                require_declaration_current=inputs.require_unchanged,
                unit_join_selection=unit_join_selection,
                unit_custody_root=None
                if unit_custody_root is None
                else Path(unit_custody_root),
            )
            inputs.require_unchanged()
            return {
                "schema": schema,
                "status": "published",
                "publication": publication,
            }, 0
        plan = plan_html_tree_render(
            Path(args.root),
            declaration,
            unit_join_selection=unit_join_selection,
        )
        inputs.require_unchanged()
        return {
            "schema": schema,
            "status": "planned",
            "plan": plan,
            "plan_identity": canonical_identity(plan).uri,
        }, 0
    except HtmlTreeRenderError as exc:
        code, message = exc.code, str(exc)
    except CacheLockError:
        code = "html.tree.publication-lock-unavailable"
        message = "The selected publication target could not be locked safely."
    except CacheDirectoryError:
        code = "html.tree.private-state-unavailable"
        message = "The private managed publication state could not be verified."
    except StorageError:
        code = "html.tree.retained-store-unavailable"
        message = "The retained tree generation store could not be verified."
    except (
        OSError,
        ValueError,
        TypeError,
        ProjectError,
        UnsafeFilesystemPathError,
        RecursionError,
    ) as exc:
        code = (
            "render.tree.collection_unavailable"
            if collect
            else "render.tree.collection_plan_unavailable"
            if collect_plan
            else "render.tree.rerender_unavailable"
            if rerender
            else "render.tree.rerender_plan_unavailable"
            if rerender_plan
            else "render.tree.publication_status_unavailable"
            if publication_status
            else "render.tree.recovery_status_unavailable"
            if recovery_status is not None
            else "render.tree.recovery_unavailable"
            if recover
            else "render.tree.check_unavailable"
            if check
            else "render.tree.apply_unavailable"
            if apply
            else "render.tree.plan_unavailable"
        )
        detail = str(exc)
        if re.fullmatch(r"(?:html\.tree|tree\.shards)\.[A-Za-z0-9_.-]{1,160}", detail):
            # Stable typed policy failures name the actual budget/selection;
            # arbitrary exception text, host paths and input values stay private.
            code = detail
        message = (
            "The declaration, source root, installed renderer or initial output "
            "coordinates could not be verified."
        )
    stale = check and (
        code.startswith(("html.tree.published-", "html.tree.foreign-published-"))
        or code
        in {
            "html.tree.source-stale",
            "html.tree.output-control-file-unsafe",
            "html.tree.output-control-file-changed",
        }
    )
    return {
        "schema": schema,
        "status": "stale" if stale else "refused",
        "refusal": {"code": code, "message": message},
    }, 1
