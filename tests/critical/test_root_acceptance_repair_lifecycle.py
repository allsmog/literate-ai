"""Critical lifecycle, budget, custody, prompt-isolation, and capture tests."""

from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from literate_ai.adapters.candidate_repair import (
    FilesystemStandardCandidateRepairAdapter,
)
from literate_ai.adapters.qualification_capture import (
    QualificationCaptureError,
    QualificationEvidenceReader,
    QualificationEvidenceRecorder,
    capture_lifecycle_records,
    reopen_qualification_lifecycle,
)
from literate_ai.application.component_generation_context import (
    PreparedComponentGenerationRequest,
)
from literate_ai.application.root_acceptance_repair import (
    LiveNativeRootAcceptanceRejection,
    construct_live_root_acceptance_rejection,
)
from literate_ai.application.standard_project_lifecycle import (
    StandardSourceCacheMembership,
)
from literate_ai.contracts import (
    ComponentLock,
    StandardLifecycleCheckpointOutcome,
    StandardLifecycleStage,
    StandardNodeFailurePhase,
    StandardSourceAdmissionEvidence,
    StandardSourceAdmissionMembership,
    StandardSourceSelectorScope,
    StandardSourceSelectorSet,
    StandardSourceTestResult,
)
from literate_ai.contracts.executable_components import (
    NATIVE_ROOT_VALUE_MISMATCH_CODE,
    NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
    CandidateAttemptChainDisposition,
    CandidateRepairDiagnostic,
    NativeRootAcceptanceRejectionClass,
    NativeRootAcceptanceRejectionEvidence,
    NativeRootAcceptanceRepairDisposition,
    NativeRootAcceptanceRepairOutcome,
    SourceGenerationResumeCandidate,
)
from literate_ai.contracts.identity import ContentIdentity, canonical_identity
from tests.support import fixtures_test_standard_project_lifecycle as fx
from tests.support.fixtures_test_component_execution_planning import _diamond_lock
from tests.support.fixtures_test_component_generation_scheduling import (
    _decision,
    _names,
    _prepared_execution,
)


def _id(label: str) -> ContentIdentity:
    return canonical_identity({"root-acceptance-repair-critical": label})


class _LiveRootAcceptanceRejectionError(RuntimeError):
    code = NATIVE_ROOT_VALUE_MISMATCH_CODE

    def __init__(self, message: str, *, live_rejection: object) -> None:
        super().__init__(message)
        self.live_rejection = live_rejection


class _ProtocolRejectionError(RuntimeError):
    code = "component_acceptance.capability_mismatch"


