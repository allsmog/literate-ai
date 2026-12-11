"""Bounded original-file custody evidence for interrupted tree publication.

CAS records and their root are descriptive commitments. Reading or copying them
does not issue an output owner, authorize recovery, or establish source freshness.
"""

from __future__ import annotations

import json
import re
import stat

from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.storage import FileSystemCAS

from .html_tree_generation import require_html_tree_generation_receipt
from .html_tree_journal_observation import _nonfinite, _unique_fields
from .html_tree_output_checkpoint import snapshot_html_tree_output_checkpoint
from .repository_refresh import _local_identity_wire

MAX_CUSTODY_RECORD_BYTES = 2048
CUSTODY_MEMORY_RESERVATION = 262144


def custody_reservations(staged):
    """Conservative bounds; the output owner still verifies the actual receipt."""
    require_html_tree_generation_receipt(staged)
    maximum = staged.page_count + staged.metadata_record_count + 1
    return (
        maximum,
        MAX_CUSTODY_RECORD_BYTES * (maximum + 1),
        CUSTODY_MEMORY_RESERVATION + 1024 * maximum,
    )


def _bounded_reference(value):
    if (
        not isinstance(value, BlobRef)
        or value.media_type != "application/json"
        or not 0 < value.size <= MAX_CUSTODY_RECORD_BYTES
    ):
        raise ValueError("html.tree.custody-record-reference-invalid")
    return value


