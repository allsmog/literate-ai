"""Bounded descriptive restart bindings from original live output contexts.

The checkpoint never grants mutation, cleanup, source exclusion or recovery.
Individual descendant files still require complete deterministic reopening.
"""

from __future__ import annotations

from literate_ai.contracts.identity import canonical_json_bytes

from .html_tree_file_staging import ProvisionalHtmlTreeFiles
from .html_tree_output_initialization import InitialHtmlTreeOutput

CHECKPOINT_MEMORY_RESERVATION = 16 * 2 * 4096 + 65536


def snapshot_html_tree_output_checkpoint(owner, provisional):
    """Describe exact original controls before the generation publication move.

    Both contexts must still be live. Their full namespace/file guards run before
    and after reading these bounded controls. The caller must durably retain this
    description before publication; serializing it cannot restore either context.
    """
    if (
        type(owner) is not InitialHtmlTreeOutput
        or type(provisional) is not ProvisionalHtmlTreeFiles
    ):
        raise TypeError("html.tree.original-checkpoint-contexts-required")
    owner.require_current(reserved_memory_bytes=CHECKPOINT_MEMORY_RESERVATION)
    provisional.require_current()
    result = owner.checkpoint_controls(provisional)
    owner.require_current(reserved_memory_bytes=CHECKPOINT_MEMORY_RESERVATION)
    provisional.require_current()
    if len(canonical_json_bytes(result)) > 4096:
        raise ValueError("html.tree.output-checkpoint-record-limit")
    return result
