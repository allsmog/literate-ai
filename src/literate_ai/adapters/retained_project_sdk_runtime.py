"""Own fresh locked SDK producers through public retained execution and admission."""

import hashlib
import logging
import os
import stat
from collections.abc import Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from literate_ai.adapters import standard_lifecycle_binding as _binding_module
from literate_ai.adapters.native_sdk_acquisition import NativeSdkProjectAcquisition
from literate_ai.adapters.native_sdk_consumer import NativeSdkConsumerInputs
from literate_ai.adapters.native_sdk_recipes import select_native_sdk_recipes
from literate_ai.adapters.retained_project_sdks import read_retained_sdk_policy
from literate_ai.adapters.retained_sdk_authority import current_retained_sdk_snapshots
from literate_ai.adapters.standard_lifecycle_binding import (
    _is_racy_stat,
    _member_stat_stamp,
    _parent_stat_stamp,
    _read_stable_member_observed,
    scoped_installed_framework_distribution_observations,
)
from literate_ai.contracts import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.contracts.native_tree_shards import MAX_DESCRIPTOR_TOTAL_BYTES
from literate_ai.contracts.retained_project_sdks import (
    RetainedProjectSdkSelectionPolicy,
)
from literate_ai.security import (
    AuthorizationError,
    AuthorizationRevocationSet,
    BuildAuthorization,
    SecurityPolicy,
    SecurityProfile,
)

_MAX_SCOPED_SDK_RUNTIME_OBSERVATIONS = 8
_MAX_SCOPED_WATCHED_MEMBERS = 512
_AUTHORITY_MEMBER_ROLES = frozenset(
    {
        "build-definition",
        "test-definition",
        "docs-definition",
        "test-policy",
        "acceptance-policy",
        "release-policy",
        "sdk-policy",
    }
)


@dataclass(frozen=True, slots=True)
class _WatchedFileStamp:
    path: Path
    stamp: tuple[int, int, int, int, int, int, int, int, int]
    sha256: str
    racy: bool


@dataclass(frozen=True, slots=True)
class _ScopedSdkPlanObservation:
    plan: object
    standard_binding_identity: ContentIdentity
    revocations: AuthorizationRevocationSet
    owners: tuple[object, ...]
    root_path: Path
    root_stamp: tuple[int, int, int]
    watched_files: tuple[_WatchedFileStamp, ...]


_SCOPED_SDK_RUNTIME_OBSERVATIONS: ContextVar[
    dict[str, _ScopedSdkPlanObservation] | None
] = ContextVar("scoped_retained_sdk_observations", default=None)


@contextmanager
def scoped_retained_sdk_observations(*, isolated: bool = False) -> Iterator[None]:
    """Share verified SDK runtime plan observations within one bounded operation.

    Live receiver custody, Standard binding/wheel verification, owner custody,
    revocations, and watched project/manifest file stamps are always checked.
    Any external boundary invalidation, mutation, symlink redirection, deletion,
    or revocation forces a fresh ``current_plan()`` call. State is always cleared
    on scope exit and never retained process-globally.
    """

    with scoped_installed_framework_distribution_observations(isolated=isolated):
        if not isolated and _SCOPED_SDK_RUNTIME_OBSERVATIONS.get() is not None:
            yield
            return
        observations: dict[str, _ScopedSdkPlanObservation] = {}
        token = _SCOPED_SDK_RUNTIME_OBSERVATIONS.set(observations)
        try:
            yield
        finally:
            observations.clear()
            _SCOPED_SDK_RUNTIME_OBSERVATIONS.reset(token)


def invalidate_retained_sdk_observations(session_id: str | None = None) -> None:
    """Drop cached plan currentness across an execution or write boundary."""

    scoped = _SCOPED_SDK_RUNTIME_OBSERVATIONS.get()
    if scoped is None:
        return
    if session_id is None:
        scoped.clear()
    else:
        scoped.pop(session_id, None)


