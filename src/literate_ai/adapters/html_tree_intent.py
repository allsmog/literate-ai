"""Bounded private original intent, retained before output mutation.

Intent bytes and physical signatures are descriptive evidence. Neither reading
nor retaining them issues a publisher or authorizes recovery or cleanup.
"""

from __future__ import annotations

import hashlib
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai.contracts.identity import ContentIdentity

from .html_tree_journal_observation import _private_directory
from .html_tree_output_initialization import _node, _read_at, _signature

MAX_HTML_TREE_INTENT_BYTES = 65536
HTML_TREE_INTENT_MEMORY_RESERVATION = 16 * MAX_HTML_TREE_INTENT_BYTES + 65536


@dataclass(frozen=True)
class HtmlTreeIntentObservation:
    content: bytes
    signature: tuple
    identity: ContentIdentity


@contextmanager
def _observe(path, *, require_current, create_content=None, expected_identity=None):
    if os.name != "posix" or not callable(require_current):
        raise TypeError("html.tree.native-intent-context-required")
    path = Path(path)
    parent_node = _private_directory(path.parent)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open(path.parent, flags)
    active, process = True, os.getpid()
    original = None

    def parent_current():
        if not active or os.getpid() != process:
            raise ValueError("html.tree.intent-context-ended")
        if (
            _private_directory(path.parent) != parent_node
            or _node(os.fstat(descriptor)) != parent_node
        ):
            raise ValueError("html.tree.intent-parent-changed")

    def paths_current():
        if not active or os.getpid() != process:
            raise ValueError("html.tree.intent-context-ended")
        require_current()
        parent_current()

    try:
        paths_current()
        if create_content is not None:
            if (
                type(create_content) is not bytes
                or not 0 < len(create_content) <= MAX_HTML_TREE_INTENT_BYTES
                or not isinstance(expected_identity, ContentIdentity)
            ):
                raise ValueError("html.tree.bounded-original-intent-required")
            if (
                "sha256:" + hashlib.sha256(create_content).hexdigest()
                != expected_identity.uri
            ):
                raise ValueError("html.tree.original-intent-identity-differs")
            fd = os.open(
                path.name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=descriptor,
            )
            try:
                remaining = memoryview(create_content)
                while remaining:
                    count = os.write(fd, remaining)
                    if count <= 0:
                        raise ValueError("html.tree.intent-write-incomplete")
                    remaining = remaining[count:]
                os.fsync(fd)
                original = _signature(os.fstat(fd))
            finally:
                os.close(fd)
            os.fsync(descriptor)
        paths_current()
        signature, content = _read_at(descriptor, path.name, MAX_HTML_TREE_INTENT_BYTES)
        # The original signature includes its UID and exact private mode. The
        # common bounded reader already requires a regular, singly linked file.
        if (
            signature[0][3] != os.geteuid()
            or signature[0][2] & 0o7777 != 0o600
            or original is not None
            and signature != original
            or create_content is not None
            and content != create_content
        ):
            raise ValueError("html.tree.original-intent-custody-differs")
        identity = ContentIdentity.parse_uri(
            "sha256:" + hashlib.sha256(content).hexdigest()
        )
        if expected_identity is not None and identity != expected_identity:
            raise ValueError("html.tree.original-intent-identity-differs")

        def current():
            paths_current()
            if _read_at(descriptor, path.name, len(content)) != (signature, content):
                raise ValueError("html.tree.intent-file-changed")
            parent_current()

        current()
        yield HtmlTreeIntentObservation(content, signature, identity), current
        current()
    finally:
        active = False
        os.close(descriptor)


def retain_initial_html_tree_intent(
    path, content, *, expected_identity, require_current
):
    """Create exactly one durable intent file; partial/foreign bytes are retained."""
    if (
        type(content) is not bytes
        or not 0 < len(content) <= MAX_HTML_TREE_INTENT_BYTES
        or not isinstance(expected_identity, ContentIdentity)
    ):
        raise ValueError("html.tree.bounded-original-intent-required")
    return _observe(
        path,
        require_current=require_current,
        create_content=content,
        expected_identity=expected_identity,
    )


def observe_initial_html_tree_intent(path, *, require_current, expected_identity=None):
    """Read an existing original intent without creating state or a writer."""
    return _observe(
        path, require_current=require_current, expected_identity=expected_identity
    )
