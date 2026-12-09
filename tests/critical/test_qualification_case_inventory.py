"""Canonical shared raw-case inventory across multi-Component qualification graphs."""

from __future__ import annotations

import hashlib
import unittest
from dataclasses import fields, replace
from types import SimpleNamespace

from literate_ai.adapters.qualification_capture import (
    QualificationCaptureError,
    capture_qualification_run,
)
from literate_ai.application.artifact_graph import create_artifact_build_graph
from literate_ai.application.standard_project_lifecycle import (
    StandardNodeLifecycleResult,
    StandardProjectLifecycleResult,
)
from literate_ai.contracts import (
    PROJECT_TEST_OUTCOME_PASSED,
    PROJECT_TEST_SUITE_KIND,
    ProjectTestEvidence,
    ProjectTestReceipt,
    ProjectTestSummary,
    StandardNodeCacheDecision,
    StandardNodeCacheOutcome,
    StandardPlannedLifecycleNode,
    StandardProjectLifecycleMembership,
    VersionedContentRef,
    canonical_identity,
)
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.executable_components import SourceGenerationDisposition
from literate_ai.contracts.library_products import LibraryArtifactProduct
from literate_ai.contracts.retained_libraries import RetainedLibraryExportSet
from literate_ai.contracts.standard_lifecycle_policy import (
    STANDARD_FULL_REBUILD_EVIDENCE_KINDS,
)
from literate_ai.source_to_specification.errors import SourceToSpecificationError
from literate_ai.source_to_specification.qualification_lifecycle import (
    QualificationLifecycleExecution,
    QualificationLifecycleRunEvidence,
    QualificationLifecycleRunner,
)
from tests.support import fixtures_test_artifact_graph_contracts as graph_fixtures
from tests.support.fixtures_test_library_products import library_product
from tests.support.fixtures_test_standard_post_source_evidence import _evidence


def _id(label: str):
    return canonical_identity({"qualification-case-inventory-test": label})


class _Lifecycle(StandardProjectLifecycleResult):
    @property
    def identity(self):
        return self._fixture_identity

    @property
    def successful(self):
        return self.admission_identity is not None and self.receipt_identity is not None


def _make_component_acceptance(
    name: str,
    case_ids: tuple,
    *,
    content: bytes,
):
    base = _evidence()
    component = _id(f"component:{name}")
    source_tree = _id(f"source-tree:{name}")
    old_export = base.build.exports[0]
    export = replace(
        old_export,
        component_revision=component,
        source_tree_identity=source_tree,
        role="library",
        blob=BlobRef(
            hashlib.sha256(content).hexdigest(),
            len(content),
            media_type=old_export.media_type,
        ),
    )
    resolved_sbom = replace(
        base.build.resolved_sbom,
        bom_identity=_id(f"sbom:{name}"),
    )
    build = replace(
        base.build,
        component_revision=component,
        source_tree_identity=source_tree,
        exports=(export,),
        resolved_sbom=resolved_sbom,
        resolved_sbom_export_identities=(export.identity,),
    )
    template_case = base.generated_tests.cases[0]
    sorted_case_ids = tuple(sorted(case_ids, key=lambda item: item.uri))
    cases = tuple(
        replace(
            template_case,
            case_id=f"case-{index}",
            case_identity=case_identity,
        )
        for index, case_identity in enumerate(sorted_case_ids)
    )
    tests = replace(
        base.generated_tests,
        component_revision=component,
        build_evidence_identity=build.identity,
        export_identities=build.export_identities,
        generated_test_suite_identity=_id(f"suite:{name}"),
        selected_case_identities=sorted_case_ids,
        selected_count=len(cases),
        executed_count=len(cases),
        passed_count=len(cases),
        cases=cases,
    )
    execution = replace(
        base.execution,
        component_revision=component,
        build_evidence_identity=build.identity,
        export_identities=build.export_identities,
        root_export_identity=export.identity,
    )
    acceptance = replace(
        base,
        component_revision=component,
        build=build,
        generated_test_suite_identity=tests.generated_test_suite_identity,
        generated_tests=tests,
        execution=execution,
    )
    return acceptance


