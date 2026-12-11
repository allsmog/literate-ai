"""Real packaged native library E2E tests for ADR 0087 bounded root repair."""

from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from literate_ai.adapters.candidate_repair import (
    FilesystemStandardCandidateRepairAdapter,
)
from literate_ai.adapters.component_acceptance import (
    DeclaredLibraryAcceptanceCase,
    LibraryAcceptance,
)
from literate_ai.adapters.lifecycle import (
    LocalComponentToolBinding,
    LocalSourceTreeRegistry,
    LocalStandardLifecyclePorts,
    local_tree_identity,
)
from literate_ai.adapters.lifecycle.standard_local import LocalStandardLifecycleError
from literate_ai.adapters.lifecycle.standard_local_library_acceptance import (
    LocalNativeRootAcceptanceRejectedError,
)
from literate_ai.adapters.lifecycle.standard_local_types import (
    LocalProjectPackageCustody,
)
from literate_ai.adapters.qualification_capture import (
    QualificationEvidenceReader,
    QualificationEvidenceRecorder,
    capture_lifecycle_records,
    reopen_qualification_lifecycle,
)
from literate_ai.application.component_generation_context import (
    PreparedComponentGenerationRequest,
)
from literate_ai.contracts.executable_components import (
    NATIVE_ROOT_VALUE_MISMATCH_CODE,
    NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK,
    CandidateAttemptChainDisposition,
    LibraryCapabilityImport,
    LibraryImportSurface,
    NativeRootAcceptanceRejectionClass,
    NativeRootAcceptanceRepairDisposition,
    NativeRootAcceptanceRepairOutcome,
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
    return canonical_identity({"root-acceptance-repair-e2e": label})


_PYTHON_LIBRARY_HARNESS = b"""
import importlib
import json
import sys
from pathlib import Path

package_root = Path(sys.argv[1])
cases = json.loads(sys.argv[3])
sys.path.insert(0, str(package_root))
module = importlib.import_module("money_pkg")
results = []
for case in cases:
    results.append(module.evaluate(case))
print(json.dumps({
    "schema": "literate-ai/library-acceptance-results@1",
    "cases": results,
}))
""".strip()


class _RealPackagedPythonLibraryPorts(fx.LifecyclePorts):
    """Drives real LocalStandardLifecyclePorts._accept_library on sealed packages."""

    def __init__(
        self,
        lock,
        execution,
        names,
        *,
        workspace_root: Path,
        attempt_implementations: tuple[str, ...],
    ) -> None:
        super().__init__(execution, names)
        self.library_exports = True
        self.workspace_root = workspace_root
        self.attempt_implementations = attempt_implementations
        self.attempt_counter = 0
        self.package_dirs: list[Path] = []
        self.generated_prompts: list[bytes] = []
        self.published_sources: list[str] = []
        self.admitted_calls = 0

        root_node = lock.nodes[0]
        binding = LocalComponentToolBinding(sys.executable)
        interface_id = root_node.revision.public_interfaces[0].identity
        surface = LibraryImportSurface(
            language="python",
            package="money_pkg",
            capabilities=(
                LibraryCapabilityImport(
                    capability="money.add",
                    interface_identity=interface_id,
                    module="money_pkg",
                    symbols=("evaluate",),
                ),
            ),
        )
        base_contract = fx.command_contract_fixture(
            lock.root_revision, "money", library_exports=True
        )
        contract = replace(
            base_contract,
            language_compiler_identity=binding.toolchain_identity,
            language_runtime_identity=binding.toolchain_identity,
            tool_bindings=tuple(
                replace(tb, toolchain_identity=binding.toolchain_identity)
                for tb in base_contract.tool_bindings
            ),
            library_import_surface=surface,
        )
        harness_id = ContentIdentity.parse_uri(
            f"sha256:{hashlib.sha256(_PYTHON_LIBRARY_HARNESS).hexdigest()}"
        )
        self.oracle = LibraryAcceptance(
            component="money",
            specification_set_identity=root_node.revision.specification_set_identity,
            public_interface_identities=tuple(
                sorted(
                    (item.identity for item in root_node.revision.public_interfaces),
                    key=lambda item: item.uri,
                )
            ),
            import_surface_identity=surface.identity,
            language="python",
            harness_identity=harness_id,
            harness_content=_PYTHON_LIBRARY_HARNESS,
            cases=(
                DeclaredLibraryAcceptanceCase(
                    case_id="secret_held_out_case_alpha",
                    capability="money.add",
                    arguments=[{"a": 20, "b": 22}],
                    expected_result={"total": 42, "secret_tag": "ORACLE_EXPECTED_42"},
                ),
            ),
        )
        self._custodies: dict[str, LocalProjectPackageCustody] = {}
        self.local_ports = LocalStandardLifecyclePorts(
            source_trees=LocalSourceTreeRegistry(),
            object_root=workspace_root / "objects",
            contracts=(contract,),
            tool_bindings=(binding,),
            independent_acceptance_oracle=self.oracle,
        )
        self.local_ports.retain_evidence_with(
            QualificationEvidenceRecorder(max_bytes=16 * 1024 * 1024, max_records=1024)
        )

    def __call__(self, prepared):
        self.generated_prompts.append(prepared.request.prompt)
        output = super().__call__(prepared)
        tree_identity, _fb, _fbytes, record_blob, _rbytes = fx._source_record(
            f"e2e-money-attempt-{len(self.generated_prompts)}"
        )
        candidate = replace(
            output.candidate,
            tree_identity=tree_identity,
            source_bundle_identity=ContentIdentity.parse_uri(record_blob.identity),
        )
        provenance = replace(output.provenance, candidate_identity=candidate.identity)
        output = replace(
            output,
            candidate=candidate,
            candidate_identity=candidate.identity,
            provenance=provenance,
            provenance_identity=provenance.identity,
        )
        self.generated_outputs[prepared.plan.component_revision.uri] = output
        return output

    def create_project_package(
        self,
        component_lock,
        execution_plan,
        project_build_plan,
        artifact_graph,
        link_plan,
    ):
        plan, result = super().create_project_package(
            component_lock,
            execution_plan,
            project_build_plan,
            artifact_graph,
            link_plan,
        )
        idx = min(self.attempt_counter, len(self.attempt_implementations) - 1)
        self.attempt_counter += 1
        package_dir = self.workspace_root / f"package-{self.attempt_counter}"
        package_dir.mkdir(parents=True, exist_ok=True)
        (package_dir / "money_pkg.py").write_text(
            self.attempt_implementations[idx], encoding="utf-8"
        )
        self.package_dirs.append(package_dir)
        root_export = self.realized_exports[component_lock.root_revision.uri][0]
        self.local_ports._planned_exports[component_lock.root_revision.uri] = (
            root_export
        )
        custody = LocalProjectPackageCustody(
            package_plan=plan,
            package_result=result,
            root=package_dir,
            artifact_paths={root_export.identity.uri: package_dir},
            root_plan=SimpleNamespace(component_revision=component_lock.root_revision),
            generated_test_suite=SimpleNamespace(),
            tree_identity=local_tree_identity(package_dir),
        )
        self._custodies[result.identity.uri] = custody
        return plan, result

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
        custody = self._custodies[result.identity.uri]
        return self.local_ports._accept_library(
            component_lock,
            custody,
            plan,
            result,
            self.oracle,
            root_test_evidence_identity,
            packaged_execution_evidence_identity,
        )

    def publish(self, membership):
        self.published_sources.append(self.names[membership.component_revision.uri])
        return super().publish(membership)

    def admit(self, results):
        self.admitted_calls += 1
        return super().admit(results)


class _FilesystemRepairPort(FilesystemStandardCandidateRepairAdapter):
    """Uses the real candidate-repair diagnosis + sibling workspace creation."""

    def __init__(self, *, root: Path, on_prepare=None) -> None:
        self._diagnostics = {}
        self._pre_build_diagnostics = {}
        self._last_root_cause_class = {}
        self._failure_history = {}
        self._premise_challenge_strike_limit = 2
        self._include_opaque_acceptance_in_tripwire = False
        self._premise_challenges = {}
        self.root = root
        self.on_prepare = on_prepare
        self.prepared_attempts: list[Path] = []

    def prepare_repair(self, original, diagnostic, predecessor_attempt_identities):
        if self.on_prepare is not None:
            self.on_prepare()
        attempt = len(predecessor_attempt_identities)
        workspace_dir = self.root / f"repair-attempt-{attempt}"
        workspace_dir.mkdir(parents=True, exist_ok=True)
        self.prepared_attempts.append(workspace_dir)
        prompt = (
            original.request.prompt
            + (
                f"\n[ADR-0087 repair attempt {attempt}]"
                f"\nfeedback={diagnostic.sanitized_text}"
                f"\ndiagnostic={diagnostic.identity.uri}"
                f"\npredecessor={predecessor_attempt_identities[-1].uri}"
            ).encode()
        )
        prompt_identity = ContentIdentity.parse_uri(
            f"sha256:{hashlib.sha256(prompt).hexdigest()}"
        )
        request = replace(original.request.request, prompt_identity=prompt_identity)
        workspace = replace(
            original.workspace,
            allocation_identity=_id(f"e2e-workspace-{attempt}"),
            locator=str(workspace_dir),
        )
        return replace(
            original,
            request=PreparedComponentGenerationRequest(request, prompt),
            workspace=workspace,
        )


def _single_root_setup():
    lock = fx._single_component_lock(_diamond_lock(), "money")
    execution, requests = _prepared_execution(lock)
    names = _names(lock)
    prepared = fx._prepared_nodes(execution, requests)
    invalidation = _decision(execution, names, "money", ("money",))
    return lock, execution, names, prepared, invalidation


class RootAcceptanceRepairE2ETests(unittest.TestCase):
    def test_real_packaged_python_library_value_mismatch_repairs_and_admits(
        self,
    ) -> None:
        wrong_impl = (
            "def evaluate(case):\n"
            "    return {\n"
            "        'case_id': case['case_id'],\n"
            "        'capability': case['capability'],\n"
            "        'result': {'total': 41, 'secret_tag': 'WRONG_41'},\n"
            "    }\n"
        )
        right_impl = (
            "def evaluate(case):\n"
            "    a = case['arguments'][0]['a']\n"
            "    b = case['arguments'][0]['b']\n"
            "    return {\n"
            "        'case_id': case['case_id'],\n"
            "        'capability': case['capability'],\n"
            "        'result': {'total': a + b, 'secret_tag': 'ORACLE_EXPECTED_42'},\n"
            "    }\n"
        )
        lock, execution, names, prepared, invalidation = _single_root_setup()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ports = _RealPackagedPythonLibraryPorts(
                lock,
                execution,
                names,
                workspace_root=root,
                attempt_implementations=(wrong_impl, right_impl),
            )
            checkpoints = fx._CheckpointRecorder()
            repair = _FilesystemRepairPort(root=root)
            service = fx._service(
                ports,
                checkpoint_recorder=checkpoints,
                candidate_repair_port=repair,
            )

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
            self.assertEqual(ports.published_sources, ["money"])
            self.assertEqual(len(ports.package_dirs), 2)
            self.assertEqual(len(ports.generated_prompts), 2)

            prompt_text = ports.generated_prompts[1].decode("utf-8")
            self.assertIn(NATIVE_ROOT_VALUE_MISMATCH_FEEDBACK, prompt_text)
            self.assertNotIn("secret_held_out_case_alpha", prompt_text)
            self.assertNotIn("ORACLE_EXPECTED_42", prompt_text)
            self.assertNotIn("WRONG_41", prompt_text)

            history = result.root_acceptance_repair_history
            self.assertIsNotNone(history)
            self.assertEqual(
                history.outcome, NativeRootAcceptanceRepairOutcome.ACCEPTED
            )
            self.assertEqual(len(history.records), 1)
            self.assertEqual(
                history.records[0].rejection.rejection_class,
                NativeRootAcceptanceRejectionClass.VALUE_MISMATCH,
            )
            self.assertEqual(
                history.records[0].rejection.code, NATIVE_ROOT_VALUE_MISMATCH_CODE
            )
            self.assertEqual(
                history.records[0].disposition,
                NativeRootAcceptanceRepairDisposition.REPAIRED_CONTINUATION,
            )

            recorder = QualificationEvidenceRecorder(
                max_bytes=16 * 1024 * 1024, max_records=1024
            )
            capture_lifecycle_records(result, recorder)
            reopened = reopen_qualification_lifecycle(
                QualificationEvidenceReader(
                    recorder.entries, max_bytes=16 * 1024 * 1024, max_records=1024
                ),
                result.identity,
            )
            self.assertEqual(reopened, result)

    def test_real_packaged_python_library_persistent_mismatch_exhausts_at_three(
        self,
    ) -> None:
        wrong_impl = (
            "def evaluate(case):\n"
            "    return {\n"
            "        'case_id': case['case_id'],\n"
            "        'capability': case['capability'],\n"
            "        'result': {'total': 0, 'secret_tag': 'ALWAYS_WRONG'},\n"
            "    }\n"
        )
        lock, execution, names, prepared, invalidation = _single_root_setup()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ports = _RealPackagedPythonLibraryPorts(
                lock,
                execution,
                names,
                workspace_root=root,
                attempt_implementations=(wrong_impl, wrong_impl, wrong_impl),
            )
            repair = _FilesystemRepairPort(root=root)
            service = fx._service(ports, candidate_repair_port=repair)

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
            self.assertEqual(len(ports.package_dirs), 3)
            chain = result.candidate_attempt_chains[0]
            self.assertEqual(len(chain.attempts), 3)
            self.assertEqual(
                chain.disposition, CandidateAttemptChainDisposition.EXHAUSTED
            )
            self.assertEqual(
                result.root_acceptance_repair_history.outcome,
                NativeRootAcceptanceRepairOutcome.EXHAUSTED,
            )

    def test_real_packaged_library_capability_and_case_substitutions_terminal(
        self,
    ) -> None:
        wrong_capability_impl = (
            "def evaluate(case):\n"
            "    return {\n"
            "        'case_id': case['case_id'],\n"
            "        'capability': 'money.substituted',\n"
            "        'result': {'total': 42, 'secret_tag': 'ORACLE_EXPECTED_42'},\n"
            "    }\n"
        )
        wrong_case_id_impl = (
            "def evaluate(case):\n"
            "    return {\n"
            "        'case_id': 'wrong_case_id',\n"
            "        'capability': case['capability'],\n"
            "        'result': {'total': 42, 'secret_tag': 'ORACLE_EXPECTED_42'},\n"
            "    }\n"
        )
        for label, impl in (
            ("capability-substitution", wrong_capability_impl),
            ("case-id-substitution", wrong_case_id_impl),
        ):
            with self.subTest(case=label):
                lock, execution, names, prepared, invalidation = _single_root_setup()
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    ports = _RealPackagedPythonLibraryPorts(
                        lock,
                        execution,
                        names,
                        workspace_root=root,
                        attempt_implementations=(impl,),
                    )
                    repair = _FilesystemRepairPort(root=root)
                    service = fx._service(ports, candidate_repair_port=repair)

                    with self.assertRaises(LocalStandardLifecycleError) as ctx:
                        service.execute(
                            execution,
                            component_lock=lock,
                            invalidation=invalidation,
                            prepared_nodes=prepared,
                        )
                    self.assertNotIsInstance(
                        ctx.exception, LocalNativeRootAcceptanceRejectedError
                    )
                    self.assertEqual(len(ports.package_dirs), 1)
                    self.assertEqual(ports.published_sources, [])
                    self.assertEqual(ports.admitted_calls, 0)

    def test_real_sealed_package_tree_mutation_fails_closed_via_live_revalidation(
        self,
    ) -> None:
        wrong_impl = (
            "def evaluate(case):\n"
            "    return {\n"
            "        'case_id': case['case_id'],\n"
            "        'capability': case['capability'],\n"
            "        'result': {'total': 41, 'secret_tag': 'WRONG_41'},\n"
            "    }\n"
        )
        lock, execution, names, prepared, invalidation = _single_root_setup()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ports = _RealPackagedPythonLibraryPorts(
                lock,
                execution,
                names,
                workspace_root=root,
                attempt_implementations=(wrong_impl,),
            )

            def tamper_sealed_package() -> None:
                (ports.package_dirs[-1] / "tampered.txt").write_text(
                    "mutated after rejection", encoding="utf-8"
                )

            repair = _FilesystemRepairPort(root=root, on_prepare=tamper_sealed_package)
            service = fx._service(ports, candidate_repair_port=repair)

            result = service.execute(
                execution,
                component_lock=lock,
                invalidation=invalidation,
                prepared_nodes=prepared,
            )

            self.assertFalse(result.successful)
            self.assertIsNone(result.root_integration)
            self.assertIsNone(result.admission_identity)
            self.assertEqual(len(ports.package_dirs), 1)
            self.assertEqual(ports.published_sources, [])
            self.assertEqual(ports.admitted_calls, 0)
            self.assertEqual(
                result.root_acceptance_repair_history.outcome,
                NativeRootAcceptanceRepairOutcome.TERMINAL,
            )
            self.assertEqual(
                result.root_acceptance_repair_history.records[0].disposition,
                NativeRootAcceptanceRepairDisposition.TERMINAL_REFUSED,
            )

    def test_direct_stub_accept_library_without_target_or_lock_identity_fails_closed(
        self,
    ) -> None:
        wrong_impl = (
            "def evaluate(case):\n"
            "    return {\n"
            "        'case_id': case['case_id'],\n"
            "        'capability': case['capability'],\n"
            "        'result': {'total': 41},\n"
            "    }\n"
        )
        lock, execution, names, _prepared, _invalidation = _single_root_setup()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ports = _RealPackagedPythonLibraryPorts(
                lock,
                execution,
                names,
                workspace_root=root,
                attempt_implementations=(wrong_impl,),
            )
            package_dir = root / "stub-package"
            package_dir.mkdir(parents=True, exist_ok=True)
            (package_dir / "money_pkg.py").write_text(wrong_impl, encoding="utf-8")
            root_node = next(
                node
                for node in lock.nodes
                if node.revision.identity == lock.root_revision
            )
            root_export = SimpleNamespace(
                identity=ContentIdentity.parse_uri(
                    f"sha256:{hashlib.sha256(b'stub-export').hexdigest()}"
                )
            )
            ports.local_ports._planned_exports[lock.root_revision.uri] = root_export
            stub_lock = SimpleNamespace(
                root_revision=lock.root_revision,
                nodes=(root_node,),
            )
            stub_package = SimpleNamespace(identity=root_export.identity)
            stub_custody = SimpleNamespace(
                artifact_paths={root_export.identity.uri: package_dir},
                root=package_dir,
                tree_identity=local_tree_identity(package_dir),
            )
            with self.assertRaisesRegex(
                LocalStandardLifecycleError, "result differs"
            ) as ctx:
                ports.local_ports._accept_library(
                    stub_lock,
                    stub_custody,
                    stub_package,
                    stub_package,
                    ports.oracle,
                    stub_package.identity,
                    stub_package.identity,
                )
            self.assertNotIsInstance(
                ctx.exception, LocalNativeRootAcceptanceRejectedError
            )


if __name__ == "__main__":
    unittest.main()
