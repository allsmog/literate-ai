"""Produce the signed receipt-root evidence matrix for one finalized candidate.

The chain is content addressed end to end: the finalized candidate R names its
tested-pin binding B; a ``DerivationRun`` signs R with B among its inputs; one
``PlatformRun`` per required cell signs R with that derivation and the cell's
retained check reports; the root ``EvidenceMatrix`` signs R with every cell; one
``EvidenceLocator`` per object is the signed retention claim. The plan produced here
is a proposal: release authority reviews and pins it independently.

The signer is an explicit caller input. Nothing here loads a key, contacts a
provider or writes a current pointer.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.contracts.known_test_failures import KnownTestFailureReport
from literate_ai.contracts.testing import (
    PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND,
    TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE,
    ProjectTestReceiptFinalizedCandidate,
    ProjectTestReceiptPolicy,
    TestedPinBinding,
    require_tested_pin_binding,
)
from literate_ai.security.evidence.dsse import DsseEnvelope
from literate_ai.security.evidence.graph import (
    EvidenceRunRequirement,
    EvidenceVerificationState,
)
from literate_ai.security.evidence.plan import EvidenceVerificationPlan
from literate_ai.security.evidence.records import (
    DSSE_MEDIA_TYPE,
    DerivationRun,
    EvidenceArtifact,
    EvidenceLocator,
    EvidenceMatrix,
    EvidenceRunContext,
    PlatformRun,
)
from literate_ai.security.evidence.retention import (
    CheckedRetainedEvidenceGraph,
    SignedEvidenceRetention,
)
from literate_ai.security.evidence.statements import (
    STATEMENT_MEDIA_TYPE,
    EvidenceStatement,
)
from literate_ai.security.evidence.storage import (
    EvidenceNotFoundError,
    EvidenceStorageError,
    verify_evidence_bytes,
)
from literate_ai.security.evidence.trust import (
    EvidenceTrustPolicy,
    RunEvidenceExpectation,
)

from .evidence_resolution import ConfiguredEvidenceResolver
from .evidence_verification import verify_retained_evidence_graph
from .receipt_evidence_junit import PytestDiscoverySelection
from .receipt_evidence_typed import (
    ReceiptEvidenceTypedError,
    ReceiptEvidenceTypedStep,
    admit_typed_step,
    typed_members,
)

RECEIPT_EVIDENCE_WORKFLOW_SCHEMA = "literate-ai/receipt-evidence-workflow@1"
RECEIPT_EVIDENCE_TARGET_SCHEMA = "literate-ai/receipt-evidence-target@1"
RECEIPT_DERIVATION_JOURNAL_SCHEMA = "literate-ai/receipt-derivation-journal@1"
RECEIPT_CELL_ENVIRONMENT_SCHEMA = "literate-ai/receipt-cell-environment@1"
RECEIPT_EVIDENCE_DERIVE = "derive"
RECEIPT_EVIDENCE_MATRIX = "matrix"
_JSON = "application/json"


class ReceiptEvidenceError(ValueError):
    """A receipt matrix cannot be produced honestly from the supplied inputs."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def _error(code: str, message: str) -> None:
    raise ReceiptEvidenceError(code, message)


def receipt_evidence_workflow(
    repository: str, workflow: str = ".github/workflows/ci.yml"
) -> ContentIdentity:
    """Stable workflow identity a signer rule scopes; refs and SHAs bind elsewhere."""

    return canonical_identity(
        {
            "schema": RECEIPT_EVIDENCE_WORKFLOW_SCHEMA,
            "repository": repository,
            "workflow": workflow,
        }
    )


def receipt_evidence_target(role: str, name: str) -> ContentIdentity:
    """Target identity for the derive run, the matrix or one named cell."""

    if role not in ("derive", "cell", "matrix"):
        raise ValueError("receipt evidence role must be derive, cell or matrix")
    return canonical_identity(
        {"schema": RECEIPT_EVIDENCE_TARGET_SCHEMA, "role": role, "name": name}
    )


def _blob(content: bytes, media_type: str = _JSON) -> BlobRef:
    return BlobRef(
        hashlib.sha256(content).hexdigest(), len(content), media_type=media_type
    )


@dataclass(frozen=True, slots=True)
class ReceiptEvidenceRun:
    """One workflow run's shared context; each node differs only in its target."""

    invocation_id: str
    repository: str
    revision: str
    workflow: ContentIdentity
    started_at: int
    finished_at: int

    def context(self, target: ContentIdentity) -> EvidenceRunContext:
        return EvidenceRunContext(
            self.invocation_id,
            self.repository,
            self.revision,
            self.workflow,
            target,
            self.started_at,
            self.finished_at,
        )


@dataclass(frozen=True, slots=True)
class ReceiptEvidenceCell:
    """One required platform cell and the exact reports its jobs retained."""

    name: str
    environment: Mapping[str, object]
    checks: tuple[tuple, ...]

    def __post_init__(self) -> None:
        EvidenceArtifact(self.name, _blob(b""))
        if not isinstance(self.environment, Mapping):
            raise TypeError("cell environment must be a mapping")
        if not isinstance(self.checks, tuple) or not self.checks:
            _error("receipt_evidence.cell_unchecked", "every cell needs a check")
        names = tuple(item[0] for item in self.checks)
        if names != tuple(sorted(set(names))):
            _error("receipt_evidence.cell_invalid", "check names must be sorted")
        for item in self.checks:
            if len(item) not in (2, 3):
                _error("receipt_evidence.cell_invalid", "check entries")
            name, content = item[0], item[1]
            if not isinstance(content, bytes) or not content:
                _error("receipt_evidence.cell_invalid", "check reports must be bytes")
            EvidenceArtifact(name, _blob(content, *item[2:]))


_NUMBER = re.compile(r"[1-9][0-9]{0,19}\Z")
_SHA = re.compile(r"[0-9a-f]{40}\Z")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_PORTABLE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z")
_TERMINAL_SUCCESS = "success"
RECEIPT_EVIDENCE_COLLECTOR_SCHEMA = "literate-ai/receipt-evidence-collector@1"
RECEIPT_EVIDENCE_COLLECTOR = "receipt-evidence-collector.json"
# The reviewed Make variable and the runner flag that start at test one with no
# progress, receipt or known-failure annotation reuse.
_FRESH_INVOCATIONS = ("PYTHON_TEST_RELEASE_EVIDENCE=1", "--release-evidence")
_MAX_ENTRY_BYTES = 16 * 1024 * 1024
_MAX_ARCHIVE_BYTES = 64 * 1024 * 1024


