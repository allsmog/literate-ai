"""Read-only verification of completed rerender and collection state history.

Historical intents and journals are descriptive evidence only; reading them
grants no write, publication, recovery or collection capability. Every directory
and file is opened without following symbolic links and checked within finite
bounds.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai.cache_directories import require_cache_directory_current
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.html_trees import HtmlTreeViewDeclaration
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from . import html_tree_render as render
from .html_publication import read_output
from .html_tree_intent import (
    HTML_TREE_INTENT_MEMORY_RESERVATION,
    MAX_HTML_TREE_INTENT_BYTES,
    observe_initial_html_tree_intent,
)
from .html_tree_journal import JOURNAL_MEMORY_RESERVATION, JOURNAL_STORAGE_RESERVATION
from .html_tree_journal_observation import (
    JOURNAL_OBSERVATION_MEMORY_RESERVATION,
    _nonfinite,
    _private_directory,
    _unique_fields,
    observe_html_tree_journal,
)
from .html_tree_output_initialization import _node
from .html_tree_published_output import (
    MAX_RETAINED_GENERATIONS,
    observe_published_html_tree_output,
)
from .html_tree_recovery_plan import _original_plan
from .html_tree_restart_observation import _members
from .html_tree_state_paths import (
    STATE_PATH_MEMORY_RESERVATION,
    observe_html_tree_authority_paths,
    observe_html_tree_state_paths,
)
from .native_sdk_tree_custody import _capture_composed_native_tree
from .repository_refresh import _local_identity_wire
from .retained_project_inputs import _root

MAX_RERENDER_ATTEMPTS = 16
MAX_COLLECTION_ATTEMPTS = 16
_ATTEMPT_RE = re.compile(r"^[0-9a-f]{32}$")
RERENDER_HISTORY_MEMORY_RESERVATION = (
    HTML_TREE_INTENT_MEMORY_RESERVATION
    + JOURNAL_OBSERVATION_MEMORY_RESERVATION
    + JOURNAL_MEMORY_RESERVATION
    + STATE_PATH_MEMORY_RESERVATION
    + 2 * 65536
)
_RERENDER_RECOVERY_ACTIONS = frozenset(
    {
        "finish-rerender-publication",
        "continue-rerender-index",
        "replay-rerender-cleanup",
        "cleanup-aborted-rerender-stage",
    }
)


@dataclass(frozen=True, slots=True)
class PublishedGenerationRecord:
    generation_manifest: dict
    manifest_digest: str
    source_identity: str
    index_identity: str
    index_signature: list
    wrapper_name: str
    page_count: int
    page_bytes: int
    attempt: str | None


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    attempt: str
    kind: str
    intent_content: bytes
    intent_identity: ContentIdentity
    intent_signature: tuple
    intent_body: dict
    journal: object | None
    record_data: tuple[dict, ...]


@dataclass(frozen=True, slots=True)
class HtmlTreePublicationHistory:
    active: PublishedGenerationRecord
    published_generations: tuple[PublishedGenerationRecord, ...]
    retained_generations: tuple[PublishedGenerationRecord, ...]
    collected_digests: frozenset[str]
    unresolved_rerenders: tuple[AttemptRecord, ...]
    unresolved_collections: tuple[AttemptRecord, ...]
    rerender_attempts: dict[str, AttemptRecord]
    collection_attempts: dict[str, AttemptRecord]
    state_storage_bytes: int


def _has_rerender_or_collection_state(target: Path) -> bool:
    return os.path.lexists(target / "rerenders") or os.path.lexists(
        target / "collections"
    )


def _target_has_rerender_history(root, declaration, state_root) -> bool:
    if os.name != "posix" or not isinstance(declaration, HtmlTreeViewDeclaration):
        return False
    try:
        resolved_root = _root(Path(root))
        framework = render._framework()
        renderer = render._renderer_identity(framework)
        request = declaration.resolve(renderer)
        project_node = _local_identity_wire(_node(resolved_root.lstat()))
        target_identity = canonical_identity(
            {
                "schema": "literate-ai/tree-html-publication-target@1",
                "project_node": project_node,
                "index": str(resolved_root / request.index_path),
            }
        )
        target = _root(Path(state_root)) / "tree-html" / target_identity.digest
    except (OSError, ValueError, TypeError):
        return False
    return _has_rerender_or_collection_state(target)


def _target_has_rerender_attempt(root, declaration, state_root, attempt) -> bool:
    if (
        os.name != "posix"
        or not isinstance(declaration, HtmlTreeViewDeclaration)
        or not isinstance(attempt, str)
        or _ATTEMPT_RE.fullmatch(attempt) is None
    ):
        return False
    try:
        resolved_root = _root(Path(root))
        framework = render._framework()
        renderer = render._renderer_identity(framework)
        request = declaration.resolve(renderer)
        project_node = _local_identity_wire(_node(resolved_root.lstat()))
        target_identity = canonical_identity(
            {
                "schema": "literate-ai/tree-html-publication-target@1",
                "project_node": project_node,
                "index": str(resolved_root / request.index_path),
            }
        )
        target = _root(Path(state_root)) / "tree-html" / target_identity.digest
    except (OSError, ValueError, TypeError):
        return False
    return os.path.lexists(target / "rerenders" / attempt)


def _decode_json_object(content: bytes, error_code: str) -> dict:
    try:
        value = json.loads(
            content, object_pairs_hook=_unique_fields, parse_constant=_nonfinite
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise ValueError(error_code) from None
    if type(value) is not dict or canonical_json_bytes(value) != content:
        raise ValueError(error_code)
    return value


def _prepared_for_rerender(
    intent_identity: ContentIdentity,
    intent_signature: tuple,
    body: dict,
    *,
    original_plan_identity: ContentIdentity,
    target_identity: ContentIdentity,
) -> dict:
    schema = body.get("schema")
    if schema == "literate-ai/retained-tree-html-rerender-plan@1":
        previous_index = body.get("previous_index")
        if (
            type(previous_index) is not dict
            or "signature" not in previous_index
            or "identity" not in previous_index
            or "previous_generation_manifest" not in body
        ):
            raise ValueError("html.tree.rerender-intent-invalid")
        return {
            "operation": "rerender",
            "rerender_plan_identity": intent_identity.uri,
            "original_plan_identity": original_plan_identity.uri,
            "target_identity": target_identity.uri,
            "previous_generation_manifest": body["previous_generation_manifest"],
            "previous_index_signature": previous_index["signature"],
            "previous_index_identity": previous_index["identity"],
            "intent_signature": _local_identity_wire(intent_signature),
        }
    if schema == "literate-ai/retained-tree-html-rerender-recovery-plan@1":
        action = body.get("action")
        interrupted = body.get("interrupted_attempt")
        if (
            action not in _RERENDER_RECOVERY_ACTIONS
            or not isinstance(interrupted, str)
            or _ATTEMPT_RE.fullmatch(interrupted) is None
        ):
            raise ValueError("html.tree.rerender-recovery-intent-invalid")
        return {
            "operation": action,
            "recovery_plan_identity": intent_identity.uri,
            "original_plan_identity": original_plan_identity.uri,
            "target_identity": target_identity.uri,
            "interrupted_attempt": interrupted,
            "intent_signature": _local_identity_wire(intent_signature),
        }
    raise ValueError("html.tree.rerender-intent-invalid")


def _prepared_for_collection(
    intent_identity: ContentIdentity,
    intent_signature: tuple,
    body: dict,
    *,
    original_plan_identity: ContentIdentity,
    target_identity: ContentIdentity,
) -> dict:
    if (
        body.get("schema") != "literate-ai/retained-tree-html-collection-plan@1"
        or type(body.get("retain_generations")) is not int
        or not 1 <= body["retain_generations"] <= MAX_RETAINED_GENERATIONS
        or type(body.get("active_generation_manifest")) is not dict
    ):
        raise ValueError("html.tree.collection-intent-invalid")
    return {
        "operation": "collect-generations",
        "collection_plan_identity": intent_identity.uri,
        "original_plan_identity": original_plan_identity.uri,
        "target_identity": target_identity.uri,
        "retain_generations": body["retain_generations"],
        "active_generation_manifest": body["active_generation_manifest"],
        "intent_signature": _local_identity_wire(intent_signature),
    }


@contextmanager
def _observe_attempt_directory(
    directory: Path,
    *,
    kind: str,
    maximum: int,
    original_plan_identity: ContentIdentity,
    target_identity: ContentIdentity,
    require_evidence_current,
    max_memory_bytes: int,
):
    """Open and guard every attempt under a private rerenders/ or collections/ dir."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    if not os.path.lexists(directory):
        yield {}, 0, require_evidence_current
        return
    with ExitStack() as stack:
        dir_node = _private_directory(directory)
        dir_fd = os.open(directory, flags)
        stack.callback(os.close, dir_fd)
        if _node(os.fstat(dir_fd)) != dir_node:
            raise ValueError(f"html.tree.{kind}-directory-changed")
        names = []
        with os.scandir(dir_fd) as entries:
            for entry in entries:
                if len(names) >= maximum or _ATTEMPT_RE.fullmatch(entry.name) is None:
                    raise ValueError(f"html.tree.{kind}-membership-invalid")
                names.append(entry.name)
        names.sort()
        held_dirs = [(directory, dir_fd, dir_node, frozenset(names))]
        checks = []
        records: dict[str, AttemptRecord] = {}
        storage_bytes = 0

        def parent_current():
            require_evidence_current()
            if (
                _private_directory(directory) != dir_node
                or _node(os.fstat(dir_fd)) != dir_node
            ):
                raise ValueError(f"html.tree.{kind}-directory-changed")
            _members(dir_fd, frozenset(names))

        for attempt in names:
            attempt_path = directory / attempt
            attempt_node = _private_directory(attempt_path)
            attempt_fd = os.open(attempt, flags, dir_fd=dir_fd)
            stack.callback(os.close, attempt_fd)
            if _node(os.fstat(attempt_fd)) != attempt_node:
                raise ValueError(f"html.tree.{kind}-attempt-changed")
            children = set()
            with os.scandir(attempt_fd) as items:
                for item in items:
                    if (
                        item.name not in {"intent.json", "journal"}
                        or item.name in children
                    ):
                        raise ValueError(f"html.tree.foreign-{kind}-attempt-member")
                    children.add(item.name)
            if "intent.json" not in children:
                raise ValueError(f"html.tree.{kind}-intent-missing")
            held_dirs.append(
                (attempt_path, attempt_fd, attempt_node, frozenset(children))
            )

            def _make_attempt_guard(
                p=attempt_path, fd=attempt_fd, n=attempt_node, c=frozenset(children)
            ):
                def guard():
                    parent_current()
                    if _private_directory(p) != n or _node(os.fstat(fd)) != n:
                        raise ValueError(f"html.tree.{kind}-attempt-changed")
                    _members(fd, c)

                return guard

            attempt_guard = _make_attempt_guard()
            intent, intent_current = stack.enter_context(
                observe_initial_html_tree_intent(
                    attempt_path / "intent.json", require_current=attempt_guard
                )
            )
            checks.append(intent_current)
            storage_bytes += len(intent.content)
            body = _decode_json_object(
                intent.content, f"html.tree.{kind}-intent-invalid"
            )
            journal_obs = None
            record_data: list[dict] = []
            if "journal" in children:
                prepared = (
                    _prepared_for_rerender(
                        intent.identity,
                        intent.signature,
                        body,
                        original_plan_identity=original_plan_identity,
                        target_identity=target_identity,
                    )
                    if kind == "rerender"
                    else _prepared_for_collection(
                        intent.identity,
                        intent.signature,
                        body,
                        original_plan_identity=original_plan_identity,
                        target_identity=target_identity,
                    )
                )
                journal_obs, journal_current = stack.enter_context(
                    observe_html_tree_journal(
                        attempt_path / "journal",
                        expected_prepared_identity=canonical_identity(prepared),
                        max_memory_bytes=max_memory_bytes,
                    )
                )
                checks.append(journal_current)
                storage_bytes += JOURNAL_STORAGE_RESERVATION
                record_data = [
                    json.loads(raw)["data"]
                    for raw in journal_obs.complete_record_contents
                ]
            records[attempt] = AttemptRecord(
                attempt=attempt,
                kind=kind,
                intent_content=intent.content,
                intent_identity=intent.identity,
                intent_signature=intent.signature,
                intent_body=body,
                journal=journal_obs,
                record_data=tuple(record_data),
            )

        def all_current():
            require_evidence_current()
            for path, fd, node, expected_members in held_dirs:
                if _private_directory(path) != node or _node(os.fstat(fd)) != node:
                    raise ValueError(f"html.tree.{kind}-custody-changed")
                _members(fd, expected_members)
            for check in checks:
                check()

        all_current()
        yield records, storage_bytes, all_current
        all_current()


