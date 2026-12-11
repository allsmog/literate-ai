"""Bounded generation collection for retained-tree HTML publications.

Collection is strictly two-phase (read-only ``plan_html_tree_collection`` +
explicitly acknowledged ``apply_html_tree_collection``). It prunes only oldest
superseded generations beyond the declared ``retain_generations`` bound
(``1 <= N <= MAX_RETAINED_GENERATIONS``), never deletes the active generation
or foreign files, refuses symlinks/hardlinks/path escapes, and unlinks only
signature-verified members bottom-up through ``dir_fd`` with ``O_NOFOLLOW``.
"""

from __future__ import annotations

import os
import re
import stat
from contextlib import ExitStack
from pathlib import Path

from literate_ai._cache_lock import cache_lock_path, exclusive_cache_lock
from literate_ai._filesystem import require_safe_directory
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.html_trees import HtmlTreeViewDeclaration
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from . import html_tree_render as render
from .html_tree_intent import retain_initial_html_tree_intent
from .html_tree_journal import initial_html_tree_journal
from .html_tree_output_initialization import _node, _read_at
from .html_tree_published_generation import observe_published_html_tree_generation
from .html_tree_published_output import (
    MAX_RETAINED_GENERATIONS,
    _control,
    _signature,
    observe_published_html_tree_output,
)
from .html_tree_rerender_state import (
    MAX_COLLECTION_ATTEMPTS,
    _observe_current_published_state,
    _prepared_for_collection,
    _private_directory,
    _reserve_bounded_attempt,
)
from .repository_refresh import _local_identity_wire
from .retained_project_inputs import _root

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_WRAPPER_RE = re.compile(r"^\.staging-[0-9a-f]{32}$")
_GEN_RE = re.compile(r"^g-[0-9a-f]{64}$")
_PAYLOAD_FILE_RE = re.compile(
    r"^(?:manifest\.json|d-[0-9a-f]{64}-[0-9]+\.html|u-index-[0-9]+\.html|u-[0-9a-f]{64}-[0-9]+\.html)$"
)
_METADATA_FILE_RE = re.compile(r"^[0-9a-f]{64}\.json$")


def _validate_retain_generations(retain_generations: int) -> int:
    if (
        type(retain_generations) is not int
        or not 1 <= retain_generations <= MAX_RETAINED_GENERATIONS
    ):
        raise ValueError("html.tree.collection-retain-generations-invalid")
    return retain_generations