class _MutableClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class _RootRepairPorts(fx.LifecyclePorts):
    def __init__(
        self,
        execution,
        names,
        *,
        build_rejections: int = 0,
        root_rejections: int = 0,
        rejection_class: NativeRootAcceptanceRejectionClass = (
            NativeRootAcceptanceRejectionClass.VALUE_MISMATCH
        ),
        code: str = NATIVE_ROOT_VALUE_MISMATCH_CODE,
        sanitized_feedback: str = NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
        tamper_package_binding: bool = False,
        tamper_authority_binding: bool = False,
        revalidate_error: Exception | None = None,
        revalidate_fail_on_call: int | None = None,
        raise_protocol_error: bool = False,
        raise_forged_rejection: bool = False,
        raise_decoded_evidence: bool = False,
        raise_runtime_error: bool = False,
        retained_disposition: bool = False,
        advance_clock_on_reject: tuple[_MutableClock, int] | None = None,
        sensitive_message: str | None = None,
    ) -> None:
        super().__init__(execution, names)
        self.build_rejections = build_rejections
        self.root_rejections = root_rejections
        self.rejection_class = rejection_class
        self.code = code
        self.sanitized_feedback = sanitized_feedback
        self.tamper_package_binding = tamper_package_binding
        self.tamper_authority_binding = tamper_authority_binding
        self.revalidate_error = revalidate_error
        self.revalidate_fail_on_call = revalidate_fail_on_call
        self.raise_protocol_error = raise_protocol_error
        self.raise_forged_rejection = raise_forged_rejection
        self.raise_decoded_evidence = raise_decoded_evidence
        self.raise_runtime_error = raise_runtime_error
        self.retained_disposition = retained_disposition
        self.advance_clock_on_reject = advance_clock_on_reject
        self.sensitive_message = sensitive_message
        self.revalidate_calls = 0
        self.generated_prompts: list[bytes] = []
        self.generated_workspaces: list[str] = []
        self.generated_nodes: list[str] = []
        self.published_sources: list[str] = []
        self.admitted_calls = 0
        self.receipt_calls = 0
        self._attempt_seq = 0
        self._last_graph_id: ContentIdentity | None = None
        self._last_link_id: ContentIdentity | None = None

    def __call__(self, prepared):
        self._attempt_seq += 1
        self.generated_prompts.append(prepared.request.prompt)
        self.generated_workspaces.append(prepared.workspace.locator)
        name = self.names[prepared.plan.component_revision.uri]
        self.generated_nodes.append(name)
        output = super().__call__(prepared)
        tree_identity, _fb, _fbytes, record_blob, _rbytes = fx._source_record(
            f"{name}-attempt-{self._attempt_seq}"
        )
        candidate = replace(
            output.candidate,
            tree_identity=tree_identity,
            source_bundle_identity=ContentIdentity.parse_uri(record_blob.identity),
        )
        is_retained = (
            self.retained_disposition
            and name == self.names[self.execution.root_revision.uri]
        )
        provenance = replace(
            output.provenance,
            candidate_identity=candidate.identity,
            route_decision_identities=(
                () if is_retained else output.provenance.route_decision_identities
            ),
            model_stage_output_identities=(
                () if is_retained else output.provenance.model_stage_output_identities
            ),
            retained_source_identity=(
                _id("retained-original-source")
                if is_retained
                else output.provenance.retained_source_identity
            ),
        )
        output = replace(
            output,
            candidate=candidate,
            candidate_identity=candidate.identity,
            provenance=provenance,
            provenance_identity=provenance.identity,
        )
        self.generated_outputs[prepared.plan.component_revision.uri] = output
        return output

    def build(self, plan, provider_artifacts):
        name = self.names[plan.component_revision.uri]
        if (
            name == self.names[self.execution.root_revision.uri]
            and self.build_rejections > 0
        ):
            self.build_rejections -= 1
            self._record("build", name)
            raise fx._RepairableBuildError("relative/money.cc: declaration rejected")
        return super().build(plan, provider_artifacts)

    def publish(self, membership):
        self.published_sources.append(self.names[membership.component_revision.uri])
        return super().publish(membership)

    def assemble_project_artifacts(
        self, component_lock, execution_plan, project_build_plan, results
    ):
        graph, link_plan = super().assemble_project_artifacts(
            component_lock, execution_plan, project_build_plan, results
        )
        self._last_graph_id = graph.identity
        self._last_link_id = link_plan.identity
        return graph, link_plan

    def admit(self, results):
        self.admitted_calls += 1
        return super().admit(results)

    def issue(self, receipt):
        self.receipt_calls += 1
        return super().issue(receipt)

    def accept_project_independently(
        self,
        component_lock,
        execution_plan,
        project_build_plan,
        plan,
        result,
        root_test_evidence_identity,
        packaged_execution_evidence_identity,
    ):
        self._record("accept-package")
        if self.raise_runtime_error:
            raise RuntimeError("verifier transport timeout")
        if self.raise_protocol_error:
            raise _ProtocolRejectionError("independent acceptance capability mismatch")
        if self.root_rejections > 0:
            self.root_rejections -= 1
            if self.advance_clock_on_reject is not None:
                clock, seconds = self.advance_clock_on_reject
                clock.advance(seconds)

            def revalidate_current() -> None:
                self.revalidate_calls += 1
                if self.revalidate_error is not None and (
                    self.revalidate_fail_on_call is None
                    or self.revalidate_calls == self.revalidate_fail_on_call
                ):
                    raise self.revalidate_error

            package_result_id = (
                _id("wrong-package-result")
                if self.tamper_package_binding
                else result.identity
            )
            authority_id = (
                _id("wrong-authority")
                if self.tamper_authority_binding
                else component_lock.identity
            )
            message = (
                self.sensitive_message
                or "packaged root independent acceptance value mismatch"
            )
            if self.raise_forged_rejection:
                forged = LiveNativeRootAcceptanceRejection(
                    component_revision=component_lock.root_revision,
                    package_plan_identity=plan.identity,
                    package_result_identity=package_result_id,
                    package_custody_identity=result.identity,
                    target_identity=plan.target_identity,
                    verifier_identity=_id("verifier"),
                    profile_identity=_id("profile"),
                    approved_authority_identity=authority_id,
                    rejection_class=self.rejection_class,
                    code=self.code,
                    failure_evidence_identity=_id(f"fail-{result.identity.uri}"),
                    sanitized_feedback=self.sanitized_feedback,
                    revalidate_current=revalidate_current,
                    _live_token=object(),
                )
                raise _LiveRootAcceptanceRejectionError(message, live_rejection=forged)
            if self.raise_decoded_evidence:
                evidence = NativeRootAcceptanceRejectionEvidence(
                    component_revision=component_lock.root_revision,
                    attempt_index=0,
                    node_attempt_identity=_id("forged-node-attempt"),
                    generation_request_identity=_id("forged-request"),
                    repair_request_identity=None,
                    node_lifecycle_result_identity=_id("forged-node-result"),
                    root_build_result_identity=_id("forged-build-result"),
                    artifact_graph_identity=self._last_graph_id or _id("graph"),
                    link_plan_identity=self._last_link_id or _id("link"),
                    package_plan_identity=plan.identity,
                    package_result_identity=package_result_id,
                    package_custody_identity=result.identity,
                    target_identity=plan.target_identity,
                    verifier_identity=_id("verifier"),
                    profile_identity=_id("profile"),
                    approved_authority_identity=authority_id,
                    run_owner_identity=_id("forged-owner"),
                    deadline_epoch_ms=1_800_000_000_000,
                    rejection_class=NativeRootAcceptanceRejectionClass.VALUE_MISMATCH,
                    code=NATIVE_ROOT_VALUE_MISMATCH_CODE,
                    failure_evidence_identity=_id("forged-fail"),
                    sanitized_feedback=NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
                )
                raise _LiveRootAcceptanceRejectionError(
                    message,
                    live_rejection=NativeRootAcceptanceRejectionEvidence.from_dict(
                        evidence.to_dict()
                    ),
                )
            live = construct_live_root_acceptance_rejection(
                component_revision=component_lock.root_revision,
                package_plan_identity=plan.identity,
                package_result_identity=package_result_id,
                package_custody_identity=result.identity,
                target_identity=plan.target_identity,
                verifier_identity=_id("verifier"),
                profile_identity=_id("profile"),
                approved_authority_identity=authority_id,
                rejection_class=self.rejection_class,
                code=self.code,
                failure_evidence_identity=_id(f"fail-{result.identity.uri}"),
                sanitized_feedback=self.sanitized_feedback,
                revalidate_current=revalidate_current,
            )
            raise _LiveRootAcceptanceRejectionError(message, live_rejection=live)
        return _id(f"independent-acceptance-{result.identity.uri}")