def _portable(value: object, label: str) -> str:
    if not isinstance(value, str) or not _PORTABLE.fullmatch(value):
        _error("receipt_evidence.manifest_invalid", f"{label} must be portable")
    return value


@dataclass(frozen=True, slots=True)
class ReceiptEvidenceStepRequirement:
    """One reviewed unittest step whose own selection and report are retained.

    ``invocation`` is the exact reviewed command; ``start_directory`` and
    ``pattern`` are its selection. ``authority_identity`` is the runner's head-wide
    pin authority, computed independently by the verifier at the exact head. The
    expected keys and source members come from the step's pre-execution selection
    document, never from its report.
    """

    step: str
    invocation: str
    suite: str
    start_directory: str
    pattern: str
    authority_identity: ContentIdentity
    context_identity: ContentIdentity | None = None
    minimum_passed: int = 1
    # Test-key suffixes that must each appear exactly once and have passed.
    required_passed: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _portable(self.step, "step")
        if not isinstance(self.invocation, str) or not self.invocation:
            _error("receipt_evidence.manifest_invalid", "step invocation required")
        if not any(token in self.invocation for token in _FRESH_INVOCATIONS):
            _error(
                "receipt_evidence.manifest_invalid",
                "a reviewed step must select the runner's fresh release mode",
            )
        for value in (self.suite, self.start_directory, self.pattern):
            if not isinstance(value, str) or not value:
                _error("receipt_evidence.manifest_invalid", "step selection required")
        if self.pattern not in self.invocation:
            _error(
                "receipt_evidence.manifest_invalid",
                "the reviewed invocation must name the step's pattern",
            )
        if not isinstance(self.authority_identity, ContentIdentity) or (
            self.context_identity is not None
            and not isinstance(self.context_identity, ContentIdentity)
        ):
            _error("receipt_evidence.manifest_invalid", "step identities")
        if type(self.minimum_passed) is not int or self.minimum_passed < 1:
            _error("receipt_evidence.manifest_invalid", "minimum passed cases")
        if not isinstance(self.required_passed, tuple) or any(
            not isinstance(item, str) or not item for item in self.required_passed
        ):
            _error("receipt_evidence.manifest_invalid", "required passed cases")

    def to_dict(self) -> dict[str, object]:
        return {
            "step": self.step,
            "invocation": self.invocation,
            "suite": self.suite,
            "start_directory": self.start_directory,
            "pattern": self.pattern,
            "authority": self.authority_identity.uri,
            "context": None
            if self.context_identity is None
            else self.context_identity.uri,
            "minimum_passed": self.minimum_passed,
            **(
                {"required_passed": list(self.required_passed)}
                if self.required_passed
                else {}
            ),
        }


@dataclass(frozen=True, slots=True)
class ReceiptEvidenceJobRequirement:
    """One required job and its complete, closed set of required steps."""

    name: str
    steps: tuple[ReceiptEvidenceStepRequirement, ...]
    target: str = ""
    # E2-E5 requirements of the same job; see ``receipt_evidence_typed``.
    typed: tuple[ReceiptEvidenceTypedStep, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            _error("receipt_evidence.manifest_invalid", "job name required")
        if not isinstance(self.target, str) or not self.target:
            _error("receipt_evidence.manifest_invalid", "job target required")
        if (
            not isinstance(self.steps, tuple)
            or not isinstance(self.typed, tuple)
            or not (self.steps or self.typed)
            or any(
                not isinstance(item, ReceiptEvidenceStepRequirement)
                for item in self.steps
            )
            or any(
                not isinstance(item, ReceiptEvidenceTypedStep) for item in self.typed
            )
        ):
            _error("receipt_evidence.manifest_invalid", "every job requires steps")
        names = tuple(item.step for item in self.steps)
        if names != tuple(sorted(set(names))):
            _error("receipt_evidence.manifest_invalid", "steps unique and sorted")
        typed = tuple(item.step for item in self.typed)
        if typed != tuple(sorted(set(typed))) or set(typed) & set(names):
            _error("receipt_evidence.manifest_invalid", "typed steps unique and sorted")

    def to_dict(self) -> dict[str, object]:
        value = {
            "name": self.name,
            "target": self.target,
            "steps": [item.to_dict() for item in self.steps],
        }
        if self.typed:
            value["typed"] = [item.to_dict() for item in self.typed]
        return value


@dataclass(frozen=True, slots=True)
class ReceiptEvidenceManifest:
    """Independently derived closed requirements for one exact workflow run.

    ``required_jobs`` maps every required cell to the exact jobs, and every job to
    the exact steps, the selected authoritative CI profile requires at this head.
    The caller derives it from that reviewed profile, never from what downloaded.
    """

    repository: str
    run_id: str
    run_attempt: str
    head_sha: str
    workflow_ref: str
    workflow_sha: str
    required_jobs: tuple[tuple[str, tuple[ReceiptEvidenceJobRequirement, ...]], ...]
    started_at: int
    finished_at: int

    def __post_init__(self) -> None:
        for value in (self.run_id, self.run_attempt):
            if not isinstance(value, str) or not _NUMBER.fullmatch(value):
                _error("receipt_evidence.manifest_invalid", "run ids are numeric")
        for value in (self.head_sha, self.workflow_sha):
            if not isinstance(value, str) or not _SHA.fullmatch(value):
                _error("receipt_evidence.manifest_invalid", "SHAs are 40-hex")
        if not isinstance(self.workflow_ref, str) or not self.workflow_ref:
            _error("receipt_evidence.manifest_invalid", "workflow ref is required")
        cells = tuple(name for name, _ in self.required_jobs)
        if not cells or cells != tuple(sorted(set(cells))):
            _error(
                "receipt_evidence.manifest_invalid",
                "required cells must be nonempty, unique and sorted",
            )
        seen: set[str] = set()
        for cell, jobs in self.required_jobs:
            EvidenceArtifact(cell, _blob(b""))
            names = tuple(
                item.name
                for item in jobs
                if isinstance(item, ReceiptEvidenceJobRequirement)
            )
            if (
                not jobs
                or len(names) != len(jobs)
                or names != tuple(sorted(set(names)))
            ):
                _error(
                    "receipt_evidence.manifest_invalid",
                    "every cell requires a nonempty sorted job set",
                )
            if seen & set(names):
                _error(
                    "receipt_evidence.manifest_invalid",
                    "one job cannot satisfy two cells",
                )
            seen.update(names)

    @property
    def run(self) -> ReceiptEvidenceRun:
        return ReceiptEvidenceRun(
            f"gh-{self.run_id}-{self.run_attempt}",
            self.repository,
            self.head_sha,
            receipt_evidence_workflow(self.repository),
            self.started_at,
            self.finished_at,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "repository": self.repository,
            "run_id": self.run_id,
            "run_attempt": self.run_attempt,
            "head_sha": self.head_sha,
            "workflow_ref": self.workflow_ref,
            "workflow_sha": self.workflow_sha,
            "required_jobs": {
                cell: [item.to_dict() for item in jobs]
                for cell, jobs in self.required_jobs
            },
        }


@dataclass(frozen=True, slots=True)
class ReceiptEvidenceJob:
    """One completed job's run coordinates and its exact downloaded artifact archive.

    These fields are what the run's job and artifact listings report; they are
    checked against the manifest and against the archive's own collector document
    and bytes. Constructing one authenticates nothing.
    """

    cell: str
    name: str
    job_id: str
    run_id: str
    run_attempt: str
    head_sha: str
    conclusion: str
    artifact_id: str
    artifact_name: str
    artifact_digest: str
    archive: bytes = field(repr=False)
    # The provenance owner's API job-step conclusions, as (rendered name, conclusion).
    step_conclusions: tuple[tuple[str, str], ...] = ()


def receipt_evidence_collector_document(
    manifest: ReceiptEvidenceManifest,
    job: str,
    e1: Sequence[tuple[str, str, bytes, bytes]],
    typed: Sequence[tuple[str, str, Mapping[str, bytes]]] = (),
) -> dict[str, object]:
    """The collector document one job writes.

    ``e1`` is ``(step, reviewed invocation, report, selection)`` per unittest step;
    ``typed`` is ``(step, evidence, members)`` per E2-E5 step.
    """

    document: dict[str, object] = {
        "schema": RECEIPT_EVIDENCE_COLLECTOR_SCHEMA,
        "repository": manifest.repository,
        "run_id": manifest.run_id,
        "run_attempt": manifest.run_attempt,
        "head_sha": manifest.head_sha,
        "workflow_sha": manifest.workflow_sha,
        "job": job,
        "steps": {
            step: {
                "invocation": invocation,
                "report": f"reports/{step}.json",
                "sha256": hashlib.sha256(report).hexdigest(),
                "selection": f"selections/{step}.json",
                "selection_sha256": hashlib.sha256(selection).hexdigest(),
            }
            for step, invocation, report, selection in e1
        },
    }
    if typed:
        document["typed"] = {
            step: {
                "evidence": evidence,
                "members": {
                    name: hashlib.sha256(content).hexdigest()
                    for name, content in sorted(members.items())
                },
            }
            for step, evidence, members in typed
        }
    return document


def receipt_evidence_collector_archive(
    manifest: ReceiptEvidenceManifest,
    job: str,
    e1: Sequence[tuple[str, str, bytes, bytes]],
    typed: Sequence[tuple[str, str, Mapping[str, bytes]]] = (),
) -> bytes:
    """The deterministic archive a collector step uploads for one job."""

    stream = io.BytesIO()
    stamp = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            zipfile.ZipInfo(RECEIPT_EVIDENCE_COLLECTOR, stamp),
            canonical_json_bytes(
                receipt_evidence_collector_document(manifest, job, e1, typed)
            ),
        )
        for step, _, report, selection in e1:
            archive.writestr(zipfile.ZipInfo(f"reports/{step}.json", stamp), report)
            archive.writestr(
                zipfile.ZipInfo(f"selections/{step}.json", stamp), selection
            )
        for step, _, members in typed:
            for name, content in sorted(members.items()):
                archive.writestr(
                    zipfile.ZipInfo(f"typed/{step}/{name}", stamp), content
                )
    return stream.getvalue()


