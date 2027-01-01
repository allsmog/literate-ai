"""Flavor-neutral target-handler protocol for LocalStandardLifecyclePorts composition.

Ecosystem-specific lifecycle adapters (Bazel, Cargo, Mix, ...) implement
``StandardTargetHandler`` and compose cleanly inside a single
``LocalStandardLifecyclePorts`` instance without dynamic ``type()`` MRO
synthesis or cross-flavor static imports.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from .standard_local_types import LocalStandardLifecycleError

if TYPE_CHECKING:
    from literate_ai.application.standard_lifecycle_models import (
        StandardBuildAuthorization,
        StandardBuildOutput,
        StandardComponentBuildIntent,
        StandardComponentBuildPlan,
        StandardProjectBuildPlan,
    )
    from literate_ai.application.standard_plan_finalization import (
        StandardPlanFinalizationInputs,
    )
    from literate_ai.contracts import CycloneDxBomBinding
    from literate_ai.contracts.component_locking import ComponentLock
    from literate_ai.contracts.executable_components import (
        ArtifactBuildGraph,
        ArtifactExport,
        ComponentCommandContract,
        ComponentCommandPhase,
        ComponentExecutionPlan,
        ComponentGenerationPlan,
        ExactLinkPlan,
        GeneratedSourceCandidate,
        PackageEntrypoint,
        PackagePlan,
        PackageResult,
    )
    from literate_ai.contracts.identity import ContentIdentity

    from .standard_local import LocalStandardLifecyclePorts
    from .standard_local_types import LocalProjectPackageCustody


@runtime_checkable
class StandardTargetHandler(Protocol):
    """Lifecycle hooks for one ecosystem's owned Standard build targets."""

    @property
    def target_uris(self) -> frozenset[str]:
        """Return the exact Component revision URIs owned by this handler."""
        ...

    def bind(self, ports: LocalStandardLifecyclePorts) -> None:
        """Bind to the owning ``LocalStandardLifecyclePorts`` and validate contracts."""
        ...

    def source_bytes_exact(self, component_revision: ContentIdentity) -> bool:
        """Return whether source admission must preserve exact bytes (e.g., CRLF)."""
        ...

    def allow_missing_cargo_lock(self, plan: StandardComponentBuildPlan) -> bool:
        """Return whether resolved SBOM admission permits a derived Cargo.lock."""
        ...

    def create_build_intent(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        source_candidate: GeneratedSourceCandidate,
        provider_artifacts: tuple[ArtifactExport, ...],
        package_artifacts: tuple[ArtifactExport, ...],
    ) -> StandardComponentBuildIntent | None:
        """Optionally produce a custom build intent; return ``None`` for default."""
        ...

    def accept_build_intent(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        source_candidate: GeneratedSourceCandidate,
        provider_artifacts: tuple[ArtifactExport, ...],
        package_artifacts: tuple[ArtifactExport, ...],
        intent: StandardComponentBuildIntent,
    ) -> StandardComponentBuildIntent | None:
        """Optionally validate/reject a worker build intent; ``None`` for default."""
        ...

    def on_authorized(
        self,
        intent: StandardComponentBuildIntent,
        authorization: StandardBuildAuthorization,
    ) -> None:
        """Validate and record build authorization for an owned target."""
        ...

    def plan_finalization_inputs(
        self,
        inputs: StandardPlanFinalizationInputs,
        intent: StandardComponentBuildIntent,
        authorization: StandardBuildAuthorization,
    ) -> StandardPlanFinalizationInputs:
        """Adjust finalization inputs for an owned target."""
        ...

    def before_finalize(
        self,
        intent: StandardComponentBuildIntent,
        authorization: StandardBuildAuthorization,
    ) -> None:
        """Check handler grant custody immediately before finalizing a plan."""
        ...

    def on_finalized(
        self,
        intent: StandardComponentBuildIntent,
        authorization: StandardBuildAuthorization,
        plan: StandardComponentBuildPlan,
    ) -> None:
        """Record finalized plan custody for an owned target."""
        ...

    def build_component(
        self,
        plan: StandardComponentBuildPlan,
        provider_artifacts: tuple[ArtifactExport, ...],
        contract: ComponentCommandContract,
    ) -> StandardBuildOutput:
        """Build one owned Component revision and return its exact output."""
        ...

    def write_resolved_sbom(
        self,
        plan: StandardComponentBuildPlan,
        artifact_root: Path,
        *,
        managed_component_properties: (
            Mapping[str, Sequence[tuple[str, str]]] | None
        ) = None,
    ) -> CycloneDxBomBinding | None:
        """Write a handler-specific resolved SBOM, or return ``None`` for default."""
        ...

    def adjust_project_export_destinations(
        self,
        destinations: dict[str, str],
        closure: tuple[ArtifactExport, ...],
        root_export: ArtifactExport,
        grouped_roots: frozenset[ContentIdentity],
    ) -> dict[str, str]:
        """Optionally specialize package export coordinates for owned layouts."""
        ...

    def before_create_project_package(
        self,
        component_lock: ComponentLock,
        execution_plan: ComponentExecutionPlan,
        project_build_plan: StandardProjectBuildPlan,
        artifact_graph: ArtifactBuildGraph,
        link_plan: ExactLinkPlan,
    ) -> Any:
        """Validate root build custody before package creation; return handoff state."""
        ...

    def after_create_project_package(
        self,
        state: Any,
        package_plan: PackagePlan,
        package_result: PackageResult,
    ) -> None:
        """Seal package custody immediately after package creation."""
        ...

    def prepare_packaged_argv(
        self,
        custody: LocalProjectPackageCustody,
        phase: ComponentCommandPhase,
        package_entrypoint: PackageEntrypoint | None = None,
        *,
        native_sdk_manifest: Path | None = None,
    ) -> None:
        """Validate packaged runtime custody before resolving packaged argv."""
        ...

    def prepare_runtime_argv(
        self,
        argv: tuple[str, ...],
        contract: ComponentCommandContract,
        phase: ComponentCommandPhase,
        **kwargs: Any,
    ) -> tuple[str, ...]:
        """Optionally adjust resolved locked command argv for runtime execution."""
        ...