class _RootRepairPort(fx._RepairPort):
    def __init__(self, *, on_prepare=None) -> None:
        super().__init__()
        self.on_prepare = on_prepare
        self.diagnostics: list[CandidateRepairDiagnostic] = []

    def diagnose(self, failure, output):
        if failure.phase is StandardNodeFailurePhase.ACCEPT:
            from types import SimpleNamespace

            diagnostic = FilesystemStandardCandidateRepairAdapter.diagnose(
                SimpleNamespace(
                    _diagnostics={},
                    _pre_build_diagnostics={},
                    _last_root_cause_class={},
                    _failure_history={},
                    _premise_challenge_strike_limit=2,
                    _include_opaque_acceptance_in_tripwire=False,
                    _premise_challenges={},
                ),
                failure,
                output,
            )
        else:
            diagnostic = super().diagnose(failure, output)
        self.diagnostics.append(diagnostic)
        return diagnostic

    def prepare_repair(self, original, diagnostic, predecessor_attempt_identities):
        if self.on_prepare is not None:
            self.on_prepare(len(predecessor_attempt_identities))
        attempt = len(predecessor_attempt_identities)
        prompt = (
            original.request.prompt
            + (
                f"\nrepair-feedback:{diagnostic.sanitized_text}"
                f"\nrepair-diagnostic:{diagnostic.identity.uri}"
                f"\nrepair-predecessor:{predecessor_attempt_identities[-1].uri}"
            ).encode()
        )
        prompt_identity = ContentIdentity.parse_uri(
            f"sha256:{hashlib.sha256(prompt).hexdigest()}"
        )
        request = replace(original.request.request, prompt_identity=prompt_identity)
        workspace = replace(
            original.workspace,
            allocation_identity=_id(f"repair-workspace-{attempt}"),
            locator=f"repair-workspace-{attempt}",
        )
        prepared = replace(
            original,
            request=PreparedComponentGenerationRequest(request, prompt),
            workspace=workspace,
        )
        self.preparations.append(prepared)
        return prepared


def _single_root_fixture():
    lock = fx._single_component_lock(_diamond_lock(), "money")
    execution, requests = _prepared_execution(lock)
    names = _names(lock)
    prepared = fx._prepared_nodes(execution, requests)
    invalidation = _decision(execution, names, "money", ("money",))
    return lock, execution, names, prepared, invalidation


def _two_node_pricing_money_fixture():
    diamond = _diamond_lock()
    by_name = {node.revision.coordinate.name: node for node in diamond.nodes}
    pricing = by_name["pricing"]
    money = by_name["money"]
    authoring_ids = {
        pricing.revision.authoring_identity,
        money.revision.authoring_identity,
    }
    lock = ComponentLock(
        target_name=diamond.target_name,
        target_profile_identity=diamond.target_profile_identity,
        selection_policy_identity=diamond.selection_policy_identity,
        resolver_identity=diamond.resolver_identity,
        root_revision=pricing.revision.identity,
        nodes=(money, pricing),
        edges=tuple(
            edge
            for edge in diamond.edges
            if edge.consumer_revision == pricing.revision.identity
            and edge.provider_revision == money.revision.identity
        ),
        _authorings=tuple(
            item for item in diamond.authorings if item.identity in authoring_ids
        ),
    )
    execution, requests = _prepared_execution(lock)
    names = _names(lock)
    prepared = fx._prepared_nodes(execution, requests)
    invalidation = _decision(execution, names, "pricing", ("money", "pricing"))
    return lock, execution, names, prepared, invalidation


def _make_service(ports, *, repair_port=None, checkpoints=None, clock=None):
    svc = fx._service(
        ports,
        checkpoint_recorder=checkpoints,
        candidate_repair_port=repair_port,
    )
    if clock is not None:
        svc.clock = clock
    return svc