def _resolve_wrapper_for_attempt(
    record: AttemptRecord, rerender_attempts: dict[str, AttemptRecord]
) -> str:
    """Resolve the .staging-<nonce> wrapper created for a published rerender."""
    visited = set()
    current = record
    while current is not None:
        if current.attempt in visited:
            raise ValueError("html.tree.rerender-history-cycle")
        visited.add(current.attempt)
        if len(current.record_data) >= 3:
            stage_data = current.record_data[2]
            checkpoint = stage_data.get("output_checkpoint")
            if type(checkpoint) is dict and type(checkpoint.get("stage")) is dict:
                name = checkpoint["stage"].get("name")
                if isinstance(name, str) and re.fullmatch(
                    r"\.staging-[0-9a-f]{32}", name
                ):
                    return name
        if (
            current.intent_body.get("schema")
            == "literate-ai/retained-tree-html-rerender-recovery-plan@1"
        ):
            wrapper = current.intent_body.get("wrapper_name")
            if isinstance(wrapper, str) and re.fullmatch(
                r"\.staging-[0-9a-f]{32}", wrapper
            ):
                return wrapper
            prev_id = current.intent_body.get("interrupted_attempt")
            current = (
                rerender_attempts.get(prev_id) if isinstance(prev_id, str) else None
            )
            continue
        break
    raise ValueError("html.tree.rerender-wrapper-missing")


