"""Derive each Standard root's expectation from its owners, never from the report.

The conformance consumer compares every Standard root in a conformance report with
a :class:`StandardRootExpectation`. This module is the pipeline that builds those
expectations:

* the **plan** comes from the Standard planner run at the verifier's head over the
  root's own locked authority snapshot;
* the **revision** is rebuilt from the root project's validated authority and the
  root's single lock;
* the **runner and policies** come from the root project's configured owners;
* the **authenticated root receipt** is selected from the receipts the current-evidence
  owner issued: exactly one issued receipt whose finalized candidate names this lock
  and whose own tested-pin binding names the planned plan. The **request and command**
  are that finalized candidate's own, i.e. what the finalization owner signed.

Nothing here reads the conformance report, so a report cannot choose its own roots,
plans or requests.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.rebuild_cache import rebuild_project_authority_identity

from .sample_conformance_binding import (
    SampleLockAuthority,
    StandardRootExpectation,
    _authenticated_root,
)
from .standard_tested_pin_binding import StandardTestedPinBindingError

RootKey = tuple[str, str, str]


def _error(code: str, message: str) -> None:
    raise StandardTestedPinBindingError(code, message)


@dataclass(frozen=True, slots=True)
class StandardRootConfiguration:
    """The root project's configured owners, read from its own configuration.

    ``project_authority_identity`` is the root project's validated authority (the
    input of :func:`rebuild_project_authority_identity`); the runner is the
    configured Standard driver; the policies are the configured lifecycle and test
    receipt policies.
    """

    project_authority_identity: ContentIdentity
    runner_identity: ContentIdentity
    lifecycle_policy_identity: ContentIdentity
    receipt_policy_identity: ContentIdentity


def planned_root_plan(planner, snapshot, lock: ContentIdentity) -> ContentIdentity:
    """The Standard planner's execution plan for one root's locked snapshot."""

    if snapshot.authority.lock.identity != lock:
        _error("conformance.plan_mismatch", "snapshot is another root's lock")
    planned = planner.plan(snapshot)
    snapshot.require_unchanged()
    plan = planned.execution_plan.identity
    if not isinstance(plan, ContentIdentity):
        _error("conformance.plan_mismatch", "planner produced no plan identity")
    return plan


def select_authenticated_root(
    issued: Iterable[object], *, lock: ContentIdentity, plan_identity: ContentIdentity
) -> object:
    """Exactly one issued root receipt for this lock and planned plan."""

    from .current_evidence import is_issued_current_evidence

    matches = []
    for prepared in issued:
        if not is_issued_current_evidence(prepared):
            _error(
                "conformance.root_unauthenticated",
                "a root receipt was not issued by the current-evidence owner",
            )
        candidate, binding = _authenticated_root(prepared)
        if (
            candidate.component_lock_identities == (lock,)
            and binding.plan_identity == plan_identity
        ):
            matches.append(prepared)
    if not matches:
        _error(
            "conformance.root_unauthenticated",
            "no issued root receipt for this lock and planned plan",
        )
    if len(matches) != 1:
        _error(
            "conformance.root_ambiguous",
            "several issued root receipts claim this lock and plan",
        )
    return matches[0]


def derived_root_expectations(
    samples: Iterable[SampleLockAuthority],
    *,
    plan_root: Callable[[str, str, ContentIdentity], ContentIdentity],
    issued: Iterable[object],
    configuration: StandardRootConfiguration,
) -> dict[RootKey, StandardRootExpectation]:
    """Every configured (sample, variant, lock) root's expectation.

    ``plan_root`` runs the Standard planner for one root (see
    :func:`planned_root_plan`); ``issued`` are the issued current-evidence objects
    for the root receipts. Each issued receipt backs exactly one root.
    """

    issued = tuple(issued)
    expectations: dict[RootKey, StandardRootExpectation] = {}
    used: set[int] = set()
    for authority in samples:
        if not isinstance(authority, SampleLockAuthority):
            raise TypeError("samples must be SampleLockAuthority values")
        for variant in authority.variants:
            for lock, _ in authority.locks:
                key = (authority.sample_id, variant, lock.uri)
                if key in expectations:
                    _error("conformance.not_member", "a configured root repeats")
                plan = plan_root(authority.sample_id, variant, lock)
                prepared = select_authenticated_root(
                    issued, lock=lock, plan_identity=plan
                )
                if id(prepared) in used:
                    _error(
                        "conformance.root_ambiguous",
                        "one issued root receipt cannot back two roots",
                    )
                used.add(id(prepared))
                candidate, binding = _authenticated_root(prepared)
                expectations[key] = StandardRootExpectation(
                    plan_identity=plan,
                    project_revision_identity=rebuild_project_authority_identity(
                        configuration.project_authority_identity, (lock,)
                    ),
                    lifecycle_request_identity=candidate.lifecycle_request_identity,
                    lifecycle_command_identity=candidate.lifecycle_command_identity,
                    runner_identity=configuration.runner_identity,
                    lifecycle_policy_identity=configuration.lifecycle_policy_identity,
                    receipt_policy_identity=configuration.receipt_policy_identity,
                    authenticated=prepared,
                )
    return expectations


def conformance_expectation_from_owners(
    prepared,
    *,
    project_id: str,
    project_authority_identity: ContentIdentity,
    plan_identity: ContentIdentity,
    receipt_policy,
    lifecycle_policy_identity: ContentIdentity | None,
    samples: Iterable[SampleLockAuthority],
    standard_variants: Mapping[str, tuple[str, ...]],
    plan_root: Callable[[str, str, ContentIdentity], ContentIdentity],
    issued_roots: Iterable[object],
    root_configuration: StandardRootConfiguration,
):
    """The full conformance expectation, every field from its own owner.

    ``standard_variants`` names, per sample, the configured variants that run the
    Standard lifecycle (each needs its own issued root receipt); other variants
    and samples have no Standard root.

    The outer plan is the driver contract's derivation plan; the revision is
    rebuilt from the project's validated authority and every sample lock; the
    request and command are the issued conformance receipt's finalized candidate's
    (what its finalization owner signed); roots come from
    :func:`derived_root_expectations`. Nothing is read from the report.
    """

    from literate_ai.contracts.testing import ProjectTestReceiptFinalizedCandidate

    from .current_evidence import is_issued_current_evidence
    from .sample_conformance_binding import ConformanceExpectation
    from .standard_tested_pin_admission import _objects

    if not is_issued_current_evidence(prepared):
        _error(
            "conformance.unverified",
            "the conformance receipt was not issued by the current-evidence owner",
        )
    import json

    content = _objects(prepared).get(prepared.current.receipt.identity)
    if content is None:
        _error("conformance.unverified", "signed receipt bytes are absent")
    candidate = ProjectTestReceiptFinalizedCandidate.from_dict(json.loads(content))
    samples = tuple(samples)
    locks = tuple(
        sorted(
            {lock for authority in samples for lock, _ in authority.locks},
            key=lambda item: item.uri,
        )
    )
    return ConformanceExpectation(
        project_id=project_id,
        project_revision_identity=rebuild_project_authority_identity(
            project_authority_identity, locks
        ),
        plan_identity=plan_identity,
        lifecycle_request_identity=candidate.lifecycle_request_identity,
        lifecycle_command_identity=candidate.lifecycle_command_identity,
        receipt_policy=receipt_policy,
        lifecycle_policy_identity=lifecycle_policy_identity,
        samples={authority.sample_id: authority for authority in samples},
        roots=derived_root_expectations(
            (
                SampleLockAuthority(
                    authority.sample_id,
                    tuple(standard_variants[authority.sample_id]),
                    authority.locks,
                )
                for authority in samples
                if standard_variants.get(authority.sample_id)
            ),
            plan_root=plan_root,
            issued=issued_roots,
            configuration=root_configuration,
        ),
    )


def require_sample_conformance_from_owners(prepared, **owners):
    """Admit the issued conformance receipt against owner-derived expectations."""

    from .sample_conformance_binding import require_signed_sample_conformance

    return require_signed_sample_conformance(
        prepared, conformance_expectation_from_owners(prepared, **owners)
    )


__all__ = [
    "RootKey",
    "conformance_expectation_from_owners",
    "require_sample_conformance_from_owners",
    "StandardRootConfiguration",
    "derived_root_expectations",
    "planned_root_plan",
    "select_authenticated_root",
]
