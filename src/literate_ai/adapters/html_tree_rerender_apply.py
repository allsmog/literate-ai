"""Acknowledged rerender publication through current source and output custody.

Publishes a new immutable generation beside preserved prior generations and
atomically swaps the separately owned top-level ``index.html`` last after exact
acknowledgement of a current ``literate-ai/retained-tree-html-rerender-plan@1``.
"""

from __future__ import annotations

import hashlib
import os
import stat
import weakref
from contextlib import ExitStack, contextmanager
from pathlib import Path

from literate_ai._cache_lock import cache_lock_path, exclusive_cache_lock
from literate_ai._filesystem import require_safe_directory
from literate_ai.contracts.html_trees import HtmlTreeViewDeclaration
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.storage import FileSystemCAS

from . import html_tree_render as render
from .exclusive_directory import publish_directory_between_owned_parents_exclusive
from .html_publication import OutputSnapshot, publish_html, read_output
from .html_tree_file_custody import (
    _retain_provisional_file_custody,
    custody_reservations,
)
from .html_tree_file_staging import stage_html_tree_files
from .html_tree_generation import StagedHtmlTreeGeneration, stage_html_tree_generation
from .html_tree_generation_files import observe_html_tree_generation_files
from .html_tree_intent import (
    HTML_TREE_INTENT_MEMORY_RESERVATION,
    retain_initial_html_tree_intent,
)
from .html_tree_journal import (
    JOURNAL_MEMORY_RESERVATION,
    JOURNAL_STORAGE_RESERVATION,
    initial_html_tree_journal,
)
from .html_tree_output_checkpoint import CHECKPOINT_MEMORY_RESERVATION
from .html_tree_output_initialization import (
    MAX_INITIAL_TREE_INDEX_BYTES,
    _initial_index,
    _node,
    _publication_signature,
    _read_at,
)
from .html_tree_published_output import MAX_RETAINED_GENERATIONS
from .html_tree_rerender_plan import plan_html_tree_rerender
from .html_tree_rerender_state import (
    MAX_RERENDER_ATTEMPTS,
    _observe_current_published_state,
    _prepared_for_rerender,
    _private_directory,
    _reserve_bounded_attempt,
)
from .native_sdk_tree_custody import _capture_composed_native_tree
from .repository_refresh import _local_identity_wire
from .retained_project_inputs import _root

_ISSUER = object()
_CAPTURE_OWNERS = weakref.WeakKeyDictionary()