def _audit_candidate_generation(
    namespace: Path,
    namespace_fd: int,
    *,
    wrapper_name: str,
    manifest: BlobRef,
    request,
    revalidate_parent_paths,
) -> dict:
    """Audit one superseded generation + wrapper completely before any deletion."""
    gen_name = "g-" + manifest.digest
    if (
        _WRAPPER_RE.fullmatch(wrapper_name) is None
        or _GEN_RE.fullmatch(gen_name) is None
    ):
        raise ValueError("html.tree.collection-candidate-name-invalid")

    with ExitStack() as stack:
        wrapper_fd = os.open(wrapper_name, _DIR_FLAGS, dir_fd=namespace_fd)
        stack.callback(os.close, wrapper_fd)
        w_st = os.fstat(wrapper_fd)
        if (
            w_st.st_uid != os.geteuid()
            or stat.S_IMODE(w_st.st_mode) & ~stat.S_ISGID != 0o700
        ):
            raise ValueError("html.tree.collection-wrapper-custody-invalid")
        with os.scandir(wrapper_fd) as w_entries:
            w_names = {e.name for e in w_entries}
        if w_names != {"owner.json"}:
            raise ValueError("html.tree.foreign-collection-wrapper-member")
        w_owner_sig, w_owner_bytes = _read_at(wrapper_fd, "owner.json", 4096)
        provisional = _control(
            w_owner_bytes,
            "literate-ai/provisional-tree-html-files@1",
            {
                "schema",
                "request_identity",
                "manifest",
                "nonce",
                "source_currentness_claimed",
                "published",
            },
        )
        if (
            provisional["request_identity"] != request.identity.uri
            or provisional["nonce"] != wrapper_name.removeprefix(".staging-")
            or BlobRef.from_dict(provisional["manifest"]) != manifest
            or provisional["source_currentness_claimed"] is not False
            or provisional["published"] is not False
        ):
            raise ValueError("html.tree.collection-wrapper-context-differs")

        # Full semantic verification of the immutable generation directory.
        with observe_published_html_tree_generation(
            namespace / gen_name,
            manifest,
            request,
            revalidate_parent_paths=revalidate_parent_paths,
            reserved_memory_bytes=65536,
        ) as (_tree, staged, _files):
            reclaimable_bytes = (
                staged.page_bytes + staged.metadata_bytes + len(w_owner_bytes)
            )

        gen_fd = os.open(gen_name, _DIR_FLAGS, dir_fd=namespace_fd)
        stack.callback(os.close, gen_fd)
        g_st = os.fstat(gen_fd)
        if g_st.st_uid != os.geteuid():
            raise ValueError("html.tree.collection-generation-custody-invalid")

        payload_files: list[tuple[str, list]] = []
        metadata_files: list[tuple[str, list]] = []
        has_metadata = False
        with os.scandir(gen_fd) as g_entries:
            for item in g_entries:
                if item.name == "metadata":
                    has_metadata = True
                    meta_fd = os.open("metadata", _DIR_FLAGS, dir_fd=gen_fd)
                    stack.callback(os.close, meta_fd)
                    m_dir_st = os.fstat(meta_fd)
                    if m_dir_st.st_uid != os.geteuid():
                        raise ValueError(
                            "html.tree.collection-metadata-custody-invalid"
                        )
                    with os.scandir(meta_fd) as m_entries:
                        for m_item in m_entries:
                            if _METADATA_FILE_RE.fullmatch(m_item.name) is None:
                                raise ValueError(
                                    "html.tree.foreign-collection-generation-member"
                                )
                            m_st = os.stat(
                                m_item.name, dir_fd=meta_fd, follow_symlinks=False
                            )
                            if (
                                not stat.S_ISREG(m_st.st_mode)
                                or m_st.st_uid != os.geteuid()
                                or m_st.st_nlink != 1
                            ):
                                raise ValueError(
                                    "html.tree.foreign-collection-generation-member"
                                )
                            metadata_files.append(
                                (m_item.name, _local_identity_wire(_signature(m_st)))
                            )
                else:
                    if _PAYLOAD_FILE_RE.fullmatch(item.name) is None:
                        raise ValueError(
                            "html.tree.foreign-collection-generation-member"
                        )
                    f_st = os.stat(item.name, dir_fd=gen_fd, follow_symlinks=False)
                    if (
                        not stat.S_ISREG(f_st.st_mode)
                        or f_st.st_uid != os.geteuid()
                        or f_st.st_nlink != 1
                    ):
                        raise ValueError(
                            "html.tree.foreign-collection-generation-member"
                        )
                    payload_files.append(
                        (item.name, _local_identity_wire(_signature(f_st)))
                    )

        return {
            "manifest": manifest.to_dict(),
            "digest": manifest.digest,
            "generation_name": gen_name,
            "generation_signature": _local_identity_wire(_signature(g_st)),
            "wrapper_name": wrapper_name,
            "wrapper_signature": _local_identity_wire(_signature(w_st)),
            "wrapper_owner_signature": _local_identity_wire(w_owner_sig),
            "has_metadata": has_metadata,
            "payload_files": sorted(payload_files),
            "metadata_files": sorted(metadata_files),
            "reclaimable_bytes": reclaimable_bytes,
        }