def _make_execution(acceptances: tuple):
    nodes = []
    planned = []
    decisions = []
    for index, acceptance in enumerate(acceptances):
        component = acceptance.component_revision
        node = object.__new__(StandardNodeLifecycleResult)
        object.__setattr__(
            node,
            "source_generation",
            SimpleNamespace(disposition=SourceGenerationDisposition.GENERATED),
        )
        object.__setattr__(node, "component_revision", component)
        object.__setattr__(
            node,
            "source_output",
            SimpleNamespace(
                candidate=SimpleNamespace(
                    tree_identity=acceptance.build.source_tree_identity,
                    workspace_allocation_identity=_id(f"node-ws:{index}"),
                )
            ),
        )
        object.__setattr__(node, "index_identity", _id(f"index:{index}"))
        object.__setattr__(node, "build_evidence", acceptance.build)
        object.__setattr__(node, "generated_test_evidence", acceptance.generated_tests)
        object.__setattr__(node, "acceptance_evidence", acceptance)
        nodes.append(node)

        gen_plan = _id(f"gen-plan:{index}")
        gen_key = _id(f"gen-key:{index}")
        accepted_membership = _id(f"accepted-membership:{index}")
        planned.append(StandardPlannedLifecycleNode(component, gen_plan, gen_key))
        decisions.append(
            StandardNodeCacheDecision(
                component,
                gen_plan,
                gen_key,
                StandardNodeCacheOutcome.FORCED_REGENERATION,
                None,
                _id(f"node-result:{index}"),
                accepted_membership,
                accepted_membership,
                None,
            )
        )

    execution_plan = _id("execution-plan")
    ordered_planned = tuple(
        sorted(planned, key=lambda item: item.component_revision.uri)
    )
    ordered_decisions = tuple(
        sorted(decisions, key=lambda item: item.component_revision.uri)
    )
    membership = StandardProjectLifecycleMembership(
        execution_plan, ordered_planned, ordered_decisions
    )
    aggregate = SimpleNamespace(identity=_id("aggregate"))
    lifecycle = object.__new__(_Lifecycle)
    for attr, value in {
        "_fixture_identity": _id("lifecycle"),
        "execution_plan_identity": execution_plan,
        "node_results": tuple(nodes),
        "lifecycle_membership": membership,
        "admission_identity": _id("admission"),
        "aggregate_receipt": aggregate,
        "receipt_identity": aggregate.identity,
    }.items():
        object.__setattr__(lifecycle, attr, value)

    total = sum(len(item.generated_tests.cases) for item in acceptances)
    evidence = tuple(
        ProjectTestEvidence(kind, _id(f"receipt:{kind}"))
        for kind in sorted(STANDARD_FULL_REBUILD_EVIDENCE_KINDS)
    )
    receipt = ProjectTestReceipt(
        "fixture-project",
        _id("project-revision"),
        lifecycle.aggregate_receipt.identity,
        VersionedContentRef(
            PROJECT_TEST_SUITE_KIND,
            "standard",
            "1.0.0",
            _id("standard-policy"),
        ),
        PROJECT_TEST_OUTCOME_PASSED,
        ProjectTestSummary(total, total, 0, 0),
        lifecycle.identity,
        evidence,
    )
    return QualificationLifecycleExecution(
        lifecycle,
        receipt,
        _id("request"),
        _id("invocation"),
        _id("driver"),
        _id("policy"),
        _id("framework"),
    )


def _make_capture_run(acceptances: tuple, derived: tuple):
    graph_fixture = graph_fixtures.ArtifactGraphTests()
    exports_list = sorted(
        (item.build.exports[0] for item in acceptances),
        key=lambda exp: exp.identity.uri,
    )
    manifests = tuple(graph_fixture.manifest(exp) for exp in exports_list)
    graph = create_artifact_build_graph(
        build_system_driver_identity=graph_fixture.driver,
        manifests=manifests,
        link_roots=tuple(exp.identity for exp in exports_list),
    )
    exports = RetainedLibraryExportSet(
        graph,
        graph.link_plans[0].identity,
        tuple(
            LibraryArtifactProduct(exp, library_product("rust").import_surface)
            for exp in exports_list
        ),
    )
    (
        source_trees,
        source_indices,
        builds,
        sboms,
        suites,
        test_evidences,
        case_identities,
        acceptance_ids,
        cache_ids,
        workspace_ids,
    ) = derived
    values = {
        field.name: _id(field.name)
        for field in fields(QualificationLifecycleRunEvidence)
    }
    values.update(
        target_profile_identity=exports_list[0].target_identity,
        source_tree_identities=source_trees,
        source_index_identities=source_indices,
        build_evidence_identities=builds,
        resolved_sbom_identities=sboms,
        generated_test_suite_identities=suites,
        generated_test_evidence_identities=test_evidences,
        generated_test_case_identities=case_identities,
        acceptance_evidence_identities=acceptance_ids,
        cache_decision_identities=cache_ids,
        node_workspace_identities=workspace_ids,
        generated_test_total=sum(
            len(item.generated_tests.cases) for item in acceptances
        ),
        covered_surface_ids=("diamond.logic",),
    )
    return QualificationLifecycleRunEvidence(**values), exports


