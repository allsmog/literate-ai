"""Source controls for the installed cache continuation and SSH harnesses."""

from __future__ import annotations

import ast
import hashlib
import json
import marshal
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import installed_cache_continuation_smoke as continuation
from scripts import installed_cache_ssh_materialization as ssh_harness
from scripts import wheel_smoke

ROOT = Path(__file__).resolve().parents[2]

# This test's own exact-byte oracle, independent of WORKER_COMPILE, the local
# continuation oracle and the fixture compiler. Marshal records whether the
# code's filename string is interned, so it never compiles inside the long-lived
# test process: once "main.py" is interned there (by Path("main.py") or
# sys.intern), one marker byte differs while the code object stays equal. It
# runs in a fresh isolated subject interpreter that interns nothing first.
INDEPENDENT_COMPILE = (
    "import py_compile,sys\n"
    "{prelude}"
    "py_compile.compile(sys.argv[1],cfile=sys.argv[2],dfile='main.py',doraise=True,"
    "invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)\n"
)
RETAINED_SOURCE = "print('retained')\n"


# Runs the harness's local oracle as the installed smoke does: in a fresh
# process whose first "main.py" string is the harness's own. In-process
# compilation there would write that dfile as interned and differ on 3.11; this
# test process's history must not decide that outcome.
LOCAL_ORACLE = (
    "import sys\n"
    "from pathlib import Path\n"
    "sys.path[:0] = sys.argv[1:3]\n"
    "from scripts.installed_cache_continuation_smoke import expected_bytecode\n"
    "sys.stdout.buffer.write(expected_bytecode(Path(sys.argv[3]), Path(sys.argv[4])))\n"
)


def local_oracle(source: Path, compiled: Path) -> bytes:
    return subprocess.run(
        (
            sys.executable,
            "-I",
            "-c",
            LOCAL_ORACLE,
            str(ROOT),
            str(ROOT / "src"),
            str(source),
            str(compiled),
        ),
        capture_output=True,
        timeout=120,
        check=True,
    ).stdout


def independent_bytecode(source: Path, compiled: Path, *, prelude="") -> bytes:
    subprocess.run(
        (
            sys.executable,
            "-I",
            "-c",
            INDEPENDENT_COMPILE.format(prelude=prelude),
            str(source),
            str(compiled),
        ),
        capture_output=True,
        timeout=60,
        check=True,
    )
    return compiled.read_bytes()


def code_equal_substitute(artifact: bytes) -> bytes:
    """Same header and equal code, re-marshalled in the older format 2."""

    substitute = artifact[:16] + marshal.dumps(marshal.loads(artifact[16:]), 2)
    if substitute == artifact:
        raise AssertionError("re-marshalling did not substitute different bytes")
    return substitute


def fixture_build(root: Path, output: str) -> bytes:
    """Run the retained fixture's own build step as its Makefile recipe does."""

    module = ast.parse(
        (ROOT / "tests/support/fixtures_retained_native.py").read_text(encoding="utf-8")
    )
    compiler = next(
        ast.literal_eval(value)
        for node in ast.walk(module)
        if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values, strict=True)
        if isinstance(key, ast.Constant) and key.value == "tools/compile.py"
    )
    (root / "tools").mkdir(exist_ok=True)
    (root / "tools/compile.py").write_bytes(compiler)
    subprocess.run(
        (sys.executable, "tools/compile.py", output),
        cwd=root,
        capture_output=True,
        timeout=60,
        check=True,
    )
    return (root / output).read_bytes()


