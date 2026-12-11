"""Receipt-evidence steps for the protected workflow (inactive).

Subcommands, all planned by ``literate_ai.application.receipt_evidence_pipeline``
from the head's own workflow, CI profile and release policy:

``required``
    Print the inventory and, per required job, its planned steps or the reason it
    cannot be bound to evidence yet (read-only; always available).
``discover``
    In the independent discovery job: write every E1 selection and E2 collection of
    one job instance (``--job`` key and ``--row`` matrix JSON). Nothing executes.
``collect``
    In the executing job: package that job's evidence, taking selections only from
    the downloaded discovery artifact (``--discovery``).
``collect-release-action``
    Package one release action's gate run on one platform.
``provision``
    Write the reviewed trust policy (one signer public key, this repository's CI
    workflow, the release platforms' cells, one store) and initial revocations
    into a project's release-evidence directory; print the store binding. No key
    is created or read except the public key file.
``publish-revocations``
    Publish the owner's revocations document to the reviewed revocations release.
``sign``
    With ``--publish``, also stores, reads back and publishes the signed matrix
    for exactly the tagged head (the acyclic tag-evidence sequence).
    Read the run's job and artifact membership from the GitHub API (provenance
    owner), download and digest-check every artifact, admit every planned job and
    sign the matrix with the key in ``--key-file``.

Every subcommand except ``required`` refuses unless ``LITAI_RECEIPT_EVIDENCE`` is
``enabled``. The workflow sets it only from ``vars.LITAI_RECEIPT_EVIDENCE``, which is
unset, and no workflow job holds a signing key, so none of this runs today.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import types
from collections.abc import Mapping, Sequence
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
RELEASE = ROOT / "literate.release.json"
ENABLED = "LITAI_RECEIPT_EVIDENCE"


class ReceiptEvidenceScriptError(RuntimeError):
    pass


def _require_enabled(environ: Mapping[str, str]) -> None:
    if environ.get(ENABLED) != "enabled":
        raise ReceiptEvidenceScriptError(
            f"receipt evidence is inactive: {ENABLED} is not 'enabled'"
        )


def _workflow(path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def _row(text: str) -> dict:
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ReceiptEvidenceScriptError("--row must be the job's matrix object")
    return value


def _coordinates(environ: Mapping[str, str]):
    """The run coordinates a collector binds, from the runner's own environment.

    ``head_sha`` is the commit this job executed (``GITHUB_SHA``): for a
    ``pull_request`` run that is the merge commit M, and the collector's subject
    stays M; it is never relabelled as the pull request's API head. Collection
    compares nothing with the API head. Only ``sign`` reads the API run and job
    heads, and it signs the push matrix alone.
    """

    return types.SimpleNamespace(
        repository=f"{environ['GITHUB_SERVER_URL']}/{environ['GITHUB_REPOSITORY']}",
        run_id=environ["GITHUB_RUN_ID"],
        run_attempt=environ["GITHUB_RUN_ATTEMPT"],
        head_sha=environ["GITHUB_SHA"],
        workflow_sha=environ["GITHUB_WORKFLOW_SHA"],
    )


def _selector():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "receipt_evidence_select_ci_profile", ROOT / "scripts" / "select_ci_profile.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def required(args, environ) -> int:
    from literate_ai.application.receipt_evidence_inventory import (
        derive_release_inventory,
    )
    from literate_ai.application.receipt_evidence_pipeline import (
        ReceiptEvidencePipelineError,
        job_instances,
        plan_job,
    )

    workflow = _workflow(args.workflow)
    release = json.loads(Path(args.release).read_text(encoding="utf-8"))
    rows = _selector().select_matrix("push", args.ref)["include"]
    inventory = derive_release_inventory(
        workflow,
        rows,
        release_platforms=release["qualification"]["ci"]["platforms"],
        release_actions=release["qualification"]["actions"],
        full_qualification=True,
    )
    plan: dict[str, object] = {}
    complete = inventory.complete
    for job_key, row, spec in job_instances(workflow, rows, full_qualification=True):
        try:
            job = plan_job(job_key, row, spec, root=ROOT)
            plan[job.name] = [step.to_dict() for step in job.steps]
        except ReceiptEvidencePipelineError as exc:
            complete = False
            plan[f"{job_key}:{json.dumps(row, sort_keys=True)}"] = {
                "refused": exc.code,
                "reason": exc.message,
            }
    print(
        json.dumps(
            {"inventory": inventory.to_dict(), "plan": plan, "complete": complete},
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if complete or not args.require_complete else 1


def discover(args, environ) -> int:
    _require_enabled(environ)
    from literate_ai.application.receipt_evidence_pipeline import (
        discover_job,
        planned_job,
    )

    workflow = _workflow(args.workflow)
    out = Path(args.out)
    if out.exists():
        raise ReceiptEvidenceScriptError(f"{out} already exists")
    if (args.row is None) == (args.python is None):
        raise ReceiptEvidenceScriptError("give exactly one of --row or --python")
    if args.row is not None:
        targets = [(out, _row(args.row))]
    else:
        # One discovery job per macOS Python version covers every row of that
        # version from the job's own include list, one g<group> directory each.
        if args.job != "macos-qualification":
            raise ReceiptEvidenceScriptError("--python applies to macOS rows only")
        include = workflow["jobs"][args.job]["strategy"]["matrix"]["include"]
        rows = [dict(row) for row in include if str(row["python"]) == args.python]
        groups = [row["group"] for row in rows]
        if not rows or len(set(groups)) != len(groups):
            raise ReceiptEvidenceScriptError("macOS rows for this Python are invalid")
        targets = [(out / f"g{row['group']}", row) for row in rows]
    written = {}
    for directory, row in targets:
        planned = planned_job(workflow, args.job, row, root=ROOT)
        written[planned.name] = discover_job(
            planned, root=ROOT, out=directory, python=sys.executable
        )
    print(json.dumps({"written": written}))
    return 0


def collect(args, environ) -> int:
    _require_enabled(environ)
    from literate_ai.application.receipt_evidence_pipeline import (
        collect_job,
        planned_job,
    )

    planned = planned_job(_workflow(args.workflow), args.job, _row(args.row), root=ROOT)
    archive = collect_job(
        planned,
        manifest=_coordinates(environ),
        workspace=ROOT,
        obj_dir=Path(args.obj_dir),
        discovery=Path(args.discovery),
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(archive)
    print(json.dumps({"job": planned.name, "archive": str(out)}))
    return 0


def collect_release_action(args, environ) -> int:
    _require_enabled(environ)
    from literate_ai.application.receipt_evidence_pipeline import (
        collect_job,
        release_action_job,
    )

    planned = release_action_job(args.action, args.platform)
    archive = collect_job(
        planned,
        manifest=_coordinates(environ),
        workspace=ROOT,
        obj_dir=Path(args.obj_dir),
        discovery=Path(args.obj_dir),
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(archive)
    print(json.dumps({"job": planned.name, "archive": str(out)}))
    return 0


def sign(args, environ) -> int:
    _require_enabled(environ)
    if bool(args.release_plan) != bool(args.check_output) or (
        args.release_plan and not args.publish
    ):
        raise ReceiptEvidenceScriptError(
            "--release-plan and --check-output go together, with --publish"
        )
    if args.check_target and not args.release_plan:
        raise ReceiptEvidenceScriptError("--check-target needs --release-plan")
    if not args.key_file:
        raise ReceiptEvidenceScriptError("signing requires an explicit --key-file")
    token = environ.get("GITHUB_TOKEN")
    if not token:
        raise ReceiptEvidenceScriptError("signing reads provenance with GITHUB_TOKEN")
    from literate_ai.adapters.github_run_provenance import (
        GitHubRunProvenance,
        expected_names,
    )
    from literate_ai.adapters.project_validation import (
        validated_project_authority_identity,
    )
    from literate_ai.application.receipt_evidence_matrix import (
        receipt_evidence_plan_bytes,
    )
    from literate_ai.application.receipt_evidence_pipeline import plan_run, sign_run
    from literate_ai.contracts.testing import (
        ProjectTestReceiptFinalizedCandidate,
        TestedPinBinding,
    )
    from literate_ai.projects import load_project
    from literate_ai.security.evidence import Ed25519EvidenceSigner

    key = Path(args.key_file).read_bytes()
    release = json.loads(RELEASE.read_text(encoding="utf-8"))
    workflow = _workflow(WORKFLOW)
    rows = _selector().select_matrix("push", args.ref)["include"]
    planned = plan_run(
        workflow,
        rows,
        release_platforms=release["qualification"]["ci"]["platforms"],
        release_actions=release["qualification"]["actions"],
        full_qualification=True,
        root=ROOT,
    )
    listing = GitHubRunProvenance(args.repository, token=token).verified_listing(
        run_id=args.run_id,
        run_attempt=args.run_attempt,
        head_sha=args.head_sha,
        workflow_path=".github/workflows/ci.yml",
        expected=expected_names(workflow, rows, planned),
    )
    from literate_ai.adapters.release_evidence_publication import (
        producer_revocation_floor,
    )

    project = load_project(ROOT)
    # D53: under a floor trust policy, sign the observed revocations floor.
    floor = producer_revocation_floor(ROOT)
    prepared = sign_run(
        root=ROOT,
        listing=listing,
        planned=planned,
        candidate=ProjectTestReceiptFinalizedCandidate.from_dict(
            json.loads(Path(args.candidate).read_text(encoding="utf-8"))
        ),
        binding=(
            TestedPinBinding.from_dict(
                json.loads(Path(args.binding).read_text(encoding="utf-8"))
            )
            if args.binding
            else None
        ),
        project_authority=validated_project_authority_identity(
            ROOT, synchronize_source_intelligence=False
        ),
        receipt_policy=project.definition.test_receipt_policy,
        signer=Ed25519EvidenceSigner(key),
        store_id=args.store_id,
        retained_until=args.retained_until,
        revocation_floor=floor,
    )
    write_prepared(prepared, Path(args.out), receipt_evidence_plan_bytes(prepared))
    result = {"out": args.out, "objects": len(prepared.objects)}
    if args.publish and args.release_plan:
        # The full operable run: head, publication (store, readbacks, the
        # gate's own authentication), then the unchanged release check. It
        # never tags; ``litai release publish`` does, afterwards.
        from literate_ai.adapters.release_evidence_run import run_release_evidence

        result["run"] = run_release_evidence(
            ROOT,
            Path(args.release_plan),
            prepared,
            token=token,
            output=Path(args.check_output),
            target=args.check_target,
        )
    elif args.publish:
        # The coordinator path: separate store, readbacks and the gate's own
        # authentication, for exactly this tagged head (see
        # release_evidence_publication).
        from literate_ai.adapters.release_evidence_publication import (
            publish_release_evidence,
        )

        result["publication"] = publish_release_evidence(ROOT, prepared, token=token)
    print(json.dumps(result))
    return 0


def provision(args, environ) -> int:
    """Write the reviewed trust policy and revocations; print the tracked binding.

    The policy file and the printed binding are reviewed configuration, committed
    before the release commit. Nothing per release is ever tracked.
    """

    _require_enabled(environ)
    from literate_ai.application.receipt_evidence_matrix import (
        receipt_evidence_target,
        receipt_evidence_workflow,
    )
    from literate_ai.contracts import canonical_json_bytes
    from literate_ai.security.evidence.records import PREDICATE_TYPES
    from literate_ai.security.evidence.trust import (
        EvidenceRevocations,
        EvidenceSignerRule,
        EvidenceTrustPolicy,
    )

    public_key = Path(args.public_key_file).read_bytes()
    if len(public_key) != 32:
        raise ReceiptEvidenceScriptError("an Ed25519 public key is 32 raw bytes")
    release = json.loads(RELEASE.read_text(encoding="utf-8"))
    repository = f"https://github.com/{args.repository}"
    cells = tuple(release["qualification"]["ci"]["platforms"])
    targets = [receipt_evidence_target("derive", "derive")]
    targets.append(receipt_evidence_target("matrix", "matrix"))
    targets.extend(receipt_evidence_target("cell", str(name)) for name in cells)
    policy = EvidenceTrustPolicy(
        (
            EvidenceSignerRule(
                public_key,
                args.issuer,
                (repository,),
                (receipt_evidence_workflow(repository),),
                tuple(sorted(targets, key=lambda item: item.uri)),
                tuple(sorted(PREDICATE_TYPES)),
                (args.store_id,),
                args.valid_from,
                args.valid_until,
            ),
        ),
        1,
        args.maximum_run_age,
        args.maximum_run_duration,
        60,
        args.maximum_revocation_age,
        args.minimum_retention,
    )
    project = Path(args.project)
    directory = project / "release-evidence"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "policy.json").write_bytes(
        canonical_json_bytes(policy.to_dict()) + b"\n"
    )
    revocations = EvidenceRevocations(
        args.valid_from, args.valid_from + args.maximum_revocation_age, (), (), ()
    )
    (directory / "revocations.json").write_bytes(
        canonical_json_bytes(revocations.to_dict()) + b"\n"
    )
    print(
        json.dumps(
            {
                "policy_identity": policy.identity.uri,
                "binding": {
                    "repository": args.repository,
                    "policy": policy.identity.uri,
                },
            }
        )
    )
    return 0


def publish_revocations(args, environ) -> int:
    """Publish the owner's revocations document to the revocations release."""

    _require_enabled(environ)
    token = environ.get("GITHUB_TOKEN")
    if not token:
        raise ReceiptEvidenceScriptError("publishing needs GITHUB_TOKEN")
    from literate_ai.adapters.release_evidence import _git
    from literate_ai.adapters.release_evidence_publication import (
        publish_revocations as publish,
    )
    from literate_ai.project_releases import load_release_policy
    from literate_ai.security.evidence.trust import EvidenceRevocations

    _, policy = load_release_policy(ROOT)
    revocations = EvidenceRevocations.from_dict(
        json.loads(Path(args.revocations).read_text(encoding="utf-8"))
    )
    publish(
        policy.authenticated_receipt,
        revocations,
        token=token,
        head=_git(ROOT, "rev-parse", "HEAD"),
    )
    return 0


