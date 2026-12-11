"""Check actual published tree data and independently reobserve current inputs.

Checking creates no caches, output, temporary files or execution/publication
owners. The existing complete no-follow source capture is used in hash-only
mode; historical descriptors cannot substitute for either current source pass.
"""

from __future__ import annotations

from pathlib import Path

from literate_ai._filesystem import require_safe_directory
from literate_ai.contracts.html_tree_unit_cards import HtmlTreeUnitJoinSelection
from literate_ai.contracts.html_trees import HtmlTreeViewDeclaration
from literate_ai.storage import FileSystemCAS

from .html_tree_projection import project_html_tree
from .html_tree_published_output import observe_published_html_tree_output
from .html_tree_render import (
    HtmlTreeRenderError,
    _framework,
    _renderer_identity,
    _source_node,
)
from .html_tree_unit_cards import read_html_tree_unit_package_join
from .native_sdk_tree_custody import _capture_composed_native_tree
from .retained_project_inputs import _root


def check_published_html_tree(
    root,
    declaration,
    *,
    require_declaration_current,
    unit_join_selection=None,
    unit_custody_root=None,
):
    """Return current facts only after complete output and source closing checks.

    The checks are temporal guards, not an atomic snapshot of unrelated source,
    renderer and output trees. Neither recognition nor this result authorizes a
    later write, recovery, collection or exclusion outside the actual context.
    """
    if not isinstance(declaration, HtmlTreeViewDeclaration) or not callable(
        require_declaration_current
    ):
        raise TypeError("html.tree.typed-freshness-context-required")
    if (unit_join_selection is None) != (unit_custody_root is None):
        raise ValueError("html.tree.unit.join-selection-and-custody-root-required")
    unit_store = None
    if unit_join_selection is not None:
        if not isinstance(unit_join_selection, HtmlTreeUnitJoinSelection):
            raise TypeError("html.tree.unit.typed-join-selection-required")
        unit_custody = _root(Path(unit_custody_root))
        require_safe_directory(unit_custody)
        unit_store = FileSystemCAS(unit_custody, create=False)
    require_declaration_current()
    root = _root(Path(root))
    framework = _framework()
    renderer = _renderer_identity(framework)
    request = declaration.resolve(renderer)
    source = _root(root / request.source_root)
    source_node = _source_node(root, request.source_root)
    limits = request.limits

    def authority_current():
        require_declaration_current()
        if (
            _framework() != framework
            or _source_node(root, request.source_root) != source_node
        ):
            raise HtmlTreeRenderError(
                "html.tree.freshness-authority-changed",
                "The source root or installed renderer changed during checking.",
            )

    with observe_published_html_tree_output(root, request) as output:
        observed = closing = None
        try:

            def capture(reserved):
                authority_current()
                tree = _capture_composed_native_tree(
                    source,
                    store=None,
                    limits=limits.source,
                    case_sensitive=request.case_sensitive,
                    max_descriptor_bytes=limits.max_descriptor_bytes,
                    max_descriptor_total_bytes=limits.max_descriptor_total_bytes,
                    max_index_bytes=limits.max_index_bytes,
                    max_metadata_memory_bytes=limits.max_metadata_memory_bytes,
                    output_custody=output,
                    reserved_memory_bytes=reserved,
                    budget_capture=True,
                    retain_payloads=False,
                )
                authority_current()
                return tree

            observed = capture(output.retained_memory_bytes)
            if observed.identity != output.tree.identity:
                raise HtmlTreeRenderError(
                    "html.tree.source-stale",
                    "The current complete source tree differs from the published view.",
                )
            output.require_current(
                reserved_memory_bytes=observed.index.metadata_memory_bound
            )
            # Both source observations remain charged while the independent final
            # capture closes source membership, payload and alias currentness.
            closing = capture(
                output.retained_memory_bytes + observed.index.metadata_memory_bound
            )
            if closing.identity != observed.identity:
                raise HtmlTreeRenderError(
                    "html.tree.source-stale",
                    "The complete source tree changed while checking "
                    "its published view.",
                )
            output.require_current(
                reserved_memory_bytes=(
                    observed.index.metadata_memory_bound
                    + closing.index.metadata_memory_bound
                )
            )
            if unit_join_selection is not None:
                assert unit_store is not None
                if output.staged.unit_summary is None:
                    raise HtmlTreeRenderError(
                        "html.tree.source-stale",
                        "The published view omits the selected ADR 0052 per-unit "
                        "package join.",
                    )
                current_join = read_html_tree_unit_package_join(
                    closing,
                    unit_store,
                    unit_join_selection,
                    limits=limits,
                )
                current_projection = project_html_tree(
                    closing,
                    request,
                    reserved_memory_bytes=output.retained_memory_bytes,
                    unit_join=current_join,
                )
                if (
                    current_projection.unit_summary != output.staged.unit_summary
                    or current_join.status != output.staged.unit_status
                ):
                    raise HtmlTreeRenderError(
                        "html.tree.source-stale",
                        "The current ADR 0052 per-unit package artifacts differ from "
                        "the published view.",
                    )
                output.require_current(
                    reserved_memory_bytes=current_projection.metadata_memory_bound
                )
            authority_current()
            result = {
                "schema": "literate-ai/retained-tree-html-freshness@1",
                "current": True,
                "request_identity": request.identity.uri,
                "renderer_identity": renderer.uri,
                "framework_distribution_identity": (
                    framework.framework_distribution_identity.uri
                ),
                "generation_manifest": output.staged.manifest.to_dict(),
                "source_identity": closing.identity.uri,
                "source_member_count": closing.index.member_count,
                "directory_count": len(closing.directories) + 1,
                "page_count": output.staged.page_count,
                "page_bytes": output.staged.page_bytes,
                "writes_authorized": False,
            }
            if output.staged.unit_summary is not None:
                assert output.staged.unit_status is not None
                result["unit_summary"] = output.staged.unit_summary.to_dict()
                result["unit_count"] = output.staged.unit_count
                result["unit_page_count"] = output.staged.unit_page_count
                result["unit_status"] = output.staged.unit_status.to_dict()
        finally:
            # Source graphs are no longer needed by any output closing guard.
            # Clear them on successful and refused observations alike.
            observed = closing = None
    return result