class CacheContinuationGateTests(unittest.TestCase):
    def test_make_on_any_host_selects_the_installed_continuation(self):
        for found in ({"make"}, {"gmake"}):
            with self.subTest(found=found):
                self.assertIsNone(
                    wheel_smoke.cache_continuation_gap(
                        required=True,
                        which=lambda name, found=found: (
                            f"/bin/{name}" if name in found else None
                        ),
                    )
                )

    def test_missing_make_is_reported_or_refused_when_required(self):
        gap = wheel_smoke.cache_continuation_gap(required=False, which=lambda _: None)
        self.assertIsNotNone(gap)
        self.assertFalse(gap["qualified"])
        self.assertIn("GNU Make", gap["reason"])
        with self.assertRaisesRegex(RuntimeError, "GNU Make is unavailable"):
            wheel_smoke.cache_continuation_gap(required=True, which=lambda _: None)

    def test_windows_cells_require_make_and_the_continuation(self):
        workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        gates = workflow[
            workflow.index("# windows-gates") : workflow.index("# windows-tests")
        ]
        self.assertIn('Install-WhenMissing "make.exe" "make"', gates)
        self.assertIn('@{ Command = "make.exe"', gates)
        self.assertIn(
            "python scripts/wheel_smoke.py --require-cache-continuation", gates
        )
        gate = (ROOT / "scripts/windows_release_gate.py").read_text(encoding="utf-8")
        self.assertIn('"--require-cache-continuation"', gate)
        template = json.loads(
            (ROOT / "literate.worker-template.json").read_text(encoding="utf-8")
        )
        names = {
            item["name"] if isinstance(item, dict) else item
            for item in template["platforms"]["windows"]["commands"]
        }
        self.assertIn("make", names)

    def test_continuation_registers_every_target_and_component_scenario(self):
        source = (ROOT / "scripts/installed_cache_continuation_smoke.py").read_text(
            encoding="utf-8"
        )
        for name in (
            '"default": (scenario, False)',
            '"project-relative": (scenario, True)',
            '"multi-component-default": (multi_component_scenario, False)',
            '"multi-component-project-relative": (multi_component_scenario, True)',
        ):
            self.assertIn(name, source)

    def test_local_bytecode_oracle_matches_the_fixture_build(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "main.py").write_text(RETAINED_SOURCE, encoding="utf-8")
        built = fixture_build(root, "export/main.pyc")
        expected = local_oracle(root, root / "expected.pyc")
        self.assertEqual(expected, built)
        self.assertEqual((root / "expected.pyc").read_bytes(), built)
        continuation.require_exact_artifact(
            {"passed": True, "artifact": str(root / "export/main.pyc")}, expected
        )

    def test_local_bytecode_oracle_refuses_substituted_artifacts(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "main.py").write_text(RETAINED_SOURCE, encoding="utf-8")
        built = fixture_build(root, "export/main.pyc")
        expected = continuation.expected_bytecode(root, root / "expected.pyc")
        other = root / "other"
        other.mkdir()
        (other / "main.py").write_text(RETAINED_SOURCE + "# other\n", "utf-8")
        substitutes = {
            "other revision": continuation.expected_bytecode(other, root / "other.pyc"),
            "code-equal bytes": code_equal_substitute(built),
        }
        for label, substitute in substitutes.items():
            with (
                self.subTest(label),
                self.assertRaisesRegex(RuntimeError, "different bytes"),
            ):
                artifact = root / "substituted.pyc"
                artifact.write_bytes(substitute)
                continuation.require_exact_artifact(
                    {"passed": True, "artifact": str(artifact)}, expected
                )
        with self.assertRaisesRegex(RuntimeError, "different bytes"):
            continuation.require_exact_artifact(
                {"passed": False, "artifact": str(root / "export/main.pyc")},
                expected,
            )


class SshMaterializationOwnershipTests(unittest.TestCase):
    def test_owned_directory_is_one_prefixed_child_of_the_workspace(self):
        self.assertEqual(
            ssh_harness.remote_owned_path("~/literate-ai/", "litai-cache-ssh-abc"),
            "~/literate-ai/litai-cache-ssh-abc",
        )
        for name in ("other", "litai-cache-ssh-a/b", ".."):
            with (
                self.subTest(name=name),
                self.assertRaises(ssh_harness.OwnershipRefusal),
            ):
                ssh_harness.remote_owned_path("~/literate-ai", name)

    def test_glibc_worker_selects_an_exact_manylinux_closure(self):
        self.assertEqual(
            ssh_harness.wheelhouse_target(
                {
                    "version": "3.14",
                    "implementation": "cpython",
                    "platform": "linux-x86_64",
                    "machine": "x86_64",
                    "libc": ["glibc", "2.43"],
                }
            ),
            {
                "platform": "manylinux_2_43_x86_64",
                "python_version": "3.14",
                "implementation": "cp",
                "abi": "cp314",
            },
        )
        with self.assertRaisesRegex(RuntimeError, "glibc"):
            ssh_harness.wheelhouse_target(
                {
                    "version": "3.14",
                    "implementation": "cpython",
                    "platform": "linux-x86_64",
                    "machine": "x86_64",
                    "libc": ["", ""],
                }
            )


