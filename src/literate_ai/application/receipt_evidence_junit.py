"""E2: admit a pytest JUnit file against its reviewed step, never relabel it.

The required node IDs and any exact count expectation come from the head's own
workflow step text (the pytest arguments and the workflow's own "Reject skipped or
incomplete" guard), not from the XML. Skips are counted and never passes.
"""

from __future__ import annotations

import ast
import json
import re
import shlex
import xml.etree.ElementTree as ElementTree
from collections.abc import Mapping
from dataclasses import dataclass

MAX_JUNIT_BYTES = 64 * 1024 * 1024
_COUNTS = ("tests", "failures", "errors", "skipped")


class ReceiptEvidenceJUnitError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def _error(code: str, message: str) -> None:
    raise ReceiptEvidenceJUnitError(code, message)


@dataclass(frozen=True, slots=True)
class JUnitRequirement:
    """One reviewed JUnit file: its node arguments, exact selection and counts.

    ``selection`` is the exact ordered pytest node-ID list an independent
    ``--collect-only`` run with the same arguments produced at the same head and
    platform. The JUnit file must hold exactly these nodes, once each.
    """

    file: str
    nodes: tuple[str, ...]
    expected: tuple[tuple[str, int], ...] = ()
    selection: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.file, str) or not self.file.endswith(".xml"):
            _error("junit.requirement_invalid", "JUnit file must be an XML path")
        if not self.nodes:
            _error("junit.requirement_invalid", "a JUnit step selects nodes")
        if not isinstance(self.selection, tuple) or len(set(self.selection)) != len(
            self.selection
        ):
            _error("junit.requirement_invalid", "selection must be unique node IDs")
        names = tuple(name for name, _ in self.expected)
        if not set(names) <= set(_COUNTS):
            _error("junit.requirement_invalid", "unknown expected count")


def junit_requirement_from_step(
    run: str, *, guard_run: str | None = None, junit_file: str | None = None
) -> JUnitRequirement:
    """Read the reviewed pytest selection and guard from workflow step text."""

    try:
        words = shlex.split(run.replace("\\\n", " "), posix=True)
    except ValueError as exc:
        raise ReceiptEvidenceJUnitError(
            "junit.requirement_invalid", "step text is not shell words"
        ) from exc
    files = [word.split("=", 1)[1] for word in words if word.startswith("--junitxml=")]
    if junit_file is None:
        if len(files) != 1:
            _error("junit.requirement_invalid", "step must name exactly one JUnit file")
        junit_file = files[0]
    elif junit_file not in files:
        _error("junit.requirement_invalid", "step does not write this JUnit file")
    nodes = tuple(
        word
        for word in words
        if word.startswith("tests/") or word.startswith("tests\\")
    )
    expected: tuple[tuple[str, int], ...] = ()
    if guard_run is not None:
        matches = re.findall(r'\{[^{}]*"tests"\s*:\s*\d+[^{}]*\}', guard_run)
        if len(matches) != 1:
            _error("junit.requirement_invalid", "guard names no exact expectation")
        value = ast.literal_eval(matches[0])
        if not isinstance(value, dict) or any(
            not isinstance(k, str) or type(v) is not int for k, v in value.items()
        ):
            _error("junit.requirement_invalid", "guard expectation is not counts")
        expected = tuple(sorted(value.items()))
    return JUnitRequirement(junit_file, nodes, expected)


def selection_from_collection(document: bytes) -> tuple[str, ...]:
    """The exact node IDs a structured ``--collect-only`` run recorded.

    The collection must have exited 0 with no collection errors and at least one
    unique node; a partial or failed collection refuses rather than being mined.
    """

    try:
        value = json.loads(document)
        nodes = value["nodeids"]
        status = value["exitstatus"]
        errors = value["collection_errors"]
    except (ValueError, KeyError, TypeError, UnicodeError) as exc:
        raise ReceiptEvidenceJUnitError(
            "junit.selection_invalid", "collection record is not structured"
        ) from exc
    if status != 0 or errors != 0:
        _error("junit.selection_invalid", "collection did not complete cleanly")
    if (
        not isinstance(nodes, list)
        or not nodes
        or any(not isinstance(node, str) or not node for node in nodes)
        or len(set(nodes)) != len(nodes)
    ):
        _error("junit.selection_invalid", "collection produced no unique nodes")
    return tuple(nodes)


