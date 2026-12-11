"""Shared constants, failure types, redaction, and candidate rejection helpers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from collections.abc import (
    Mapping,
    Sequence,
)
from datetime import (
    UTC,
    datetime,
)
from pathlib import Path
from typing import Any

from literate_ai.adapters.builders import BuildError
from literate_ai.adapters.dependencies import DependencyObservationError
from literate_ai.adapters.lifecycle import HostArtifactExecutionError
from literate_ai.adapters.models import CodingCliError
from literate_ai.adapters.project_validation import (
    ProjectValidationError,
    validated_project_authority_identity,
)
from literate_ai.adapters.specifications import LoadedSpecification
from literate_ai.application import (
    GenerationFailure,
    GenerationStatus,
)
from literate_ai.contracts import (
    Capability,
    CapabilityRequirement,
    ComponentCoordinate,
    ComponentDefinition,
    ContentIdentity,
    ContentReference,
    DependencyKind,
    Entrypoint,
    FlavorSlot,
    SpecificationArtifact,
    SpecificationRequirement,
    SpecificationScenario,
    SpecificationSet,
    canonical_identity,
    canonical_json_bytes,
    rebuild_project_authority_identity,
)
from literate_ai.diagnostics import redact_secrets
from literate_ai.generated_tests import GENERATED_TEST_SUITE_PATH


def _facade_attr(name: str, default: Any) -> Any:
    """Resolve *name* through the compatibility facade when loaded."""

    facade = sys.modules.get("tests.conformance.support.sample_runner")
    if facade is not None and hasattr(facade, name):
        return getattr(facade, name)
    return default


SAMPLE_SCHEMA = "literate-ai/conformance-sample@5"


SAMPLE_HARNESS_DIRECTORY = "_harness"


EXECUTION_CONTRACT_SCHEMA = "literate-ai/sample-execution-interface@3"


EXECUTION_ORACLE_SCHEMA = "literate-ai/sample-execution-oracle@1"


REPORT_SCHEMA = "literate-ai/conformance-report@7"


STANDARD_SAMPLE_EXECUTION_REPORT_SCHEMA = (
    "literate-ai/standard-sample-execution-report@1"
)


DURABLE_SPLIT_SERVICE_EXECUTION_REPORT_SCHEMA = (
    "literate-ai/durable-split-service-execution@1"
)


FIXED_TIME = datetime(2026, 1, 1, tzinfo=UTC)


_EXPECTED_LIFECYCLE_STEPS = (
    "validate",
    "classify",
    "authorize-build",
    "build",
    "resolve-dependencies",
    "test-generated",
    "verify-independent",
    "prepare-tree",
    "commit-tree",
)


_SAMPLE_PLANNER_ENDPOINT_ID = "sample-deterministic-spec-planner"


_MAX_GENERATED_CANDIDATE_ATTEMPTS = 3


_RETRYABLE_MODEL_STAGE_CONTRACT_FAILURE_CODES = frozenset(
    {
        "coding_cli.generated_cpp_bazel_output_collision",
        "coding_cli.generated_cpp_bazel_hdrs_unsupported",
        "coding_cli.generated_cpp_bazel_workspace_include_unsupported",
        "coding_cli.generated_javascript_bundle_module_missing",
        "coding_cli.generated_rust_bazel_crate_root_ambiguous",
        "generated_tests.acceptance_signature_missing",
        "generated_tests.duplicate_arguments",
        "generated_tests.expected_result_shape_mismatch",
    }
)


# A rejected candidate carries a bounded, redacted tail of its build or test
# diagnostic so evidence and the next attempt's repair feedback show the actual
# error (CANDIDATE-DIAG-001). Builders already bound their output to ~4000 bytes.
_CANDIDATE_DIAGNOSTIC_EXCERPT_BYTES = 4096


_BUILDER_DETAIL_BYTES = 4000


# Directory part of an absolute POSIX, drive-letter, or UNC host path, also when
# glued to a compiler flag (`-I/opt/x`, `/Fo:C:\x`); the basename stays so
# `.../source/main.cpp:12: error` reads as `<host-path>/main.cpp:12: error`.
# Directories left under an exact `<host-path>` root (`/tmp` on Linux) collapse too.
_ABSOLUTE_HOST_PATH_DIRECTORY = re.compile(
    r"(?:(?<![\w.~:/\\>-])|(?<=-[IiLFo])|(?<=/F[eoa]:))"
    r"(?:\\\\[^\s\\/]+[\\/]|[A-Za-z]:[\\/]|/|<host-path>[\\/])"
    r"(?:[^\s:'\"\\/<>|]+[\\/])+"
)


_FILE_URL = re.compile(r"file://[^\s'\"<>]*")


def _host_path_roots() -> tuple[tuple[str, str], ...]:
    """Exact host roots, longest first; they may contain spaces a regex cannot see."""

    roots: dict[str, str] = {}
    for value, label in (
        (str(Path(__file__).resolve().parents[3]), "<repository>"),
        (str(Path.cwd()), "<host-path>"),
        (_facade_attr("tempfile", tempfile).gettempdir(), "<host-path>"),
        (str(Path.home()), "<home>"),
    ):
        for spelling in {value, value.replace("\\", "/")}:
            if len(spelling) > 3:
                roots.setdefault(spelling, label)
    return tuple(sorted(roots.items(), key=lambda item: -len(item[0])))


def _candidate_diagnostic_excerpt(text: str, *, cut_head: bool = False) -> str:
    """Bounded, secret- and host-path-redacted tail of one rejection diagnostic.

    ``cut_head`` marks text whose producer already kept only its tail; the first
    line may then be a fragment of a path or secret that redaction cannot
    recognize, so it is dropped.
    """

    if cut_head:
        text = text.partition("\n")[2]
    redacted = redact_secrets(text)
    for root, label in _host_path_roots():
        redacted = redacted.replace(root, label)
    user = os.environ.get("USER") or os.environ.get("USERNAME")
    if user and len(user) > 2:
        redacted = re.sub(rf"(?<![\w-]){re.escape(user)}(?![\w-])", "<user>", redacted)
    redacted = _FILE_URL.sub("file://<host-path>", redacted)
    redacted = _ABSOLUTE_HOST_PATH_DIRECTORY.sub("<host-path>/", redacted)
    tail = redacted.encode("utf-8")[-_CANDIDATE_DIAGNOSTIC_EXCERPT_BYTES:]
    return tail.decode("utf-8", errors="ignore")


_GENERATED_SOURCE_BUILD_FAILURE_CODES = frozenset(
    {
        "builder.bazel_analyze_failed",
        "builder.cpp_generated_source_rejected",
        "builder.rust_compile_failed",
        "builder.rust_javascript_compile_failed",
        "builder.swift_generated_source_rejected",
    }
)


_GENERATED_SOURCE_VALIDATION_FAILURE_CODES = frozenset(
    {
        "dependencies.import-bom-mismatch",
        "dependencies.bzlmod-authority-unsupported",
        "dependencies.bzlmod-dependency-duplicate",
        "dependencies.bzlmod-generated-lock-forbidden",
        "dependencies.bzlmod-literal-invalid",
        "dependencies.bzlmod-module-ambiguous",
        "dependencies.bzlmod-module-invalid",
        "dependencies.bzlmod-module-location-invalid",
        "dependencies.bzlmod-module-name-invalid",
        "dependencies.bzlmod-source-intent-invalid",
        "dependencies.bzlmod-source-composition-invalid",
        "dependencies.bzlmod-workspace-unsupported",
    }
)


_GENERATED_SOURCE_VALIDATION_FAILURE_SUMMARIES = {
    "dependencies.import-bom-mismatch": (
        "generated source imports a module absent from both generated source paths "
        "and declared dependency metadata"
    ),
}


_RETRYABLE_GENERATED_SOURCE_FINDING_CODES = frozenset(
    {
        "validation.cpp_companion_header_missing",
        "validation.cpp_nonowning_text_member",
        "validation.cpp_translation_unit_included",
    }
)


class SampleFailure(RuntimeError):
    pass


def _validated_project_revision(root: Path) -> ContentIdentity:
    try:
        return validated_project_authority_identity(root)
    except ProjectValidationError as exc:
        raise SampleFailure(exc.message) from exc


def _receipted_project_revision(
    root: Path, component_lock_identities: tuple[ContentIdentity, ...]
) -> ContentIdentity:
    """Bind current validated authority to the exact outer-planned lock set."""

    return rebuild_project_authority_identity(
        _validated_project_revision(root),
        component_lock_identities,
    )


def _specification_contents(
    loaded: LoadedSpecification,
) -> tuple[tuple[str, str | bytes], ...]:
    context = () if loaded.context_document is None else (loaded.context_document,)
    return (*context, *loaded.contents)


class _GeneratedBehaviorMismatch(SampleFailure):
    """One generated expectation disagreed with its compiled implementation."""

    def __init__(
        self, *, case_id: str, expected_result: object, observed_result: object
    ) -> None:
        self.case_id = case_id
        self.expected_result_identity = canonical_identity(expected_result).uri
        self.observed_result_identity = canonical_identity(observed_result).uri
        self.rejection_kind = "generated-test-behavior-mismatch"
        # Both values come from the candidate's own generated test and binary, so
        # showing them to repair discloses no verifier-only expectation.
        self.case_evidence = {
            "case_id": self.case_id,
            "expected_result_identity": self.expected_result_identity,
            "observed_result_identity": self.observed_result_identity,
            "diagnostic_excerpt": _candidate_diagnostic_excerpt(
                json.dumps(
                    {"expected": expected_result, "observed": observed_result},
                    sort_keys=True,
                    default=str,
                )
            ),
        }
        super().__init__(
            "compiled generated candidate disagreed with its generated expectation "
            f"for {case_id!r}: expected {self.expected_result_identity}, observed "
            f"{self.observed_result_identity}"
        )


class _GeneratedApplicationRejected(SampleFailure):
    """The exact generated application rejected its own admitted test case."""

    def __init__(
        self,
        *,
        case_id: str,
        expected_result: object,
        execution_error: HostArtifactExecutionError,
    ) -> None:
        digests = (execution_error.stdout_digest, execution_error.stderr_digest)
        if (
            execution_error.code != "host_execution.nonzero_exit"
            or execution_error.role not in {"application", "backend"}
            or type(execution_error.returncode) is not int
            or execution_error.returncode == 0
            or any(
                not isinstance(digest, str)
                or len(digest) != 71
                or not digest.startswith("sha256:")
                or any(character not in "0123456789abcdef" for character in digest[7:])
                for digest in digests
            )
        ):
            raise ValueError(
                "generated application rejection lacks exact process evidence"
            )
        self.rejection_kind = "generated-application-nonzero-exit"
        self.case_evidence = {
            "case_id": case_id,
            "expected_result_identity": canonical_identity(expected_result).uri,
            "execution_failure_code": execution_error.code,
            "execution_role": execution_error.role,
            "returncode": execution_error.returncode,
            "stdout_digest": execution_error.stdout_digest,
            "stderr_digest": execution_error.stderr_digest,
        }
        super().__init__(
            "exact generated application returned nonzero for generated case "
            f"{case_id!r}"
        )


class _IndependentApplicationRejected(SampleFailure):
    """An exact verifier-only invocation rejected the generated application."""

    def __init__(
        self,
        *,
        verification_source: str,
        case_id: str,
        expected_result: object,
        execution_error: HostArtifactExecutionError,
    ) -> None:
        if verification_source not in {"pinned-oracle", "post-build-runtime-oracle"}:
            raise ValueError(
                "independent process rejection requires verifier authority"
            )
        validated = _GeneratedApplicationRejected(
            case_id=case_id,
            expected_result=expected_result,
            execution_error=execution_error,
        )
        self.rejection_kind = "independent-verifier-application-nonzero-exit"
        self.case_evidence = {
            **validated.case_evidence,
            "verification_source": verification_source,
        }
        super().__init__(
            "exact generated application returned nonzero for independent case "
            f"{case_id!r}"
        )


def _generated_application_rejection(
    *,
    verification_source: str,
    case_id: str,
    expected_result: object,
    execution_error: HostArtifactExecutionError,
) -> _GeneratedApplicationRejected | _IndependentApplicationRejected | None:
    """Return a candidate marker only for an exact attributable process rejection."""

    if execution_error.code != "host_execution.nonzero_exit":
        return None
    try:
        if verification_source == "generated-implementation-test":
            return _GeneratedApplicationRejected(
                case_id=case_id,
                expected_result=expected_result,
                execution_error=execution_error,
            )
        if verification_source in {"pinned-oracle", "post-build-runtime-oracle"}:
            return _IndependentApplicationRejected(
                verification_source=verification_source,
                case_id=case_id,
                expected_result=expected_result,
                execution_error=execution_error,
            )
        return None
    except ValueError:
        return None


class _GeneratedCandidateRejected(SampleFailure):
    """A disposable generated test disproved its exact source candidate."""

    def __init__(
        self,
        mismatch: _GeneratedBehaviorMismatch | _GeneratedApplicationRejected,
        *,
        source_bundle_digest: str,
        artifact_digest: str,
        generated_test_suite_identity: str,
    ) -> None:
        self.rejection_kind = mismatch.rejection_kind
        self.case_evidence = dict(mismatch.case_evidence)
        self.source_bundle_digest = source_bundle_digest
        self.artifact_digest = artifact_digest
        self.generated_test_suite_identity = generated_test_suite_identity
        super().__init__(str(mismatch))


class _IndependentBehaviorMismatch(SampleFailure):
    """Verifier-only evidence disproved one exact generated candidate."""

    def __init__(
        self,
        *,
        case_id: str,
        verification_source: str,
        expected_result: object,
        observed_result: object,
    ) -> None:
        if verification_source not in {"pinned-oracle", "post-build-runtime-oracle"}:
            raise ValueError("independent mismatch requires verifier-only authority")
        self.rejection_kind = "independent-verifier-behavior-mismatch"
        self.case_evidence = {
            "case_id": case_id,
            "verification_source": verification_source,
            "expected_result_identity": canonical_identity(expected_result).uri,
            "observed_result_identity": canonical_identity(observed_result).uri,
        }
        super().__init__(
            "compiled candidate differs from independent verifier evidence for "
            f"{case_id!r}"
        )


class _IndependentCandidateRejected(SampleFailure):
    """A verifier-only case rejected source without disclosing its values."""

    def __init__(
        self,
        mismatch: _IndependentBehaviorMismatch | _IndependentApplicationRejected,
        *,
        source_bundle_digest: str,
        artifact_digest: str,
        independent_acceptance_suite_identity: str,
    ) -> None:
        self.case_evidence = dict(mismatch.case_evidence)
        self.rejection_kind = mismatch.rejection_kind
        self.source_bundle_digest = source_bundle_digest
        self.artifact_digest = artifact_digest
        self.independent_acceptance_suite_identity = (
            independent_acceptance_suite_identity
        )
        super().__init__(str(mismatch))


def _generated_candidate_rejection(
    failure: GenerationFailure, *, attempt: int
) -> dict[str, object] | None:
    if failure.code == "generation.model-stage-failed":
        cause = _cause_of_type(failure, CodingCliError)
        run = failure.run
        if (
            not isinstance(cause, CodingCliError)
            or cause.code not in _RETRYABLE_MODEL_STAGE_CONTRACT_FAILURE_CODES
            or run is None
            or run.status is not GenerationStatus.FAILED
            or len(run.events) < 2
            or any(
                run.step(step_id) is not None for step_id in _EXPECTED_LIFECYCLE_STEPS
            )
        ):
            return None
        failed_stage_event, terminal_event = run.events[-2:]
        if (
            failed_stage_event.event_type != "model-stage-failed"
            or failed_stage_event.stage_id != "generate"
            or terminal_event.event_type != "run-failed"
            or terminal_event.stage_id is not None
            or terminal_event.data.get("code") != failure.code
        ):
            return None
        diagnostic = {
            "contract_failure_code": cause.code,
            "message": cause.message,
            "generation_run_id": run.run_id,
        }
        rejection_kind = (
            "generated-source-contract-rejected"
            if cause.code.startswith("coding_cli.generated_")
            else "generated-test-contract-rejected"
        )
        return {
            "schema": "literate-ai/generated-candidate-rejection@1",
            "attempt": attempt,
            "failure_code": failure.code,
            "generation_run_id": run.run_id,
            "rejection_kind": rejection_kind,
            **diagnostic,
            "diagnostic_identity": canonical_identity(diagnostic).uri,
        }
    if failure.code == "generation.validation-rejected":
        run = failure.run
        if (
            run is None
            or run.status is not GenerationStatus.FAILED
            or len(run.events) < 2
        ):
            return None
        rejected_event, terminal_event = run.events[-2:]
        if (
            rejected_event.event_type != "tree-rejected"
            or rejected_event.stage_id != "validate"
            or terminal_event.event_type != "run-failed"
            or terminal_event.stage_id is not None
            or terminal_event.data.get("code") != failure.code
        ):
            return None
        stage = run.stage("generate")
        validation = run.step("validate")
        if (
            stage is None
            or validation is None
            or any(
                run.step(step_id) is not None
                for step_id in _EXPECTED_LIFECYCLE_STEPS
                if step_id != "validate"
            )
        ):
            return None
        findings = validation.output.get("findings")
        if not isinstance(findings, list) or not findings:
            return None
        failed_findings: list[dict[str, object]] = []
        for finding in findings:
            if not isinstance(finding, Mapping) or finding.get("severity") != "error":
                continue
            code = finding.get("code")
            if code not in _RETRYABLE_GENERATED_SOURCE_FINDING_CODES:
                return None
            failed_findings.append(
                {
                    key: finding[key]
                    for key in ("code", "message", "path", "line")
                    if key in finding
                }
            )
        if not failed_findings:
            return None
        source_identities = _generated_candidate_source_identities(stage.response)
        if source_identities is None:
            return None
        diagnostic = {
            "validation_finding_codes": sorted(
                {str(item["code"]) for item in failed_findings}
            ),
            "validation_findings": failed_findings,
            "validation_output_identity": validation.output_identity.uri,
            "candidate_tree_identity": source_identities["candidate_tree_identity"],
            "source_bundle_digest": source_identities["source_bundle_digest"],
        }
        return {
            "schema": "literate-ai/generated-candidate-rejection@1",
            "attempt": attempt,
            "failure_code": failure.code,
            "generation_run_id": run.run_id,
            "generated_stage_output_identity": stage.output_identity.uri,
            "rejection_kind": "generated-source-validation-rejected",
            **diagnostic,
            "diagnostic_identity": canonical_identity(diagnostic).uri,
        }
    if failure.code != "generation.lifecycle-step-failed":
        return None
    run = failure.run
    if run is None or run.status is not GenerationStatus.FAILED or len(run.events) < 2:
        return None
    failed_step_event, terminal_event = run.events[-2:]
    if (
        failed_step_event.event_type != "lifecycle-step-failed"
        or terminal_event.event_type != "run-failed"
        or terminal_event.stage_id is not None
        or terminal_event.data.get("code") != failure.code
    ):
        return None
    stage = run.stage("generate")
    if stage is None:
        return None
    common: dict[str, object] = {
        "schema": "literate-ai/generated-candidate-rejection@1",
        "attempt": attempt,
        "failure_code": failure.code,
        "generation_run_id": run.run_id,
        "generated_stage_output_identity": stage.output_identity.uri,
    }
    if failed_step_event.stage_id == "validate":
        cause = _cause_of_type(failure, DependencyObservationError)
        if not isinstance(cause, DependencyObservationError):
            return None
        validation_failure_code = cause.code
        if (
            validation_failure_code not in _GENERATED_SOURCE_VALIDATION_FAILURE_CODES
            or failed_step_event.data.get("error_code") != validation_failure_code
            or any(
                run.step(step_id) is not None for step_id in _EXPECTED_LIFECYCLE_STEPS
            )
        ):
            return None
        source_identities = _generated_candidate_source_identities(stage.response)
        if source_identities is None:
            return None
        diagnostic = {
            "validation_failure_code": validation_failure_code,
            "candidate_tree_identity": source_identities["candidate_tree_identity"],
            "source_bundle_digest": source_identities["source_bundle_digest"],
        }
        validation_failure_summary = _GENERATED_SOURCE_VALIDATION_FAILURE_SUMMARIES.get(
            validation_failure_code
        )
        if validation_failure_summary is not None:
            diagnostic["validation_failure_summary"] = validation_failure_summary
        return {
            **common,
            "rejection_kind": "generated-source-validation-rejected",
            **diagnostic,
            **source_identities,
            "diagnostic_identity": canonical_identity(diagnostic).uri,
        }
    if failed_step_event.stage_id == "test-generated":
        cause = _cause_of_type(failure, _GeneratedCandidateRejected)
        if not isinstance(cause, _GeneratedCandidateRejected) or any(
            run.step(step_id) is not None
            for step_id in ("verify-independent", "prepare-tree", "commit-tree")
        ):
            return None
        build = run.step("build")
        if build is None:
            return None
        build_output = build.output
        if (
            build_output.get("source_bundle_digest") != cause.source_bundle_digest
            or build_output.get("artifact_digest") != cause.artifact_digest
        ):
            return None
        diagnostic = dict(cause.case_evidence)
        return {
            **common,
            "rejection_kind": cause.rejection_kind,
            **diagnostic,
            "source_bundle_digest": cause.source_bundle_digest,
            "artifact_digest": cause.artifact_digest,
            "generated_test_suite_identity": cause.generated_test_suite_identity,
            "diagnostic_identity": canonical_identity(diagnostic).uri,
        }
    if failed_step_event.stage_id == "verify-independent":
        cause = _cause_of_type(failure, _IndependentCandidateRejected)
        if not isinstance(cause, _IndependentCandidateRejected) or any(
            run.step(step_id) is not None for step_id in ("prepare-tree", "commit-tree")
        ):
            return None
        build = run.step("build")
        generated_tests = run.step("test-generated")
        if build is None or generated_tests is None:
            return None
        if (
            build.output.get("source_bundle_digest") != cause.source_bundle_digest
            or build.output.get("artifact_digest") != cause.artifact_digest
            or generated_tests.output.get("source_bundle_digest")
            != cause.source_bundle_digest
            or generated_tests.output.get("artifact_digest") != cause.artifact_digest
        ):
            return None
        diagnostic = dict(cause.case_evidence)
        return {
            **common,
            "rejection_kind": cause.rejection_kind,
            **diagnostic,
            "source_bundle_digest": cause.source_bundle_digest,
            "artifact_digest": cause.artifact_digest,
            "independent_acceptance_suite_identity": (
                cause.independent_acceptance_suite_identity
            ),
            "diagnostic_identity": canonical_identity(diagnostic).uri,
        }
    if failed_step_event.stage_id != "build":
        return None
    cause = _cause_of_type(failure, BuildError)
    if not isinstance(cause, BuildError):
        return None
    build_failure_code = cause.code
    if (
        build_failure_code not in _GENERATED_SOURCE_BUILD_FAILURE_CODES
        or failed_step_event.data.get("error_code") != build_failure_code
        or run.step("build") is not None
        or any(
            run.step(step_id) is not None
            for step_id in (
                "resolve-dependencies",
                "test-generated",
                "verify-independent",
                "prepare-tree",
                "commit-tree",
            )
        )
        or any(
            run.step(step_id) is None
            for step_id in ("validate", "classify", "authorize-build")
        )
    ):
        return None
    source_identities = _generated_candidate_source_identities(stage.response)
    if source_identities is None:
        return None
    diagnostic = {
        "build_failure_code": build_failure_code,
        "candidate_tree_identity": source_identities["candidate_tree_identity"],
        "source_bundle_digest": source_identities["source_bundle_digest"],
        "diagnostic_excerpt": _candidate_diagnostic_excerpt(
            str(cause),
            # Builders keep the last 4000 bytes of output; a message that long was
            # cut, so its first line may be a partial path or secret.
            cut_head=len(str(cause).encode("utf-8")) >= _BUILDER_DETAIL_BYTES,
        ),
    }
    return {
        **common,
        "rejection_kind": "generated-source-build-rejected",
        "build_failure_code": build_failure_code,
        **source_identities,
        "diagnostic_excerpt": diagnostic["diagnostic_excerpt"],
        "diagnostic_identity": canonical_identity(diagnostic).uri,
    }


def _cause_of_type(
    failure: BaseException, expected_type: type[BaseException]
) -> BaseException | None:
    cause: BaseException | None = failure.__cause__
    seen: set[int] = set()
    while cause is not None and not isinstance(cause, expected_type):
        marker = id(cause)
        if marker in seen:
            return None
        seen.add(marker)
        cause = cause.__cause__
    return cause


def _generated_candidate_source_identities(
    response: Mapping[str, object],
) -> dict[str, str] | None:
    files_value = response.get("files")
    if (
        not isinstance(files_value, Mapping)
        or not files_value
        or any(
            not isinstance(path, str) or not isinstance(content, str)
            for path, content in files_value.items()
        )
    ):
        return None
    files = {str(path): str(content) for path, content in files_value.items()}
    entries = [
        {
            "path": path,
            "size": len(content.encode("utf-8")),
            "digest": "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest(),
        }
        for path, content in sorted(files.items())
    ]
    suite = files.get(GENERATED_TEST_SUITE_PATH)
    if suite is None:
        return None
    tree_material = {
        "files": [
            {
                "path": path,
                "content_identity": canonical_identity(content).to_dict(),
            }
            for path, content in files.items()
        ]
    }
    return {
        "candidate_tree_identity": canonical_identity(tree_material).uri,
        "source_bundle_digest": "sha256:"
        + hashlib.sha256(canonical_json_bytes(entries)).hexdigest(),
        "generated_test_suite_identity": "sha256:"
        + hashlib.sha256(suite.encode("utf-8")).hexdigest(),
    }


def _candidate_rejection_envelope(
    variant_id: str, rejections: Sequence[Mapping[str, object]]
) -> dict[str, object]:
    material: dict[str, object] = {
        "schema": "literate-ai/generated-candidate-attempts@1",
        "variant": variant_id,
        "maximum_attempts": _MAX_GENERATED_CANDIDATE_ATTEMPTS,
        "rejections": [dict(item) for item in rejections],
    }
    return {**material, "identity": canonical_identity(material).uri}


def _write_candidate_rejection_evidence(
    directory: Path, filename: str, value: Mapping[str, object]
) -> None:
    """Create one write-once harness record without following generated-tree links."""

    parent = Path(os.path.abspath(directory))
    destination = parent / filename
    raw = canonical_json_bytes(value) + b"\n"
    parent_descriptor: int | None = None
    descriptor: int | None = None
    written_identity: tuple[int, int] | None = None
    try:
        if parent.resolve(strict=True) != parent:
            raise OSError
        parent_named = os.stat(parent, follow_symlinks=False)
        if not stat.S_ISDIR(parent_named.st_mode):
            raise OSError
        parent_identity = (parent_named.st_dev, parent_named.st_ino)
        use_directory_descriptor = os.name != "nt" and all(
            operation in os.supports_dir_fd
            for operation in (os.open, os.stat, os.unlink)
        )
        if use_directory_descriptor:
            parent_descriptor = os.open(
                parent,
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
            )
            opened_parent = os.fstat(parent_descriptor)
            if (
                not stat.S_ISDIR(opened_parent.st_mode)
                or (opened_parent.st_dev, opened_parent.st_ino) != parent_identity
            ):
                raise OSError
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        descriptor = (
            os.open(filename, flags, 0o600, dir_fd=parent_descriptor)
            if parent_descriptor is not None
            else os.open(destination, flags, 0o600)
        )
        opened_file = os.fstat(descriptor)
        written_identity = (opened_file.st_dev, opened_file.st_ino)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = None
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            written = os.fstat(stream.fileno())
        named = (
            os.stat(filename, dir_fd=parent_descriptor, follow_symlinks=False)
            if parent_descriptor is not None
            else os.stat(destination, follow_symlinks=False)
        )
        current_parent = os.stat(parent, follow_symlinks=False)
        if (
            not stat.S_ISREG(written.st_mode)
            or written.st_size != len(raw)
            or not stat.S_ISREG(named.st_mode)
            or (named.st_dev, named.st_ino) != written_identity
            or (current_parent.st_dev, current_parent.st_ino) != parent_identity
        ):
            raise OSError
    except OSError as exc:
        if descriptor is not None:
            os.close(descriptor)
        if written_identity is not None:
            try:
                named = (
                    os.stat(filename, dir_fd=parent_descriptor, follow_symlinks=False)
                    if parent_descriptor is not None
                    else os.stat(destination, follow_symlinks=False)
                )
                if (named.st_dev, named.st_ino) == written_identity:
                    if parent_descriptor is not None:
                        os.unlink(filename, dir_fd=parent_descriptor)
                    else:
                        destination.unlink()
            except OSError:
                pass
        raise SampleFailure(
            "generated-candidate rejection evidence could not be written exactly once"
        ) from exc
    finally:
        if parent_descriptor is not None:
            os.close(parent_descriptor)


def _identity(label: str):
    return canonical_identity({"fixture": label})


def _reference(kind: str, label: str) -> ContentReference:
    return ContentReference(kind, f"fixture://{label}", _identity(label))


def _specification(label: str = "behavior") -> SpecificationSet:
    return SpecificationSet(
        "openspec",
        "1.0.0",
        (SpecificationArtifact("openspec/spec.md", _identity(f"{label}-spec")),),
        (
            SpecificationRequirement(
                label,
                label.replace("-", " ").title(),
                f"{label.replace('-', ' ').title()} remains deterministic.",
                (
                    SpecificationScenario(
                        f"{label}.works",
                        "Works",
                        (),
                        ("the sample is executed",),
                        ("its declared behavior is verified",),
                    ),
                ),
            ),
        ),
    )


def _definition(
    name: str,
    *,
    provides: tuple[Capability, ...] = (),
    requires: tuple[CapabilityRequirement, ...] = (),
    slots: tuple[FlavorSlot, ...] = (),
) -> ComponentDefinition:
    return ComponentDefinition(
        ComponentCoordinate("samples", name),
        "1.0.0",
        name.replace("-", " ").title(),
        "Offline neutral conformance Component.",
        ("sample",),
        True,
        provides,
        requires,
        "openspec",
        ("openspec/spec.md",),
        (_reference("authoring-input", f"{name}-authoring"),),
        _reference("workflow", f"{name}-workflow"),
        _reference("routing-policy", f"{name}-routing"),
        slots,
        (Entrypoint("run", "python", "source/main.py"),),
        (_reference("acceptance-contract", f"{name}-acceptance"),),
    )


def _requirement(requirement_id: str, capability: str) -> CapabilityRequirement:
    return CapabilityRequirement(
        requirement_id,
        capability,
        ">=1,<2",
        DependencyKind.RUNTIME,
    )
