"""E3/E4/E5 over evidence-ledger runs written by the real step and gate owners."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from literate_ai.application.receipt_evidence_steps import (
    ReceiptEvidenceStepError,
    command_step_result,
    release_gate_result,
    reviewed_gate_pins,
    reviewed_release_gates,
    reviewed_step_invocation,
    wheel_smoke_result,
)
from literate_ai.evidence_ledger import open_run
from literate_ai.step_harness import run_step
from literate_ai.test_checkpointing import run_gates

WHEEL = "sha256:" + "7" * 64
ROOT = Path(__file__).resolve().parents[2]


def _collect(run_root: Path) -> tuple[bytes, dict[str, bytes]]:
    index = (run_root / "index.json").read_bytes()
    files = {
        path.relative_to(run_root).as_posix(): path.read_bytes()
        for path in run_root.rglob("*")
        if path.is_file()
    }
    return index, files


def _step(argv, name, files=None):
    """Run ``argv`` through the real step harness in a scratch project."""

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        for relative, text in (files or {}).items():
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            (root / relative).write_text(text, encoding="utf-8")
        with mock.patch.dict(os.environ, {"OBJ_DIR": str(root / "obj")}):
            previous = Path.cwd()
            os.chdir(root)
            try:
                status = run_step(argv, name=name)
            finally:
                os.chdir(previous)
        runs = sorted(
            path
            for path in (root / "obj" / "evidence").glob("*/index.json")
            if not path.parent.is_symlink()
        )
        if len(runs) != 1:
            raise AssertionError("one evidence run expected")
        return status, *_collect(runs[0].parent)


LAYOUT = [sys.executable, "-c", "print('layout clean')"]


class CommandResultTests(unittest.TestCase):
    def test_real_passed_step_is_admitted_with_verified_outputs(self):
        status, index, files = _step(LAYOUT, "repository-layout-check")
        self.assertEqual(status, 0)
        outputs = command_step_result(
            index, files, step="repository-layout-check", argv=LAYOUT
        )
        self.assertIn(b"layout clean", outputs["stdout"])

    def test_foreign_executable_with_the_same_tail_refuses(self):
        # Codex counterexample 2: argv[0] replaced, argv tail unchanged.
        _, index, files = _step(LAYOUT, "repository-layout-check")
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            command_step_result(
                index,
                files,
                step="repository-layout-check",
                argv=["/foreign/executable", *LAYOUT[1:]],
            )
        self.assertEqual(caught.exception.code, "step.invocation_mismatch")

    def test_failed_foreign_or_altered_steps_refuse(self):
        failing = [sys.executable, "-c", "raise SystemExit(3)"]
        status, index, files = _step(failing, "repository-layout-check")
        self.assertEqual(status, 3)
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            command_step_result(
                index, files, step="repository-layout-check", argv=failing
            )
        self.assertEqual(caught.exception.code, "step.not_passed")
        lint = [sys.executable, "-c", "print(1)"]
        _, index, files = _step(lint, "lint")
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            command_step_result(index, files, step="repository-layout-check", argv=lint)
        self.assertEqual(caught.exception.code, "step.node_mismatch")
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            command_step_result(
                index, files, step="lint", argv=[sys.executable, "-c", "print(2)"]
            )
        self.assertEqual(caught.exception.code, "step.invocation_mismatch")
        stdout = next(path for path in files if path.endswith("stdout.log"))
        altered = {**files, stdout: files[stdout] + b"x"}
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            command_step_result(index, altered, step="lint", argv=lint)
        self.assertEqual(caught.exception.code, "step.output_mismatch")
        missing = {k: v for k, v in files.items() if k != stdout}
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            command_step_result(index, missing, step="lint", argv=lint)
        self.assertEqual(caught.exception.code, "step.output_missing")
        # A bare success claim is not a ledger.
        with self.assertRaises(ReceiptEvidenceStepError):
            command_step_result(b'{"ok": true}', {}, step="lint", argv=lint)

    def test_reviewed_invocations_come_from_the_heads_makefile(self):
        self.assertEqual(
            reviewed_step_invocation(ROOT, "wheel-check"),
            ("wheel-check", ("python", "scripts/wheel_smoke.py")),
        )
        self.assertEqual(
            reviewed_step_invocation(ROOT, "repository-layout-check"),
            (
                "repository-layout-check",
                ("python", "scripts/check_repository_layout.py"),
            ),
        )
        with self.assertRaises(ReceiptEvidenceStepError):
            reviewed_step_invocation(ROOT, "no-such-target")


# The smoke script's final stdout line, in the shape scripts/wheel_smoke.py prints;
# a real wheel smoke run belongs to the hosted cells.
_SMOKE = (
    "import json; print('progress'); print(json.dumps({'ok': %s, 'version': "
    "'1.4.0', 'wheel': 'literate_ai-1.4.0-py3-none-any.whl', "
    "'wheel_identity': %r, 'retained_manifest': '_build/q/manifest.json'}))"
)
SMOKE_ARGV = [sys.executable, "scripts/wheel_smoke.py"]


def _smoke(program):
    """The reviewed tool path running ``program`` in a scratch checkout."""

    return _step(SMOKE_ARGV, "wheel-check", {"scripts/wheel_smoke.py": program})


class WheelSmokeTests(unittest.TestCase):
    def test_wheel_result_is_the_exact_wheel_and_ok(self):
        _, index, files = _smoke(_SMOKE % ("True", WHEEL))
        self.assertTrue(
            wheel_smoke_result(index, files, argv=SMOKE_ARGV, wheel_identity=WHEEL)[
                "ok"
            ]
        )
        cases = {
            "wheel.identity_mismatch": (_SMOKE % ("True", WHEEL), "sha256:" + "8" * 64),
            "wheel.not_passing": (_SMOKE % ("False", WHEEL), WHEEL),
            "wheel.result_missing": ("print('no json')", WHEEL),
        }
        for code, (program, identity) in cases.items():
            with self.subTest(code=code):
                _, index, files = _smoke(program)
                with self.assertRaises(ReceiptEvidenceStepError) as caught:
                    wheel_smoke_result(
                        index, files, argv=SMOKE_ARGV, wheel_identity=identity
                    )
                self.assertEqual(caught.exception.code, code)

    def test_an_arbitrary_command_printing_smoke_json_refuses(self):
        # Codex counterexample 1: ``python -c`` printing synthetic smoke JSON.
        synthetic = [sys.executable, "-c", _SMOKE % ("True", WHEEL)]
        _, index, files = _step(synthetic, "wheel-check")
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            wheel_smoke_result(index, files, argv=SMOKE_ARGV, wheel_identity=WHEEL)
        self.assertEqual(caught.exception.code, "step.invocation_mismatch")
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            wheel_smoke_result(index, files, argv=synthetic, wheel_identity=WHEEL)
        self.assertEqual(caught.exception.code, "wheel.tool_mismatch")


GATES = ("repository-layout-check", "lint", "python-check")


class ReleaseGateTests(unittest.TestCase):
    def gate_run(self, gates, failing=()):
        """The real gate runner writing a real evidence run, and the head's pins."""

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            with mock.patch.dict(os.environ, {"OBJ_DIR": str(root / "obj")}):
                run = open_run(root, operation="release-check")
                status = run_gates(
                    suite="release-check",
                    gates=gates,
                    state_path=root / "obj" / "state.json",
                    runner=lambda gate: 1 if gate in failing else 0,
                    evidence_run=run,
                    project_root=root,
                )
                run.close("passed" if status == 0 else "failed")
            pins = reviewed_gate_pins(root, "release-check", gates)
            return status, (run.root / "index.json").read_bytes(), pins

    def test_every_reviewed_gate_in_order_at_its_pin_passes(self):
        status, index, pins = self.gate_run(GATES)
        self.assertEqual(status, 0)
        self.assertEqual(
            release_gate_result(index, suite="release-check", gates=GATES, pins=pins),
            GATES,
        )

    def test_a_foreign_gate_pin_refuses(self):
        # Codex counterexample 3: the current pin replaced with another.
        _, index, pins = self.gate_run(GATES)
        foreign = {**pins, "lint": "sha256:" + "9" * 64}
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            release_gate_result(index, suite="release-check", gates=GATES, pins=foreign)
        self.assertEqual(caught.exception.code, "gate.pin_mismatch")
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            release_gate_result(
                index,
                suite="release-check",
                gates=GATES,
                pins={k: v for k, v in pins.items() if k != "lint"},
            )
        self.assertEqual(caught.exception.code, "gate.requirement_invalid")

    def test_missing_reordered_extra_or_failed_gates_refuse(self):
        _, index, pins = self.gate_run(GATES)
        for expected in (
            GATES[:2],
            (GATES[1], GATES[0], GATES[2]),
            (*GATES, "samples"),
        ):
            with self.subTest(expected=expected):
                with self.assertRaises(ReceiptEvidenceStepError) as caught:
                    release_gate_result(
                        index,
                        suite="release-check",
                        gates=expected,
                        pins={gate: pins.get(gate, "x") for gate in expected},
                    )
                self.assertEqual(caught.exception.code, "gate.set_mismatch")
        status, failed, pins = self.gate_run(GATES, failing=("lint",))
        self.assertNotEqual(status, 0)
        with self.assertRaises(ReceiptEvidenceStepError) as caught:
            release_gate_result(failed, suite="release-check", gates=GATES, pins=pins)
        self.assertEqual(caught.exception.code, "step.not_passed")

    def test_reviewed_gates_are_the_makefiles(self):
        gates = reviewed_release_gates(ROOT)
        self.assertEqual(gates[0], "repository-layout-check")
        self.assertIn("wheel-check", gates)


if __name__ == "__main__":
    unittest.main()