class QualificationCaseInventoryTests(unittest.TestCase):
    def test_diamond_nine_executions_three_shared_raw_cases_derive_and_capture(self):
        shared_cases = (_id("raw-case:a"), _id("raw-case:b"), _id("raw-case:c"))
        blobs = {
            "leaf": b"leaf library bytes",
            "left": b"left library bytes",
            "right": b"right library bytes",
        }
        acceptances = tuple(
            _make_component_acceptance(name, shared_cases, content=content)
            for name, content in blobs.items()
        )
        execution = _make_execution(acceptances)

        derived = QualificationLifecycleRunner._derive_standard(execution)
        suites, evidences, cases = derived[4], derived[5], derived[6]
        self.assertEqual(len(suites), 3)
        self.assertEqual(len(evidences), 3)
        self.assertEqual(
            cases,
            tuple(sorted(shared_cases, key=lambda item: item.uri)),
        )

        run, exports = _make_capture_run(acceptances, derived)
        self.assertEqual(run.generated_test_total, 9)
        self.assertEqual(len(run.generated_test_case_identities), 3)

        ordered_acceptances = tuple(
            sorted(acceptances, key=lambda item: item.identity.uri)
        )
        by_digest = {
            hashlib.sha256(content).hexdigest(): content for content in blobs.values()
        }
        capture = capture_qualification_run(
            run,
            exports,
            ordered_acceptances,
            read_blob=lambda ref: by_digest[ref.digest],
            max_bytes=4096,
        )
        self.assertEqual(capture.run.generated_test_total, 9)
        self.assertEqual(len(capture.run.generated_test_case_identities), 3)

    def test_duplicate_case_within_single_suite_refuses_in_derivation_and_capture(self):
        dup = _id("raw-case:dup")
        content = b"single component bytes"
        good = _make_component_acceptance(
            "bad-suite", (dup, _id("raw-case:other")), content=content
        )
        template_case = good.generated_tests.cases[0]
        dup_cases = (
            replace(template_case, case_id="case-0", case_identity=dup),
            replace(template_case, case_id="case-1", case_identity=dup),
        )
        forged_tests = object.__new__(type(good.generated_tests))
        for field in fields(good.generated_tests):
            value = (
                dup_cases
                if field.name == "cases"
                else getattr(good.generated_tests, field.name)
            )
            object.__setattr__(forged_tests, field.name, value)
        forged_acceptance = object.__new__(type(good))
        for field in fields(good):
            value = (
                forged_tests
                if field.name == "generated_tests"
                else getattr(good, field.name)
            )
            object.__setattr__(forged_acceptance, field.name, value)
        execution = _make_execution((forged_acceptance,))

        with self.assertRaisesRegex(
            SourceToSpecificationError, "must not repeat case identities"
        ):
            QualificationLifecycleRunner._derive_standard(execution)

        good_execution = _make_execution((good,))
        derived = QualificationLifecycleRunner._derive_standard(good_execution)
        run, exports = _make_capture_run((good,), derived)
        forged_run = replace(
            run,
            generated_test_case_identities=(dup,),
            acceptance_evidence_identities=(forged_acceptance.identity,),
            generated_test_evidence_identities=(forged_tests.identity,),
            generated_test_total=2,
        )
        with self.assertRaisesRegex(QualificationCaptureError, "run-mismatch"):
            capture_qualification_run(
                forged_run,
                exports,
                (forged_acceptance,),
                read_blob=lambda _ref: content,
                max_bytes=4096,
            )

    def test_distinct_cases_across_components_preserve_complete_case_inventory(self):
        blobs = {
            "leaf": b"distinct leaf bytes",
            "left": b"distinct left bytes",
            "right": b"distinct right bytes",
        }
        acceptances = tuple(
            _make_component_acceptance(
                name,
                tuple(_id(f"{name}:case:{idx}") for idx in range(3)),
                content=content,
            )
            for name, content in blobs.items()
        )
        derived = QualificationLifecycleRunner._derive_standard(
            _make_execution(acceptances)
        )
        self.assertEqual(len(derived[6]), 9)


if __name__ == "__main__":
    unittest.main()