def _requirement_shapes(requirement, reports, selections, typed):
    e1 = [
        (step.step, step.invocation, reports[step.step], selections[step.step])
        for step in requirement.steps
    ]
    shaped = [
        (step.step, step.evidence, (typed or {}).get(step.step, {}))
        for step in requirement.typed
    ]
    return e1, shaped


def _collector_document(
    manifest: ReceiptEvidenceManifest,
    requirement: ReceiptEvidenceJobRequirement,
    reports: Mapping[str, bytes],
    selections: Mapping[str, bytes],
    typed: Mapping[str, Mapping[str, bytes]] | None = None,
) -> dict[str, object]:
    e1, shaped = _requirement_shapes(requirement, reports, selections, typed)
    return receipt_evidence_collector_document(manifest, requirement.name, e1, shaped)


def receipt_evidence_job_archive(
    manifest: ReceiptEvidenceManifest,
    requirement: ReceiptEvidenceJobRequirement,
    reports: Mapping[str, bytes],
    selections: Mapping[str, bytes],
    typed: Mapping[str, Mapping[str, bytes]] | None = None,
) -> bytes:
    """The deterministic archive for one job from its requirement's steps."""

    e1, shaped = _requirement_shapes(requirement, reports, selections, typed)
    return receipt_evidence_collector_archive(manifest, requirement.name, e1, shaped)


_SELECTION_FIELDS = frozenset(
    {
        "schema",
        "start_directory",
        "pattern",
        "keys",
        "authority",
        "members",
        "complete",
        "pin",
    }
)


def _selection(
    content: bytes, requirement: ReceiptEvidenceStepRequirement
) -> dict[str, object]:
    """Check one pre-execution selection document against the reviewed step."""

    from literate_ai.test_checkpointing import (
        UNITTEST_SELECTION_SCHEMA,
        unittest_selection_pin,
    )

    try:
        value = json.loads(content)
        if not isinstance(value, dict) or set(value) != _SELECTION_FIELDS:
            _error("receipt_evidence.selection_invalid", "selection document")
        keys = value["keys"]
        members = value["members"]
        if (
            value["schema"] != UNITTEST_SELECTION_SCHEMA
            or not isinstance(keys, list)
            or not keys
            or any(not isinstance(key, str) for key in keys)
            or len(set(keys)) != len(keys)
            or not isinstance(members, list)
            or any(not isinstance(item, dict) for item in members)
            or [item.get("test_key") for item in members] != keys
            or any(
                set(item) != {"test_key", "source", "sha256"}
                or any(not isinstance(field, str) for field in item.values())
                for item in members
            )
            or type(value["complete"]) is not bool
        ):
            _error("receipt_evidence.selection_invalid", "selection document")
        pin = ContentIdentity.parse_uri(value["pin"])
        authority = ContentIdentity.parse_uri(value["authority"])
    except ReceiptEvidenceError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError) as exc:
        raise ReceiptEvidenceError(
            "receipt_evidence.selection_invalid", "selection document"
        ) from exc
    if (
        value["start_directory"] != requirement.start_directory
        or value["pattern"] != requirement.pattern
    ):
        _error("receipt_evidence.selection_foreign", "selection is another step's")
    if authority != requirement.authority_identity:
        _error(
            "receipt_evidence.selection_foreign",
            "selection authority is not the head's reviewed authority",
        )
    if not value["complete"]:
        _error(
            "receipt_evidence.selection_incomplete",
            "every selected test's source must be retained",
        )
    if unittest_selection_pin(authority, members, True) != pin:
        _error(
            "receipt_evidence.selection_invalid",
            "selection pin is not the runner's pin over its source members",
        )
    return {"keys": tuple(keys), "pin": pin}


