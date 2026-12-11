"""Live-verifier root acceptance rejection capability and revalidation seam.

A decoded evidence record is pure data and never authorizes continuation. Only a
live verifier within the active Standard run can construct a capability-bearing
rejection that carries a live custody-revalidation callback.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeGuard

from literate_ai.contracts.executable_components import (
    NATIVE_ROOT_RETRYABLE_ACCEPT_CODES,
    NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
    NativeRootAcceptanceRejectionClass,
)
from literate_ai.contracts.identity import ContentIdentity

_LIVE_VERIFIER_TOKEN = object()


@dataclass(frozen=True, slots=True)
class LiveNativeRootAcceptanceRejection:
    """Unserializable live-verifier rejection bound to current run custody."""

    component_revision: ContentIdentity
    package_plan_identity: ContentIdentity
    package_result_identity: ContentIdentity
    package_custody_identity: ContentIdentity
    target_identity: ContentIdentity
    verifier_identity: ContentIdentity
    profile_identity: ContentIdentity
    approved_authority_identity: ContentIdentity
    rejection_class: NativeRootAcceptanceRejectionClass
    code: str
    failure_evidence_identity: ContentIdentity
    sanitized_feedback: str
    revalidate_current: Callable[[], None] = field(repr=False, compare=False)
    _live_token: object = field(repr=False, compare=False)


def construct_live_root_acceptance_rejection(
    *,
    component_revision: ContentIdentity,
    package_plan_identity: ContentIdentity,
    package_result_identity: ContentIdentity,
    package_custody_identity: ContentIdentity,
    target_identity: ContentIdentity,
    verifier_identity: ContentIdentity,
    profile_identity: ContentIdentity,
    approved_authority_identity: ContentIdentity,
    rejection_class: NativeRootAcceptanceRejectionClass,
    code: str,
    failure_evidence_identity: ContentIdentity,
    sanitized_feedback: str,
    revalidate_current: Callable[[], None],
) -> LiveNativeRootAcceptanceRejection:
    """Construct an authentic live-verifier rejection after custody verification."""

    for name, value in (
        ("component_revision", component_revision),
        ("package_plan_identity", package_plan_identity),
        ("package_result_identity", package_result_identity),
        ("package_custody_identity", package_custody_identity),
        ("target_identity", target_identity),
        ("verifier_identity", verifier_identity),
        ("profile_identity", profile_identity),
        ("approved_authority_identity", approved_authority_identity),
        ("failure_evidence_identity", failure_evidence_identity),
    ):
        if not isinstance(value, ContentIdentity):
            raise TypeError(f"{name} must be a ContentIdentity")
    if not isinstance(rejection_class, NativeRootAcceptanceRejectionClass):
        raise TypeError("rejection_class must be a NativeRootAcceptanceRejectionClass")
    if not isinstance(code, str) or not code:
        raise ValueError("code must be a non-empty string")
    if not isinstance(sanitized_feedback, str) or not sanitized_feedback:
        raise ValueError("sanitized_feedback must be a non-empty string")
    if not callable(revalidate_current):
        raise TypeError("revalidate_current must be callable")
    if rejection_class is NativeRootAcceptanceRejectionClass.VALUE_MISMATCH:
        if code not in NATIVE_ROOT_RETRYABLE_ACCEPT_CODES:
            raise ValueError(
                "value-mismatch live rejection requires an exact native-result code"
            )
        if sanitized_feedback != NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK:
            raise ValueError(
                "value-mismatch live rejection requires the fixed sanitized statement"
            )
    return LiveNativeRootAcceptanceRejection(
        component_revision=component_revision,
        package_plan_identity=package_plan_identity,
        package_result_identity=package_result_identity,
        package_custody_identity=package_custody_identity,
        target_identity=target_identity,
        verifier_identity=verifier_identity,
        profile_identity=profile_identity,
        approved_authority_identity=approved_authority_identity,
        rejection_class=rejection_class,
        code=code,
        failure_evidence_identity=failure_evidence_identity,
        sanitized_feedback=sanitized_feedback,
        revalidate_current=revalidate_current,
        _live_token=_LIVE_VERIFIER_TOKEN,
    )


def is_authentic_live_rejection(
    value: object,
) -> TypeGuard[LiveNativeRootAcceptanceRejection]:
    """Return True only for a live-verifier rejection created in this process."""

    return (
        isinstance(value, LiveNativeRootAcceptanceRejection)
        and value._live_token is _LIVE_VERIFIER_TOKEN
        and callable(value.revalidate_current)
    )


__all__ = [
    "LiveNativeRootAcceptanceRejection",
    "construct_live_root_acceptance_rejection",
    "is_authentic_live_rejection",
]
