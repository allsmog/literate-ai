"""Qualify native SSH materialization of declared accepted-source caches.

Run with the installed wheel's interpreter (``python -I``) from outside the
checkout. The harness admits retained source locally through the public CLI,
then builds from accepted source on one configured POSIX SSH worker. The worker
receives the exact framework distribution in a fresh harness-owned directory
under its configured workspace; nothing else on the worker is created, read,
changed or removed. Any existing path at the owned location is a refusal.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import uuid
from dataclasses import replace
from pathlib import Path, PurePosixPath

import literate_ai
from literate_ai.adapters.execution_dispatch import load_execution_worker_catalog
from literate_ai.adapters.ssh_execution import POSIX_REMOTE_TOOL_PATH_PREFIX
from literate_ai.adapters.standard_lifecycle_binding import (
    observe_installed_framework_distribution,
)
from literate_ai.adapters.user_assets import resolve_worker_config_path
from literate_ai.contracts import ExecutionWorkerKind
from literate_ai.remote_worker_bootstrap import export_worker_wheelhouse

POSIX_FAMILIES = frozenset({"linux", "freebsd", "macos"})
OWNED_PREFIX = "litai-cache-ssh-"
SSH_OPTIONS = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=15")
REMOTE_PROBE = (
    "import json,platform,sys,sysconfig;"
    "print(json.dumps({'version':'%d.%d'%sys.version_info[:2],"
    "'implementation':sys.implementation.name,"
    "'platform':sysconfig.get_platform(),'machine':platform.machine(),"
    "'libc':platform.libc_ver()}))"
)


class OwnershipRefusal(RuntimeError):
    """The worker location is not exclusively owned by this harness run."""


def remote_owned_path(workspace: str, name: str) -> str:
    """Return one direct child of the configured workspace, never elsewhere."""

    if (
        not name.startswith(OWNED_PREFIX)
        or "/" in name
        or name in {".", ".."}
        or not workspace
        or "\n" in workspace
    ):
        raise OwnershipRefusal("harness-owned worker directory name is unsafe")
    return f"{workspace.rstrip('/')}/{name}"


def shell_path(value: str) -> str:
    """Quote one worker path while expanding only a leading ``~/``."""

    if value.startswith("~/"):
        return '"$HOME"/' + shlex.quote(value.removeprefix("~/"))
    return shlex.quote(value)


def claim_command(workspace: str, owned: str, token: str) -> str:
    """Create the owned directory only when the workspace exists and it does not."""

    return "; ".join(
        (
            "set -eu",
            f"workspace={shell_path(workspace)}",
            f"owned={shell_path(owned)}",
            'if [ ! -d "$workspace" ] || [ -L "$workspace" ]; then '
            "echo 'configured worker workspace is unavailable' >&2; exit 3; fi",
            'if [ -e "$owned" ] || [ -L "$owned" ]; then '
            "echo 'owned harness directory already exists' >&2; exit 4; fi",
            'mkdir -m 700 -- "$owned"',
            f'printf %s {shlex.quote(token)} > "$owned/.litai-harness-owner"',
            'cd "$owned" && pwd -P',
        )
    )


# Stdlib-only cleanup owner executed by the worker's python3. It opens the
# workspace and then the owned child once (no symlink following), verifies the
# owner token through that held descriptor, and empties the tree only relative
# to held descriptors (openat/unlinkat/rmdir with dir_fd and O_NOFOLLOW), so a
# path substituted after the open is never entered. After emptying, a closing
# identity check requires the workspace name to still identify the held inode;
# otherwise release refuses (status 5, state "refused-substituted") and
# reports both identities, preserving the emptied original and every
# replacement file. It never removes the workspace entry itself: no atomic
# owner binds that shared-namespace name to the held inode, so the emptied
# container and its owner marker are retained and reported (path, token,
# device/inode) for a later reviewed cleanup.
RELEASE_HELPER = r"""
import json, os, stat, sys

OWNER = ".litai-harness-owner"
FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


class Refused(Exception):
    def __init__(self, message, report=None):
        super().__init__(message)
        self.report = report


def _empty(fd, keep=()):
    os.fchmod(fd, stat.S_IMODE(os.fstat(fd).st_mode) | 0o700)
    with os.scandir(fd) as entries:
        names = [(e.name, e.is_dir(follow_symlinks=False)) for e in entries]
    for name, directory in names:
        if name in keep:
            continue
        if directory:
            child = os.open(name, FLAGS, dir_fd=fd)
            try:
                _empty(child)
            finally:
                os.close(child)
            os.rmdir(name, dir_fd=fd)
        else:
            os.unlink(name, dir_fd=fd)