def _cache_membership(component_revision, prepared_node, output, *, label: str):
    req = prepared_node.request.request
    resume = SourceGenerationResumeCandidate(
        output,
        output.identity,
        req.budget.identity,
        req.complexity_decision_identity,
    )
    return StandardSourceCacheMembership(
        component_revision,
        prepared_node.plan.generation_key.identity,
        resume,
        _id(f"{label}-acceptance"),
    )


def _admission_membership(lock, component_revision, prepared_node, output):
    candidate = output.candidate
    req = prepared_node.request.request
    resume = SourceGenerationResumeCandidate(
        output,
        output.identity,
        req.budget.identity,
        req.complexity_decision_identity,
    )
    evidence = StandardSourceAdmissionEvidence(
        component_revision_identity=component_revision,
        component_lock_identity=lock.identity,
        generation_plan_identity=prepared_node.plan.identity,
        generation_key_identity=prepared_node.plan.generation_key.identity,
        recipe_identity=prepared_node.recipe.identity,
        orchestration_request_identity=prepared_node.request.request.identity,
        planned_coding_cli_request_identity=candidate.planned_coding_cli_request_identity,
        flavor_set_identity=_id("flavor-set"),
        skill_closure_identity=_id("skill-closure"),
        source_tree_identity=candidate.tree_identity,
        source_bundle_identity=candidate.source_bundle_identity,
        source_manifest_identity=candidate.source_manifest_identity,
        source_bom_identity=candidate.source_bom_identity,
        generated_test_suite_identity=candidate.generated_test_suite_identity,
        coding_cli_tool_binding_identity=_id("tool-binding"),
        coding_cli_transcript_identity=_id("coding-cli-transcript"),
        generation_provenance_identity=output.provenance.identity,
        test_plan_identity=_id("test-plan"),
        test_results=(
            StandardSourceTestResult(
                _id("admitted-oracle"),
                _id("admitted-result"),
                1,
                1,
                0,
                0,
            ),
        ),
        source_selectors=StandardSourceSelectorSet(
            StandardSourceSelectorScope.TARGET_INDEPENDENT,
            (),
        ),
        framework_distribution_identity=_id("framework-dist"),
        verifier_identity=_id("verifier"),
        admitted_at="2026-12-10T00:00:00Z",
    )
    return StandardSourceAdmissionMembership(resume, evidence)


