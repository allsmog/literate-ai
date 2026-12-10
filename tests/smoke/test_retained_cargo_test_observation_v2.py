"""Native Cargo libtest ignored-case observation and v1 refusal tests (#224)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from literate_ai.adapters.builders import run_bounded_process
from literate_ai.adapters.retained_cargo_test_observation import (
    verify_libtest_observation,
)
from literate_ai.adapters.retained_cargo_test_observation_v2 import (
    verify_libtest_observation_v2,
)
from literate_ai.contracts.retained_cargo_test_protocol import (
    RetainedCargoIgnoredCase,
    RetainedCargoLibtestProtocol,
)


def _run(argv: list[str], *, cwd: Path, env: dict[str, str]):
    return run_bounded_process(
        tuple(argv),
        cwd=cwd,
        environment=env,
        timeout_seconds=60,
        stdout_limit_bytes=4 * 1024 * 1024,
        stderr_limit_bytes=4 * 1024 * 1024,
        error_prefix="retained.tests.obs",
    )


@unittest.skipUnless(shutil.which("cargo"), "requires native cargo toolchain")
class RetainedCargoTestObservationV2Tests(unittest.TestCase):
    def test_real_native_libtest_ignored_cases_should_panic_and_refusals(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            (root / "Cargo.toml").write_text(
                '[package]\nname = "obs_demo"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                "#[cfg(test)]\n"
                "mod tests {\n"
                "    #[test]\n"
                "    fn alpha_pass() { assert_eq!(2 + 2, 4); }\n"
                "    #[test]\n"
                "    #[should_panic]\n"
                '    fn beta_panic() { panic!("expected"); }\n'
                "    #[test]\n"
                "    #[ignore]\n"
                "    fn gamma_ignored_bare() {}\n"
                "    #[test]\n"
                '    #[ignore = "requires hardware"]\n'
                "    fn delta_ignored_reason() {}\n"
                "}\n",
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["CARGO_HOME"] = str(root / ".cargo-home")
            (root / ".cargo-home").mkdir()
            compiled = subprocess.run(
                [
                    "cargo",
                    "test",
                    "--offline",
                    "--no-run",
                    "--message-format=json",
                ],
                cwd=root,
                env=env,
                capture_output=True,
                check=False,
            )
            stderr_text = compiled.stderr.decode(errors="replace")
            self.assertEqual(
                compiled.returncode,
                0,
                f"cargo test --no-run failed: {stderr_text}",
            )
            executables = [
                json.loads(line)["executable"]
                for line in compiled.stdout.decode("utf-8").splitlines()
                if line.strip() and json.loads(line).get("executable")
            ]
            self.assertEqual(len(executables), 1)
            exe = executables[0]

            listed = _run([exe, "--list", "--format=terse"], cwd=root, env=env)
            executed = _run(
                [exe, "--format=pretty", "--color=never"], cwd=root, env=env
            )
            expected = RetainedCargoLibtestProtocol(
                must_run=("tests::alpha_pass", "tests::beta_panic"),
                ignored=(
                    RetainedCargoIgnoredCase(
                        "tests::delta_ignored_reason", "requires hardware"
                    ),
                    RetainedCargoIgnoredCase("tests::gamma_ignored_bare", None),
                ),
            )
            observed = verify_libtest_observation_v2(listed, executed, expected)
            self.assertEqual(observed.passed, expected.must_run)
            self.assertEqual(observed.ignored, expected.ignored)
            # Ignored cases never appear in passed outcomes.
            self.assertFalse(
                set(observed.passed) & {item.name for item in observed.ignored}
            )

            # Unchanged v1 observer must refuse any ignored test case.
            with self.assertRaises(ValueError):
                verify_libtest_observation(
                    listed,
                    executed,
                    (
                        "tests::alpha_pass",
                        "tests::beta_panic",
                        "tests::delta_ignored_reason",
                        "tests::gamma_ignored_bare",
                    ),
                )

            # Reason drift must be refused.
            drifted_reason = RetainedCargoLibtestProtocol(
                must_run=expected.must_run,
                ignored=(
                    RetainedCargoIgnoredCase(
                        "tests::delta_ignored_reason", "different reason"
                    ),
                    RetainedCargoIgnoredCase("tests::gamma_ignored_bare", None),
                ),
            )
            with self.assertRaises(ValueError):
                verify_libtest_observation_v2(listed, executed, drifted_reason)

            # Omitting a reason when libtest reports one must be refused.
            omitted_reason = RetainedCargoLibtestProtocol(
                must_run=expected.must_run,
                ignored=(
                    RetainedCargoIgnoredCase("tests::delta_ignored_reason", None),
                    RetainedCargoIgnoredCase("tests::gamma_ignored_bare", None),
                ),
            )
            with self.assertRaises(ValueError):
                verify_libtest_observation_v2(listed, executed, omitted_reason)

            # Declaring an ignored case as must_run must be refused.
            wrong_bucket = RetainedCargoLibtestProtocol(
                must_run=(
                    "tests::alpha_pass",
                    "tests::beta_panic",
                    "tests::gamma_ignored_bare",
                ),
                ignored=(
                    RetainedCargoIgnoredCase(
                        "tests::delta_ignored_reason", "requires hardware"
                    ),
                ),
            )
            with self.assertRaises(ValueError):
                verify_libtest_observation_v2(listed, executed, wrong_bucket)

            # Filtered-out output must be refused even with returncode == 0.
            filtered = _run(
                [exe, "alpha_pass", "--format=pretty", "--color=never"],
                cwd=root,
                env=env,
            )
            with self.assertRaises(ValueError):
                verify_libtest_observation_v2(listed, filtered, expected)


if __name__ == "__main__":
    unittest.main()