def release(
    workspace, name, token, after_open=None, after_empty=None, after_check=None
):
    location = workspace.rstrip("/") + "/" + name
    parent = os.open(os.path.expanduser(workspace), os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            held = os.open(name, FLAGS, dir_fd=parent)
        except FileNotFoundError:
            return {"owned_path": location, "state": "absent", "token": token}
        except OSError as exc:
            raise Refused("owned path is not a held directory") from exc
        try:
            identity = os.fstat(held)
            if after_open is not None:
                after_open()
            try:
                marker = os.open(OWNER, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=held)
            except OSError as exc:
                raise Refused("owned harness directory changed ownership") from exc
            try:
                content = os.read(marker, 4096)
            finally:
                os.close(marker)
            if content != token.encode():
                raise Refused("owned harness directory changed ownership")
            _empty(held, keep=(OWNER,))
            if after_empty is not None:
                after_empty()
            with os.scandir(held) as entries:
                remaining = sorted(entry.name for entry in entries)
            report = {
                "device": identity.st_dev,
                "inode": identity.st_ino,
                "owned_path": location,
                "remaining": remaining,
                "state": "emptied-retained",
                "token": token,
            }
            # Closing identity check: the shared name must still identify the
            # held inode. Nothing is removed either way.
            try:
                current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                observed = [current.st_dev, current.st_ino]
            except FileNotFoundError:
                observed = None
            if observed != [identity.st_dev, identity.st_ino]:
                report.update(state="refused-substituted", observed_identity=observed)
                raise Refused("owned path was substituted; original emptied", report)
            if after_check is not None:
                after_check()
        finally:
            os.close(held)
    finally:
        os.close(parent)
    return report


if __name__ == "__main__":
    try:
        print(json.dumps(release(*sys.argv[1:4]), sort_keys=True))
    except (Refused, FileNotFoundError) as exc:
        report = getattr(exc, "report", None)
        if report is not None:
            print(json.dumps(report, sort_keys=True))
        print(exc, file=sys.stderr)
        raise SystemExit(5)
"""


# Worker-side check that a reported residue path still identifies the reported
# device/inode (no link following); exit 6 on any difference.
RESIDUE_IDENTITY_CHECK = (
    "import os,sys;"
    "s=os.lstat(os.path.expanduser(sys.argv[1]));"
    "raise SystemExit(0 if [s.st_dev,s.st_ino]==[int(sys.argv[2]),int(sys.argv[3])]"
    " else 6)"
)


def residue_identity_command(residue: dict, *, python: str = "python3") -> str:
    """Verify the retained container identity at its reported path."""

    return " ".join(
        (
            shlex.quote(python),
            "-I",
            "-c",
            shlex.quote(RESIDUE_IDENTITY_CHECK),
            shlex.quote(str(residue["owned_path"])),
            shlex.quote(str(int(residue["device"]))),
            shlex.quote(str(int(residue["inode"]))),
        )
    )


def release_command(owned: str, token: str, *, python: str = "python3") -> str:
    """Empty the owned directory through the descriptor-anchored helper."""

    workspace, separator, name = owned.rstrip("/").rpartition("/")
    if not separator or not name.startswith(OWNED_PREFIX):
        raise OwnershipRefusal("release requires the harness-owned directory")
    return " ".join(
        (
            shlex.quote(python),
            "-I",
            "-c",
            shlex.quote(RELEASE_HELPER),
            shlex.quote(workspace),
            shlex.quote(name),
            shlex.quote(token),
        )
    )


def wheelhouse_target(probe: dict) -> dict[str, str | None]:
    """Translate the worker interpreter into exact pip resolution arguments."""

    version = str(probe["version"])
    if probe.get("implementation") != "cpython":
        raise RuntimeError("SSH worker must provide CPython for the wheelhouse")
    machine = str(probe["machine"])
    platform = None
    libc = probe.get("libc") or ["", ""]
    if str(probe["platform"]).startswith("linux"):
        if libc[0] != "glibc" or not libc[1]:
            raise RuntimeError("Linux SSH worker must report a glibc version")
        major, minor = libc[1].split(".")[:2]
        if major != "2":
            raise RuntimeError("Linux SSH worker reports an unsupported glibc")
        platform = f"manylinux_2_{int(minor)}_{machine}"
    else:
        platform = str(probe["platform"]).replace("-", "_").replace(".", "_")
    digits = version.replace(".", "")
    return {
        "platform": platform,
        "python_version": version,
        "implementation": "cp",
        "abi": f"cp{digits}",
    }


class Worker:
    """Harness-owned SSH helper; lifecycle dispatch still uses the CLI owner."""

    def __init__(self, endpoint: str, log: Path) -> None:
        self.endpoint = endpoint
        self.log = log

    def _record(self, label: str, completed) -> None:
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps(
                    {
                        "step": label,
                        "returncode": completed.returncode,
                        "stdout": completed.stdout[-4000:],
                        "stderr": completed.stderr[-4000:],
                    },
                    sort_keys=True,
                )
                + "\n"
            )

    def run(self, label: str, command: str, *, timeout: int = 600) -> str:
        completed = subprocess.run(
            ("ssh", *SSH_OPTIONS, self.endpoint, command),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        self._record(label, completed)
        if completed.returncode in {3, 4, 5} and label in {"claim", "release"}:
            raise OwnershipRefusal(completed.stderr.strip() or label)
        if completed.returncode != 0:
            raise RuntimeError(f"SSH step {label} failed: {completed.stderr[-2000:]}")
        return completed.stdout

    def upload(self, label: str, local: Path, remote: str) -> None:
        completed = subprocess.run(
            ("scp", "-q", *SSH_OPTIONS, str(local), f"{self.endpoint}:{remote}"),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
            check=False,
        )
        self._record(label, completed)
        if completed.returncode != 0:
            raise RuntimeError(f"SSH upload {label} failed: {completed.stderr}")


def bootstrap_worker(
    worker: Worker,
    owned: str,
    wheel: Path,
    distribution: str,
    staging: Path,
) -> tuple[str, dict]:
    """Install the exact distribution closure inside the owned directory."""

    probe = json.loads(
        worker.run("probe", f"python3 -I -c {shlex.quote(REMOTE_PROBE)}").strip()
    )
    target = wheelhouse_target(probe)
    wheelhouse = staging / "wheelhouse"
    manifest, closure = export_worker_wheelhouse(
        wheel,
        wheelhouse,
        framework_distribution_identity=distribution,
        **target,
    )
    archive = staging / "wheelhouse.tar"
    with tarfile.open(archive, "w") as bundle:
        bundle.add(wheelhouse, arcname="wheelhouse")
    bootstrap = Path(literate_ai.__file__).with_name("remote_worker_bootstrap.py")
    worker.upload("upload-wheelhouse", archive, f"{owned}/wheelhouse.tar")
    worker.upload("upload-bootstrap", bootstrap, f"{owned}/bootstrap.py")
    remote_manifest = f"{owned}/wheelhouse/{manifest.relative_to(wheelhouse)}"
    installed = json.loads(
        worker.run(
            "bootstrap",
            "; ".join(
                (
                    "set -eu",
                    f"cd {shell_path(owned)}",
                    "tar -xf wheelhouse.tar",
                    "python3 -I bootstrap.py --wheelhouse wheelhouse "
                    f"--manifest {shell_path(remote_manifest)} "
                    f"--closure-identity {shlex.quote(closure)} "
                    f"--distribution-identity {shlex.quote(distribution)} "
                    '--install-root "$PWD/runtime"',
                )
            ),
            timeout=1800,
        )
        .strip()
        .splitlines()[-1]
    )
    if (
        not installed.get("ok")
        or installed.get("distribution_identity") != distribution
        or installed.get("dependency_closure_identity") != closure
    ):
        raise RuntimeError("SSH worker bootstrap did not install the exact closure")
    return str(installed["launcher"]), {
        "probe": probe,
        "target": target,
        "dependency_closure_identity": closure,
    }


def derived_catalog(selected, *, workspace: str, launcher: str, path: Path) -> Path:
    """Bind the configured worker to the owned workspace and exact receiver."""

    value = selected.to_dict()
    value.update(workspace=workspace, lifecycle_executable=launcher)
    path.write_text(
        json.dumps(
            {
                "schema": "urn:literate-ai:schema:v1:execution-worker-catalog",
                "workers": [value],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    catalog = load_execution_worker_catalog(path)
    if catalog.worker(selected.worker_id).workspace != workspace:
        raise RuntimeError("derived worker catalog lost the owned workspace")
    return path


def _uri(identity: object) -> str:
    """Render one serialized content identity as its URI, refusing other shapes."""

    if (
        not isinstance(identity, dict)
        or identity.get("algorithm") != "sha256"
        or not isinstance(identity.get("digest"), str)
        or len(identity["digest"]) != 64
    ):
        raise RuntimeError(f"dispatch identity is malformed: {identity!r}")
    return f"sha256:{identity['digest']}"


def require_remote_dispatch(
    result: dict,
    *,
    action: str,
    worker_id: str,
    worker_identity: str,
    expected_source: str,
    expected_artifact: str,
) -> dict:
    """Require one passed dispatch on exactly this worker; return its manifest.

    Every binding is compared with an expectation derived outside the dispatch:
    the worker from the bound catalog, the source from the public plan's pinned
    input closure, and the artifact from an independent compile (build) or the
    exact preceding build (run). Nothing defaults; a missing or different value
    refuses, so a consistently wrong source or a run of another build fails.
    """

    selected = result.get("execution_worker")
    if not isinstance(selected, dict) or (
        selected.get("worker_id"),
        selected.get("worker_identity"),
    ) != (worker_id, worker_identity):
        raise RuntimeError(f"{action} did not run on worker {worker_id!r}")
    dispatch = result.get("dispatch")
    if not isinstance(dispatch, dict):
        raise RuntimeError(f"{action} omitted its worker dispatch")
    manifest = dispatch.get("evidence_manifest")
    reference = dispatch.get("artifact_reference")
    if (
        dispatch.get("status") != "passed"
        or dispatch.get("exit_status") != 0
        or _uri(dispatch.get("worker_identity")) != worker_identity
        or not isinstance(manifest, dict)
        or manifest.get("action") != action
        or manifest.get("outcome") != "passed"
        or _uri(manifest.get("worker_identity")) != worker_identity
        or _uri(manifest.get("request_identity"))
        != _uri(dispatch.get("request_identity"))
    ):
        raise RuntimeError(f"{action} dispatch is not one passed worker result")
    if _uri(manifest.get("source_identity")) != expected_source:
        raise RuntimeError(f"{action} evidence binds a different source")
    if (
        result.get("artifact_identity") != expected_artifact
        or _uri(manifest.get("artifact_identity")) != expected_artifact
        or not isinstance(reference, dict)
        or _uri(reference.get("identity")) != expected_artifact
    ):
        raise RuntimeError(f"{action} evidence binds a different artifact")
    return manifest


def planned_source_identity(project: Path, component: str) -> str:
    """Derive the request source (pinned input closure) through public plan.

    ``plan`` resolves inputs without invoking a coding CLI; it only requires a
    supported CLI name. This identity is the pinned specification/Flavor input
    closure, which intentionally differs from the transport tree identity that
    the worker materialization probe checks separately.
    """

    completed = subprocess.run(
        (sys.executable, "-I", "-m", "literate_ai.cli", "--json", "plan", component),
        cwd=project,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "CODING_CLI": "codex"},
        timeout=300,
        check=False,
    )
    result = json.loads(completed.stdout or completed.stderr)
    if completed.returncode != 0 or not result.get("ok"):
        raise RuntimeError(f"public plan failed: {result}")
    identity = result["result"]["input_closure"]["identity"]
    if not isinstance(identity, str) or not identity.startswith("sha256:"):
        raise RuntimeError("public plan omitted its input closure identity")
    return identity


def expected_run_output(source: Path, payload: str) -> object:
    """Independently run the retained program on the controller interpreter."""

    completed = subprocess.run(
        (sys.executable, "-I", "main.py", payload),
        cwd=source,
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        check=True,
    )
    return json.loads(completed.stdout)


def evidence_blob(object_root: Path, identity: str) -> bytes:
    """Read imported artifact bytes and verify their digest independently."""

    digest = identity.removeprefix("sha256:")
    path = object_root / "remote-evidence-cas/blobs/sha256" / digest[:2] / digest
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != digest:
        raise RuntimeError("imported worker artifact bytes differ from identity")
    return content


WORKER_COMPILE = (
    "import hashlib,py_compile,sys;"
    "py_compile.compile(sys.argv[1],cfile=sys.argv[2],dfile='main.py',doraise=True,"
    "invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH);"
    "print(hashlib.sha256(open(sys.argv[2],'rb').read()).hexdigest())"
)
WORKER_MATERIALIZE = (
    "import json,os,sys;from pathlib import Path;"
    "from literate_ai.remote_source_guard import extract_source_archive;"
    "d=Path(sys.argv[2]);i=extract_source_archive(Path(sys.argv[1]),d,sys.argv[3]);"
    "print(json.dumps({'identity':i,'paths':sorted(p.relative_to(d).as_posix() "
    "for p in d.rglob('*') if p.is_file())}))"
)


def worker_compiled_digest(worker, owned: str, source: Path, label: str) -> str:
    """Compile one retained revision on the worker with its receiver PATH."""

    remote = f"{owned}/oracle-{label}"
    worker.run("oracle-directory", f"mkdir -- {shell_path(remote)}")
    worker.upload(f"oracle-{label}", source / "main.py", f"{remote}/main.py")
    return worker.run(
        f"oracle-compile-{label}",
        "; ".join(
            (
                "set -eu",
                f'PATH="{POSIX_REMOTE_TOOL_PATH_PREFIX}:$PATH"',
                f"cd {shell_path(remote)}",
                f"python3 -I -c {shlex.quote(WORKER_COMPILE)} main.py expected.pyc",
            )
        ),
    ).strip()


def worker_materialized_tree(
    worker, owned: str, runtime_python: str, project: Path, label: str
) -> dict:
    """Materialize the accepted-only projection on the worker and list it."""

    from literate_ai.adapters.source_materialization import capture_source_archive
    from literate_ai.contracts import LifecycleDispatchAction
    from tests.support.fixtures_test_remote_execution import request

    with tempfile.TemporaryDirectory(prefix="materialize-") as staging:
        captured = capture_source_archive(
            project,
            replace(request(LifecycleDispatchAction.BUILD), accepted_source_only=True),
            directory=Path(staging),
        )
        expected = captured.materialization.source_tree_identity.uri
        remote = f"{owned}/materialized-{label}"
        worker.upload(f"materialize-{label}", captured.path, f"{remote}.tar.gz")
    observed = json.loads(
        worker.run(
            f"materialize-{label}",
            f"{shlex.quote(runtime_python)} -I -c {shlex.quote(WORKER_MATERIALIZE)} "
            f"{shell_path(remote + '.tar.gz')} {shell_path(remote)} "
            f"{shlex.quote(expected)}",
        ).strip()
    )
    if observed["identity"] != expected:
        raise RuntimeError("worker materialized a different source tree")
    return observed


def scenario(
    root: Path,
    *,
    declared: bool,
    helpers: dict,
    author_fixture,
    worker_id: str,
    worker_identity: str,
    catalog: Path,
    worker,
    owned: str,
    runtime_python: str,
) -> dict:
    """Admit locally, then build and run each exact revision on the SSH worker."""

    from literate_ai.adapters.artifact_exports import load_artifact_export

    invoke, inventory = helpers["invoke"], helpers["inventory"]
    project, store, context, cache = helpers["initialize"](root, declared=declared)
    component = (
        context.framework_path(helpers["COMPONENT"])
        .relative_to(context.root)
        .as_posix()
    )
    ignored = context.framework_path(helpers["DECLARED_CACHE"])
    if declared:
        # Git ignores the declared cache and an unrelated operator directory;
        # only the declared cache may cross the authenticated projection.
        subprocess.run(("git", "init", "-q", str(project)), check=True)
        (project / ".gitignore").write_text(
            f"{ignored.relative_to(project).as_posix()}/\nprivate-ignored/\n",
            encoding="utf-8",
        )
        private = project / "private-ignored"
        private.mkdir()
        (private / "operator.txt").write_text("not transport input", encoding="utf-8")
    source = root / "retained"
    author_fixture(project, source, component_path=component)
    identities: list[str] = []
    revisions: list[Path] = []
    previous: dict[str, str] = {}
    for revision in range(2):
        if revision:
            with (source / "main.py").open("a", encoding="utf-8") as stream:
                stream.write("\n# independently admitted second retained revision\n")
        snapshot = root / f"revision-{revision}"
        shutil.copytree(source, snapshot)
        revisions.append(snapshot)
        published = helpers["admit"](project, component, source)
        if published[0] in identities:
            raise RuntimeError("admission repeated a publication")
        identities.extend(published)
        current = inventory(cache)
        if not current or any(current.get(k) != v for k, v in previous.items()):
            raise RuntimeError("successive admission changed historical cache bytes")
        previous = current
    remote = ("--worker", worker_id, "--worker-config", str(catalog))
    receipt = project / store.read().definition.test_receipt
    committed = receipt.read_bytes()
    refusals = {
        "ambiguous": invoke(
            project,
            "build",
            component,
            "--from-accepted-source",
            *remote,
            error="execution.accepted_source_provider_ambiguous",
        )["error"]["code"],
        "absent": invoke(
            project,
            "build",
            component,
            "--from-accepted-source",
            "--source-cache-entry",
            "sha256:" + "0" * 64,
            *remote,
            error="source-cache.entry-not-found",
        )["error"]["code"],
    }
    if receipt.read_bytes() != committed:
        raise RuntimeError("refused SSH continuation changed the receipt")
    # The worker extracts the same accepted-only projection with the installed
    # receiver guard; its tree must hold the declared store and omit the
    # unrelated Git-ignored operator input.
    tree = worker_materialized_tree(
        worker, owned, runtime_python, project, "declared" if declared else "default"
    )
    prefix = "literate-ai/"
    if declared and (
        not any(
            path.startswith(prefix + ignored.relative_to(project).as_posix() + "/")
            for path in tree["paths"]
        )
        or any("private-ignored" in path for path in tree["paths"])
    ):
        raise RuntimeError("worker tree does not match the declared projection")
    payload = helpers["run_payload"](project, component)
    expected_source = planned_source_identity(project, component)
    builds = []
    object_root = Path(os.environ["OBJ_DIR"])
    for index in (1, 0):
        # The independent oracle exists before the build it judges.
        oracle = worker_compiled_digest(
            worker,
            owned,
            revisions[index],
            f"{'declared' if declared else 'default'}-{index}",
        )
        built = invoke(
            project,
            "build",
            component,
            "--from-accepted-source",
            "--source-cache-entry",
            identities[index],
            *remote,
        )["result"]
        if built.get("passed") is not True:
            raise RuntimeError(f"SSH accepted-source build failed: {built}")
        manifest = require_remote_dispatch(
            built,
            action="build",
            worker_id=worker_id,
            worker_identity=worker_identity,
            expected_source=expected_source,
            expected_artifact="sha256:" + oracle,
        )
        export = load_artifact_export(project, component)
        if (
            tuple(item.uri for item in export.source_cache_entry_identities)
            != (identities[index],)
            or not export.accepted_source_only
            or export.worker_id != worker_id
        ):
            raise RuntimeError("remote export does not bind the exact cache entry")
        artifact = evidence_blob(object_root, built["artifact_identity"])
        if hashlib.sha256(artifact).hexdigest() != oracle:
            raise RuntimeError("worker artifact differs from independent compile")
        ran = invoke(project, "run", component, payload, *remote)["result"]
        # The run must execute exactly the artifact of the preceding build.
        require_remote_dispatch(
            ran,
            action="run",
            worker_id=worker_id,
            worker_identity=worker_identity,
            expected_source=expected_source,
            expected_artifact=built["artifact_identity"],
        )
        expected = expected_run_output(revisions[index], payload)
        if ran.get("exit_status") != 0 or json.loads(ran["stdout"]) != expected:
            raise RuntimeError("remote public run differs from independent output")
        builds.append(
            {
                "entry": identities[index],
                "artifact_identity": built["artifact_identity"],
                "worker_compiled_sha256": oracle,
                "source_identity": _uri(manifest["source_identity"]),
                "run_output": expected,
            }
        )
        if inventory(cache) != previous:
            raise RuntimeError("SSH materialization changed controller cache bytes")
    if declared and not (project / "private-ignored/operator.txt").is_file():
        raise RuntimeError("SSH materialization changed unrelated operator files")
    return {
        "admissions": len(identities),
        "remote_builds": builds,
        "worker_tree": {
            "identity": tree["identity"],
            "files": len(tree["paths"]),
            "ignored_input_absent": True,
        },
        "refusals": refusals,
        "controller_cache_unchanged": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("distribution")
    parser.add_argument("wheel", type=Path)
    parser.add_argument("--worker", required=True)
    parser.add_argument(
        "--worker-config",
        type=Path,
        help="private worker catalog (default: the declared user worker catalog)",
    )
    parser.add_argument(
        "--scenario",
        action="append",
        choices=("default", "project-relative"),
        help="select a diagnostic subset (default: both)",
    )
    parser.add_argument(
        "--keep-remote",
        action="store_true",
        help="retain the owned worker directory for inspection",
    )
    args = parser.parse_args(argv)
    repository = Path(__file__).resolve().parents[1]
    if Path(literate_ai.__file__).resolve().is_relative_to(repository):
        raise RuntimeError("SSH materialization imported the source checkout")
    observed = observe_installed_framework_distribution()
    if observed.identity.uri != args.distribution:
        raise RuntimeError("installed distribution differs from the expected wheel")
    # The declared user-path owner selects the catalog; LITAI_WORKER_CONFIG or
    # an explicit path overrides it exactly as `litai build --worker` does.
    selected = load_execution_worker_catalog(
        resolve_worker_config_path(explicit=args.worker_config)
    ).worker(args.worker)
    family = selected.requirements.os_family
    if (
        selected.kind is not ExecutionWorkerKind.SSH
        or selected.workspace is None
        or family not in POSIX_FAMILIES
    ):
        raise RuntimeError("SSH materialization requires a configured POSIX worker")
    helpers = runpy.run_path(
        str(Path(__file__).with_name("installed_cache_continuation_smoke.py"))
    )
    sys.path.insert(0, str(repository))
    try:
        from tests.support.fixtures_retained_native import (
            author_retained_native_fixture,
        )
    finally:
        del sys.path[0]
    root = args.root.resolve()
    root.mkdir()
    log = root / "ssh-steps.jsonl"
    token = uuid.uuid4().hex
    name = f"{OWNED_PREFIX}{token[:12]}"
    owned = remote_owned_path(selected.workspace, name)
    worker = Worker(selected.endpoint, log)
    claimed = False
    residue: dict[str, object] | None = None
    results: dict[str, object] = {}
    try:
        physical = worker.run(
            "claim", claim_command(selected.workspace, owned, token)
        ).strip()
        claimed = True
        with tempfile.TemporaryDirectory(dir=root, prefix="stage-") as staging:
            launcher, bootstrap = bootstrap_worker(
                worker, owned, args.wheel, args.distribution, Path(staging)
            )
        catalog = derived_catalog(
            selected,
            workspace=f"{physical}/ws",
            launcher=launcher,
            path=root / "workers.json",
        )
        bound = load_execution_worker_catalog(catalog).worker(selected.worker_id)
        for scenario_name in args.scenario or ("default", "project-relative"):
            results[scenario_name] = scenario(
                root / scenario_name,
                declared=scenario_name == "project-relative",
                helpers=helpers,
                author_fixture=author_retained_native_fixture,
                worker_id=selected.worker_id,
                worker_identity=bound.identity.uri,
                catalog=catalog,
                worker=worker,
                owned=physical,
                runtime_python=str(PurePosixPath(launcher).with_name("python")),
            )
    finally:
        if claimed and not args.keep_remote:
            residue = json.loads(
                worker.run("release", release_command(owned, token)).strip()
            )
            if residue.get("state") != "emptied-retained" or residue.get(
                "remaining"
            ) != [".litai-harness-owner"]:
                raise RuntimeError(f"owned worker container was not emptied: {residue}")
            # Verify, do not merely record, the reported residue identity.
            worker.run("residue-identity", residue_identity_command(residue))
    if observe_installed_framework_distribution().identity != observed.identity:
        raise RuntimeError("SSH materialization changed the framework distribution")
    print(
        json.dumps(
            {
                "distribution": observed.identity.uri,
                "worker_id": selected.worker_id,
                "os_family": family,
                "owned_directory": owned,
                # remote_tree_retained: --keep-remote skipped release, so the
                # whole owned tree (runtime, wheelhouse, workspace) remains.
                "remote_tree_retained": bool(args.keep_remote),
                # remote_residue: after release, the emptied marker-only
                # ownership container (path, token, verified device/inode)
                # that a later reviewed cleanup removes; null when the tree
                # was retained.
                "remote_residue": residue,
                "bootstrap": bootstrap,
                "scenarios": results,
                "controller_platform": sys.platform,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