class RootAcceptanceRepairLifecycleTests(unittest.TestCase):
    def test_single_root_value_mismatch_repairs_with_fresh_workspace_and_admits(
        self,
    ) -> None:
        lock, execution, names, prepared, invalidation = _single_root_fixture()
        ports = _RootRepairPorts(execution, names, root_rejections=1)
        repair = _RootRepairPort()
        checkpoints = fx._CheckpointRecorder()
        service = _make_service(ports, repair_port=repair, checkpoints=checkpoints)

        result = service.execute(
            execution,
            component_lock=lock,
            invalidation=invalidation,
            prepared_nodes=prepared,
        )

        self.assertTrue(result.successful)
        self.assertIsNotNone(result.root_integration)
        self.assertIsNotNone(result.admission_identity)
        self.assertIsNotNone(result.receipt_identity)
        self.assertEqual(ports.admitted_calls, 1)
        self.assertEqual(ports.receipt_calls, 1)
        self.assertEqual(ports.published_sources, ["money"])
        self.assertEqual(len(ports.generated_prompts), 2)
        self.assertNotEqual(ports.generated_prompts[0], ports.generated_prompts[1])
        self.assertNotEqual(
            ports.generated_workspaces[0], ports.generated_workspaces[1]
        )

        history = result.root_acceptance_repair_history
        self.assertIsNotNone(history)
        self.assertEqual(history.outcome, NativeRootAcceptanceRepairOutcome.ACCEPTED)
        self.assertEqual(len(history.records), 1)
        record = history.records[0]
        rejection = record.rejection
        self.assertEqual(rejection.attempt_index, 0)
        self.assertNotEqual(
            rejection.node_attempt_identity, record.rejected_chain_attempt_identity
        )
        self.assertEqual(
            rejection.rejection_class, NativeRootAcceptanceRejectionClass.VALUE_MISMATCH
        )
        self.assertEqual(rejection.code, NATIVE_ROOT_VALUE_MISMATCH_CODE)
        self.assertEqual(
            rejection.sanitized_feedback, NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK
        )
        self.assertEqual(
            record.disposition,
            NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION,
        )
        self.assertIsNotNone(record.replacement_repair_request)
        self.assertEqual(record.replacement_repair_request.attempt_index, 1)
        self.assertEqual(
            history.final_root_integration_identity, result.root_integration.identity
        )

        chain = result.candidate_attempt_chains[0]
        self.assertEqual(chain.disposition, CandidateAttemptChainDisposition.ACCEPTED)
        self.assertEqual(len(chain.attempts), 2)
        self.assertEqual(
            chain.attempts[0].identity, record.rejected_chain_attempt_identity
        )
        self.assertEqual(
            chain.attempts[1].identity, history.final_candidate_attempt_identity
        )

        self.assertEqual(len(checkpoints.replacements), 1)
        failed_accept_checkpoints = [
            ev
            for ev in checkpoints.evidence
            if ev.stage is StandardLifecycleStage.ACCEPT
            and ev.outcome is StandardLifecycleCheckpointOutcome.FAILED
        ]
        self.assertEqual(len(failed_accept_checkpoints), 1)
        self.assertGreaterEqual(ports.revalidate_calls, 2)

    def test_mixed_phase_budget_one_build_plus_one_root_rejection_passes_on_third(
        self,
    ) -> None:
        lock, execution, names, prepared, invalidation = _single_root_fixture()
        ports = _RootRepairPorts(
            execution, names, build_rejections=1, root_rejections=1
        )
        repair = _RootRepairPort()
        service = _make_service(ports, repair_port=repair)

        result = service.execute(
            execution,
            component_lock=lock,
            invalidation=invalidation,
            prepared_nodes=prepared,
        )

        self.assertTrue(result.successful)
        chain = result.candidate_attempt_chains[0]
        self.assertEqual(len(chain.attempts), 3)
        self.assertEqual(chain.disposition, CandidateAttemptChainDisposition.ACCEPTED)
        history = result.root_acceptance_repair_history
        self.assertIsNotNone(history)
        self.assertEqual(history.outcome, NativeRootAcceptanceRepairOutcome.ACCEPTED)
        self.assertEqual(history.records[0].attempt_index, 1)
        self.assertEqual(history.records[0].replacement_repair_request.attempt_index, 2)
        self.assertEqual(ports.published_sources, ["money"])
        self.assertEqual(ports.admitted_calls, 1)

    def test_two_prior_build_failures_leave_zero_root_retries_and_exhaust_closed(
        self,
    ) -> None:
        lock, execution, names, prepared, invalidation = _single_root_fixture()
        ports = _RootRepairPorts(
            execution, names, build_rejections=2, root_rejections=1
        )
        repair = _RootRepairPort()
        service = _make_service(ports, repair_port=repair)

        result = service.execute(
            execution,
            component_lock=lock,
            invalidation=invalidation,
            prepared_nodes=prepared,
        )

        self.assertFalse(result.successful)
        self.assertIsNone(result.root_integration)
        self.assertIsNone(result.admission_identity)
        self.assertIsNone(result.receipt_identity)
        self.assertEqual(ports.published_sources, [])
        self.assertEqual(ports.admitted_calls, 0)
        self.assertEqual(ports.receipt_calls, 0)
        self.assertEqual(len(ports.generated_prompts), 3)
        chain = result.candidate_attempt_chains[0]
        self.assertEqual(len(chain.attempts), 3)
        self.assertEqual(chain.disposition, CandidateAttemptChainDisposition.EXHAUSTED)
        history = result.root_acceptance_repair_history
        self.assertIsNotNone(history)
        self.assertEqual(history.outcome, NativeRootAcceptanceRepairOutcome.EXHAUSTED)
        self.assertEqual(history.records[0].attempt_index, 2)
        self.assertEqual(
            history.records[0].disposition,
            NativeRootAcceptanceRepairDisposition.EXHAUSTED,
        )
        self.assertIsNone(history.final_root_integration_identity)

    def test_three_consecutive_root_rejections_exhaust_at_three_total_attempts(
        self,
    ) -> None:
        lock, execution, names, prepared, invalidation = _single_root_fixture()
        ports = _RootRepairPorts(execution, names, root_rejections=5)
        repair = _RootRepairPort()
        service = _make_service(ports, repair_port=repair)

        result = service.execute(
            execution,
            component_lock=lock,
            invalidation=invalidation,
            prepared_nodes=prepared,
        )

        self.assertFalse(result.successful)
        self.assertIsNone(result.root_integration)
        self.assertIsNone(result.admission_identity)
        self.assertIsNone(result.receipt_identity)
        self.assertEqual(ports.published_sources, [])
        self.assertEqual(len(ports.generated_prompts), 3)
        chain = result.candidate_attempt_chains[0]
        self.assertEqual(len(chain.attempts), 3)
        self.assertEqual(chain.disposition, CandidateAttemptChainDisposition.EXHAUSTED)
        history = result.root_acceptance_repair_history
        self.assertIsNotNone(history)
        self.assertEqual(history.outcome, NativeRootAcceptanceRepairOutcome.EXHAUSTED)
        self.assertEqual(len(history.records), 3)
        self.assertEqual(
            tuple(rec.disposition for rec in history.records),
            (
                NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION,
                NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION,
                NativeRootAcceptanceRepairDisposition.EXHAUSTED,
            ),
        )

    def test_root_rejection_followed_by_node_build_exhaustion_preserves_history(
        self,
    ) -> None:
        lock, execution, names, prepared, invalidation = _single_root_fixture()

        class _RootThenBuildFailPorts(_RootRepairPorts):
            def build(self, plan, provider_artifacts):
                if len(self.generated_prompts) >= 2:
                    raise fx._RepairableBuildError("relative/money.cc: still broken")
                return super().build(plan, provider_artifacts)

        ports = _RootThenBuildFailPorts(execution, names, root_rejections=1)
        repair = _RootRepairPort()
        service = _make_service(ports, repair_port=repair)

        result = service.execute(
            execution,
            component_lock=lock,
            invalidation=invalidation,
            prepared_nodes=prepared,
        )

        self.assertFalse(result.successful)
        self.assertIsNone(result.root_integration)
        self.assertEqual(ports.published_sources, [])
        self.assertEqual(len(ports.generated_prompts), 3)
        history = result.root_acceptance_repair_history
        self.assertIsNotNone(history)
        self.assertEqual(history.outcome, NativeRootAcceptanceRepairOutcome.EXHAUSTED)
        self.assertEqual(len(history.records), 1)
        self.assertEqual(
            history.records[0].disposition,
            NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION,
        )

    def test_held_immutable_external_dependency_is_never_regenerated_while_root_repairs(
        self,
    ) -> None:
        lock, execution, names, prepared, invalidation = (
            _two_node_pricing_money_fixture()
        )
        money_node = next(
            node
            for node in execution.generation_plans
            if names[node.component_revision.uri] == "money"
        )
        money_prepared = prepared[money_node.component_revision.uri]
        ports = _RootRepairPorts(execution, names, root_rejections=1)
        money_output = ports(money_prepared)
        money_membership = _cache_membership(
            money_node.component_revision, money_prepared, money_output, label="money"
        )
        ports.generated_nodes.clear()
        ports.generated_prompts.clear()
        ports.generated_workspaces.clear()

        repair = _RootRepairPort()
        service = _make_service(ports, repair_port=repair)

        result = service.execute(
            execution,
            component_lock=lock,
            invalidation=_decision(execution, names, "pricing", ("pricing",)),
            prepared_nodes=prepared,
            source_cache_memberships={
                money_node.component_revision.uri: money_membership
            },
        )

        self.assertTrue(result.successful)
        self.assertEqual(ports.generated_nodes, ["pricing", "pricing"])
        self.assertIsNotNone(result.root_acceptance_repair_history)
        self.assertEqual(
            result.root_acceptance_repair_history.outcome,
            NativeRootAcceptanceRepairOutcome.ACCEPTED,
        )
        self.assertEqual(ports.published_sources, ["pricing"])

    def test_multi_generated_node_graph_preserves_original_exception_without_retry(
        self,
    ) -> None:
        lock, execution, names, prepared, invalidation = (
            _two_node_pricing_money_fixture()
        )
        ports = _RootRepairPorts(execution, names, root_rejections=1)
        repair = _RootRepairPort()
        service = _make_service(ports, repair_port=repair)

        with self.assertRaises(_LiveRootAcceptanceRejectionError):
            service.execute(
                execution,
                component_lock=lock,
                invalidation=invalidation,
                prepared_nodes=prepared,
            )

        self.assertEqual(ports.generated_nodes.count("pricing"), 1)
        self.assertEqual(ports.generated_nodes.count("money"), 1)
        self.assertEqual(ports.admitted_calls, 0)

    def test_terminal_non_value_rejection_classes_and_custody_violations_never_retry(
        self,
    ) -> None:
        cases = [
            dict(
                rejection_class=(
                    NativeRootAcceptanceRejectionClass.PROTOCOL_OR_INVENTORY_MISMATCH
                ),
                code="component_acceptance.capability_mismatch",
                sanitized_feedback=(
                    "packaged root acceptance rejected due to capability mismatch"
                ),
            ),
            dict(
                rejection_class=(
                    NativeRootAcceptanceRejectionClass.CUSTODY_OR_AUTHORITY_VIOLATION
                ),
                code="component_acceptance.custody_violation",
                sanitized_feedback=(
                    "packaged root acceptance rejected due to custody violation"
                ),
            ),
            dict(
                rejection_class=(
                    NativeRootAcceptanceRejectionClass.EXECUTION_OR_DEADLINE_FAILURE
                ),
                code="component_acceptance.execution_failure",
                sanitized_feedback=(
                    "packaged root acceptance rejected due to execution failure"
                ),
            ),
            dict(tamper_package_binding=True),
            dict(tamper_authority_binding=True),
            dict(revalidate_error=RuntimeError("sealed package mutated")),
            dict(
                revalidate_error=RuntimeError("mutated during repair prep"),
                revalidate_fail_on_call=2,
            ),
        ]
        for case_kwargs in cases:
            with self.subTest(case=case_kwargs):
                lock, execution, names, prepared, invalidation = _single_root_fixture()
                ports = _RootRepairPorts(
                    execution, names, root_rejections=1, **case_kwargs
                )
                repair = _RootRepairPort()
                service = _make_service(ports, repair_port=repair)

                result = service.execute(
                    execution,
                    component_lock=lock,
                    invalidation=invalidation,
                    prepared_nodes=prepared,
                )

                self.assertFalse(result.successful)
                self.assertIsNone(result.root_integration)
                self.assertIsNone(result.admission_identity)
                self.assertIsNone(result.receipt_identity)
                self.assertEqual(ports.published_sources, [])
                self.assertEqual(ports.admitted_calls, 0)
                self.assertEqual(len(ports.generated_prompts), 1)
                history = result.root_acceptance_repair_history
                self.assertIsNotNone(history)
                self.assertEqual(
                    history.outcome, NativeRootAcceptanceRepairOutcome.TERMINAL
                )
                self.assertEqual(
                    history.records[0].disposition,
                    NativeRootAcceptanceRepairDisposition.TERMINAL_REFUSED,
                )

    def test_deadline_expiry_before_and_after_preparation_refuses_closed(self) -> None:
        start = datetime(2026, 8, 7, 0, 1, 0, tzinfo=UTC)
        deadline = start + timedelta(seconds=60)

        lock, execution, names, prepared, invalidation = _single_root_fixture()
        clock1 = _MutableClock(start)
        ports1 = _RootRepairPorts(
            execution,
            names,
            root_rejections=1,
            advance_clock_on_reject=(clock1, 61),
        )
        service1 = _make_service(ports1, repair_port=_RootRepairPort(), clock=clock1)
        result1 = service1.execute(
            execution,
            component_lock=lock,
            invalidation=invalidation,
            prepared_nodes=prepared,
            run_deadline=deadline,
        )
        self.assertFalse(result1.successful)
        self.assertEqual(len(ports1.generated_prompts), 1)
        self.assertEqual(
            result1.root_acceptance_repair_history.outcome,
            NativeRootAcceptanceRepairOutcome.TERMINAL,
        )
        self.assertEqual(
            result1.root_acceptance_repair_history.records[0].rejection.rejection_class,
            NativeRootAcceptanceRejectionClass.EXECUTION_OR_DEADLINE_FAILURE,
        )

        clock2 = _MutableClock(start)
        ports2 = _RootRepairPorts(execution, names, root_rejections=1)
        repair2 = _RootRepairPort(on_prepare=lambda _: clock2.advance(61))
        service2 = _make_service(ports2, repair_port=repair2, clock=clock2)
        result2 = service2.execute(
            execution,
            component_lock=lock,
            invalidation=invalidation,
            prepared_nodes=prepared,
            run_deadline=deadline,
        )
        self.assertFalse(result2.successful)
        self.assertEqual(len(ports2.generated_prompts), 1)
        self.assertEqual(
            result2.root_acceptance_repair_history.outcome,
            NativeRootAcceptanceRepairOutcome.TERMINAL,
        )

    def test_ineligible_sources_forged_and_protocol_errors_preserve_exception(
        self,
    ) -> None:
        lock, execution, names, prepared, invalidation = _single_root_fixture()
        root_rev = lock.root_revision

        for label, extra_ports_kwargs, expected_exc in (
            (
                "protocol-error",
                dict(raise_protocol_error=True),
                _ProtocolRejectionError,
            ),
            ("runtime-error", dict(raise_runtime_error=True), RuntimeError),
            (
                "forged-token",
                dict(root_rejections=1, raise_forged_rejection=True),
                _LiveRootAcceptanceRejectionError,
            ),
            (
                "decoded-evidence",
                dict(root_rejections=1, raise_decoded_evidence=True),
                _LiveRootAcceptanceRejectionError,
            ),
            (
                "retained-original-source",
                dict(root_rejections=1, retained_disposition=True),
                _LiveRootAcceptanceRejectionError,
            ),
        ):
            with self.subTest(case=label):
                ports = _RootRepairPorts(execution, names, **extra_ports_kwargs)
                service = _make_service(ports, repair_port=_RootRepairPort())
                with self.assertRaises(expected_exc):
                    service.execute(
                        execution,
                        component_lock=lock,
                        invalidation=invalidation,
                        prepared_nodes=prepared,
                    )
                self.assertEqual(len(ports.generated_prompts), 1)
                self.assertEqual(ports.admitted_calls, 0)

        reuse_invalidation = _decision(execution, names, "money", ())

        with self.subTest(case="source-cache-reuse"):
            ports = _RootRepairPorts(execution, names, root_rejections=1)
            out = ports(prepared[root_rev.uri])
            membership = _cache_membership(
                root_rev, prepared[root_rev.uri], out, label="root-cache"
            )
            ports.generated_prompts.clear()
            service = _make_service(ports, repair_port=_RootRepairPort())
            with self.assertRaises(_LiveRootAcceptanceRejectionError):
                service.execute(
                    execution,
                    component_lock=lock,
                    invalidation=reuse_invalidation,
                    prepared_nodes=prepared,
                    source_cache_memberships={root_rev.uri: membership},
                )
            self.assertEqual(len(ports.generated_prompts), 0)

        with self.subTest(case="already-admitted-source"):
            ports = _RootRepairPorts(execution, names, root_rejections=1)
            out = ports(prepared[root_rev.uri])
            admitted = _admission_membership(
                lock, root_rev, prepared[root_rev.uri], out
            )
            ports.generated_prompts.clear()
            service = _make_service(ports, repair_port=_RootRepairPort())
            with self.assertRaises(_LiveRootAcceptanceRejectionError):
                service.execute(
                    execution,
                    component_lock=lock,
                    invalidation=reuse_invalidation,
                    prepared_nodes=prepared,
                    source_cache_memberships={root_rev.uri: admitted},
                )
            self.assertEqual(len(ports.generated_prompts), 0)

        with self.subTest(case="checkpoint-resume-reuse"):
            ports = _RootRepairPorts(execution, names, root_rejections=1)
            out = ports(prepared[root_rev.uri])
            req = prepared[root_rev.uri].request.request
            resume = SourceGenerationResumeCandidate(
                out,
                out.identity,
                req.budget.identity,
                req.complexity_decision_identity,
            )
            ports.generated_prompts.clear()
            service = _make_service(ports, repair_port=_RootRepairPort())
            with self.assertRaises(_LiveRootAcceptanceRejectionError):
                service.execute(
                    execution,
                    component_lock=lock,
                    invalidation=reuse_invalidation,
                    prepared_nodes=prepared,
                    source_generation_resume_candidates={root_rev.uri: resume},
                )
            self.assertEqual(len(ports.generated_prompts), 0)

        with self.subTest(case="accepted-node-candidate-reuse"):
            ports = _RootRepairPorts(execution, names, root_rejections=1)
            out = ports(prepared[root_rev.uri])
            intent = ports.create(
                execution, prepared[root_rev.uri].plan, out.candidate, (), ()
            )
            index = ports.index(root_rev, out.candidate)
            auth = ports.authorize(intent, index)
            plan = ports.finalize(intent, auth)
            build_out = ports.build(plan, ())
            accepted = fx._accepted(
                plan, prepared[root_rev.uri], "money", build_out.exports, out
            )
            ports.generated_prompts.clear()
            service = _make_service(ports, repair_port=_RootRepairPort())
            with self.assertRaises(_LiveRootAcceptanceRejectionError):
                service.execute(
                    execution,
                    component_lock=lock,
                    invalidation=reuse_invalidation,
                    prepared_nodes=prepared,
                    resume_candidates={root_rev.uri: accepted},
                )
            self.assertEqual(len(ports.generated_prompts), 0)

    def test_private_oracle_secrets_and_stderr_never_leak_into_replacement_prompt(
        self,
    ) -> None:
        lock, execution, names, prepared, invalidation = _single_root_fixture()
        sensitive_tokens = (
            "SECRET_ORACLE_CASE_999",
            "HELD_OUT_EXPECTED_777",
            "api_key=sk-supersecret",
            "/private/oracle/verifier.rs",
            "actual_observed_12345",
        )
        ports = _RootRepairPorts(
            execution,
            names,
            root_rejections=1,
            sensitive_message=" ".join(sensitive_tokens),
        )
        repair = _RootRepairPort()
        service = _make_service(ports, repair_port=repair)

        result = service.execute(
            execution,
            component_lock=lock,
            invalidation=invalidation,
            prepared_nodes=prepared,
        )

        self.assertTrue(result.successful)
        replacement_prompt = ports.generated_prompts[1].decode("utf-8")
        self.assertIn(NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK, replacement_prompt)
        for token in sensitive_tokens:
            self.assertNotIn(token, replacement_prompt)

    def test_independent_runs_have_distinct_owners_and_closed_capture_reopen(
        self,
    ) -> None:
        lock, execution, names, prepared, invalidation = _single_root_fixture()
        ports_a = _RootRepairPorts(execution, names, root_rejections=1)
        ports_b = _RootRepairPorts(execution, names, root_rejections=1)

        result_a = _make_service(ports_a, repair_port=_RootRepairPort()).execute(
            execution,
            component_lock=lock,
            invalidation=invalidation,
            prepared_nodes=prepared,
        )
        result_b = _make_service(ports_b, repair_port=_RootRepairPort()).execute(
            execution,
            component_lock=lock,
            invalidation=invalidation,
            prepared_nodes=prepared,
        )

        self.assertTrue(result_a.successful)
        self.assertTrue(result_b.successful)
        self.assertNotEqual(
            result_a.root_acceptance_repair_history.run_owner_identity,
            result_b.root_acceptance_repair_history.run_owner_identity,
        )

        recorder = QualificationEvidenceRecorder(
            max_bytes=16 * 1024 * 1024, max_records=1024
        )
        capture_lifecycle_records(result_a, recorder)
        reader = QualificationEvidenceReader(
            recorder.entries, max_bytes=16 * 1024 * 1024, max_records=1024
        )
        reopened = reopen_qualification_lifecycle(reader, result_a.identity)

        self.assertEqual(reopened, result_a)
        self.assertEqual(
            reopened.root_acceptance_repair_history,
            result_a.root_acceptance_repair_history,
        )

        history_uri = result_a.root_acceptance_repair_history.identity.uri
        tampered_entries = tuple(
            (ident, payload)
            for ident, payload in recorder.entries
            if ident.uri != history_uri
        )
        tampered_reader = QualificationEvidenceReader(
            tampered_entries, max_bytes=16 * 1024 * 1024, max_records=1024
        )
        with self.assertRaises(QualificationCaptureError):
            reopen_qualification_lifecycle(tampered_reader, result_a.identity)


if __name__ == "__main__":
    unittest.main()