def _archive_entries(archive: bytes) -> dict[str, bytes]:
    if not isinstance(archive, bytes) or not 1 <= len(archive) <= _MAX_ARCHIVE_BYTES:
        _error("receipt_evidence.archive_invalid", "archive bytes are invalid")
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            members = bundle.infolist()
            if len(members) > 1024:
                _error("receipt_evidence.archive_invalid", "too many entries")
            entries: dict[str, bytes] = {}
            total = 0
            for member in members:
                if member.is_dir() or member.filename in entries:
                    _error("receipt_evidence.archive_invalid", "archive entries")
                if member.file_size > _MAX_ENTRY_BYTES:
                    _error("receipt_evidence.archive_invalid", "entry too large")
                total += member.file_size
                if total > _MAX_ARCHIVE_BYTES:
                    _error("receipt_evidence.archive_invalid", "archive too large")
                entries[member.filename] = bundle.read(member)
    except (zipfile.BadZipFile, OSError, ValueError, EOFError) as exc:
        if isinstance(exc, ReceiptEvidenceError):
            raise
        raise ReceiptEvidenceError(
            "receipt_evidence.archive_invalid", "artifact is not a valid archive"
        ) from exc
    return entries


def _report_counts(
    content: bytes,
    requirement: ReceiptEvidenceStepRequirement,
    selection: Mapping[str, object],
) -> dict[str, int]:
    try:
        report = KnownTestFailureReport.from_dict(json.loads(content))
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise ReceiptEvidenceError(
            "receipt_evidence.report_invalid", "report is not a test report"
        ) from exc
    if (
        report.suite != requirement.suite
        or report.pin_identity != selection["pin"]
        or report.context_identity != requirement.context_identity
    ):
        _error(
            "receipt_evidence.report_foreign",
            "report suite, pin or context is not the reviewed step's",
        )
    summary = report.summary
    if (
        not report.passing
        or summary.passed < requirement.minimum_passed
        or summary.known_failed
        or summary.executed < summary.passed
    ):
        _error(
            "receipt_evidence.report_not_passing",
            "a report must execute and pass actual cases without known failures",
        )
    # A repair or resumed report (release_evidence false) can count reused passes
    # as executed; only the fresh release mode attests actual cases ran now.
    if report.release_evidence is not True:
        _error(
            "receipt_evidence.report_not_fresh",
            "only a fresh release-evidence report can back a platform run",
        )
    if (
        summary.executed != summary.passed
        or summary.selected != summary.passed + summary.skipped
    ):
        _error(
            "receipt_evidence.report_not_fresh",
            "every selected case must be freshly executed and passed or skipped",
        )
    if tuple(item.test_key for item in report.outcomes) != selection["keys"]:
        _error(
            "receipt_evidence.report_selection_mismatch",
            "report outcomes are not exactly the pre-execution selection, in order",
        )
    for case in requirement.required_passed:
        statuses = [
            str(item.status) for item in report.outcomes if item.test_key.endswith(case)
        ]
        if statuses != ["passed"]:
            _error(
                "receipt_evidence.required_case_missing",
                f"required case {case} did not pass exactly once",
            )
    # Skips are preserved as counts and never counted as passes.
    return {
        "selected": summary.selected,
        "executed": summary.executed,
        "passed": summary.passed,
        "skipped": summary.skipped,
    }


@dataclass(frozen=True, slots=True)
class ReceiptEvidenceSelection:
    """One step's pre-execution selection from its own discovery job and artifact.

    The discovery job runs before, and separately from, the job that executes the
    tests, on the same reviewed job target. ``archive`` is the discovery artifact as
    downloaded, whose SHA-256 is the listed ``artifact_digest``; ``member_digest`` is
    the separate SHA-256 of the selection member inside it. One archive may carry
    several steps' members only under one artifact id with identical bytes.
    """

    job: str
    step: str
    discovery_job_id: str
    discovery_job_name: str
    run_id: str
    run_attempt: str
    head_sha: str
    target: str
    artifact_id: str
    artifact_name: str
    artifact_digest: str
    member_digest: str
    archive: bytes = field(repr=False)

    @property
    def member_name(self) -> str:
        return f"selections/{self.step}.json"

    @property
    def content(self) -> bytes:
        entries = _archive_entries(self.archive)
        content = entries.get(self.member_name)
        if content is None:
            _error(
                "receipt_evidence.selection_member_missing",
                "the discovery artifact holds no selection for this step",
            )
        return content

    def provenance(self) -> dict[str, str]:
        return {
            "discovery_job_id": self.discovery_job_id,
            "discovery_job_name": self.discovery_job_name,
            "target": self.target,
            "artifact_id": self.artifact_id,
            "artifact_name": self.artifact_name,
            "artifact_digest": self.artifact_digest,
            "member": self.member_name,
            "member_digest": self.member_digest,
        }


def _verify_selection_sources(selection: Mapping[str, object], source_root) -> None:
    """Recompute every source member's SHA-256 from the verifier's head checkout.

    The repository fixes LF line endings, so a path-labelled source has the same
    bytes on every platform. A member without a repository path label cannot be
    checked here and refuses.
    """

    from pathlib import Path, PurePosixPath

    root = Path(source_root).resolve()
    cache: dict[str, str] = {}
    for member in selection["members"]:
        label = member["source"]
        relative = PurePosixPath(label)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or not label.endswith(".py")
        ):
            _error(
                "receipt_evidence.selection_source_unverifiable",
                "selection source is not a repository path",
            )
        if label not in cache:
            path = root.joinpath(*relative.parts)
            try:
                if path.is_symlink() or not path.is_file():
                    raise OSError(label)
                cache[label] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError as exc:
                raise ReceiptEvidenceError(
                    "receipt_evidence.selection_source_unverifiable",
                    "selection source is absent at the head",
                ) from exc
        if cache[label] != member["sha256"]:
            _error(
                "receipt_evidence.selection_source_mismatch",
                "selection source bytes are not the head's",
            )


