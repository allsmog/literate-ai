"""E3/E4/E5: admit release steps from their own evidence-ledger runs.

Every ``$(STEP)``-wrapped Make target and the release gate runner write a
``literate-ai/evidence-ledger@1`` run (``index.json`` plus retained output files).
These validators read that run and its retained bytes; they never accept a bare
success flag or exit status, and they never relabel a step's output as tests.

* E5 command result: one ``steps/<target>`` node that passed, with its retained
  stdout/stderr bytes matching their recorded digests.
* E3 wheel smoke: an E5 ``wheel-check`` step whose final stdout line is the
  smoke script's own JSON result with ``ok: true`` and the exact wheel identity.
* E4 release gate: one ``release/gate/<suite>/<gate>`` node per reviewed gate, in
  the reviewed order, each passed, inside a passed run.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence

from .standard_tested_pin_binding import StandardTestedPinBindingError

LEDGER_SCHEMA = "literate-ai/evidence-ledger@1"
# The release gate per platform. POSIX runs the raw E4 gate runner
# (``make release-check``: RELEASE_GATES under the ``release-check`` suite);
# Windows runs ``scripts/windows_release_gate.py``, whose reviewed gate sequence
# is below, each a ledger node under the ``windows-release-gate`` suite. The
# admitted wheel and test ladder run in parallel there, as one gate.
POSIX_GATE_SUITE = "release-check"
WINDOWS_GATE_SUITE = "windows-release-gate"
WINDOWS_RELEASE_GATES = (
    "preflight",
    "environment",
    "compile",
    "lint",
    "openspec",
    "wheel-and-tests",
    "installed-e2e",
)
LEDGER_NODE_SCHEMA = "literate-ai/evidence-ledger-node@1"
MAX_LEDGER_BYTES = 16 * 1024 * 1024
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


class ReceiptEvidenceStepError(StandardTestedPinBindingError):
    """A release step's evidence does not prove the reviewed step passed."""


def _error(code: str, message: str) -> None:
    raise ReceiptEvidenceStepError(code, message)


def _ledger(index: bytes) -> dict:
    if not isinstance(index, bytes) or not 1 <= len(index) <= MAX_LEDGER_BYTES:
        _error("step.ledger_invalid", "ledger index bytes are invalid")
    try:
        value = json.loads(index)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ReceiptEvidenceStepError(
            "step.ledger_invalid", "ledger index is not JSON"
        ) from exc
    if (
        not isinstance(value, dict)
        or value.get("schema") != LEDGER_SCHEMA
        or not isinstance(value.get("nodes"), list)
        or value.get("node_count") != len(value["nodes"])
    ):
        _error("step.ledger_invalid", "not an evidence ledger index")
    if value.get("state") != "passed" or not value.get("closed_at"):
        _error("step.not_passed", "the evidence run did not close as passed")
    for node in value["nodes"]:
        if not isinstance(node, dict) or node.get("schema") != LEDGER_NODE_SCHEMA:
            _error("step.ledger_invalid", "ledger node shape")
    return value


def _passed(node: Mapping[str, object]) -> None:
    if node.get("state") != "passed" or node.get("error") is not None:
        _error("step.not_passed", "a required step node did not pass")
    if not node.get("ended_at"):
        _error("step.not_passed", "a required step node did not finish")


def _retained_outputs(
    node: Mapping[str, object], files: Mapping[str, bytes]
) -> dict[str, bytes]:
    outputs = node.get("outputs")
    if not isinstance(outputs, list):
        _error("step.ledger_invalid", "node outputs")
    retained: dict[str, bytes] = {}
    for output in outputs:
        if not isinstance(output, dict):
            _error("step.ledger_invalid", "node output")
        path, digest, size = (
            output.get("path"),
            output.get("digest"),
            output.get("bytes"),
        )
        role = output.get("role")
        if (
            not isinstance(path, str)
            or not isinstance(digest, str)
            or not _DIGEST.fullmatch(digest)
            or type(size) is not int
            or output.get("retention") != "retained"
        ):
            _error("step.ledger_invalid", "output record")
        content = files.get(path)
        if content is None:
            _error("step.output_missing", f"retained output {path} is absent")
        if len(content) != size or "sha256:" + hashlib.sha256(content).hexdigest() != (
            digest
        ):
            _error("step.output_mismatch", f"retained output {path} changed")
        if role in retained:
            _error("step.ledger_invalid", "duplicate output role")
        retained[str(role)] = content
    if not {"stdout", "stderr"} <= set(retained):
        _error("step.output_missing", "stdout and stderr must be retained")
    return retained