def write_prepared(prepared, out: Path, plan: bytes) -> None:
    """Write the signed objects (content-addressed) and the verification plan."""

    (out / "objects").mkdir(parents=True, exist_ok=False)
    for reference, content in prepared.objects:
        name = reference.identity.split(":", 1)[-1]
        (out / "objects" / name).write_bytes(content)
    (out / "plan.json").write_bytes(plan)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = root.add_subparsers(dest="command", required=True)
    item = commands.add_parser("required")
    item.add_argument("--workflow", default=str(WORKFLOW))
    item.add_argument("--release", default=str(RELEASE))
    item.add_argument("--ref", required=True)
    item.add_argument("--require-complete", action="store_true")
    item.set_defaults(handler=required)
    for name, handler in (("discover", discover), ("collect", collect)):
        item = commands.add_parser(name)
        item.add_argument("--workflow", default=str(WORKFLOW))
        item.add_argument("--job", required=True)
        item.add_argument("--row", required=name == "collect")
        if name == "discover":
            item.add_argument("--python")
            item.add_argument("--out", required=True)
        else:
            item.add_argument("--discovery", required=True)
            item.add_argument("--obj-dir", required=True)
            item.add_argument("--out", required=True)
        item.set_defaults(handler=handler)
    item = commands.add_parser("collect-release-action")
    item.add_argument("--action", required=True)
    item.add_argument("--platform", required=True)
    item.add_argument("--obj-dir", required=True)
    item.add_argument("--out", required=True)
    item.set_defaults(handler=collect_release_action)
    item = commands.add_parser("sign")
    item.add_argument("--repository", required=True)
    item.add_argument("--run-id", required=True)
    item.add_argument("--run-attempt", required=True)
    item.add_argument("--head-sha", required=True)
    item.add_argument("--ref", required=True)
    item.add_argument("--candidate", required=True)
    item.add_argument("--binding")
    item.add_argument("--key-file")
    item.add_argument("--store-id", default="receipt-evidence")
    item.add_argument("--retained-until", type=int, required=True)
    item.add_argument("--out", required=True)
    item.add_argument("--publish", action="store_true")
    item.add_argument("--release-plan", help="run the release check after publishing")
    item.add_argument("--check-output", help="the release check's prepared record")
    item.add_argument(
        "--check-target",
        help="explicit release-check target (for example github), as litai "
        "release check --target",
    )
    item.set_defaults(handler=sign)
    item = commands.add_parser("publish-revocations")
    item.add_argument("--revocations", required=True)
    item.set_defaults(handler=publish_revocations)
    item = commands.add_parser("provision")
    item.add_argument("--project", required=True)
    item.add_argument("--public-key-file", required=True)
    item.add_argument("--issuer", required=True)
    item.add_argument("--repository", required=True)
    item.add_argument("--store-id", default="receipt-evidence")
    item.add_argument("--store-url", required=True)
    item.add_argument("--valid-from", type=int, required=True)
    item.add_argument("--valid-until", type=int, required=True)
    item.add_argument("--maximum-run-age", type=int, default=86_400)
    item.add_argument("--maximum-run-duration", type=int, default=21_600)
    item.add_argument("--maximum-revocation-age", type=int, default=604_800)
    item.add_argument("--minimum-retention", type=int, default=31_536_000)
    item.set_defaults(handler=provision)
    return root


def main(argv: Sequence[str] | None = None, environ=None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.handler(args, os.environ if environ is None else environ)
    except ReceiptEvidenceScriptError as exc:
        print(f"receipt-evidence: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