def _independent_selection(
    manifest: ReceiptEvidenceManifest,
    job: ReceiptEvidenceJob,
    step: ReceiptEvidenceStepRequirement,
    selection: ReceiptEvidenceSelection | None,
    source_root,
    target: str,
) -> dict[str, object]:
    if selection is None:
        _error(
            "receipt_evidence.selection_missing",
            "every step needs its independently discovered selection",
        )
    if (
        selection.run_id != manifest.run_id
        or selection.run_attempt != manifest.run_attempt
        or selection.head_sha != manifest.head_sha
    ):
        _error(
            "receipt_evidence.selection_foreign",
            "selection was discovered in another run, attempt or head",
        )
    if selection.discovery_job_id == job.job_id or not _NUMBER.fullmatch(
        selection.discovery_job_id
    ):
        _error(
            "receipt_evidence.selection_not_independent",
            "the executing job cannot supply its own selection",
        )
    if selection.target != target:
        _error(
            "receipt_evidence.selection_target_mismatch",
            "selection was discovered on another job target",
        )
    for digest in (selection.artifact_digest, selection.member_digest):
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            _error("receipt_evidence.selection_digest_invalid", "digest format")
    if not isinstance(selection.archive, bytes) or (
        "sha256:" + hashlib.sha256(selection.archive).hexdigest()
        != selection.artifact_digest
    ):
        _error(
            "receipt_evidence.selection_digest_mismatch",
            "downloaded discovery archive is not the listed artifact",
        )
    content = selection.content
    if "sha256:" + hashlib.sha256(content).hexdigest() != selection.member_digest:
        _error(
            "receipt_evidence.selection_digest_mismatch",
            "selection member is not the recorded member digest",
        )
    value = _selection(content, step)
    _verify_selection_sources(json.loads(content), source_root)
    return value


def _admit_job(
    manifest: ReceiptEvidenceManifest,
    requirement: ReceiptEvidenceJobRequirement,
    job: ReceiptEvidenceJob,
    selections_by_step: Mapping[str, ReceiptEvidenceSelection],
    source_root,
    pytest_by_step: Mapping[str, PytestDiscoverySelection] | None = None,
    executing_artifact_ids: frozenset[str] = frozenset(),
) -> tuple[dict[str, object], list[tuple[str, bytes]]]:
    if (
        job.run_id != manifest.run_id
        or job.run_attempt != manifest.run_attempt
        or job.head_sha != manifest.head_sha
    ):
        _error(
            "receipt_evidence.job_foreign",
            "job belongs to another run, attempt or head",
        )
    if job.conclusion != _TERMINAL_SUCCESS:
        _error(
            "receipt_evidence.job_not_successful",
            "skipped, cancelled, timed-out or incomplete jobs do not pass",
        )
    if not _NUMBER.fullmatch(job.job_id) or not _NUMBER.fullmatch(job.artifact_id):
        _error("receipt_evidence.job_invalid", "job and artifact ids")
    _portable(job.artifact_name, "artifact name")
    if not isinstance(job.artifact_digest, str) or not _DIGEST.fullmatch(
        job.artifact_digest
    ):
        _error("receipt_evidence.archive_digest_invalid", "artifact digest format")
    if not isinstance(job.archive, bytes) or (
        "sha256:" + hashlib.sha256(job.archive).hexdigest() != job.artifact_digest
    ):
        _error(
            "receipt_evidence.archive_digest_mismatch",
            "downloaded archive bytes are not the listed artifact",
        )
    entries = _archive_entries(job.archive)
    typed = {step.step: typed_members(step, entries) for step in requirement.typed}
    expected_names = (
        {RECEIPT_EVIDENCE_COLLECTOR}
        | {f"reports/{step.step}.json" for step in requirement.steps}
        | {f"selections/{step.step}.json" for step in requirement.steps}
        | {
            f"typed/{step}/{name}"
            for step, members in typed.items()
            for name in members
        }
    )
    from .receipt_evidence_typed import E6_STEP

    if set(entries) != expected_names or any(
        not members
        for step in requirement.typed
        if step.evidence != E6_STEP
        for members in (typed[step.step],)
    ):
        _error(
            "receipt_evidence.step_set_mismatch",
            "archive must hold exactly the collector and every required step report",
        )
    collector_bytes = entries[RECEIPT_EVIDENCE_COLLECTOR]
    try:
        collector = json.loads(collector_bytes)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ReceiptEvidenceError(
            "receipt_evidence.collector_invalid", "collector is not JSON"
        ) from exc
    reports = {
        step.step: entries[f"reports/{step.step}.json"] for step in requirement.steps
    }
    selections = {
        step.step: entries[f"selections/{step.step}.json"] for step in requirement.steps
    }
    if collector != _collector_document(
        manifest, requirement, reports, selections, typed
    ):
        _error(
            "receipt_evidence.collector_mismatch",
            "collector does not bind this run, job, step invocations and reports",
        )
    digests = [hashlib.sha256(content).hexdigest() for content in reports.values()]
    if len(set(digests)) != len(digests):
        _error(
            "receipt_evidence.report_overwritten",
            "two steps retained the same report bytes",
        )
    for step in requirement.steps:
        independent = selections_by_step.get(step.step)
        if independent is not None and (selections[step.step] != independent.content):
            _error(
                "receipt_evidence.selection_mismatch",
                "the job ran a selection other than the independently discovered one",
            )
    counts = {
        step.step: _report_counts(
            reports[step.step],
            step,
            _independent_selection(
                manifest,
                job,
                step,
                selections_by_step.get(step.step),
                source_root,
                requirement.target,
            ),
        )
        for step in requirement.steps
    }
    pytest_by_step = pytest_by_step or {}
    typed_results = {}
    for step in requirement.typed:
        try:
            typed_results[step.step] = admit_typed_step(
                step,
                typed[step.step],
                run_id=manifest.run_id,
                run_attempt=manifest.run_attempt,
                head_sha=manifest.head_sha,
                target=requirement.target,
                job_id=job.job_id,
                executing_artifact_ids=executing_artifact_ids,
                pytest_selection=pytest_by_step.get(step.step),
                step_conclusions=job.step_conclusions,
            )
        except ReceiptEvidenceTypedError as exc:
            raise ReceiptEvidenceError(exc.code, exc.message) from exc
    discovery = []
    for step in requirement.steps:
        independent = selections_by_step[step.step]
        discovery.append(
            (
                f"{job.job_id}-{step.step}-discovery-archive",
                independent.archive,
                "application/zip",
            )
        )
    checks = (
        [(f"{job.job_id}-collector", collector_bytes)]
        + discovery
        + [(f"{job.job_id}-{step}", content) for step, content in reports.items()]
        + [
            (f"{job.job_id}-{step}-selection", content)
            for step, content in selections.items()
        ]
        + [
            # Member names are listed, in this order, in the cell coordinates;
            # empty members (an empty stderr) are bound by the collector digests.
            (f"{job.job_id}-{step}-typed-{number}", content)
            for step, members in sorted(typed.items())
            for number, (_, content) in enumerate(sorted(members.items()))
            if content
        ]
        + [
            (
                f"{job.job_id}-{step}-pytest-discovery-archive",
                pytest_by_step[step].archive,
                "application/zip",
            )
            for step in sorted(pytest_by_step)
        ]
    )
    coordinates = {
        "name": job.name,
        "job_id": job.job_id,
        "artifact_id": job.artifact_id,
        "artifact_name": job.artifact_name,
        "artifact_digest": job.artifact_digest,
        "target": requirement.target,
        "counts": counts,
        "discovery": {
            step.step: selections_by_step[step.step].provenance()
            for step in requirement.steps
        },
    }
    if requirement.typed:
        coordinates["typed"] = typed_results
        coordinates["typed_members"] = {
            step: sorted(members) for step, members in sorted(typed.items())
        }
        coordinates["pytest_discovery"] = {
            step: selection.provenance()
            for step, selection in sorted(pytest_by_step.items())
        }
    return coordinates, checks