def command_step_result(
    index: bytes,
    files: Mapping[str, bytes],
    *,
    step: str,
    argv: Sequence[str],
) -> dict[str, bytes]:
    """E5: exactly one passed ``steps/<step>`` node that ran exactly ``argv``.

    ``argv`` is the reviewed invocation derived independently at the head (see
    :func:`reviewed_step_invocation`), executable included; a matching tail with
    another executable or another command refuses.
    """

    if not argv or any(not isinstance(item, str) or not item for item in argv):
        _error("step.requirement_invalid", "a reviewed argv is required")
    value = _ledger(index)
    nodes = [node for node in value["nodes"] if node.get("path") == f"steps/{step}"]
    if len(value["nodes"]) != 1 or len(nodes) != 1:
        _error("step.node_mismatch", "the run is not exactly the reviewed step")
    node = nodes[0]
    if node.get("operation") != "release.step":
        _error("step.node_mismatch", "node is not a release step")
    _passed(node)
    recorded = (node.get("pins") or {}).get("argv")
    if not isinstance(recorded, list) or recorded != list(argv):
        _error("step.invocation_mismatch", "step ran another command or tool")
    return _retained_outputs(node, files)


WHEEL_SMOKE_TOOL = "scripts/wheel_smoke.py"


def wheel_smoke_result(
    index: bytes,
    files: Mapping[str, bytes],
    *,
    argv: Sequence[str],
    wheel_identity: str,
    step: str = "wheel-check",
) -> dict[str, object]:
    """E3: the reviewed smoke script's own final JSON result for the exact wheel."""

    if len(argv) < 2 or argv[1] != WHEEL_SMOKE_TOOL:
        _error("wheel.tool_mismatch", "the reviewed invocation is not the smoke tool")
    outputs = command_step_result(index, files, step=step, argv=argv)
    lines = [line for line in outputs["stdout"].splitlines() if line.strip()]
    if not lines:
        _error("wheel.result_missing", "wheel smoke printed no result")
    try:
        result = json.loads(lines[-1])
    except (ValueError, UnicodeError) as exc:
        raise ReceiptEvidenceStepError(
            "wheel.result_missing", "final stdout line is not the JSON result"
        ) from exc
    if not isinstance(result, dict) or result.get("ok") is not True:
        _error("wheel.not_passing", "wheel smoke result is not ok")
    if not _DIGEST.fullmatch(wheel_identity) or result.get("wheel_identity") != (
        wheel_identity
    ):
        _error("wheel.identity_mismatch", "smoke result names another wheel")
    for key in ("wheel", "retained_manifest", "version"):
        if not isinstance(result.get(key), str) or not result[key]:
            _error("wheel.result_incomplete", f"wheel smoke result lacks {key}")
    return result


