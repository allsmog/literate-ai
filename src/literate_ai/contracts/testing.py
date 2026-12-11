"""Canonical, passing-only project test receipt contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar

from ._validation import (
    contract_fields,
    fail,
    fields,
    int_value,
    list_value,
    string_tuple,
    string_value,
    unique,
)
from .identity import (
    SCHEMA_PREFIX,
    ContentIdentity,
    VersionedContentRef,
    contract_identity,
)
from .versioning import semantic_version

PROJECT_TEST_RECEIPT_SCHEMA = f"{SCHEMA_PREFIX}project-test-receipt"
PROJECT_TEST_RECEIPT_PROVISIONAL_SCHEMA = (
    f"{SCHEMA_PREFIX}project-test-receipt-provisional"
)
PROJECT_TEST_RECEIPT_FINALIZED_CANDIDATE_SCHEMA = (
    f"{SCHEMA_PREFIX}project-test-receipt-finalized-candidate"
)
PROJECT_TEST_RECEIPT_POLICY_SCHEMA = f"{SCHEMA_PREFIX}project-test-receipt-policy"
PROJECT_TEST_RECEIPT_FINALIZATION_BOUNDARY = "supported-api-tcb"
PROJECT_TEST_SUITE_KIND = "test-suite"
PROJECT_TEST_OUTCOME_PASSED = "passed"
PROJECT_TEST_RUNNER_EVIDENCE_KIND = "test-runner"
PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND = "tested-pin-binding"
PROJECT_TEST_RECEIPT_TIERS = frozenset({"tier-1", "tier-2", "tier-3"})
PROJECT_TEST_RECEIPT_FULL_MATRIX_PATTERNS = ("*",)
_PROJECT_TEST_RECEIPT_TIER_RANK = {"tier-1": 1, "tier-2": 2, "tier-3": 3}
PROJECT_TEST_EVIDENCE_KINDS = frozenset(
    {
        "build-result",
        "acceptance-result",
        "artifact-publication-result",
        "cache-directory-custody",
        "source-intelligence",
        "deployment-result",
        "generation-provenance",
        "lifecycle-command",
        "lifecycle-plan",
        "lifecycle-request",
        "observation-result",
        "package-result",
        "publication-result",
        "resolved-sbom",
        "security-scan-report",
        "source-cache-publication-result",
        "source-cache-decision",
        "source-cache-lifecycle",
        "source-sbom",
        "test-report",
        PROJECT_TEST_RUNNER_EVIDENCE_KIND,
        PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND,
        "workspace-admission",
    }
)
# A receipt may carry typed tested-pin-binding evidence, but no project receipt
# policy or Standard lifecycle policy may require it. Only the explicit
# ``require_tested_pin_binding`` path does; legacy receipts stay valid without it.
PROJECT_TEST_POLICY_EVIDENCE_KINDS = PROJECT_TEST_EVIDENCE_KINDS - {
    PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND
}
MAX_PROJECT_TEST_EVIDENCE = 32
TESTED_PIN_BINDING_SCHEMA = "urn:literate-ai:schema:v2:tested-pin-binding"
# Mirrors ``application.pinned_test_dispatch.PinKind`` values without importing the
# application layer; a test keeps the two sets equal. No kind is added here.
TESTED_PIN_BINDING_PIN_KINDS = frozenset(
    {
        "component",
        "composition",
        "documentation-authority",
        "flavor",
        "framework-tcb",
        "skill",
    }
)
TESTED_PIN_BINDING_COVERAGE_UNKNOWN = "unknown"
# Unknown is the only native-step coverage state any producer can record today.
TESTED_PIN_BINDING_COVERAGE_STATES = frozenset({TESTED_PIN_BINDING_COVERAGE_UNKNOWN})
MAX_TESTED_PIN_BINDING_MEMBERS = 4096
# How a binding's tested receipt subject relates to its pin. Each consumer contract
# selects exactly one; there is no global subject rule.
# ``pin``: the receipt subject is the tested pin itself (the roadmap unit contract).
TESTED_PIN_BINDING_SUBJECT_PIN = "pin"
# ``standard-aggregate-receipt``: the receipt subject is the Standard lifecycle's
# aggregate receipt identity, never the pin; the consumer supplies the recomputed
# aggregate identity.
TESTED_PIN_BINDING_SUBJECT_STANDARD_AGGREGATE = "standard-aggregate-receipt"
# ``sample-conformance-subject``: the receipt subject is the framework conformance
# subject over every sample execution member (Standard and native); the consumer
# supplies the subject it recomputed from the authenticated report.
TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE = "sample-conformance-subject"
TESTED_PIN_BINDING_SUBJECT_CORRESPONDENCES = frozenset(
    {
        TESTED_PIN_BINDING_SUBJECT_PIN,
        TESTED_PIN_BINDING_SUBJECT_STANDARD_AGGREGATE,
        TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE,
    }
)
# Correspondences whose subject is a recomputed aggregate, never the pin.
_RECOMPUTED_SUBJECT_CORRESPONDENCES = frozenset(
    {
        TESTED_PIN_BINDING_SUBJECT_STANDARD_AGGREGATE,
        TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE,
    }
)


def _content_identity(value: Any, path: str) -> ContentIdentity:
    if not isinstance(value, ContentIdentity):
        fail(path, "must be a ContentIdentity")
    return value


def _content_identity_uri(value: Any, path: str) -> ContentIdentity:
    uri = string_value(value, path)
    try:
        return ContentIdentity.parse_uri(uri)
    except ValueError:
        fail(path, "must be a sha256 content-identity URI")


def _component_lock_identities(
    values: tuple[ContentIdentity, ...], path: str
) -> tuple[ContentIdentity, ...]:
    if not values or len(values) > 4096:
        fail(path, "must contain 1 through 4096 exact Component lock identities")
    for index, identity in enumerate(values):
        _content_identity(identity, f"{path}[{index}]")
    uris = tuple(identity.uri for identity in values)
    unique(uris, path, "Component lock identities")
    if uris != tuple(sorted(uris)):
        fail(path, "must use canonical identity order")
    return values


@dataclass(frozen=True, slots=True)
class ProjectTestReceiptScope:
    """Explicit executed tier, sample/Flavor selection, and shard binding."""

    tier: str = "tier-3"
    sample_patterns: tuple[str, ...] = PROJECT_TEST_RECEIPT_FULL_MATRIX_PATTERNS
    flavor_selectors: tuple[str, ...] = ()
    shards: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        tier = string_value(self.tier, "ProjectTestReceiptScope.tier")
        if tier not in PROJECT_TEST_RECEIPT_TIERS:
            allowed = ", ".join(sorted(PROJECT_TEST_RECEIPT_TIERS))
            fail("ProjectTestReceiptScope.tier", f"must be one of: {allowed}")
        if not isinstance(self.sample_patterns, tuple) or not self.sample_patterns:
            fail(
                "ProjectTestReceiptScope.sample_patterns",
                "must be a non-empty tuple of sample patterns",
            )
        for index, pattern in enumerate(self.sample_patterns):
            string_value(pattern, f"ProjectTestReceiptScope.sample_patterns[{index}]")
        unique(self.sample_patterns, "ProjectTestReceiptScope.sample_patterns")
        if self.sample_patterns != tuple(sorted(self.sample_patterns)):
            fail(
                "ProjectTestReceiptScope.sample_patterns",
                "must be sorted in canonical order",
            )
        if "*" in self.sample_patterns and self.sample_patterns != ("*",):
            fail(
                "ProjectTestReceiptScope.sample_patterns",
                "wildcard '*' cannot be combined with subset patterns",
            )
        if self.tier == "tier-3" and self.sample_patterns != ("*",):
            fail(
                "ProjectTestReceiptScope.sample_patterns",
                "tier-3 full-matrix scope requires sample_patterns == ('*',)",
            )
        if not isinstance(self.flavor_selectors, tuple):
            fail(
                "ProjectTestReceiptScope.flavor_selectors",
                "must be a tuple of Flavor selectors",
            )
        for index, selector in enumerate(self.flavor_selectors):
            string_value(selector, f"ProjectTestReceiptScope.flavor_selectors[{index}]")
        unique(self.flavor_selectors, "ProjectTestReceiptScope.flavor_selectors")
        if self.flavor_selectors != tuple(sorted(self.flavor_selectors)):
            fail(
                "ProjectTestReceiptScope.flavor_selectors",
                "must be sorted in canonical order",
            )
        if not isinstance(self.shards, tuple):
            fail("ProjectTestReceiptScope.shards", "must be a tuple of shard names")
        for index, shard in enumerate(self.shards):
            string_value(shard, f"ProjectTestReceiptScope.shards[{index}]")
        unique(self.shards, "ProjectTestReceiptScope.shards")
        if self.shards != tuple(sorted(self.shards)):
            fail(
                "ProjectTestReceiptScope.shards",
                "must be sorted in canonical order",
            )

    @property
    def is_full_matrix(self) -> bool:
        return (
            self.tier == "tier-3"
            and self.sample_patterns == PROJECT_TEST_RECEIPT_FULL_MATRIX_PATTERNS
            and not self.flavor_selectors
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def satisfies(self, required: ProjectTestReceiptScope) -> bool:
        """Fail closed unless this executed scope strictly covers ``required``."""

        if not isinstance(required, ProjectTestReceiptScope):
            raise TypeError("required must be a ProjectTestReceiptScope")
        if (
            _PROJECT_TEST_RECEIPT_TIER_RANK[self.tier]
            < _PROJECT_TEST_RECEIPT_TIER_RANK[required.tier]
        ):
            return False
        if required.sample_patterns == PROJECT_TEST_RECEIPT_FULL_MATRIX_PATTERNS:
            if self.sample_patterns != PROJECT_TEST_RECEIPT_FULL_MATRIX_PATTERNS:
                return False
        elif self.sample_patterns != PROJECT_TEST_RECEIPT_FULL_MATRIX_PATTERNS:
            if not set(required.sample_patterns) <= set(self.sample_patterns):
                return False
        if not required.flavor_selectors:
            if self.flavor_selectors:
                return False
        elif self.flavor_selectors:
            if not set(required.flavor_selectors) <= set(self.flavor_selectors):
                return False
        if required.shards and not (set(required.shards) <= set(self.shards)):
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "sample_patterns": list(self.sample_patterns),
            "flavor_selectors": list(self.flavor_selectors),
            "shards": list(self.shards),
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ProjectTestReceiptScope"
    ) -> ProjectTestReceiptScope:
        data = fields(
            value,
            path=path,
            required=frozenset({"tier", "sample_patterns"}),
            optional=frozenset({"flavor_selectors", "shards"}),
        )
        return cls(
            tier=string_value(data["tier"], f"{path}.tier"),
            sample_patterns=string_tuple(
                data["sample_patterns"], f"{path}.sample_patterns"
            ),
            flavor_selectors=(
                string_tuple(data["flavor_selectors"], f"{path}.flavor_selectors")
                if "flavor_selectors" in data
                else ()
            ),
            shards=(
                string_tuple(data["shards"], f"{path}.shards")
                if "shards" in data
                else ()
            ),
        )


@dataclass(frozen=True, slots=True)
class ProjectTestReceiptPolicy:
    """Project-owned admission policy for a compact passing test receipt."""

    suite_id: str
    suite_version: str
    runner_identity: ContentIdentity
    required_evidence_kinds: tuple[str, ...]
    minimum_test_count: int
    receipt_scope: ProjectTestReceiptScope | None = None

    SCHEMA: ClassVar[str] = PROJECT_TEST_RECEIPT_POLICY_SCHEMA

    def __post_init__(self) -> None:
        string_value(self.suite_id, "ProjectTestReceiptPolicy.suite_id")
        semantic_version(self.suite_version, "ProjectTestReceiptPolicy.suite_version")
        _content_identity(
            self.runner_identity, "ProjectTestReceiptPolicy.runner_identity"
        )
        if not isinstance(self.required_evidence_kinds, tuple):
            fail(
                "ProjectTestReceiptPolicy.required_evidence_kinds",
                "must be a tuple",
            )
        unique(
            self.required_evidence_kinds,
            "ProjectTestReceiptPolicy.required_evidence_kinds",
        )
        if self.required_evidence_kinds != tuple(sorted(self.required_evidence_kinds)):
            fail(
                "ProjectTestReceiptPolicy.required_evidence_kinds",
                "must be sorted by evidence kind",
            )
        unknown = set(self.required_evidence_kinds) - PROJECT_TEST_POLICY_EVIDENCE_KINDS
        if unknown:
            fail(
                "ProjectTestReceiptPolicy.required_evidence_kinds",
                "contains unsupported evidence kinds: " + ", ".join(sorted(unknown)),
            )
        if PROJECT_TEST_RUNNER_EVIDENCE_KIND not in self.required_evidence_kinds:
            fail(
                "ProjectTestReceiptPolicy.required_evidence_kinds",
                f"must include {PROJECT_TEST_RUNNER_EVIDENCE_KIND!r}",
            )
        int_value(
            self.minimum_test_count,
            "ProjectTestReceiptPolicy.minimum_test_count",
            minimum=1,
        )
        if self.receipt_scope is not None and not isinstance(
            self.receipt_scope, ProjectTestReceiptScope
        ):
            fail(
                "ProjectTestReceiptPolicy.receipt_scope",
                "must be a ProjectTestReceiptScope",
            )

    @property
    def effective_receipt_scope(self) -> ProjectTestReceiptScope:
        return (
            self.receipt_scope
            if self.receipt_scope is not None
            else ProjectTestReceiptScope()
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": self.SCHEMA,
            "suite_id": self.suite_id,
            "suite_version": self.suite_version,
            "runner_identity": self.runner_identity.to_dict(),
            "required_evidence_kinds": list(self.required_evidence_kinds),
            "minimum_test_count": self.minimum_test_count,
        }
        if self.receipt_scope is not None:
            payload["receipt_scope"] = self.receipt_scope.to_dict()
        return payload

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ProjectTestReceiptPolicy"
    ) -> ProjectTestReceiptPolicy:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "suite_id",
                    "suite_version",
                    "runner_identity",
                    "required_evidence_kinds",
                    "minimum_test_count",
                }
            ),
            optional=frozenset({"receipt_scope"}),
        )
        return cls(
            suite_id=string_value(data["suite_id"], f"{path}.suite_id"),
            suite_version=string_value(data["suite_version"], f"{path}.suite_version"),
            runner_identity=ContentIdentity.from_dict(
                data["runner_identity"], path=f"{path}.runner_identity"
            ),
            required_evidence_kinds=string_tuple(
                data["required_evidence_kinds"],
                f"{path}.required_evidence_kinds",
            ),
            minimum_test_count=int_value(
                data["minimum_test_count"],
                f"{path}.minimum_test_count",
                minimum=1,
            ),
            receipt_scope=(
                ProjectTestReceiptScope.from_dict(
                    data["receipt_scope"], path=f"{path}.receipt_scope"
                )
                if "receipt_scope" in data
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class ProjectTestEvidence:
    """The typed identity of one external artifact supporting a test receipt."""

    kind: str
    identity: ContentIdentity

    def __post_init__(self) -> None:
        kind = string_value(self.kind, "ProjectTestEvidence.kind")
        if kind not in PROJECT_TEST_EVIDENCE_KINDS:
            allowed = ", ".join(sorted(PROJECT_TEST_EVIDENCE_KINDS))
            fail("ProjectTestEvidence.kind", f"must be one of: {allowed}")
        _content_identity(self.identity, "ProjectTestEvidence.identity")

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "identity": self.identity.to_dict()}

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ProjectTestEvidence"
    ) -> ProjectTestEvidence:
        data = fields(
            value,
            path=path,
            required=frozenset({"kind", "identity"}),
        )
        return cls(
            kind=string_value(data["kind"], f"{path}.kind"),
            identity=ContentIdentity.from_dict(
                data["identity"], path=f"{path}.identity"
            ),
        )


@dataclass(frozen=True, slots=True)
class ProjectTestSummary:
    """A complete all-passing test count summary."""

    total: int
    passed: int
    failed: int
    skipped: int

    def __post_init__(self) -> None:
        total = int_value(self.total, "ProjectTestSummary.total", minimum=1)
        passed = int_value(self.passed, "ProjectTestSummary.passed")
        failed = int_value(self.failed, "ProjectTestSummary.failed")
        skipped = int_value(self.skipped, "ProjectTestSummary.skipped")
        if passed != total or failed != 0 or skipped != 0:
            fail(
                "ProjectTestSummary",
                "must account for a non-empty suite with every test passed and none "
                "failed or skipped",
            )

    def to_dict(self) -> dict[str, int]:
        return {
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "skipped": self.skipped,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ProjectTestSummary"
    ) -> ProjectTestSummary:
        data = fields(
            value,
            path=path,
            required=frozenset({"total", "passed", "failed", "skipped"}),
        )
        return cls(
            total=int_value(data["total"], f"{path}.total", minimum=1),
            passed=int_value(data["passed"], f"{path}.passed"),
            failed=int_value(data["failed"], f"{path}.failed"),
            skipped=int_value(data["skipped"], f"{path}.skipped"),
        )


@dataclass(frozen=True, slots=True)
class ProjectTestReceipt:
    """A canonical receipt for one exact, wholly passing project test run."""

    project_id: str
    project_revision_identity: ContentIdentity
    subject_identity: ContentIdentity
    suite: VersionedContentRef
    outcome: str
    summary: ProjectTestSummary
    result_identity: ContentIdentity
    evidence: tuple[ProjectTestEvidence, ...]
    receipt_scope: ProjectTestReceiptScope | None = None

    SCHEMA: ClassVar[str] = PROJECT_TEST_RECEIPT_SCHEMA

    def __post_init__(self) -> None:
        string_value(self.project_id, "ProjectTestReceipt.project_id")
        _content_identity(
            self.project_revision_identity,
            "ProjectTestReceipt.project_revision_identity",
        )
        _content_identity(self.subject_identity, "ProjectTestReceipt.subject_identity")
        if not isinstance(self.suite, VersionedContentRef):
            fail("ProjectTestReceipt.suite", "must be a VersionedContentRef")
        if self.suite.kind != PROJECT_TEST_SUITE_KIND:
            fail(
                "ProjectTestReceipt.suite.kind",
                f"must be {PROJECT_TEST_SUITE_KIND!r}",
            )
        outcome = string_value(self.outcome, "ProjectTestReceipt.outcome")
        if outcome != PROJECT_TEST_OUTCOME_PASSED:
            fail(
                "ProjectTestReceipt.outcome",
                f"must be {PROJECT_TEST_OUTCOME_PASSED!r}",
            )
        if not isinstance(self.summary, ProjectTestSummary):
            fail("ProjectTestReceipt.summary", "must be a ProjectTestSummary")
        _content_identity(self.result_identity, "ProjectTestReceipt.result_identity")
        if not isinstance(self.evidence, tuple):
            fail("ProjectTestReceipt.evidence", "must be a tuple")
        if len(self.evidence) > MAX_PROJECT_TEST_EVIDENCE:
            fail(
                "ProjectTestReceipt.evidence",
                f"must contain at most {MAX_PROJECT_TEST_EVIDENCE} items",
            )
        keys: list[tuple[str, str]] = []
        for index, item in enumerate(self.evidence):
            if not isinstance(item, ProjectTestEvidence):
                fail(
                    f"ProjectTestReceipt.evidence[{index}]",
                    "must be a ProjectTestEvidence",
                )
            keys.append((item.kind, item.identity.uri))
        kinds = tuple(key[0] for key in keys)
        if tuple(keys) != tuple(sorted(keys)) or len(set(kinds)) != len(kinds):
            fail(
                "ProjectTestReceipt.evidence",
                "must be sorted by kind and contain each evidence kind at most once",
            )
        if self.receipt_scope is not None and not isinstance(
            self.receipt_scope, ProjectTestReceiptScope
        ):
            fail(
                "ProjectTestReceipt.receipt_scope",
                "must be a ProjectTestReceiptScope",
            )

    @property
    def effective_receipt_scope(self) -> ProjectTestReceiptScope:
        return (
            self.receipt_scope
            if self.receipt_scope is not None
            else ProjectTestReceiptScope()
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, Any]:
        """Return the intentionally tiny, canonical Git receipt wire shape."""

        payload: dict[str, Any] = {
            "schema": self.SCHEMA,
            "project": self.project_id,
            "project_revision": self.project_revision_identity.uri,
            "subject": self.subject_identity.uri,
            "suite": {
                "id": self.suite.identifier,
                "version": self.suite.version,
                "revision": self.suite.content_identity.uri,
            },
            "tests": self.summary.total,
            "result": self.result_identity.uri,
            "evidence": {item.kind: item.identity.uri for item in self.evidence},
        }
        if self.receipt_scope is not None:
            payload["receipt_scope"] = self.receipt_scope.to_dict()
        return payload

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ProjectTestReceipt"
    ) -> ProjectTestReceipt:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "project",
                    "project_revision",
                    "subject",
                    "suite",
                    "tests",
                    "result",
                    "evidence",
                }
            ),
            optional=frozenset({"receipt_scope"}),
        )
        suite = fields(
            data["suite"],
            path=f"{path}.suite",
            required=frozenset({"id", "version", "revision"}),
        )
        evidence_value = data["evidence"]
        if not isinstance(evidence_value, dict):
            fail(f"{path}.evidence", "must be an object keyed by evidence kind")
        if len(evidence_value) > MAX_PROJECT_TEST_EVIDENCE:
            fail(
                f"{path}.evidence",
                f"must contain at most {MAX_PROJECT_TEST_EVIDENCE} items",
            )
        evidence = tuple(
            ProjectTestEvidence(
                string_value(kind, f"{path}.evidence kind"),
                _content_identity_uri(identity, f"{path}.evidence.{kind}"),
            )
            for kind, identity in sorted(evidence_value.items())
        )
        total = int_value(data["tests"], f"{path}.tests", minimum=1)
        return cls(
            project_id=string_value(data["project"], f"{path}.project"),
            project_revision_identity=_content_identity_uri(
                data["project_revision"], f"{path}.project_revision"
            ),
            subject_identity=_content_identity_uri(data["subject"], f"{path}.subject"),
            suite=VersionedContentRef(
                PROJECT_TEST_SUITE_KIND,
                string_value(suite["id"], f"{path}.suite.id"),
                string_value(suite["version"], f"{path}.suite.version"),
                _content_identity_uri(suite["revision"], f"{path}.suite.revision"),
            ),
            outcome=PROJECT_TEST_OUTCOME_PASSED,
            summary=ProjectTestSummary(total, total, 0, 0),
            result_identity=_content_identity_uri(data["result"], f"{path}.result"),
            evidence=evidence,
            receipt_scope=(
                ProjectTestReceiptScope.from_dict(
                    data["receipt_scope"], path=f"{path}.receipt_scope"
                )
                if "receipt_scope" in data
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class ProjectTestReceiptProvisional:
    """Unpromotable driver assertion awaiting outer lifecycle finalization."""

    lifecycle_request_identity: ContentIdentity
    lifecycle_command_identity: ContentIdentity
    source_cache_control_identity: ContentIdentity
    component_lock_identities: tuple[ContentIdentity, ...]
    receipt_identity: ContentIdentity
    receipt: ProjectTestReceipt

    SCHEMA: ClassVar[str] = PROJECT_TEST_RECEIPT_PROVISIONAL_SCHEMA

    def __post_init__(self) -> None:
        for name in (
            "lifecycle_request_identity",
            "lifecycle_command_identity",
            "source_cache_control_identity",
            "receipt_identity",
        ):
            _content_identity(
                getattr(self, name), f"ProjectTestReceiptProvisional.{name}"
            )
        _component_lock_identities(
            self.component_lock_identities,
            "ProjectTestReceiptProvisional.component_lock_identities",
        )
        if not isinstance(self.receipt, ProjectTestReceipt):
            fail(
                "ProjectTestReceiptProvisional.receipt",
                "must be a ProjectTestReceipt",
            )
        if self.receipt_identity != self.receipt.identity:
            fail(
                "ProjectTestReceiptProvisional.receipt_identity",
                "must identify the exact nested receipt",
            )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def validate_finalization_context(
        self,
        *,
        lifecycle_request_identity: ContentIdentity,
        lifecycle_command_identity: ContentIdentity,
        source_cache_control_identity: ContentIdentity,
        component_lock_identities: tuple[ContentIdentity, ...],
    ) -> None:
        expected = {
            "lifecycle_request_identity": lifecycle_request_identity,
            "lifecycle_command_identity": lifecycle_command_identity,
            "source_cache_control_identity": source_cache_control_identity,
        }
        for name, identity in expected.items():
            _content_identity(identity, f"ProjectTestReceiptProvisional.{name}")
            if getattr(self, name) != identity:
                fail(
                    f"ProjectTestReceiptProvisional.{name}",
                    "does not bind the outer CLI finalization context",
                )
        _component_lock_identities(
            component_lock_identities,
            "ProjectTestReceiptProvisional.component_lock_identities",
        )
        if self.component_lock_identities != component_lock_identities:
            fail(
                "ProjectTestReceiptProvisional.component_lock_identities",
                "does not bind the exact planned Component lock set",
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.SCHEMA,
            "lifecycle_request_identity": self.lifecycle_request_identity.uri,
            "lifecycle_command_identity": self.lifecycle_command_identity.uri,
            "source_cache_control_identity": self.source_cache_control_identity.uri,
            "component_lock_identities": [
                identity.uri for identity in self.component_lock_identities
            ],
            "receipt_identity": self.receipt_identity.uri,
            "receipt": self.receipt.to_dict(),
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "ProjectTestReceiptProvisional"
    ) -> ProjectTestReceiptProvisional:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "lifecycle_request_identity",
                    "lifecycle_command_identity",
                    "source_cache_control_identity",
                    "component_lock_identities",
                    "receipt_identity",
                    "receipt",
                }
            ),
        )
        return cls(
            lifecycle_request_identity=_content_identity_uri(
                data["lifecycle_request_identity"],
                f"{path}.lifecycle_request_identity",
            ),
            lifecycle_command_identity=_content_identity_uri(
                data["lifecycle_command_identity"],
                f"{path}.lifecycle_command_identity",
            ),
            source_cache_control_identity=_content_identity_uri(
                data["source_cache_control_identity"],
                f"{path}.source_cache_control_identity",
            ),
            component_lock_identities=tuple(
                _content_identity_uri(
                    identity,
                    f"{path}.component_lock_identities[{index}]",
                )
                for index, identity in enumerate(
                    list_value(
                        data["component_lock_identities"],
                        f"{path}.component_lock_identities",
                    )
                )
            ),
            receipt_identity=_content_identity_uri(
                data["receipt_identity"], f"{path}.receipt_identity"
            ),
            receipt=ProjectTestReceipt.from_dict(
                data["receipt"], path=f"{path}.receipt"
            ),
        )


@dataclass(frozen=True, slots=True)
class ProjectTestReceiptFinalizedCandidate:
    """Outer-finalized candidate accepted by the public promotion API.

    This envelope distinguishes the supported ``litai rebuild`` finalization path from
    a lifecycle-driver assertion.  It is a typed TCB boundary, not a cryptographic
    attestation: deployments that do not trust the project driver and invoking user
    need an operator-owned signing or ledger layer above this contract.
    """

    provisional_identity: ContentIdentity
    lifecycle_request_identity: ContentIdentity
    lifecycle_command_identity: ContentIdentity
    source_cache_control_identity: ContentIdentity
    component_lock_identities: tuple[ContentIdentity, ...]
    source_cache_decision_identity: ContentIdentity
    source_cache_lifecycle_identity: ContentIdentity
    receipt_identity: ContentIdentity
    receipt: ProjectTestReceipt

    SCHEMA: ClassVar[str] = PROJECT_TEST_RECEIPT_FINALIZED_CANDIDATE_SCHEMA

    def __post_init__(self) -> None:
        for name in (
            "provisional_identity",
            "lifecycle_request_identity",
            "lifecycle_command_identity",
            "source_cache_control_identity",
            "source_cache_decision_identity",
            "source_cache_lifecycle_identity",
            "receipt_identity",
        ):
            _content_identity(
                getattr(self, name),
                f"ProjectTestReceiptFinalizedCandidate.{name}",
            )
        _component_lock_identities(
            self.component_lock_identities,
            "ProjectTestReceiptFinalizedCandidate.component_lock_identities",
        )
        if not isinstance(self.receipt, ProjectTestReceipt):
            fail(
                "ProjectTestReceiptFinalizedCandidate.receipt",
                "must be a ProjectTestReceipt",
            )
        if self.receipt_identity != self.receipt.identity:
            fail(
                "ProjectTestReceiptFinalizedCandidate.receipt_identity",
                "must identify the exact nested receipt",
            )
        reconstructed = ProjectTestReceiptProvisional(
            lifecycle_request_identity=self.lifecycle_request_identity,
            lifecycle_command_identity=self.lifecycle_command_identity,
            source_cache_control_identity=self.source_cache_control_identity,
            component_lock_identities=self.component_lock_identities,
            receipt_identity=self.receipt_identity,
            receipt=self.receipt,
        )
        if self.provisional_identity != reconstructed.identity:
            fail(
                "ProjectTestReceiptFinalizedCandidate.provisional_identity",
                "must identify the provisional assertion reconstructed from the "
                "exact outer context and nested receipt",
            )
        evidence = {item.kind: item.identity for item in self.receipt.evidence}
        expected_evidence = {
            "lifecycle-request": self.lifecycle_request_identity,
            "lifecycle-command": self.lifecycle_command_identity,
            "source-cache-decision": self.source_cache_decision_identity,
            "source-cache-lifecycle": self.source_cache_lifecycle_identity,
        }
        for kind, expected in expected_evidence.items():
            if evidence.get(kind) != expected:
                fail(
                    f"ProjectTestReceiptFinalizedCandidate.{kind}",
                    "must match the exact typed nested receipt evidence",
                )

    @classmethod
    def finalize(
        cls,
        provisional: ProjectTestReceiptProvisional,
        *,
        source_cache_decision_identity: ContentIdentity,
        source_cache_lifecycle_identity: ContentIdentity,
    ) -> ProjectTestReceiptFinalizedCandidate:
        if not isinstance(provisional, ProjectTestReceiptProvisional):
            fail(
                "ProjectTestReceiptFinalizedCandidate.provisional",
                "must be a ProjectTestReceiptProvisional",
            )
        return cls(
            provisional_identity=provisional.identity,
            lifecycle_request_identity=provisional.lifecycle_request_identity,
            lifecycle_command_identity=provisional.lifecycle_command_identity,
            source_cache_control_identity=provisional.source_cache_control_identity,
            component_lock_identities=provisional.component_lock_identities,
            source_cache_decision_identity=source_cache_decision_identity,
            source_cache_lifecycle_identity=source_cache_lifecycle_identity,
            receipt_identity=provisional.receipt_identity,
            receipt=provisional.receipt,
        )

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.SCHEMA,
            "finalization_boundary": PROJECT_TEST_RECEIPT_FINALIZATION_BOUNDARY,
            "provisional_identity": self.provisional_identity.uri,
            "lifecycle_request_identity": self.lifecycle_request_identity.uri,
            "lifecycle_command_identity": self.lifecycle_command_identity.uri,
            "source_cache_control_identity": self.source_cache_control_identity.uri,
            "component_lock_identities": [
                identity.uri for identity in self.component_lock_identities
            ],
            "source_cache_decision_identity": self.source_cache_decision_identity.uri,
            "source_cache_lifecycle_identity": self.source_cache_lifecycle_identity.uri,
            "receipt_identity": self.receipt_identity.uri,
            "receipt": self.receipt.to_dict(),
        }

    @classmethod
    def from_dict(
        cls,
        value: Any,
        *,
        path: str = "ProjectTestReceiptFinalizedCandidate",
    ) -> ProjectTestReceiptFinalizedCandidate:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "finalization_boundary",
                    "provisional_identity",
                    "lifecycle_request_identity",
                    "lifecycle_command_identity",
                    "source_cache_control_identity",
                    "component_lock_identities",
                    "source_cache_decision_identity",
                    "source_cache_lifecycle_identity",
                    "receipt_identity",
                    "receipt",
                }
            ),
        )
        boundary = string_value(
            data["finalization_boundary"], f"{path}.finalization_boundary"
        )
        if boundary != PROJECT_TEST_RECEIPT_FINALIZATION_BOUNDARY:
            fail(
                f"{path}.finalization_boundary",
                "must identify the supported outer-CLI TCB finalization boundary",
            )
        return cls(
            provisional_identity=_content_identity_uri(
                data["provisional_identity"], f"{path}.provisional_identity"
            ),
            lifecycle_request_identity=_content_identity_uri(
                data["lifecycle_request_identity"],
                f"{path}.lifecycle_request_identity",
            ),
            lifecycle_command_identity=_content_identity_uri(
                data["lifecycle_command_identity"],
                f"{path}.lifecycle_command_identity",
            ),
            source_cache_control_identity=_content_identity_uri(
                data["source_cache_control_identity"],
                f"{path}.source_cache_control_identity",
            ),
            component_lock_identities=tuple(
                _content_identity_uri(
                    identity,
                    f"{path}.component_lock_identities[{index}]",
                )
                for index, identity in enumerate(
                    list_value(
                        data["component_lock_identities"],
                        f"{path}.component_lock_identities",
                    )
                )
            ),
            source_cache_decision_identity=_content_identity_uri(
                data["source_cache_decision_identity"],
                f"{path}.source_cache_decision_identity",
            ),
            source_cache_lifecycle_identity=_content_identity_uri(
                data["source_cache_lifecycle_identity"],
                f"{path}.source_cache_lifecycle_identity",
            ),
            receipt_identity=_content_identity_uri(
                data["receipt_identity"], f"{path}.receipt_identity"
            ),
            receipt=ProjectTestReceipt.from_dict(
                data["receipt"], path=f"{path}.receipt"
            ),
        )


def _optional_content_identity(value: Any, path: str) -> ContentIdentity | None:
    if value is None:
        return None
    return _content_identity(value, path)


def _optional_content_identity_uri(value: Any, path: str) -> ContentIdentity | None:
    if value is None:
        return None
    return _content_identity_uri(value, path)


def _identity_set(values: Any, path: str, label: str) -> tuple[ContentIdentity, ...]:
    if not isinstance(values, tuple):
        fail(path, "must be a tuple")
    if len(values) > MAX_TESTED_PIN_BINDING_MEMBERS:
        fail(path, f"must contain at most {MAX_TESTED_PIN_BINDING_MEMBERS} {label}")
    for index, identity in enumerate(values):
        _content_identity(identity, f"{path}[{index}]")
    uris = tuple(identity.uri for identity in values)
    unique(uris, path, label)
    if uris != tuple(sorted(uris)):
        fail(path, "must use canonical identity order")
    return values


@dataclass(frozen=True, slots=True)
class TestedPinBindingParticipant:
    """One participant pin of a tested-pin binding and its exact lock identity."""

    pin_identity: ContentIdentity
    lock_identity: ContentIdentity

    def __post_init__(self) -> None:
        _content_identity(self.pin_identity, "TestedPinBindingParticipant.pin_identity")
        _content_identity(
            self.lock_identity, "TestedPinBindingParticipant.lock_identity"
        )

    def to_dict(self) -> dict[str, str]:
        return {"pin": self.pin_identity.uri, "lock": self.lock_identity.uri}

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "TestedPinBindingParticipant"
    ) -> TestedPinBindingParticipant:
        data = fields(value, path=path, required=frozenset({"pin", "lock"}))
        return cls(
            pin_identity=_content_identity_uri(data["pin"], f"{path}.pin"),
            lock_identity=_content_identity_uri(data["lock"], f"{path}.lock"),
        )


@dataclass(frozen=True, slots=True)
class TestedPinBinding:
    """Typed correspondence a receipt names as ``tested-pin-binding`` evidence.

    The canonical identity covers every field: the consumer contract, its subject
    correspondence and the exact tested receipt subject, the tested pin and its
    ordered plan, the project revision, every participant pin with its
    lock, the policy, runner, request and command identities, and the exact
    artifact and resolved-SBOM sets. Native-step coverage is ``unknown``, the only
    state producible today, so a binding records provenance and never authorizes
    skipping native work.

    Naming a binding identity in a receipt is not an attestation: it neither
    signs nor upgrades the receipt, and no existing receipt is rewritten. This
    document is distinct from the dispatch trust key
    ``pinned_test_dispatch.tested_pin_binding_identity`` (receipt plus plan).
    """

    consumer_contract_identity: ContentIdentity
    subject_correspondence: str
    tested_subject_identity: ContentIdentity
    pin_identity: ContentIdentity
    pin_kind: str
    pin_coordinate: str
    plan_identity: ContentIdentity
    project_id: str
    project_revision_identity: ContentIdentity
    participants: tuple[TestedPinBindingParticipant, ...]
    lifecycle_policy_identity: ContentIdentity | None
    receipt_policy_identity: ContentIdentity | None
    runner_identity: ContentIdentity
    lifecycle_request_identity: ContentIdentity | None
    lifecycle_command_identity: ContentIdentity | None
    artifact_identities: tuple[ContentIdentity, ...]
    resolved_sbom_identities: tuple[ContentIdentity, ...]
    native_step_coverage: str

    SCHEMA: ClassVar[str] = TESTED_PIN_BINDING_SCHEMA

    def __post_init__(self) -> None:
        path = "TestedPinBinding"
        for name in (
            "consumer_contract_identity",
            "tested_subject_identity",
            "pin_identity",
            "plan_identity",
            "project_revision_identity",
            "runner_identity",
        ):
            _content_identity(getattr(self, name), f"{path}.{name}")
        for name in (
            "lifecycle_policy_identity",
            "receipt_policy_identity",
            "lifecycle_request_identity",
            "lifecycle_command_identity",
        ):
            _optional_content_identity(getattr(self, name), f"{path}.{name}")
        correspondence = string_value(
            self.subject_correspondence, f"{path}.subject_correspondence"
        )
        if correspondence not in TESTED_PIN_BINDING_SUBJECT_CORRESPONDENCES:
            allowed = ", ".join(sorted(TESTED_PIN_BINDING_SUBJECT_CORRESPONDENCES))
            fail(f"{path}.subject_correspondence", f"must be one of: {allowed}")
        subject_is_pin = self.tested_subject_identity == self.pin_identity
        if correspondence == TESTED_PIN_BINDING_SUBJECT_PIN and not subject_is_pin:
            fail(
                f"{path}.tested_subject_identity",
                "must be the tested pin under the pin subject correspondence",
            )
        if correspondence in _RECOMPUTED_SUBJECT_CORRESPONDENCES and subject_is_pin:
            fail(
                f"{path}.tested_subject_identity",
                "must be the aggregate receipt, not the pin, under the Standard "
                "aggregate subject correspondence",
            )
        kind = string_value(self.pin_kind, f"{path}.pin_kind")
        if kind not in TESTED_PIN_BINDING_PIN_KINDS:
            allowed = ", ".join(sorted(TESTED_PIN_BINDING_PIN_KINDS))
            fail(f"{path}.pin_kind", f"must be one of: {allowed}")
        string_value(self.pin_coordinate, f"{path}.pin_coordinate")
        string_value(self.project_id, f"{path}.project_id")
        if not isinstance(self.participants, tuple):
            fail(f"{path}.participants", "must be a tuple")
        if len(self.participants) > MAX_TESTED_PIN_BINDING_MEMBERS:
            fail(
                f"{path}.participants",
                f"must contain at most {MAX_TESTED_PIN_BINDING_MEMBERS} participants",
            )
        for index, participant in enumerate(self.participants):
            if not isinstance(participant, TestedPinBindingParticipant):
                fail(
                    f"{path}.participants[{index}]",
                    "must be a TestedPinBindingParticipant",
                )
        pins = tuple(item.pin_identity.uri for item in self.participants)
        unique(pins, f"{path}.participants", "participant pins")
        if pins != tuple(sorted(pins)):
            fail(f"{path}.participants", "must use canonical participant-pin order")
        _identity_set(
            self.artifact_identities, f"{path}.artifact_identities", "artifacts"
        )
        _identity_set(
            self.resolved_sbom_identities,
            f"{path}.resolved_sbom_identities",
            "resolved SBOMs",
        )
        coverage = string_value(
            self.native_step_coverage, f"{path}.native_step_coverage"
        )
        if coverage not in TESTED_PIN_BINDING_COVERAGE_STATES:
            allowed = ", ".join(sorted(TESTED_PIN_BINDING_COVERAGE_STATES))
            fail(f"{path}.native_step_coverage", f"must be one of: {allowed}")

    @property
    def identity(self) -> ContentIdentity:
        return contract_identity(self)

    def to_dict(self) -> dict[str, Any]:
        def optional(identity: ContentIdentity | None) -> str | None:
            return None if identity is None else identity.uri

        return {
            "schema": self.SCHEMA,
            "consumer_contract": self.consumer_contract_identity.uri,
            "subject_correspondence": self.subject_correspondence,
            "tested_subject": self.tested_subject_identity.uri,
            "pin": {
                "identity": self.pin_identity.uri,
                "kind": self.pin_kind,
                "coordinate": self.pin_coordinate,
            },
            "plan": self.plan_identity.uri,
            "project": self.project_id,
            "project_revision": self.project_revision_identity.uri,
            "participants": [item.to_dict() for item in self.participants],
            "lifecycle_policy": optional(self.lifecycle_policy_identity),
            "receipt_policy": optional(self.receipt_policy_identity),
            "runner": self.runner_identity.uri,
            "lifecycle_request": optional(self.lifecycle_request_identity),
            "lifecycle_command": optional(self.lifecycle_command_identity),
            "artifacts": [identity.uri for identity in self.artifact_identities],
            "resolved_sboms": [
                identity.uri for identity in self.resolved_sbom_identities
            ],
            "native_step_coverage": self.native_step_coverage,
        }

    @classmethod
    def from_dict(
        cls, value: Any, *, path: str = "TestedPinBinding"
    ) -> TestedPinBinding:
        data = contract_fields(
            value,
            path=path,
            schema_uri=cls.SCHEMA,
            required=frozenset(
                {
                    "consumer_contract",
                    "subject_correspondence",
                    "tested_subject",
                    "pin",
                    "plan",
                    "project",
                    "project_revision",
                    "participants",
                    "lifecycle_policy",
                    "receipt_policy",
                    "runner",
                    "lifecycle_request",
                    "lifecycle_command",
                    "artifacts",
                    "resolved_sboms",
                    "native_step_coverage",
                }
            ),
        )
        pin = fields(
            data["pin"],
            path=f"{path}.pin",
            required=frozenset({"identity", "kind", "coordinate"}),
        )

        def identities(name: str) -> tuple[ContentIdentity, ...]:
            return tuple(
                _content_identity_uri(identity, f"{path}.{name}[{index}]")
                for index, identity in enumerate(
                    list_value(data[name], f"{path}.{name}")
                )
            )

        return cls(
            consumer_contract_identity=_content_identity_uri(
                data["consumer_contract"], f"{path}.consumer_contract"
            ),
            subject_correspondence=string_value(
                data["subject_correspondence"], f"{path}.subject_correspondence"
            ),
            tested_subject_identity=_content_identity_uri(
                data["tested_subject"], f"{path}.tested_subject"
            ),
            pin_identity=_content_identity_uri(pin["identity"], f"{path}.pin.identity"),
            pin_kind=string_value(pin["kind"], f"{path}.pin.kind"),
            pin_coordinate=string_value(pin["coordinate"], f"{path}.pin.coordinate"),
            plan_identity=_content_identity_uri(data["plan"], f"{path}.plan"),
            project_id=string_value(data["project"], f"{path}.project"),
            project_revision_identity=_content_identity_uri(
                data["project_revision"], f"{path}.project_revision"
            ),
            participants=tuple(
                TestedPinBindingParticipant.from_dict(
                    item, path=f"{path}.participants[{index}]"
                )
                for index, item in enumerate(
                    list_value(data["participants"], f"{path}.participants")
                )
            ),
            lifecycle_policy_identity=_optional_content_identity_uri(
                data["lifecycle_policy"], f"{path}.lifecycle_policy"
            ),
            receipt_policy_identity=_optional_content_identity_uri(
                data["receipt_policy"], f"{path}.receipt_policy"
            ),
            runner_identity=_content_identity_uri(data["runner"], f"{path}.runner"),
            lifecycle_request_identity=_optional_content_identity_uri(
                data["lifecycle_request"], f"{path}.lifecycle_request"
            ),
            lifecycle_command_identity=_optional_content_identity_uri(
                data["lifecycle_command"], f"{path}.lifecycle_command"
            ),
            artifact_identities=identities("artifacts"),
            resolved_sbom_identities=identities("resolved_sboms"),
            native_step_coverage=string_value(
                data["native_step_coverage"], f"{path}.native_step_coverage"
            ),
        )


def require_tested_pin_binding(
    receipt: ProjectTestReceipt,
    binding: TestedPinBinding,
    *,
    subject_correspondence: str,
    aggregate_receipt_identity: ContentIdentity | None = None,
) -> TestedPinBinding:
    """Require ``binding`` on the explicitly qualified tested-pin-binding path.

    Ordinary receipt reading, policy admission and promotion never call this, so
    receipts without the evidence stay valid. Here the receipt must name exactly
    this binding's recomputed identity, its subject must be the binding's tested
    subject, and the binding must agree with the receipt's project, revision,
    runner, plan, request and command.

    The caller states the subject correspondence its consumer contract uses; it is
    never inferred from the binding. Under ``pin`` the subject is the tested pin.
    Under ``standard-aggregate-receipt`` the caller must also supply the aggregate
    receipt identity it recomputed, and the subject must equal it. This is a
    structural correspondence check; it is not signature or trust verification.
    """

    if not isinstance(receipt, ProjectTestReceipt):
        fail("require_tested_pin_binding.receipt", "must be a ProjectTestReceipt")
    if not isinstance(binding, TestedPinBinding):
        fail("require_tested_pin_binding.binding", "must be a TestedPinBinding")
    if subject_correspondence not in TESTED_PIN_BINDING_SUBJECT_CORRESPONDENCES:
        allowed = ", ".join(sorted(TESTED_PIN_BINDING_SUBJECT_CORRESPONDENCES))
        fail(
            "require_tested_pin_binding.subject_correspondence",
            f"must be one of: {allowed}",
        )
    evidence = {item.kind: item.identity for item in receipt.evidence}
    path = (
        f"ProjectTestReceipt.evidence.{PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND}"
    )
    named = evidence.get(PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND)
    if named is None:
        fail(path, "is required on the tested-pin-binding path")
    if named != binding.identity:
        fail(path, "does not identify the recomputed tested-pin binding")
    if binding.subject_correspondence != subject_correspondence:
        fail(
            "TestedPinBinding.subject_correspondence",
            "does not match the consumer contract's subject correspondence",
        )
    if subject_correspondence in _RECOMPUTED_SUBJECT_CORRESPONDENCES:
        _content_identity(
            aggregate_receipt_identity,
            "require_tested_pin_binding.aggregate_receipt_identity",
        )
        if binding.tested_subject_identity != aggregate_receipt_identity:
            fail(
                "TestedPinBinding.tested_subject_identity",
                "does not match the recomputed Standard aggregate receipt",
            )
    elif aggregate_receipt_identity is not None:
        fail(
            "require_tested_pin_binding.aggregate_receipt_identity",
            "applies only to the Standard aggregate subject correspondence",
        )
    if receipt.subject_identity != binding.tested_subject_identity:
        fail(
            "ProjectTestReceipt.subject_identity",
            "does not match the binding's tested subject",
        )
    if binding.project_id != receipt.project_id:
        fail("TestedPinBinding.project_id", "does not match the receipt project")
    if binding.project_revision_identity != receipt.project_revision_identity:
        fail(
            "TestedPinBinding.project_revision_identity",
            "does not match the receipt project revision",
        )
    correspondences = {
        PROJECT_TEST_RUNNER_EVIDENCE_KIND: binding.runner_identity,
        "lifecycle-plan": binding.plan_identity,
        "lifecycle-request": binding.lifecycle_request_identity,
        "lifecycle-command": binding.lifecycle_command_identity,
    }
    for kind, expected in correspondences.items():
        if evidence.get(kind) != expected:
            fail(
                f"TestedPinBinding.{kind}",
                "does not match the receipt's typed evidence",
            )
    return binding


__all__ = [
    "MAX_PROJECT_TEST_EVIDENCE",
    "MAX_TESTED_PIN_BINDING_MEMBERS",
    "PROJECT_TEST_EVIDENCE_KINDS",
    "PROJECT_TEST_OUTCOME_PASSED",
    "PROJECT_TEST_POLICY_EVIDENCE_KINDS",
    "PROJECT_TEST_RECEIPT_FULL_MATRIX_PATTERNS",
    "PROJECT_TEST_RECEIPT_POLICY_SCHEMA",
    "PROJECT_TEST_RECEIPT_FINALIZATION_BOUNDARY",
    "PROJECT_TEST_RECEIPT_FINALIZED_CANDIDATE_SCHEMA",
    "PROJECT_TEST_RECEIPT_PROVISIONAL_SCHEMA",
    "PROJECT_TEST_RECEIPT_SCHEMA",
    "PROJECT_TEST_RECEIPT_TIERS",
    "PROJECT_TEST_RUNNER_EVIDENCE_KIND",
    "PROJECT_TEST_SUITE_KIND",
    "PROJECT_TEST_TESTED_PIN_BINDING_EVIDENCE_KIND",
    "TESTED_PIN_BINDING_COVERAGE_STATES",
    "TESTED_PIN_BINDING_COVERAGE_UNKNOWN",
    "TESTED_PIN_BINDING_PIN_KINDS",
    "TESTED_PIN_BINDING_SCHEMA",
    "TESTED_PIN_BINDING_SUBJECT_CORRESPONDENCES",
    "TESTED_PIN_BINDING_SUBJECT_PIN",
    "TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE",
    "TESTED_PIN_BINDING_SUBJECT_STANDARD_AGGREGATE",
    "ProjectTestEvidence",
    "ProjectTestReceipt",
    "ProjectTestReceiptFinalizedCandidate",
    "ProjectTestReceiptPolicy",
    "ProjectTestReceiptProvisional",
    "ProjectTestReceiptScope",
    "ProjectTestSummary",
    "TestedPinBinding",
    "TestedPinBindingParticipant",
    "require_tested_pin_binding",
]