@unittest.skipUnless(
    os.name == "posix" and shutil.which("sh"), "ownership commands are POSIX shell"
)
class SshOwnershipCommandTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.workspace = self.root / "workspace"
        self.owned = self.workspace / "litai-cache-ssh-0123456789ab"

    def sh(self, command):
        return subprocess.run(
            ("sh", "-c", command), capture_output=True, text=True, check=False
        )

    def release(self, token, owned=None):
        return ssh_harness.release_command(
            str(owned or self.owned), token, python=sys.executable
        )

    def claim_with_foreign_sibling(self):
        self.workspace.mkdir()
        claimed = self.sh(
            ssh_harness.claim_command(str(self.workspace), str(self.owned), "token")
        )
        self.assertEqual(claimed.returncode, 0, claimed.stderr)
        (self.owned / "runtime/bin").mkdir(parents=True)
        (self.owned / "runtime/bin/litai").write_text("owned")
        (self.owned / "runtime/bin").chmod(0o500)
        foreign = self.workspace / "foreign"
        foreign.mkdir()
        (foreign / "preserve.txt").write_text("foreign bytes")
        return foreign

    def retained_marker_only(self, container):
        self.assertEqual(
            [item.name for item in container.iterdir()], [".litai-harness-owner"]
        )
        self.assertEqual((container / ".litai-harness-owner").read_text(), "token")

    def helper(self):
        namespace = {"__name__": "release_helper"}
        exec(ssh_harness.RELEASE_HELPER, namespace)
        return namespace

    def foreign_bytes(self):
        return sorted(
            str(path.relative_to(self.workspace))
            for path in self.workspace.rglob("preserve.txt")
            if path.read_text() == "foreign bytes"
        )

    def test_substitution_at_the_former_chmod_boundary_keeps_foreign_bytes(self):
        """Reviewer control: swap the owned path for a foreign tree at chmod."""

        foreign = self.claim_with_foreign_sibling()
        aside = self.workspace / "aside"
        shim = self.root / "shim"
        shim.mkdir()
        real = shutil.which("chmod")
        (shim / "chmod").write_text(
            "#!/bin/sh\n"
            f"mv -- {shlex.quote(str(self.owned))} {shlex.quote(str(aside))}\n"
            f"mv -- {shlex.quote(str(foreign))} {shlex.quote(str(self.owned))}\n"
            f'exec {shlex.quote(real)} "$@"\n'
        )
        (shim / "chmod").chmod(0o755)
        completed = subprocess.run(
            ("sh", "-c", self.release("token")),
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "PATH": f"{shim}{os.pathsep}{os.environ['PATH']}"},
        )
        self.assertTrue(self.foreign_bytes(), completed)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)["state"], "emptied-retained")
        self.retained_marker_only(self.owned)

    def test_substitution_after_the_held_open_refuses_and_reports_identity(self):
        foreign = self.claim_with_foreign_sibling()
        aside = self.workspace / "aside"
        original = self.owned.stat()
        helper = self.helper()

        def substitute():
            self.owned.rename(aside)
            foreign.rename(self.owned)

        with self.assertRaisesRegex(helper["Refused"], "substituted") as refused:
            helper["release"](
                str(self.workspace), self.owned.name, "token", after_open=substitute
            )
        # The replacement is never entered; the held original was emptied
        # through its descriptor, never by path, and is reported by identity.
        self.assertEqual(self.foreign_bytes(), [f"{self.owned.name}/preserve.txt"])
        self.retained_marker_only(aside)
        report = refused.exception.report
        self.assertEqual(report["state"], "refused-substituted")
        self.assertEqual(
            (report["device"], report["inode"]), (original.st_dev, original.st_ino)
        )
        replacement = self.owned.stat()
        self.assertEqual(
            report["observed_identity"], [replacement.st_dev, replacement.st_ino]
        )

    def test_closing_identity_check_refuses_an_empty_replacement(self):
        """Reviewer control: swap an empty replacement in after emptying."""

        self.claim_with_foreign_sibling()
        aside = self.workspace / "aside"
        original = self.owned.stat()
        helper = self.helper()

        def substitute():
            self.owned.rename(aside)
            self.owned.mkdir()

        with self.assertRaisesRegex(helper["Refused"], "substituted") as refused:
            helper["release"](
                str(self.workspace), self.owned.name, "token", after_empty=substitute
            )
        # Nothing is removed: the replacement and the emptied original remain.
        self.assertTrue(self.owned.is_dir())
        self.assertEqual(list(self.owned.iterdir()), [])
        self.retained_marker_only(aside)
        report = refused.exception.report
        self.assertEqual(report["state"], "refused-substituted")
        self.assertEqual(
            (report["device"], report["inode"]), (original.st_dev, original.st_ino)
        )

    def test_closing_refusal_exits_nonzero_with_its_report(self):
        self.claim_with_foreign_sibling()
        script = self.root / "swap_after_empty.py"
        aside = self.workspace / "aside"
        # Drive the actual command-line helper with a swap after emptying.
        script.write_text(
            ssh_harness.RELEASE_HELPER.replace(
                "print(json.dumps(release(*sys.argv[1:4]), sort_keys=True))",
                "print(json.dumps(release(*sys.argv[1:4], after_empty=lambda: ("
                f"os.rename({str(self.owned)!r}, {str(aside)!r}), "
                f"os.mkdir({str(self.owned)!r}))), sort_keys=True))",
            )
        )
        completed = subprocess.run(
            (
                sys.executable,
                "-I",
                str(script),
                str(self.workspace),
                self.owned.name,
                "token",
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 5, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)["state"], "refused-substituted")
        self.assertTrue(self.owned.is_dir())
        self.retained_marker_only(aside)

    def test_swap_after_the_closing_check_survives_and_fails_residue_identity(self):
        """Former rmdir boundary: nothing is removed; verification catches it."""

        self.claim_with_foreign_sibling()
        aside = self.workspace / "aside"

        def substitute():
            self.owned.rename(aside)
            self.owned.mkdir()

        residue = self.helper()["release"](
            str(self.workspace), self.owned.name, "token", after_check=substitute
        )
        self.assertEqual(residue["state"], "emptied-retained")
        self.assertEqual(residue["remaining"], [".litai-harness-owner"])
        self.assertTrue(self.owned.is_dir())
        self.retained_marker_only(aside)
        verified = self.sh(
            ssh_harness.residue_identity_command(residue, python=sys.executable)
        )
        self.assertEqual(verified.returncode, 6, verified.stderr)

    def test_residue_identity_verifies_the_retained_container(self):
        self.claim_with_foreign_sibling()
        completed = self.sh(self.release("token"))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        residue = json.loads(completed.stdout)
        verified = self.sh(
            ssh_harness.residue_identity_command(residue, python=sys.executable)
        )
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(
            self.sh(
                ssh_harness.residue_identity_command(
                    {**residue, "inode": residue["inode"] + 1}, python=sys.executable
                )
            ).returncode,
            6,
        )

    def test_foreign_tree_at_the_owned_path_refuses_and_survives(self):
        foreign = self.claim_with_foreign_sibling()
        aside = self.workspace / "aside"
        self.owned.rename(aside)
        foreign.rename(self.owned)
        completed = self.sh(self.release("token"))
        self.assertEqual(completed.returncode, 5, completed.stderr)
        self.assertEqual(self.foreign_bytes(), [f"{self.owned.name}/preserve.txt"])
        self.assertTrue((aside / "runtime/bin/litai").is_file())

    def test_link_at_the_owned_path_refuses_without_following(self):
        foreign = self.claim_with_foreign_sibling()
        (foreign / ".litai-harness-owner").write_text("token")
        aside = self.workspace / "aside"
        self.owned.rename(aside)
        self.owned.symlink_to(foreign, target_is_directory=True)
        completed = self.sh(self.release("token"))
        self.assertEqual(completed.returncode, 5, completed.stderr)
        self.assertTrue((foreign / "preserve.txt").is_file())
        self.assertTrue(self.owned.is_symlink())

    def test_release_of_an_absent_owned_directory_is_a_no_op(self):
        self.workspace.mkdir()
        completed = self.sh(self.release("token"))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)["state"], "absent")
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_release_empties_a_read_only_owned_tree_and_retains_its_marker(self):
        foreign = self.claim_with_foreign_sibling()
        completed = self.sh(self.release("token"))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        residue = json.loads(completed.stdout)
        self.assertEqual(residue["remaining"], [".litai-harness-owner"])
        self.assertEqual(residue["owned_path"], str(self.owned))
        self.retained_marker_only(self.owned)
        self.assertTrue((foreign / "preserve.txt").is_file())

    def test_claim_refuses_a_missing_workspace_without_creating_it(self):
        completed = self.sh(
            ssh_harness.claim_command(str(self.workspace), str(self.owned), "t")
        )
        self.assertEqual(completed.returncode, 3, completed.stderr)
        self.assertFalse(self.workspace.exists())

    def test_claim_refuses_existing_content_and_leaves_it_unchanged(self):
        self.owned.mkdir(parents=True)
        (self.owned / "foreign.txt").write_text("foreign")
        completed = self.sh(
            ssh_harness.claim_command(str(self.workspace), str(self.owned), "t")
        )
        self.assertEqual(completed.returncode, 4, completed.stderr)
        self.assertEqual((self.owned / "foreign.txt").read_text(), "foreign")
        self.assertFalse((self.owned / ".litai-harness-owner").exists())

    def test_release_empties_only_the_directory_carrying_this_token(self):
        self.workspace.mkdir()
        sibling = self.workspace / "foreign"
        sibling.mkdir()
        claimed = self.sh(
            ssh_harness.claim_command(str(self.workspace), str(self.owned), "token")
        )
        self.assertEqual(claimed.returncode, 0, claimed.stderr)
        self.assertEqual(Path(claimed.stdout.strip()), self.owned.resolve())
        (self.owned / "runtime").mkdir()
        refused = self.sh(self.release("other"))
        self.assertEqual(refused.returncode, 5)
        self.assertTrue(self.owned.is_dir())
        released = self.sh(self.release("token"))
        self.assertEqual(released.returncode, 0, released.stderr)
        self.retained_marker_only(self.owned)
        self.assertTrue(sibling.is_dir())