def release_gate_result(
    index: bytes,
    *,
    suite: str,
    gates: Sequence[str],
    pins: Mapping[str, str],
) -> tuple[str, ...]:
    """E4: one passed gate node per reviewed gate, in order, at its current pin.

    ``pins`` maps every reviewed gate to the pin the verifier resolves at the head
    (see :func:`reviewed_gate_pins`); a node recording any other pin refuses.
    """

    if not gates or len(set(gates)) != len(gates):
        _error("gate.requirement_invalid", "reviewed gates must be unique")
    if set(pins) != set(gates):
        _error("gate.requirement_invalid", "every reviewed gate needs its pin")
    value = _ledger(index)
    prefix = f"release/gate/{suite}/"
    nodes = [
        node
        for node in value["nodes"]
        if isinstance(node.get("path"), str) and node["path"].startswith(prefix)
    ]
    nodes.sort(key=lambda node: str(node.get("started_at")))
    ran = tuple(str(node["path"]).removeprefix(prefix) for node in nodes)
    if ran != tuple(gates):
        _error(
            "gate.set_mismatch",
            "gate nodes are not exactly the reviewed gates in order",
        )
    for node in nodes:
        gate = str(node["path"]).removeprefix(prefix)
        if node.get("operation") != "release.gate.checkpoint":
            _error("gate.set_mismatch", "node is not a gate checkpoint")
        recorded = node.get("pins") or {}
        if recorded.get("gate") != gate:
            _error("gate.set_mismatch", "gate node pins")
        if recorded.get("pin") != pins[gate]:
            _error("gate.pin_mismatch", "gate ran at another pin than the head's")
        _passed(node)
    return ran


_STEP_LINE = re.compile(r"scripts/litai_step\.py --name (\S+) -- (.+)\Z")


def reviewed_step_invocations(
    root, target: str, make_arguments: Sequence[str] = ("PYTHON=python",)
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Every ``(ledger step, exact argv)`` the head's Makefile runs for ``target``.

    Derived with ``make -n`` (which also plans recursive ``$(MAKE)`` lines) from the
    head checkout and the workflow's own make arguments, in a clean environment,
    never from the evidence being checked.
    """

    import os
    import shlex
    import subprocess

    environment = {
        key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR") if key in os.environ
    }
    completed = subprocess.run(
        ["make", "-n", "--no-print-directory", target, *make_arguments],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        _error("step.requirement_invalid", f"make cannot plan {target}")
    found = []
    for line in completed.stdout.splitlines():
        match = _STEP_LINE.search(line.strip())
        if match is not None:
            found.append((match.group(1), tuple(shlex.split(match.group(2)))))
    names = [name for name, _ in found]
    if not found or len(set(names)) != len(names):
        _error("step.requirement_invalid", f"{target} runs no unique steps")
    return tuple(found)


def reviewed_step_invocation(
    root, target: str, make_arguments: Sequence[str] = ("PYTHON=python",)
) -> tuple[str, tuple[str, ...]]:
    """The single ledger step and exact argv the Makefile runs for ``target``."""

    found = reviewed_step_invocations(root, target, make_arguments)
    if len(found) != 1:
        _error("step.requirement_invalid", f"{target} is not exactly one step")
    return found[0]


def reviewed_release_gates(root) -> tuple[str, ...]:
    """``RELEASE_GATES`` from the head's own Makefile."""

    from pathlib import Path

    for line in (Path(root) / "Makefile").read_text(encoding="utf-8").splitlines():
        if line.startswith("RELEASE_GATES :="):
            gates = tuple(line.split(":=", 1)[1].split())
            if gates:
                return gates
    _error("gate.requirement_invalid", "the Makefile names no release gates")
    return ()


def reviewed_gate_pins(root, suite: str, gates: Sequence[str]) -> dict[str, str]:
    """The pins the gate runner resolves for ``gates`` at the head checkout."""

    from pathlib import Path

    from literate_ai.test_checkpointing import _resolve_gate_pins

    resolved, _ = _resolve_gate_pins(Path(root), suite, gates)
    return {gate: pin.identity.uri for gate, pin in resolved.items()}


__all__ = [
    "LEDGER_SCHEMA",
    "POSIX_GATE_SUITE",
    "WINDOWS_GATE_SUITE",
    "WINDOWS_RELEASE_GATES",
    "WHEEL_SMOKE_TOOL",
    "reviewed_gate_pins",
    "reviewed_release_gates",
    "reviewed_step_invocation",
    "reviewed_step_invocations",
    "ReceiptEvidenceStepError",
    "command_step_result",
    "release_gate_result",
    "wheel_smoke_result",
]
