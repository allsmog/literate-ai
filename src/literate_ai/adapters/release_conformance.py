"""The release gate's sample-conformance owners, from reviewed configuration.

When the release receipt names a ``sample-conformance-subject`` binding, the
release gate admits it only against expectations every field of which comes from
an owner (:func:`require_release_correspondence`):

* the conformance scope (samples, variants, which variants are Standard) and the
  driver's outer plan from the reviewed release policy's ``conformance`` block;
* every sample lock and its node revisions from the locked authority reader over
  that sample's own component root at the head;
* every Standard root's plan from the Standard planner over that snapshot;
* every Standard root's receipt from its own release-style binding, authenticated
  fresh through the same verification as the release receipt (so it is the issued
  object of the current-evidence owner);
* each root project's validated authority, runner and policies from its own
  configuration.

The report never supplies any of these. A receipt with that correspondence and no
``conformance`` block refuses.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from literate_ai.contracts import ContentIdentity
from literate_ai.contracts.paths import canonical_relative_posix_path

CONFORMANCE_FIELDS = frozenset({"plan_identity", "samples", "roots"})


def validate_conformance_owners(
    value: object,
    *,
    receipt_validator: Callable[[object], object] | None = None,
) -> dict:
    """The reviewed conformance block's shape; contents are re-derived on use."""

    if receipt_validator is None:
        raise ValueError("conformance receipt validator is required")
    if not isinstance(value, dict) or set(value) != CONFORMANCE_FIELDS:
        raise ValueError("conformance owner fields invalid")
    ContentIdentity.parse_uri(value["plan_identity"])
    samples = value["samples"]
    if not isinstance(samples, list) or not samples:
        raise ValueError("conformance samples invalid")
    names = set()
    for sample in samples:
        if not isinstance(sample, dict) or set(sample) != {
            "sample_id",
            "variants",
            "standard_variants",
            "locks",
        }:
            raise ValueError("conformance sample fields invalid")
        if sample["sample_id"] in names:
            raise ValueError("conformance sample repeats")
        names.add(sample["sample_id"])
        if not set(sample["standard_variants"]) <= set(sample["variants"]):
            raise ValueError("Standard variants must be configured variants")
        for lock in sample["locks"]:
            _lock_source(lock)
    for root in value["roots"]:
        if not isinstance(root, dict) or set(root) != {
            "sample_id",
            "variant",
            "lock",
            "receipt",
        }:
            raise ValueError("conformance root fields invalid")
        if root["sample_id"] not in names or type(root["lock"]) is not int:
            raise ValueError("conformance root names no configured lock")
        receipt = dict(root["receipt"])
        project = receipt.pop("project")
        canonical_relative_posix_path(project, label="root project")
        receipt_validator(receipt)
    return value


def _lock_source(value) -> None:
    if not isinstance(value, dict) or set(value) != {
        "component_root",
        "target",
        "flavor_selectors",
    }:
        raise ValueError("conformance lock source fields invalid")
    canonical_relative_posix_path(value["component_root"], label="component root")


def read_locked_snapshot(root: Path, source: Mapping[str, object]):
    """The locked authority snapshot of one configured component root."""

    from .locked_generation_authority import FilesystemLockedGenerationAuthorityReader

    return FilesystemLockedGenerationAuthorityReader().read(
        root / str(source["component_root"]),
        target_name=str(source["target"]),
        flavor_selectors=tuple(source["flavor_selectors"]),
    )


def standard_plan(snapshot) -> ContentIdentity:
    """The Standard planner's execution plan for one locked snapshot."""

    from literate_ai.application.sample_conformance_roots import planned_root_plan

    from .standard_project import FilesystemStandardProjectPlanningAdapter

    return planned_root_plan(
        FilesystemStandardProjectPlanningAdapter(),
        snapshot,
        snapshot.authority.lock.identity,
    )