def _pytest_junit_address(node: str) -> list[str]:
    """Split a node id the way pytest's JUnit writer does.

    Path, ``::`` names, and one outer ``[...]`` parameter stay separate. The
    parameter text stays opaque. This does not import pytest: a framework
    source import of ``_pytest`` is an undeclared distribution.
    """

    path, separator, tail = node.partition("::")
    if not separator:
        names = [path]
        params = None
    else:
        name_part, bracket, param_part = tail.partition("[")
        names = [path, *name_part.split("::")]
        params = param_part.removesuffix("]") if bracket else None
    names[0] = names[0].replace("/", ".")
    if names[0].endswith(".py"):
        names[0] = names[0][:-3]
    if params is not None:
        names[-1] += f"[{params}]"
    return names


def junit_case_identity(node: str) -> tuple[str, str]:
    """The (classname, name) the pinned pytest JUnit writer records for a node.

    Parametrisation IDs stay opaque, matching pytest's node-id split.
    """

    names = _pytest_junit_address(node)
    if len(names) < 2 or any(name == "" for name in names):
        _error("junit.selection_invalid", f"not a test node ID: {node}")
    return ".".join(names[:-1]), names[-1]


def _node_matches(node: str, classname: str, name: str) -> bool:
    path, separator, _ = node.replace("\\", "/").partition("::")
    if not separator:
        # A file or directory selection: any case beneath it.
        module = path.removesuffix(".py").replace("/", ".")
        return classname == module or classname.startswith(module + ".")
    target_class, target_name = junit_case_identity(node)
    if target_class != classname:
        return False
    # An explicit node names one parametrisation ("t[x]") or every one ("t").
    if target_name.endswith("]") and "[" in target_name:
        return name == target_name
    return name == target_name or (
        name.startswith(target_name + "[") and name.endswith("]")
    )


def junit_counts(content: bytes, requirement: JUnitRequirement) -> dict[str, int]:
    """Admit one JUnit file; return its exact counts (skips kept separate)."""

    if not isinstance(content, bytes) or not 1 <= len(content) <= MAX_JUNIT_BYTES:
        _error("junit.invalid", "JUnit bytes are invalid")
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        _error("junit.invalid", "JUnit document type declarations are refused")
    try:
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError as exc:
        raise ReceiptEvidenceJUnitError("junit.invalid", "not JUnit XML") from exc
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    if not suites:
        _error("junit.invalid", "no test suite")
    counts = dict.fromkeys(_COUNTS, 0)
    cases = []
    for suite in suites:
        for key in _COUNTS:
            raw = suite.attrib.get(key, "0")
            if not re.fullmatch(r"\d{1,9}", raw):
                _error("junit.invalid", f"suite {key} is not a count")
            counts[key] += int(raw)
        cases.extend(suite.iter("testcase"))
    observed = {"tests": len(cases), "failures": 0, "errors": 0, "skipped": 0}
    for case in cases:
        children = {child.tag for child in case}
        if "failure" in children:
            observed["failures"] += 1
        if "error" in children:
            observed["errors"] += 1
        if "skipped" in children:
            observed["skipped"] += 1
    if observed != counts:
        _error("junit.invalid", "suite totals do not match their test cases")
    if counts["failures"] or counts["errors"]:
        _error("junit.not_passing", "a JUnit file with failures or errors")
    if counts["tests"] - counts["skipped"] < 1:
        _error("junit.not_passing", "no actual case passed")
    if requirement.expected and dict(requirement.expected) != {
        key: counts[key] for key, _ in requirement.expected
    }:
        _error(
            "junit.expectation_unmet",
            "counts differ from the workflow's exact native expectation",
        )
    if not requirement.selection:
        _error(
            "junit.selection_missing",
            "a JUnit step needs its independently collected node selection",
        )
    observed_cases = [
        (case.attrib.get("classname", ""), case.attrib.get("name", ""))
        for case in cases
    ]
    expected_cases = [junit_case_identity(node) for node in requirement.selection]
    if len(set(observed_cases)) != len(observed_cases):
        _error("junit.membership_mismatch", "a node appears twice in the JUnit file")
    if set(observed_cases) != set(expected_cases):
        _error(
            "junit.membership_mismatch",
            "JUnit cases are not exactly the independently collected selection",
        )
    for node in requirement.nodes:
        if not any(
            _node_matches(
                node, case.attrib.get("classname", ""), case.attrib.get("name", "")
            )
            and "skipped" not in {child.tag for child in case}
            for case in cases
        ):
            _error(
                "junit.node_missing",
                f"required node did not pass: {node}",
            )
    return {**counts, "passed": counts["tests"] - counts["skipped"]}


