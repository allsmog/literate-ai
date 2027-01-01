from __future__ import annotations

import ast
import unittest
from pathlib import Path, PurePosixPath

from literate_ai.projects import load_project
from literate_ai.test_runner_authority import (
    SAMPLE_TEST_RUNNER_SOURCE_PATHS,
)

REPOSITORY = Path(__file__).resolve().parents[2]
RUNNER_MODULE = REPOSITORY / "tests/conformance/support/sample_runner.py"


SAMPLE_RUNNER_SUBMODULES = frozenset(
    {
        "tests/conformance/support/sample_runner_cli.py",
        "tests/conformance/support/sample_runner_compiler.py",
        "tests/conformance/support/sample_runner_contracts.py",
        "tests/conformance/support/sample_runner_diagnostics.py",
        "tests/conformance/support/sample_runner_execution.py",
        "tests/conformance/support/sample_runner_flavors.py",
        "tests/conformance/support/sample_runner_host_e2e.py",
        "tests/conformance/support/sample_runner_orchestration.py",
        "tests/conformance/support/sample_runner_planning.py",
        "tests/conformance/support/sample_runner_receipts.py",
        "tests/conformance/support/sample_runner_scenarios_core.py",
        "tests/conformance/support/sample_runner_scenarios_matrix.py",
        "tests/conformance/support/sample_runner_standard.py",
        "tests/conformance/support/sample_runner_variants.py",
    }
)


def _support_imports(module_path: Path) -> set[str]:
    syntax = ast.parse(module_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(syntax):
        if (
            isinstance(node, ast.ImportFrom)
            and isinstance(node.module, str)
            and node.module.startswith("tests.conformance.support.")
        ):
            imported.add(node.module.replace(".", "/") + ".py")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("tests.conformance.support."):
                    imported.add(alias.name.replace(".", "/") + ".py")
    return imported


class SampleTestRunnerAuthorityTests(unittest.TestCase):
    def test_repository_owned_support_imports_are_in_the_reviewed_closure(self):
        pending = [RUNNER_MODULE]
        visited: set[str] = set()
        imported: set[str] = set()
        while pending:
            current = pending.pop()
            rel = current.relative_to(REPOSITORY).as_posix()
            if rel in visited:
                continue
            visited.add(rel)
            for dep in _support_imports(current):
                if dep != "tests/conformance/support/sample_runner.py":
                    imported.add(dep)
                if dep in SAMPLE_RUNNER_SUBMODULES and dep not in visited:
                    pending.append(REPOSITORY / dep)

        expected = SAMPLE_RUNNER_SUBMODULES | {
            "tests/conformance/support/durable_split_service.py",
            "tests/conformance/support/runtime_oracles.py",
            "tests/conformance/support/standard_service_stack.py",
        }
        self.assertEqual(imported, expected)
        self.assertTrue(imported <= set(SAMPLE_TEST_RUNNER_SOURCE_PATHS))
        project = load_project(REPOSITORY)
        driver = project.definition.lifecycle_driver
        self.assertIsNotNone(driver)
        assert driver is not None
        declared = tuple(PurePosixPath(entry) for entry in driver.implementation_paths)
        for path in imported:
            candidate = PurePosixPath(path)
            self.assertTrue(
                any(
                    candidate == root or root in candidate.parents
                    for root in declared
                ),
                f"{path} is not covered by lifecycle_driver.implementation_paths",
            )

    def test_sample_runner_submodule_dag_is_acyclic_and_bounded(self):
        edges: dict[str, set[str]] = {}
        for rel in sorted(SAMPLE_RUNNER_SUBMODULES):
            path = REPOSITORY / rel
            loc = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLess(loc, 1200, f"{rel} exceeds 1200 LOC ({loc})")
            deps = _support_imports(path)
            self.assertNotIn(
                "tests/conformance/support/sample_runner.py",
                deps,
                f"{rel} must not import the facade module directly",
            )
            edges[rel] = deps & set(SAMPLE_RUNNER_SUBMODULES)

        facade_loc = len(RUNNER_MODULE.read_text(encoding="utf-8").splitlines())
        self.assertLess(
            facade_loc, 800, f"sample_runner.py facade exceeds 800 LOC ({facade_loc})"
        )

        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(node: str) -> None:
            if node in visited:
                return
            self.assertNotIn(node, visiting, f"cycle detected involving {node}")
            visiting.add(node)
            for dep in sorted(edges[node]):
                visit(dep)
            visiting.remove(node)
            visited.add(node)

        for node in sorted(edges):
            visit(node)


if __name__ == "__main__":
    unittest.main()