def receipt_evidence_cells(
    manifest: ReceiptEvidenceManifest,
    jobs: tuple[ReceiptEvidenceJob, ...],
    *,
    selections: tuple[ReceiptEvidenceSelection, ...],
    source_root,
    pytest_selections: tuple[PytestDiscoverySelection, ...] = (),
) -> tuple[ReceiptEvidenceCell, ...]:
    """Admit exactly the manifest's required jobs and steps; anything else refuses."""

    if not isinstance(manifest, ReceiptEvidenceManifest):
        raise TypeError("manifest must be a ReceiptEvidenceManifest")
    if not isinstance(jobs, tuple) or any(
        not isinstance(item, ReceiptEvidenceJob) for item in jobs
    ):
        raise TypeError("jobs must be ReceiptEvidenceJob values")
    required = {
        (cell, item.name): item
        for cell, requirements in manifest.required_jobs
        for item in requirements
    }
    observed = [(item.cell, item.name) for item in jobs]
    if len(set(observed)) != len(observed):
        _error("receipt_evidence.job_duplicate", "a required job appears twice")
    if set(observed) != set(required):
        _error(
            "receipt_evidence.job_set_mismatch",
            "jobs must be exactly the manifest's required jobs",
        )
    for values in (
        [item.artifact_id for item in jobs],
        [item.job_id for item in jobs],
        [item.artifact_digest for item in jobs],
    ):
        if len(set(values)) != len(values):
            _error("receipt_evidence.artifact_duplicate", "one artifact for two jobs")
    if not isinstance(selections, tuple) or any(
        not isinstance(item, ReceiptEvidenceSelection) for item in selections
    ):
        raise TypeError("selections must be ReceiptEvidenceSelection values")
    archives: dict[str, tuple[str, str, str]] = {}
    owners: dict[str, str] = {}
    executing = {item.artifact_id for item in jobs}
    for item in selections:
        bound = (item.artifact_digest, item.discovery_job_id, item.target)
        if (
            archives.setdefault(item.artifact_id, bound) != bound
            or owners.setdefault(item.artifact_digest, item.artifact_id)
            != item.artifact_id
        ):
            _error(
                "receipt_evidence.selection_artifact_conflict",
                "one discovery artifact id names different archives",
            )
        if item.artifact_id in executing:
            _error(
                "receipt_evidence.selection_not_independent",
                "a discovery artifact cannot be an executing job's artifact",
            )
    by_job: dict[str, dict[str, ReceiptEvidenceSelection]] = {}
    for item in selections:
        if item.step in by_job.setdefault(item.job, {}):
            _error("receipt_evidence.selection_duplicate", "one step, two selections")
        by_job[item.job][item.step] = item
    expected_steps = {
        (requirement.name, step.step)
        for _, requirements in manifest.required_jobs
        for requirement in requirements
        for step in requirement.steps
    }
    if {(item.job, item.step) for item in selections} != expected_steps:
        _error(
            "receipt_evidence.selection_set_mismatch",
            "selections must be exactly the required steps",
        )
    if not isinstance(pytest_selections, tuple) or any(
        not isinstance(item, PytestDiscoverySelection) for item in pytest_selections
    ):
        raise TypeError("pytest_selections must be PytestDiscoverySelection values")
    pytest_by_job: dict[str, dict[str, PytestDiscoverySelection]] = {}
    for item in pytest_selections:
        if item.step in pytest_by_job.setdefault(item.job, {}):
            _error("receipt_evidence.selection_duplicate", "one step, two selections")
        if item.artifact_id in executing:
            _error(
                "receipt_evidence.selection_not_independent",
                "a discovery artifact cannot be an executing job's artifact",
            )
        pytest_by_job[item.job][item.step] = item
    junit_steps = {
        (requirement.name, step.step)
        for _, requirements in manifest.required_jobs
        for requirement in requirements
        for step in requirement.typed
        if step.junit is not None
    }
    if {(item.job, item.step) for item in pytest_selections} != junit_steps:
        _error(
            "receipt_evidence.selection_set_mismatch",
            "pytest collections must be exactly the required JUnit steps",
        )
    cells = []
    for cell, _requirements in manifest.required_jobs:
        environment: dict[str, object] = {"manifest": manifest.to_dict(), "jobs": []}
        checks: list[tuple[str, bytes]] = []
        for job in sorted(
            (item for item in jobs if item.cell == cell), key=lambda item: item.name
        ):
            coordinates, job_checks = _admit_job(
                manifest,
                required[(cell, job.name)],
                job,
                by_job.get(job.name, {}),
                source_root,
                pytest_by_job.get(job.name, {}),
                frozenset(executing),
            )
            environment["jobs"].append(coordinates)
            checks.extend(job_checks)
        cells.append(ReceiptEvidenceCell(cell, environment, tuple(sorted(checks))))
    return tuple(cells)