def junit_expectation(requirement: JUnitRequirement) -> Mapping[str, int]:
    return dict(requirement.expected)


@dataclass(frozen=True, slots=True)
class PytestDiscoverySelection:
    """One pytest step's structured collection from its own discovery job.

    The discovery job runs before, and separately from, the executing job on the
    same reviewed target. ``archive`` is its downloaded artifact (whose SHA-256 is
    the listed ``artifact_digest``); ``member_digest`` is the separate digest of the
    ``pytest-collections/<junit file name>.json`` record inside it.
    """

    job: str
    step: str
    junit_file: str
    discovery_job_id: str
    discovery_job_name: str
    run_id: str
    run_attempt: str
    head_sha: str
    target: str
    artifact_id: str
    artifact_name: str
    artifact_digest: str
    member_digest: str
    archive: bytes

    @property
    def member_name(self) -> str:
        return "pytest-collections/" + self.junit_file.replace("/", "__") + ".json"

    def provenance(self) -> dict[str, str]:
        return {
            "discovery_job_id": self.discovery_job_id,
            "discovery_job_name": self.discovery_job_name,
            "target": self.target,
            "artifact_id": self.artifact_id,
            "artifact_name": self.artifact_name,
            "artifact_digest": self.artifact_digest,
            "member": self.member_name,
            "member_digest": self.member_digest,
        }


_ID = re.compile(r"[1-9][0-9]{0,19}\Z")
_SHA256 = re.compile(r"sha256:[0-9a-f]{64}\Z")


def verified_pytest_selection(
    selection: PytestDiscoverySelection,
    *,
    run_id: str,
    run_attempt: str,
    head_sha: str,
    target: str,
    executing_job_id: str,
    executing_artifact_ids: frozenset[str],
) -> tuple[str, ...]:
    """The exact node selection, only from a bound, independent discovery job."""

    import hashlib
    import io
    import zipfile

    if not isinstance(selection, PytestDiscoverySelection):
        raise TypeError("selection must be a PytestDiscoverySelection")
    if (selection.run_id, selection.run_attempt, selection.head_sha) != (
        run_id,
        run_attempt,
        head_sha,
    ):
        _error("junit.selection_foreign", "selection is from another run or head")
    if selection.target != target:
        _error("junit.selection_target_mismatch", "selection is another job target")
    if (
        not _ID.fullmatch(selection.discovery_job_id)
        or selection.discovery_job_id == executing_job_id
        or selection.artifact_id in executing_artifact_ids
    ):
        _error(
            "junit.selection_not_independent",
            "the executing job cannot supply its own selection",
        )
    for digest in (selection.artifact_digest, selection.member_digest):
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            _error("junit.selection_digest_invalid", "digest format")
    if not isinstance(selection.archive, bytes) or (
        "sha256:" + hashlib.sha256(selection.archive).hexdigest()
        != selection.artifact_digest
    ):
        _error(
            "junit.selection_digest_mismatch",
            "downloaded discovery archive is not the listed artifact",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(selection.archive)) as archive:
            member = archive.read(selection.member_name)
    except (KeyError, zipfile.BadZipFile, OSError) as exc:
        raise ReceiptEvidenceJUnitError(
            "junit.selection_member_missing", "no collection record for this step"
        ) from exc
    if "sha256:" + hashlib.sha256(member).hexdigest() != selection.member_digest:
        _error(
            "junit.selection_digest_mismatch",
            "collection record is not the recorded member digest",
        )
    return selection_from_collection(member)


__all__ = [
    "JUnitRequirement",
    "MAX_JUNIT_BYTES",
    "ReceiptEvidenceJUnitError",
    "junit_counts",
    "junit_expectation",
    "PytestDiscoverySelection",
    "junit_case_identity",
    "verified_pytest_selection",
    "junit_requirement_from_step",
    "selection_from_collection",
]