def _identity(value: str) -> dict:
    return {
        "algorithm": "sha256",
        "digest": value * 64,
        "schema": "urn:literate-ai:schema:v1:content-identity",
    }


class RemoteDispatchOracleTests(unittest.TestCase):
    """Simulated worker results; no worker is contacted."""

    def result(self, *, action="build"):
        manifest = {
            "action": action,
            "outcome": "passed",
            "worker_identity": _identity("a"),
            "request_identity": _identity("b"),
            "source_identity": _identity("c"),
            "artifact_identity": _identity("d"),
        }
        return {
            "execution_worker": {
                "worker_id": "linux-worker",
                "worker_identity": "sha256:" + "a" * 64,
            },
            "artifact_identity": "sha256:" + "d" * 64,
            "dispatch": {
                "status": "passed",
                "exit_status": 0,
                "worker_identity": _identity("a"),
                "request_identity": _identity("b"),
                "artifact_reference": {"identity": _identity("d")},
                "evidence_manifest": manifest,
            },
        }

    def require(self, result, action="build", *, source="c", artifact="d"):
        return ssh_harness.require_remote_dispatch(
            result,
            action=action,
            worker_id="linux-worker",
            worker_identity="sha256:" + "a" * 64,
            expected_source="sha256:" + source * 64,
            expected_artifact="sha256:" + artifact * 64,
        )

    def test_consistently_wrong_source_fails_every_build(self):
        # Both exact builds agree with each other, but not with the
        # independently planned input closure: each one must refuse.
        for _revision in range(2):
            with self.assertRaisesRegex(RuntimeError, "different source"):
                self.require(self.result(), source="f")

    def test_run_of_a_different_build_refuses(self):
        run = self.result(action="run")
        with self.assertRaisesRegex(RuntimeError, "different artifact"):
            self.require(run, "run", artifact="e")
        for mutate in (
            lambda r: r.update(artifact_identity="sha256:" + "e" * 64),
            lambda r: r["dispatch"].update(
                artifact_reference={"identity": _identity("e")}
            ),
            lambda r: r["dispatch"]["evidence_manifest"].update(
                artifact_identity=_identity("e")
            ),
            lambda r: r["dispatch"].pop("artifact_reference"),
        ):
            run = self.result(action="run")
            mutate(run)
            with self.assertRaisesRegex(RuntimeError, "different artifact"):
                self.require(run, "run")

    def test_exact_passed_dispatch_returns_its_manifest(self):
        self.assertEqual(self.require(self.result())["outcome"], "passed")
        self.assertEqual(
            self.require(self.result(action="run"), "run")["action"], "run"
        )

    def test_every_missing_or_different_binding_refuses(self):
        mutations = {
            "missing worker id": lambda r: r["execution_worker"].pop("worker_id"),
            "other worker id": lambda r: r["execution_worker"].update(
                worker_id="other"
            ),
            "missing selection": lambda r: r.pop("execution_worker"),
            "dispatch worker": lambda r: r["dispatch"].update(
                worker_identity=_identity("e")
            ),
            "failed status": lambda r: r["dispatch"].update(status="failed"),
            "exit status": lambda r: r["dispatch"].update(exit_status=1),
            "missing manifest": lambda r: r["dispatch"].pop("evidence_manifest"),
            "manifest worker": lambda r: r["dispatch"]["evidence_manifest"].update(
                worker_identity=_identity("e")
            ),
            "manifest request": lambda r: r["dispatch"]["evidence_manifest"].update(
                request_identity=_identity("e")
            ),
            "manifest outcome": lambda r: r["dispatch"]["evidence_manifest"].update(
                outcome="failed"
            ),
            "manifest action": lambda r: r["dispatch"]["evidence_manifest"].update(
                action="run"
            ),
            "missing source": lambda r: r["dispatch"]["evidence_manifest"].pop(
                "source_identity"
            ),
            "artifact": lambda r: r["dispatch"]["evidence_manifest"].update(
                artifact_identity=_identity("e")
            ),
        }
        for label, mutate in mutations.items():
            with self.subTest(label), self.assertRaises(RuntimeError):
                result = self.result()
                mutate(result)
                self.require(result)

    def test_imported_artifact_bytes_are_hashed_not_trusted(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        content = b"artifact bytes"
        digest = hashlib.sha256(content).hexdigest()
        blob = root / "remote-evidence-cas/blobs/sha256" / digest[:2] / digest
        blob.parent.mkdir(parents=True)
        blob.write_bytes(content)
        self.assertEqual(ssh_harness.evidence_blob(root, "sha256:" + digest), content)
        blob.write_bytes(b"substituted")
        with self.assertRaisesRegex(RuntimeError, "differ"):
            ssh_harness.evidence_blob(root, "sha256:" + digest)

    def worker_compile(self, root: Path, output="oracle.pyc") -> str:
        return subprocess.run(
            (
                sys.executable,
                "-I",
                "-c",
                ssh_harness.WORKER_COMPILE,
                "main.py",
                output,
            ),
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def test_worker_compile_oracle_matches_an_independent_checked_hash(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "main.py").write_text(RETAINED_SOURCE, encoding="utf-8")
        reported = self.worker_compile(root)
        independent = independent_bytecode(root / "main.py", root / "independent.pyc")
        self.assertEqual((root / "oracle.pyc").read_bytes(), independent)
        self.assertEqual(reported, hashlib.sha256(independent).hexdigest())

    def test_worker_compile_oracle_refuses_substituted_artifacts(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "main.py").write_text(RETAINED_SOURCE, encoding="utf-8")
        reported = self.worker_compile(root)
        artifact = (root / "oracle.pyc").read_bytes()
        (root / "other.py").write_text(RETAINED_SOURCE + "# other\n", "utf-8")
        substitutes = {
            "other revision": independent_bytecode(
                root / "other.py", root / "other.pyc"
            ),
            "code-equal bytes": code_equal_substitute(artifact),
        }
        self.assertEqual(
            marshal.loads(substitutes["code-equal bytes"][16:]),
            marshal.loads(artifact[16:]),
        )
        for label, substitute in substitutes.items():
            with self.subTest(label):
                self.assertNotEqual(hashlib.sha256(substitute).hexdigest(), reported)

    def test_interned_dfile_in_the_oracle_process_changes_exact_bytes(self):
        # Negative control for parent-process pollution: the same compile in a
        # process that first interned the very "main.py" object it passes as
        # dfile (sys.intern, or pathlib parsing it) is code-equal but, on the
        # 3.11 CI cell, not byte-equal: marshal then writes an interned string.
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "main.py").write_text(RETAINED_SOURCE, encoding="utf-8")
        reported = self.worker_compile(root)
        artifact = (root / "oracle.pyc").read_bytes()
        for label, prelude in (
            ("sys.intern", "sys.intern('main.py')\n"),
            ("Path", "import pathlib\npathlib.Path('main.py')\n"),
        ):
            with self.subTest(label):
                polluted = independent_bytecode(
                    root / "main.py", root / "polluted.pyc", prelude=prelude
                )
                self.assertEqual(
                    marshal.loads(polluted[16:]), marshal.loads(artifact[16:])
                )
                if sys.version_info[:2] != (3, 11):
                    continue
                self.assertNotEqual(polluted, artifact)
                self.assertNotEqual(hashlib.sha256(polluted).hexdigest(), reported)

    def test_worker_materialization_probe_lists_the_authenticated_tree(self):
        from literate_ai.adapters.source_materialization import _archive_bytes
        from literate_ai.remote_source_guard import source_paths_identity

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        project = root / "project"
        (project / "cache").mkdir(parents=True)
        (project / "private-ignored").mkdir()
        (project / "cache/member.json").write_text("{}", encoding="utf-8")
        (project / "component.md").write_text("intent", encoding="utf-8")
        (project / "private-ignored/operator.txt").write_text("x", encoding="utf-8")
        paths = ("cache/member.json", "component.md")
        (root / "source.tar.gz").write_bytes(_archive_bytes(project, paths))
        expected = source_paths_identity(project, paths)
        observed = json.loads(
            subprocess.run(
                (
                    sys.executable,
                    "-c",
                    ssh_harness.WORKER_MATERIALIZE,
                    str(root / "source.tar.gz"),
                    str(root / "materialized"),
                    expected,
                ),
                capture_output=True,
                text=True,
                check=True,
                env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            ).stdout
        )
        self.assertEqual(observed["identity"], expected)
        self.assertEqual(
            observed["paths"],
            ["literate-ai/cache/member.json", "literate-ai/component.md"],
        )

    def test_independent_run_oracle_executes_the_retained_program(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "main.py").write_text(
            "import json,sys\nprint(json.dumps(json.loads(sys.argv[1])[0]))\n",
            encoding="utf-8",
        )
        self.assertEqual(
            ssh_harness.expected_run_output(root, json.dumps([{"name": "Ada"}])),
            {"name": "Ada"},
        )


if __name__ == "__main__":
    unittest.main()