class RerenderHtmlTreeOutput:
    """Context-local output custody owner for acknowledged rerender publication."""

    __slots__ = (
        "_namespace",
        "_require_current",
        "_stage_generation",
        "_publish_generation",
        "_retained_memory",
        "_published_index_guard",
        "_checkpoint",
        "__weakref__",
    )

    def __init__(
        self,
        namespace,
        require_current,
        stage_generation,
        publish_generation,
        *,
        retained_memory,
        published_index_guard,
        checkpoint,
        _issuer,
    ):
        if _issuer is not _ISSUER:
            raise TypeError("html.tree.rerender-output-context-required")
        self._namespace = namespace
        self._require_current = require_current
        self._stage_generation = stage_generation
        self._publish_generation = publish_generation
        self._retained_memory = retained_memory
        self._published_index_guard = published_index_guard
        self._checkpoint = checkpoint

    @property
    def namespace(self):
        self._require_current()
        return self._namespace

    @property
    def retained_memory_bytes(self):
        return self._retained_memory()

    def require_current(self, *, reserved_memory_bytes=0):
        self._require_current(reserved_memory_bytes=reserved_memory_bytes)

    def stage_generation(
        self,
        tree,
        store,
        staged,
        *,
        checkpoint_storage_bytes=0,
        checkpoint_memory_bytes=0,
    ):
        return self._stage_generation(
            tree,
            store,
            staged,
            checkpoint_storage_bytes,
            checkpoint_memory_bytes,
        )

    def checkpoint_controls(self, provisional):
        return self._checkpoint(provisional)

    def publish_generation(
        self,
        *,
        require_source_current,
        require_publication_current=None,
    ):
        self._publish_generation(require_source_current, require_publication_current)

    def require_published_index(self, snapshot):
        self._published_index_guard(snapshot)

    def __copy__(self):
        raise TypeError("rerender output handles cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("rerender output handles cannot be copied")

    def __reduce__(self):
        raise TypeError("rerender output handles cannot be restored")


def _rerender_html_tree_capture_exclusions(
    owner, source_root, *, reserved_memory_bytes=0
):
    if type(owner) is not RerenderHtmlTreeOutput:
        raise TypeError("html.tree.rerender-output-owner-required")
    selector = _CAPTURE_OWNERS.get(owner)
    if selector is None:
        raise ValueError("html.tree.rerender-output-context-ended")
    return selector(source_root, reserved_memory_bytes=reserved_memory_bytes)


@contextmanager
def _open_rerender_output(
    *,
    project: Path,
    request,
    owner_snapshot: tuple,
    previous_index_snapshot: OutputSnapshot,
    preserved_generations: tuple[tuple[str, str], ...],
    existing_retained_storage_bytes: int,
    reserved_external_storage_bytes: int,
    reserved_external_memory_bytes: int,
):
    """Hold current namespace and previous-index custody across rerender apply."""
    source = _root(project / request.source_root)
    output = _root(project / request.output_root)
    namespace = output / (".litai-tree-" + request.request_id)
    index = project / request.index_path
    if index != output / "index.html":
        raise ValueError("html.tree.index-outside-output-root")
    project_node = _node(project.lstat())
    source_node = _node(source.lstat())
    output_node = _node(output.lstat())

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    output_fd = os.open(output, flags)
    namespace_fd = None
    active = True
    process = os.getpid()
    provisional = None
    generation = None
    generation_inputs = None
    wrapper = None
    wrapper_fd = None
    wrapper_node = None
    wrapper_owner = None
    published_index = None
    pending_index = None
    issued_owner = None
    staging_started = False
    staging_contexts = ExitStack()
    preserved_names = {"owner.json"}
    for w_name, g_digest in preserved_generations:
        preserved_names.add(w_name)
        preserved_names.add("g-" + g_digest)

    try:
        if _node(os.fstat(output_fd)) != output_node:
            raise ValueError("html.tree.rerender-output-custody-changed")
        namespace_fd = os.open(namespace.name, flags, dir_fd=output_fd)
        namespace_node = _node(os.fstat(namespace_fd))
        if (
            namespace_node[0] != os.fstat(output_fd).st_dev
            or namespace_node[3] != os.geteuid()
            or stat.S_IMODE(namespace_node[2]) & ~stat.S_ISGID != 0o700
        ):
            raise ValueError("html.tree.private-direct-output-namespace-required")
        owner_sig, owner_content = _read_at(namespace_fd, "owner.json", 4096)
        if (owner_sig, owner_content) != owner_snapshot:
            raise ValueError("html.tree.rerender-output-owner-changed")
        owner_node = owner_sig[0]

        def retained_memory():
            if not active or os.getpid() != process:
                raise ValueError("html.tree.rerender-output-context-ended")
            total = 65536 + reserved_external_memory_bytes
            if provisional is not None:
                total += provisional.retained_memory_bytes
            if generation is not None:
                total += generation.retained_memory_bytes
            return total

        def require_paths():
            if not active or os.getpid() != process:
                raise ValueError("html.tree.rerender-output-context-ended")
            if (
                _node(_root(project).lstat()) != project_node
                or _node(_root(source).lstat()) != source_node
                or _node(_root(output).lstat()) != output_node
                or _node(os.fstat(output_fd)) != output_node
                or _node(os.fstat(namespace_fd)) != namespace_node
                or _node(
                    os.stat(namespace.name, dir_fd=output_fd, follow_symlinks=False)
                )
                != namespace_node
            ):
                raise ValueError("html.tree.rerender-output-custody-changed")
            if published_index is None:
                current_idx = read_output(
                    index,
                    maximum_bytes=min(
                        MAX_INITIAL_TREE_INDEX_BYTES, request.limits.max_page_bytes
                    ),
                )
                if current_idx != previous_index_snapshot:
                    raise ValueError("html.tree.rerender-previous-index-changed")
            else:
                snap = _read_at(output_fd, index.name, len(published_index[1]))
                if snap != published_index:
                    raise ValueError("html.tree.published-index-changed")

        def require_namespace(reserved_memory_bytes=0):
            allowed = set(preserved_names)
            if generation is not None:
                generation_path = generation.observed_path(
                    reserved_memory_bytes=(
                        reserved_memory_bytes
                        + 65536
                        + provisional.retained_memory_bytes
                    )
                )
                if (
                    generation_path.parent != namespace
                    or wrapper is None
                    or wrapper_fd is None
                    or _node(os.fstat(wrapper_fd)) != wrapper_node
                    or _node(
                        os.stat(
                            wrapper.name, dir_fd=namespace_fd, follow_symlinks=False
                        )
                    )
                    != wrapper_node
                    or _read_at(wrapper_fd, "owner.json", 4096) != wrapper_owner
                ):
                    raise ValueError("html.tree.provisional-wrapper-changed")
                with os.scandir(wrapper_fd) as entries:
                    w_names = {e.name for e in entries}
                if w_names != {"owner.json"}:
                    raise ValueError("html.tree.provisional-wrapper-changed")
                allowed.update((wrapper.name, generation_path.name))
            elif provisional is not None:
                provisional.require_current()
                allowed.add(provisional.wrapper_path.name)
            if pending_index is not None:
                temporary, expected_snap = pending_index
                if temporary.parent != namespace:
                    raise ValueError("html.tree.index-staging-custody-changed")
                actual = _read_at(
                    namespace_fd, temporary.name, len(expected_snap.content)
                )
                if (
                    actual[1] != expected_snap.content
                    or _publication_signature(actual[0]) != expected_snap.signature
                ):
                    raise ValueError("html.tree.index-staging-custody-changed")
                allowed.add(temporary.name)
            with os.scandir(namespace_fd) as entries:
                names = set()
                for entry in entries:
                    if entry.name not in allowed or entry.name in names:
                        raise ValueError("html.tree.foreign-rerender-output-member")
                    names.add(entry.name)
            if names != allowed:
                raise ValueError("html.tree.rerender-output-member-missing")

        def require_current(*, reserved_memory_bytes=0):
            source_memory = (
                0
                if generation_inputs is None
                else generation_inputs[0].index.metadata_memory_bound
            )
            if (
                type(reserved_memory_bytes) is not int
                or not 0
                <= reserved_memory_bytes
                <= request.limits.max_metadata_memory_bytes
                or reserved_memory_bytes + source_memory + retained_memory()
                > request.limits.max_metadata_memory_bytes
            ):
                raise ValueError("html.tree.output-memory-policy-exceeded")
            require_paths()
            require_namespace(reserved_memory_bytes)
            sig, content = _read_at(namespace_fd, "owner.json", 4096)
            if sig[0] != owner_node or content != owner_content:
                raise ValueError("html.tree.rerender-output-owner-changed")
            require_namespace(reserved_memory_bytes)
            require_paths()

        def stage_generation(
            tree, store, staged, checkpoint_storage, checkpoint_memory
        ):
            nonlocal staging_started, provisional, generation_inputs
            require_current()
            if (
                type(checkpoint_storage) is not int
                or checkpoint_storage < 0
                or type(checkpoint_memory) is not int
                or checkpoint_memory < 0
                or checkpoint_memory > request.limits.max_metadata_memory_bytes
            ):
                raise ValueError("html.tree.checkpoint-reservation-invalid")
            if staging_started:
                raise ValueError("html.tree.rerender-generation-already-reserved")
            if not isinstance(staged, StagedHtmlTreeGeneration) or any(
                type(value) is not int or value < 0 or value > 2**63 - 1
                for value in (
                    staged.page_count,
                    staged.page_bytes,
                    staged.metadata_bytes,
                    staged.metadata_record_count,
                )
            ):
                raise ValueError("html.tree.bounded-generation-reservation-required")
            destination_name = "g-" + staged.manifest.digest
            if destination_name in preserved_names or os.path.lexists(
                namespace / destination_name
            ):
                raise ValueError("html.tree.rerender-generation-already-retained")
            next_index_len = len(_initial_index(request, staged))
            if (
                existing_retained_storage_bytes
                - len(previous_index_snapshot.content)
                + next_index_len
                + 4096
                + staged.page_bytes
                + staged.metadata_bytes
                > request.limits.max_retained_generation_bytes
            ):
                raise ValueError("html.tree.rerender-storage-policy-exceeded")
            if (
                existing_retained_storage_bytes
                - len(previous_index_snapshot.content)
                + next_index_len
                + 4096
                + staged.page_bytes
                + staged.metadata_bytes
                + reserved_external_storage_bytes
                + checkpoint_storage
                > request.limits.max_retained_generation_bytes
            ):
                raise ValueError("html.tree.rerender-storage-policy-exceeded")
            staging_started = True

            def revalidate(candidate):
                nonlocal provisional
                if candidate is None:
                    if provisional is not None:
                        raise ValueError("html.tree.provisional-output-handoff-changed")
                else:
                    if provisional is not None:
                        raise ValueError(
                            "html.tree.provisional-output-handoff-repeated"
                        )
                    provisional = candidate
                require_current()

            observed = staging_contexts.enter_context(
                stage_html_tree_files(
                    namespace,
                    tree,
                    request,
                    store,
                    staged,
                    revalidate_output=revalidate,
                    reserved_memory_bytes=(
                        65536 + reserved_external_memory_bytes + checkpoint_memory
                    ),
                )
            )
            if observed is not provisional:
                raise ValueError("html.tree.provisional-output-handoff-differs")
            generation_inputs = tree, store, staged
            require_current()
            return observed

        def checkpoint_controls(candidate):
            require_current(reserved_memory_bytes=CHECKPOINT_MEMORY_RESERVATION)
            if (
                provisional is None
                or candidate is not provisional
                or generation is not None
            ):
                raise ValueError("html.tree.actual-unpublished-stage-required")
            sig, content = _read_at(namespace_fd, "owner.json", 4096)
            if sig[0] != owner_node or content != owner_content:
                raise ValueError("html.tree.checkpoint-output-control-changed")
            result = {
                "schema": "literate-ai/tree-html-output-checkpoint@1",
                "project_node": _local_identity_wire(project_node),
                "source_node": _local_identity_wire(source_node),
                "output_node": _local_identity_wire(output_node),
                "namespace_node": _local_identity_wire(namespace_node),
                "namespace_owner": {
                    "signature": _local_identity_wire(sig),
                    "identity": "sha256:" + hashlib.sha256(content).hexdigest(),
                },
                "stage": provisional.checkpoint_controls(),
                "grants_output_ownership": False,
                "descendant_file_custody_verified_after_restart": False,
            }
            if len(canonical_json_bytes(result)) > 4096:
                raise ValueError("html.tree.output-checkpoint-record-limit")
            require_current(reserved_memory_bytes=CHECKPOINT_MEMORY_RESERVATION)
            return result

        def publish_generation(require_source_current, require_publication_current):
            nonlocal generation, wrapper, wrapper_fd, wrapper_node
            nonlocal wrapper_owner, published_index, pending_index
            require_current()
            if (
                generation_inputs is None
                or provisional is None
                or generation is not None
                or published_index is not None
            ):
                raise ValueError("html.tree.actual-rerender-generation-required")
            if not callable(require_source_current):
                raise TypeError("html.tree.actual-source-currentness-required")
            if require_publication_current is not None and not callable(
                require_publication_current
            ):
                raise TypeError("html.tree.publication-currentness-callback-required")

            def require_all():
                if require_publication_current is not None:
                    require_publication_current()
                require_source_current()
                require_current()
                if require_publication_current is not None:
                    require_publication_current()

            tree, store, staged = generation_inputs
            content = _initial_index(request, staged)
            require_all()
            payload = provisional.payload_path
            wrapper = provisional.wrapper_path
            wrapper_fd = os.open(wrapper, flags)
            staging_contexts.callback(os.close, wrapper_fd)
            wrapper_node = _node(os.fstat(wrapper_fd))
            if wrapper_node != _node(wrapper.lstat()):
                raise ValueError("html.tree.provisional-wrapper-changed")
            wrapper_owner = _read_at(wrapper_fd, "owner.json", 4096)
            destination = namespace / ("g-" + staged.manifest.digest)
            expected_payload = _node(payload.lstat())
            observed = staging_contexts.enter_context(
                observe_html_tree_generation_files(
                    payload,
                    tree,
                    request,
                    store,
                    staged,
                    expected_node=expected_payload,
                    revalidate_parent_paths=require_paths,
                    reserved_memory_bytes=65536 + provisional.retained_memory_bytes,
                )
            )
            require_all()
            publish_directory_between_owned_parents_exclusive(
                payload,
                destination,
                expected_source=expected_payload[:3],
                expected_source_parent=wrapper_node[:3],
                expected_destination_parent=namespace_node[:3],
            )
            observed.rebind_after_owned_move(destination)
            generation = observed
            require_current()
            os.fsync(wrapper_fd)
            os.fsync(namespace_fd)

            def before_commit():
                require_all()

            def index_staged(temporary, written):
                nonlocal pending_index
                if (
                    pending_index is not None
                    or temporary.parent != namespace
                    or not temporary.name.startswith(".litai-html-")
                    or len(temporary.name) > 128
                    or type(written) is not OutputSnapshot
                    or written.content != content
                ):
                    raise ValueError("html.tree.actual-index-staging-required")
                pending_index = temporary, written
                require_current()

            try:
                created = publish_html(
                    index,
                    content,
                    previous_index_snapshot,
                    revalidate=before_commit,
                    maximum_bytes=min(
                        MAX_INITIAL_TREE_INDEX_BYTES, request.limits.max_page_bytes
                    ),
                    return_snapshot=True,
                    temporary_parent=namespace,
                    revalidate_staged=index_staged,
                )
            finally:
                pending_index = None
            snapshot = _read_at(output_fd, index.name, len(content))
            if (
                created is None
                or snapshot[1] != content
                or created.content != content
                or _publication_signature(snapshot[0]) != created.signature
            ):
                raise ValueError("html.tree.rerender-index-publication-differs")
            published_index = snapshot
            os.fsync(output_fd)
            require_all()

        def require_published_index(snapshot):
            if (
                type(snapshot) is not OutputSnapshot
                or type(snapshot.content) is not bytes
                or not 0 < len(snapshot.content) <= MAX_INITIAL_TREE_INDEX_BYTES
            ):
                raise TypeError("html.tree.bounded-published-index-snapshot-required")
            reserved = 16 * len(snapshot.content)
            require_current(reserved_memory_bytes=reserved)
            if (
                published_index is None
                or _publication_signature(published_index[0]) != snapshot.signature
                or published_index[1] != snapshot.content
            ):
                raise ValueError("html.tree.published-index-observation-differs")
            require_current(reserved_memory_bytes=reserved)

        def capture_selection(selected_source, reserved_memory_bytes=0):
            require_current(reserved_memory_bytes=reserved_memory_bytes)
            selected_source = _root(Path(selected_source))
            if selected_source != source:
                raise ValueError("html.tree.output-owner-source-selection-mismatch")
            directories = frozenset(
                (namespace.relative_to(selected_source).as_posix(),)
                if namespace.is_relative_to(selected_source)
                else ()
            )
            files = frozenset(
                (index.relative_to(selected_source).as_posix(),)
                if index.is_relative_to(selected_source)
                else ()
            )
            return directories, files, require_current

        require_current()
        issued_owner = RerenderHtmlTreeOutput(
            namespace,
            require_current,
            stage_generation,
            publish_generation,
            retained_memory=retained_memory,
            published_index_guard=require_published_index,
            checkpoint=checkpoint_controls,
            _issuer=_ISSUER,
        )
        _CAPTURE_OWNERS[issued_owner] = capture_selection
        yield issued_owner
        require_current()
    finally:
        active = False
        if issued_owner is not None:
            _CAPTURE_OWNERS.pop(issued_owner, None)
        try:
            staging_contexts.close()
        finally:
            if namespace_fd is not None:
                os.close(namespace_fd)
            os.close(output_fd)


def apply_html_tree_rerender(
    root,
    declaration,
    *,
    acknowledged_plan_identity,
    state_root,
    require_declaration_current,
):
    """Apply an acknowledged rerender plan, preserving previous generation(s)."""
    if os.name != "posix":
        raise ValueError("html.tree.native-rerender-apply-unsupported")
    if (
        not isinstance(declaration, HtmlTreeViewDeclaration)
        or not isinstance(acknowledged_plan_identity, ContentIdentity)
        or not callable(require_declaration_current)
    ):
        raise TypeError("html.tree.typed-rerender-apply-required")
    require_declaration_current()
    root = _root(Path(root))
    plan = plan_html_tree_rerender(
        root,
        declaration,
        state_root=state_root,
        require_declaration_current=require_declaration_current,
    )
    require_declaration_current()
    if canonical_identity(plan) != acknowledged_plan_identity:
        raise ValueError("html.tree.rerender-plan-acknowledgement-mismatch")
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
        # Re-plan and re-verify exact acknowledgement under the exclusive lock.
        current_plan = plan_html_tree_rerender(
            root,
            declaration,
            state_root=state_root,
            require_declaration_current=require_declaration_current,
        )
        if (
            canonical_identity(current_plan) != acknowledged_plan_identity
            or current_plan != plan
        ):
            raise ValueError("html.tree.rerender-plan-stale")
        plan_bytes = canonical_json_bytes(current_plan)
        plan_identity = canonical_identity(current_plan)

        with _observe_current_published_state(
            root,
            declaration,
            state_root=state_root,
            require_declaration_current=require_declaration_current,
            require_source_unchanged=False,
            observe_changed_source=True,
        ) as observed:
            history = observed["history"]
            if len(history.retained_generations) >= MAX_RETAINED_GENERATIONS:
                raise ValueError("html.tree.retained-generation-limit-exceeded")
            if (
                history.active.generation_manifest
                != current_plan["previous_generation_manifest"]
                or history.active.source_identity
                != current_plan["previous_source_identity"]
                or history.active.index_signature
                != current_plan["previous_index"]["signature"]
                or history.active.index_identity
                != current_plan["previous_index"]["identity"]
                or observed["active_index_node"]
                != current_plan["previous_index"]["node"]
                or observed["source_tree"].identity.uri
                != current_plan["source_identity"]
            ):
                raise ValueError("html.tree.rerender-plan-stale")

            pub_out = observed["published_output"]
            owner_snapshot = pub_out.owner_snapshot
            previous_index_snapshot = observed["active_index_snapshot"]
            existing_retained_storage = pub_out.total_retained_storage_bytes
            preserved_generations = tuple(
                (w_name, m.digest) for w_name, m, _sz in pub_out.retained_generations
            )
            target = observed["target"]
            cas_root = observed["cas_root"]
            original_plan_identity = observed["original_plan_identity"]
            state_storage_bytes = history.state_storage_bytes
            active_gen = history.active
            target_node = _private_directory(target)
            cas_node = _private_directory(cas_root)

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
            if (
                _private_directory(target) != target_node
                or _private_directory(cas_root) != cas_node
            ):
                raise ValueError("html.tree.state-custody-changed")
            current_fw = render._framework()
            if (
                current_fw != framework
                or render._renderer_identity(current_fw) != renderer
            ):
                raise ValueError("html.tree.rerender-authority-changed")

        reserved_external_storage = (
            state_storage_bytes + len(plan_bytes) + JOURNAL_STORAGE_RESERVATION
        )
        reserved_external_memory = (
            HTML_TREE_INTENT_MEMORY_RESERVATION + JOURNAL_MEMORY_RESERVATION
        )

        with _open_rerender_output(
            project=root,
            request=request,
            owner_snapshot=owner_snapshot,
            previous_index_snapshot=previous_index_snapshot,
            preserved_generations=preserved_generations,
            existing_retained_storage_bytes=existing_retained_storage,
            reserved_external_storage_bytes=reserved_external_storage,
            reserved_external_memory_bytes=reserved_external_memory,
        ) as output_owner:
            require_lock_and_state()
            attempt_id, attempt_dir = _reserve_bounded_attempt(
                target / "rerenders",
                kind="rerender",
                maximum_attempts=MAX_RERENDER_ATTEMPTS,
                maximum_bytes=request.limits.max_retained_generation_bytes,
                require_current=require_lock_and_state,
                new_intent_bytes=len(plan_bytes),
            )
            attempt_node = _private_directory(attempt_dir)

            def require_attempt_state():
                require_lock_and_state()
                if _private_directory(attempt_dir) != attempt_node:
                    raise ValueError("html.tree.rerender-attempt-changed")

            with retain_initial_html_tree_intent(
                attempt_dir / "intent.json",
                plan_bytes,
                expected_identity=plan_identity,
                require_current=require_attempt_state,
            ) as (intent, intent_guard):
                prepared_data = _prepared_for_rerender(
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
                    append(
                        "output-reserved",
                        {
                            "namespace_node": _local_identity_wire(
                                _node(output_owner.namespace.lstat())
                            ),
                            "previous_generation_manifest": (
                                active_gen.generation_manifest
                            ),
                            "previous_index_signature": active_gen.index_signature,
                            "previous_index_identity": active_gen.index_identity,
                        },
                    )

                    # Recapture changed source under current output custody.
                    limits = request.limits
                    source = _root(root / request.source_root)
                    store = FileSystemCAS(cas_root)
                    captured = _capture_composed_native_tree(
                        source,
                        store=store,
                        limits=limits.source,
                        case_sensitive=request.case_sensitive,
                        max_descriptor_bytes=limits.max_descriptor_bytes,
                        max_descriptor_total_bytes=limits.max_descriptor_total_bytes,
                        max_index_bytes=limits.max_index_bytes,
                        max_metadata_memory_bytes=limits.max_metadata_memory_bytes,
                        output_custody=output_owner,
                        reserved_memory_bytes=output_owner.retained_memory_bytes,
                        budget_capture=True,
                        retain_payloads=True,
                    )
                    require_all_state()
                    if (
                        captured.identity.uri != current_plan["source_identity"]
                        or captured.index.member_count
                        != current_plan["source_member_count"]
                    ):
                        raise ValueError("html.tree.rerender-source-changed")

                    staged = stage_html_tree_generation(captured, request, store)
                    _, checkpoint_storage, checkpoint_memory = custody_reservations(
                        staged
                    )
                    provisional = output_owner.stage_generation(
                        captured,
                        store,
                        staged,
                        checkpoint_storage_bytes=checkpoint_storage,
                        checkpoint_memory_bytes=checkpoint_memory,
                    )
                    checkpoint = output_owner.checkpoint_controls(provisional)

                    def verify_checkpoint():
                        if output_owner.checkpoint_controls(provisional) != checkpoint:
                            raise ValueError("html.tree.custody-checkpoint-changed")

                    custody_root = _retain_provisional_file_custody(
                        provisional,
                        store,
                        staged,
                        request_identity=request.identity,
                        checkpoint=checkpoint,
                        require_current=require_all_state,
                        require_owner_current=output_owner.require_current,
                        verify_checkpoint=verify_checkpoint,
                    )
                    append(
                        "generation-staged",
                        {
                            "source_identity": captured.identity.uri,
                            "generation_manifest": staged.manifest.to_dict(),
                            "page_count": staged.page_count,
                            "page_bytes": staged.page_bytes,
                            "metadata_record_count": staged.metadata_record_count,
                            "metadata_bytes": staged.metadata_bytes,
                            "output_checkpoint": checkpoint,
                            "file_custody_root": custody_root.to_dict(),
                        },
                    )

                    def require_source_still_current():
                        require_all_state()
                        closing = _capture_composed_native_tree(
                            source,
                            store=None,
                            limits=limits.source,
                            case_sensitive=request.case_sensitive,
                            max_descriptor_bytes=limits.max_descriptor_bytes,
                            max_descriptor_total_bytes=limits.max_descriptor_total_bytes,
                            max_index_bytes=limits.max_index_bytes,
                            max_metadata_memory_bytes=limits.max_metadata_memory_bytes,
                            output_custody=output_owner,
                            reserved_memory_bytes=(
                                output_owner.retained_memory_bytes
                                + captured.index.metadata_memory_bound
                            ),
                            budget_capture=True,
                            retain_payloads=False,
                        )
                        if (
                            closing.identity != captured.identity
                            or closing.index.member_count != captured.index.member_count
                        ):
                            raise ValueError("html.tree.rerender-source-changed")

                    output_owner.publish_generation(
                        require_source_current=require_source_still_current,
                        require_publication_current=require_all_state,
                    )
                    published_snapshot = read_output(
                        root / request.index_path,
                        maximum_bytes=min(
                            MAX_INITIAL_TREE_INDEX_BYTES, request.limits.max_page_bytes
                        ),
                    )
                    output_owner.require_published_index(published_snapshot)
                    result = {
                        "schema": "literate-ai/retained-tree-html-rerender-result@1",
                        "plan_identity": plan_identity.uri,
                        "original_plan_identity": original_plan_identity.uri,
                        "request_identity": request.identity.uri,
                        "attempt": attempt_id,
                        "previous_generation_manifest": (
                            active_gen.generation_manifest
                        ),
                        "previous_source_identity": active_gen.source_identity,
                        "source_identity": captured.identity.uri,
                        "generation_manifest": staged.manifest.to_dict(),
                        "index_path": request.index_path,
                        "index_identity": "sha256:"
                        + hashlib.sha256(published_snapshot.content).hexdigest(),
                        "index_signature": _local_identity_wire(
                            published_snapshot.signature
                        ),
                        "page_count": staged.page_count,
                        "page_bytes": staged.page_bytes,
                        "previous_generation_preserved": True,
                        "published": True,
                    }
                    append("published", result)
                    require_all_state()
                    return {
                        "schema": "literate-ai/retained-tree-html-rerender-result@1",
                        "attempt": attempt_id,
                        "plan_identity": plan_identity.uri,
                        "original_plan_identity": original_plan_identity.uri,
                        "request_identity": request.identity.uri,
                        "previous_generation_manifest": (
                            active_gen.generation_manifest
                        ),
                        "previous_source_identity": active_gen.source_identity,
                        "source_identity": captured.identity.uri,
                        "generation_manifest": staged.manifest.to_dict(),
                        "index_path": request.index_path,
                        "index_identity": result["index_identity"],
                        "page_count": staged.page_count,
                        "page_bytes": staged.page_bytes,
                        "retained_generation_count": len(history.retained_generations)
                        + 1,
                        "previous_generation_preserved": True,
                        "published": True,
                    }