def _capture_scoped_sdk_plan_observation(
    runtime: "RetainedProjectSdkRuntime",
    binding_identity: ContentIdentity,
) -> _ScopedSdkPlanObservation | None:
    root = getattr(runtime.project, "root", None)
    manifest_path = getattr(runtime.project, "manifest_path", None)
    manifest = getattr(runtime, "_manifest", None)
    if not isinstance(root, Path) or not isinstance(manifest_path, Path):
        return None
    try:
        root_stat = os.lstat(root)
    except OSError:
        return None
    if not stat.S_ISDIR(root_stat.st_mode):
        return None
    observed_wall_ns = _binding_module._current_time_ns()
    watched: list[_WatchedFileStamp] = []
    try:
        _size, project_digest, project_stat = _read_stable_member_observed(
            manifest_path
        )
    except Exception:
        return None
    watched.append(
        _WatchedFileStamp(
            path=manifest_path,
            stamp=_member_stat_stamp(project_stat),
            sha256=project_digest.removeprefix("sha256:"),
            racy=_is_racy_stat(project_stat, observed_wall_ns),
        )
    )
    if manifest is not None and hasattr(manifest, "members"):
        members = manifest.members
        selected = (
            members
            if len(members) <= _MAX_SCOPED_WATCHED_MEMBERS
            else tuple(
                member for member in members if member.role in _AUTHORITY_MEMBER_ROLES
            )
        )
        for member in selected:
            member_path = root / member.path
            try:
                member_stat = os.lstat(member_path)
            except OSError:
                return None
            if (
                not stat.S_ISREG(member_stat.st_mode)
                or member_stat.st_size != member.size
            ):
                return None
            watched.append(
                _WatchedFileStamp(
                    path=member_path,
                    stamp=_member_stat_stamp(member_stat),
                    sha256=member.sha256,
                    racy=_is_racy_stat(member_stat, observed_wall_ns),
                )
            )
    return _ScopedSdkPlanObservation(
        plan=runtime.plan,
        standard_binding_identity=binding_identity,
        revocations=runtime.revocations,
        owners=runtime.owners,
        root_path=root,
        root_stamp=_parent_stat_stamp(root_stat),
        watched_files=tuple(watched),
    )


def _watched_files_unchanged(
    root_path: Path,
    root_stamp: tuple[int, int, int],
    watched: tuple[_WatchedFileStamp, ...],
) -> bool:
    try:
        root_stat = os.lstat(root_path)
    except OSError:
        return False
    if (
        not stat.S_ISDIR(root_stat.st_mode)
        or _parent_stat_stamp(root_stat) != root_stamp
    ):
        return False
    for item in watched:
        try:
            current_stat = os.lstat(item.path)
        except OSError:
            return False
        if (
            stat.S_ISLNK(current_stat.st_mode)
            or not stat.S_ISREG(current_stat.st_mode)
            or _member_stat_stamp(current_stat) != item.stamp
        ):
            return False
        if item.racy:
            try:
                _size, digest, named_after = _read_stable_member_observed(item.path)
            except Exception:
                return False
            if (
                digest != "sha256:" + item.sha256
                or _member_stat_stamp(named_after) != item.stamp
            ):
                return False
    return True


