"""Bounded read-only observations of retained publication journals.

These observations support recovery diagnostics. They never restore an original
publisher, permit an append, or establish current source/output ownership.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .html_tree_journal import (
    _PHASES,
    JOURNAL_STORAGE_RESERVATION,
    MAX_JOURNAL_RECORD_BYTES,
    MAX_JOURNAL_RECORDS,
)
from .html_tree_output_initialization import _node, _read_at, _signature
from .retained_project_inputs import _root

# Charge hostile JSON expansion before decoding any of the four bounded records.
JOURNAL_OBSERVATION_MEMORY_RESERVATION = 64 * JOURNAL_STORAGE_RESERVATION + 65536


@dataclass(frozen=True)
class HtmlTreeJournalObservation:
    """Descriptive historical assertions, freely copyable and never a grant."""

    recorded_phase: str
    record_identities: tuple[str, ...]
    complete_records: int
    incomplete_or_corrupt_record: str | None
    complete_record_contents: tuple[bytes, ...]

    def to_dict(self):
        return {
            "kind": "tree-html-journal-observation",
            "recorded_phase": self.recorded_phase,
            "record_identities": list(self.record_identities),
            "complete_records": self.complete_records,
            "incomplete_or_corrupt_record": self.incomplete_or_corrupt_record,
            "grants_output_ownership": False,
            "current_publication_verified": False,
        }


def _unique_fields(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("html.tree.journal-duplicate-field")
        result[name] = value
    return result


def _nonfinite(_value):
    raise ValueError("html.tree.journal-nonfinite-value")


def _private_directory(path):
    path = _root(path)
    value = path.lstat()
    if (
        value.st_uid != os.geteuid()
        or stat.S_IMODE(value.st_mode) & ~stat.S_ISGID != 0o700
    ):
        raise ValueError("html.tree.private-journal-directory-required")
    return _node(value)


def _record(directory, name):
    """Include a zero-byte interrupted reservation without adopting it."""
    value = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if (
        not stat.S_ISREG(value.st_mode)
        or value.st_nlink != 1
        or value.st_uid != os.geteuid()
        or stat.S_IMODE(value.st_mode) & ~0o600
        or value.st_size > MAX_JOURNAL_RECORD_BYTES
    ):
        raise ValueError("html.tree.journal-record-unsafe")
    if value.st_size:
        signature, content = _read_at(directory, name, MAX_JOURNAL_RECORD_BYTES)
        if signature != _signature(value):
            raise ValueError("html.tree.journal-record-changed")
        return signature, content
    descriptor = os.open(
        name,
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
        dir_fd=directory,
    )
    try:
        signature = _signature(value)
        if (
            _signature(os.fstat(descriptor)) != signature
            or _signature(os.stat(name, dir_fd=directory, follow_symlinks=False))
            != signature
        ):
            raise ValueError("html.tree.journal-record-changed")
        return signature, b""
    finally:
        os.close(descriptor)


def _names(directory):
    result = set()
    with os.scandir(directory) as entries:
        for entry in entries:
            if len(result) >= MAX_JOURNAL_RECORDS or entry.name in result:
                raise ValueError("html.tree.journal-membership-invalid")
            result.add(entry.name)
    if not result or result != {f"{i:04d}.json" for i in range(len(result))}:
        raise ValueError("html.tree.journal-membership-invalid")
    return tuple(sorted(result))


@contextmanager
def observe_html_tree_journal(path, *, expected_prepared_identity, max_memory_bytes):
    """Observe exact current file custody, with no recovery/write capability.

    The caller independently selects the expected prepared intent. A malformed
    last record after that bound intent is reported as incomplete or corrupt,
    never as evidence that its intended phase completed. Every other malformed
    chain, unsafe node or foreign member refuses. Source/output currentness and
    any later recovery authorization remain separate requirements.
    """
    if os.name != "posix":
        raise ValueError("html.tree.native-journal-observation-unsupported")
    if not isinstance(expected_prepared_identity, ContentIdentity):
        raise TypeError("html.tree.typed-prepared-identity-required")
    if (
        type(max_memory_bytes) is not int
        or max_memory_bytes < JOURNAL_OBSERVATION_MEMORY_RESERVATION
    ):
        raise ValueError("html.tree.journal-observation-memory-policy-exceeded")
    path = Path(path)
    parent_node = _private_directory(path.parent)
    directory_node = _private_directory(path)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    process = os.getpid()
    active = True
    parent_fd = os.open(path.parent, flags)
    directory_fd = None
    try:
        directory_fd = os.open(path.name, flags, dir_fd=parent_fd)

        def paths_current():
            if not active or os.getpid() != process:
                raise ValueError("html.tree.journal-observation-ended")
            if (
                _private_directory(path.parent) != parent_node
                or _node(os.fstat(parent_fd)) != parent_node
                or _private_directory(path) != directory_node
                or _node(os.fstat(directory_fd)) != directory_node
                or _node(os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False))
                != directory_node
            ):
                raise ValueError("html.tree.journal-observation-path-changed")

        paths_current()
        names = _names(directory_fd)
        records = tuple((name, *_record(directory_fd, name)) for name in names)

        def require_current():
            paths_current()
            if _names(directory_fd) != names:
                raise ValueError("html.tree.journal-membership-changed")
            for name, signature, content in records:
                if _record(directory_fd, name) != (signature, content):
                    raise ValueError("html.tree.journal-record-changed")
            paths_current()

        phase = None
        previous = None
        complete = 0
        incomplete = None
        identities = []
        for sequence, (name, _signature_value, content) in enumerate(records):
            identities.append("sha256:" + hashlib.sha256(content).hexdigest())
            try:
                record = json.loads(
                    content, object_pairs_hook=_unique_fields, parse_constant=_nonfinite
                )
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
                if sequence == 0 or sequence != len(records) - 1:
                    raise ValueError("html.tree.journal-intent-incomplete") from None
                incomplete = name
                break
            if (
                type(record) is not dict
                or set(record)
                != {
                    "schema",
                    "sequence",
                    "phase",
                    "previous",
                    "data",
                    "grants_output_ownership",
                }
                or record["schema"] != "literate-ai/tree-html-publication-journal@1"
                or type(record["sequence"]) is not int
                or record["sequence"] != sequence
                or record["phase"] != _PHASES[sequence]
                or record["previous"] != previous
                or type(record["data"]) is not dict
                or record["grants_output_ownership"] is not False
                or canonical_json_bytes(record) != content
            ):
                raise ValueError("html.tree.journal-record-invalid")
            if sequence == 0 and canonical_identity(record["data"]) != (
                expected_prepared_identity
            ):
                raise ValueError("html.tree.journal-prepared-intent-mismatch")
            previous = identities[-1]
            phase = record["phase"]
            complete += 1
        require_current()
        yield (
            HtmlTreeJournalObservation(
                phase,
                tuple(identities),
                complete,
                incomplete,
                tuple(item[2] for item in records[:complete]),
            ),
            (require_current),
        )
        require_current()
    finally:
        active = False
        if directory_fd is not None:
            os.close(directory_fd)
        os.close(parent_fd)
