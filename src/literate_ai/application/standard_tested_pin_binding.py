"""Typed tested-pin bindings that Standard receipt producers emit before signing.

A binding is computed from the accepted lifecycle, its exact Component lock and the
receipt's own identities, then named by the receipt as ``tested-pin-binding``
evidence. The receipt bytes therefore carry the binding identity into any signed
subject built from them. Emitting a binding attests nothing by itself; it is a
structural correspondence that a consumer checks against a signed receipt.
"""

from __future__ import annotations

from collections.abc import Iterable

from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from literate_ai.contracts.testing import (
    TESTED_PIN_BINDING_COVERAGE_UNKNOWN,
    TESTED_PIN_BINDING_SUBJECT_STANDARD_AGGREGATE,
    TestedPinBinding,
    TestedPinBindingParticipant,
)

from .pinned_test_dispatch import PinKind, pin_closure_identity
from .standard_project_lifecycle import StandardProjectLifecycleResult

STANDARD_TESTED_PIN_BINDING_CONSUMER_SCHEMA = (
    "literate-ai/standard-tested-pin-binding-consumer@1"
)
# The one consumer contract every Standard binding names. Package and release
# consumers require it, so a binding made for another contract authorizes nothing.
STANDARD_TESTED_PIN_BINDING_CONSUMER = canonical_identity(
    {
        "schema": STANDARD_TESTED_PIN_BINDING_CONSUMER_SCHEMA,
        "subject_correspondence": TESTED_PIN_BINDING_SUBJECT_STANDARD_AGGREGATE,
    }
)
STANDARD_ACCEPTED_ROOTS_COORDINATE = "standard-accepted-roots"
STANDARD_ACCEPTED_ROOTS_PIN_SCHEMA = "literate-ai/standard-accepted-roots-pin@1"


class StandardTestedPinBindingError(ValueError):
    """A Standard result cannot honestly produce or satisfy a tested-pin binding."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def _error(code: str, message: str) -> None:
    raise StandardTestedPinBindingError(code, message)


def _sorted_unique(values: Iterable[ContentIdentity]) -> tuple[ContentIdentity, ...]:
    return tuple(sorted(set(values), key=lambda item: item.uri))


def standard_participant_pin_identity(
    component_revision: ContentIdentity, component_lock_identity: ContentIdentity
) -> ContentIdentity:
    """Pin one accepted Component revision under the exact lock that selected it.

    The lock is folded in, so one revision accepted under two root locks is two
    participants and a participant cannot be moved to another lock unnoticed.
    """

    if not isinstance(component_revision, ContentIdentity) or not isinstance(
        component_lock_identity, ContentIdentity
    ):
        raise TypeError("participant pins require content identities")
    return pin_closure_identity(
        kind=PinKind.COMPONENT,
        coordinate=component_revision.uri,
        own_identity=component_revision,
        dependencies=(component_lock_identity,),
    )


def standard_lifecycle_artifact_identities(
    lifecycle: StandardProjectLifecycleResult,
) -> tuple[ContentIdentity, ...]:
    """Every exported artifact identity of every accepted node, in canonical order."""

    return _sorted_unique(
        export.identity for node in lifecycle.node_results for export in node.exports
    )


def standard_lifecycle_resolved_sbom_identities(
    lifecycle: StandardProjectLifecycleResult,
) -> tuple[ContentIdentity, ...]:
    """Every accepted node's resolved SBOM identity, in canonical order."""

    identities = []
    for node in lifecycle.node_results:
        if node.build_evidence is None:
            _error(
                "standard_binding.evidence_missing",
                "tested-pin binding requires every node's build evidence",
            )
        identities.append(node.build_evidence.resolved_sbom.bom_identity)
    return _sorted_unique(identities)


