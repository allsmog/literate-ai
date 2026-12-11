"""The exact binding bytes a Standard rebuild hands to the signed-chain producer.

A receipt names its tested-pin binding only by identity. The producer that signs
the receipt needs the binding document itself and, for several roots, every root
candidate and root binding. This handoff carries those exact documents from the
rebuild process that computed them; it is checked against the finalized candidate
on write and again on read. It attests nothing by itself.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from literate_ai.contracts.identity import canonical_json_bytes
from literate_ai.contracts.testing import (
    PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND,
    TESTED_PIN_BINDING_SUBJECT_STANDARD_AGGREGATE,
    ProjectTestReceiptFinalizedCandidate,
    TestedPinBinding,
    require_tested_pin_binding,
)

from .standard_tested_pin_binding import (
    StandardTestedPinBindingError,
    combined_standard_tested_pin_binding,
)

TESTED_PIN_BINDING_HANDOFF_SCHEMA = "literate-ai/tested-pin-binding-handoff@1"
TESTED_PIN_BINDING_HANDOFF_SUFFIX = ".tested-pin-binding.json"
MAXIMUM_TESTED_PIN_BINDING_HANDOFF_BYTES = 64 * 1024 * 1024


def _error(code: str, message: str) -> None:
    raise StandardTestedPinBindingError(code, message)


def _named(candidate: ProjectTestReceiptFinalizedCandidate):
    return {item.kind: item.identity for item in candidate.receipt.evidence}.get(
        PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND
    )


def _require(candidate, binding, aggregate) -> None:
    try:
        require_tested_pin_binding(
            candidate.receipt,
            binding,
            subject_correspondence=TESTED_PIN_BINDING_SUBJECT_STANDARD_AGGREGATE,
            aggregate_receipt_identity=aggregate,
        )
    except ValueError as exc:
        raise StandardTestedPinBindingError(
            "standard_handoff.binding_mismatch", str(exc)
        ) from exc


@dataclass(frozen=True, slots=True)
class TestedPinBindingHandoff:
    """The candidate's binding and, for several roots, its exact root set."""

    candidate: ProjectTestReceiptFinalizedCandidate
    binding: TestedPinBinding
    root_candidates: tuple[ProjectTestReceiptFinalizedCandidate, ...] = ()
    root_bindings: tuple[TestedPinBinding, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.candidate, ProjectTestReceiptFinalizedCandidate):
            raise TypeError("candidate must be a finalized candidate")
        if not isinstance(self.binding, TestedPinBinding):
            raise TypeError("binding must be a TestedPinBinding")
        if _named(self.candidate) != self.binding.identity:
            _error(
                "standard_handoff.binding_mismatch",
                "the candidate does not name this binding",
            )
        locks = self.candidate.component_lock_identities
        roots = self.root_candidates
        if len(roots) != len(self.root_bindings):
            _error("standard_handoff.roots_mismatch", "one binding per root")
        if len(locks) == 1:
            if roots:
                _error("standard_handoff.roots_mismatch", "single root has no roots")
            _require(
                self.candidate, self.binding, self.candidate.receipt.subject_identity
            )
            return
        if (
            len(roots) != len(locks)
            or {lock for root in roots for lock in root.component_lock_identities}
            != set(locks)
            or any(len(root.component_lock_identities) != 1 for root in roots)
        ):
            _error(
                "standard_handoff.roots_mismatch",
                "roots must be exactly the candidate's lock set",
            )
        if tuple(sorted(roots, key=lambda item: item.identity.uri)) != roots:
            _error("standard_handoff.roots_mismatch", "roots in canonical order")
        from .standard_test_receipts import standard_accepted_roots_identity

        aggregate = standard_accepted_roots_identity(roots)
        _require(self.candidate, self.binding, aggregate)
        for root, binding in zip(roots, self.root_bindings, strict=True):
            if _named(root) != binding.identity:
                _error(
                    "standard_handoff.binding_mismatch",
                    "a root does not name its binding",
                )
            _require(root, binding, root.receipt.subject_identity)
        evidence = {
            item.kind: item.identity for item in self.candidate.receipt.evidence
        }
        recomputed = combined_standard_tested_pin_binding(
            self.root_bindings,
            tested_subject_identity=aggregate,
            project_id=self.candidate.receipt.project_id,
            project_revision_identity=self.candidate.receipt.project_revision_identity,
            plan_identity=evidence["lifecycle-plan"],
            lifecycle_request_identity=evidence["lifecycle-request"],
            lifecycle_command_identity=evidence["lifecycle-command"],
            runner_identity=self.binding.runner_identity,
            lifecycle_policy_identity=self.binding.lifecycle_policy_identity,
            receipt_policy_identity=self.binding.receipt_policy_identity,
        )
        if recomputed != self.binding:
            _error(
                "standard_handoff.binding_mismatch",
                "combined binding is not the union of the handed-off roots",
            )

    def to_bytes(self) -> bytes:
        content = (
            canonical_json_bytes(
                {
                    "schema": TESTED_PIN_BINDING_HANDOFF_SCHEMA,
                    "candidate": self.candidate.identity.uri,
                    "binding": self.binding.to_dict(),
                    "roots": [
                        {"candidate": root.to_dict(), "binding": binding.to_dict()}
                        for root, binding in zip(
                            self.root_candidates, self.root_bindings, strict=True
                        )
                    ],
                }
            )
            + b"\n"
        )
        if len(content) > MAXIMUM_TESTED_PIN_BINDING_HANDOFF_BYTES:
            _error("standard_handoff.too_large", "handoff exceeds its bound")
        return content

    @classmethod
    def from_bytes(
        cls, content: bytes, candidate: ProjectTestReceiptFinalizedCandidate
    ) -> TestedPinBindingHandoff:
        """Read exact canonical bytes back for exactly this candidate."""

        if (
            not isinstance(content, bytes)
            or not content
            or len(content) > MAXIMUM_TESTED_PIN_BINDING_HANDOFF_BYTES
        ):
            _error("standard_handoff.invalid", "handoff bytes are invalid")
        try:
            value = json.loads(content)
            if (
                not isinstance(value, dict)
                or set(value) != {"schema", "candidate", "binding", "roots"}
                or value["schema"] != TESTED_PIN_BINDING_HANDOFF_SCHEMA
                or value["candidate"] != candidate.identity.uri
                or not isinstance(value["roots"], list)
            ):
                _error("standard_handoff.invalid", "handoff is not for this candidate")
            roots = []
            for item in value["roots"]:
                if not isinstance(item, dict) or set(item) != {"candidate", "binding"}:
                    _error("standard_handoff.invalid", "handoff root entry")
                roots.append(
                    (
                        ProjectTestReceiptFinalizedCandidate.from_dict(
                            item["candidate"]
                        ),
                        TestedPinBinding.from_dict(item["binding"]),
                    )
                )
            handoff = cls(
                candidate,
                TestedPinBinding.from_dict(value["binding"]),
                tuple(item[0] for item in roots),
                tuple(item[1] for item in roots),
            )
        except StandardTestedPinBindingError:
            raise
        except (ValueError, TypeError, KeyError, UnicodeError, RecursionError) as exc:
            raise StandardTestedPinBindingError(
                "standard_handoff.invalid", "handoff cannot be read"
            ) from exc
        if handoff.to_bytes() != content:
            _error("standard_handoff.invalid", "handoff bytes are not canonical")
        return handoff


