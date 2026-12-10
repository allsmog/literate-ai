"""E2 JUnit admission over real pytest output and the real workflow text."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from literate_ai.application.receipt_evidence_junit import (
    JUnitRequirement,
    PytestDiscoverySelection,
    ReceiptEvidenceJUnitError,
    junit_counts,
    junit_requirement_from_step,
    selection_from_collection,
    verified_pytest_selection,
)

ROOT = Path(__file__).resolve().parents[2]
_CASES = """import unittest

import pytest


class Native(unittest.TestCase):
    def test_static(self):
        self.assertTrue(True)

    def test_shared(self):
        self.assertTrue(True)

    @unittest.skip("not on this platform")
    def test_skipped(self):
        raise AssertionError


def test_free():
    assert True


@pytest.mark.parametrize("value", ["alpha", "beta"])
def test_param(value):
    assert value
"""
_FAILING = """def test_broken():
    assert False
"""
_OTHER = """import unittest


class Native(unittest.TestCase):
    def test_static(self):
        self.assertTrue(True)

    def test_other(self):
        self.assertTrue(True)

    @unittest.skip("not on this platform")
    def test_skipped(self):
        raise AssertionError


def test_free():
    assert True


def test_param_alpha():
    assert True


def test_param_beta():
    assert True
"""
_COMMON = ["-q", "-o", "addopts=", "-p", "no:randomly", "-p", "no:cacheprovider"]


def _project(source: str, root: Path) -> None:
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "__init__.py").write_text("")
    (root / "tests" / "test_native.py").write_text(source)


def _pytest(source: str, *arguments: str) -> bytes:
    """Run real pytest in a scratch package and return its JUnit bytes."""

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _project(source, root)
        xml = root / "out.xml"
        subprocess.run(
            [sys.executable, "-m", "pytest", *_COMMON, f"--junitxml={xml}", *arguments],
            cwd=root,
            capture_output=True,
            check=False,
        )
        return xml.read_bytes()


def _collect_record(source: str, *arguments: str) -> bytes:
    """The independent pre-execution selection: structured ``--collect-only``."""

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _project(source, root)
        record = root / "selection.json"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                *_COMMON,
                "--collect-only",
                "-p",
                "literate_ai.adapters.pytest_selection_plugin",
                f"--receipt-selection-out={record}",
                *arguments,
            ],
            cwd=root,
            capture_output=True,
            check=False,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        )
        return record.read_bytes()


def _collect(source: str, *arguments: str) -> tuple[str, ...]:
    return selection_from_collection(_collect_record(source, *arguments))


_ODD_IDS = """import pytest


@pytest.mark.parametrize("value", ["a", "b"], ids=["alpha beta", "alpha::beta"])
def test_odd(value):
    assert value
"""
_BROKEN_COLLECTION = """import unittest


class Fine(unittest.TestCase):
    def test_ok(self):
        self.assertTrue(True)


