"""E2-E5 step requirements inside a receipt-evidence job archive.

A job's collector archive holds, beside its E1 unittest reports, one member set per
typed step under ``typed/<step>/``:

* E3/E4/E5: the step's evidence-ledger run, ``index.json`` plus every retained
  output under ``files/<ledger path>``;
* E2: ``junit.xml``.

Each requirement is derived independently by the signer at the head: the exact
argv from the Makefile, the gate set and current pins from the gate runner, the
wheel identity from the separately uploaded qualified wheel, and the JUnit node
arguments and counts from the workflow. E2's selection comes only from its own
discovery job (:class:`PytestDiscoverySelection`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from .receipt_evidence_inventory import (
    E2_JUNIT,
    E3_WHEEL,
    E4_RELEASE_GATE,
    E5_COMMAND,
)
from .receipt_evidence_junit import (
    JUnitRequirement,
    PytestDiscoverySelection,
    ReceiptEvidenceJUnitError,
    junit_counts,
    verified_pytest_selection,
)
from .receipt_evidence_steps import (
    ReceiptEvidenceStepError,
    command_step_result,
    release_gate_result,
    wheel_smoke_result,
)

E6_STEP = "step-conclusion"
TYPED_EVIDENCE = frozenset({E2_JUNIT, E3_WHEEL, E4_RELEASE_GATE, E5_COMMAND, E6_STEP})
_PORTABLE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
JUNIT_MEMBER = "junit.xml"
LEDGER_INDEX = "index.json"
LEDGER_FILES = "files/"


class ReceiptEvidenceTypedError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def _error(code: str, message: str) -> None:
    raise ReceiptEvidenceTypedError(code, message)


@dataclass(frozen=True, slots=True)
class ReceiptEvidenceTypedStep:
    """One independently derived E2-E5 requirement of a required job."""

    step: str
    evidence: str
    ledger_step: str = ""
    argv: tuple[str, ...] = ()
    wheel_identity: str = ""
    gate_suite: str = ""
    gates: tuple[tuple[str, str], ...] = ()
    junit: JUnitRequirement | None = None
    step_name: str = ""
    allow_skipped: bool = False
    proof_step: str = ""
    proof_argv_prefix: tuple[str, ...] = ()
    gate_step: str = ""
    gate_argv: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.step, str) or not _PORTABLE.fullmatch(self.step):
            _error("typed.requirement_invalid", "step must be portable")
        if self.evidence not in TYPED_EVIDENCE:
            _error("typed.requirement_invalid", "unknown typed evidence")
        if self.evidence in (E3_WHEEL, E5_COMMAND):
            if not self.ledger_step or not self.argv:
                _error("typed.requirement_invalid", "a reviewed step and argv")
        if self.evidence == E3_WHEEL and not _DIGEST.fullmatch(self.wheel_identity):
            _error("typed.requirement_invalid", "the qualified wheel identity")
        if self.evidence == E4_RELEASE_GATE and (not self.gate_suite or not self.gates):
            _error("typed.requirement_invalid", "the reviewed gates and pins")
        if self.evidence == E6_STEP and (
            not isinstance(self.step_name, str) or not self.step_name
        ):
            _error("typed.requirement_invalid", "the reviewed step name")
        if (
            self.evidence == E6_STEP
            and self.allow_skipped
            and (not self.proof_step or not self.proof_argv_prefix)
        ):
            _error(
                "typed.requirement_invalid",
                "a skippable step needs its authoritative condition proof",
            )
        if self.evidence == E2_JUNIT and not isinstance(self.junit, JUnitRequirement):
            _error("typed.requirement_invalid", "the reviewed JUnit requirement")

    def to_dict(self) -> dict[str, object]:
        value: dict[str, object] = {"step": self.step, "evidence": self.evidence}
        if self.evidence in (E3_WHEEL, E5_COMMAND):
            value.update(ledger_step=self.ledger_step, argv=list(self.argv))
        if self.evidence == E3_WHEEL:
            value["wheel_identity"] = self.wheel_identity
        if self.evidence == E4_RELEASE_GATE:
            value.update(
                gate_suite=self.gate_suite,
                gates=[{"gate": gate, "pin": pin} for gate, pin in self.gates],
            )
        if self.evidence == E6_STEP:
            value.update(
                step_name=self.step_name,
                allow_skipped=self.allow_skipped,
                proof_step=self.proof_step,
                proof_argv_prefix=list(self.proof_argv_prefix),
                gate_step=self.gate_step,
                gate_argv=list(self.gate_argv),
            )
        if self.evidence == E2_JUNIT and self.junit is not None:
            value["junit"] = {
                "file": self.junit.file,
                "nodes": list(self.junit.nodes),
                "expected": dict(self.junit.expected),
            }
        return value


def typed_members(
    step: ReceiptEvidenceTypedStep, entries: Mapping[str, bytes]
) -> dict[str, bytes]:
    """The archive members under ``typed/<step>/``, relative to it."""

    prefix = f"typed/{step.step}/"
    return {
        name.removeprefix(prefix): content
        for name, content in entries.items()
        if name.startswith(prefix)
    }


def _ledger_part(members: Mapping[str, bytes], prefix: str):
    part = {
        name.removeprefix(prefix): content
        for name, content in members.items()
        if name.startswith(prefix)
    }
    if not part:
        return None
    index = part.get(LEDGER_INDEX)
    if index is None or any(
        name != LEDGER_INDEX and not name.startswith(LEDGER_FILES) for name in part
    ):
        _error("typed.members_invalid", f"{prefix} is not one ledger run")
    files = {
        name.removeprefix(LEDGER_FILES): content
        for name, content in part.items()
        if name.startswith(LEDGER_FILES)
    }
    return index, files


def _admit_step_conclusion(step, members, step_conclusions) -> dict[str, object]:
    """E6: a reviewed step's API conclusion, and for a conditional step its proof.

    A provisioning step retains nothing and must have succeeded. A conditional
    step retains the ledger run of its condition's producer: an empty retained
    list is the proof the condition was false (the step may then be skipped and
    no gate run may exist); a non-empty list means the step must have succeeded
    and, when it is a gate, its own ledger run must prove the gate passed.
    """

    found = [
        conclusion for name, conclusion in step_conclusions if name == step.step_name
    ]
    if len(found) != 1:
        _error("typed.step_not_successful", f"{step.step_name!r} is not unique")
    (conclusion,) = found
    if not step.allow_skipped:
        if members:
            _error("typed.members_invalid", "a step conclusion retains no members")
        if conclusion != "success":
            _error("typed.step_not_successful", f"{step.step_name!r} did not succeed")
        return {"step": step.step_name, "conclusion": conclusion}
    if any(not name.startswith(("proof/", "gate/")) for name in members):
        _error("typed.members_invalid", "unexpected conditional members")
    proof = _ledger_part(members, "proof/")
    if proof is None:
        _error("typed.condition_unproven", "the condition proof is not retained")
    proof_index, proof_files = proof
    try:
        import json

        node = json.loads(proof_index)["nodes"][0]
        argv = (node.get("pins") or {}).get("argv") or []
        if list(argv[: len(step.proof_argv_prefix)]) != list(step.proof_argv_prefix):
            _error("typed.condition_unproven", "the proof ran another command")
        outputs = command_step_result(
            proof_index, proof_files, step=step.proof_step, argv=argv
        )
    except (ReceiptEvidenceStepError, KeyError, IndexError, ValueError) as exc:
        if isinstance(exc, ReceiptEvidenceTypedError):
            raise
        raise ReceiptEvidenceTypedError(
            "typed.condition_unproven", "the condition proof did not pass"
        ) from exc
    selected = bool(outputs["stdout"].strip())
    gate = _ledger_part(members, "gate/")
    if not selected:
        if conclusion != "skipped" or gate is not None:
            _error(
                "typed.condition_mismatch",
                "an empty condition proof requires the step to be skipped",
            )
        return {"step": step.step_name, "conclusion": conclusion, "selected": False}
    if conclusion != "success":
        _error("typed.step_not_successful", f"{step.step_name!r} did not succeed")
    if step.gate_step:
        if gate is None:
            _error("typed.members_invalid", "the selected gate's run is not retained")
        try:
            command_step_result(*gate, step=step.gate_step, argv=step.gate_argv)
        except ReceiptEvidenceStepError as exc:
            raise ReceiptEvidenceTypedError(exc.code, exc.message) from exc
    return {"step": step.step_name, "conclusion": conclusion, "selected": True}


def admit_typed_step(
    step: ReceiptEvidenceTypedStep,
    members: Mapping[str, bytes],
    *,
    run_id: str,
    run_attempt: str,
    head_sha: str,
    target: str,
    job_id: str,
    executing_artifact_ids: frozenset[str],
    pytest_selection: PytestDiscoverySelection | None,
    step_conclusions: tuple[tuple[str, str], ...] = (),
) -> dict[str, object]:
    """Run the step's own validator over its archive members.

    An E6 step has no archive members: its evidence is the provenance owner's
    API job-step conclusion for the reviewed step name.
    """

    if step.evidence == E6_STEP:
        return _admit_step_conclusion(step, members, step_conclusions)
    try:
        if step.evidence == E2_JUNIT:
            if set(members) != {JUNIT_MEMBER}:
                _error("typed.members_invalid", "an E2 step retains one JUnit file")
            if pytest_selection is None:
                _error(
                    "typed.selection_missing",
                    "every E2 step needs its discovery job's collection",
                )
            if step.junit is None or pytest_selection.junit_file != step.junit.file:
                _error("typed.selection_foreign", "collection is another file's")
            selection = verified_pytest_selection(
                pytest_selection,
                run_id=run_id,
                run_attempt=run_attempt,
                head_sha=head_sha,
                target=target,
                executing_job_id=job_id,
                executing_artifact_ids=executing_artifact_ids,
            )
            requirement = JUnitRequirement(
                step.junit.file, step.junit.nodes, step.junit.expected, selection
            )
            return {"junit": junit_counts(members[JUNIT_MEMBER], requirement)}
        if pytest_selection is not None:
            _error("typed.selection_foreign", "only E2 steps take a collection")
        index = members.get(LEDGER_INDEX)
        if index is None or any(
            name != LEDGER_INDEX and not name.startswith(LEDGER_FILES)
            for name in members
        ):
            _error("typed.members_invalid", "a ledger step retains its run only")
        files = {
            name.removeprefix(LEDGER_FILES): content
            for name, content in members.items()
            if name.startswith(LEDGER_FILES)
        }
        if step.evidence == E5_COMMAND:
            command_step_result(index, files, step=step.ledger_step, argv=step.argv)
            return {"command": step.ledger_step}
        if step.evidence == E3_WHEEL:
            result = wheel_smoke_result(
                index,
                files,
                argv=step.argv,
                wheel_identity=step.wheel_identity,
                step=step.ledger_step,
            )
            return {"wheel_identity": result["wheel_identity"]}
        gates = release_gate_result(
            index,
            suite=step.gate_suite,
            gates=tuple(gate for gate, _ in step.gates),
            pins=dict(step.gates),
        )
        return {"gates": list(gates)}
    except (ReceiptEvidenceStepError, ReceiptEvidenceJUnitError) as exc:
        raise ReceiptEvidenceTypedError(exc.code, exc.message) from exc


__all__ = [
    "JUNIT_MEMBER",
    "LEDGER_FILES",
    "LEDGER_INDEX",
    "E6_STEP",
    "TYPED_EVIDENCE",
    "ReceiptEvidenceTypedError",
    "ReceiptEvidenceTypedStep",
    "admit_typed_step",
    "typed_members",
]