def standard_tested_pin_binding_handoff(
    candidate: ProjectTestReceiptFinalizedCandidate,
    binding: TestedPinBinding,
    *,
    roots: tuple[
        tuple[ProjectTestReceiptFinalizedCandidate, TestedPinBinding], ...
    ] = (),
) -> TestedPinBindingHandoff:
    """Build the checked handoff with roots in canonical candidate order."""

    ordered = tuple(sorted(roots, key=lambda item: item[0].identity.uri))
    return TestedPinBindingHandoff(
        candidate,
        binding,
        tuple(item[0] for item in ordered),
        tuple(item[1] for item in ordered),
    )


SAMPLE_CONFORMANCE_HANDOFF_SCHEMA = "literate-ai/tested-pin-binding-handoff@2"


@dataclass(frozen=True, slots=True)
class SampleConformanceHandoff:
    """The conformance receipt's binding and its exact authoritative report bytes.

    Checked on construction and on read: the candidate names the binding, the
    report is the candidate's result, and the binding's subject is the subject
    recomputed from that report. Full membership is the consumer's recomputation
    against independent sample locks.
    """

    candidate: ProjectTestReceiptFinalizedCandidate
    binding: TestedPinBinding
    report: bytes
    # (sample, variant, lock URI) -> that Standard root's binding.
    roots: tuple[tuple[tuple[str, str, str], TestedPinBinding], ...] = ()

    def __post_init__(self) -> None:
        from .sample_conformance_binding import (
            SAMPLE_CONFORMANCE_CONSUMER,
            authoritative_report_identity,
            sample_test_subject_identity,
        )
        from .standard_tested_pin_binding import STANDARD_TESTED_PIN_BINDING_CONSUMER

        if not isinstance(self.candidate, ProjectTestReceiptFinalizedCandidate):
            raise TypeError("candidate must be a finalized candidate")
        if not isinstance(self.binding, TestedPinBinding):
            raise TypeError("binding must be a TestedPinBinding")
        receipt = self.candidate.receipt
        if (
            not isinstance(self.report, bytes)
            or not self.report
            or len(self.report) > MAXIMUM_TESTED_PIN_BINDING_HANDOFF_BYTES
        ):
            _error("standard_handoff.invalid", "conformance report bytes are invalid")
        if (
            _named(self.candidate) != self.binding.identity
            or self.binding.consumer_contract_identity != SAMPLE_CONFORMANCE_CONSUMER
        ):
            _error(
                "standard_handoff.binding_mismatch",
                "the candidate does not name this conformance binding",
            )
        try:
            report = json.loads(self.report)
        except (ValueError, UnicodeError, TypeError) as exc:
            raise StandardTestedPinBindingError(
                "standard_handoff.invalid", "conformance report is not JSON"
            ) from exc
        if (
            not isinstance(report, dict)
            or self.report != canonical_json_bytes(report)
            or authoritative_report_identity(report) != receipt.result_identity
        ):
            _error(
                "standard_handoff.invalid",
                "report is not the candidate's canonical authoritative result",
            )
        if self.binding.tested_subject_identity != sample_test_subject_identity(
            report, receipt.project_revision_identity
        ):
            _error(
                "standard_handoff.binding_mismatch",
                "binding subject is not the subject recomputed from the report",
            )
        keys = [key for key, _ in self.roots]
        if keys != sorted(set(keys)) or any(
            not isinstance(root, TestedPinBinding)
            or root.consumer_contract_identity != STANDARD_TESTED_PIN_BINDING_CONSUMER
            for _, root in self.roots
        ):
            _error("standard_handoff.roots_mismatch", "Standard root bindings")

    @property
    def root_bindings(self) -> dict[tuple[str, str, str], TestedPinBinding]:
        return dict(self.roots)

    def to_bytes(self) -> bytes:
        content = (
            canonical_json_bytes(
                {
                    "schema": SAMPLE_CONFORMANCE_HANDOFF_SCHEMA,
                    "candidate": self.candidate.identity.uri,
                    "binding": self.binding.to_dict(),
                    "conformance_report": json.loads(self.report),
                    "roots": [
                        {
                            "sample": sample,
                            "variant": variant,
                            "lock": lock,
                            "binding": root.to_dict(),
                        }
                        for (sample, variant, lock), root in self.roots
                    ],
                }
            )
            + b"\n"
        )
        if len(content) > MAXIMUM_TESTED_PIN_BINDING_HANDOFF_BYTES:
            _error("standard_handoff.too_large", "handoff exceeds its bound")
        return content

    @classmethod
    def from_bytes(
        cls, content: bytes, candidate: ProjectTestReceiptFinalizedCandidate
    ) -> SampleConformanceHandoff:
        """Read exact canonical bytes back; the size bound applies before parsing."""

        if (
            not isinstance(content, bytes)
            or not content
            or len(content) > MAXIMUM_TESTED_PIN_BINDING_HANDOFF_BYTES
        ):
            _error("standard_handoff.invalid", "handoff bytes are invalid")
        try:
            value = json.loads(content)
            if (
                not isinstance(value, dict)
                or set(value)
                != {"schema", "candidate", "binding", "conformance_report", "roots"}
                or value["schema"] != SAMPLE_CONFORMANCE_HANDOFF_SCHEMA
                or value["candidate"] != candidate.identity.uri
            ):
                _error("standard_handoff.invalid", "handoff is not for this candidate")
            handoff = cls(
                candidate,
                TestedPinBinding.from_dict(value["binding"]),
                canonical_json_bytes(value["conformance_report"]),
                tuple(
                    (
                        (item["sample"], item["variant"], item["lock"]),
                        TestedPinBinding.from_dict(item["binding"]),
                    )
                    for item in value["roots"]
                ),
            )
        except StandardTestedPinBindingError:
            raise
        except (ValueError, TypeError, KeyError, UnicodeError, RecursionError) as exc:
            raise StandardTestedPinBindingError(
                "standard_handoff.invalid", "handoff cannot be read"
            ) from exc
        if handoff.to_bytes() != content:
            _error("standard_handoff.invalid", "handoff bytes are not canonical")
        return handoff


__all__ = [
    "MAXIMUM_TESTED_PIN_BINDING_HANDOFF_BYTES",
    "SAMPLE_CONFORMANCE_HANDOFF_SCHEMA",
    "SampleConformanceHandoff",
    "TESTED_PIN_BINDING_HANDOFF_SCHEMA",
    "TESTED_PIN_BINDING_HANDOFF_SUFFIX",
    "TestedPinBindingHandoff",
    "standard_tested_pin_binding_handoff",
]