@dataclass(frozen=True, slots=True)
class PreparedReceiptEvidence:
    """Signed, self-consistent bytes; not trusted until independently verified."""

    plan: EvidenceVerificationPlan
    objects: tuple[tuple[BlobRef, bytes], ...] = field(repr=False)
    retention: tuple[SignedEvidenceRetention, ...] = field(repr=False)
    store_id: str

    @property
    def root(self) -> BlobRef:
        return self.plan.root

    def content(self, reference: BlobRef) -> bytes:
        for item, content in self.objects:
            if item == reference:
                return content
        raise EvidenceNotFoundError()


class _StagingEvidenceStore:
    """Prepared bytes only; staging availability is not retention."""

    def __init__(self, objects: tuple[tuple[BlobRef, bytes], ...]) -> None:
        self._objects = {reference.identity: content for reference, content in objects}

    def get_bytes(self, reference: BlobRef) -> bytes:
        content = self._objects.get(reference.identity)
        if content is None:
            raise EvidenceNotFoundError()
        return verify_evidence_bytes(reference, content)

    def put_bytes(self, content: bytes, *, media_type: str) -> BlobRef:
        raise EvidenceStorageError("evidence.storage.read-only")


def _sign(signer, record) -> bytes:
    envelope = signer.sign(STATEMENT_MEDIA_TYPE, EvidenceStatement(record).to_bytes())
    if not isinstance(envelope, DsseEnvelope):
        raise TypeError("signer must return a DSSE envelope")
    return envelope.to_bytes()


def _expectation(record, context: EvidenceRunContext) -> RunEvidenceExpectation:
    return RunEvidenceExpectation(
        record.SCHEMA,
        record.subject,
        context.invocation_id,
        context.repository,
        context.revision,
        context.workflow,
        context.target,
        context.started_at,
        context.finished_at,
        record.required_cells if isinstance(record, EvidenceMatrix) else (),
    )


def prepare_receipt_evidence_matrix(
    candidate: ProjectTestReceiptFinalizedCandidate,
    *,
    project_authority: ContentIdentity,
    receipt_policy: ProjectTestReceiptPolicy,
    manifest: ReceiptEvidenceManifest,
    jobs: tuple[ReceiptEvidenceJob, ...],
    selections: tuple[ReceiptEvidenceSelection, ...],
    source_root,
    signer,
    store_id: str,
    retained_until: int,
    binding: TestedPinBinding | None = None,
    root_candidates: tuple[ProjectTestReceiptFinalizedCandidate, ...] = (),
    root_bindings: tuple[TestedPinBinding, ...] = (),
    conformance_handoff: bytes | None = None,
    pytest_selections: tuple[PytestDiscoverySelection, ...] = (),
    revocation_floor: object | None = None,
) -> PreparedReceiptEvidence:
    """Build and sign the complete receipt-root graph and its retention claims.

    ``revocation_floor`` (D53) is the newest revocations version the producer
    observed; it is signed inside the matrix predicate. A trust policy that sets
    ``revocation_floor`` refuses a matrix without one.

    Cells come only from the closed manifest: every required job of the exact run,
    attempt and head, each with passing reports of actual executed cases. Durable
    trust is the caller's pinned signing key; nothing here is OIDC-origin proof.

    A receipt that names a tested-pin binding must be accompanied by that exact
    binding, which becomes a signed derivation input. Several roots also carry each
    root candidate and root binding so a consumer can recompute the aggregate.
    """

    if not isinstance(candidate, ProjectTestReceiptFinalizedCandidate):
        raise TypeError("candidate must be a finalized project test receipt")
    if not isinstance(receipt_policy, ProjectTestReceiptPolicy):
        raise TypeError("receipt_policy must be a ProjectTestReceiptPolicy")
    cells = receipt_evidence_cells(
        manifest,
        jobs,
        selections=selections,
        source_root=source_root,
        pytest_selections=pytest_selections,
    )
    run = manifest.run
    names = tuple(item.name for item in cells)
    receipt = candidate.receipt
    evidence = {item.kind: item.identity for item in receipt.evidence}
    named = evidence.get(PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND)
    if (named is None) != (binding is None):
        _error(
            "receipt_evidence.binding_mismatch",
            "the binding document must accompany exactly a receipt that names one",
        )
    if binding is not None:
        try:
            require_tested_pin_binding(
                receipt,
                binding,
                subject_correspondence=binding.subject_correspondence,
                aggregate_receipt_identity=receipt.subject_identity,
            )
        except ValueError as exc:
            raise ReceiptEvidenceError(
                "receipt_evidence.binding_mismatch", str(exc)
            ) from exc
    if len(root_candidates) != len(root_bindings) or (
        root_candidates and len(candidate.component_lock_identities) < 2
    ):
        _error(
            "receipt_evidence.roots_invalid",
            "root candidates and bindings accompany only a multi-root receipt",
        )
    for root, root_binding in zip(root_candidates, root_bindings, strict=True):
        root_evidence = {item.kind: item.identity for item in root.receipt.evidence}
        if (
            root_evidence.get(PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND)
            != root_binding.identity
        ):
            _error(
                "receipt_evidence.roots_invalid",
                "root binding is not the one its root receipt names",
            )

    objects: dict[str, tuple[BlobRef, bytes]] = {}

    def add(content: bytes, media_type: str = _JSON) -> BlobRef:
        reference = _blob(content, media_type)
        objects[reference.identity] = (reference, content)
        return reference

    subject = add(canonical_json_bytes(candidate.to_dict()) + b"\n")
    inputs = [("receipt-policy", add(canonical_json_bytes(receipt_policy.to_dict())))]
    if binding is not None:
        inputs.append(
            ("tested-pin-binding", add(canonical_json_bytes(binding.to_dict())))
        )
    conformance = (
        binding is not None
        and binding.subject_correspondence
        == TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE
    )
    if (conformance_handoff is not None) != conformance:
        _error(
            "receipt_evidence.binding_mismatch",
            "the conformance handoff accompanies exactly a conformance binding",
        )
    if conformance_handoff is not None:
        from .tested_pin_binding_handoff import SampleConformanceHandoff

        try:
            handoff = SampleConformanceHandoff.from_bytes(
                conformance_handoff, candidate
            )
        except ValueError as exc:
            raise ReceiptEvidenceError(
                "receipt_evidence.binding_mismatch", str(exc)
            ) from exc
        if handoff.binding != binding:
            _error(
                "receipt_evidence.binding_mismatch",
                "the conformance handoff carries another binding",
            )
        inputs.append(("conformance-handoff", add(conformance_handoff)))
    ordered_roots = sorted(
        zip(root_candidates, root_bindings, strict=True),
        key=lambda item: item[0].identity.uri,
    )
    for index, (root, root_binding) in enumerate(ordered_roots, start=1):
        inputs.append(
            (
                f"root-binding-{index:04d}",
                add(canonical_json_bytes(root_binding.to_dict())),
            )
        )
        inputs.append(
            (f"root-candidate-{index:04d}", add(canonical_json_bytes(root.to_dict())))
        )
    journal = add(
        canonical_json_bytes(
            {
                "schema": RECEIPT_DERIVATION_JOURNAL_SCHEMA,
                "candidate": candidate.identity.uri,
                "tested_pin_binding": None if named is None else named.uri,
                "roots": len(ordered_roots),
            }
        )
    )
    derivation_context = run.context(
        receipt_evidence_target("derive", RECEIPT_EVIDENCE_DERIVE)
    )
    derivation = DerivationRun(
        derivation_context,
        subject,
        tuple(EvidenceArtifact(name, ref) for name, ref in sorted(inputs)),
        journal,
        "passed",
    )
    derivation_ref = add(_sign(signer, derivation), DSSE_MEDIA_TYPE)
    requirements = [
        EvidenceRunRequirement(
            derivation_ref,
            _expectation(derivation, derivation_context),
            (),
            tuple(
                sorted(
                    [("subject", subject), ("journal", journal)]
                    + [("input/" + name, ref) for name, ref in inputs]
                )
            ),
        )
    ]
    matrix_cells = []
    for cell in cells:
        context = run.context(receipt_evidence_target("cell", cell.name))
        environment = add(
            canonical_json_bytes(
                {
                    "schema": RECEIPT_CELL_ENVIRONMENT_SCHEMA,
                    "cell": cell.name,
                    "environment": dict(cell.environment),
                }
            )
        )
        checks = tuple(
            EvidenceArtifact(item[0], add(item[1], *item[2:])) for item in cell.checks
        )
        record = PlatformRun(
            context, subject, derivation_ref, environment, checks, "passed"
        )
        reference = add(_sign(signer, record), DSSE_MEDIA_TYPE)
        requirements.append(
            EvidenceRunRequirement(
                reference,
                _expectation(record, context),
                (EvidenceArtifact("derivation", derivation_ref),),
                tuple(
                    sorted(
                        [("subject", subject), ("environment", environment)]
                        + [("check/" + item.name, item.blob) for item in checks]
                    )
                ),
            )
        )
        matrix_cells.append(EvidenceArtifact(cell.name, reference))
    matrix_context = run.context(
        receipt_evidence_target("matrix", RECEIPT_EVIDENCE_MATRIX)
    )
    if revocation_floor is not None:
        _error(
            "receipt_evidence.revocation_floor",
            "this tree's evidence matrix has no revocation-floor field",
        )
    matrix = EvidenceMatrix(matrix_context, subject, names, tuple(matrix_cells))
    root = add(_sign(signer, matrix), DSSE_MEDIA_TYPE)
    requirements.append(
        EvidenceRunRequirement(
            root,
            _expectation(matrix, matrix_context),
            tuple(matrix_cells),
            (("subject", subject),),
        )
    )
    plan = EvidenceVerificationPlan(
        project_authority,
        root,
        tuple(sorted(requirements, key=lambda item: item.envelope.identity)),
    )
    retention = tuple(
        SignedEvidenceRetention(
            locator,
            _sign(signer, locator),
        )
        for locator in (
            EvidenceLocator(store_id, reference, retained_until)
            for reference, _ in (objects[key] for key in sorted(objects))
        )
    )
    return PreparedReceiptEvidence(
        plan, tuple(objects[key] for key in sorted(objects)), retention, store_id
    )


