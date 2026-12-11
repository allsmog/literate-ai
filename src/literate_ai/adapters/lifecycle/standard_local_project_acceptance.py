"""Native CLI and project-level independent acceptance verification."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from contextlib import ExitStack
from pathlib import Path, PurePosixPath

from literate_ai.application.standard_project_lifecycle import StandardProjectBuildPlan
from literate_ai.contracts import (
    LITAI_SMOKE_MODE_FLAG,
    NATIVE_CLI_ENTRYPOINT_KIND,
    PERSISTENT_SERVICE_ENTRYPOINT_KIND,
    PORTABLE_APPLICATION_ENTRYPOINT_KIND,
    WEB_APPLICATION_ENTRYPOINT_KIND,
)
from literate_ai.contracts.component_locking import ComponentLock
from literate_ai.contracts.executable_components import (
    ComponentCommandPhase,
    ComponentExecutionPlan,
    PackageEntrypoint,
    PackagePlan,
    PackageResult,
)
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.product_json import product_json_values_equal

from .standard_local_types import (
    LocalIndependentAcceptanceCase,
    LocalProjectPackageCustody,
    LocalStandardLifecycleError,
    _call_local_tree_identity,
    _call_path_is_link_or_reparse,
    _call_run_with_tree_kill,
    _child_process_environment,
)


class _StandardLocalProjectAcceptanceMixin:
    """Native CLI and project-level independent acceptance verification."""

    @staticmethod
    def _native_cli_tree(
        root: Path, *, maximum_bytes: int
    ) -> dict[str, dict[str, object]]:
        """Snapshot one bounded regular-file/directory case tree without links."""

        observations: dict[str, dict[str, object]] = {}
        pending = [root]
        total = 0
        while pending:
            parent = pending.pop()
            try:
                children = sorted(parent.iterdir(), key=lambda item: item.name)
            except OSError as exc:
                raise LocalStandardLifecycleError(
                    "native-cli acceptance could not inspect its case tree"
                ) from exc
            for child in children:
                relative = child.relative_to(root).as_posix()
                if len(observations) >= 1024 or _call_path_is_link_or_reparse(child):
                    raise LocalStandardLifecycleError(
                        "native-cli acceptance case tree contains a link/reparse "
                        "point or too many entries"
                    )
                try:
                    metadata = child.stat(follow_symlinks=False)
                except OSError as exc:
                    raise LocalStandardLifecycleError(
                        "native-cli acceptance case tree changed during inspection"
                    ) from exc
                mode = stat.S_IMODE(metadata.st_mode)
                if child.is_dir():
                    observations[relative] = {
                        "kind": "directory",
                        "mode": mode,
                        "size_bytes": 0,
                        "content_identity": None,
                    }
                    pending.append(child)
                    continue
                if not child.is_file():
                    raise LocalStandardLifecycleError(
                        "native-cli acceptance case tree contains a non-file entry"
                    )
                size = metadata.st_size
                total += size
                if total > maximum_bytes or size > maximum_bytes:
                    raise LocalStandardLifecycleError(
                        "native-cli acceptance filesystem exceeded its byte budget"
                    )
                content = child.read_bytes()
                if len(content) != size:
                    raise LocalStandardLifecycleError(
                        "native-cli acceptance file changed during inspection"
                    )
                observations[relative] = {
                    "kind": "file",
                    "mode": mode,
                    "size_bytes": size,
                    "content_identity": "sha256:" + hashlib.sha256(content).hexdigest(),
                }
        return dict(sorted(observations.items()))

    @staticmethod
    def _require_native_cli_content(
        actual: bytes, expected: object, *, label: str
    ) -> None:
        exact = getattr(expected, "exact", None)
        contains = getattr(expected, "contains", ())
        not_contains = getattr(expected, "not_contains", ())
        if exact is not None:
            if actual != exact:
                raise LocalStandardLifecycleError(
                    f"native-cli acceptance {label} exact bytes differed"
                )
            return
        try:
            text = actual.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise LocalStandardLifecycleError(
                f"native-cli acceptance {label} was not valid UTF-8"
            ) from exc
        if any(item not in text for item in contains) or any(
            item in text for item in not_contains
        ):
            raise LocalStandardLifecycleError(
                f"native-cli acceptance {label} predicate failed"
            )

    def _accept_native_cli(
        self,
        custody: LocalProjectPackageCustody,
        package_plan: PackagePlan,
        package_result: PackageResult,
        contract: object,
        root_integration_test_identity: ContentIdentity,
        packaged_execution_identity: ContentIdentity,
        package_entrypoint: PackageEntrypoint | None,
    ) -> ContentIdentity:
        from literate_ai.adapters.component_acceptance import NativeCliAcceptance

        if not isinstance(contract, NativeCliAcceptance):
            raise LocalStandardLifecycleError(
                "native-cli acceptance requires a verifier-owned contract"
            )
        selected = package_entrypoint
        if selected is None:
            matching = tuple(
                item
                for item in package_plan.entrypoints
                if item.name == contract.entrypoint.name
                and item.kind == NATIVE_CLI_ENTRYPOINT_KIND
            )
            if len(matching) != 1:
                raise LocalStandardLifecycleError(
                    "native-cli acceptance could not select one packaged entrypoint"
                )
            selected = matching[0]
        if (
            selected.name != contract.entrypoint.name
            or selected.kind != NATIVE_CLI_ENTRYPOINT_KIND
            or package_result.entrypoints != package_plan.entrypoints
            or package_plan.target_identity != contract.target_identity
        ):
            raise LocalStandardLifecycleError(
                "native-cli package entrypoint or target differs from its contract"
            )
        try:
            executable = custody.artifact_paths[selected.source_identity.uri]
        except KeyError as exc:
            raise LocalStandardLifecycleError(
                "native-cli entrypoint has no packaged artifact custody"
            ) from exc
        if (
            _call_path_is_link_or_reparse(executable)
            or not executable.is_file()
            or not os.access(executable, os.X_OK)
        ):
            raise LocalStandardLifecycleError(
                "native-cli packaged entrypoint is not one executable regular file"
            )
        executable_bytes = executable.read_bytes()
        executable_identity = "sha256:" + hashlib.sha256(executable_bytes).hexdigest()
        observations: list[dict[str, object]] = []
        sdk_resources = custody.native_sdk_resources
        sdk_execution = sdk_resources is not None and bool(sdk_resources.inputs)
        base_command = None
        base_environment = None
        if not sdk_execution:
            base_command = self._packaged_argv(
                custody, ComponentCommandPhase.EXECUTE, selected
            )
            if base_command and base_command[-1] == LITAI_SMOKE_MODE_FLAG:
                base_command = base_command[:-1]
            if not base_command:
                raise LocalStandardLifecycleError(
                    "native-cli packaged command is empty"
                )
            base_environment = _child_process_environment(
                self._packaged_environment(custody)
            )
            base_environment.update(dict(contract.environment))
            base_environment = self._packaged_runtime_environment(
                base_environment, custody, ComponentCommandPhase.EXECUTE, selected
            )

        for case in contract.cases:
            with tempfile.TemporaryDirectory(
                prefix="litai-native-cli-acceptance-", dir=self.object_root
            ) as temporary:
                work = Path(temporary)
                for fixture in case.fixtures:
                    destination = work.joinpath(*PurePosixPath(fixture.path).parts)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(fixture.content)
                    destination.chmod(fixture.mode)
                before = self._native_cli_tree(
                    work, maximum_bytes=contract.filesystem_limit_bytes
                )

                def expand(argument: str, *, case_root: Path = work) -> str:
                    value = argument.replace("{work}", str(case_root))

                    def replace_fixture(match: re.Match[str]) -> str:
                        relative = match.group(1)
                        return str(case_root.joinpath(*PurePosixPath(relative).parts))

                    return re.sub(r"\{file:([^{}]+)\}", replace_fixture, value)

                arguments = tuple(expand(item) for item in case.arguments)
                with ExitStack() as stack:
                    if sdk_execution:
                        scope = stack.enter_context(
                            self._packaged_sdk_command(
                                custody,
                                ComponentCommandPhase.EXECUTE,
                                package_entrypoint=selected,
                                strip_smoke=True,
                                extra_arguments=arguments,
                                environment_overrides=dict(contract.environment),
                                cwd_override=work,
                            )
                        )
                        command = scope.argv
                        environment = dict(scope.environment)
                    else:
                        assert base_command is not None
                        assert base_environment is not None
                        command = (*base_command, *arguments)
                        environment = dict(base_environment)
                    stdin_file = stack.enter_context(tempfile.TemporaryFile())
                    stdout_file = stack.enter_context(tempfile.TemporaryFile())
                    stderr_file = stack.enter_context(tempfile.TemporaryFile())
                    if case.stdin is not None:
                        stdin_file.write(case.stdin)
                    stdin_file.seek(0)
                    try:
                        completed = _call_run_with_tree_kill(
                            command,
                            cwd=work,
                            env=environment,
                            stdin=stdin_file,
                            stdout=stdout_file,
                            stderr=stderr_file,
                            timeout=case.timeout_seconds,
                        )
                    except subprocess.TimeoutExpired as exc:
                        raise LocalStandardLifecycleError(
                            f"native-cli acceptance timed out for {case.case_id!r}"
                        ) from exc
                    stdout_size = stdout_file.tell()
                    stderr_size = stderr_file.tell()
                    if (
                        stdout_size > contract.stdout_limit_bytes
                        or stderr_size > contract.stderr_limit_bytes
                    ):
                        raise LocalStandardLifecycleError(
                            "native-cli acceptance stream exceeded its byte budget"
                        )
                    stdout_file.seek(0)
                    stderr_file.seek(0)
                    stdout = stdout_file.read()
                    stderr = stderr_file.read()
                expected_exit = case.expected_exit_code
                exit_matches = (
                    completed.returncode != 0
                    if expected_exit == "nonzero"
                    else completed.returncode == expected_exit
                )
                if not exit_matches:
                    raise LocalStandardLifecycleError(
                        "native-cli acceptance exit status differed for "
                        f"{case.case_id!r}: expected {expected_exit}, observed "
                        f"{completed.returncode}"
                    )
                self._require_native_cli_content(
                    stdout, case.stdout, label=f"stdout for {case.case_id!r}"
                )
                self._require_native_cli_content(
                    stderr, case.stderr, label=f"stderr for {case.case_id!r}"
                )
                after = self._native_cli_tree(
                    work, maximum_bytes=contract.filesystem_limit_bytes
                )
                if any(after.get(path) != value for path, value in before.items()):
                    raise LocalStandardLifecycleError(
                        "native-cli acceptance changed or removed an input fixture"
                    )
                created = {
                    path: value for path, value in after.items() if path not in before
                }
                expected_paths = {item.path for item in case.filesystem}
                if set(created) != expected_paths:
                    raise LocalStandardLifecycleError(
                        "native-cli acceptance filesystem delta differed from the "
                        "complete declared projection"
                    )
                for expected in case.filesystem:
                    observed = created[expected.path]
                    if (
                        observed["kind"] != expected.kind
                        or observed["mode"] != expected.mode
                        or observed["size_bytes"] > expected.maximum_bytes
                    ):
                        raise LocalStandardLifecycleError(
                            "native-cli acceptance filesystem metadata differed for "
                            f"{expected.path!r}"
                        )
                    if expected.kind == "file":
                        content = work.joinpath(
                            *PurePosixPath(expected.path).parts
                        ).read_bytes()
                        assert expected.content is not None
                        self._require_native_cli_content(
                            content,
                            expected.content,
                            label=f"file {expected.path!r}",
                        )
                if (
                    _call_local_tree_identity(custody.root) != custody.tree_identity
                    or executable.read_bytes() != executable_bytes
                ):
                    raise LocalStandardLifecycleError(
                        "native-cli acceptance changed immutable package custody"
                    )
                observations.append(
                    {
                        "case_identity": case.identity.uri,
                        "exit_code": completed.returncode,
                        "stdout_identity": "sha256:"
                        + hashlib.sha256(stdout).hexdigest(),
                        "stderr_identity": "sha256:"
                        + hashlib.sha256(stderr).hexdigest(),
                        "filesystem": created,
                    }
                )
        return self._record_evidence(
            {
                "schema": "literate-ai/local-native-cli-acceptance@2",
                "package_plan_identity": package_plan.identity.uri,
                "package_result_identity": package_result.identity.uri,
                "root_integration_test_identity": root_integration_test_identity.uri,
                "packaged_execution_identity": packaged_execution_identity.uri,
                "contract_identity": contract.identity.uri,
                "entrypoint_identity": contract.entrypoint_identity.uri,
                "packaged_executable_identity": executable_identity,
                "target_identity": contract.target_identity.uri,
                "observations": observations,
            }
        )

    def accept_project_independently(
        self,
        component_lock: ComponentLock,
        execution_plan: ComponentExecutionPlan,
        project_build_plan: StandardProjectBuildPlan,
        package_plan: PackagePlan,
        package_result: PackageResult,
        root_integration_test_identity: ContentIdentity,
        packaged_execution_identity: ContentIdentity,
        *,
        _selected_entrypoint: PackageEntrypoint | None = None,
        _selected_oracle: object | None = None,
    ) -> ContentIdentity:
        self._require_full_command_scope()
        from literate_ai.adapters.authored_qualification_oracles import (
            CurrentAuthoredQualificationOracles,
        )

        if isinstance(
            self.independent_acceptance_oracle, CurrentAuthoredQualificationOracles
        ):
            from literate_ai.adapters.authored_graph_acceptance import (
                accept_authored_graph,
            )

            if _selected_entrypoint is not None or _selected_oracle is not None:
                raise LocalStandardLifecycleError(
                    "authored graph acceptance requires its complete original owner"
                )
            custody = self.project_package_custody(package_plan, package_result)

            def accept_node(binding):
                return self._accept_library(
                    component_lock,
                    custody,
                    package_plan,
                    package_result,
                    binding.oracle,
                    root_integration_test_identity,
                    packaged_execution_identity,
                    component_revision=binding.component_revision_identity,
                )

            return accept_authored_graph(
                self.independent_acceptance_oracle,
                component_lock,
                execution_plan,
                package_plan,
                package_result,
                root_integration_test_identity,
                packaged_execution_identity,
                accept_node=accept_node,
                record=self._record_evidence,
            )
        from literate_ai.adapters.component_acceptance import (
            INDEPENDENT_ACCEPTANCE_EXEMPT_SCHEMA,
            ComponentAcceptanceError,
            ComponentAcceptanceOracleBundle,
            LintRenderAcceptance,
        )

        root_revision = getattr(component_lock, "root_revision", None)
        root_contract = self.contracts.get(getattr(root_revision, "uri", ""))
        if (
            _selected_entrypoint is None
            and root_contract is not None
            and root_contract.is_library
        ):
            from literate_ai.adapters.component_acceptance import LibraryAcceptance

            oracle = self.independent_acceptance_oracle
            if not isinstance(oracle, LibraryAcceptance):
                raise LocalStandardLifecycleError(
                    "importable library acceptance requires a verifier-owned "
                    "library oracle"
                )
            custody = self.project_package_custody(package_plan, package_result)
            return self._accept_library(
                component_lock,
                custody,
                package_plan,
                package_result,
                oracle,
                root_integration_test_identity,
                packaged_execution_identity,
            )
        if _selected_entrypoint is None and len(package_plan.entrypoints) > 1:
            bundle = self.independent_acceptance_oracle
            if not isinstance(bundle, ComponentAcceptanceOracleBundle):
                raise LocalStandardLifecycleError(
                    "multi-entrypoint acceptance requires a verifier-owned "
                    "oracle bundle"
                )
            observations = []
            for entrypoint in package_plan.entrypoints:
                unit = entrypoint.deployment_unit
                if unit is None:
                    raise LocalStandardLifecycleError(
                        "multi-entrypoint package lost its deployment-unit binding"
                    )
                try:
                    binding = bundle.for_deployment_unit(unit)
                except ComponentAcceptanceError as exc:
                    raise LocalStandardLifecycleError(
                        f"{exc.code}: {exc.message}"
                    ) from exc
                if (
                    binding.entrypoint_name != entrypoint.name
                    or binding.entrypoint_kind != entrypoint.kind
                ):
                    raise LocalStandardLifecycleError(
                        "packaged entrypoint differs from its verifier-owned binding"
                    )
                observation = self.accept_project_independently(
                    component_lock,
                    execution_plan,
                    project_build_plan,
                    package_plan,
                    package_result,
                    root_integration_test_identity,
                    packaged_execution_identity,
                    _selected_entrypoint=entrypoint,
                    _selected_oracle=binding.oracle,
                )
                observations.append(
                    {
                        "deployment_unit": unit,
                        "entrypoint_identity": entrypoint.source_identity.uri,
                        "oracle_binding_identity": binding.identity.uri,
                        "observation_identity": observation.uri,
                    }
                )
            return self._record_evidence(
                {
                    "schema": "literate-ai/multi-entrypoint-independent-acceptance@1",
                    "package_plan_identity": package_plan.identity.uri,
                    "package_result_identity": package_result.identity.uri,
                    "oracle_bundle_identity": bundle.identity.uri,
                    "entrypoints": observations,
                }
            )
        entrypoints = (
            package_plan.entrypoints
            if _selected_entrypoint is None
            else (_selected_entrypoint,)
        )
        oracle = (
            self.independent_acceptance_oracle
            if _selected_entrypoint is None
            else _selected_oracle
        )
        if isinstance(oracle, LintRenderAcceptance):
            try:
                observation = oracle.accept(component_lock)
            except ComponentAcceptanceError as exc:
                raise LocalStandardLifecycleError(f"{exc.code}: {exc.message}") from exc
            return self._record_evidence(
                {
                    "schema": (
                        "literate-ai/local-independent-lint-render-acceptance@1"
                    ),
                    "package_plan_identity": package_plan.identity.uri,
                    "package_result_identity": package_result.identity.uri,
                    "root_integration_test_identity": (
                        root_integration_test_identity.uri
                    ),
                    "packaged_execution_identity": packaged_execution_identity.uri,
                    "oracle_identity": oracle.identity.uri,
                    "observation_identity": observation.uri,
                }
            )
        if not entrypoints:
            # A library-only Component (#114) has no single-shot invocation for a
            # CLI JSON oracle. Absent a lint-and-render snapshot contract it stays
            # exempt, same as the non-portable-application case below (#32).
            return self._record_evidence(
                {
                    "schema": INDEPENDENT_ACCEPTANCE_EXEMPT_SCHEMA,
                    "entrypoint_kind": None,
                    "package_plan_identity": package_plan.identity.uri,
                }
            )
        entrypoint_kind = entrypoints[0].kind
        if entrypoint_kind == PERSISTENT_SERVICE_ENTRYPOINT_KIND:
            from literate_ai.adapters.component_acceptance import (
                IpcSurfaceConformanceAcceptance,
                PersistentServiceAcceptance,
            )

            contract = oracle
            # ADR-0029: a persistent-service may declare an IPC-surface conformance
            # oracle instead of the plain HTTP probe -- same entrypoint kind, same
            # --litai-serve launch, but the served self-description is fetched and
            # the responses validated against the declared schema.
            if isinstance(contract, IpcSurfaceConformanceAcceptance):
                contract.require_current(component_lock)
                custody = self.project_package_custody(package_plan, package_result)
                return self._accept_ipc_surface_conformance(
                    custody,
                    package_plan,
                    package_result,
                    contract,
                    root_integration_test_identity,
                    packaged_execution_identity,
                    _selected_entrypoint,
                )
            if not isinstance(contract, PersistentServiceAcceptance):
                raise LocalStandardLifecycleError(
                    "persistent-service acceptance requires a verifier-owned contract"
                )
            contract.require_current(component_lock)
            custody = self.project_package_custody(package_plan, package_result)
            return self._accept_persistent_service(
                custody,
                package_plan,
                package_result,
                contract,
                root_integration_test_identity,
                packaged_execution_identity,
                _selected_entrypoint,
            )
        if entrypoint_kind == WEB_APPLICATION_ENTRYPOINT_KIND:
            from literate_ai.adapters.component_acceptance import (
                BrowserInteractionAcceptance,
            )

            contract = oracle
            if not isinstance(contract, BrowserInteractionAcceptance):
                raise LocalStandardLifecycleError(
                    "browser-interaction acceptance requires a verifier-owned contract"
                )
            contract.require_current(component_lock)
            custody = self.project_package_custody(package_plan, package_result)
            return self._accept_browser_frontend(
                custody,
                package_plan,
                package_result,
                contract,
                root_integration_test_identity,
                packaged_execution_identity,
                _selected_entrypoint,
            )
        if entrypoint_kind == NATIVE_CLI_ENTRYPOINT_KIND:
            from literate_ai.adapters.component_acceptance import NativeCliAcceptance

            if not isinstance(oracle, NativeCliAcceptance):
                raise LocalStandardLifecycleError(
                    "native-cli acceptance requires a verifier-owned contract"
                )
            try:
                oracle.require_current(component_lock)
            except ComponentAcceptanceError as exc:
                raise LocalStandardLifecycleError(f"{exc.code}: {exc.message}") from exc
            custody = self.project_package_custody(package_plan, package_result)
            return self._accept_native_cli(
                custody,
                package_plan,
                package_result,
                oracle,
                root_integration_test_identity,
                packaged_execution_identity,
                _selected_entrypoint,
            )
        if entrypoint_kind != PORTABLE_APPLICATION_ENTRYPOINT_KIND:
            # Entrypoint kinds without defined verifier interaction semantics remain
            # explicitly exempt rather than inheriting the portable CLI contract.
            return self._record_evidence(
                {
                    "schema": INDEPENDENT_ACCEPTANCE_EXEMPT_SCHEMA,
                    "entrypoint_kind": entrypoint_kind,
                    "package_plan_identity": package_plan.identity.uri,
                }
            )
        custody = self.project_package_custody(package_plan, package_result)
        if oracle is None:
            raise LocalStandardLifecycleError(
                "independent project acceptance requires a verifier-owned oracle"
            )
        oracle_identity = oracle.identity
        if not isinstance(oracle_identity, ContentIdentity):
            raise LocalStandardLifecycleError(
                "independent acceptance oracle has no typed identity"
            )
        cases = oracle.cases(component_lock)
        if (
            not cases
            or any(
                not isinstance(item, LocalIndependentAcceptanceCase) for item in cases
            )
            or len({item.case_id for item in cases}) != len(cases)
        ):
            raise LocalStandardLifecycleError(
                "independent acceptance oracle must return unique typed cases"
            )
        if oracle.identity != oracle_identity:
            raise LocalStandardLifecycleError(
                "independent acceptance oracle identity changed during resolution"
            )
        sdk_resources = custody.native_sdk_resources
        sdk_execution = sdk_resources is not None and bool(sdk_resources.inputs)
        command = None
        if not sdk_execution:
            command = self._packaged_argv(
                custody, ComponentCommandPhase.EXECUTE, _selected_entrypoint
            )
            if command and command[-1] == LITAI_SMOKE_MODE_FLAG:
                command = command[:-1]
        observations = []
        for case in cases:
            if sdk_execution:
                completed = self._run_packaged_sdk(
                    custody,
                    ComponentCommandPhase.EXECUTE,
                    extra_arguments=(case.arguments_document.decode("utf-8"),),
                    package_entrypoint=_selected_entrypoint,
                    strip_smoke=True,
                )
            else:
                assert command is not None
                completed = _call_run_with_tree_kill(
                    (
                        *command,
                        case.arguments_document.decode("utf-8"),
                    ),
                    cwd=custody.root,
                    env=self._packaged_runtime_environment(
                        _child_process_environment(self._packaged_environment(custody)),
                        custody,
                        ComponentCommandPhase.EXECUTE,
                        _selected_entrypoint,
                    ),
                    text=True,
                    timeout=60,
                )
            if completed.returncode != 0:
                raise LocalStandardLifecycleError(
                    "independent packaged acceptance invocation failed: "
                    + completed.stderr.strip()
                )
            if _call_local_tree_identity(custody.root) != custody.tree_identity:
                raise LocalStandardLifecycleError(
                    "independent acceptance mutated immutable package custody"
                )
            try:
                result = json.loads(completed.stdout)
            except (json.JSONDecodeError, TypeError) as exc:
                raise LocalStandardLifecycleError(
                    "independent acceptance did not emit one JSON result"
                ) from exc
            if not product_json_values_equal(
                result, json.loads(case.expected_result_document)
            ):
                expected = json.loads(case.expected_result_document)
                raise LocalStandardLifecycleError(
                    f"independent acceptance result differs for {case.case_id!r}; "
                    f"expected={self._record_product_evidence(expected).uri}; "
                    f"actual={self._record_product_evidence(result).uri}; "
                    f"oracle={oracle_identity.uri}"
                )
            observation = {
                "case_id": case.case_id,
                "case_identity": case.identity.uri,
                "stdout_identity": self._record_evidence(completed.stdout).uri,
                "stderr_identity": self._record_evidence(completed.stderr).uri,
                "result_identity": self._record_product_evidence(result).uri,
            }
            native_execution_identity = getattr(
                completed, "native_sdk_execution_identity", None
            )
            if native_execution_identity is not None:
                observation["native_sdk_execution_identity"] = (
                    native_execution_identity.uri
                )
            observations.append(observation)
        return self._record_evidence(
            {
                "schema": "literate-ai/local-independent-project-acceptance@1",
                "package_plan_identity": package_plan.identity.uri,
                "package_result_identity": package_result.identity.uri,
                "root_integration_test_identity": (root_integration_test_identity.uri),
                "packaged_execution_identity": packaged_execution_identity.uri,
                "oracle_identity": oracle_identity.uri,
                "observations": observations,
            }
        )