def _mark_resolved_ancestors(
    attempt_id: str,
    rerender_attempts: dict[str, AttemptRecord],
    resolved: set[str],
) -> None:
    current = attempt_id
    seen = set()
    while (
        isinstance(current, str)
        and current in rerender_attempts
        and current not in seen
    ):
        seen.add(current)
        resolved.add(current)
        rec = rerender_attempts[current]
        if (
            rec.intent_body.get("schema")
            == "literate-ai/retained-tree-html-rerender-recovery-plan@1"
        ):
            current = rec.intent_body.get("interrupted_attempt")
        else:
            break


@contextmanager
def _observe_rerender_history(
    *,
    target: Path,
    original_plan_identity: ContentIdentity,
    target_identity: ContentIdentity,
    initial_data: dict,
    initial_published: dict,
    require_evidence_current,
    max_memory_bytes: int,
):
    """Verify causal chain across initial publication, rerenders, and collections."""
    base_manifest = initial_published["generation_manifest"]
    base_digest = BlobRef.from_dict(base_manifest).digest
    base_wrapper = initial_data["output_checkpoint"]["stage"]["name"]
    base_record = PublishedGenerationRecord(
        generation_manifest=base_manifest,
        manifest_digest=base_digest,
        source_identity=initial_published["source_identity"],
        index_identity=initial_published["index_identity"],
        index_signature=initial_published["index_signature"],
        wrapper_name=base_wrapper,
        page_count=initial_published["page_count"],
        page_bytes=initial_published["page_bytes"],
        attempt=None,
    )
    with (
        _observe_attempt_directory(
            target / "rerenders",
            kind="rerender",
            maximum=MAX_RERENDER_ATTEMPTS,
            original_plan_identity=original_plan_identity,
            target_identity=target_identity,
            require_evidence_current=require_evidence_current,
            max_memory_bytes=max_memory_bytes,
        ) as (rerender_attempts, rerender_bytes, rerenders_current),
        _observe_attempt_directory(
            target / "collections",
            kind="collection",
            maximum=MAX_COLLECTION_ATTEMPTS,
            original_plan_identity=original_plan_identity,
            target_identity=target_identity,
            require_evidence_current=rerenders_current,
            max_memory_bytes=max_memory_bytes,
        ) as (collection_attempts, collection_bytes, collections_current),
    ):
        resolved_attempts: set[str] = set()
        publishing_edges: dict[
            tuple[str, bytes], list[tuple[AttemptRecord, PublishedGenerationRecord]]
        ] = {}
        incomplete_rerenders: list[AttemptRecord] = []

        for attempt_id in sorted(rerender_attempts):
            rec = rerender_attempts[attempt_id]
            complete = (
                rec.journal is not None
                and rec.journal.complete_records == 4
                and rec.journal.recorded_phase == "published"
                and rec.journal.incomplete_or_corrupt_record is None
            )
            if not complete:
                incomplete_rerenders.append(rec)
                continue
            published = rec.record_data[3]
            schema = rec.intent_body.get("schema")
            if schema == "literate-ai/retained-tree-html-rerender-plan@1":
                if (
                    published.get("schema")
                    != "literate-ai/retained-tree-html-rerender-result@1"
                    or published.get("published") is not True
                ):
                    raise ValueError("html.tree.rerender-published-record-invalid")
                prev_digest = BlobRef.from_dict(
                    rec.intent_body["previous_generation_manifest"]
                ).digest
                prev_sig = canonical_json_bytes(
                    rec.intent_body["previous_index"]["signature"]
                )
                new_manifest = published["generation_manifest"]
                new_digest = BlobRef.from_dict(new_manifest).digest
                gen_rec = PublishedGenerationRecord(
                    generation_manifest=new_manifest,
                    manifest_digest=new_digest,
                    source_identity=published["source_identity"],
                    index_identity=published["index_identity"],
                    index_signature=published["index_signature"],
                    wrapper_name=_resolve_wrapper_for_attempt(rec, rerender_attempts),
                    page_count=published["page_count"],
                    page_bytes=published["page_bytes"],
                    attempt=attempt_id,
                )
                publishing_edges.setdefault((prev_digest, prev_sig), []).append(
                    (rec, gen_rec)
                )
            elif schema == "literate-ai/retained-tree-html-rerender-recovery-plan@1":
                if (
                    published.get("schema")
                    != "literate-ai/retained-tree-html-rerender-recovery-result@1"
                ):
                    raise ValueError("html.tree.rerender-recovery-record-invalid")
                _mark_resolved_ancestors(
                    rec.intent_body["interrupted_attempt"],
                    rerender_attempts,
                    resolved_attempts,
                )
                if published.get("published") is True:
                    prev_digest = BlobRef.from_dict(
                        rec.intent_body["previous_generation_manifest"]
                    ).digest
                    prev_sig = canonical_json_bytes(
                        rec.intent_body["previous_index"]["signature"]
                    )
                    new_manifest = published["generation_manifest"]
                    new_digest = BlobRef.from_dict(new_manifest).digest
                    gen_rec = PublishedGenerationRecord(
                        generation_manifest=new_manifest,
                        manifest_digest=new_digest,
                        source_identity=published["source_identity"],
                        index_identity=published["index_identity"],
                        index_signature=published["index_signature"],
                        wrapper_name=_resolve_wrapper_for_attempt(
                            rec, rerender_attempts
                        ),
                        page_count=published["page_count"],
                        page_bytes=published["page_bytes"],
                        attempt=attempt_id,
                    )
                    publishing_edges.setdefault((prev_digest, prev_sig), []).append(
                        (rec, gen_rec)
                    )
            else:
                raise ValueError("html.tree.rerender-intent-invalid")

        # Walk linear causal chain starting from initial publication.
        published_generations = [base_record]
        used_attempts: set[str] = set()
        seen_digests = {base_record.manifest_digest}
        current = base_record
        while True:
            key = (
                current.manifest_digest,
                canonical_json_bytes(current.index_signature),
            )
            next_items = publishing_edges.get(key)
            if not next_items:
                break
            if len(next_items) != 1:
                raise ValueError("html.tree.rerender-history-forked")
            att_rec, next_gen = next_items[0]
            if att_rec.attempt in used_attempts:
                raise ValueError("html.tree.rerender-history-cycle")
            used_attempts.add(att_rec.attempt)
            published_generations.append(next_gen)
            seen_digests.add(next_gen.manifest_digest)
            current = next_gen

        total_publishing = sum(len(v) for v in publishing_edges.values())
        if len(used_attempts) != total_publishing:
            raise ValueError("html.tree.rerender-history-disjoint")

        unresolved_rerenders = tuple(
            rec for rec in incomplete_rerenders if rec.attempt not in resolved_attempts
        )

        # Validate collections.
        collected_digests: set[str] = set()
        unresolved_collections: list[AttemptRecord] = []
        for attempt_id in sorted(collection_attempts):
            rec = collection_attempts[attempt_id]
            complete = (
                rec.journal is not None
                and rec.journal.complete_records == 4
                and rec.journal.recorded_phase == "published"
                and rec.journal.incomplete_or_corrupt_record is None
            )
            if not complete:
                unresolved_collections.append(rec)
                continue
            published = rec.record_data[3]
            if (
                published.get("schema")
                != "literate-ai/retained-tree-html-collection-result@1"
                or published.get("active_generation_preserved") is not True
            ):
                raise ValueError("html.tree.collection-record-invalid")
            for item in published.get("collected_generations", ()):
                digest = BlobRef.from_dict(item).digest
                if (
                    digest not in seen_digests
                    or digest == current.manifest_digest
                    or digest in collected_digests
                ):
                    raise ValueError("html.tree.collection-history-invalid")
                collected_digests.add(digest)

        retained_generations = tuple(
            gen
            for gen in published_generations
            if gen.manifest_digest not in collected_digests
        )
        if not retained_generations or retained_generations[-1] != current:
            raise ValueError("html.tree.active-generation-missing-from-history")

        history = HtmlTreePublicationHistory(
            active=current,
            published_generations=tuple(published_generations),
            retained_generations=retained_generations,
            collected_digests=frozenset(collected_digests),
            unresolved_rerenders=unresolved_rerenders,
            unresolved_collections=tuple(unresolved_collections),
            rerender_attempts=rerender_attempts,
            collection_attempts=collection_attempts,
            state_storage_bytes=rerender_bytes + collection_bytes,
        )
        yield history, collections_current
        collections_current()