class RetainedProjectSdkRuntime:
    """A host-owned execution session, never a deserialized admission handle.

    The selected policy pins reproducible recipe and snapshot identities. Every
    invocation acquires fresh real producers and keeps them alive through command
    and receipt checks. The earlier run-bound policy is intentionally unchanged.
    """

    def __init__(
        self,
        project,
        binding,
        manifest,
        plan,
        *,
        component_locks,
        current_plan,
        cache_root,
        store,
        environment,
        receiver_context=None,
    ):
        if project.root.absolute() != Path(project.root).resolve(strict=True):
            raise ValueError("retained.sdk.direct-project-root-required")
        self.project, self.binding, self.plan = project, binding, plan
        self._manifest = manifest
        if receiver_context is not None:
            from .retained_receiver_context import RetainedReceiverContext

            if not isinstance(receiver_context, RetainedReceiverContext):
                raise TypeError("retained.sdk.live-receiver-context-required")
            receiver_context.require_custody_current()
            if receiver_context.retained_plan_identity != plan.identity:
                raise ValueError("retained.sdk.receiver-plan-mismatch")
        self.receiver_context = receiver_context
        self.locks = tuple(component_locks)
        if tuple(lock.identity for lock in self.locks) != plan.component_locks:
            raise ValueError("retained.sdk.exact-lock-owner-closure-required")
        self.current_plan = current_plan
        self.cache_root, self.store = Path(cache_root), store
        self.environment = dict(environment)
        self._metadata_byte_limit = min(
            manifest.limits.max_total_bytes, MAX_DESCRIPTOR_TOTAL_BYTES
        )
        self.policy = read_retained_sdk_policy(
            project.root, manifest, plan.component_locks
        )
        if not isinstance(self.policy, RetainedProjectSdkSelectionPolicy):
            raise ValueError("retained.sdk.public-selection-policy-required")
        self.revocations = AuthorizationRevocationSet()
        self.owners = ()
        self._started = False
        self._grant_sequence = 0
        self._session_id = uuid4().hex
        self.require_current()

    def require_current(self):
        with scoped_installed_framework_distribution_observations():
            if self.receiver_context is not None:
                self.receiver_context.require_custody_current()
            self.binding.require_unchanged()
            binding_identity = canonical_identity(self.binding.trust_binding.to_dict())
            if binding_identity != self.plan.standard_binding_identity:
                raise AuthorizationError("retained.sdk.project-authority-changed")
            scoped = _SCOPED_SDK_RUNTIME_OBSERVATIONS.get()
            session_id = getattr(self, "_session_id", None)
            reused = False
            if scoped is not None and session_id is not None:
                cached = scoped.get(session_id)
                if (
                    cached is not None
                    and cached.plan == self.plan
                    and cached.standard_binding_identity == binding_identity
                    and cached.revocations == self.revocations
                    and cached.owners == self.owners
                    and _watched_files_unchanged(
                        cached.root_path, cached.root_stamp, cached.watched_files
                    )
                ):
                    reused = True
                else:
                    scoped.pop(session_id, None)
            if not reused:
                if self.current_plan() != self.plan:
                    if scoped is not None and session_id is not None:
                        scoped.pop(session_id, None)
                    raise AuthorizationError("retained.sdk.project-authority-changed")
                if (
                    scoped is not None
                    and session_id is not None
                    and len(scoped) < _MAX_SCOPED_SDK_RUNTIME_OBSERVATIONS
                ):
                    captured = _capture_scoped_sdk_plan_observation(
                        self, binding_identity
                    )
                    if captured is not None:
                        scoped[session_id] = captured
            for owner in self.owners:
                owner.require_unchanged()
            if self.receiver_context is not None:
                self.receiver_context.require_custody_current()

    def current_revocations(self):
        self.require_current()
        return self.revocations

    def _snapshots(self):
        return current_retained_sdk_snapshots(self.project, self.locks)

    def acquire(self):
        if self._started:
            raise ValueError("retained.sdk.public-acquisition-single-use")
        self._started = True
        with scoped_retained_sdk_observations():
            self.require_current()
            snapshots = self._snapshots()
            recipes = {
                (snapshot.authority.lock.identity, selection.identity)
                for snapshot in snapshots
                for node in snapshot.authority.lock.nodes
                if node.revision.repository_sources
                for selection in select_native_sdk_recipes(
                    snapshot, node.revision.identity
                )
            }
            if recipes != {
                (binding.component_lock_identity, binding.selection_identity)
                for binding in self.policy.bindings
            }:
                raise ValueError("retained.sdk.complete-selected-recipes-required")
            owners = []
            for snapshot in snapshots:
                policy_inputs = {
                    "policy": "standard-retained-native-sdk-build@1",
                    "standard_policy": self.binding.policy.identity.uri,
                    "retained_plan": self.plan.identity.uri,
                }
                policy_options = {}
                deadline = None
                if self.receiver_context is not None:
                    self.receiver_context.require_custody_current()
                    deadline = self.receiver_context.deadline.expires_at
                    policy_inputs.update(
                        policy="standard-retained-native-sdk-build@2",
                        action_request=self.receiver_context.request.identity.uri,
                        action_deadline=self.receiver_context.deadline.identity.uri,
                        maximum_authorization_lifetime_seconds=10800,
                    )
                    policy_options["maximum_authorization_lifetime"] = timedelta(
                        hours=3
                    )
                acquire = NativeSdkProjectAcquisition(
                    cache_root=self.cache_root
                    / snapshot.authority.lock.identity.digest,
                    source_intelligence_policy=self.project.definition.source_intelligence,
                    security_policy=SecurityPolicy(
                        canonical_identity(policy_inputs).uri, **policy_options
                    ),
                    revocations=self.current_revocations,
                    environment=self.environment,
                    actor="standard-retained-project",
                    reason="Build the exact reviewed original-project SDK dependencies",
                    host_build_acknowledged=True,
                    store=self.store,
                    authorization_deadline=deadline,
                )
                owner = acquire(snapshot)
                invalidate_retained_sdk_observations(self._session_id)
                if owner is None:
                    owner = NativeSdkConsumerInputs(snapshot=snapshot, services=())
                owner.require_unchanged()
                owners.append(owner)
            self.owners = tuple(owners)
            self.require_current()
            # Match snapshots before constructing any retained command workspace.
            actual = {
                (
                    lock.identity,
                    value.build.selection.identity,
                    value.build.product.snapshot.identity,
                )
                for lock, owner in zip(self.locks, self.owners, strict=True)
                for value in owner.for_scope(lock.root_revision)
            }
            expected = {
                (b.component_lock_identity, b.selection_identity, b.snapshot_identity)
                for b in self.policy.bindings
            }
            if actual != expected:
                raise ValueError(
                    "retained.sdk.complete-selected-snapshot-closure-required"
                )
            return self.owners

    def authorize(self, request, runtime_identity):
        self.require_current()
        if request.requested_privileges != (
            "execute-native-sdk",
        ) or request.effective_revision_digest not in {
            node.revision.identity.uri for lock in self.locks for node in lock.nodes
        }:
            raise AuthorizationError("retained.sdk.command-outside-reviewed-authority")
        self._grant_sequence += 1
        now = datetime.now(UTC)
        expires_at = now + timedelta(minutes=5)
        if self.receiver_context is not None:
            self.receiver_context.require_custody_current()
            expires_at = min(
                now + timedelta(hours=3), self.receiver_context.deadline.expires_at
            )
        return BuildAuthorization(
            authorization_id=f"retained-sdk:{self._session_id}:{self._grant_sequence}",
            classification_digest=runtime_identity.uri,
            request_digest=canonical_identity(request.to_dict()).uri,
            effective_revision_digest=request.effective_revision_digest,
            actor="standard-retained-project",
            reason="Execute the reviewed retained command with current live SDK owners",
            profile=SecurityProfile.CONSTRAINED,
            privileges=request.requested_privileges,
            issued_at=now,
            expires_at=expires_at,
        )

    def record(self, document):
        self.require_current()
        return ContentIdentity.parse_uri(self.store.put_manifest(document).identity)

    @staticmethod
    def _metadata_records(factory, count):
        """Consume only the exact finite sequence, closing an abandoned factory."""
        iterator = iter(factory())
        sentinel = object()
        try:
            for _ in range(count):
                document = next(iterator, sentinel)
                if document is sentinel:
                    raise ValueError("retained.sdk.metadata-count-differs")
                yield document
            if next(iterator, sentinel) is not sentinel:
                raise ValueError("retained.sdk.metadata-count-differs")
        finally:
            close = getattr(iterator, "close", None)
            if close is not None:
                close()

    def record_many(self, factory, *, count):
        """Retain one bounded synchronous batch; partial blobs grant no admission."""
        if (
            not callable(factory)
            or type(count) is not int
            or not 1 <= count <= (4 + 4 * len(self.policy.bindings))
        ):
            raise ValueError("retained.sdk.bounded-metadata-factory-required")
        frozen = []
        size = 0
        with closing(self._metadata_records(factory, count)) as documents:
            for document in documents:
                content = canonical_json_bytes(document)
                size += len(content)
                if size > self._metadata_byte_limit:
                    frozen = None
                    del content, document
                    break
                frozen.append(content)
        if frozen is None:
            logging.getLogger(__name__).warning(
                "retained.sdk.metadata-batch-budget-exceeded: "
                "using original per-record currentness checks"
            )
            # The abandoned generator and frozen bytes are gone before restarting.
            # No batch writes have occurred; preserve the existing supported path.
            return tuple(
                self.record(document)
                for document in self._metadata_records(factory, count)
            )
        del document
        self.require_current()
        identities = []
        for content in frozen:
            if self.receiver_context is not None:
                self.receiver_context.require_custody_current()
            reference = self.store.put_bytes(
                content, media_type="application/vnd.literate-ai.manifest+json"
            )
            identity = ContentIdentity.parse_uri(reference.identity)
            if identity.digest != hashlib.sha256(
                content
            ).hexdigest() or reference.size != len(content):
                raise ValueError("retained.sdk.metadata-retention-differs")
            identities.append(identity)
        invalidate_retained_sdk_observations(getattr(self, "_session_id", None))
        self.require_current()
        return tuple(identities)
