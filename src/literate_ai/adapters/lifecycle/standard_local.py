"""Concrete local-process ports for the Standard Component lifecycle.

These adapters deliberately know nothing about a sample or a programming language.
They materialize an accepted generated tree, invoke configured host commands, and
carry exact provider artifacts into consumer command environments.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from literate_ai.adapters.dependencies import HostDependencyObservation
from literate_ai.adapters.lifecycle.standard_npm import StandardNpmTarget
from literate_ai.adapters.lifecycle.standard_python import (
    StandardPythonDependencyObserver,
    StandardPythonTarget,
)
from literate_ai.adapters.shared_cache_config import BoundSharedCache
from literate_ai.application.standard_plan_finalization import (
    StandardPlanFinalizationInputs,
)
from literate_ai.application.standard_project_lifecycle import (
    StandardComponentBuildPlan,
)
from literate_ai.contracts import (
    StandardBuildEvidence,
    StandardExecutionEvidence,
    StandardGeneratedTestExecutionEvidence,
)
from literate_ai.contracts.executable_components import (
    ArtifactExport,
    ComponentCommandContract,
    ComponentCommandPhase,
    ComponentExecutionPlan,
    LibraryConsumerBinding,
)
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.security import BuildRequest

if TYPE_CHECKING:
    from literate_ai.adapters.native_sdk_consumer import NativeSdkConsumerInputs

import subprocess as subprocess

from literate_ai._filesystem import path_is_link_or_reparse as path_is_link_or_reparse
from literate_ai.adapters._processes import run_with_tree_kill as run_with_tree_kill
from literate_ai.adapters.builders import run_bounded_process as run_bounded_process
from literate_ai.security import BuildAuthorization as BuildAuthorization

from . import standard_local_types as _standard_local_types
from .standard_local_artifacts import _StandardLocalArtifactsMixin
from .standard_local_build import _StandardLocalBuildMixin
from .standard_local_environment import _StandardLocalEnvironmentMixin
from .standard_local_execution import _StandardLocalExecutionMixin
from .standard_local_library_acceptance import _StandardLocalLibraryAcceptanceMixin
from .standard_local_npm import _StandardLocalNpmMixin
from .standard_local_packaged_run import _StandardLocalPackagedRunMixin
from .standard_local_packaging import _StandardLocalPackagingMixin
from .standard_local_planning import _StandardLocalPlanningMixin
from .standard_local_project_acceptance import _StandardLocalProjectAcceptanceMixin
from .standard_local_python_sbom import _StandardLocalPythonSbomMixin
from .standard_local_service_acceptance import _StandardLocalServiceAcceptanceMixin
from .standard_local_testing import _StandardLocalTestingMixin
from .standard_local_types import (
    _ARTIFACT_CHECKPOINT_DIRNAME as _ARTIFACT_CHECKPOINT_DIRNAME,
)
from .standard_local_types import (
    _ARTIFACT_CHECKPOINT_ROOT as _ARTIFACT_CHECKPOINT_ROOT,
)
from .standard_local_types import (
    _ARTIFACT_CHECKPOINT_SCHEMA as _ARTIFACT_CHECKPOINT_SCHEMA,
)
from .standard_local_types import (
    _ARTIFACT_MANIFEST as _ARTIFACT_MANIFEST,
)
from .standard_local_types import (
    _CHILD_DIAGNOSTIC_BYTES as _CHILD_DIAGNOSTIC_BYTES,
)
from .standard_local_types import (
    _HOST_PROCESS_ENVIRONMENT_KEYS as _HOST_PROCESS_ENVIRONMENT_KEYS,
)
from .standard_local_types import (
    _MAX_NPM_INSTALLED_ENTRIES as _MAX_NPM_INSTALLED_ENTRIES,
)
from .standard_local_types import (
    _MAX_NPM_INSTALLED_FILE_BYTES as _MAX_NPM_INSTALLED_FILE_BYTES,
)
from .standard_local_types import (
    _MAX_NPM_INSTALLED_TREE_BYTES as _MAX_NPM_INSTALLED_TREE_BYTES,
)
from .standard_local_types import (
    _MAX_NPM_PROCESS_OUTPUT_BYTES as _MAX_NPM_PROCESS_OUTPUT_BYTES,
)
from .standard_local_types import (
    _NPM_EVIDENCE_MANIFEST as _NPM_EVIDENCE_MANIFEST,
)
from .standard_local_types import (
    _PRIVATE_CHILD_PATH as _PRIVATE_CHILD_PATH,
)
from .standard_local_types import (
    _RESOLVED_SBOM as _RESOLVED_SBOM,
)
from .standard_local_types import (
    GeneratedCandidateCommandError as GeneratedCandidateCommandError,
)
from .standard_local_types import (
    LocalComponentToolBinding as LocalComponentToolBinding,
)
from .standard_local_types import (
    LocalGeneratedSourceCustody as LocalGeneratedSourceCustody,
)
from .standard_local_types import (
    LocalIndependentAcceptanceCase as LocalIndependentAcceptanceCase,
)
from .standard_local_types import (
    LocalIndependentAcceptanceOracle as LocalIndependentAcceptanceOracle,
)
from .standard_local_types import (
    LocalProjectPackageCustody as LocalProjectPackageCustody,
)
from .standard_local_types import (
    LocalResolvedExecutionCommand as LocalResolvedExecutionCommand,
)
from .standard_local_types import (
    LocalSourceTreeRegistry as LocalSourceTreeRegistry,
)
from .standard_local_types import (
    LocalStandardLifecycleError as LocalStandardLifecycleError,
)
from .standard_local_types import (
    PersistentServiceAcceptanceError as PersistentServiceAcceptanceError,
)
from .standard_local_types import (
    RegisteredSourceGenerationRunner as RegisteredSourceGenerationRunner,
)
from .standard_local_types import (
    _child_process_environment as _child_process_environment,
)
from .standard_local_types import (
    _directory_export_bytes as _directory_export_bytes,
)
from .standard_local_types import (
    _host_process_environment as _host_process_environment,
)
from .standard_local_types import (
    _local_tree_document as _local_tree_document,
)
from .standard_local_types import (
    _local_tree_identity as _local_tree_identity,
)
from .standard_local_types import (
    _parse_sse_events as _parse_sse_events,
)
from .standard_local_types import (
    _RecordedHostDependencyObserver as _RecordedHostDependencyObserver,
)
from .standard_local_types import (
    _require_generated_export as _require_generated_export,
)
from .standard_local_types import (
    local_generated_source_tree_identity as local_generated_source_tree_identity,
)
from .standard_local_types import (
    local_tree_identity as local_tree_identity,
)
from .standard_local_types import (
    required_command_toolchains as required_command_toolchains,
)
from .standard_target_handler import StandardTargetHandler

_GENERATED_TEST_PROTOCOL_FAILURE_PREFIXES = (
    _standard_local_types._GENERATED_TEST_PROTOCOL_FAILURE_PREFIXES
)


class LocalStandardLifecyclePorts(
    _StandardLocalPlanningMixin,
    _StandardLocalEnvironmentMixin,
    _StandardLocalNpmMixin,
    _StandardLocalPythonSbomMixin,
    _StandardLocalBuildMixin,
    _StandardLocalArtifactsMixin,
    _StandardLocalTestingMixin,
    _StandardLocalExecutionMixin,
    _StandardLocalPackagingMixin,
    _StandardLocalPackagedRunMixin,
    _StandardLocalServiceAcceptanceMixin,
    _StandardLocalProjectAcceptanceMixin,
    _StandardLocalLibraryAcceptanceMixin,
):
    """Production Standard ports backed by isolated directories and host processes."""

    def __init__(
        self,
        *,
        source_trees: LocalSourceTreeRegistry,
        object_root: Path,
        contracts: tuple[ComponentCommandContract, ...],
        tool_bindings: tuple[LocalComponentToolBinding, ...] = (),
        command_phases: tuple[ComponentCommandPhase, ...] = tuple(
            ComponentCommandPhase
        ),
        npm_targets: tuple[StandardNpmTarget, ...] = (),
        native_sdk_inputs: NativeSdkConsumerInputs | None = None,
        python_targets: tuple[StandardPythonTarget, ...] = (),
        python_wheelhouse: Path | None = None,
        provider_environment: Mapping[str, tuple[str, str]] | None = None,
        execution_plan: ComponentExecutionPlan | None = None,
        dependency_observation: HostDependencyObservation | None = None,
        independent_acceptance_oracle: object | None = None,
        browser_driver: object | None = None,
        ipc_surface_probe: object | None = None,
        target_handlers: tuple[StandardTargetHandler, ...] = (),
        shared_cache: BoundSharedCache | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if execution_plan is not None and not isinstance(
            execution_plan, ComponentExecutionPlan
        ):
            raise TypeError("runtime capability bindings require an execution plan")
        self._runtime_execution_plan = execution_plan
        self._runtime_execution_plan_identity = (
            None if execution_plan is None else execution_plan.identity
        )
        required_toolchains = required_command_toolchains(
            contracts, command_phases, npm_targets
        )
        self._command_phases = command_phases
        self.source_trees = source_trees
        if shared_cache is not None and not isinstance(shared_cache, BoundSharedCache):
            raise TypeError("shared cache must bind private configuration")
        self.shared_cache = shared_cache
        self.object_root = object_root.resolve()
        self.object_root.mkdir(parents=True, exist_ok=True)
        self.contracts = {item.component_revision.uri: item for item in contracts}
        if len(self.contracts) != len(contracts):
            raise ValueError("local Component command contracts must be unique")
        self.tool_bindings = {
            item.toolchain_identity.uri: item for item in tool_bindings
        }
        if len(self.tool_bindings) != len(tool_bindings):
            raise ValueError("local toolchain bindings must be unique")
        if set(self.tool_bindings) != required_toolchains:
            raise ValueError(
                "local tool bindings must cover every and only locked "
                "execution toolchain in the selected command phases"
            )
        self.npm_targets = {item.component_revision.uri: item for item in npm_targets}
        if len(self.npm_targets) != len(npm_targets):
            raise ValueError("Standard npm targets must name unique Components")
        for revision, target in self.npm_targets.items():
            contract = self.contracts.get(revision)
            if contract is None:
                raise ValueError("npm target names an unplanned Component")
            build_binding = contract.tool_binding(ComponentCommandPhase.BUILD)
            test_binding = contract.tool_binding(ComponentCommandPhase.TEST)
            execute_binding = contract.tool_binding(ComponentCommandPhase.EXECUTE)
            npm_binding = self.tool_bindings.get(build_binding.toolchain_identity.uri)
            if (
                contract.locked_build_authority_identity != target.identity
                or contract.build_system_resolver_identity
                != target.build_system_resolver_identity
                or contract.build_system_toolchain_identity
                != target.build_system_toolchain_identity
                or build_binding.toolchain_identity
                != target.build_system_toolchain_identity
                or test_binding.toolchain_identity != target.node_toolchain_identity
                or execute_binding.toolchain_identity != target.node_toolchain_identity
                or contract.language_compiler_identity != target.node_toolchain_identity
                or contract.language_runtime_identity != target.node_toolchain_identity
                or (
                    npm_binding is not None
                    and npm_binding.command != target.npm_command
                )
            ):
                raise ValueError(
                    "Standard npm target does not match locked command authority"
                )
        from literate_ai.adapters.native_sdk_consumer import NativeSdkConsumerInputs

        if native_sdk_inputs is not None and not isinstance(
            native_sdk_inputs, NativeSdkConsumerInputs
        ):
            raise TypeError("native SDK inputs require live producer-backed custody")
        self._native_sdk_inputs = native_sdk_inputs
        if any(not isinstance(item, StandardPythonTarget) for item in python_targets):
            raise TypeError("python_targets must contain StandardPythonTarget values")
        self.python_targets = {
            item.component_revision.uri: item for item in python_targets
        }
        if len(self.python_targets) != len(python_targets) or set(
            self.python_targets
        ) & set(self.npm_targets):
            raise ValueError("Python targets must name unique, non-npm Components")
        self.python_wheelhouse = python_wheelhouse
        if python_wheelhouse is not None and not isinstance(python_wheelhouse, Path):
            raise TypeError("python_wheelhouse must be a Path")
        self._python_observers: dict[str, StandardPythonDependencyObserver] = {}
        self._python_execution_trees: dict[str, ContentIdentity] = {}
        for revision, target in self.python_targets.items():
            contract = self.contracts.get(revision)
            if contract is None or (
                contract.locked_build_authority_identity != target.identity
                or contract.build_system_resolver_identity
                != target.build_system_resolver_identity
                or contract.build_system_toolchain_identity
                != target.python_toolchain_identity
                or contract.language_compiler_identity
                != target.python_toolchain_identity
                or contract.language_runtime_identity
                != target.python_toolchain_identity
                or any(
                    contract.tool_binding(phase).toolchain_identity
                    != target.python_toolchain_identity
                    for phase in ComponentCommandPhase
                )
                or (
                    target.python_toolchain_identity.uri in self.tool_bindings
                    and self.tool_bindings[target.python_toolchain_identity.uri].command
                    != target.python_command
                )
            ):
                raise ValueError(
                    "Python target does not match locked command authority"
                )
        if self.python_targets and command_phases and python_wheelhouse is None:
            raise ValueError(
                "Python wheel targets require an explicit provisioned wheel directory"
            )
        self.provider_environment = dict(provider_environment or {})
        self.dependency_observation = (
            dependency_observation or HostDependencyObservation((), ())
        )
        if not isinstance(self.dependency_observation, HostDependencyObservation):
            raise TypeError(
                "dependency_observation must be a HostDependencyObservation"
            )
        self.independent_acceptance_oracle = independent_acceptance_oracle
        # A browser-tool-neutral driver port (ADR-0028/ADR-0004). Tests inject a
        # scripted fake; production defaults to the lazily imported Playwright
        # adapter so importing this module never requires Playwright.
        self.browser_driver = browser_driver
        # A protocol-neutral IPC-surface probe port (ADR-0029/ADR-0004). Tests
        # inject a fake fetch; production defaults to the plain HTTP probe so a
        # persistent-service that declares an IPC-surface conformance oracle is
        # fetched and driven without any protocol toolchain at import time.
        self.ipc_surface_probe = ipc_surface_probe
        environment_names: set[str] = set()
        for export_id, binding in self.provider_environment.items():
            if (
                not isinstance(export_id, str)
                or not export_id
                or not isinstance(binding, tuple)
                or len(binding) != 2
            ):
                raise ValueError("provider environment bindings must be typed pairs")
            environment_name, relative_path = binding
            relative = Path(relative_path)
            if (
                not environment_name.isidentifier()
                or environment_name.upper() != environment_name
                or environment_name in environment_names
                or relative.is_absolute()
                or not relative.parts
                or ".." in relative.parts
            ):
                raise ValueError("provider environment binding is unsafe or ambiguous")
            environment_names.add(environment_name)
        self.clock = clock
        self._evidence_recorder = None
        self._intent_artifacts: dict[str, tuple[ArtifactExport, ...]] = {}
        self._intent_package_artifacts: dict[str, tuple[ArtifactExport, ...]] = {}
        self._library_consumer_bindings: dict[
            str, tuple[LibraryConsumerBinding, ...]
        ] = {}
        self._plans_by_revision: dict[str, StandardComponentBuildPlan] = {}
        self._plan_inputs_by_revision: dict[str, StandardPlanFinalizationInputs] = {}
        self._sdk_build_authorizations: dict[
            str, tuple[BuildRequest, BuildAuthorization]
        ] = {}
        self._planned_exports: dict[str, ArtifactExport] = {}
        self._exports_by_identity: dict[str, ArtifactExport] = {}
        self._artifact_paths: dict[str, Path] = {}
        self._artifact_blob_paths: dict[str, Path] = {}
        self._artifact_blob_bytes: dict[str, bytes] = {}
        self._build_evidence: dict[str, StandardBuildEvidence] = {}
        self._test_evidence: dict[str, StandardGeneratedTestExecutionEvidence] = {}
        self._execution_evidence: dict[str, StandardExecutionEvidence] = {}
        self._build_observations: dict[str, ContentIdentity] = {}
        self._npm_resolution_builds: dict[str, dict[str, object]] = {}
        self._artifact_checkpoints: dict[str, ContentIdentity] = {}
        self._project_packages: dict[str, LocalProjectPackageCustody] = {}
        self.project_packager = None
        self.project_execution_stdout: dict[str, str] = {}
        self.execution_stdout: dict[str, str] = {}
        self.failure_diagnostics: dict[str, str] = {}
        self.build_cache_hits = 0
        self.build_cache_misses = 0
        self.build_cache_hit_seconds = 0.0
        self.build_seconds = 0.0
        if not isinstance(target_handlers, tuple) or any(
            not isinstance(handler, StandardTargetHandler)
            for handler in target_handlers
        ):
            raise TypeError(
                "target_handlers must be a tuple of StandardTargetHandler instances"
            )
        handlers_by_uri: dict[str, StandardTargetHandler] = {}
        for handler in target_handlers:
            uris = handler.target_uris
            if not isinstance(uris, frozenset) or any(
                not isinstance(uri, str) or not uri for uri in uris
            ):
                raise TypeError("target handler target_uris must be a frozenset of str")
            for uri in uris:
                if (
                    uri in handlers_by_uri
                    or uri in self.npm_targets
                    or uri in self.python_targets
                ):
                    raise ValueError(
                        "Standard target handlers must own unique, disjoint Components"
                    )
                handlers_by_uri[uri] = handler
        self._target_handlers: tuple[StandardTargetHandler, ...] = target_handlers
        self._handlers_by_uri: dict[str, StandardTargetHandler] = handlers_by_uri
        for handler in self._target_handlers:
            handler.bind(self)

    @property
    def target_handlers(self) -> tuple[StandardTargetHandler, ...]:
        """Return the ordered tuple of composed ecosystem target handlers."""
        return self._target_handlers

    def target_handler_for(
        self, component_revision: ContentIdentity | str
    ) -> StandardTargetHandler | None:
        """Return the handler owning ``component_revision``, if any."""
        uri = (
            component_revision
            if isinstance(component_revision, str)
            else component_revision.uri
        )
        return self._handlers_by_uri.get(uri)


__all__ = [
    "LocalComponentToolBinding",
    "LocalProjectPackageCustody",
    "LocalSourceTreeRegistry",
    "LocalResolvedExecutionCommand",
    "LocalStandardLifecycleError",
    "PersistentServiceAcceptanceError",
    "LocalStandardLifecyclePorts",
    "RegisteredSourceGenerationRunner",
    "local_generated_source_tree_identity",
    "local_tree_identity",
]
