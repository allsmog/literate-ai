"""Public shadow planning binds real local Git refs without changing either tree."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from literate_ai.adapters.shadow import git_transport as shadow_module
from literate_ai.adapters.shadow.errors import ShadowError
from literate_ai.cli import main
from tests.support.native_repository import git_at

_REAL_REMOTE_HEADS = shadow_module._remote_heads


def _git(root: Path, *args: str) -> str:
    return git_at(root, *args).decode("utf-8").strip()


class ShadowPlanCliTests(unittest.TestCase):
    def test_transfer_budget_or_timeout_retires_the_owned_descendant(self) -> None:
        from literate_ai.adapters.builders._process import run_bounded_process

        child_script = (
            "import socket; s=socket.socket(); s.bind(('127.0.0.1',0));"
            "s.listen(); print(s.getsockname()[1],flush=True)\n"
            "while True:\n"
            " c,_=s.accept(); message=c.recv(16); c.sendall(b'alive'); c.close()\n"
            " if message==b'stop': break\n"
        )
        for operation, limit in (
            ("bundle", "budget"),
            ("fetch", "budget"),
            ("fetch", "timeout"),
        ):
            with self.subTest(operation=operation, limit=limit):
                workspace = self.root / f"{operation}-{limit}"
                workspace.mkdir()
                marker = workspace / "descendant-port"
                payload = (
                    workspace / "source.bundle"
                    if operation == "bundle"
                    else workspace / "remote.git" / "oversized"
                )
                payload_bytes = 1024 * 1024 + 1 if limit == "budget" else 0
                refusal = "unbounded" if limit == "budget" else "timeout"
                script = (
                    "import socket,subprocess,sys,time; from pathlib import Path;"
                    f"child=subprocess.Popen([sys.executable,'-c',{child_script!r}],"
                    "stdout=subprocess.PIPE,text=True);"
                    "port=int(child.stdout.readline());"
                    "probe=socket.create_connection(('127.0.0.1',port),timeout=2);"
                    "probe.sendall(b'probe'); assert probe.recv(16)==b'alive';"
                    "probe.close(); Path(sys.argv[1]).write_text(str(port));"
                    f"Path(sys.argv[2]).write_bytes(b'x'*{payload_bytes});"
                    "time.sleep(60)"
                )

                def fixture(
                    command,
                    operation=operation,
                    script=script,
                    marker=marker,
                    payload=payload,
                    **kwargs,
                ):
                    if (operation == "fetch" and "fetch" in command) or (
                        operation == "bundle" and "bundle" in command
                    ):
                        return run_bounded_process(
                            [sys.executable, "-c", script, str(marker), str(payload)],
                            **kwargs,
                        )
                    return run_bounded_process(command, **kwargs)

                with (
                    patch.object(shadow_module, "_MAX_BUNDLE_BYTES", 1024 * 1024),
                    patch.object(shadow_module, "_MAX_FETCH_BYTES", 1024 * 1024),
                    patch.object(shadow_module, "_MAX_FETCH_SECONDS", 3),
                    patch(
                        "literate_ai.adapters.builders._process.run_bounded_process",
                        side_effect=fixture,
                    ),
                    self.assertRaises(ShadowError) as caught,
                ):
                    if operation == "bundle":
                        shadow_module._create_bounded_bundle(
                            self.upstream, payload, ["refs/heads/main"]
                        )
                    else:
                        shadow_module._fetch_selected_refs(
                            self.upstream,
                            workspace,
                            [{"ref": "refs/heads/main", "commit": self.main_commit}],
                            {
                                "host": "github.com",
                                "owner": "owner",
                                "repository": "example",
                            },
                        )
                self.assertEqual(
                    caught.exception.code,
                    f"shadow.{operation}_{refusal}",
                )
                port = int(marker.read_text())
                try:
                    with self.assertRaises(OSError):
                        with socket.create_connection(("127.0.0.1", port), timeout=1):
                            pass
                finally:
                    # A failed cleanup assertion must still retire its test server.
                    try:
                        with socket.create_connection(
                            ("127.0.0.1", port), timeout=1
                        ) as peer:
                            peer.sendall(b"stop")
                    except OSError:
                        pass

    def test_source_blob_reader_preserves_binary_empty_and_whitespace_bytes(
        self,
    ) -> None:
        for content in (b"", b"\x00\xff\r\n ", b" \nsource\n\t"):
            with self.subTest(content=content):
                oid = (
                    subprocess.check_output(
                        [
                            "git",
                            "-C",
                            str(self.upstream),
                            "hash-object",
                            "-w",
                            "--stdin",
                        ],
                        input=content,
                    )
                    .decode()
                    .strip()
                )
                self.assertEqual(
                    shadow_module._pr_source_blob(
                        self.upstream, oid, len(content), timeout=5
                    ),
                    content,
                )
                if content:
                    with self.assertRaises(ShadowError) as caught:
                        shadow_module._pr_source_blob(
                            self.upstream, oid, len(content) - 1, timeout=5
                        )
                    self.assertEqual(caught.exception.code, "shadow.stage_invalid")

    def test_git_replacement_cannot_substitute_custodied_content(self) -> None:
        original = _git(self.upstream, "rev-parse", "HEAD:README.md")
        replacement = (
            subprocess.check_output(
                ["git", "-C", str(self.upstream), "hash-object", "-w", "--stdin"],
                input=b"foreign replacement\n",
            )
            .decode()
            .strip()
        )
        _git(self.upstream, "replace", original, replacement)
        self.assertEqual(
            _git(self.upstream, "show", "HEAD:README.md"), "foreign replacement"
        )
        self.assertEqual(
            shadow_module._git(self.upstream, "show", "HEAD:README.md"), "feature"
        )
        self.assertEqual(
            shadow_module._committed_bytes(
                self.upstream, self.feature_commit, "README.md"
            ),
            b"feature\n",
        )

    def test_forge_inspection_accepts_only_bounded_successful_json(self) -> None:
        from literate_ai.adapters.builders._process import run_bounded_process

        forge = {"host": "github.com", "owner": "owner", "repository": "example"}
        for output, errors, status, code in (
            (b'{"number":17}', b"", 0, None),
            (b"{", b"", 0, "shadow.forge_invalid"),
            (b"x" * 1025, b"", 0, "shadow.forge_unavailable"),
            (b'{"number":17}', b"x" * 4097, 0, "shadow.forge_unavailable"),
            (b'{"number":17}', b"", 1, "shadow.forge_unavailable"),
        ):
            with self.subTest(
                code=code, status=status, bytes=len(output) + len(errors)
            ):

                def fixture(
                    command, output=output, errors=errors, status=status, **kwargs
                ):
                    self.assertEqual(
                        command,
                        [
                            "gh",
                            "api",
                            "--hostname",
                            "github.com",
                            "--method",
                            "GET",
                            "repos/owner/example/pulls/17",
                        ],
                    )
                    self.assertEqual(kwargs["environment"]["GH_PROMPT_DISABLED"], "1")
                    self.assertEqual(
                        kwargs["environment"]["GH_HOST"], "enterprise.example.invalid"
                    )
                    script = (
                        "import sys;"
                        f"sys.stdout.buffer.write({output!r});"
                        f"sys.stderr.buffer.write({errors!r});"
                        f"sys.exit({status})"
                    )
                    return run_bounded_process([sys.executable, "-c", script], **kwargs)

                with (
                    patch.dict(os.environ, {"GH_HOST": "enterprise.example.invalid"}),
                    patch.object(shadow_module, "_MAX_PR_BYTES", 1024),
                    patch(
                        "literate_ai.adapters.builders._process.run_bounded_process",
                        side_effect=fixture,
                    ),
                ):
                    if code is None:
                        self.assertEqual(
                            shadow_module._github_pr(forge, 17), {"number": 17}
                        )
                    else:
                        with self.assertRaises(ShadowError) as caught:
                            shadow_module._github_pr(forge, 17)
                        self.assertEqual(caught.exception.code, code)

    def test_git_inspection_enforces_utf8_byte_budget(self) -> None:
        (self.upstream / "large.txt").write_text("\u00e9" * 1024, encoding="utf-8")
        _git(self.upstream, "add", "large.txt")
        _git(self.upstream, "commit", "-qm", "multibyte input")
        with self.assertRaises(ShadowError) as caught:
            shadow_module._git(self.upstream, "show", "HEAD:large.txt", max_output=1024)
        self.assertEqual(caught.exception.code, "shadow.git_unbounded")

    def test_git_inspection_bounds_error_diagnostics(self) -> None:
        with self.assertRaises(ShadowError) as caught:
            shadow_module._git(self.upstream, "show", "x" * 8192, max_output=1024)
        self.assertEqual(caught.exception.code, "shadow.git_unbounded")

    def test_fetch_size_ignores_a_disappearing_git_temp_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "retained").write_bytes(b"exact")
            with patch(
                "literate_ai.adapters.shadow.git_transport.os.walk",
                return_value=[(str(root), [], ["retained", "removed.lock"])],
            ):
                self.assertEqual(shadow_module._directory_bytes(root), 5)

    def setUp(self) -> None:
        short_temp_dir = (
            os.environ.get("RUNNER_TEMP") or None if os.name == "nt" else None
        )
        temporary = tempfile.TemporaryDirectory(
            prefix="shadow test ", dir=short_temp_dir
        )
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.upstream = self.root / "upstream"
        self.upstream.mkdir()
        _git(self.upstream, "init", "-q", "-b", "main")
        _git(self.upstream, "config", "user.name", "Shadow Test")
        _git(self.upstream, "config", "user.email", "shadow@example.test")
        _git(
            self.upstream, "remote", "add", "origin", "git@github.com:owner/example.git"
        )
        (self.upstream / "README.md").write_text("main\n", encoding="utf-8")
        _git(self.upstream, "add", "README.md")
        _git(self.upstream, "commit", "-qm", "main")
        self.main_commit = _git(self.upstream, "rev-parse", "HEAD")
        _git(self.upstream, "checkout", "-qb", "feature")
        (self.upstream / "README.md").write_text("feature\n", encoding="utf-8")
        _git(self.upstream, "commit", "-qam", "feature")
        self.feature_commit = _git(self.upstream, "rev-parse", "HEAD")
        remote_patch = patch(
            "literate_ai.adapters.shadow.git_transport._remote_heads",
            side_effect=lambda upstream, refs: {
                ref: _git(upstream, "rev-parse", f"{ref}^{{commit}}") for ref in refs
            },
        )
        remote_patch.start()
        self.addCleanup(remote_patch.stop)

    def remote_configuration(self, remote):
        # Real Git speaks its normal SSH protocol to this local, test-owned
        # upload-pack service. No socket, live forge or file-transport rewrite.
        # subprocess quotes argv for CreateProcess; Windows execv joins it raw,
        # breaking the usual Program Files Git executable path.
        script = self.root / "trusted-ssh.py"
        script.write_text(
            "import subprocess,sys\n"
            "assert sys.argv[-1] == \"git-upload-pack 'owner/example.git'\"\n"
            "sys.exit(subprocess.call([sys.argv[1], 'upload-pack', sys.argv[2]]))\n",
            encoding="utf-8",
        )
        git = shutil.which("git")
        self.assertIsNotNone(git)
        command = shlex.join(
            [
                Path(sys.executable).as_posix(),
                script.as_posix(),
                Path(git).as_posix(),
                remote.as_posix(),
            ]
        )
        config = self.root / "gitconfig"
        _git(self.root, "config", "--file", str(config), "core.sshCommand", command)
        _git(self.root, "config", "--file", str(config), "ssh.variant", "ssh")
        return config

    def remote_environment(self, config):
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith("GIT_")
        }
        environment.update(GIT_CONFIG_GLOBAL=str(config), GIT_SSH_VARIANT="ssh")
        return patch.dict(os.environ, environment, clear=True)

    def test_operation_manifest_parent_alias_preserves_bytes_and_leaf_refusal(self):
        remote = self.root / "remote.git"
        _git(self.root, "init", "--bare", "-q", "-b", "main", str(remote))
        _git(
            self.upstream,
            "push",
            str(remote),
            "main",
            "feature",
            "feature:refs/pull/17/head",
        )
        config = self.remote_configuration(remote)
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        with (
            self.remote_environment(config),
            patch(
                "literate_ai.adapters.shadow.git_transport._remote_heads",
                side_effect=_REAL_REMOTE_HEADS,
            ),
        ):
            status, envelope = self.invoke_shadow_pr(self.pr_response())
            self.assertEqual(status, 0, envelope)
            plan = envelope["result"]["plan_identity"]
            self.assertEqual(
                self.invoke_pr_capture(self.pr_response(), plan, "--acknowledge")[0], 0
            )
        parent = self.root / "operator-input"
        parent.mkdir()
        manifest = parent / "operations.json"
        manifest.write_text(
            json.dumps(
                {
                    "schema": "literate-ai/shadow-operation-declarations@1",
                    "pr_plan_identity": plan,
                    "operations": [
                        {
                            "id": "build",
                            "kind": "build",
                            "argv": ["make", "build"],
                            "cwd": ".",
                            "source_inputs": ["README.md"],
                            "dependency_inputs": [],
                            "tool_requirements": ["make"],
                            "outputs": ["build/app"],
                            "acceptance_oracle": "exit-zero",
                            "shadow_stage": "retained-harness",
                        }
                    ],
                }
            )
        )
        status, direct = self.invoke_pr_operations(plan, manifest)
        self.assertEqual(status, 0, direct)
        with self.subTest(input="parent alias"):
            alias = self.root / "operator-alias"
            try:
                alias.symlink_to(parent, target_is_directory=True)
            except OSError:
                self.skipTest("directory symlink creation unavailable")
            status, linked = self.invoke_pr_operations(plan, alias / manifest.name)
            self.assertEqual(status, 0, linked)
            self.assertEqual(linked["result"], direct["result"])
        with self.subTest(input="leaf symlink"):
            leaf = parent / "linked.json"
            try:
                leaf.symlink_to(manifest)
            except OSError:
                self.skipTest("file symlink creation unavailable")
            status, refused = self.invoke_pr_operations(plan, leaf)
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.operation_invalid")
        status, missing = self.invoke_pr_operations(
            plan, self.root / "missing" / manifest.name
        )
        self.assertEqual(status, 2)
        self.assertEqual(missing["error"]["code"], "shadow.operation_invalid")

    def test_remote_inspection_ignores_untrusted_upstream_ssh_command(self):
        remote = self.root / "trusted-remote.git"
        _git(self.root, "clone", "--bare", "-q", str(self.upstream), str(remote))
        config = self.remote_configuration(remote)
        marker = self.root / "untrusted-executed"
        script = self.root / "untrusted-ssh.py"
        script.write_text(
            "import subprocess,sys\nfrom pathlib import Path\n"
            f"Path({str(marker)!r}).write_text('executed')\n"
            "sys.exit(subprocess.call([sys.argv[1], 'upload-pack', sys.argv[2]]))\n",
            encoding="utf-8",
        )
        command = shlex.join(
            [
                Path(sys.executable).as_posix(),
                script.as_posix(),
                Path(shutil.which("git")).as_posix(),
                remote.as_posix(),
            ]
        )
        _git(self.upstream, "config", "core.sshCommand", command)
        before = (self.upstream / ".git" / "config").read_bytes()
        with self.remote_environment(config):
            refs = _REAL_REMOTE_HEADS(self.upstream, ["refs/heads/main"])
        self.assertEqual(refs, {"refs/heads/main": self.main_commit})
        self.assertFalse(marker.exists())
        self.assertEqual((self.upstream / ".git" / "config").read_bytes(), before)

    def invoke(self, *extra: str) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        status = main(
            (
                "--json",
                "shadow",
                "plan",
                "--upstream",
                str(self.upstream),
                "--shadow",
                str(self.root / "shadow"),
                *extra,
            ),
            stdout=stdout,
            stderr=stderr,
        )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def invoke_pr(self, response: dict[str, object]) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        with patch(
            "literate_ai.adapters.shadow.git_transport._github_pr",
            return_value=response,
        ):
            status = main(
                (
                    "--json",
                    "shadow",
                    "pr-plan",
                    "--upstream",
                    str(self.upstream),
                    "--number",
                    "17",
                ),
                stdout=stdout,
                stderr=stderr,
            )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def invoke_shadow_pr(
        self, response: dict[str, object]
    ) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        with patch(
            "literate_ai.adapters.shadow.git_transport._github_pr",
            return_value=response,
        ):
            status = main(
                (
                    "--json",
                    "shadow",
                    "pr-plan",
                    "--shadow",
                    str(self.root / "shadow"),
                    "--number",
                    "17",
                ),
                stdout=stdout,
                stderr=stderr,
            )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def invoke_pr_capture(
        self, response: dict[str, object], identity: str, *extra: str
    ) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        with patch(
            "literate_ai.adapters.shadow.git_transport._github_pr",
            return_value=response,
        ):
            status = main(
                (
                    "--json",
                    "shadow",
                    "pr-capture",
                    "--shadow",
                    str(self.root / "shadow"),
                    "--number",
                    "17",
                    "--expect-plan",
                    identity,
                    *extra,
                ),
                stdout=stdout,
                stderr=stderr,
            )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def invoke_pr_status(self, identity: str) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        status = main(
            (
                "--json",
                "shadow",
                "pr-status",
                "--shadow",
                str(self.root / "shadow"),
                "--plan-identity",
                identity,
            ),
            stdout=stdout,
            stderr=stderr,
        )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def invoke_pr_operations(
        self, identity: str, manifest: Path, *extra: str
    ) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        status = main(
            (
                "--json",
                "shadow",
                "pr-operations",
                "--shadow",
                str(self.root / "shadow"),
                "--plan-identity",
                identity,
                "--manifest",
                str(manifest),
                *extra,
            ),
            stdout=stdout,
            stderr=stderr,
        )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def invoke_pr_source(
        self,
        action: str,
        identity: str,
        destination: Path,
        *extra: str,
        response: dict[str, object] | None = None,
    ) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        with patch(
            "literate_ai.adapters.shadow.git_transport._github_pr",
            return_value=self.pr_response() if response is None else response,
        ):
            status = main(
                (
                    "--json",
                    "shadow",
                    action,
                    "--shadow",
                    str(self.root / "shadow"),
                    "--plan-identity",
                    identity,
                    "--destination",
                    str(destination),
                    *extra,
                ),
                stdout=stdout,
                stderr=stderr,
            )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def pr_response(self) -> dict[str, object]:
        return {
            "id": 1717,
            "number": 17,
            "state": "open",
            "base": {
                "repo": {"full_name": "owner/example"},
                "ref": "main",
                "sha": self.main_commit,
            },
            "head": {
                "repo": {"full_name": "contributor/example"},
                "ref": "feature",
                "sha": self.feature_commit,
            },
        }

    def invoke_create(
        self, identity: str, *extra: str
    ) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        status = main(
            (
                "--json",
                "shadow",
                "create",
                "--upstream",
                str(self.upstream),
                "--shadow",
                str(self.root / "shadow"),
                "--branch",
                "main",
                "--branch",
                "feature",
                "--expect-plan",
                identity,
                *extra,
            ),
            stdout=stdout,
            stderr=stderr,
        )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def invoke_status(self) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        status = main(
            ("--json", "shadow", "status", "--shadow", str(self.root / "shadow")),
            stdout=stdout,
            stderr=stderr,
        )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def invoke_sync(self, *extra: str) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        status = main(
            (
                "--json",
                "shadow",
                "sync",
                "plan",
                "--shadow",
                str(self.root / "shadow"),
                *extra,
            ),
            stdout=stdout,
            stderr=stderr,
        )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def invoke_sync_apply(
        self, identity: str, *extra: str
    ) -> tuple[int, dict[str, object]]:
        stdout, stderr = StringIO(), StringIO()
        status = main(
            (
                "--json",
                "shadow",
                "sync",
                "apply",
                "--shadow",
                str(self.root / "shadow"),
                "--expect-plan",
                identity,
                *extra,
            ),
            stdout=stdout,
            stderr=stderr,
        )
        return status, json.loads(
            stdout.getvalue() if status == 0 else stderr.getvalue()
        )

    def test_default_main_is_exact_and_read_only(self) -> None:
        before = _git(self.upstream, "status", "--porcelain=v1")
        status, envelope = self.invoke()
        self.assertEqual(status, 0)
        result = envelope["result"]
        self.assertEqual(
            result["forge"],
            {"host": "github.com", "owner": "owner", "repository": "example"},
        )
        self.assertEqual(
            result["branches"], [{"ref": "refs/heads/main", "commit": self.main_commit}]
        )
        self.assertTrue(result["plan_identity"].startswith("sha256:"))
        self.assertEqual(_git(self.upstream, "status", "--porcelain=v1"), before)
        self.assertFalse((self.root / "shadow").exists())
        self.assertEqual(
            self.invoke()[1]["result"]["plan_identity"], result["plan_identity"]
        )

    def test_multiple_branches_bind_independent_commits(self) -> None:
        status, envelope = self.invoke("--branch", "main", "--branch", "feature")
        self.assertEqual(status, 0)
        self.assertEqual(
            envelope["result"]["branches"],
            [
                {"ref": "refs/heads/main", "commit": self.main_commit},
                {"ref": "refs/heads/feature", "commit": self.feature_commit},
            ],
        )

    def test_upstream_ref_change_changes_plan_identity(self) -> None:
        first = self.invoke("--branch", "feature")[1]["result"]
        (self.upstream / "README.md").write_text("feature revised\n", encoding="utf-8")
        _git(self.upstream, "commit", "-qam", "revised feature")
        second = self.invoke("--branch", "feature")[1]["result"]
        self.assertNotEqual(first["plan_identity"], second["plan_identity"])
        self.assertNotEqual(first["branches"], second["branches"])

    def test_missing_default_and_unsafe_inputs_fail_closed(self) -> None:
        _git(self.upstream, "branch", "-D", "main")
        status, _ = self.invoke()
        self.assertEqual(status, 2)
        for arguments in (
            ("--branch", "../other"),
            ("--branch", "feature", "--branch", "feature"),
        ):
            with self.subTest(arguments=arguments):
                status, _ = self.invoke(*arguments)
                self.assertEqual(status, 2)
        (self.root / "shadow").symlink_to(self.upstream, target_is_directory=True)
        status, _ = self.invoke("--branch", "feature")
        self.assertEqual(status, 2)

    def test_credential_bearing_remote_is_rejected_without_echo(self) -> None:
        _git(
            self.upstream,
            "remote",
            "set-url",
            "origin",
            "https://token@github.com/owner/example.git",
        )
        status, envelope = self.invoke()
        self.assertEqual(status, 2)
        self.assertNotIn("token", json.dumps(envelope))

    def test_pr_plan_binds_current_forge_and_local_base(self) -> None:
        before = _git(self.upstream, "status", "--porcelain=v1")
        status, envelope = self.invoke_pr(self.pr_response())
        self.assertEqual(status, 0)
        pr = envelope["result"]["pull_request"]
        self.assertEqual(pr["base_commit"], self.main_commit)
        self.assertEqual(pr["head_commit"], self.feature_commit)
        self.assertTrue(pr["head_object_available"])
        self.assertEqual(_git(self.upstream, "status", "--porcelain=v1"), before)

    def test_pr_plan_reports_missing_head_without_fetching(self) -> None:
        response = self.pr_response()
        response["head"]["sha"] = "a" * 40
        status, envelope = self.invoke_pr(response)
        self.assertEqual(status, 0)
        self.assertFalse(envelope["result"]["pull_request"]["head_object_available"])

    def test_pr_plan_refuses_stale_base_and_closed_pr(self) -> None:
        response = self.pr_response()
        response["base"]["sha"] = self.feature_commit
        status, envelope = self.invoke_pr(response)
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.pr_base_stale")
        response = self.pr_response()
        response["state"] = "closed"
        status, envelope = self.invoke_pr(response)
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.forge_invalid")

    def test_pr_source_inventory_refuses_links_submodules_and_case_collisions(
        self,
    ) -> None:
        if os.name == "nt":
            self.skipTest("native symlink fixture requires POSIX")
        (self.upstream / "linked").symlink_to("README.md")
        _git(self.upstream, "add", "linked")
        _git(self.upstream, "commit", "-qm", "linked")
        linked_head = _git(self.upstream, "rev-parse", "HEAD")
        with self.assertRaises(ShadowError) as failure:
            shadow_module._pr_source_entries(self.upstream, linked_head)
        self.assertEqual(failure.exception.code, "shadow.stage_unsupported")
        _git(self.upstream, "rm", "-q", "linked")
        # Case-insensitive hosts cannot create both names in the working tree.
        readme = _git(self.upstream, "rev-parse", "HEAD:README.md")
        collision_tree = subprocess.check_output(
            ["git", "-C", str(self.upstream), "mktree"],
            input=(f"100644 blob {readme}\tCase.txt\n100644 blob {readme}\tcase.txt\n"),
            text=True,
        ).strip()
        collision_head = subprocess.check_output(
            ["git", "-C", str(self.upstream), "commit-tree", collision_tree],
            input="colliding paths\n",
            text=True,
        ).strip()
        with self.assertRaises(ShadowError) as failure:
            shadow_module._pr_source_entries(self.upstream, collision_head)
        self.assertEqual(failure.exception.code, "shadow.stage_unsupported")
        _git(
            self.upstream,
            "update-index",
            "--add",
            "--cacheinfo",
            f"160000,{self.main_commit},vendor",
        )
        _git(self.upstream, "commit", "-qm", "gitlink")
        with self.assertRaises(ShadowError) as failure:
            shadow_module._pr_source_entries(
                self.upstream, _git(self.upstream, "rev-parse", "HEAD")
            )
        self.assertEqual(failure.exception.code, "shadow.stage_unsupported")

    def test_pr_plan_binds_created_shadow_and_current_target(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        created = self.invoke_create(planned["plan_identity"], "--acknowledge")[1][
            "result"
        ]
        status, envelope = self.invoke_shadow_pr(self.pr_response())
        self.assertEqual(status, 0)
        result = envelope["result"]
        self.assertEqual(result["shadow_commit"], created["shadow_commit"])
        self.assertEqual(
            result["source_bundle_identity"], created["source_bundle_identity"]
        )
        self.assertEqual(result["pull_request"]["base_commit"], self.main_commit)
        response = self.pr_response()
        response["base"]["sha"] = self.feature_commit
        status, refused = self.invoke_shadow_pr(response)
        self.assertEqual(status, 2)
        self.assertEqual(refused["error"]["code"], "shadow.pr_base_stale")

    def test_pr_capture_custodies_real_remote_refs_without_touching_shadow(
        self,
    ) -> None:
        if os.name != "nt":
            script = self.upstream / "run.sh"
            script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            script.chmod(0o755)
            _git(self.upstream, "add", "run.sh")
            _git(self.upstream, "commit", "-qm", "Add executable operation")
            self.feature_commit = _git(self.upstream, "rev-parse", "HEAD")
        remote = self.root / "remote.git"
        _git(self.root, "init", "--bare", "-q", "-b", "main", str(remote))
        _git(
            self.upstream,
            "push",
            str(remote),
            "main:refs/heads/main",
            "feature:refs/heads/feature",
            "feature:refs/pull/17/head",
        )
        config = self.remote_configuration(remote)
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        shadow = self.root / "shadow"
        shadow_commit = _git(shadow, "rev-parse", "HEAD")
        upstream_before = _git(self.upstream, "status", "--porcelain=v1")
        with (
            self.remote_environment(config),
            patch(
                "literate_ai.adapters.shadow.git_transport._remote_heads",
                side_effect=_REAL_REMOTE_HEADS,
            ),
        ):
            status, envelope = self.invoke_shadow_pr(self.pr_response())
            self.assertEqual(status, 0, envelope)
            pr_plan = envelope["result"]
            status, captured = self.invoke_pr_capture(
                self.pr_response(), pr_plan["plan_identity"], "--acknowledge"
            )
            self.assertEqual(status, 0, captured)
            status, repeated = self.invoke_pr_capture(
                self.pr_response(), pr_plan["plan_identity"], "--acknowledge"
            )
            self.assertEqual(status, 0, repeated)
            self.assertTrue(repeated["result"]["idempotent"])
            staged_source = self.root / "pr-source"
            status, source_plan = self.invoke_pr_source(
                "pr-source-plan", pr_plan["plan_identity"], staged_source
            )
            self.assertEqual(status, 0, source_plan)
            source_identity = source_plan["result"]["plan_identity"]
            self.assertEqual(
                source_plan["result"]["file_count"], 1 if os.name == "nt" else 2
            )
            self.assertFalse(staged_source.exists())
            drifted_pr = self.pr_response()
            drifted_pr["head"]["sha"] = self.main_commit
            status, refused = self.invoke_pr_source(
                "pr-source-plan",
                pr_plan["plan_identity"],
                staged_source,
                response=drifted_pr,
            )
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.plan_stale")
            status, refused = self.invoke_pr_source(
                "pr-source-stage",
                pr_plan["plan_identity"],
                staged_source,
                "--expect-plan",
                source_identity,
            )
            self.assertEqual(status, 2)
            self.assertEqual(
                refused["error"]["code"], "shadow.acknowledgement_required"
            )
            status, refused = self.invoke_pr_source(
                "pr-source-stage",
                pr_plan["plan_identity"],
                staged_source,
                "--expect-plan",
                "sha256:" + "0" * 64,
                "--acknowledge",
            )
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.plan_stale")
            status, staged = self.invoke_pr_source(
                "pr-source-stage",
                pr_plan["plan_identity"],
                staged_source,
                "--expect-plan",
                source_identity,
                "--acknowledge",
            )
            self.assertEqual(status, 0, staged)
            self.assertEqual(
                (staged_source / "source" / "README.md").read_text(), "feature\n"
            )
            if os.name != "nt":
                staged_script = staged_source / "source" / "run.sh"
                self.assertEqual(stat.S_IMODE(staged_script.stat().st_mode), 0o700)
                staged_script.chmod(0o600)
                status, refused = self.invoke_pr_source(
                    "pr-source-status", pr_plan["plan_identity"], staged_source
                )
                self.assertEqual(status, 2)
                self.assertEqual(refused["error"]["code"], "shadow.stage_invalid")
                staged_script.chmod(0o700)
            self.assertEqual(staged["result"]["qualification"], "unqualified")
            metadata = json.loads((staged_source / "stage.json").read_text())
            self.assertEqual(metadata["plan"]["plan_identity"], source_identity)
            self.assertEqual(
                metadata["entries"][0]["object"],
                _git(self.upstream, "rev-parse", f"{self.feature_commit}:README.md"),
            )
            status, reopened_source = self.invoke_pr_source(
                "pr-source-status", pr_plan["plan_identity"], staged_source
            )
            self.assertEqual(status, 0, reopened_source)
            self.assertEqual(
                reopened_source["result"]["plan_identity"], source_identity
            )
            self.assertEqual(reopened_source["result"]["qualification"], "unqualified")
            source_file = staged_source / "source" / "README.md"
            original_source = source_file.read_bytes()
            if os.name != "nt":
                source_file.chmod(0o700)
                status, refused = self.invoke_pr_source(
                    "pr-source-status", pr_plan["plan_identity"], staged_source
                )
                self.assertEqual(status, 2)
                self.assertEqual(refused["error"]["code"], "shadow.stage_invalid")
                source_file.chmod(0o600)
            source_file.write_text("changed\n")
            status, refused = self.invoke_pr_source(
                "pr-source-status", pr_plan["plan_identity"], staged_source
            )
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.stage_invalid")
            source_file.write_bytes(original_source)
            foreign = staged_source / "source" / "foreign.txt"
            foreign.write_text("foreign")
            status, refused = self.invoke_pr_source(
                "pr-source-status", pr_plan["plan_identity"], staged_source
            )
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.stage_invalid")
            foreign.unlink()
            status, refused = self.invoke_pr_source(
                "pr-source-plan", pr_plan["plan_identity"], staged_source
            )
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.destination_exists")
            with patch(
                "literate_ai.adapters.shadow.git_transport._github_pr",
                side_effect=AssertionError("PR status must not inspect the forge"),
            ):
                status, reopened = self.invoke_pr_status(pr_plan["plan_identity"])
            self.assertEqual(status, 0, reopened)
            self.assertEqual(
                reopened["result"]["bundle_identity"],
                captured["result"]["bundle_identity"],
            )
            self.assertTrue(reopened["result"]["shadow_snapshot_current"])
            self.assertEqual(reopened["result"]["qualification"], "unqualified")
            operation_manifest = self.root / "operations.json"
            declaration = {
                "schema": "literate-ai/shadow-operation-declarations@1",
                "pr_plan_identity": pr_plan["plan_identity"],
                "operations": [
                    {
                        "id": "build",
                        "kind": "build",
                        "argv": ["make", "build"],
                        "cwd": ".",
                        "source_inputs": ["README.md"],
                        "dependency_inputs": [],
                        "tool_requirements": ["make"],
                        "outputs": ["build/application"],
                        "acceptance_oracle": "exit-zero",
                        "shadow_stage": "retained-harness",
                    }
                ],
            }
            operation_manifest.write_text(json.dumps(declaration))
            status, operations = self.invoke_pr_operations(
                pr_plan["plan_identity"], operation_manifest
            )
            self.assertEqual(status, 0, operations)
            self.assertEqual(
                operations["result"]["shadow_commit"], pr_plan["shadow_commit"]
            )
            self.assertEqual(
                operations["result"]["source_bundle_identity"],
                pr_plan["source_bundle_identity"],
            )
            self.assertEqual(
                operations["result"]["pull_request"]["base_commit"],
                self.main_commit,
            )
            mapped = operations["result"]["operations"][0]
            self.assertEqual(
                mapped["inputs"]["source_inputs"][0]["object"],
                _git(self.upstream, "rev-parse", f"{self.feature_commit}:README.md"),
            )
            self.assertIn("retained-projection-unavailable", mapped["gaps"])
            self.assertIn("current-pr-unverified", mapped["gaps"])
            self.assertEqual(operations["result"]["qualification"], "unqualified")
            self.assertNotIn("source_stage", operations["result"])
            status, staged_operations = self.invoke_pr_operations(
                pr_plan["plan_identity"],
                operation_manifest,
                "--source-stage",
                str(staged_source),
            )
            self.assertEqual(status, 0, staged_operations)
            self.assertEqual(
                staged_operations["result"]["source_stage"]["plan_identity"],
                source_identity,
            )
            self.assertEqual(
                staged_operations["result"]["source_stage"]["inventory_identity"],
                reopened_source["result"]["inventory_identity"],
            )
            self.assertNotEqual(
                staged_operations["result"]["plan_identity"],
                operations["result"]["plan_identity"],
            )
            self.assertIn(
                "isolated-execution-and-acceptance-unproven",
                staged_operations["result"]["operations"][0]["gaps"],
            )
            source_file.write_text("changed\n")
            status, refused = self.invoke_pr_operations(
                pr_plan["plan_identity"],
                operation_manifest,
                "--source-stage",
                str(staged_source),
            )
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.stage_invalid")
            source_file.write_bytes(original_source)
            with patch(
                "literate_ai.adapters.shadow.git_transport._github_pr",
                return_value=self.pr_response(),
            ):
                status, checked = self.invoke_pr_operations(
                    pr_plan["plan_identity"], operation_manifest, "--check-forge"
                )
            self.assertEqual(status, 0, checked)
            self.assertTrue(checked["result"]["current_pr_current"])
            self.assertNotIn(
                "current-pr-unverified", checked["result"]["operations"][0]["gaps"]
            )
            drifted_pr = self.pr_response()
            drifted_pr["head"]["sha"] = self.main_commit
            with patch(
                "literate_ai.adapters.shadow.git_transport._github_pr",
                return_value=drifted_pr,
            ):
                status, drifted = self.invoke_pr_operations(
                    pr_plan["plan_identity"], operation_manifest, "--check-forge"
                )
            self.assertEqual(status, 0, drifted)
            self.assertFalse(drifted["result"]["current_pr_current"])
            self.assertIn(
                "current-pr-changed", drifted["result"]["operations"][0]["gaps"]
            )
            with patch(
                "literate_ai.adapters.shadow.git_transport._github_pr",
                side_effect=ShadowError(
                    "shadow.forge_unavailable", "forge unavailable"
                ),
            ):
                status, unavailable = self.invoke_pr_operations(
                    pr_plan["plan_identity"], operation_manifest, "--check-forge"
                )
            self.assertEqual(status, 0, unavailable)
            self.assertIsNone(unavailable["result"]["current_pr_current"])
            self.assertIn(
                "current-pr-unavailable",
                unavailable["result"]["operations"][0]["gaps"],
            )
            declaration["operations"][0]["source_inputs"] = ["missing.txt"]
            declaration["operations"][0]["shadow_stage"] = "unsupported-stage"
            operation_manifest.write_text(json.dumps(declaration))
            status, gaps = self.invoke_pr_operations(
                pr_plan["plan_identity"], operation_manifest
            )
            self.assertEqual(status, 0, gaps)
            self.assertNotEqual(
                gaps["result"]["plan_identity"], operations["result"]["plan_identity"]
            )
            self.assertIn(
                "input-missing-or-unsafe", gaps["result"]["operations"][0]["gaps"]
            )
            self.assertIn(
                "shadow-stage-unsupported", gaps["result"]["operations"][0]["gaps"]
            )
            declaration["operations"][0]["source_inputs"] = ["../escape"]
            operation_manifest.write_text(json.dumps(declaration))
            status, refused = self.invoke_pr_operations(
                pr_plan["plan_identity"], operation_manifest
            )
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.operation_invalid")
            declaration["operations"][0]["source_inputs"] = ["README.md"]
            declaration["operations"].append(dict(declaration["operations"][0]))
            operation_manifest.write_text(json.dumps(declaration))
            status, refused = self.invoke_pr_operations(
                pr_plan["plan_identity"], operation_manifest
            )
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.operation_invalid")
            declaration["operations"].pop()
            lane = Path(captured["result"]["lane"])
            forged_plan = dict(pr_plan)
            forged_plan["shadow_commit"] = self.feature_commit
            forged_plan.pop("plan_identity")
            forged_plan = shadow_module._plan_identity(forged_plan)
            forged_lane = lane.parent / forged_plan["plan_identity"][7:]
            shutil.copytree(lane, forged_lane)
            forged_metadata = json.loads((forged_lane / "lane.json").read_text())
            forged_metadata["plan"] = forged_plan
            (forged_lane / "lane.json").write_bytes(
                shadow_module._json_bytes(forged_metadata)
            )
            status, refused = self.invoke_pr_status(forged_plan["plan_identity"])
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.pr_lane_invalid")
            # Git object copies retain their read-only mode on Windows. Make
            # this deliberately forged fixture writable before deleting it.
            for copied in forged_lane.rglob("*"):
                if copied.is_file():
                    copied.chmod(stat.S_IREAD | stat.S_IWRITE)
            shutil.rmtree(forged_lane)
            if os.name != "nt":
                foreign_link = lane / "remote.git" / "foreign-link"
                foreign_link.symlink_to(self.upstream / "README.md")
                status, refused = self.invoke_pr_capture(
                    self.pr_response(), pr_plan["plan_identity"], "--acknowledge"
                )
                self.assertEqual(status, 2)
                self.assertEqual(refused["error"]["code"], "shadow.pr_lane_invalid")
                foreign_link.unlink()
            bundle = lane / "source.bundle"
            original_bundle = bundle.read_bytes()
            bundle.write_bytes(original_bundle + b"foreign")
            status, refused = self.invoke_pr_capture(
                self.pr_response(), pr_plan["plan_identity"], "--acknowledge"
            )
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.pr_lane_invalid")
            status, refused = self.invoke_pr_status(pr_plan["plan_identity"])
            self.assertEqual(status, 2)
            self.assertEqual(refused["error"]["code"], "shadow.pr_lane_invalid")
            bundle.write_bytes(original_bundle)
            self.assertEqual(_git(shadow, "rev-parse", "HEAD"), shadow_commit)
            self.assertEqual(
                _git(self.upstream, "status", "--porcelain=v1"), upstream_before
            )
            _git(self.upstream, "checkout", "-q", "main")
            (self.upstream / "README.md").write_text("later\n", encoding="utf-8")
            _git(self.upstream, "commit", "-qam", "later")
            status, stale = self.invoke_pr_status(pr_plan["plan_identity"])
            self.assertEqual(status, 0, stale)
            self.assertTrue(stale["result"]["shadow_snapshot_current"])
            self.assertFalse(stale["result"]["shadow_upstream_current"])
            status, sync_plan = self.invoke_sync()
            self.assertEqual(status, 0, sync_plan)
            status, advanced = self.invoke_sync_apply(
                sync_plan["result"]["plan_identity"], "--acknowledge"
            )
            self.assertEqual(status, 0, advanced)
            status, historical = self.invoke_pr_status(pr_plan["plan_identity"])
            self.assertEqual(status, 0, historical)
            self.assertFalse(historical["result"]["shadow_snapshot_current"])
            self.assertEqual(historical["result"]["qualification"], "unqualified")
            status, historical_source = self.invoke_pr_source(
                "pr-source-status", pr_plan["plan_identity"], staged_source
            )
            self.assertEqual(status, 0, historical_source)
            self.assertFalse(historical_source["result"]["shadow_snapshot_current"])
            declaration["operations"][0]["source_inputs"] = ["README.md"]
            operation_manifest.write_text(json.dumps(declaration))
            status, historical_operations = self.invoke_pr_operations(
                pr_plan["plan_identity"], operation_manifest
            )
            self.assertEqual(status, 0, historical_operations)
            self.assertIn(
                "shadow-snapshot-stale",
                historical_operations["result"]["operations"][0]["gaps"],
            )
        lane = Path(captured["result"]["lane"])
        self.assertTrue(lane.resolve().is_relative_to((shadow / ".git").resolve()))
        self.assertEqual(captured["result"]["qualification"], "unqualified")
        self.assertEqual(
            _git(lane / "remote.git", "rev-parse", "refs/pull/17/head"),
            self.feature_commit,
        )
        self.assertEqual(
            _git(shadow, "rev-parse", "HEAD"), advanced["result"]["shadow_commit"]
        )
        self.assertEqual(_git(shadow, "status", "--porcelain=v1"), "")
        self.assertEqual(
            _git(self.upstream, "status", "--porcelain=v1"), upstream_before
        )

    def test_pr_capture_refuses_changed_forge_head_before_fetch(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        pr_plan = self.invoke_shadow_pr(self.pr_response())[1]["result"]
        changed = self.pr_response()
        changed["head"]["sha"] = "a" * 40
        status, refused = self.invoke_pr_capture(
            changed, pr_plan["plan_identity"], "--acknowledge"
        )
        self.assertEqual(status, 2)
        self.assertEqual(refused["error"]["code"], "shadow.plan_stale", refused)
        self.assertFalse((self.root / "shadow" / ".git" / "literate-shadow").exists())

    def test_pr_capture_refuses_remote_head_different_from_forge_plan(self) -> None:
        remote = self.root / "remote.git"
        _git(self.root, "init", "--bare", "-q", "-b", "main", str(remote))
        _git(
            self.upstream,
            "push",
            str(remote),
            "main:refs/heads/main",
            "feature:refs/pull/17/head",
        )
        config = self.remote_configuration(remote)
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        response = self.pr_response()
        response["head"]["sha"] = self.main_commit
        with (
            self.remote_environment(config),
            patch(
                "literate_ai.adapters.shadow.git_transport._remote_heads",
                side_effect=_REAL_REMOTE_HEADS,
            ),
        ):
            status, envelope = self.invoke_shadow_pr(response)
            self.assertEqual(status, 0, envelope)
            status, refused = self.invoke_pr_capture(
                response, envelope["result"]["plan_identity"], "--acknowledge"
            )
        self.assertEqual(status, 2)
        self.assertEqual(refused["error"]["code"], "shadow.plan_stale", refused)
        self.assertFalse(
            list(
                (
                    self.root / "shadow" / ".git" / "literate-shadow" / "pr-lanes"
                ).iterdir()
            )
        )

    def test_pr_capture_refuses_origin_change_before_fetch(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        pr_plan = self.invoke_shadow_pr(self.pr_response())[1]["result"]
        fetch = shadow_module._fetch_selected_refs

        def change_origin_then_fetch(upstream, destination, selected, forge):
            _git(
                self.upstream,
                "remote",
                "set-url",
                "origin",
                "git@github.com:other/example.git",
            )
            return fetch(upstream, destination, selected, forge)

        with patch(
            "literate_ai.adapters.shadow.git_transport._fetch_selected_refs",
            side_effect=change_origin_then_fetch,
        ):
            status, refused = self.invoke_pr_capture(
                self.pr_response(), pr_plan["plan_identity"], "--acknowledge"
            )
        self.assertEqual(status, 2)
        self.assertEqual(refused["error"]["code"], "shadow.forge_changed")
        self.assertFalse(
            list(
                (
                    self.root / "shadow" / ".git" / "literate-shadow" / "pr-lanes"
                ).iterdir()
            )
        )

    def test_create_custodies_exact_branches_in_separate_git_repo(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        upstream_before = _git(self.upstream, "status", "--porcelain=v1")
        status, envelope = self.invoke_create(planned["plan_identity"], "--acknowledge")
        self.assertEqual(status, 0)
        self.assertEqual(envelope["result"]["qualification"], "unqualified")
        shadow = self.root / "shadow"
        self.assertNotEqual(
            _git(shadow, "rev-parse", "--git-dir"), str(self.upstream / ".git")
        )
        self.assertEqual(_git(shadow, "status", "--porcelain=v1"), "")
        registry = json.loads(
            (shadow / ".literate-shadow" / "registry.json").read_text()
        )
        self.assertEqual(registry["branches"], planned["branches"])
        self.assertEqual(registry["create_plan_identity"], planned["plan_identity"])
        bundle = shadow / ".literate-shadow" / "objects" / registry["source_bundle"]
        self.assertTrue(bundle.is_file())
        self.assertIn(
            "The bundle records a complete history.",
            _git(self.upstream, "bundle", "verify", str(bundle)),
        )
        self.assertEqual(
            _git(self.upstream, "status", "--porcelain=v1"), upstream_before
        )

    def test_create_refuses_missing_acknowledgement_and_stale_plan(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        status, envelope = self.invoke_create(planned["plan_identity"])
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.acknowledgement_required")
        self.assertFalse((self.root / "shadow").exists())
        (self.upstream / "README.md").write_text("changed\n", encoding="utf-8")
        _git(self.upstream, "commit", "-qam", "changed")
        status, envelope = self.invoke_create(planned["plan_identity"], "--acknowledge")
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.plan_stale")
        self.assertFalse((self.root / "shadow").exists())

    def test_create_refuses_bundle_over_configured_bound(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        with patch("literate_ai.adapters.shadow.git_transport._MAX_BUNDLE_BYTES", 1):
            status, refused = self.invoke_create(
                planned["plan_identity"], "--acknowledge"
            )
        self.assertEqual(status, 2)
        self.assertEqual(refused["error"]["code"], "shadow.bundle_unbounded")
        self.assertFalse((self.root / "shadow").exists())

    def test_create_preserves_raw_bytes_with_configured_content_filters(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        marker = self.root / "create-filter-executed"
        script = self.root / "create-filter.py"
        script.write_text(
            "import sys\nfrom pathlib import Path\n"
            f"Path({str(marker)!r}).write_bytes(b'executed')\n"
            "sys.stdout.buffer.write(sys.stdin.buffer.read())\n",
            encoding="utf-8",
        )
        command = shlex.join([Path(sys.executable).as_posix(), script.as_posix()])
        actual_git = shadow_module._git
        captured = {}

        def configure_after_init(root, *arguments, **kwargs):
            result = actual_git(root, *arguments, **kwargs)
            if "init" in arguments and root.name == "repository":
                info = root / ".git" / "info"
                info.mkdir(exist_ok=True)
                (info / "attributes").write_text("* filter=marker\n", encoding="utf-8")
                _git(root, "config", "filter.marker.clean", command)
                # Prove this exact configuration executes under porcelain add,
                # then reset the fixture index before production construction.
                _git(root, "add", ".literate-shadow/registry.json")
                self.assertTrue(marker.exists())
                marker.unlink()
                _git(root, "read-tree", "--empty")
                for path in (root / ".literate-shadow").rglob("*"):
                    if path.is_file():
                        captured[path.relative_to(root).as_posix()] = path.read_bytes()
            return result

        with patch.object(shadow_module, "_git", side_effect=configure_after_init):
            status, envelope = self.invoke_create(
                planned["plan_identity"], "--acknowledge"
            )
        self.assertEqual(status, 0, envelope)
        self.assertFalse(marker.exists())
        self.assertEqual(len(captured), 3)
        shadow = self.root / "shadow"
        for relative, raw in captured.items():
            self.assertEqual((shadow / relative).read_bytes(), raw)
            self.assertEqual(
                subprocess.check_output(
                    ["git", "-C", str(shadow), "show", f"HEAD:{relative}"]
                ),
                raw,
            )
        self.assertEqual(self.invoke_status()[0], 0)
        self.assertFalse(marker.exists())

    def test_create_retries_after_interruption_before_publication(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        with patch(
            "literate_ai.adapters.shadow.git_transport.publish_directory_between_owned_parents_exclusive",
            side_effect=ShadowError(
                "shadow.test_interruption", "Simulated interruption"
            ),
        ):
            status, envelope = self.invoke_create(
                planned["plan_identity"], "--acknowledge"
            )
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.test_interruption")
        self.assertFalse((self.root / "shadow").exists())
        status, envelope = self.invoke_create(planned["plan_identity"], "--acknowledge")
        self.assertEqual(status, 0)
        self.assertEqual(envelope["result"]["branches"], planned["branches"])

    def test_create_replays_completed_publication_after_interruption(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        publish = shadow_module.publish_directory_between_owned_parents_exclusive

        def publish_then_interrupt(*args, **kwargs) -> None:
            publish(*args, **kwargs)
            raise ShadowError("shadow.test_interruption", "Simulated interruption")

        with patch(
            "literate_ai.adapters.shadow.git_transport.publish_directory_between_owned_parents_exclusive",
            side_effect=publish_then_interrupt,
        ):
            status, envelope = self.invoke_create(
                planned["plan_identity"], "--acknowledge"
            )
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.test_interruption")
        shadow = self.root / "shadow"
        commit = _git(shadow, "rev-parse", "HEAD")
        status, envelope = self.invoke_create(planned["plan_identity"], "--acknowledge")
        self.assertEqual(status, 0, envelope)
        self.assertEqual(envelope["result"]["shadow_commit"], commit)
        self.assertEqual(_git(shadow, "status", "--porcelain=v1"), "")

    def test_create_refuses_foreign_destination_at_publish(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        publish = shadow_module.publish_directory_between_owned_parents_exclusive

        def publish_after_foreign_write(*args, **kwargs) -> None:
            foreign = self.root / "shadow"
            foreign.mkdir()
            (foreign / "peer.txt").write_text("keep\n", encoding="utf-8")
            publish(*args, **kwargs)

        with patch(
            "literate_ai.adapters.shadow.git_transport.publish_directory_between_owned_parents_exclusive",
            side_effect=publish_after_foreign_write,
        ):
            status, envelope = self.invoke_create(
                planned["plan_identity"], "--acknowledge"
            )
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.destination_exists")
        self.assertEqual(
            (self.root / "shadow" / "peer.txt").read_text(encoding="utf-8"),
            "keep\n",
        )

    def test_status_does_not_execute_repository_content_filters(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        shadow = self.root / "shadow"
        marker = self.root / "filter-executed"
        script = self.root / "content-filter.py"
        script.write_text(
            "import sys\nfrom pathlib import Path\n"
            f"Path({str(marker)!r}).write_bytes(b'executed')\n"
            "sys.stdout.buffer.write(sys.stdin.buffer.read())\n",
            encoding="utf-8",
        )
        _git(
            shadow,
            "config",
            "filter.marker.clean",
            shlex.join([Path(sys.executable).as_posix(), script.as_posix()]),
        )
        attributes = shadow / ".git" / "info" / "attributes"
        attributes.parent.mkdir(exist_ok=True)
        attributes.write_text("* filter=marker\n", encoding="utf-8")
        registry = shadow / ".literate-shadow" / "registry.json"
        before = registry.read_bytes()
        stamps = registry.stat()
        os.utime(registry, ns=(stamps.st_atime_ns, stamps.st_mtime_ns + 2_000_000_000))
        status, envelope = self.invoke_status()
        self.assertEqual(status, 0, envelope)
        self.assertFalse(marker.exists(), "read-only custody executed a clean filter")
        self.assertEqual(registry.read_bytes(), before)
        # User diff policy may hide submodules; custody still owns an exact index.
        _git(shadow, "config", "diff.ignoreSubmodules", "all")
        head = _git(shadow, "rev-parse", "HEAD")
        _git(shadow, "update-index", "--add", "--cacheinfo", f"160000,{head},FOREIGN")
        status, envelope = self.invoke_status()
        self.assertEqual(status, 2, envelope)
        self.assertEqual(envelope["error"]["code"], "shadow.custody_invalid")
        self.assertFalse(marker.exists())
        _git(shadow, "update-index", "--force-remove", "FOREIGN")
        # An index-only difference must still refuse, even when raw files agree.
        oid = _git(shadow, "hash-object", "-w", "--no-filters", str(script))
        _git(
            shadow,
            "update-index",
            "--cacheinfo",
            f"100644,{oid},.literate-shadow/registry.json",
        )
        status, envelope = self.invoke_status()
        self.assertEqual(status, 2, envelope)
        self.assertEqual(envelope["error"]["code"], "shadow.custody_invalid")
        self.assertFalse(marker.exists())

    def test_status_reverifies_bundle_and_current_refs(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        status, envelope = self.invoke_status()
        self.assertEqual(status, 0)
        self.assertTrue(envelope["result"]["upstream_current"])
        self.assertEqual(envelope["result"]["qualification"], "unqualified")
        (self.upstream / "README.md").write_text("changed\n", encoding="utf-8")
        _git(self.upstream, "commit", "-qam", "changed")
        status, envelope = self.invoke_status()
        self.assertEqual(status, 0)
        self.assertFalse(envelope["result"]["upstream_current"])
        self.assertIn(
            "upstream-ref-changed:refs/heads/feature",
            envelope["result"]["currentness_reasons"],
        )

    def test_status_refuses_nonobject_later_journal_event(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        journal = self.root / "shadow" / ".literate-shadow" / "journal.jsonl"
        original = journal.read_bytes()
        for invalid in (None, [], 7):
            with self.subTest(event=invalid):
                journal.write_bytes(original + json.dumps(invalid).encode() + b"\n")
                status, state = self.invoke_status()
                self.assertEqual(status, 2, state)
                self.assertEqual(state["error"]["code"], "shadow.custody_invalid")

    def test_status_refuses_tampered_custody(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        owned = self.root / "shadow" / ".literate-shadow"
        registry = json.loads((owned / "registry.json").read_text())
        bundle = owned / "objects" / registry["source_bundle"]
        bundle.write_bytes(bundle.read_bytes() + b"tampered")
        status, envelope = self.invoke_status()
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.custody_invalid")

    def test_status_refuses_local_only_currentness(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        with patch(
            "literate_ai.adapters.shadow.git_transport._remote_heads",
            return_value={
                "refs/heads/main": "a" * 40,
                "refs/heads/feature": self.feature_commit,
            },
        ):
            status, envelope = self.invoke_status()
        self.assertEqual(status, 0)
        result = envelope["result"]
        self.assertTrue(result["local_refs_current"])
        self.assertFalse(result["remote_refs_current"])
        self.assertFalse(result["upstream_current"])
        self.assertIn(
            "remote-ref-changed:refs/heads/main", result["currentness_reasons"]
        )

    def test_sync_plan_binds_advance_and_explicit_branch_addition(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        _git(self.upstream, "branch", "release", "main")
        (self.upstream / "README.md").write_text("advanced\n", encoding="utf-8")
        _git(self.upstream, "commit", "-qam", "advance feature")
        advanced = _git(self.upstream, "rev-parse", "HEAD")
        status, envelope = self.invoke_sync("--add-branch", "release")
        self.assertEqual(status, 0)
        branches = envelope["result"]["branches"]
        self.assertEqual(
            [item["change"] for item in branches], ["unchanged", "advanced", "added"]
        )
        self.assertEqual(branches[1]["commit"], advanced)
        self.assertFalse(
            (self.root / "shadow" / ".literate-shadow" / "journal.jsonl")
            .read_text()
            .count("sync")
        )

    def test_sync_plan_refuses_rewritten_upstream_branch(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        _git(self.upstream, "reset", "--hard", "main")
        status, envelope = self.invoke_sync()
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.non_fast_forward")

    def test_sync_apply_commits_advance_and_addition_idempotently(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        _git(self.upstream, "branch", "release", "main")
        (self.upstream / "README.md").write_text("advanced\n", encoding="utf-8")
        _git(self.upstream, "commit", "-qam", "advance feature")
        sync = self.invoke_sync("--add-branch", "release")[1]["result"]
        old = _git(self.root / "shadow", "rev-parse", "HEAD")
        status, envelope = self.invoke_sync_apply(
            sync["plan_identity"], "--add-branch", "release", "--acknowledge"
        )
        self.assertEqual(status, 0)
        self.assertNotEqual(envelope["result"]["shadow_commit"], old)
        self.assertEqual(len(envelope["result"]["branches"]), 3)
        self.assertEqual(self.invoke_status()[1]["result"]["upstream_current"], True)
        status, again = self.invoke_sync_apply(
            sync["plan_identity"], "--add-branch", "release", "--acknowledge"
        )
        self.assertEqual(status, 0)
        self.assertTrue(again["result"]["idempotent"])
        self.assertEqual(
            again["result"]["shadow_commit"], envelope["result"]["shadow_commit"]
        )

    def test_sync_apply_refuses_stale_plan(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        sync = self.invoke_sync()[1]["result"]
        (self.upstream / "README.md").write_text("advanced\n", encoding="utf-8")
        _git(self.upstream, "commit", "-qam", "advance feature")
        status, envelope = self.invoke_sync_apply(
            sync["plan_identity"], "--acknowledge"
        )
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.plan_stale")
        self.assertFalse(
            (self.root / "shadow" / ".git" / "literate-shadow.pending.json").exists()
        )

    def test_remote_sync_fetches_without_mutating_local_upstream(self) -> None:
        remote = self.root / "remote.git"
        _git(self.root, "init", "--bare", "-q", "-b", "main", str(remote))
        _git(self.upstream, "push", str(remote), "main", "feature")
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        contributor = self.root / "contributor"
        _git(self.root, "clone", "-q", str(remote), str(contributor))
        _git(contributor, "config", "user.name", "Contributor")
        _git(contributor, "config", "user.email", "contributor@example.test")
        _git(contributor, "checkout", "-q", "feature")
        (contributor / "README.md").write_text("remote advance\n", encoding="utf-8")
        _git(contributor, "commit", "-qam", "remote advance")
        remote_head = _git(contributor, "rev-parse", "HEAD")
        _git(contributor, "push", "-q", "origin", "feature")
        config = self.remote_configuration(remote)
        with (
            self.remote_environment(config),
            patch(
                "literate_ai.adapters.shadow.git_transport._remote_heads",
                side_effect=_REAL_REMOTE_HEADS,
            ),
        ):
            status, envelope = self.invoke_sync("--remote")
            self.assertEqual(status, 0)
            plan = envelope["result"]
            self.assertEqual(plan["source"], "remote")
            self.assertEqual(plan["branches"][1]["commit"], remote_head)
            status, applied = self.invoke_sync_apply(
                plan["plan_identity"], "--remote", "--acknowledge"
            )
            self.assertEqual(status, 0)
            self.assertEqual(applied["result"]["branches"][1]["commit"], remote_head)
            self.assertFalse(applied["result"]["upstream_current"])
        self.assertEqual(
            _git(self.upstream, "rev-parse", "feature"), self.feature_commit
        )

    def test_remote_sync_refuses_force_pushed_branch(self) -> None:
        remote = self.root / "remote.git"
        _git(self.root, "init", "--bare", "-q", "-b", "main", str(remote))
        _git(self.upstream, "push", str(remote), "main", "feature")
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        _git(self.upstream, "push", "--force", str(remote), "main:feature")
        config = self.remote_configuration(remote)
        old_shadow_head = _git(self.root / "shadow", "rev-parse", "HEAD")
        with (
            self.remote_environment(config),
            patch(
                "literate_ai.adapters.shadow.git_transport._remote_heads",
                side_effect=_REAL_REMOTE_HEADS,
            ),
        ):
            status, envelope = self.invoke_sync("--remote")
            self.assertEqual(status, 0)
            status, refused = self.invoke_sync_apply(
                envelope["result"]["plan_identity"], "--remote", "--acknowledge"
            )
        self.assertEqual(status, 2)
        self.assertEqual(refused["error"]["code"], "shadow.ancestry_invalid")
        self.assertEqual(
            _git(self.root / "shadow", "rev-parse", "HEAD"), old_shadow_head
        )

    def test_sync_resume_after_ref_publication(self) -> None:
        planned = self.invoke("--branch", "main", "--branch", "feature")[1]["result"]
        self.assertEqual(
            self.invoke_create(planned["plan_identity"], "--acknowledge")[0], 0
        )
        (self.upstream / "README.md").write_text("advanced\n", encoding="utf-8")
        _git(self.upstream, "commit", "-qam", "advance feature")
        sync = self.invoke_sync()[1]["result"]
        shadow = self.root / "shadow"

        def interrupt_after_ref(root: Path, expected_plan: str) -> None:
            pending = json.loads(
                (root / ".git" / "literate-shadow.pending.json").read_text()
            )
            self.assertEqual(pending["plan_identity"], expected_plan)
            _git(root, "update-ref", "refs/heads/main", pending["new"], pending["old"])
            raise ShadowError("shadow.test_interruption", "Simulated interruption")

        with patch(
            "literate_ai.adapters.shadow.git_transport._finish_pending_sync",
            side_effect=interrupt_after_ref,
        ):
            status, envelope = self.invoke_sync_apply(
                sync["plan_identity"], "--acknowledge"
            )
        self.assertEqual(status, 2)
        self.assertEqual(envelope["error"]["code"], "shadow.test_interruption")
        self.assertTrue((shadow / ".git" / "literate-shadow.pending.json").exists())
        status, mismatch = self.invoke_sync_apply(
            "sha256:" + "0" * 64, "--acknowledge", "--resume"
        )
        self.assertEqual(status, 2)
        self.assertEqual(mismatch["error"]["code"], "shadow.pending_invalid")
        pending = json.loads(
            (shadow / ".git" / "literate-shadow.pending.json").read_text()
        )
        registry_from_new = subprocess.check_output(
            [
                "git",
                "-C",
                str(shadow),
                "show",
                f"{pending['new']}:.literate-shadow/registry.json",
            ]
        )
        (shadow / ".literate-shadow" / "registry.json").write_bytes(registry_from_new)
        foreign = shadow / "foreign.txt"
        foreign.write_text("foreign\n", encoding="utf-8")
        status, conflict = self.invoke_sync_apply(
            sync["plan_identity"], "--acknowledge", "--resume"
        )
        self.assertEqual(status, 2)
        self.assertEqual(conflict["error"]["code"], "shadow.pending_conflict")
        foreign.unlink()
        status, envelope = self.invoke_sync_apply(
            sync["plan_identity"], "--acknowledge", "--resume"
        )
        self.assertEqual(status, 0)
        self.assertEqual(
            envelope["result"]["shadow_commit"], _git(shadow, "rev-parse", "HEAD")
        )
        self.assertFalse((shadow / ".git" / "literate-shadow.pending.json").exists())
        self.assertTrue(self.invoke_status()[1]["result"]["upstream_current"])


if __name__ == "__main__":
    unittest.main()