def _unlink_audited_generation(
    namespace: Path,
    namespace_fd: int,
    audit: dict,
    *,
    request,
    revalidate_parent_paths,
) -> None:
    """Delete one audited superseded generation + wrapper bottom-up via dir_fd."""
    manifest = BlobRef.from_dict(audit["manifest"])
    recheck = _audit_candidate_generation(
        namespace,
        namespace_fd,
        wrapper_name=audit["wrapper_name"],
        manifest=manifest,
        request=request,
        revalidate_parent_paths=revalidate_parent_paths,
    )
    if recheck != audit:
        raise ValueError("html.tree.collection-candidate-changed")

    gen_name = audit["generation_name"]
    wrapper_name = audit["wrapper_name"]

    gen_fd = os.open(gen_name, _DIR_FLAGS, dir_fd=namespace_fd)
    try:
        if audit["has_metadata"]:
            meta_fd = os.open("metadata", _DIR_FLAGS, dir_fd=gen_fd)
            try:
                for name, expected_sig in audit["metadata_files"]:
                    st = os.stat(name, dir_fd=meta_fd, follow_symlinks=False)
                    if _local_identity_wire(_signature(st)) != expected_sig:
                        raise ValueError("html.tree.collection-candidate-changed")
                    os.unlink(name, dir_fd=meta_fd)
                os.fsync(meta_fd)
            finally:
                os.close(meta_fd)
            os.rmdir("metadata", dir_fd=gen_fd)
        for name, expected_sig in audit["payload_files"]:
            st = os.stat(name, dir_fd=gen_fd, follow_symlinks=False)
            if _local_identity_wire(_signature(st)) != expected_sig:
                raise ValueError("html.tree.collection-candidate-changed")
            os.unlink(name, dir_fd=gen_fd)
        os.fsync(gen_fd)
    finally:
        os.close(gen_fd)
    os.rmdir(gen_name, dir_fd=namespace_fd)

    wrapper_fd = os.open(wrapper_name, _DIR_FLAGS, dir_fd=namespace_fd)
    try:
        st = os.stat("owner.json", dir_fd=wrapper_fd, follow_symlinks=False)
        if _local_identity_wire(_signature(st)) != audit["wrapper_owner_signature"]:
            raise ValueError("html.tree.collection-candidate-changed")
        os.unlink("owner.json", dir_fd=wrapper_fd)
        os.fsync(wrapper_fd)
    finally:
        os.close(wrapper_fd)
    os.rmdir(wrapper_name, dir_fd=namespace_fd)
    os.fsync(namespace_fd)


def _build_collection_plan(
    context: dict, declaration: HtmlTreeViewDeclaration, retain_generations: int
) -> tuple[dict, list[dict]]:
    history = context["history"]
    active = history.active
    retained = history.retained_generations
    root = context["root"]
    output = context["output"]
    request = context["request"]
    namespace = output / (".litai-tree-" + request.request_id)

    prune_count = max(0, len(retained) - retain_generations)
    candidates = retained[:prune_count]
    preserved = retained[prune_count:]
    # Active generation MUST always be preserved.
    if active not in preserved or any(
        c.manifest_digest == active.manifest_digest for c in candidates
    ):
        raise ValueError("html.tree.collection-would-delete-active-generation")

    audits: list[dict] = []
    if candidates:
        output_fd = os.open(output, _DIR_FLAGS)
        namespace_fd = None
        try:
            namespace_fd = os.open(namespace.name, _DIR_FLAGS, dir_fd=output_fd)
            for cand in candidates:
                audits.append(
                    _audit_candidate_generation(
                        namespace,
                        namespace_fd,
                        wrapper_name=cand.wrapper_name,
                        manifest=BlobRef.from_dict(cand.generation_manifest),
                        request=request,
                        revalidate_parent_paths=context["require_current"],
                    )
                )
        finally:
            if namespace_fd is not None:
                os.close(namespace_fd)
            os.close(output_fd)

    plan = {
        "schema": "literate-ai/retained-tree-html-collection-plan@1",
        "action": "collect-superseded-generations",
        "root": str(root),
        "declaration": declaration.to_dict(),
        "request_identity": request.identity.uri,
        "renderer_identity": context["renderer"].uri,
        "framework_distribution_identity": (
            context["framework"].framework_distribution_identity.uri
        ),
        "target_identity": context["target_identity"].uri,
        "original_plan_identity": context["original_plan_identity"].uri,
        "retain_generations": retain_generations,
        "retained_generation_count": len(retained),
        "active_generation_manifest": active.generation_manifest,
        "active_index": {
            "index_path": request.index_path,
            "node": context["active_index_node"],
            "signature": active.index_signature,
            "identity": active.index_identity,
            "link_count": 1,
        },
        "collectible_generations": [
            {
                "generation_manifest": a["manifest"],
                "wrapper_name": a["wrapper_name"],
                "reclaimable_bytes": a["reclaimable_bytes"],
            }
            for a in audits
        ],
        "preserved_generations": [g.generation_manifest for g in preserved],
        "reclaimable_bytes": sum(a["reclaimable_bytes"] for a in audits),
        "collection_needed": bool(audits),
        "active_generation_preserved": True,
        "writes_authorized": False,
        "requires_acknowledgement": True,
    }
    return plan, audits