raise RuntimeError("collection fails after defining a good test")
"""


class JUnitAdmissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.selection = _collect(_CASES, "tests/test_native.py")
        cls.passing = _pytest(_CASES, "tests/test_native.py")
        cls.partial = _pytest(_CASES, "tests/test_native.py::Native::test_static")
        cls.failing = _pytest(_FAILING, "tests/test_native.py")
        cls.other = _pytest(_OTHER, "tests/test_native.py")

    def requirement(self, *nodes, expected=(), selection=None):
        return JUnitRequirement(
            "out.xml",
            nodes or ("tests/test_native.py",),
            expected,
            self.selection if selection is None else selection,
        )

    def refuse(self, code, content, requirement=None):
        with self.assertRaises(ReceiptEvidenceJUnitError) as caught:
            junit_counts(content, requirement or self.requirement())
        self.assertEqual(caught.exception.code, code)

    def test_real_full_run_matches_its_collected_selection(self):
        self.assertIn("tests/test_native.py::test_param[alpha]", self.selection)
        counts = junit_counts(
            self.passing,
            self.requirement(
                "tests/test_native.py::Native::test_static",
                "tests/test_native.py::test_param[beta]",
                "tests/test_native.py::test_param",
            ),
        )
        self.assertEqual(
            counts,
            {"tests": 6, "failures": 0, "errors": 0, "skipped": 1, "passed": 5},
        )

    def test_partial_run_is_refused_against_the_whole_file_selection(self):
        self.refuse("junit.membership_mismatch", self.partial)

    def test_duplicated_and_missing_nodes_are_refused_even_with_exact_counts(self):
        mutated = self.passing.replace(b'name="test_shared"', b'name="test_static"', 1)
        guard = (("errors", 0), ("failures", 0), ("skipped", 1), ("tests", 6))
        self.refuse(
            "junit.membership_mismatch", mutated, self.requirement(expected=guard)
        )

    def test_same_count_substitution_is_refused(self):
        self.assertEqual(
            len(_collect(_OTHER, "tests/test_native.py")), len(self.selection)
        )
        self.refuse("junit.membership_mismatch", self.other)

    def test_parametrisation_ids_are_opaque(self):
        selection = _collect(_ODD_IDS, "tests/test_native.py")
        self.assertEqual(
            selection,
            (
                "tests/test_native.py::test_odd[alpha beta]",
                "tests/test_native.py::test_odd[alpha::beta]",
            ),
        )
        counts = junit_counts(
            _pytest(_ODD_IDS, "tests/test_native.py"),
            self.requirement(selection=selection),
        )
        self.assertEqual(counts["passed"], 2)

    def test_failed_or_partial_collection_refuses(self):
        with self.assertRaises(ReceiptEvidenceJUnitError) as caught:
            selection_from_collection(
                _collect_record(_BROKEN_COLLECTION, "tests/test_native.py")
            )
        self.assertEqual(caught.exception.code, "junit.selection_invalid")
        for record in (
            b"not json",
            b'{"nodeids": ["tests/x.py::t"], "collection_errors": 0}',
            b'{"nodeids": [], "collection_errors": 0, "exitstatus": 0}',
            b'{"nodeids": ["a", "a"], "collection_errors": 0, "exitstatus": 0}',
        ):
            with self.subTest(record=record[:30]):
                with self.assertRaises(ReceiptEvidenceJUnitError):
                    selection_from_collection(record)

    def test_failures_skips_guards_and_tampering_refuse(self):
        self.refuse(
            "junit.not_passing",
            self.failing,
            self.requirement(selection=_collect(_FAILING, "tests/test_native.py")),
        )
        self.refuse(
            "junit.node_missing",
            self.passing,
            self.requirement("tests/test_native.py::Native::test_skipped"),
        )
        self.refuse(
            "junit.expectation_unmet",
            self.passing,
            self.requirement(expected=(("skipped", 0), ("tests", 6))),
        )
        self.refuse(
            "junit.invalid", self.passing.replace(b'tests="6"', b'tests="9"', 1)
        )
        self.refuse(
            "junit.selection_missing", self.passing, self.requirement(selection=())
        )
        with self.assertRaises(ReceiptEvidenceJUnitError):
            junit_counts(
                b'<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', self.requirement()
            )

    def test_requirement_is_read_from_the_real_native_step_and_guard(self):
        workflow = yaml.safe_load(
            (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        )
        steps = {step.get("name"): step for step in workflow["jobs"]["checks"]["steps"]}
        requirement = junit_requirement_from_step(
            steps["Qualify static and shared Bazel/Conan consumers"]["run"],
            guard_run=steps["Reject skipped or incomplete native qualification"]["run"],
        )
        self.assertEqual(requirement.file, "cpp-native-qualification.xml")
        self.assertEqual(
            dict(requirement.expected),
            {"tests": 9, "failures": 0, "errors": 0, "skipped": 0},
        )
        self.assertTrue(
            any(
                node.startswith("tests/e2e/test_cpp_bazel_outputs.py")
                for node in requirement.nodes
            )
        )


def _discovery_archive(members: dict[str, bytes]) -> bytes:
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _sha(content: bytes) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(content).hexdigest()


class PytestDiscoveryProvenanceTests(unittest.TestCase):
    """E2's selection comes only from a bound, independent discovery job."""

    BOUND = {
        "run_id": "901",
        "run_attempt": "1",
        "head_sha": "a" * 40,
        "target": "checks",
        "executing_job_id": "5001",
        "executing_artifact_ids": frozenset({"7001"}),
    }

    @classmethod
    def setUpClass(cls):
        cls.record = _collect_record(_CASES, "tests/test_native.py")

    def selection(self, **changes):
        archive = changes.pop(
            "archive",
            _discovery_archive(
                {"pytest-collections/out.xml.json": self.record, "noise.txt": b"x"}
            ),
        )
        fields = {
            "job": "windows-tests",
            "step": "g1-junit",
            "junit_file": "out.xml",
            "discovery_job_id": "5000",
            "discovery_job_name": "discover-receipt-evidence",
            "run_id": "901",
            "run_attempt": "1",
            "head_sha": "a" * 40,
            "target": "checks",
            "artifact_id": "7000",
            "artifact_name": "receipt-evidence-discovery",
            "artifact_digest": _sha(archive),
            "member_digest": _sha(self.record),
            "archive": archive,
        }
        fields.update(changes)
        return PytestDiscoverySelection(**fields)

    def refuse(self, code, selection, **bound):
        with self.assertRaises(ReceiptEvidenceJUnitError) as caught:
            verified_pytest_selection(selection, **{**self.BOUND, **bound})
        self.assertEqual(caught.exception.code, code)

    def test_bound_independent_discovery_yields_the_exact_selection(self):
        selection = self.selection()
        nodes = verified_pytest_selection(selection, **self.BOUND)
        self.assertEqual(nodes, selection_from_collection(self.record))
        self.assertEqual(
            selection.provenance()["member"], "pytest-collections/out.xml.json"
        )

    def test_foreign_dependent_or_altered_discovery_refuses(self):
        self.refuse("junit.selection_foreign", self.selection(run_id="902"))
        self.refuse("junit.selection_foreign", self.selection(head_sha="b" * 40))
        self.refuse("junit.selection_target_mismatch", self.selection(target="other"))
        self.refuse(
            "junit.selection_not_independent", self.selection(discovery_job_id="5001")
        )
        self.refuse(
            "junit.selection_not_independent", self.selection(artifact_id="7001")
        )
        self.refuse(
            "junit.selection_digest_mismatch",
            self.selection(artifact_digest=_sha(b"other archive")),
        )
        self.refuse(
            "junit.selection_digest_mismatch",
            self.selection(member_digest=_sha(b"other record")),
        )
        self.refuse("junit.selection_digest_invalid", self.selection(member_digest="x"))
        missing = _discovery_archive({"pytest-collections/other.xml.json": self.record})
        self.refuse("junit.selection_member_missing", self.selection(archive=missing))
        failed = self.record.replace(b'"exitstatus": 0', b'"exitstatus": 2')
        self.assertNotEqual(failed, self.record)
        archive = _discovery_archive({"pytest-collections/out.xml.json": failed})
        self.refuse(
            "junit.selection_invalid",
            self.selection(archive=archive, member_digest=_sha(failed)),
        )


if __name__ == "__main__":
    unittest.main()