def configured_conformance_owners(
    root: Path,
    config: Mapping[str, object],
    *,
    receipt_validator: Callable[[object], object] | None = None,
    verify_current: Callable[[Path, Mapping[str, object]], tuple[object, object]]
    | None = None,
    read_snapshot: Callable | None = None,
    plan: Callable | None = None,
) -> dict:
    """Every owner the conformance expectation needs, derived at the head."""

    from literate_ai.application.sample_conformance_binding import (
        SampleLockAuthority,
    )
    from literate_ai.application.sample_conformance_roots import (
        StandardRootConfiguration,
    )
    from literate_ai.contracts.projects import StandardProjectLifecycleDriver
    from literate_ai.projects import load_project

    from .project_validation import validated_project_authority_identity

    if verify_current is None:
        raise ValueError("conformance current-evidence verifier is required")
    read_snapshot = read_snapshot or read_locked_snapshot
    plan = plan or standard_plan
    config = validate_conformance_owners(
        dict(config), receipt_validator=receipt_validator
    )
    snapshots: dict[tuple[str, int], object] = {}
    samples = []
    for sample in config["samples"]:
        locks = []
        for index, source in enumerate(sample["locks"]):
            snapshot = read_snapshot(root, source)
            snapshots[(sample["sample_id"], index)] = snapshot
            lock = snapshot.authority.lock
            locks.append(
                (
                    lock.identity,
                    tuple(node.revision.identity for node in lock.nodes),
                )
            )
        samples.append(
            SampleLockAuthority(
                sample["sample_id"], tuple(sample["variants"]), tuple(locks)
            )
        )
    plans: dict[tuple[str, str, str], ContentIdentity] = {}
    issued = []
    configurations = set()
    for item in config["roots"]:
        snapshot = snapshots.get((item["sample_id"], item["lock"]))
        if snapshot is None:
            raise ValueError("conformance root names no configured lock")
        key = (item["sample_id"], item["variant"], snapshot.authority.lock.identity.uri)
        plans[key] = plan(snapshot)
        receipt = dict(item["receipt"])
        project_root = root / receipt.pop("project")
        _, prepared = verify_current(project_root, receipt)
        issued.append(prepared)
        project = load_project(project_root)
        driver = project.definition.lifecycle_driver
        policy = project.definition.test_receipt_policy
        if type(driver) is not StandardProjectLifecycleDriver or policy is None:
            raise ValueError("a Standard root needs its Standard driver and policy")
        configurations.add(
            StandardRootConfiguration(
                project_authority_identity=validated_project_authority_identity(
                    project_root, synchronize_source_intelligence=False
                ),
                runner_identity=policy.runner_identity,
                lifecycle_policy_identity=driver.policy_identity,
                receipt_policy_identity=policy.identity,
            )
        )
    if len(configurations) != 1:
        raise ValueError("Standard roots must share one configured root project")

    def plan_root(sample_id, variant, lock):
        found = plans.get((sample_id, variant, lock.uri))
        if found is None:
            raise ValueError("no planned Standard root for this sample variant")
        return found

    return {
        "plan_identity": ContentIdentity.parse_uri(config["plan_identity"]),
        "samples": tuple(samples),
        "standard_variants": {
            sample["sample_id"]: tuple(sample["standard_variants"])
            for sample in config["samples"]
            if sample["standard_variants"]
        },
        "plan_root": plan_root,
        "issued_roots": tuple(issued),
        "root_configuration": next(iter(configurations)),
    }


def admit_sample_conformance(project, prepared, **owners):
    """Admit an issued conformance receipt for ``project`` against its owners."""

    from literate_ai.application.sample_conformance_roots import (
        require_sample_conformance_from_owners,
    )
    from literate_ai.contracts.projects import StandardProjectLifecycleDriver

    driver = project.definition.lifecycle_driver
    receipt_policy = project.definition.test_receipt_policy
    if receipt_policy is None:
        raise ValueError("the project configures no test receipt policy")
    return require_sample_conformance_from_owners(
        prepared,
        project_id=project.definition.project_id,
        project_authority_identity=prepared.current.project_authority,
        receipt_policy=receipt_policy,
        lifecycle_policy_identity=(
            driver.policy_identity
            if type(driver) is StandardProjectLifecycleDriver
            else None
        ),
        **owners,
    )


def require_release_correspondence(
    root: Path, binding: Mapping[str, object], project, prepared, **substitutes
):
    """The release gate's correspondence check over its own verification result.

    ``prepared`` is the issued result the gate just authenticated. ``substitutes``
    may replace the lock reader and planner (``read_snapshot``, ``plan``);
    everything else is fixed here.
    """

    import json

    from literate_ai.application.standard_tested_pin_admission import (
        _binding_named,
        _named,
        _objects,
    )
    from literate_ai.contracts.testing import (
        TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE,
        ProjectTestReceiptFinalizedCandidate,
    )

    objects = _objects(prepared)
    candidate = ProjectTestReceiptFinalizedCandidate.from_dict(
        json.loads(objects[prepared.current.receipt.identity])
    )
    named = _named(candidate)
    if named is None:
        return None
    bound = _binding_named(objects, named)
    if bound.subject_correspondence != TESTED_PIN_BINDING_SUBJECT_SAMPLE_CONFORMANCE:
        return None
    config = binding.get("conformance")
    if config is None:
        raise ValueError(
            "a sample-conformance receipt needs the reviewed conformance owners"
        )
    return admit_sample_conformance(
        project, prepared, **configured_conformance_owners(root, config, **substitutes)
    )


__all__ = [
    "admit_sample_conformance",
    "configured_conformance_owners",
    "read_locked_snapshot",
    "require_release_correspondence",
    "standard_plan",
    "validate_conformance_owners",
]