def plan_html_tree_collection(
    root,
    declaration,
    *,
    state_root,
    require_declaration_current,
    retain_generations: int = 1,
):
    """Build a read-only bounded collection plan for superseded generations."""
    _validate_retain_generations(retain_generations)
    with _observe_current_published_state(
        root,
        declaration,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
        require_source_unchanged=False,
        observe_changed_source=False,
    ) as context:
        plan, _audits = _build_collection_plan(context, declaration, retain_generations)
        return plan


def apply_html_tree_collection(
    root,
    declaration,
    *,
    acknowledged_plan_identity,
    state_root,
    require_declaration_current,
    retain_generations: int = 1,
):
    """Prune superseded generations matching an exact acknowledged collection plan."""
    if os.name != "posix":
        raise ValueError("html.tree.native-collection-unsupported")
    if (
        not isinstance(declaration, HtmlTreeViewDeclaration)
        or not isinstance(acknowledged_plan_identity, ContentIdentity)
        or not callable(require_declaration_current)
    ):
        raise TypeError("html.tree.typed-collection-apply-required")
    _validate_retain_generations(retain_generations)
    require_declaration_current()
    root = _root(Path(root))
    plan = plan_html_tree_collection(
        root,
        declaration,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
        retain_generations=retain_generations,
    )
    if canonical_identity(plan) != acknowledged_plan_identity:
        raise ValueError("html.tree.collection-plan-acknowledgement-mismatch")
    if not plan["collectible_generations"]:
        raise ValueError("html.tree.no-superseded-generations-to-collect")

    framework = render._framework()
    renderer = render._renderer_identity(framework)
    request = declaration.resolve(renderer)
    target_identity = ContentIdentity.parse_uri(plan["target_identity"])
    state = _root(Path(state_root))
    state_node = _private_directory(state)
    lock = cache_lock_path(
        state, root / request.index_path, target_identity.digest, "publication.lock"
    )
    lock_descriptor = None
    lock_node = None

    def locked(descriptor):
        nonlocal lock_descriptor, lock_node
        lock_descriptor = descriptor
        lock_node = _node(os.fstat(descriptor))

    with exclusive_cache_lock(lock, timeout_seconds=0, on_locked=locked):
        with _observe_current_published_state(
            root,
            declaration,
            state_root=state_root,
            require_declaration_current=require_declaration_current,
            require_source_unchanged=False,
            observe_changed_source=False,
        ) as context:
            current_plan, audits = _build_collection_plan(
                context, declaration, retain_generations
            )
            if (
                canonical_identity(current_plan) != acknowledged_plan_identity
                or current_plan != plan
            ):
                raise ValueError("html.tree.collection-plan-stale")
            if not audits:
                raise ValueError("html.tree.no-superseded-generations-to-collect")
            plan_bytes = canonical_json_bytes(current_plan)
            plan_identity = canonical_identity(current_plan)
            target = context["target"]
            output = context["output"]
            namespace = output / (".litai-tree-" + request.request_id)
            original_plan_identity = context["original_plan_identity"]
            active = context["history"].active
            target_node = _private_directory(target)

        def require_lock_and_state():
            require_declaration_current()
            if _private_directory(state) != state_node:
                raise ValueError("html.tree.state-custody-changed")
            require_safe_directory(lock.parent)
            held = os.fstat(lock_descriptor)
            named = lock.lstat()
            if (
                _node(held) != lock_node
                or _node(named) != lock_node
                or not stat.S_ISREG(named.st_mode)
                or held.st_uid != os.geteuid()
                or stat.S_IMODE(held.st_mode) != 0o600
                or named.st_nlink != 1
                or named.st_size != held.st_size
            ):
                raise ValueError("html.tree.publication-lock-changed")
            if _private_directory(target) != target_node:
                raise ValueError("html.tree.state-custody-changed")
            if render._framework() != framework:
                raise ValueError("html.tree.collection-authority-changed")

        attempt_id, attempt_dir = _reserve_bounded_attempt(
            target / "collections",
            kind="collection",
            maximum_attempts=MAX_COLLECTION_ATTEMPTS,
            maximum_bytes=request.limits.max_retained_generation_bytes,
            require_current=require_lock_and_state,
            new_intent_bytes=len(plan_bytes),
        )
        attempt_node = _private_directory(attempt_dir)

        def require_attempt_state():
            require_lock_and_state()
            if _private_directory(attempt_dir) != attempt_node:
                raise ValueError("html.tree.collection-attempt-changed")

        with retain_initial_html_tree_intent(
            attempt_dir / "intent.json",
            plan_bytes,
            expected_identity=plan_identity,
            require_current=require_attempt_state,
        ) as (intent, intent_guard):
            prepared_data = _prepared_for_collection(
                intent.identity,
                intent.signature,
                current_plan,
                original_plan_identity=original_plan_identity,
                target_identity=target_identity,
            )
            with initial_html_tree_journal(
                attempt_dir / "journal",
                prepared_data=prepared_data,
                require_current=intent_guard,
            ) as (append, require_all_state):
                output_fd = os.open(output, _DIR_FLAGS)
                namespace_fd = None
                try:
                    namespace_fd = os.open(namespace.name, _DIR_FLAGS, dir_fd=output_fd)
                    namespace_node = _node(os.fstat(namespace_fd))
                    append(
                        "output-reserved",
                        {
                            "namespace_node": _local_identity_wire(namespace_node),
                            "active_generation_manifest": active.generation_manifest,
                            "active_index_signature": active.index_signature,
                        },
                    )
                    append(
                        "generation-staged",
                        {
                            "retain_generations": retain_generations,
                            "active_generation_manifest": active.generation_manifest,
                            "collectible_digests": [a["digest"] for a in audits],
                        },
                    )
                    reclaimed_bytes = 0
                    for audit in audits:
                        _unlink_audited_generation(
                            namespace,
                            namespace_fd,
                            audit,
                            request=request,
                            revalidate_parent_paths=require_all_state,
                        )
                        reclaimed_bytes += audit["reclaimable_bytes"]
                    os.fsync(namespace_fd)
                    os.fsync(output_fd)
                finally:
                    if namespace_fd is not None:
                        os.close(namespace_fd)
                    os.close(output_fd)

                # Re-verify live active output after pruning.
                with observe_published_html_tree_output(root, request) as verified:
                    if verified.staged.manifest.to_dict() != active.generation_manifest:
                        raise ValueError("html.tree.active-generation-changed")
                    remaining_count = len(verified.retained_generations)

                result = {
                    "schema": "literate-ai/retained-tree-html-collection-result@1",
                    "plan_identity": plan_identity.uri,
                    "original_plan_identity": original_plan_identity.uri,
                    "request_identity": request.identity.uri,
                    "attempt": attempt_id,
                    "retain_generations": retain_generations,
                    "active_generation_manifest": active.generation_manifest,
                    "collected_generations": [a["manifest"] for a in audits],
                    "preserved_generations": current_plan["preserved_generations"],
                    "reclaimed_bytes": reclaimed_bytes,
                    "remaining_generation_count": remaining_count,
                    "active_generation_preserved": True,
                }
                append("published", result)
                require_all_state()
                return {
                    "schema": "literate-ai/retained-tree-html-collection-result@1",
                    "attempt": attempt_id,
                    "plan_identity": plan_identity.uri,
                    "original_plan_identity": original_plan_identity.uri,
                    "request_identity": request.identity.uri,
                    "retain_generations": retain_generations,
                    "active_generation_manifest": active.generation_manifest,
                    "collected_generations": [a["manifest"] for a in audits],
                    "preserved_generations": current_plan["preserved_generations"],
                    "reclaimed_bytes": reclaimed_bytes,
                    "remaining_generation_count": remaining_count,
                    "active_generation_preserved": True,
                }
