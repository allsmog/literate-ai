"""Contract validation, build intent, authorization, and plan finalization ports."""

from __future__ import annotations

import hashlib
import json
import os

from literate_ai.application.standard_authorization import StandardAuthorizationInputs
from literate_ai.application.standard_build_inputs import (
    StandardBuildInputError,
    validate_standard_build_authority,
)
from literate_ai.application.standard_build_intent import StandardBuildIntentInputs
from literate_ai.application.standard_plan_finalization import (
    StandardPlanFinalizationInputs,
)
from literate_ai.application.standard_project_lifecycle import (
    StandardBuildAuthorization,
    StandardComponentBuildIntent,
    StandardComponentBuildPlan,
)
from literate_ai.contracts.executable_components import (
    ArtifactExport,
    ComponentCommandContract,
    ComponentExecutionPlan,
    ComponentGenerationPlan,
    GeneratedSourceCandidate,
    LibraryConsumerBinding,
)
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.diagnostics import report_progress
from literate_ai.evidence_ledger import EvidenceNode, attach_run

from .standard_local_types import LocalStandardLifecycleError


class _StandardLocalPlanningMixin:
    """Contract validation, build intent, authorization, and plan finalization ports."""

    def _record_failure_diagnostic(self, revision: str, diagnostic: str) -> None:
        self.failure_diagnostics[revision] = diagnostic
        run = attach_run()
        if run is None:
            return
        node_id = hashlib.sha256(revision.encode("utf-8")).hexdigest()[:12]
        context = run.node(
            f"lifecycle/failure/{node_id}",
            operation="lifecycle.failure",
            parent=os.environ.get("LITAI_EVIDENCE_PARENT"),
            pins={"component_revision": revision},
        )
        with context as node:
            if isinstance(node, EvidenceNode):
                node.attach_text(
                    "diagnostic.json",
                    json.dumps(
                        {
                            "component_revision": revision,
                            "diagnostic": diagnostic,
                        },
                        sort_keys=True,
                    ),
                    role="failure-diagnostic",
                    media_type="application/json",
                )
                path = node.directory / "diagnostic.json"
                report_progress(f"Retained lifecycle diagnostic: {path.resolve()}")
                node.fail("lifecycle component failed")

    def _contract(self, revision: ContentIdentity) -> ComponentCommandContract:
        try:
            return self.contracts[revision.uri]
        except KeyError as exc:
            raise LocalStandardLifecycleError(
                "Component has no local command contract"
            ) from exc

    def locked_command_authority_is_current(self) -> bool:
        """Check that every neutral contract still has its measured launcher bytes."""

        if not self._command_phases:
            return False
        try:
            for binding in self.tool_bindings.values():
                binding.require_unchanged()
        except (LocalStandardLifecycleError, OSError):
            return False
        return True

    def validate(self, execution_plan: ComponentExecutionPlan) -> ContentIdentity:
        planned = {
            item.component_revision.uri for item in execution_plan.generation_plans
        }
        if planned != set(self.contracts):
            raise LocalStandardLifecycleError(
                "command contracts do not cover the exact plan"
            )
        return self._record_evidence(
            {"validator": "local-standard@1", "plan": execution_plan.identity.uri}
        )

    def _sdk_input_identities(
        self, contract: ComponentCommandContract
    ) -> tuple[ContentIdentity, ...]:
        if self._native_sdk_inputs is None:
            return ()
        return tuple(
            sorted(
                (
                    item.identity
                    for item in self._native_sdk_inputs.for_consumer(
                        contract.component_revision,
                        target_identity=contract.artifact_export.target_identity,
                    )
                ),
                key=lambda item: item.uri,
            )
        )

    @staticmethod
    def _sdk_bound_builder_id(
        contract: ComponentCommandContract,
        inputs: tuple[ContentIdentity, ...],
    ) -> str:
        from literate_ai.contracts.native_sdks import native_sdk_consumer_build_identity

        return native_sdk_consumer_build_identity(
            contract.locked_build_authority_identity, inputs
        ).uri

    def _require_intent_sdk_inputs(self, intent: StandardComponentBuildIntent) -> None:
        contract = self._contract(intent.component_revision)
        inputs = self._sdk_input_identities(contract)
        if inputs != intent.native_sdk_input_identities or (
            inputs
            and intent.build_request.builder_id
            != self._sdk_bound_builder_id(contract, inputs)
        ):
            raise LocalStandardLifecycleError(
                "build intent differs from the exact live native SDK inputs"
            )

    def build_intent_inputs(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        source_candidate: GeneratedSourceCandidate,
        provider_artifacts: tuple[ArtifactExport, ...],
        package_artifacts: tuple[ArtifactExport, ...],
    ) -> StandardBuildIntentInputs:
        contract = self._contract(generation_plan.component_revision)
        if self._native_sdk_inputs is not None and (
            execution_plan.component_lock_identity
            != self._native_sdk_inputs.snapshot.authority.lock.identity
        ):
            raise LocalStandardLifecycleError(
                "native SDK inputs differ from the execution plan Component lock"
            )
        sdk_inputs = self._sdk_input_identities(contract)
        npm_target = self.npm_targets.get(generation_plan.component_revision.uri)
        if generation_plan.component_revision.uri in self.python_targets:
            self._admit_python_source(
                generation_plan.component_revision, source_candidate.tree_identity
            )
        if npm_target is not None:
            self._admit_npm_source(
                generation_plan.component_revision,
                source_candidate.tree_identity,
                npm_target,
            )
        return StandardBuildIntentInputs(
            generation_plan.identity,
            source_candidate,
            contract,
            provider_artifacts,
            package_artifacts,
            sdk_inputs,
            dependency_resolution=(
                "npm"
                if npm_target is not None
                else "python"
                if generation_plan.component_revision.uri in self.python_targets
                else "none"
            ),
        )

    def create(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        source_candidate: GeneratedSourceCandidate,
        provider_artifacts: tuple[ArtifactExport, ...],
        package_artifacts: tuple[ArtifactExport, ...],
    ) -> StandardComponentBuildIntent:
        handler = self.target_handler_for(generation_plan.component_revision)
        if handler is not None:
            custom = handler.create_build_intent(
                execution_plan,
                generation_plan,
                source_candidate,
                provider_artifacts,
                package_artifacts,
            )
            if custom is not None:
                return custom
        inputs = self.build_intent_inputs(
            execution_plan,
            generation_plan,
            source_candidate,
            provider_artifacts,
            package_artifacts,
        )
        return self._register_build_intent(generation_plan, inputs.create(), inputs)

    def accept_build_intent(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        source_candidate: GeneratedSourceCandidate,
        provider_artifacts: tuple[ArtifactExport, ...],
        package_artifacts: tuple[ArtifactExport, ...],
        intent: StandardComponentBuildIntent,
    ) -> StandardComponentBuildIntent:
        handler = self.target_handler_for(generation_plan.component_revision)
        if handler is not None:
            custom = handler.accept_build_intent(
                execution_plan,
                generation_plan,
                source_candidate,
                provider_artifacts,
                package_artifacts,
                intent,
            )
            if custom is not None:
                return custom
        inputs = self.build_intent_inputs(
            execution_plan,
            generation_plan,
            source_candidate,
            provider_artifacts,
            package_artifacts,
        )
        expected = inputs.create()
        if intent != expected:
            raise LocalStandardLifecycleError(
                "worker build intent differs from current local authority"
            )
        return self._register_build_intent(generation_plan, expected, inputs)

    def _register_build_intent(
        self,
        generation_plan: ComponentGenerationPlan,
        intent: StandardComponentBuildIntent,
        inputs: StandardBuildIntentInputs,
    ) -> StandardComponentBuildIntent:
        contract = inputs.contract
        provider_artifacts = inputs.providers
        package_artifacts = inputs.packages
        library_bindings: list[LibraryConsumerBinding] = []
        for artifact in provider_artifacts:
            provider_contract = self.contracts.get(artifact.component_revision.uri)
            if provider_contract is None or not provider_contract.is_library:
                continue
            surface = provider_contract.library_import_surface
            assert surface is not None
            if artifact.target_identity != contract.artifact_export.target_identity:
                raise LocalStandardLifecycleError(
                    "library import target differs from the exact consumer target"
                )
            edges = tuple(
                edge
                for edge in generation_plan.direct_generation_edges
                if edge.provider_revision == artifact.component_revision
            )
            if not edges:
                raise LocalStandardLifecycleError(
                    "imported library artifact lacks a direct generation interface edge"
                )
            for edge in edges:
                capability = surface.capability(edge.capability)
                if capability.interface_identity != edge.public_interface_identity:
                    raise LocalStandardLifecycleError(
                        "library import interface differs from the exact consumer edge"
                    )
                library_bindings.append(
                    LibraryConsumerBinding(
                        consumer_component_revision=generation_plan.component_revision,
                        provider_component_revision=artifact.component_revision,
                        capability=edge.capability,
                        interface_identity=capability.interface_identity,
                        artifact_identity=artifact.identity,
                        import_surface_identity=surface.identity,
                        target_identity=artifact.target_identity,
                        dependency_artifact_identities=(
                            artifact.dependency_artifact_identities
                        ),
                    )
                )
        bindings = tuple(sorted(library_bindings, key=lambda item: item.identity.uri))
        if self._evidence_recorder is not None:
            self._record_evidence(intent.to_dict())
            self._record_evidence(intent.build_request.to_dict())
            self._record_evidence(contract.to_dict())
            for command in contract.commands:
                self._record_evidence(command.to_dict())
            if not contract.is_library:
                for entrypoint in contract.entrypoint_command_contracts():
                    self._record_evidence(entrypoint.to_dict())
                    for command in entrypoint.commands:
                        self._record_evidence(command.to_dict())
        self._intent_artifacts[intent.identity.uri] = provider_artifacts
        self._intent_package_artifacts[intent.identity.uri] = package_artifacts
        self._library_consumer_bindings[intent.identity.uri] = bindings
        return intent

    def library_consumer_bindings(
        self, intent: StandardComponentBuildIntent
    ) -> tuple[LibraryConsumerBinding, ...]:
        """Return exact import bindings admitted for one consumer build intent."""

        if not isinstance(intent, StandardComponentBuildIntent):
            raise TypeError("intent must be a StandardComponentBuildIntent")
        try:
            return self._library_consumer_bindings[intent.identity.uri]
        except KeyError as exc:
            raise LocalStandardLifecycleError(
                "consumer build intent has no retained library bindings"
            ) from exc

    def index(
        self, component_revision: ContentIdentity, source: ContentIdentity
    ) -> ContentIdentity:
        root = self.source_trees.resolve(source)
        return self._record_evidence(
            {
                "indexer": "local-tree@1",
                "component": component_revision.uri,
                "tree": source.uri,
                "path_count": sum(1 for p in root.rglob("*") if p.is_file()),
            }
        )

    def authorize(
        self, intent: StandardComponentBuildIntent, index: ContentIdentity
    ) -> StandardBuildAuthorization:
        inputs = self.authorization_inputs(intent, index)
        authorization = self.accept_build_authorization(inputs, inputs.authorize())
        handler = self.target_handler_for(intent.component_revision)
        if handler is not None:
            handler.on_authorized(intent, authorization)
        return authorization

    def authorization_inputs(self, intent, index) -> StandardAuthorizationInputs:
        self._require_intent_sdk_inputs(intent)
        return StandardAuthorizationInputs(intent, index, self.clock())

    def accept_build_authorization(
        self, inputs, authorization
    ) -> StandardBuildAuthorization:
        self._require_intent_sdk_inputs(inputs.intent)
        expected = inputs.authorize()
        if (
            not isinstance(authorization, StandardBuildAuthorization)
            or authorization.to_dict() != expected.to_dict()
        ):
            raise LocalStandardLifecycleError(
                "remote authorization differs from admitted controller inputs"
            )
        authorization.grant.require_valid(inputs.intent.build_request, now=self.clock())
        if self._evidence_recorder is not None:
            self._record_evidence(authorization.grant.to_dict())
            self._record_evidence(authorization.to_dict())
        return authorization

    def plan_finalization_inputs(
        self,
        intent: StandardComponentBuildIntent,
        authorization: StandardBuildAuthorization,
    ) -> StandardPlanFinalizationInputs:
        self._require_intent_sdk_inputs(intent)
        if intent.native_sdk_input_identities and (
            authorization.build_intent_identity != intent.identity
            or authorization.build_request_identity != intent.build_request_identity
        ):
            raise LocalStandardLifecycleError(
                "build authorization differs from the exact native SDK intent"
            )
        contract = self._contract(intent.component_revision)
        providers = self._intent_artifacts[intent.identity.uri]
        package_artifacts = self._intent_package_artifacts[intent.identity.uri]
        inputs = StandardPlanFinalizationInputs(
            intent,
            authorization,
            contract,
            providers,
            package_artifacts,
            dependency_resolution=(
                "npm"
                if intent.component_revision.uri in self.npm_targets
                else "python"
                if intent.component_revision.uri in self.python_targets
                else "none"
            ),
        )
        handler = self.target_handler_for(intent.component_revision)
        if handler is not None:
            return handler.plan_finalization_inputs(inputs, intent, authorization)
        return inputs

    def finalize(self, intent, authorization) -> StandardComponentBuildPlan:
        handler = self.target_handler_for(intent.component_revision)
        if handler is not None:
            handler.before_finalize(intent, authorization)
        inputs = self.plan_finalization_inputs(intent, authorization)
        plan = inputs.finalize()
        registered = self._register_finalized_plan(inputs, plan)
        if handler is not None:
            handler.on_finalized(intent, authorization, registered)
        return registered

    def accept_finalized_plan(
        self, intent, authorization, plan
    ) -> StandardComponentBuildPlan:
        """Recheck current local authority before retaining a remote result."""
        inputs = self.plan_finalization_inputs(intent, authorization)
        try:
            validate_standard_build_authority(plan, inputs, now=self.clock())
        except StandardBuildInputError as exc:
            raise LocalStandardLifecycleError(str(exc)) from exc
        return self._register_finalized_plan(inputs, plan)

    def _register_finalized_plan(
        self, inputs: StandardPlanFinalizationInputs, plan: StandardComponentBuildPlan
    ) -> StandardComponentBuildPlan:
        intent, authorization = inputs.intent, inputs.authorization
        self._plans_by_revision[intent.component_revision.uri] = plan
        self._plan_inputs_by_revision[intent.component_revision.uri] = inputs
        if intent.native_sdk_input_identities:
            self._sdk_build_authorizations[plan.identity.uri] = (
                intent.build_request,
                authorization.grant,
            )
        return plan

    def build_execution_inputs(
        self, plan: StandardComponentBuildPlan
    ) -> StandardPlanFinalizationInputs:
        """Read current controller custody without granting host command access."""
        if (
            not isinstance(plan, StandardComponentBuildPlan)
            or self._plans_by_revision.get(plan.component_revision.uri) != plan
        ):
            raise LocalStandardLifecycleError("BUILD plan is not currently registered")
        inputs = self._plan_inputs_by_revision.get(plan.component_revision.uri)
        if (
            inputs is None
            or self.plan_finalization_inputs(inputs.intent, inputs.authorization)
            != inputs
        ):
            raise LocalStandardLifecycleError(
                "retained BUILD inputs are no longer current"
            )
        try:
            validate_standard_build_authority(plan, inputs, now=self.clock())
        except StandardBuildInputError as exc:
            raise LocalStandardLifecycleError(str(exc)) from exc
        if self._plans_by_revision.get(plan.component_revision.uri) != plan:
            raise LocalStandardLifecycleError(
                "BUILD plan changed during input admission"
            )
        return inputs