def _decode(store, reference):
    content = store.get_bytes(_bounded_reference(reference))
    try:
        value = json.loads(
            content, object_pairs_hook=_unique_fields, parse_constant=_nonfinite
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("html.tree.custody-record-incomplete") from None
    if type(value) is not dict or canonical_json_bytes(value) != content:
        raise ValueError("html.tree.custody-record-noncanonical")
    return value


def _integer_wire(value):
    if type(value) is int:
        return -(2**63) <= value <= 2**63 - 1
    if (
        type(value) is not dict
        or set(value) != {"integer_decimal"}
        or type(value["integer_decimal"]) is not str
        or len(value["integer_decimal"]) > 40
        or re.fullmatch(r"-?[0-9]+", value["integer_decimal"]) is None
    ):
        return False
    return _local_identity_wire(int(value["integer_decimal"])) == value


def _file_record(value):
    if type(value) is not dict or set(value) != {
        "group",
        "name",
        "signature",
        "identity",
        "size",
    }:
        raise ValueError("html.tree.custody-file-record-invalid")
    group, name, signature, size = (
        value[k] for k in ("group", "name", "signature", "size")
    )
    patterns = {
        "control": r"owner\.json",
        "metadata": r"[0-9a-f]{64}\.json",
        "payload": (
            r"(?:manifest\.json|d-[0-9a-f]{64}-[0-9]+\.html"
            r"|u-index-[0-9]+\.html|u-[0-9a-f]{64}-[0-9]+\.html)"
        ),
    }
    if (
        type(group) is not str
        or group not in patterns
        or type(name) is not str
        or len(name) > 128
        or re.fullmatch(patterns[group], name) is None
        or type(size) is not int
        or not 0 < size <= 2**63 - 1
        or type(signature) is not list
        or len(signature) != 5
        or type(signature[0]) is not list
        or len(signature[0]) != 5
        or not all(_integer_wire(v) for v in signature[0] + signature[1:])
        or signature[1] != 1
        or signature[2] != size
        or type(signature[0][2]) is not int
        or not stat.S_ISREG(signature[0][2])
    ):
        raise ValueError("html.tree.custody-file-record-invalid")
    ContentIdentity.parse_uri(value["identity"])
    return group, name


def visit_html_tree_file_custody(
    store,
    reference,
    *,
    request_identity,
    generation_manifest,
    checkpoint_identity,
    maximum_records,
    max_memory_bytes,
    visit,
):
    """Reopen the entire closed chain read-only; the visitor owns live custody.

    The bound root, not a success flag, commits to membership. Every record has
    an exact sequence and hash/size link. Duplicate coordinates, missing blobs,
    unsupported fields and incomplete chains refuse. No filesystem writes occur.
    """
    if (
        not isinstance(store, FileSystemCAS)
        or not isinstance(request_identity, ContentIdentity)
        or not isinstance(generation_manifest, BlobRef)
        or not isinstance(checkpoint_identity, ContentIdentity)
        or not callable(visit)
    ):
        raise TypeError("html.tree.typed-custody-observation-required")
    if (
        type(maximum_records) is not int
        or maximum_records <= 0
        or type(max_memory_bytes) is not int
        or max_memory_bytes < CUSTODY_MEMORY_RESERVATION
    ):
        raise ValueError("html.tree.custody-memory-policy-exceeded")
    root = _decode(store, reference)
    if (
        set(root)
        != {
            "schema",
            "request_identity",
            "generation_manifest",
            "checkpoint_identity",
            "record_count",
            "record_bytes",
            "tail",
            "grants_output_ownership",
        }
        or root["schema"] != "literate-ai/tree-html-file-custody-root@1"
        or root["request_identity"] != request_identity.uri
        or root["generation_manifest"] != generation_manifest.to_dict()
        or root["checkpoint_identity"] != checkpoint_identity.uri
        or root["grants_output_ownership"] is not False
        or type(root["record_count"]) is not int
        or not 0 < root["record_count"] <= maximum_records
        or type(root["record_bytes"]) is not int
        or not 0
        < root["record_bytes"]
        <= MAX_CUSTODY_RECORD_BYTES * root["record_count"]
    ):
        raise ValueError("html.tree.custody-root-invalid")
    if CUSTODY_MEMORY_RESERVATION + 1024 * root["record_count"] > max_memory_bytes:
        raise ValueError("html.tree.custody-memory-policy-exceeded")
    current = BlobRef.from_dict(root["tail"])
    names, total = set(), 0
    for sequence in range(root["record_count"] - 1, -1, -1):
        if total + _bounded_reference(current).size > root["record_bytes"]:
            raise ValueError("html.tree.custody-chain-bytes-differ")
        value = _decode(store, current)
        total += current.size
        if (
            set(value) != {"schema", "sequence", "previous", "file"}
            or value["schema"] != "literate-ai/tree-html-file-custody-record@1"
            or type(value["sequence"]) is not int
            or value["sequence"] != sequence
        ):
            raise ValueError("html.tree.custody-chain-invalid")
        coordinate = _file_record(value["file"])
        if coordinate in names:
            raise ValueError("html.tree.custody-file-duplicate")
        names.add(coordinate)
        visit(value["file"])
        if sequence == 0:
            if value["previous"] is not None:
                raise ValueError("html.tree.custody-chain-invalid")
        else:
            current = _bounded_reference(BlobRef.from_dict(value["previous"]))
    if total != root["record_bytes"]:
        raise ValueError("html.tree.custody-chain-bytes-differ")
    return root["record_count"]


def _retain_provisional_file_custody(
    provisional,
    store,
    staged,
    *,
    request_identity,
    checkpoint,
    require_current,
    require_owner_current,
    verify_checkpoint,
):
    """Persist and verify original live file bindings for a provisional stage."""
    maximum, storage, memory = custody_reservations(staged)
    if (
        not isinstance(store, FileSystemCAS)
        or not isinstance(request_identity, ContentIdentity)
        or not callable(require_current)
        or not callable(require_owner_current)
        or not callable(verify_checkpoint)
    ):
        raise TypeError("html.tree.typed-live-custody-retention-required")
    require_owner_current(reserved_memory_bytes=memory)
    verify_checkpoint()
    count, total, previous = 0, 0, None

    def retain(value):
        nonlocal count, total, previous
        _file_record(value)
        require_current()
        if count >= maximum:
            raise ValueError("html.tree.custody-record-count-exceeded")
        content = canonical_json_bytes(
            {
                "schema": "literate-ai/tree-html-file-custody-record@1",
                "sequence": count,
                "previous": None if previous is None else previous.to_dict(),
                "file": value,
            }
        )
        if (
            len(content) > MAX_CUSTODY_RECORD_BYTES
            or total + len(content) > storage - MAX_CUSTODY_RECORD_BYTES
        ):
            raise ValueError("html.tree.custody-storage-policy-exceeded")
        previous = store.put_bytes(content, media_type="application/json")
        _bounded_reference(previous)
        total += len(content)
        count += 1
        require_current()

    actual = provisional.visit_checkpoint_files(retain)
    if count != actual or not count:
        raise ValueError("html.tree.custody-record-count-differs")
    root = canonical_json_bytes(
        {
            "schema": "literate-ai/tree-html-file-custody-root@1",
            "request_identity": request_identity.uri,
            "generation_manifest": staged.manifest.to_dict(),
            "checkpoint_identity": canonical_identity(checkpoint).uri,
            "record_count": count,
            "record_bytes": total,
            "tail": previous.to_dict(),
            "grants_output_ownership": False,
        }
    )
    if len(root) > MAX_CUSTODY_RECORD_BYTES or total + len(root) > storage:
        raise ValueError("html.tree.custody-storage-policy-exceeded")
    require_current()
    reference = store.put_bytes(root, media_type="application/json")
    visit_html_tree_file_custody(
        store,
        reference,
        request_identity=request_identity,
        generation_manifest=staged.manifest,
        checkpoint_identity=canonical_identity(checkpoint),
        maximum_records=maximum,
        max_memory_bytes=memory,
        visit=provisional.verify_checkpoint_file,
    )
    require_current()
    require_owner_current(reserved_memory_bytes=memory)
    verify_checkpoint()
    return reference


def retain_html_tree_file_custody(
    owner, provisional, store, staged, *, request_identity, checkpoint, require_current
):
    """Persist original live file bindings, then reopen them before publication.

    The caller reserves the returned conservative storage/memory bounds before
    physical generation staging. Interrupted CAS blobs remain unreferenced; the
    journal only names a root after the full original-file comparison succeeds.
    """

    def verify_checkpoint():
        if snapshot_html_tree_output_checkpoint(owner, provisional) != checkpoint:
            raise ValueError("html.tree.custody-checkpoint-changed")

    return _retain_provisional_file_custody(
        provisional,
        store,
        staged,
        request_identity=request_identity,
        checkpoint=checkpoint,
        require_current=require_current,
        require_owner_current=owner.require_current,
        verify_checkpoint=verify_checkpoint,
    )