def standard_root_tested_pin_binding(
    lifecycle: StandardProjectLifecycleResult,
    *,
    project_id: str,
    project_revision_identity: ContentIdentity,
    component_lock_identity: ContentIdentity,
    lifecycle_policy_identity: ContentIdentity,
    receipt_policy_identity: ContentIdentity,
    lifecycle_request_identity: ContentIdentity,
    lifecycle_command_identity: ContentIdentity,
    runner_identity: ContentIdentity,
) -> TestedPinBinding:
    """Bind one accepted root's exact membership, plan, artifacts and SBOMs.

    Every field is recomputable by a consumer that holds the same accepted lifecycle
    and lock. The tested subject is the lifecycle's aggregate receipt, which is the
    receipt subject; the binding never claims the pin as the subject.
    """

    if not isinstance(lifecycle, StandardProjectLifecycleResult):
        raise TypeError("lifecycle must be a StandardProjectLifecycleResult")
    if not lifecycle.successful or lifecycle.aggregate_receipt is None:
        _error(
            "standard_binding.lifecycle_not_accepted",
            "only a fully accepted Standard lifecycle can produce a tested-pin binding",
        )
    if not lifecycle.node_results:
        _error(
            "standard_binding.membership_empty",
            "tested-pin binding requires at least one accepted Component",
        )
    return standard_root_binding_from_members(
        revisions=tuple(node.component_revision for node in lifecycle.node_results),
        aggregate_receipt_identity=lifecycle.aggregate_receipt.identity,
        plan_identity=lifecycle.execution_plan_identity,
        artifact_identities=standard_lifecycle_artifact_identities(lifecycle),
        resolved_sbom_identities=standard_lifecycle_resolved_sbom_identities(lifecycle),
        project_id=project_id,
        project_revision_identity=project_revision_identity,
        component_lock_identity=component_lock_identity,
        lifecycle_policy_identity=lifecycle_policy_identity,
        receipt_policy_identity=receipt_policy_identity,
        lifecycle_request_identity=lifecycle_request_identity,
        lifecycle_command_identity=lifecycle_command_identity,
        runner_identity=runner_identity,
    )


def standard_root_binding_from_members(
    *,
    revisions: tuple[ContentIdentity, ...],
    aggregate_receipt_identity: ContentIdentity,
    plan_identity: ContentIdentity,
    artifact_identities: Iterable[ContentIdentity],
    resolved_sbom_identities: Iterable[ContentIdentity],
    project_id: str,
    project_revision_identity: ContentIdentity,
    component_lock_identity: ContentIdentity,
    lifecycle_policy_identity: ContentIdentity | None,
    receipt_policy_identity: ContentIdentity | None,
    lifecycle_request_identity: ContentIdentity | None,
    lifecycle_command_identity: ContentIdentity | None,
    runner_identity: ContentIdentity,
) -> TestedPinBinding:
    """The one Standard root-binding construction both producers and consumers use.

    The lifecycle path supplies the accepted lifecycle's members; the conformance
    consumer supplies independently locked revisions and the authenticated report's
    execution products. Field order, pins and sets are identical by construction.
    """

    if not revisions:
        _error(
            "standard_binding.membership_empty",
            "tested-pin binding requires at least one accepted Component",
        )
    if len(set(revisions)) != len(revisions):
        _error(
            "standard_binding.membership_invalid",
            "accepted Component revisions repeat",
        )
    participants = tuple(
        sorted(
            (
                TestedPinBindingParticipant(
                    standard_participant_pin_identity(
                        revision, component_lock_identity
                    ),
                    component_lock_identity,
                )
                for revision in revisions
            ),
            key=lambda item: item.pin_identity.uri,
        )
    )
    # The root is addressed by its exact lock: the lock names the root Component and
    # the closure folds every participant, so the pin is the complete membership.
    pin_identity = pin_closure_identity(
        kind=PinKind.COMPONENT,
        coordinate=component_lock_identity.uri,
        own_identity=component_lock_identity,
        dependencies=tuple(item.pin_identity for item in participants),
    )
    return TestedPinBinding(
        consumer_contract_identity=STANDARD_TESTED_PIN_BINDING_CONSUMER,
        subject_correspondence=TESTED_PIN_BINDING_SUBJECT_STANDARD_AGGREGATE,
        tested_subject_identity=aggregate_receipt_identity,
        pin_identity=pin_identity,
        pin_kind=PinKind.COMPONENT.value,
        pin_coordinate=component_lock_identity.uri,
        plan_identity=plan_identity,
        project_id=project_id,
        project_revision_identity=project_revision_identity,
        participants=participants,
        lifecycle_policy_identity=lifecycle_policy_identity,
        receipt_policy_identity=receipt_policy_identity,
        runner_identity=runner_identity,
        lifecycle_request_identity=lifecycle_request_identity,
        lifecycle_command_identity=lifecycle_command_identity,
        artifact_identities=_sorted_unique(artifact_identities),
        resolved_sbom_identities=_sorted_unique(resolved_sbom_identities),
        native_step_coverage=TESTED_PIN_BINDING_COVERAGE_UNKNOWN,
    )


