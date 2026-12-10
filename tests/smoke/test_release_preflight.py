"""Exercise the real Make entry point with inert gate bodies."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which("make"), "requires the native Make entry point")
class ReleasePreflightTests(unittest.TestCase):
    def _validate(self, *, failing: str | None, jobs: int, managed: bool = False):
        root = Path(__file__).resolve().parents[2]
        gates = (
            "repository-layout-check",
            "python-check",
            "lint",
            "openspec-check",
            "documentation-check",
            "driver-review",
            "runner-review",
            "installed-e2e",
        )
        reviews = ("driver-review", "runner-review")
        retired = ("documentation-review", "format-check", "skills-check")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            override = directory / "gates.mk"
            trace = directory / "trace"
            bodies = []
            for gate in dict.fromkeys((*reviews, *gates, *retired)):
                exit_code = 7 if (gate == failing or gate in retired) else 0
                code = (
                    "import pathlib,sys;"
                    f"p=pathlib.Path(bytes.fromhex('{str(trace).encode().hex()}').decode());"
                    f"p.open('a').write('{gate}|$(LITAI_SESSION_KEY)\\n');"
                    f"sys.exit({exit_code})"
                )
                bodies.append(f'{gate}:\n\t$(PYTHON_COMMAND) -c "{code}"\n')
            override.write_text("\n".join(bodies), encoding="utf-8")
            make = shutil.which("make")
            environment = os.environ.copy()
            for name in (
                "MAKEFLAGS",
                "MFLAGS",
                "MAKEOVERRIDES",
                "LITAI_SESSION_ID",
                "PYTHON",
            ):
                environment.pop(name, None)
            result = subprocess.run(
                [
                    make,
                    "-j",
                    str(jobs),
                    "-f",
                    str(root / "Makefile"),
                    "-f",
                    str(override),
                    "validate",
                    *([] if managed else [f'PYTHON="{sys.executable}"']),
                    f"OBJ_DIR={directory}",
                    "RUNTIME_PREREQUISITE=",
                    "DEV_PREREQUISITE=",
                    "OPENSPEC_TOOL_STAMP=",
                    "DOCUMENTATION_TOOL_STAMP=",
                    f'MAKE="{make}" -f "{root / "Makefile"}" -f "{override}"',
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                text=True,
                timeout=20,
            )
            rows = trace.read_text().splitlines() if trace.exists() else []
            observed = [row.split("|", 1)[0] for row in rows]
            keys = {row.split("|", 1)[1] for row in rows}
            return result, observed, gates, reviews, retired, keys

    def test_stale_authority_refuses_before_validate_expensive_gates(self):
        for jobs in (1, 4):
            for failing in ("driver-review", "runner-review"):
                with self.subTest(jobs=jobs, failing=failing):
                    result, observed, gates, reviews, _, _ = self._validate(
                        failing=failing, jobs=jobs
                    )
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn(failing, observed, result.stderr)
                    self.assertFalse(
                        set(observed) & (set(gates) - set(reviews)), observed
                    )

    def test_validate_after_preflight_retains_every_original_gate(self):
        for jobs in (1, 4):
            with self.subTest(jobs=jobs):
                result, observed, gates, reviews, retired, _ = self._validate(
                    failing=None, jobs=jobs
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(set(observed), set(gates) | set(reviews))
                self.assertFalse(set(observed) & set(retired), observed)
                expensive_start = next(
                    i for i, gate in enumerate(observed) if gate not in reviews
                )
                self.assertEqual(set(observed[:expensive_start]), set(reviews))
                self.assertEqual(observed.count("driver-review"), 2)
                self.assertEqual(observed.count("runner-review"), 2)

    def test_validate_reuses_managed_environment_identity(self):
        result, _, _, _, _, keys = self._validate(failing=None, jobs=4, managed=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(keys), 1, keys)
        self.assertNotIn("", keys)

    def test_stale_authority_refuses_before_release_gate_runner(self):
        root = Path(__file__).resolve().parents[2]
        for failing in ("driver-review", "runner-review"):
            with (
                self.subTest(failing=failing),
                tempfile.TemporaryDirectory() as temporary,
            ):
                directory = Path(temporary)
                override = directory / "gates.mk"
                bodies = []
                for gate in ("driver-review", "runner-review", "documentation-review"):
                    marker = str(directory / gate).encode("utf-8").hex()
                    code = (
                        "import pathlib,sys;"
                        f"pathlib.Path(bytes.fromhex('{marker}').decode()).write_text('ran');"
                        f"sys.exit({7 if gate == failing else 0})"
                    )
                    bodies.append(f'{gate}:\n\t$(PYTHON) -c "{code}"\n')
                override.write_text("\n".join(bodies), encoding="utf-8")
                checkpoint = directory / "release-checkpoint.json"
                result = subprocess.run(
                    [
                        shutil.which("make"),
                        "-f",
                        str(root / "Makefile"),
                        "-f",
                        str(override),
                        "release-check",
                        f'PYTHON="{sys.executable}"',
                        f"OBJ_DIR={directory}",
                        f"RELEASE_CHECKPOINT={checkpoint}",
                        "RUNTIME_PREREQUISITE=",
                        "RELEASE_GATES=must-not-run",
                    ],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertTrue((directory / failing).is_file(), result.stderr)
                self.assertFalse(checkpoint.exists())
                self.assertNotIn("run_checkpointed_gates.py", result.stdout)
                if failing == "driver-review":
                    self.assertFalse((directory / "runner-review").exists())

    def test_release_omits_retired_gates_but_keeps_execution_and_identity_gates(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            observer = directory / "observe.py"
            observer.write_text(
                "import json,pathlib,sys\n"
                f"pathlib.Path({str(directory / 'arguments.json')!r}).write_text("
                "json.dumps(sys.argv[1:]))\n"
            )
            override = directory / "gates.mk"
            override.write_text(
                "python-version driver-review runner-review:\n\t@true\n"
                "documentation-review format-check skills-check:\n\t@exit 7\n"
            )
            result = subprocess.run(
                [
                    shutil.which("make"),
                    "-f",
                    str(root / "Makefile"),
                    "-f",
                    str(override),
                    "release-check",
                    f'PYTHON="{sys.executable}"',
                    f'RUN_PYTHON_COMMAND="{sys.executable}" "{observer}"',
                    "RUNTIME_PREREQUISITE=",
                    f"OBJ_DIR={directory}",
                ],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            arguments = json.loads((directory / "arguments.json").read_text())
            self.assertEqual(arguments[0], "scripts/run_checkpointed_gates.py")
            for gate in (
                "documentation-review",
                "format-check",
                "skills-check",
                "driver-review",
            ):
                self.assertNotIn(gate, arguments)
            for gate in (
                "python-check",
                "lint",
                "installed-e2e",
                "wheel-check",
                "install-check",
                "installed-project-e2e",
                "samples",
                "test-receipt-current",
            ):
                self.assertIn(gate, arguments)
