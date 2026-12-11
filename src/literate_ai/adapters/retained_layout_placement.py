"""Compose the existing acknowledged initial-placement transaction owners.

Every phase retains its durable recovery records on failure. This driver returns
source placement facts and passive runtime provenance, never admission or a test
receipt. Public onboarding rendering and evidence renewal retain their owners.
"""

from __future__ import annotations

from pathlib import Path

from literate_ai._cache_lock import CacheLockError
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes

from .retained_layout_action import acquire_initial_metadata_action
from .retained_layout_placement_plan import (
    InitialLayoutPlacementPlan,
    _require_placement_source_custody,
    plan_initial_layout_placement,
)
from .retained_layout_placement_result import observe_initial_layout_placement
from .retained_layout_placement_review import _publish_placement_review
from .retained_layout_recovery import prepare_initial_layout_recovery_intent
from .retained_layout_recovery_plan import _original
from .retained_layout_runtime_action import acquire_initial_runtime_publication
from .retained_layout_source_plan import plan_initial_source_placement
from .retained_layout_source_reservation import acquire_source_placement_reservation
from .retained_project_inputs import _root


class InitialLayoutPlacementError(ValueError):
    """Preserve the native cause and the phase's known durable recovery locations."""

    def __init__(self, phase, recovery):
        super().__init__(
            f"Initial placement stopped during {phase}; explicit recovery required"
        )
        self.phase = phase
        self.recovery = dict(recovery)


def execute_initial_layout_placement(
    project_root, *, plan, metadata, expected_plan_identity, acknowledge
):
    """Execute this exact reviewed composition; never retry or roll back implicitly."""
    if acknowledge is not True:
        raise ValueError("Initial layout placement requires acknowledgement")
    if type(plan) is not InitialLayoutPlacementPlan:
        raise TypeError("Typed initial placement plan required")
    document = plan.to_dict()
    if (
        canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_plan_identity
    ):
        raise ValueError("Initial placement acknowledgement differs")
    root = _root(Path(project_root))
    original = _original(document["source"])
    store = Path(document["recovery_root"])
    if (
        plan_initial_layout_placement(
            root, original, metadata=metadata, recovery_root=store
        )
        != plan
    ):
        raise ValueError("Initial placement review is stale")
    recovery = {
        "recovery_root": str(store),
        "plan_identity": plan.identity,
        "review_path": str(store / "placement-review.json"),
    }
    try:
        with _publish_placement_review(plan) as check_review:
            return _execute_phases(
                root, original, plan, metadata, recovery, check_review
            )
    except InitialLayoutPlacementError:
        raise
    except (OSError, ValueError, TypeError, CacheLockError) as exc:
        raise InitialLayoutPlacementError("review-publication", recovery) from exc


def _execute_phases(root, original, plan, metadata, recovery, check_review):
    document = plan.to_dict()
    store = Path(document["recovery_root"])
    phase = "runtime-publication"
    try:
        check_review()
        with acquire_initial_runtime_publication(
            root,
            original,
            recovery_root=store,
            expected_original_identity=original.namespace.identity,
            expected_plan_identity=plan.identity,
            acknowledge=True,
        ) as runtime:
            publication = runtime.saved
            recovery.update(
                runtime_publication_path=str(publication.path),
                runtime_publication_identity=publication.identity,
            )
            runtime.publish_all()
            custody = runtime.handoff()
            observation = runtime.observation
            recovery["runtime_observation_identity"] = observation.identity
            phase = "metadata-publication"
            intent = prepare_initial_layout_recovery_intent(
                root,
                original,
                custody,
                recovery_root=store,
                reviewed_plan_identity=plan.identity,
                metadata=metadata,
            )
            recovery.update(
                intent_path=str(intent.path), intent_identity=intent.identity
            )
            with acquire_initial_metadata_action(
                root,
                original,
                custody,
                intent,
                expected_intent_identity=intent.identity,
                expected_plan_identity=plan.identity,
                acknowledge=True,
            ) as action:
                check_review()
                action.publish_all()
                from .runtime_mutex_origins import record_created_lifecycle_primary

                record_created_lifecycle_primary(custody)
        # The exact published diagnostic retires normally. The source phase
        # reacquires the permanent primary and rechecks the whole namespace.
        phase = "source-placement"
        check_review()
        source_plan = plan_initial_source_placement(
            root,
            intent.path,
            expected_intent_identity=intent.identity,
            expected_layout_identity=document["layout_identity"],
        )
        current = source_plan.to_dict()
        _require_placement_source_custody(document, current)
        if (
            current["geometry"] != document["geometry"]
            or current["reviewed_initial_plan_identity"] != plan.identity
            or current["original_observation_identity"] != original.namespace.identity
        ):
            raise ValueError(
                "Produced source geometry differs from the reviewed placement"
            )
        with acquire_source_placement_reservation(
            root,
            intent.path,
            plan=source_plan,
            expected_plan_identity=source_plan.identity,
            acknowledge=True,
        ) as source:
            reservation = source.stored
            recovery.update(
                reservation_path=str(reservation.path),
                reservation_identity=reservation.identity,
            )
            check_review()
            complete = source.place_all()
            result = observe_initial_layout_placement(
                root,
                plan=plan,
                reservation_path=reservation.path,
                expected_reservation_identity=reservation.identity,
                runtime_publication_path=publication.path,
                expected_runtime_publication_identity=publication.identity,
                expected_runtime_observation_identity=observation.identity,
            )
            if (
                not complete.to_dict()["complete"]
                or source.observe() != complete
                or result.to_dict()["source_observation_identity"] != complete.identity
            ):
                raise ValueError("Initial placement completion changed during handoff")
            check_review()
            return result
    except (OSError, ValueError, TypeError, CacheLockError) as exc:
        raise InitialLayoutPlacementError(phase, recovery) from exc