class StandardTargetHandlerBase:
    """Default no-op/pass-through base implementation for ``StandardTargetHandler``."""

    _ports: LocalStandardLifecyclePorts | None = None

    @property
    def ports(self) -> LocalStandardLifecyclePorts:
        if self._ports is None:
            raise LocalStandardLifecycleError(
                f"{type(self).__name__} is not bound to LocalStandardLifecyclePorts"
            )
        return self._ports

    @property
    def target_uris(self) -> frozenset[str]:
        return frozenset()

    def bind(self, ports: LocalStandardLifecyclePorts) -> None:
        self._ports = ports

    def source_bytes_exact(self, component_revision: ContentIdentity) -> bool:
        del component_revision
        return False

    def allow_missing_cargo_lock(self, plan: StandardComponentBuildPlan) -> bool:
        del plan
        return False

    def create_build_intent(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        source_candidate: GeneratedSourceCandidate,
        provider_artifacts: tuple[ArtifactExport, ...],
        package_artifacts: tuple[ArtifactExport, ...],
    ) -> StandardComponentBuildIntent | None:
        del (
            execution_plan,
            generation_plan,
            source_candidate,
            provider_artifacts,
            package_artifacts,
        )
        return None

    def accept_build_intent(
        self,
        execution_plan: ComponentExecutionPlan,
        generation_plan: ComponentGenerationPlan,
        source_candidate: GeneratedSourceCandidate,
        provider_artifacts: tuple[ArtifactExport, ...],
        package_artifacts: tuple[ArtifactExport, ...],
        intent: StandardComponentBuildIntent,
    ) -> StandardComponentBuildIntent | None:
        del (
            execution_plan,
            generation_plan,
            source_candidate,
            provider_artifacts,
            package_artifacts,
            intent,
        )
        return None

    def on_authorized(
        self,
        intent: StandardComponentBuildIntent,
        authorization: StandardBuildAuthorization,
    ) -> None:
        del intent, authorization

    def plan_finalization_inputs(
        self,
        inputs: StandardPlanFinalizationInputs,
        intent: StandardComponentBuildIntent,
        authorization: StandardBuildAuthorization,
    ) -> StandardPlanFinalizationInputs:
        del intent, authorization
        return inputs

    def before_finalize(
        self,
        intent: StandardComponentBuildIntent,
        authorization: StandardBuildAuthorization,
    ) -> None:
        del intent, authorization

    def on_finalized(
        self,
        intent: StandardComponentBuildIntent,
        authorization: StandardBuildAuthorization,
        plan: StandardComponentBuildPlan,
    ) -> None:
        del intent, authorization, plan

    def build_component(
        self,
        plan: StandardComponentBuildPlan,
        provider_artifacts: tuple[ArtifactExport, ...],
        contract: ComponentCommandContract,
    ) -> StandardBuildOutput:
        raise NotImplementedError

    def write_resolved_sbom(
        self,
        plan: StandardComponentBuildPlan,
        artifact_root: Path,
        *,
        managed_component_properties: (
            Mapping[str, Sequence[tuple[str, str]]] | None
        ) = None,
    ) -> CycloneDxBomBinding | None:
        del plan, artifact_root, managed_component_properties
        return None

    def adjust_project_export_destinations(
        self,
        destinations: dict[str, str],
        closure: tuple[ArtifactExport, ...],
        root_export: ArtifactExport,
        grouped_roots: frozenset[ContentIdentity],
    ) -> dict[str, str]:
        del closure, root_export, grouped_roots
        return destinations

    def before_create_project_package(
        self,
        component_lock: ComponentLock,
        execution_plan: ComponentExecutionPlan,
        project_build_plan: StandardProjectBuildPlan,
        artifact_graph: ArtifactBuildGraph,
        link_plan: ExactLinkPlan,
    ) -> Any:
        del (
            component_lock,
            execution_plan,
            project_build_plan,
            artifact_graph,
            link_plan,
        )
        return None

    def after_create_project_package(
        self,
        state: Any,
        package_plan: PackagePlan,
        package_result: PackageResult,
    ) -> None:
        del state, package_plan, package_result

    def prepare_packaged_argv(
        self,
        custody: LocalProjectPackageCustody,
        phase: ComponentCommandPhase,
        package_entrypoint: PackageEntrypoint | None = None,
        *,
        native_sdk_manifest: Path | None = None,
    ) -> None:
        del custody, phase, package_entrypoint, native_sdk_manifest

    def prepare_runtime_argv(
        self,
        argv: tuple[str, ...],
        contract: ComponentCommandContract,
        phase: ComponentCommandPhase,
        **kwargs: Any,
    ) -> tuple[str, ...]:
        del contract, phase, kwargs
        return argv