def verify_prepared_receipt_evidence(
    prepared: PreparedReceiptEvidence,
    *,
    policy: EvidenceTrustPolicy,
    current_state: Callable[[], EvidenceVerificationState],
) -> CheckedRetainedEvidenceGraph:
    """Producer self-verification over staged bytes with the real graph owner."""

    if not isinstance(prepared, PreparedReceiptEvidence):
        raise TypeError("prepared must be PreparedReceiptEvidence")
    return verify_retained_evidence_graph(
        prepared.plan.root,
        requirements=prepared.plan.requirements,
        resolver=ConfiguredEvidenceResolver(
            {prepared.store_id: _StagingEvidenceStore(prepared.objects)}
        ),
        retention=prepared.retention,
        policy=policy,
        current_state=current_state,
    )


def retain_prepared_receipt_evidence(prepared: PreparedReceiptEvidence, store) -> None:
    """Write every object with readback; no index or current pointer is written."""

    if not isinstance(prepared, PreparedReceiptEvidence):
        raise TypeError("prepared must be PreparedReceiptEvidence")
    for reference, content in prepared.objects:
        if store.put_bytes(content, media_type=reference.media_type) != reference:
            raise EvidenceStorageError("evidence.storage.publication-mismatch")
        verify_evidence_bytes(reference, store.get_bytes(reference))


def receipt_evidence_plan_bytes(prepared: PreparedReceiptEvidence) -> bytes:
    """Canonical proposed plan bytes for independent review and pinning."""

    return canonical_json_bytes(prepared.plan.to_dict()) + b"\n"


__all__ = [
    "RECEIPT_CELL_ENVIRONMENT_SCHEMA",
    "RECEIPT_DERIVATION_JOURNAL_SCHEMA",
    "RECEIPT_EVIDENCE_TARGET_SCHEMA",
    "RECEIPT_EVIDENCE_WORKFLOW_SCHEMA",
    "PreparedReceiptEvidence",
    "ReceiptEvidenceCell",
    "ReceiptEvidenceError",
    "RECEIPT_EVIDENCE_COLLECTOR",
    "RECEIPT_EVIDENCE_COLLECTOR_SCHEMA",
    "ReceiptEvidenceJob",
    "ReceiptEvidenceJobRequirement",
    "ReceiptEvidenceManifest",
    "ReceiptEvidenceStepRequirement",
    "ReceiptEvidenceRun",
    "ReceiptEvidenceSelection",
    "prepare_receipt_evidence_matrix",
    "receipt_evidence_cells",
    "receipt_evidence_job_archive",
    "receipt_evidence_plan_bytes",
    "receipt_evidence_target",
    "receipt_evidence_workflow",
    "retain_prepared_receipt_evidence",
    "verify_prepared_receipt_evidence",
]
