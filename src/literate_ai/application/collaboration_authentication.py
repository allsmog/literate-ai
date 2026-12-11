"""Domain-separated HMAC-SHA256 attribution and provenance signing for ADR 0065.

Signed provenance establishes source identity and byte integrity. It does NOT
prove an agent's claim true, grant workspace permissions, or establish
artifact compliance.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from dataclasses import dataclass, field

from literate_ai.contracts.collaboration import (
    AuthenticatedMembershipMapping,
    RunObservationEvent,
)
from literate_ai.contracts.collaboration_receipts import PerRunRevisionReceipt
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

_MEMBERSHIP_DOMAIN = b"literate-ai:collaboration:membership-mapping:v1\0"
_OBSERVATION_DOMAIN = b"literate-ai:collaboration:observation-provenance:v1\0"
_RECEIPT_DOMAIN = b"literate-ai:collaboration:run-receipt:v1\0"
_MIN_SECRET_BYTES = 32
_MAX_SECRET_BYTES = 4096


class CollaborationAuthenticationError(ValueError):
    """Fixed safe failure category without exposing secret bytes."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {message}" if message else code)


def _fail(reason: str, message: str = "") -> None:
    raise CollaborationAuthenticationError(f"collaboration.auth_{reason}", message)


@dataclass(frozen=True, slots=True)
class CollaborationSigningCredential:
    """Explicitly supplied signing key bound to one principal identity."""

    principal_identity: ContentIdentity
    _secret: bytes = field(repr=False)
    key_identity: ContentIdentity = field(init=False)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.principal_identity, ContentIdentity)
            or type(self._secret) is not bytes
            or not _MIN_SECRET_BYTES <= len(self._secret) <= _MAX_SECRET_BYTES
        ):
            _fail(
                "credential_invalid",
                "principal_identity and 32..4096 secret bytes are required",
            )
        object.__setattr__(
            self,
            "key_identity",
            canonical_identity(
                {
                    "schema": "literate-ai/collaboration-signing-key-identity@1",
                    "principal_identity": self.principal_identity.uri,
                    "key_sha256": hashlib.sha256(self._secret).hexdigest(),
                }
            ),
        )


def _require_credential(credential: object) -> CollaborationSigningCredential:
    if type(credential) is not CollaborationSigningCredential:
        _fail("credential_required", "explicit CollaborationSigningCredential required")
    return credential


def _mac(
    credential: CollaborationSigningCredential,
    domain: bytes,
    payload: Mapping[str, object],
) -> str:
    body = canonical_json_bytes(payload)
    return hmac.new(
        credential._secret,
        domain + credential.principal_identity.uri.encode("ascii") + b"\0" + body,
        hashlib.sha256,
    ).hexdigest()


def sign_membership_mapping_payload(
    unsigned_payload: Mapping[str, object],
    credential: CollaborationSigningCredential,
) -> str:
    """Compute the application attestation signature for a membership mapping."""

    cred = _require_credential(credential)
    if unsigned_payload.get("issuer_identity") != cred.principal_identity.uri:
        _fail("issuer_mismatch", "credential principal must match issuer_identity")
    return _mac(cred, _MEMBERSHIP_DOMAIN, unsigned_payload)


def verify_membership_mapping_signature(
    mapping: AuthenticatedMembershipMapping,
    issuer_credential: CollaborationSigningCredential,
) -> None:
    """Verify that *mapping* was signed by *issuer_credential* without tampering."""

    cred = _require_credential(issuer_credential)
    if not isinstance(mapping, AuthenticatedMembershipMapping):
        _fail("mapping_invalid", "expected AuthenticatedMembershipMapping")
    if mapping.issuer_identity != cred.principal_identity:
        _fail("issuer_mismatch", "mapping issuer_identity does not match credential")
    expected = _mac(cred, _MEMBERSHIP_DOMAIN, mapping.unsigned_payload())
    if not hmac.compare_digest(mapping.attestation_signature, expected):
        _fail(
            "signature_invalid",
            "membership mapping attestation signature failed verification",
        )


def sign_observation_event_payload(
    unsigned_payload: Mapping[str, object],
    collector_credential: CollaborationSigningCredential,
) -> str:
    """Sign one observation event for source identity and integrity."""

    cred = _require_credential(collector_credential)
    if unsigned_payload.get("collector_identity") != cred.principal_identity.uri:
        _fail(
            "collector_mismatch",
            "credential principal must match collector_identity",
        )
    return _mac(cred, _OBSERVATION_DOMAIN, unsigned_payload)


def verify_observation_event_signature(
    event: RunObservationEvent,
    collector_credential: CollaborationSigningCredential,
) -> None:
    """Verify source identity and byte integrity for *event*."""

    cred = _require_credential(collector_credential)
    if not isinstance(event, RunObservationEvent):
        _fail("event_invalid", "expected RunObservationEvent")
    if event.collector_identity != cred.principal_identity:
        _fail(
            "collector_mismatch",
            "event collector_identity does not match credential",
        )
    expected = _mac(cred, _OBSERVATION_DOMAIN, event.unsigned_payload())
    if not hmac.compare_digest(event.provenance_signature, expected):
        _fail(
            "provenance_tampered",
            "observation event provenance signature failed verification",
        )


def sign_run_receipt_payload(
    unsigned_payload: Mapping[str, object],
    receipt_credential: CollaborationSigningCredential,
) -> str:
    """Sign one per-run revision receipt with the configured receipt authority."""

    cred = _require_credential(receipt_credential)
    return _mac(cred, _RECEIPT_DOMAIN, unsigned_payload)


def verify_run_receipt_signature(
    receipt: PerRunRevisionReceipt,
    receipt_credential: CollaborationSigningCredential,
) -> None:
    """Verify cryptographic integrity and authority binding of *receipt*."""

    cred = _require_credential(receipt_credential)
    if not isinstance(receipt, PerRunRevisionReceipt):
        _fail("receipt_invalid", "expected PerRunRevisionReceipt")
    expected = _mac(cred, _RECEIPT_DOMAIN, receipt.unsigned_payload())
    if not hmac.compare_digest(receipt.receipt_signature, expected):
        _fail(
            "receipt_tampered",
            "per-run revision receipt signature failed verification",
        )
