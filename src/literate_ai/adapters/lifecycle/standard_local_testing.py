"""Generated test execution, observation parsing, and transferred test admission."""

from __future__ import annotations

import json

from literate_ai.application.standard_project_lifecycle import (
    StandardComponentBuildPlan,
)
from literate_ai.contracts import (
    StandardBuildEvidence,
    StandardEntrypointGeneratedTestEvidence,
    StandardGeneratedTestCaseEvidence,
    StandardGeneratedTestExecutionEvidence,
)
from literate_ai.contracts.executable_components import (
    ArtifactExport,
    ComponentCommandContract,
    ComponentCommandPhase,
)
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.generated_tests import ValidatedGeneratedTestSuite

from .standard_local_types import (
    _GENERATED_TEST_PROTOCOL_FAILURE_PREFIXES,
    GeneratedCandidateCommandError,
    LocalStandardLifecycleError,
    _call_local_tree_identity,
)


class _StandardLocalTestingMixin:
    """Generated test execution, observation parsing, and transferred test admission."""

    def test(
        self, plan: StandardComponentBuildPlan, exports: tuple[ArtifactExport, ...]
    ) -> StandardGeneratedTestExecutionEvidence:
        self._require_command_phase(ComponentCommandPhase.TEST)
        try:
            return self._test_locked(plan, exports)
        except LocalStandardLifecycleError as error:
            if isinstance(error, GeneratedCandidateCommandError):
                attributed = error
            elif str(error).startswith(_GENERATED_TEST_PROTOCOL_FAILURE_PREFIXES):
                attributed = GeneratedCandidateCommandError(
                    "generated-test.failed", str(error)
                )
            else:
                attributed = error
            self._record_failure_diagnostic(
                plan.component_revision.uri,
                f"{type(attributed).__name__}: {attributed}",
            )
            if attributed is error:
                raise
            raise attributed from error
        except Exception as error:
            self._record_failure_diagnostic(
                plan.component_revision.uri, f"{type(error).__name__}: {error}"
            )
            raise

    def _test_locked(
        self, plan: StandardComponentBuildPlan, exports: tuple[ArtifactExport, ...]
    ) -> StandardGeneratedTestExecutionEvidence:
        contract = self._contract(plan.component_revision)
        if contract.is_multi_entrypoint:
            return self._test_multiple_entrypoints(plan, exports, contract)
        providers = self._intent_artifacts_for_plan(plan)
        artifact = self._artifact_paths[exports[0].identity.uri]
        before = _call_local_tree_identity(artifact)
        source = self.source_trees.resolve(plan.request.source_tree_identity)
        result = self._run_locked(
            contract,
            ComponentCommandPhase.TEST,
            source_root=source,
            object_root=artifact,
            artifact_root=artifact,
            export_path=artifact / contract.artifact_export.export_id,
            providers=providers,
        )
        if _call_local_tree_identity(artifact) != before:
            raise LocalStandardLifecycleError("test command mutated the built artifact")
        build = self._build_evidence_for_exports(exports)
        source_custody = self.source_trees.evidence(plan.request.source_tree_identity)
        suite = source_custody.generated_test_suite
        process_observation = self._process_observation(
            result, phase="generated-test", plan_identity=plan.identity
        )
        try:
            test_result = json.loads(result.stdout)
        except (json.JSONDecodeError, TypeError) as exc:
            raise LocalStandardLifecycleError(
                "generated-test runner did not emit attributable case results"
            ) from exc
        raw_cases = test_result.get("cases") if isinstance(test_result, dict) else None
        if (
            not isinstance(test_result, dict)
            or set(test_result) != {"schema", "cases"}
            or test_result.get("schema") != "literate-ai/generated-test-results@1"
            or not isinstance(raw_cases, list)
        ):
            raise LocalStandardLifecycleError(
                "generated-test runner emitted an invalid case result protocol"
            )
        observed_cases: dict[str, dict[str, object]] = {}
        for raw_case in raw_cases:
            if (
                not isinstance(raw_case, dict)
                or set(raw_case) != {"case_id", "outcome"}
                or not isinstance(raw_case.get("case_id"), str)
                or raw_case.get("outcome") != "passed"
                or raw_case["case_id"] in observed_cases
            ):
                raise LocalStandardLifecycleError(
                    "generated-test runner emitted an invalid or failed case result"
                )
            observed_cases[raw_case["case_id"]] = raw_case
        if set(observed_cases) != set(suite.case_ids):
            raise LocalStandardLifecycleError(
                "generated-test runner did not execute every and only selected case"
            )
        cases_with_identities = tuple(
            sorted(
                (
                    (
                        self._record_evidence(
                            {
                                "schema": "literate-ai/generated-test-case@1",
                                "case_id": case.case_id,
                                "category": case.category,
                                "specification_refs": list(case.specification_refs),
                                "arguments": list(case.arguments),
                                "expected_result": case.expected_result,
                            }
                        ),
                        case,
                    )
                    for case in suite.cases
                ),
                key=lambda item: item[0].uri,
            )
        )
        cases = tuple(
            StandardGeneratedTestCaseEvidence(
                case.case_id,
                case_identity,
                self._record_evidence(
                    {
                        "schema": "literate-ai/generated-test-case-observation@1",
                        "observation_kind": "attributed-suite-case",
                        "suite_process_observation_identity": process_observation.uri,
                        "case_identity": case_identity.uri,
                        "case_result": observed_cases[case.case_id],
                    }
                ),
            )
            for case_identity, case in cases_with_identities
        )
        runner_identity = self._phase_runner_identity(
            contract, ComponentCommandPhase.TEST
        )
        evidence = StandardGeneratedTestExecutionEvidence(
            component_revision=plan.component_revision,
            generated_test_suite_identity=ContentIdentity.parse_uri(
                suite.content_identity
            ),
            build_evidence_identity=build.identity,
            export_identities=build.export_identities,
            runner_identity=runner_identity,
            test_custody_identity=self._record_evidence(
                {
                    "schema": "literate-ai/local-generated-test-custody@1",
                    "source_custody_identity": source_custody.identity.uri,
                    "suite_identity": suite.content_identity,
                    "runner_identity": runner_identity.uri,
                }
            ),
            selected_case_identities=tuple(item[0] for item in cases_with_identities),
            cases=cases,
            selected_count=len(cases),
            executed_count=len(cases),
            passed_count=len(cases),
        )
        if self._evidence_recorder is not None:
            self._record_evidence(evidence.to_dict())
            for unit in evidence.entrypoint_evidence or ():
                self._record_evidence(unit.to_dict())
        self._test_evidence[evidence.identity.uri] = evidence
        return evidence

    def build_evidence_for_test(self, plan, exports) -> StandardBuildEvidence:
        """Read registered BUILD evidence under current TEST input authority."""
        self.build_execution_inputs(plan)
        build = self._build_evidence_for_exports(exports)
        if (
            build.build_plan_identity != plan.identity
            or build.component_revision != plan.component_revision
            or build.source_tree_identity != plan.request.source_tree_identity
        ):
            raise LocalStandardLifecycleError(
                "TEST requires current registered BUILD evidence"
            )
        return build

    def admit_transferred_tests(
        self, *, plan, exports, evidence, records, admission_guard
    ) -> StandardGeneratedTestExecutionEvidence:
        """Register verified TEST custody without granting a local command phase."""
        from literate_ai.adapters.action_build_limits import (
            MAX_BUILD_EVIDENCE_BYTES,
            MAX_BUILD_EVIDENCE_RECORDS,
        )
        from literate_ai.adapters.qualification_capture import (
            QualificationEvidenceReader,
        )
        from literate_ai.adapters.standard_test_admission import (
            verify_transferred_tests,
        )

        if not callable(admission_guard) or not isinstance(
            evidence, StandardGeneratedTestExecutionEvidence
        ):
            raise TypeError("transferred TEST requires typed evidence and a live guard")
        self.retained_evidence_records()
        admission_guard()
        inputs = self.build_execution_inputs(plan)
        build = self._build_evidence_for_exports(exports)
        source_custody = self.source_trees.evidence(plan.request.source_tree_identity)
        contract = self._contract(plan.component_revision)
        reader = QualificationEvidenceReader(
            records,
            max_bytes=MAX_BUILD_EVIDENCE_BYTES,
            max_records=MAX_BUILD_EVIDENCE_RECORDS,
        )
        verify_transferred_tests(
            reader,
            plan=plan,
            build=build,
            source_custody=source_custody,
            contract=contract,
            evidence=evidence,
        )
        for identity, content in records:
            self.retain_evidence_record(identity, content)
        admission_guard()
        if (
            self.build_execution_inputs(plan) != inputs
            or self._build_evidence_for_exports(exports) != build
            or self.source_trees.evidence(plan.request.source_tree_identity)
            != source_custody
            or self._contract(plan.component_revision) != contract
        ):
            raise LocalStandardLifecycleError("transferred TEST authority changed")
        admission_guard()
        self._test_evidence[evidence.identity.uri] = evidence
        return evidence

    def _generated_test_case_membership(
        self,
        suite: ValidatedGeneratedTestSuite,
    ) -> tuple[tuple[ContentIdentity, object], ...]:
        return tuple(
            sorted(
                (
                    (
                        self._record_evidence(
                            {
                                "schema": "literate-ai/generated-test-case@1",
                                "case_id": case.case_id,
                                "category": case.category,
                                "specification_refs": list(case.specification_refs),
                                "arguments": list(case.arguments),
                                "expected_result": case.expected_result,
                            }
                        ),
                        case,
                    )
                    for case in suite.cases
                ),
                key=lambda item: item[0].uri,
            )
        )

    @staticmethod
    def _parse_generated_test_observation(
        stdout: str, suite: ValidatedGeneratedTestSuite
    ) -> dict[str, dict[str, object]]:
        try:
            test_result = json.loads(stdout)
        except (json.JSONDecodeError, TypeError) as exc:
            raise LocalStandardLifecycleError(
                "generated-test runner did not emit attributable case results"
            ) from exc
        raw_cases = test_result.get("cases") if isinstance(test_result, dict) else None
        if (
            not isinstance(test_result, dict)
            or set(test_result) != {"schema", "cases"}
            or test_result.get("schema") != "literate-ai/generated-test-results@1"
            or not isinstance(raw_cases, list)
        ):
            raise LocalStandardLifecycleError(
                "generated-test runner emitted an invalid case result protocol"
            )
        observed: dict[str, dict[str, object]] = {}
        for raw_case in raw_cases:
            if (
                not isinstance(raw_case, dict)
                or set(raw_case) != {"case_id", "outcome"}
                or not isinstance(raw_case.get("case_id"), str)
                or raw_case.get("outcome") != "passed"
                or raw_case["case_id"] in observed
            ):
                raise LocalStandardLifecycleError(
                    "generated-test runner emitted an invalid or failed case result"
                )
            observed[raw_case["case_id"]] = raw_case
        if set(observed) != set(suite.case_ids):
            raise LocalStandardLifecycleError(
                "generated-test runner did not execute every and only selected case"
            )
        return observed

    def _test_multiple_entrypoints(
        self,
        plan: StandardComponentBuildPlan,
        exports: tuple[ArtifactExport, ...],
        contract: ComponentCommandContract,
    ) -> StandardGeneratedTestExecutionEvidence:
        providers = self._intent_artifacts_for_plan(plan)
        by_export_id = {item.export_id: item for item in exports}
        entrypoints = tuple(
            sorted(
                contract.entrypoint_command_contracts(),
                key=lambda item: item.deployment_unit,
            )
        )
        expected_ids = {item.artifact_export.export_id for item in entrypoints}
        if set(by_export_id) != expected_ids:
            raise LocalStandardLifecycleError(
                "multi-entrypoint test requires every and only declared export"
            )
        artifact_roots = {
            self._artifact_paths[item.identity.uri].resolve(strict=True)
            for item in exports
        }
        if len(artifact_roots) != 1:
            raise LocalStandardLifecycleError(
                "multi-entrypoint exports do not share one artifact custody root"
            )
        artifact = next(iter(artifact_roots))
        before = _call_local_tree_identity(artifact)
        source = self.source_trees.resolve(plan.request.source_tree_identity)
        source_custody = self.source_trees.evidence(plan.request.source_tree_identity)
        suite = source_custody.generated_test_suite
        case_membership = self._generated_test_case_membership(suite)
        unit_evidence: list[StandardEntrypointGeneratedTestEvidence] = []
        aggregate_cases: list[StandardGeneratedTestCaseEvidence] = []
        for entrypoint in entrypoints:
            export = by_export_id[entrypoint.artifact_export.export_id]
            result = self._run_locked(
                contract,
                ComponentCommandPhase.TEST,
                source_root=source,
                object_root=artifact,
                artifact_root=artifact,
                export_path=artifact / export.export_id,
                providers=providers,
                entrypoint_contract=entrypoint,
            )
            observed = self._parse_generated_test_observation(result.stdout, suite)
            process_observation = self._process_observation(
                result,
                phase=f"generated-test:{entrypoint.deployment_unit}",
                plan_identity=plan.identity,
            )
            cases = tuple(
                StandardGeneratedTestCaseEvidence(
                    case.case_id,
                    case_identity,
                    self._record_evidence(
                        {
                            "schema": "literate-ai/generated-test-case-observation@1",
                            "observation_kind": "attributed-entrypoint-suite-case",
                            "entrypoint_identity": entrypoint.entrypoint_identity.uri,
                            "suite_process_observation_identity": (
                                process_observation.uri
                            ),
                            "case_identity": case_identity.uri,
                            "case_result": observed[case.case_id],
                        }
                    ),
                )
                for case_identity, case in case_membership
            )
            runner_identity = entrypoint.tool_binding(
                ComponentCommandPhase.TEST
            ).toolchain_identity
            custody_identity = self._record_evidence(
                {
                    "schema": "literate-ai/local-entrypoint-generated-test-custody@1",
                    "source_custody_identity": source_custody.identity.uri,
                    "suite_identity": suite.content_identity,
                    "entrypoint_identity": entrypoint.entrypoint_identity.uri,
                    "export_identity": export.identity.uri,
                    "runner_identity": runner_identity.uri,
                }
            )
            unit_evidence.append(
                StandardEntrypointGeneratedTestEvidence(
                    entrypoint_identity=entrypoint.entrypoint_identity,
                    deployment_unit=entrypoint.deployment_unit,
                    export_identity=export.identity,
                    command_identity=entrypoint.command(
                        ComponentCommandPhase.TEST
                    ).identity,
                    runner_identity=runner_identity,
                    process_observation_identity=process_observation,
                    test_custody_identity=custody_identity,
                    selected_case_identities=tuple(item[0] for item in case_membership),
                    cases=cases,
                    selected_count=len(cases),
                    executed_count=len(cases),
                    passed_count=len(cases),
                )
            )
            for case in cases:
                aggregate_identity = self._record_evidence(
                    {
                        "schema": "literate-ai/entrypoint-generated-test-case@1",
                        "entrypoint_identity": entrypoint.entrypoint_identity.uri,
                        "case_identity": case.case_identity.uri,
                    }
                )
                aggregate_cases.append(
                    StandardGeneratedTestCaseEvidence(
                        f"{entrypoint.entrypoint_identity.digest[:16]}:"
                        f"{case.case_id[:220]}",
                        aggregate_identity,
                        case.observation_identity,
                    )
                )
        if _call_local_tree_identity(artifact) != before:
            raise LocalStandardLifecycleError("test command mutated the built artifact")
        aggregate_case_tuple = tuple(
            sorted(aggregate_cases, key=lambda item: item.case_identity.uri)
        )
        build = self._build_evidence_for_exports(exports)
        units = tuple(unit_evidence)
        evidence = StandardGeneratedTestExecutionEvidence(
            component_revision=plan.component_revision,
            generated_test_suite_identity=ContentIdentity.parse_uri(
                suite.content_identity
            ),
            build_evidence_identity=build.identity,
            export_identities=build.export_identities,
            runner_identity=self._record_evidence(
                {
                    "schema": "literate-ai/multi-entrypoint-test-runners@1",
                    "entrypoint_evidence": [item.identity.uri for item in units],
                }
            ),
            test_custody_identity=self._record_evidence(
                {
                    "schema": "literate-ai/multi-entrypoint-test-custody@1",
                    "entrypoint_evidence": [item.identity.uri for item in units],
                }
            ),
            selected_case_identities=tuple(
                item.case_identity for item in aggregate_case_tuple
            ),
            cases=aggregate_case_tuple,
            selected_count=len(aggregate_case_tuple),
            executed_count=len(aggregate_case_tuple),
            passed_count=len(aggregate_case_tuple),
            entrypoint_evidence=units,
        )
        if self._evidence_recorder is not None:
            self._record_evidence(evidence.to_dict())
            for unit in evidence.entrypoint_evidence or ():
                self._record_evidence(unit.to_dict())
        self._test_evidence[evidence.identity.uri] = evidence
        return evidence