@contextmanager
def _observe_current_published_state(
    root,
    declaration,
    *,
    state_root,
    require_declaration_current,
    require_source_unchanged=True,
    observe_changed_source=False,
    allow_unresolved_rerender=False,
    reserved_external_memory_bytes=0,
):
    """Verify full original + rerender + collection custody alongside live output."""
    if (
        os.name != "posix"
        or not isinstance(declaration, HtmlTreeViewDeclaration)
        or not callable(require_declaration_current)
    ):
        raise TypeError("html.tree.typed-published-state-context-required")
    require_declaration_current()
    root = _root(Path(root))
    framework = render._framework()
    renderer = render._renderer_identity(framework)
    request = declaration.resolve(renderer)
    evidence_memory = (
        RERENDER_HISTORY_MEMORY_RESERVATION + reserved_external_memory_bytes
    )
    if (
        type(reserved_external_memory_bytes) is not int
        or reserved_external_memory_bytes < 0
        or evidence_memory >= request.limits.max_metadata_memory_bytes
    ):
        raise ValueError("html.tree.recovery-plan-memory-policy-exceeded")
    source = _root(root / request.source_root)
    output = _root(root / request.output_root)
    source_node = render._source_node(root, request.source_root)
    project_node = _local_identity_wire(_node(root.lstat()))
    state = _root(Path(state_root))
    state_node = _private_directory(state)
    if (
        state.is_relative_to(source)
        or source.is_relative_to(state)
        or state.is_relative_to(output)
        or output.is_relative_to(state)
    ):
        raise ValueError("html.tree.state-overlaps-source-or-output")
    target_identity = canonical_identity(
        {
            "schema": "literate-ai/tree-html-publication-target@1",
            "project_node": project_node,
            "index": str(root / request.index_path),
        }
    )
    managed = state / "tree-html"
    target = managed / target_identity.digest
    cas_root = target / "cas"
    nodes = {}
    for path in (managed, target, cas_root):
        nodes[path] = _private_directory(path)
        require_cache_directory_current(path, kind="object", project_root=state)

    def authority_current():
        require_declaration_current()
        if render._framework() != framework:
            raise ValueError("html.tree.recovery-authority-changed")
        coordinates_current()
        state_current()

    with (
        observe_html_tree_authority_paths(
            root, source, project_node, source_node
        ) as coordinates_current,
        observe_html_tree_state_paths(state, state_node, nodes) as state_current,
        observe_initial_html_tree_intent(
            target / "intent.json", require_current=authority_current
        ) as (intent, intent_current),
    ):
        original = _original_plan(
            intent.content, root, declaration, request, framework, renderer
        )
        prepared = canonical_identity(
            {
                "plan_identity": intent.identity.uri,
                "request_identity": request.identity.uri,
                "target_identity": target_identity.uri,
                "intent_signature": _local_identity_wire(intent.signature),
            }
        )
        with observe_html_tree_journal(
            target / "journal",
            expected_prepared_identity=prepared,
            max_memory_bytes=request.limits.max_metadata_memory_bytes,
        ) as (journal, journal_current):
            if (
                journal.complete_records != 4
                or journal.recorded_phase != "published"
                or journal.incomplete_or_corrupt_record is not None
            ):
                raise ValueError(
                    "html.tree.completed-initial-publication-journal-required"
                )
            initial_data = json.loads(journal.complete_record_contents[2])["data"]
            initial_published = json.loads(journal.complete_record_contents[3])["data"]
            checkpoint = initial_data.get("output_checkpoint")
            reserved = json.loads(journal.complete_record_contents[1])["data"]
            if (
                type(checkpoint) is not dict
                or reserved != {"namespace_node": checkpoint.get("namespace_node")}
                or checkpoint.get("project_node") != project_node
                or checkpoint.get("output_node")
                != original["output_plan"]["output_node"]
                or checkpoint.get("source_node") != source_node
            ):
                raise ValueError("html.tree.original-recovery-bindings-differ")

            def initial_evidence_current():
                intent_current()
                journal_current()

            with _observe_rerender_history(
                target=target,
                original_plan_identity=intent.identity,
                target_identity=target_identity,
                initial_data=initial_data,
                initial_published=initial_published,
                require_evidence_current=initial_evidence_current,
                max_memory_bytes=request.limits.max_metadata_memory_bytes,
            ) as (history, history_current):
                if not allow_unresolved_rerender:
                    if history.unresolved_rerenders:
                        raise ValueError(
                            "html.tree.interrupted-rerender-requires-recovery"
                        )
                    if history.unresolved_collections:
                        raise ValueError(
                            "html.tree.interrupted-collection-requires-recovery"
                        )
                with ExitStack() as stack:
                    published_output = None
                    active_index_node = None
                    active_index_snapshot = None
                    if not allow_unresolved_rerender:
                        published_output = stack.enter_context(
                            observe_published_html_tree_output(root, request)
                        )
                        active = history.active
                        index_path = root / request.index_path
                        maximum = min(65536, request.limits.max_page_bytes)
                        active_index_snapshot = read_output(
                            index_path, maximum_bytes=maximum
                        )
                        if (
                            active_index_snapshot is None
                            or _local_identity_wire(active_index_snapshot.signature)
                            != active.index_signature
                            or "sha256:"
                            + hashlib.sha256(active_index_snapshot.content).hexdigest()
                            != active.index_identity
                            or published_output.staged.manifest.to_dict()
                            != active.generation_manifest
                        ):
                            raise ValueError("html.tree.active-published-index-differs")
                        index_stat = index_path.lstat()
                        if (
                            index_stat.st_uid != os.geteuid()
                            or index_stat.st_nlink != 1
                        ):
                            raise ValueError("html.tree.active-published-index-differs")
                        active_index_node = _local_identity_wire(_node(index_stat))
                        on_disk = {
                            (w_name, m.digest)
                            for w_name, m, _sz in published_output.retained_generations
                        }
                        expected_disk = {
                            (item.wrapper_name, item.manifest_digest)
                            for item in history.retained_generations
                        }
                        if on_disk != expected_disk:
                            raise ValueError(
                                "html.tree.retained-generation-history-differs"
                            )

                    source_tree = None
                    if (
                        require_source_unchanged or observe_changed_source
                    ) and published_output is not None:
                        limits = request.limits

                        def capture(reserved_mem):
                            history_current()
                            published_output.require_current()
                            captured = _capture_composed_native_tree(
                                source,
                                store=None,
                                limits=limits.source,
                                case_sensitive=request.case_sensitive,
                                max_descriptor_bytes=limits.max_descriptor_bytes,
                                max_descriptor_total_bytes=limits.max_descriptor_total_bytes,
                                max_index_bytes=limits.max_index_bytes,
                                max_metadata_memory_bytes=limits.max_metadata_memory_bytes,
                                output_custody=published_output,
                                reserved_memory_bytes=reserved_mem,
                                budget_capture=True,
                                retain_payloads=False,
                            )
                            history_current()
                            return captured

                        observed = capture(published_output.retained_memory_bytes)
                        if (
                            require_source_unchanged
                            and observed.identity.uri != history.active.source_identity
                        ):
                            raise ValueError("html.tree.recovery-source-stale")
                        if (
                            observe_changed_source
                            and observed.identity.uri == history.active.source_identity
                        ):
                            raise ValueError("html.tree.rerender-source-unchanged")
                        published_output.require_current(
                            reserved_memory_bytes=observed.index.metadata_memory_bound
                        )
                        closing = capture(
                            published_output.retained_memory_bytes
                            + observed.index.metadata_memory_bound
                        )
                        if closing.identity != observed.identity:
                            raise ValueError("html.tree.recovery-source-stale")
                        published_output.require_current(
                            reserved_memory_bytes=(
                                observed.index.metadata_memory_bound
                                + closing.index.metadata_memory_bound
                            )
                        )
                        source_tree = closing

                    def full_current():
                        history_current()
                        if published_output is not None:
                            published_output.require_current()

                    context = {
                        "root": root,
                        "source": source,
                        "output": output,
                        "state": state,
                        "target": target,
                        "cas_root": cas_root,
                        "framework": framework,
                        "renderer": renderer,
                        "request": request,
                        "target_identity": target_identity,
                        "original_plan_identity": intent.identity,
                        "original_intent": intent,
                        "original_intent_signature": _local_identity_wire(
                            intent.signature
                        ),
                        "initial_journal": journal,
                        "initial_data": initial_data,
                        "initial_published": initial_published,
                        "checkpoint": checkpoint,
                        "history": history,
                        "published_output": published_output,
                        "active_index_node": active_index_node,
                        "active_index_snapshot": active_index_snapshot,
                        "source_tree": source_tree,
                        "require_current": full_current,
                        "history_current": history_current,
                    }
                    try:
                        yield context
                        full_current()
                    finally:
                        stack.__exit__(*sys.exc_info())