def combined_standard_tested_pin_binding(
    root_bindings: tuple[TestedPinBinding, ...],
    *,
    tested_subject_identity: ContentIdentity,
    project_id: str,
    project_revision_identity: ContentIdentity,
    plan_identity: ContentIdentity,
    lifecycle_request_identity: ContentIdentity,
    lifecycle_command_identity: ContentIdentity,
    runner_identity: ContentIdentity,
    lifecycle_policy_identity: ContentIdentity,
    receipt_policy_identity: ContentIdentity,
) -> TestedPinBinding:
    """Bind the complete accepted root set to one aggregate receipt.

    Participants, artifacts and SBOMs are exact unions. A participant pin that names
    a different lock in two roots is refused rather than silently merged.
    """

    if (
        not isinstance(root_bindings, tuple)
        or len(root_bindings) < 2
        or any(not isinstance(item, TestedPinBinding) for item in root_bindings)
    ):
        raise TypeError("combined bindings require at least two root bindings")
    if len({item.identity for item in root_bindings}) != len(root_bindings):
        _error("standard_binding.root_duplicate", "root bindings repeat")
    if len({item.pin_identity for item in root_bindings}) != len(root_bindings):
        _error("standard_binding.root_duplicate", "root binding pins repeat")
    locks: dict[ContentIdentity, ContentIdentity] = {}
    for binding in root_bindings:
        if binding.consumer_contract_identity != STANDARD_TESTED_PIN_BINDING_CONSUMER:
            _error(
                "standard_binding.consumer_mismatch",
                "root binding names another consumer contract",
            )
        for participant in binding.participants:
            previous = locks.setdefault(
                participant.pin_identity, participant.lock_identity
            )
            if previous != participant.lock_identity:
                _error(
                    "standard_binding.participant_conflict",
                    "one participant pin names two Component locks",
                )
    participants = tuple(
        sorted(
            (TestedPinBindingParticipant(pin, lock) for pin, lock in locks.items()),
            key=lambda item: item.pin_identity.uri,
        )
    )
    roots = _sorted_unique(item.pin_identity for item in root_bindings)
    own = canonical_identity(
        {
            "schema": STANDARD_ACCEPTED_ROOTS_PIN_SCHEMA,
            "roots": [item.uri for item in roots],
        }
    )
    return TestedPinBinding(
        consumer_contract_identity=STANDARD_TESTED_PIN_BINDING_CONSUMER,
        subject_correspondence=TESTED_PIN_BINDING_SUBJECT_STANDARD_AGGREGATE,
        tested_subject_identity=tested_subject_identity,
        pin_identity=pin_closure_identity(
            kind=PinKind.COMPOSITION,
            coordinate=STANDARD_ACCEPTED_ROOTS_COORDINATE,
            own_identity=own,
            dependencies=roots,
        ),
        pin_kind=PinKind.COMPOSITION.value,
        pin_coordinate=STANDARD_ACCEPTED_ROOTS_COORDINATE,
        plan_identity=plan_identity,
        project_id=project_id,
        project_revision_identity=project_revision_identity,
        participants=participants,
        lifecycle_policy_identity=lifecycle_policy_identity,
        receipt_policy_identity=receipt_policy_identity,
        runner_identity=runner_identity,
        lifecycle_request_identity=lifecycle_request_identity,
        lifecycle_command_identity=lifecycle_command_identity,
        artifact_identities=_sorted_unique(
            identity for item in root_bindings for identity in item.artifact_identities
        ),
        resolved_sbom_identities=_sorted_unique(
            identity
            for item in root_bindings
            for identity in item.resolved_sbom_identities
        ),
        native_step_coverage=TESTED_PIN_BINDING_COVERAGE_UNKNOWN,
    )


__all__ = [
    "STANDARD_ACCEPTED_ROOTS_COORDINATE",
    "STANDARD_ACCEPTED_ROOTS_PIN_SCHEMA",
    "STANDARD_TESTED_PIN_BINDING_CONSUMER",
    "STANDARD_TESTED_PIN_BINDING_CONSUMER_SCHEMA",
    "StandardTestedPinBindingError",
    "combined_standard_tested_pin_binding",
    "standard_lifecycle_artifact_identities",
    "standard_lifecycle_resolved_sbom_identities",
    "standard_participant_pin_identity",
    "standard_root_binding_from_members",
    "standard_root_tested_pin_binding",
]
