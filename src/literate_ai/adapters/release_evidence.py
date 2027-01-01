"""Fresh release receipt authentication from independently pinned policy inputs."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from literate_ai.application.current_evidence import verify_current_evidence
from literate_ai.application.evidence_resolution import ConfiguredEvidenceResolver
from literate_ai.contracts import ContentIdentity
from literate_ai.contracts.paths import canonical_relative_posix_path
from literate_ai.projects import PROJECT_FILENAME, PinnedInputClosure, discover_project
from literate_ai.security.evidence.graph import EvidenceVerificationState
from literate_ai.security.evidence.plan import EvidenceVerificationPlan
from literate_ai.security.evidence.records import _name
from literate_ai.security.evidence.trust import EvidenceRevocations, EvidenceTrustPolicy
from literate_ai.test_receipts import _parse_current_map, _read_bounded, _target

from .evidence_storage import (
    FileSystemEvidenceStore,
    HttpsEvidenceStore,
    MonorepoEvidenceStore,
)
from .project_validation import validated_project_authority_identity

TAG_EVIDENCE = "tag-evidence"
TAG_EVIDENCE_FIELDS = frozenset(
    {
        "mode",
        "repository",
        "tag_prefix",
        "release_prefix",
        "policy_path",
        "policy_identity",
        "revocations_release",
    }
)


def _validate_tag_evidence(value):
    """The acyclic binding: stable reviewed fields only, nothing per release.

    The plan and current map are not pinned in tracked configuration; they are
    read from the ``<release_prefix><tag>`` evidence release of the exact tag at
    HEAD and must name that exact head revision and the project's validated
    authority (see :func:`_verify_tag_evidence`).
    """

    import re

    if not TAG_EVIDENCE_FIELDS <= set(value) <= (TAG_EVIDENCE_FIELDS | {"conformance"}):
        raise ValueError("release evidence policy fields invalid")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", str(value["repository"])):
        raise ValueError("release evidence repository invalid")
    for key in ("tag_prefix", "release_prefix", "revocations_release"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", str(value[key])):
            raise ValueError(f"release evidence {key} invalid")
    canonical_relative_posix_path(value["policy_path"], label="policy_path")
    ContentIdentity.parse_uri(value["policy_identity"])
    if "conformance" in value:
        from .release_conformance import validate_conformance_owners

        validate_conformance_owners(
            value["conformance"],
            receipt_validator=validate_release_evidence_policy,
        )
    return json.loads(json.dumps(value))


def validate_release_evidence_policy(value):
    if isinstance(value, dict) and value.get("mode") == TAG_EVIDENCE:
        return _validate_tag_evidence(value)
    required = {
        "plan_path",
        "plan_identity",
        "policy_path",
        "policy_identity",
        "revocations_path",
        "bundle_store",
        "stores",
    }
    if not isinstance(value, dict) or not required <= set(value) <= (
        required | {"conformance"}
    ):
        raise ValueError("release evidence policy fields invalid")
    if "conformance" in value:
        from .release_conformance import validate_conformance_owners

        validate_conformance_owners(
            value["conformance"],
            receipt_validator=validate_release_evidence_policy,
        )
    for key in ("plan_path", "policy_path", "revocations_path", "bundle_store"):
        canonical_relative_posix_path(value[key], label=key)
    for key in ("plan_identity", "policy_identity"):
        ContentIdentity.parse_uri(value[key])
    stores = value["stores"]
    if not isinstance(stores, list) or not 1 <= len(stores) <= 1024:
        raise ValueError("release evidence stores invalid")
    names = set()
    for store in stores:
        if not isinstance(store, dict) or set(store) != {"id", "kind", "location"}:
            raise ValueError("release evidence store fields invalid")
        _name(store["id"])
        if store["id"] in names:
            raise ValueError("release evidence duplicate store")
        names.add(store["id"])
        if store["kind"] == "https":
            HttpsEvidenceStore(store["location"])
        elif store["kind"] in {"filesystem", "monorepo"}:
            canonical_relative_posix_path(store["location"], label="store location")
        else:
            raise ValueError("release evidence store kind invalid")
    return json.loads(json.dumps(value))


def _path(root, relative):
    parts = canonical_relative_posix_path(relative, label="release evidence path").parts
    path = root
    for part in parts:
        path /= part
        if path.is_symlink() or (
            path.exists() and getattr(path.lstat(), "st_file_attributes", 0) & 0x400
        ):
            raise ValueError("release evidence path traverses a symbolic link")
    return path


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate release evidence input field")
        result[key] = value
    return result


def _document(path):
    content = _read_bounded(
        path,
        code="release.evidence_input_invalid",
        label="release evidence input",
        maximum_bytes=4 * 1024 * 1024,
    )
    return json.loads(content, object_pairs_hook=_pairs)


def verify_release_current_evidence(root: Path, binding):
    """Reauthenticate the configured map; no stored success flag is consumed."""

    project, checked = _verify_release_current(root, binding)
    # A receipt whose binding names a correspondence with its own consumer is
    # admitted here, from this same verification, against owner-derived
    # expectations, or the gate refuses.
    from .release_conformance import require_release_correspondence

    require_release_correspondence(
        root,
        binding,
        project,
        checked,
        receipt_validator=validate_release_evidence_policy,
        verify_current=_verify_release_current,
    )
    return checked.current.identity.uri


def _git(root: Path, *arguments: str) -> str:
    import subprocess

    completed = subprocess.run(
        ["git", "-C", str(root), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise ValueError("release evidence revision is unavailable")
    return completed.stdout.strip()


def exact_clean_head(root: Path) -> str:
    """The checkout's exact HEAD commit, refusing any uncommitted authored source.

    Tracked changes and untracked files both refuse; only files the repository
    ignores (build outputs) may be present.
    """

    head = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    if _git(root, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("release evidence requires a clean exact-head checkout")
    return head


def evidence_release(root: Path, binding) -> str:
    """The evidence prerelease for the reviewed current version.

    It exists before the release tag, which only the unchanged release owner
    creates after authentication and every gate.
    """

    from literate_ai.release_policy import (
        current_release_version,
        load_release_policy,
    )

    _, policy = load_release_policy(
        root, evidence_validator=validate_release_evidence_policy
    )
    version = current_release_version(root, policy)
    return f"{binding['release_prefix']}{binding['tag_prefix']}{version}"


class live_revocation_state:  # noqa: N801 - used as the state callback
    """The current revocations, re-read from a fresh reader on every recheck.

    Every version observed in this operation is held by the digest of its exact
    bytes. A later read must keep each observed version byte-identical (no
    same-version replacement, no changed prefix, no dropped version) and may only
    append; :meth:`require_unchanged` refuses if anything at all changed between
    the first read and the final accept.
    """

    def __init__(self, reader, clock) -> None:
        self._reader = reader
        self._clock = clock
        self._first: dict[int, str] | None = None
        self._observed: dict[int, str] = {}

    def _current(self):
        from .github_release_evidence_store import current_revocations

        revocations, _, chain = current_revocations(self._reader())
        for version, digest in self._observed.items():
            if chain.get(version) != digest:
                raise ValueError("revocation history changed during verification")
        self._observed = dict(chain)
        if self._first is None:
            self._first = dict(chain)
        return revocations, chain

    def __call__(self) -> EvidenceVerificationState:
        revocations, _ = self._current()
        return EvidenceVerificationState(int(self._clock()), revocations)

    def require_unchanged(self) -> None:
        _, chain = self._current()
        if chain != self._first:
            raise ValueError("revocations changed during verification")

    def observed(self) -> dict[int, str]:
        """Every version observed so far, by the digest of its exact bytes."""

        if self._first is None:
            self._current()
        return dict(self._observed)


def _evidence_store(repository: str, release: str):
    from .github_release_evidence_store import GitHubReleaseEvidenceStore

    return GitHubReleaseEvidenceStore(repository, release)


def _verify_tag_evidence(root: Path, binding):
    """Authenticate the exact head's evidence from its separate evidence release.

    Nothing per release is tracked: the plan and current map for this exact clean
    HEAD come from the evidence prerelease of the reviewed current version, and
    they must name this HEAD revision, this repository and the project's validated
    authority. Revocations come fresh from the reviewed revocations release. The
    release tag is not consulted: only the release owner creates it, afterwards.
    """

    from literate_ai.security.evidence.current import CurrentEvidenceMap

    project = discover_project(root)
    if project is None:
        raise ValueError("release evidence project missing")
    head = exact_clean_head(project.root)
    release = evidence_release(root, binding)
    repository = binding["repository"]
    store = _evidence_store(repository, release)
    plan = EvidenceVerificationPlan.from_dict(
        json.loads(store.get_named(f"plan-{head}.json"))
    )
    current = CurrentEvidenceMap.from_dict(
        json.loads(store.get_named(f"current-{head}.json"))
    )
    policy = EvidenceTrustPolicy.from_dict(
        _document(_path(root, binding["policy_path"]))
    )
    if policy.identity.uri != binding["policy_identity"]:
        raise ValueError("release evidence pinned input changed")
    expected_repository = f"https://github.com/{repository}"
    for requirement in plan.requirements:
        if (
            requirement.expectation.revision != head
            or requirement.expectation.repository != expected_repository
        ):
            raise ValueError("release evidence names another revision or repository")

    def authority():
        if (
            EvidenceTrustPolicy.from_dict(
                _document(_path(root, binding["policy_path"]))
            )
            != policy
        ):
            raise ValueError("release evidence pinned input changed")
        return validated_project_authority_identity(
            root, synchronize_source_intelligence=False
        )

    if plan.project_authority != authority():
        raise ValueError("release evidence names another project authority")
    state = live_revocation_state(
        lambda: _evidence_store(repository, binding["revocations_release"]),
        time.time,
    )

    store_ids = {store_id for rule in policy.signers for store_id in rule.store_ids}
    checked = verify_current_evidence(
        project,
        current,
        plan=plan,
        policy=policy,
        resolver=ConfiguredEvidenceResolver({item: store for item in store_ids}),
        bundle_store=store,
        current_state=state,
        project_authority=authority,
    )
    if (
        exact_clean_head(project.root) != head
        or evidence_release(root, binding) != release
    ):
        raise ValueError("release evidence head changed during verification")
    # D53: the signed and the local revocation floors, for a floor policy only.
    from .revocation_floor import enforce_revocation_floor, revocation_store_key

    advance = enforce_revocation_floor(
        policy,
        checked,
        state.observed(),
        store_key=revocation_store_key(repository, binding["revocations_release"]),
    )
    state.require_unchanged()
    if advance is not None:
        advance.commit(state.observed())
    return project, checked


def _verify_release_current(root: Path, binding):
    binding = validate_release_evidence_policy(binding)
    if binding.get("mode") == TAG_EVIDENCE:
        return _verify_tag_evidence(root, binding)
    project = discover_project(root)
    if project is None:
        raise ValueError("release evidence project missing")
    target = _target(project, create_parent=False)
    if target is None:
        raise ValueError("release evidence receipt unconfigured")
    current = _parse_current_map(
        _read_bounded(
            target,
            code="release.evidence_current_invalid",
            label="current release receipt",
        )
    )
    if current is None:
        raise ValueError("release evidence receipt is unauthenticated")

    def inputs():
        plan = EvidenceVerificationPlan.from_dict(
            _document(_path(root, binding["plan_path"]))
        )
        policy = EvidenceTrustPolicy.from_dict(
            _document(_path(root, binding["policy_path"]))
        )
        if (
            plan.identity.uri != binding["plan_identity"]
            or policy.identity.uri != binding["policy_identity"]
        ):
            raise ValueError("release evidence pinned input changed")
        return plan, policy

    plan, policy = inputs()

    def authority():
        inputs()
        return validated_project_authority_identity(
            root, synchronize_source_intelligence=False
        )

    def state():
        return EvidenceVerificationState(
            int(time.time()),
            EvidenceRevocations.from_dict(
                _document(_path(root, binding["revocations_path"]))
            ),
        )

    stores = {}
    for store in binding["stores"]:
        kind, location = store["kind"], store["location"]
        stores[store["id"]] = (
            HttpsEvidenceStore(location)
            if kind == "https"
            else (
                FileSystemEvidenceStore
                if kind == "filesystem"
                else MonorepoEvidenceStore
            )(_path(root, location))
        )
    checked = verify_current_evidence(
        project,
        current,
        plan=plan,
        policy=policy,
        resolver=ConfiguredEvidenceResolver(stores),
        bundle_store=FileSystemEvidenceStore(_path(root, binding["bundle_store"])),
        current_state=state,
        project_authority=authority,
    )
    fresh = discover_project(root)
    if (
        fresh is None
        or _target(fresh, create_parent=False) != target
        or authority() != plan.project_authority
    ):
        raise ValueError("release evidence project changed")
    if (
        _parse_current_map(
            _read_bounded(
                target,
                code="release.evidence_current_invalid",
                label="current release receipt",
            )
        )
        != current
    ):
        raise ValueError("release evidence current map changed")
    return project, checked


class ReleaseSignerIsolation:
    """Release receipt signer keys captured from held, exact release inputs.

    The closure holds the bytes or proven absence of both project manifest
    placements, both release policy placements, the selected policy and, when an
    authenticated receipt is configured, its pinned trust policy. Every path
    component must be a direct, unlinked directory or file. ``require_unchanged``
    re-observes only those captured inputs; it never reloads or reselects a policy.
    """

    __slots__ = ("public_keys", "_closure")

    def __init__(self, public_keys: frozenset[bytes], closure: PinnedInputClosure):
        self.public_keys = public_keys
        self._closure = closure

    @property
    def closure(self) -> PinnedInputClosure:
        return self._closure

    def require_unchanged(self) -> None:
        self._closure.require_unchanged()


_DELEGATION_KEY = object()
# id -> (the ORIGINAL issued delegation, its facts snapshotted at capture). An
# entry is removed when the issuing operation closes the delegation.
_DELEGATIONS: dict[int, tuple[object, tuple]] = {}


def _delegation_facts(delegation) -> tuple:
    """EVERY admission fact, snapshotted at issue and compared at each use."""

    isolation = delegation._isolation
    return (
        type(isolation) is ReleaseSignerIsolation,
        frozenset(isolation.public_keys),
        id(isolation),
        id(isolation._closure),
        str(delegation._root),
        id(delegation._scope),
        delegation._pid,
        delegation._thread,
    )


def _operation_scope_type():
    from .documentation_composition import OperationResourceScope

    return OperationResourceScope


def _require_genuine_live_scope(scope) -> None:
    """The scope must be a genuine composed-operation scope and the LIVE one
    of this execution context, checked through its class's own method (never
    a stored or caller-supplied callable)."""

    from .documentation_composition import _ACTIVE_SCOPE

    kind = _operation_scope_type()
    if type(scope) is not kind or _ACTIVE_SCOPE.get() is not scope:
        raise ValueError("release isolation delegation outside its operation")
    kind._require_live(scope)


class DelegatedReleaseSignerIsolation:
    """ONE operation's release-signer isolation, delegated to its other loads.

    ADR 0081 (composed operation only). Issued ONLY by
    :func:`delegate_release_signer_isolation`, which captures a fresh
    :class:`ReleaseSignerIsolation` for exactly one project root. Admission
    follows the original-owner pattern: the EXACT issued object, its key, root
    and closure facts snapshotted at capture, the process and thread that
    captured it, and the issuing operation's GENUINE live scope (checked
    through the scope class's own method, never a stored callable). Copies,
    serialization, attribute changes, caller-constructed or closed delegations
    are refused. Standalone
    configuration loads never use this; they capture their own isolation.
    """

    __slots__ = ("_isolation", "_root", "_scope", "_pid", "_thread")

    def __init__(self, key, isolation, root: Path, scope) -> None:
        if key is not _DELEGATION_KEY:
            raise TypeError("a delegated release isolation is issued by its owner")
        if type(isolation) is not ReleaseSignerIsolation:
            raise TypeError("a delegated release isolation needs its capture")
        object.__setattr__(self, "_isolation", isolation)
        object.__setattr__(self, "_root", Path(os.path.abspath(root)))
        object.__setattr__(self, "_scope", scope)
        object.__setattr__(self, "_pid", os.getpid())
        object.__setattr__(self, "_thread", threading.get_ident())
        _DELEGATIONS[id(self)] = (self, _delegation_facts(self))

    def __setattr__(self, _name, _value):
        raise TypeError("a delegated release isolation is immutable")

    def __delattr__(self, _name):
        raise TypeError("a delegated release isolation is immutable")

    def __copy__(self):
        raise TypeError("a delegated release isolation cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("a delegated release isolation cannot be copied")

    def __reduce__(self):
        raise TypeError("a delegated release isolation cannot be serialized")

    def admit(self, root: Path) -> frozenset[bytes]:
        """The SNAPSHOTTED release signer keys, only for the live original.

        Pure in-memory checks: no file is opened. Raises ``ValueError``.
        """

        entry = _DELEGATIONS.get(id(self))
        if entry is None or entry[0] is not self:
            raise ValueError("release isolation delegation not issued or closed")
        if _delegation_facts(self) != entry[1]:
            raise ValueError("release isolation delegation altered")
        if entry[1][6] != os.getpid() or entry[1][7] != threading.get_ident():
            raise ValueError("release isolation delegation used elsewhere")
        try:
            _require_genuine_live_scope(self._scope)
        except Exception as exc:  # noqa: BLE001 - any refusal is not live
            raise ValueError("release isolation delegation not live") from exc
        if self._root != Path(os.path.abspath(root)):
            raise ValueError("release isolation delegation for another project")
        return entry[1][1]

    def readmit(self) -> frozenset[bytes]:
        """Re-admit for the root it was issued for (in memory; no file)."""

        return self.admit(self._root)

    def require_unchanged(self) -> None:
        """Admit, re-observe the captured release inputs, admit again."""

        self.admit(self._root)
        self._isolation.require_unchanged()
        self.admit(self._root)

    def close(self) -> None:
        """Retire the delegation; every later admission refuses."""

        entry = _DELEGATIONS.get(id(self))
        if entry is not None and entry[0] is self:
            del _DELEGATIONS[id(self)]


def delegate_release_signer_isolation(
    root: Path, *, scope
) -> DelegatedReleaseSignerIsolation:
    """Capture the isolation ONCE and issue it to the LIVE composed operation
    whose genuine ``OperationResourceScope`` is ``scope``."""

    try:
        _require_genuine_live_scope(scope)
    except Exception as exc:  # noqa: BLE001 - only a live genuine scope
        raise ValueError("release isolation delegation outside its operation") from exc
    root = Path(os.path.abspath(root))
    return DelegatedReleaseSignerIsolation(
        _DELEGATION_KEY, capture_release_signer_isolation(root), root, scope
    )


def capture_release_signer_isolation(root: Path) -> ReleaseSignerIsolation:
    """Capture the project's release receipt signer keys and the inputs behind them.

    A project without a release policy, or whose policy names no authenticated
    receipt, trusts no release key; that absence is held too. Placement is
    selected by the release-policy owner and must be one of the held candidates.
    Any unreadable, linked, ambiguous or changed input raises so a caller refusing
    key reuse fails closed.
    """

    from literate_ai.release_policy import (
        RELEASE_POLICY_FILE,
        ReleasePolicy,
        _release_policy_path,
    )

    root = Path(os.path.abspath(root))
    closure = PinnedInputClosure(
        maximum_files=8,
        maximum_file_bytes=4 * 1024 * 1024,
        maximum_total_bytes=16 * 1024 * 1024,
    )
    candidates = {
        root / PROJECT_FILENAME: "project-manifest",
        root / "litai" / PROJECT_FILENAME: "contained-project-manifest",
        root / RELEASE_POLICY_FILE: "release-policy",
        root / "litai" / RELEASE_POLICY_FILE: "contained-release-policy",
    }
    selected = Path(os.path.abspath(_release_policy_path(root)))
    candidates.setdefault(selected, "selected-release-policy")
    contents = {}
    for path, label in candidates.items():
        if os.path.lexists(path):
            contents[path] = closure.pin(path, boundary=root, label=label)
        else:
            closure.pin_absent(path, boundary=root, label=label)
    keys = frozenset()
    raw = contents.get(selected)
    if raw is not None:
        policy = ReleasePolicy.from_dict(
            json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs),
            evidence_validator=validate_release_evidence_policy,
        )
        binding = policy.authenticated_receipt
        if binding is not None:
            binding = validate_release_evidence_policy(binding)
            trust_path = _path(root, binding["policy_path"])
            trust = EvidenceTrustPolicy.from_dict(
                json.loads(
                    closure.pin(
                        trust_path, boundary=root, label="release-trust-policy"
                    ).decode("utf-8"),
                    object_pairs_hook=_pairs,
                )
            )
            if trust.identity.uri != binding["policy_identity"]:
                raise ValueError("release evidence pinned input changed")
            keys = frozenset(rule.public_key for rule in trust.signers)
    closure.require_unchanged()
    if Path(os.path.abspath(_release_policy_path(root))) != selected:
        raise ValueError("release evidence policy placement changed")
    return ReleaseSignerIsolation(keys, closure)


_AUTHORITY_TOKEN = object()


class ReleaseSignedReceiptAuthority:
    """The configured release policy's signed receipt, authenticated on every use.

    It is obtained only from the release policy (``from_release_policy``); there is
    no public constructor taking a caller-supplied binding. ``require_current``
    re-reads the release policy, requires the same policy identity selected at
    construction, and runs the full original verification each time, so a policy,
    revocation, expiry or authority change between two uses refuses the later one.
    """

    __slots__ = ("_policy_identity", "_root")

    def __init_subclass__(cls, **kwargs):
        raise TypeError("ReleaseSignedReceiptAuthority cannot be subclassed")

    def __init__(self, root: Path, policy_identity: str, *, _token=None) -> None:
        if _token is not _AUTHORITY_TOKEN:
            raise TypeError(
                "ReleaseSignedReceiptAuthority comes only from the release policy"
            )
        self._root = root
        self._policy_identity = policy_identity

    @staticmethod
    def _configured(root: Path):
        from literate_ai.release_policy import load_release_policy

        _, policy = load_release_policy(
            root, evidence_validator=validate_release_evidence_policy
        )
        if policy.authenticated_receipt is None:
            raise ValueError("release evidence receipt policy is not configured")
        return policy

    @classmethod
    def from_release_policy(cls, root: Path) -> ReleaseSignedReceiptAuthority:
        """Select the release policy's reviewed binding; unconfigured refuses."""

        if not isinstance(root, Path):
            raise TypeError("root must be a Path")
        policy = cls._configured(root)
        return cls(root, policy.identity, _token=_AUTHORITY_TOKEN)

    @property
    def policy_identity(self) -> str:
        return self._policy_identity

    def require_current(self):
        """Return ``(LoadedProject, PreparedCurrentEvidence)`` freshly verified now."""

        policy = self._configured(self._root)
        if policy.identity != self._policy_identity:
            raise ValueError("release policy changed since the authority was selected")
        project, checked = _verify_release_current(
            self._root, policy.authenticated_receipt
        )
        if self._configured(self._root).identity != self._policy_identity:
            raise ValueError("release policy changed during evidence verification")
        return project, checked

    def require_sample_conformance(
        self,
        *,
        plan_identity,
        samples,
        standard_variants,
        plan_root,
        issued_roots,
        root_configuration,
    ):
        """Admit the release receipt's sample-conformance binding, freshly.

        The receipt is re-authenticated now; the expectation is derived from the
        project's own configuration and the supplied owners (driver plan, sample
        catalogue, Standard planner, issued root receipts), never from the report.
        """

        from .release_conformance import admit_sample_conformance

        project, prepared = self.require_current()
        return admit_sample_conformance(
            project,
            prepared,
            plan_identity=plan_identity,
            samples=samples,
            standard_variants=standard_variants,
            plan_root=plan_root,
            issued_roots=issued_roots,
            root_configuration=root_configuration,
        )