def _reserve_bounded_attempt(
    parent: Path,
    *,
    kind: str,
    maximum_attempts: int,
    maximum_bytes: int,
    require_current,
    new_intent_bytes: int,
) -> tuple[str, Path]:
    """Create a fresh private attempt directory under rerenders/ or collections/."""
    require_current()
    if (
        type(new_intent_bytes) is not int
        or not 0 < new_intent_bytes <= MAX_HTML_TREE_INTENT_BYTES
    ):
        raise ValueError(f"html.tree.{kind}-storage-policy-exceeded")
    if not os.path.lexists(parent):
        os.mkdir(parent, 0o700)
    parent_node = _private_directory(parent)
    count = 0
    retained_bytes = 0
    with os.scandir(parent) as entries:
        for entry in entries:
            if count >= maximum_attempts or _ATTEMPT_RE.fullmatch(entry.name) is None:
                raise ValueError(f"html.tree.{kind}-membership-invalid")
            _private_directory(Path(entry.path))
            with os.scandir(entry.path) as children:
                names = set()
                for item in children:
                    if (
                        item.name not in {"intent.json", "journal"}
                        or item.name in names
                    ):
                        raise ValueError(f"html.tree.foreign-{kind}-attempt-member")
                    names.add(item.name)
                    if item.name == "intent.json":
                        val = item.stat(follow_symlinks=False)
                        if (
                            not stat.S_ISREG(val.st_mode)
                            or val.st_uid != os.geteuid()
                            or val.st_nlink != 1
                            or val.st_size > MAX_HTML_TREE_INTENT_BYTES
                            or stat.S_IMODE(val.st_mode) != 0o600
                        ):
                            raise ValueError(f"html.tree.foreign-{kind}-attempt-member")
                        retained_bytes += val.st_size
            if "journal" in names:
                journal = Path(entry.path) / "journal"
                _private_directory(journal)
                records = 0
                with os.scandir(journal) as children:
                    for child in children:
                        if records >= 4 or child.name not in {
                            f"{i:04d}.json" for i in range(4)
                        }:
                            raise ValueError(f"html.tree.foreign-{kind}-attempt-member")
                        val = child.stat(follow_symlinks=False)
                        if (
                            not stat.S_ISREG(val.st_mode)
                            or val.st_uid != os.geteuid()
                            or val.st_nlink != 1
                            or val.st_size > 4096
                            or stat.S_IMODE(val.st_mode) != 0o600
                        ):
                            raise ValueError(f"html.tree.foreign-{kind}-attempt-member")
                        records += 1
                retained_bytes += JOURNAL_STORAGE_RESERVATION
            count += 1
    if (
        count >= maximum_attempts
        or retained_bytes + new_intent_bytes + JOURNAL_STORAGE_RESERVATION
        > maximum_bytes
    ):
        raise ValueError(f"html.tree.{kind}-storage-policy-exceeded")
    require_current()
    if _private_directory(parent) != parent_node:
        raise ValueError(f"html.tree.{kind}-parent-changed")
    name = secrets.token_hex(16)
    selected = parent / name
    os.mkdir(selected, 0o700)
    _private_directory(selected)
    for directory in (parent.parent, parent):
        descriptor = os.open(
            directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    require_current()
    return name, selected
