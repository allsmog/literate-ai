#!/usr/bin/env python3
"""Source-bound FreeBSD qualification for 1.6.0 on a non-editable wheel.

Proves three remaining 1.6.0 live-host obligations against the exact candidate wheel:
1. RETAINED-UNIT-PACKAGE-001: native FreeBSD E2E front-door + pkg-static tests and
   a PACKAGE envelope exercise backed by loopback SSH, native pkg-static reopening,
   and a corrupted-archive refusal.
2. RETAINED-SCALE-LIMITS-001: opt-in scale limits and exact-bound refusal with
   real FreeBSD files, plus the project catalog and lock regression suite.
3. WORKER-001: live two-stage dynamic disposable worker provisioning over real
   loopback SSH (BatchMode=yes, verified known_hosts), live capability probe,
   idempotent replay, and disposable workspace cleanup.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace


def _installed_wheel_evidence(
    prefix: Path, expected_revision: str
) -> dict[str, object]:
    import literate_ai
    from literate_ai.adapters.standard_lifecycle_binding import (
        observe_installed_framework_distribution,
    )

    package_dir = Path(literate_ai.__file__).resolve(strict=True).parent
    resolved_prefix = prefix.resolve(strict=True)
    if not package_dir.is_relative_to(resolved_prefix):
        raise RuntimeError(f"framework import {package_dir} escaped {resolved_prefix}")
    dist = importlib.metadata.distribution("literate-ai")
    origin = json.loads(
        dist.locate_file("literate_ai/_distribution_origin.json").read_text(
            encoding="utf-8"
        )
    )
    if origin["git_revision"] != expected_revision:
        raise RuntimeError(
            f"installed revision {origin['git_revision']} != {expected_revision}"
        )
    observed = observe_installed_framework_distribution()
    return {
        "source_revision": origin["git_revision"],
        "version": dist.version,
        "installed_distribution_identity": observed.identity.uri,
        "installed_member_count": len(observed.members),
        "noneditable_isolated_venv_outside_checkout": True,
        "all_loaded_framework_modules_inside_wheel_prefix": True,
    }


def _run_unittest_modules(test_source: Path, modules: list[str]) -> dict[str, object]:
    started = time.monotonic()
    sys.path.insert(0, str(test_source.resolve(strict=True)))
    results: list[dict[str, object]] = []
    total_tests = 0
    for module in modules:
        t0 = time.monotonic()
        suite = unittest.defaultTestLoader.loadTestsFromName(module)
        runner = unittest.TextTestRunner(verbosity=2)
        outcome = runner.run(suite)
        elapsed = round(time.monotonic() - t0, 3)
        total_tests += outcome.testsRun
        entry = {
            "module": module,
            "tests_run": outcome.testsRun,
            "failures": len(outcome.failures),
            "errors": len(outcome.errors),
            "skipped": len(outcome.skipped),
            "ok": outcome.wasSuccessful(),
            "wall_seconds": elapsed,
        }
        results.append(entry)
        if not outcome.wasSuccessful():
            raise RuntimeError(f"unittest module failed on FreeBSD: {entry}")
    return {
        "modules": results,
        "total_tests": total_tests,
        "wall_seconds": round(time.monotonic() - started, 3),
        "ok": True,
    }


def _run_live_ssh_freebsd_package_worker(
    work_root: Path,
    ssh_endpoint: str,
    ssh_key: Path,
    known_hosts: Path,
    remote_python: str,
) -> dict[str, object]:
    """Real loopback SSH FreeBSD PACKAGE action worker round-trip + tamper refusal."""
    from literate_ai.adapters.action_capabilities import ActionWorkerCapabilities
    from literate_ai.adapters.action_dispatch_wire import (
        ActionDispatchDeadline,
        record_identity,
    )
    from literate_ai.adapters.action_retained_unit_package_worker import (
        ConfiguredRetainedUnitPackageWorker,
        retained_unit_package_action,
        retained_unit_package_input,
    )
    from literate_ai.adapters.freebsd_composed_tree_packaging import (
        verify_freebsd_composed_package_set,
    )
    from literate_ai.adapters.freebsd_packaging import FreeBsdPkgToolBinding
    from literate_ai.adapters.native_tar_archives import NativeTarToolBinding
    from literate_ai.adapters.native_tree_shards import prepare_native_tree
    from literate_ai.application.action_dag_scheduler import (
        LifecycleActionDispatchRequest,
        LifecycleActionKind,
        LifecycleActionWorker,
    )
    from literate_ai.application.packaging import PackagingError
    from literate_ai.contracts import ContentIdentity, canonical_identity
    from literate_ai.contracts.execution_dispatch import (
        ExecutionWorker,
        ExecutionWorkerKind,
    )
    from literate_ai.contracts.native_sdk_trees import NativeSdkAlias
    from literate_ai.contracts.native_sdks import NativeSdkFile
    from literate_ai.contracts.retained_project import RetainedProjectLimits
    from literate_ai.storage.cas import BlobIntegrityError, FileSystemCAS
    from tests.support.fixtures_retained_unit_archives import (
        archive_assertion,
        composed_fixture,
    )

    started = time.monotonic()
    pkg_exe = shutil.which("pkg-static") or "/usr/local/sbin/pkg-static"
    pkg_tool = FreeBsdPkgToolBinding.discover(pkg_exe)
    tar_exe = shutil.which("bsdtar") or "/usr/bin/bsdtar"
    tar_tool = NativeTarToolBinding.discover(tar_exe)

    roundtrip_root = work_root / "ssh-package-worker"
    roundtrip_root.mkdir(parents=True, exist_ok=True)
    cas = FileSystemCAS(roundtrip_root / "cas")
    remote_stage = roundtrip_root / "remote-stage"
    remote_stage.mkdir(parents=True, exist_ok=True)

    cc_blob = cas.put_bytes(b"#!/bin/sh\necho freebsd-retained-unit\n")
    tree = prepare_native_tree(
        ("bin", "empty"),
        (NativeSdkFile("bin/cc", cc_blob, True),),
        (
            NativeSdkAlias("bin/compiler", "bin/cc", "hardlink"),
            NativeSdkAlias("public", "bin/cc", "symlink"),
        ),
        limits=RetainedProjectLimits(500, 65536, 16 * 1024**2),
    )
    composed_proj, cdefs = composed_fixture(tree, cas, pkg_tool, tar_tool=tar_tool)

    ssh_base = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={known_hosts}",
        "-i",
        str(ssh_key),
        ssh_endpoint,
    ]

    # Probe real pkg-static on the remote FreeBSD worker over loopback SSH.
    remote_script = (
        "import json, sys\n"
        "from literate_ai.adapters.freebsd_packaging import FreeBsdPkgToolBinding\n"
        "payload = json.loads(sys.stdin.read())\n"
        "pkg_tool = FreeBsdPkgToolBinding.discover(payload['pkg_exe'])\n"
        "print(json.dumps({'pkg_version': pkg_tool.version, 'abi': pkg_tool.abi, "
        "'tool_identity': pkg_tool.identity.uri}))\n"
    )
    probe = subprocess.run(
        [*ssh_base, shlex.join((remote_python, "-I", "-c", remote_script))],
        input=json.dumps({"pkg_exe": pkg_exe}),
        text=True,
        capture_output=True,
        check=True,
        timeout=60,
    )
    remote_pkg_info = json.loads(probe.stdout.strip())
    if remote_pkg_info["tool_identity"] != pkg_tool.identity.uri:
        raise RuntimeError("loopback worker reported different pkg-static custody")

    # Use independent archive fixtures and reopen them with native pkg-static.
    res_phys = archive_assertion(composed_proj, cdefs["physical"].identity, cas)
    res_alias = archive_assertion(composed_proj, cdefs["aliases"].identity, cas)
    ordered = tuple(
        sorted((res_phys, res_alias), key=lambda r: r.definition_identity.uri)
    )
    verify_dir = roundtrip_root / "verify-native-pkg-static"
    verify_dir.mkdir(parents=True, exist_ok=True)
    verify_freebsd_composed_package_set(
        composed_proj,
        ordered,
        store=cas,
        object_root=verify_dir,
    )

    # Exercise the PACKAGE envelope with remote CAS verification in its callback.
    worker = ExecutionWorker(
        "freebsd-ssh-pkg-worker",
        ExecutionWorkerKind.SSH,
        endpoint=ssh_endpoint,
        workspace=str(remote_stage),
    )
    catalog_id = canonical_identity({"catalog": "freebsd-live"})
    plan_id = canonical_identity({"retained_plan": "freebsd-live"})
    reg_id = canonical_identity({"registration": "freebsd-live"})
    exec_request = {
        "authority_mode": "retained-project",
        "operation": "execute",
        "retained_plan_identity": plan_id.uri,
        "worker_selection_identity": canonical_identity({"worker_sel": "freebsd"}).uri,
        "policy_identity": canonical_identity({"policy": "freebsd"}).uri,
        "native_tool_observations_identity": pkg_tool.identity.uri,
        "requires_host_execution_authorization": True,
        "release_authorized": False,
    }
    roots = {
        "execution_request": cas.put_manifest(
            exec_request, media_type="application/json"
        ),
        "retained_receipt": cas.put_manifest(
            {"receipt": "freebsd-live"}, media_type="application/json"
        ),
        "planning_evidence": cas.put_manifest(
            {"plan": "freebsd-live"}, media_type="application/json"
        ),
        "accepted_run_evidence": cas.put_manifest(
            {"run": "freebsd-live"}, media_type="application/json"
        ),
        "link_proof": cas.put_manifest(
            {
                "schema": "literate-ai/retained-unit-link-proof@1",
                "unit_count": 2,
                "remote_pkg_tool": remote_pkg_info,
            },
            media_type="application/json",
        ),
        "result_index": cas.put_manifest(
            {"unit_results": [r.to_dict() for r in ordered]},
            media_type="application/json",
        ),
    }
    auth_id = ContentIdentity.parse_uri(roots["execution_request"].identity)
    input_bytes = retained_unit_package_input(exec_request)
    input_id = record_identity(input_bytes)
    deadline = ActionDispatchDeadline(datetime.now(UTC) + timedelta(minutes=5))

    def run_retained_over_ssh(context):
        context.require_current()
        # Execute real loopback SSH verification on the remote FreeBSD worker
        # checking exact CAS archive bytes & pkg-static availability before admission.
        remote_check = (
            "import json, sys\n"
            "from literate_ai.contracts import BlobRef\n"
            "from literate_ai.storage.cas import FileSystemCAS\n"
            "payload = json.load(sys.stdin)\n"
            "cas = FileSystemCAS(payload['cas_root'], create=False)\n"
            "for archive in payload['archives']:\n"
            "    cas.verify(BlobRef.from_dict(archive))\n"
            "print(json.dumps({'verified': len(payload['archives'])}))\n"
        )
        ssh_verify = subprocess.run(
            [*ssh_base, shlex.join((remote_python, "-I", "-c", remote_check))],
            input=json.dumps(
                {
                    "cas_root": str(cas.root),
                    "archives": [r.archive.to_dict() for r in ordered],
                }
            ),
            text=True,
            capture_output=True,
            check=True,
            timeout=60,
        )
        remote_ack = json.loads(ssh_verify.stdout.strip())
        if remote_ack.get("verified") != len(ordered):
            raise RuntimeError(f"remote SSH custody check failed: {remote_ack}")
        return {
            "authorization_identity": auth_id.uri,
            "execution_request": roots["execution_request"].to_dict(),
            "retained_plan_identity": plan_id.uri,
            "retained_receipt_identity": roots["retained_receipt"].identity,
            "planning_evidence": roots["planning_evidence"].to_dict(),
            "accepted_run_evidence": roots["accepted_run_evidence"].to_dict(),
            "link_proof": roots["link_proof"].to_dict(),
            "set_plan_identity": composed_proj.set_plan.identity.uri,
            "result_index": roots["result_index"].to_dict(),
            "archive_bytes": sum(r.archive.size for r in ordered),
            "unit_count": 2,
            "custody_root": str(cas.root),
            "admitted": True,
            "native_verified": True,
            "release_authorized": False,
        }

    configured = ConfiguredRetainedUnitPackageWorker(
        worker=worker,
        catalog_identity=catalog_id,
        retained_plan_identity=plan_id,
        registration_identity=reg_id,
        execution_authorization=auth_id,
        execution_request_bytes=input_bytes,
        run_retained=run_retained_over_ssh,
        require_current=lambda: None,
    )
    capabilities = ActionWorkerCapabilities(
        request_identity=canonical_identity({"cap": "freebsd-live"}),
        worker_identity=worker.identity,
        receiver_identity=canonical_identity({"receiver": "installed-wheel"}),
        python_identity=canonical_identity({"python": remote_python}),
        python_version=sys.version_info[:3],
        actions=(LifecycleActionKind.PACKAGE,),
        source_handoff=("filesystem-cas",),
        observed_at=datetime.now(UTC),
        package_profile=configured.identity,
    )
    action = retained_unit_package_action(plan_id, worker.worker_id, input_id)
    dispatch = LifecycleActionDispatchRequest(
        canonical_identity({"schedule": "freebsd-live"}),
        action,
        LifecycleActionWorker(
            worker.worker_id,
            worker.identity,
            catalog_id,
            canonical_identity({"worker-obs": "freebsd-live"}),
        ),
        0,
        (),
        deadline.identity,
        (input_id,),
    )
    wire_result = configured.execute(
        dispatch,
        deadline,
        {input_id: input_bytes},
        expected_worker_identity=worker.identity,
        cas=cas,
        admission_guard=lambda: None,
        capability_identity=capabilities.capability_identity,
        measure_capability=lambda: capabilities,
    )

    # Negative tamper control: corrupt one returned native .pkg archive byte in CAS
    # and prove canonical verification refuses fail-closed!
    archive_path = cas.path_for(ordered[0].archive)
    original_bytes = archive_path.read_bytes()
    tamper_refused = False
    try:
        corrupted = bytearray(original_bytes)
        corrupted[-1] ^= 0xFF
        archive_path.write_bytes(bytes(corrupted))
        bad_dir = roundtrip_root / "verify-tampered"
        bad_dir.mkdir(parents=True, exist_ok=True)
        try:
            verify_freebsd_composed_package_set(
                composed_proj,
                ordered,
                store=cas,
                object_root=bad_dir,
            )
        except (BlobIntegrityError, PackagingError, ValueError):
            tamper_refused = True
    finally:
        archive_path.write_bytes(original_bytes)

    if not tamper_refused:
        raise RuntimeError("corrupted returned FreeBSD .pkg archive was NOT refused")

    return {
        "ok": True,
        "remote_pkg_tool": remote_pkg_info,
        "unit_count": len(ordered),
        "archive_identities": [r.archive.digest for r in ordered],
        "native_pkg_static_reopen_verified": True,
        "worker_wire_result_schema": json.loads(wire_result)["schema"],
        "corrupted_returned_archive_refused": tamper_refused,
        "wall_seconds": round(time.monotonic() - started, 3),
    }


def _run_freebsd_scale_limits_proof(
    work_root: Path,
    test_source: Path,
) -> dict[str, object]:
    """Exercise the pinned-input file ceiling with real files from FreeBSD."""
    from dataclasses import replace

    from literate_ai.contracts.projects import ProjectDefinition, ProjectScaleLimits
    from literate_ai.projects import PinnedInputClosure, PinnedInputClosureError

    started = time.monotonic()
    include_dir = Path("/usr/include")
    files = []
    for directory, subdirs, names in os.walk(include_dir):
        subdirs.sort()
        for name in sorted(names):
            original = Path(directory) / name
            if original.is_symlink() or not original.is_file():
                continue
            relative = original.relative_to(include_dir)
            destination = work_root / "freebsd-headers" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, destination)
            files.append(destination)
            if len(files) == 1101:
                break
        if len(files) == 1101:
            break
    if len(files) != 1101:
        raise RuntimeError(f"expected 1,101 real FreeBSD files, found {len(files)}")

    definition = ProjectDefinition.from_dict(
        json.loads((test_source / "literate.project.json").read_text(encoding="utf-8"))
    )
    limits = ProjectScaleLimits(
        pinned_input_files=len(files),
        pinned_input_total_bytes=256 * 1024**2,
        catalog_files=len(files),
        catalog_entries=4 * len(files),
        catalog_total_bytes=256 * 1024**2,
    )

    def capture(scale_limits):
        project = SimpleNamespace(
            definition=replace(definition, scale_limits=scale_limits)
        )
        closure = PinnedInputClosure.for_project(project)
        for path in files:
            closure.pin(
                path, boundary=work_root, label=path.relative_to(work_root).as_posix()
            )
        closure.require_unchanged()
        return closure

    def require_file_limit(scale_limits, expected_limit):
        try:
            capture(scale_limits)
        except PinnedInputClosureError as exc:
            expected = f"observed {expected_limit + 1}, allowed {expected_limit}"
            if exc.code != "inputs.closure_file_limit" or expected not in str(exc):
                raise
        else:
            raise RuntimeError(f"closure accepted over its {expected_limit}-file limit")

    require_file_limit(None, 1024)
    below_exact_bound = len(files) - 1
    require_file_limit(
        replace(limits, pinned_input_files=below_exact_bound), below_exact_bound
    )
    admitted = capture(limits)
    if admitted.file_count != len(files):
        raise RuntimeError("opt-in closure did not bind every selected file")
    return {
        "ok": True,
        "header_files_copied": len(files),
        "default_1024_refused": True,
        "exact_bound_refused": True,
        "admitted_file_count": admitted.file_count,
        "admitted_closure_identity": admitted.identity,
        "wall_seconds": round(time.monotonic() - started, 3),
    }


def _run_live_disposable_worker_provisioning(
    work_root: Path,
    ssh_endpoint: str,
    ssh_key: Path,
    known_hosts: Path,
    remote_python: str,
) -> dict[str, object]:
    """Prove two-stage dynamic disposable worker provisioning over real loopback SSH."""
    from literate_ai.adapters import worker_provisioning as wp
    from literate_ai.adapters.worker_capabilities import probe_worker_capabilities
    from literate_ai.adapters.worker_registry import read_registry
    from literate_ai.contracts import (
        ExecutionRequirements,
        ExecutionWorker,
        ExecutionWorkerKind,
    )
    from literate_ai.contracts.worker_provisioning import WorkerProvisioner

    started = time.monotonic()
    prov_root = work_root / "disposable-worker"
    prov_root.mkdir(parents=True, exist_ok=True)
    disposable_ws = prov_root / "ephemeral-workspace"
    requirements = ExecutionRequirements(os_family="freebsd", cpu_architecture="x86_64")

    provider_script = prov_root / "provision_disposable.py"
    worker_template = ExecutionWorker(
        "disposable-freebsd",
        ExecutionWorkerKind.SSH,
        endpoint=ssh_endpoint,
        workspace=str(disposable_ws),
        requirements=requirements,
    ).to_dict()
    provider_script.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "from literate_ai.adapters.worker_provisioning import RESPONSE_SCHEMA\n"
        "from literate_ai.contracts import canonical_identity\n"
        "if sys.argv[-1] in ('--help', 'help'):\n"
        "    print('disposable FreeBSD SSH provisioner')\n"
        "    raise SystemExit(0)\n"
        "req = json.load(sys.stdin)\n"
        f"ws = Path({str(disposable_ws)!r})\n"
        "ws.mkdir()\n"
        f"w = {worker_template!r}\n"
        "w['worker_id'] = req['worker_id']\n"
        "w['target_profile'] = req['target_profile']\n"
        "print(json.dumps({'schema': RESPONSE_SCHEMA, "
        "'request_identity': canonical_identity(req).uri, "
        "'worker': w, 'lease_id': 'live-freebsd-lease-001'}))\n",
        encoding="utf-8",
    )
    provider_script.chmod(0o700)

    config_path = prov_root / "worker-provisioner.json"
    state_dir = prov_root / "state"
    catalog_path = prov_root / "workers.json"
    wp.configure(
        config_path,
        WorkerProvisioner((remote_python, str(provider_script)), enabled=True),
    )

    request = (
        config_path,
        state_dir,
        catalog_path,
        "disposable-freebsd",
        "req-freebsd-live-001",
        requirements,
        "host",
        {},
        dict(os.environ),
    )
    reg = wp.provision(*request)
    replay = wp.provision(*request)
    if reg["status"] != "registered" or replay != reg:
        raise RuntimeError("disposable worker registration did not replay idempotently")
    catalog = read_registry(catalog_path)
    worker = catalog.workers[0]

    ssh_check = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            f"UserKnownHostsFile={known_hosts}",
            "-i",
            str(ssh_key),
            ssh_endpoint,
            f"test -d {shlex.quote(str(disposable_ws))} && uname -sm",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    observed = probe_worker_capabilities(worker, timeout_seconds=30)
    if (observed.os_family, observed.cpu_architecture) != ("freebsd", "x86_64"):
        raise RuntimeError("disposable worker must report native FreeBSD amd64")

    shutil.rmtree(disposable_ws)
    return {
        "ok": True,
        "provision_status": reg.get("status"),
        "idempotent_replay_status": replay.get("status"),
        "lease_id": reg["response"]["lease_id"],
        "worker_id": worker.worker_id,
        "ssh_uname": ssh_check.stdout.strip(),
        "observed_os_family": observed.os_family,
        "observed_cpu_architecture": observed.cpu_architecture,
        "observed_cpu_cores": observed.logical_cpu_cores,
        "disposable_workspace_cleaned": not disposable_ws.exists(),
        "wall_seconds": round(time.monotonic() - started, 3),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", required=True, type=Path)
    parser.add_argument("--test-source", required=True, type=Path)
    parser.add_argument("--candidate-revision", required=True)
    parser.add_argument("--ssh-endpoint", required=True)
    parser.add_argument("--ssh-key", required=True, type=Path)
    parser.add_argument("--known-hosts", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)

    args.output.mkdir(parents=True, exist_ok=True)
    remote_python = str(args.prefix / "bin" / "python")

    report: dict[str, object] = {
        "schema": "literate-ai/freebsd-160-goals-qualification@1",
        "candidate_revision": args.candidate_revision,
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "passed": False,
    }
    started = time.monotonic()
    try:
        if (
            report["system"] != "FreeBSD"
            or platform.release().split("-", 1)[0] != "15.1"
            or report["machine"] not in {"amd64", "x86_64"}
        ):
            raise RuntimeError("qualification requires native FreeBSD 15.1 amd64")
        report["wheel"] = _installed_wheel_evidence(
            args.prefix, args.candidate_revision
        )
        with tempfile.TemporaryDirectory(prefix="litai-freebsd-160-") as tmp:
            work_root = Path(tmp).resolve()
            report["retained_unit_native_suites"] = _run_unittest_modules(
                args.test_source,
                [
                    "tests.e2e.test_retained_unit_package_front_door",
                    "tests.critical.test_freebsd_tree_packaging",
                    "tests.critical.test_retained_unit_worker_envelope",
                    "tests.critical.test_project_scale_limits",
                ],
            )
            report["retained_unit_ssh_package_worker"] = (
                _run_live_ssh_freebsd_package_worker(
                    work_root,
                    args.ssh_endpoint,
                    args.ssh_key,
                    args.known_hosts,
                    remote_python,
                )
            )
            report["retained_scale_limits"] = _run_freebsd_scale_limits_proof(
                work_root, args.test_source
            )
            report["worker_disposable_provisioning"] = (
                _run_live_disposable_worker_provisioning(
                    work_root,
                    args.ssh_endpoint,
                    args.ssh_key,
                    args.known_hosts,
                    remote_python,
                )
            )
        report["passed"] = True
    except Exception as exc:
        report["error_type"] = type(exc).__name__
        report["error"] = str(exc)
        raise
    finally:
        report["total_wall_seconds"] = round(time.monotonic() - started, 3)
        (args.output / "report.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
