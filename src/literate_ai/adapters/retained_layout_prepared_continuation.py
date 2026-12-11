"""Acknowledged continuation of an immutable intent with no metadata action.

Finish reuses live runtime recovery and the existing metadata publisher.
Rollback proves the action remains absent under real custody and leaves project
and archive nodes intact. Neither historical data nor this result admits source.
"""

from __future__ import annotations

import json
import os
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .retained_layout_action import acquire_initial_metadata_action
from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _read_file,
    read_layout_recovery_intent,
)
from .retained_layout_recovery_custody import _pin
from .retained_layout_recovery_plan import _original
from .retained_layout_runtime_action import read_initial_runtime_publication
from .retained_layout_runtime_recovery import _fresh, acquire_initial_runtime_recovery
from .retained_layout_runtime_recovery_plan import (
    InitialRuntimeRecoveryPlan,
    _record_frame,
)
from .retained_project_inputs import _root

_KEY = object()
_SCHEMA = "literate-ai/prepared-metadata-continuation-plan@1"


def _action_path(intent):
    return intent.path.parent / (
        "action-" + ContentIdentity.parse_uri(intent.identity).digest
    )


def _absent(intent):
    if os.path.lexists(_action_path(intent)):
        raise FileExistsError(
            "Metadata action already exists; use published-action recovery"
        )


@dataclass(frozen=True, slots=True)
class PreparedMetadataContinuationPlan:
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def plan_prepared_metadata_continuation(
    project_root,
    publication_path,
    intent_path,
    *,
    runtime_plan,
    expected_intent_identity,
    expected_layout_plan_identity,
    direction="finish",
):
    """Observe an exact intent, current runtime plan and absent action twice."""
    if os.name == "nt":
        raise ValueError("Prepared metadata continuation requires POSIX")
    if direction not in {"finish", "rollback"}:
        raise ValueError("Prepared metadata direction must be finish or rollback")
    if type(runtime_plan) is not InitialRuntimeRecoveryPlan:
        raise TypeError("Prepared metadata continuation requires a typed runtime plan")
    runtime = runtime_plan.to_dict()
    if (
        canonical_json_bytes(runtime) != runtime_plan.canonical_bytes
        or canonical_identity(runtime).uri != runtime_plan.identity
    ):
        raise ValueError("Prepared continuation runtime plan identity differs")
    root = _root(Path(project_root))
    publication = read_initial_runtime_publication(
        publication_path,
        project_root=root,
        expected_identity=runtime["publication_identity"],
    )

    def observe():
        _fresh(root, publication, runtime_plan)
        intent = read_layout_recovery_intent(
            intent_path, project_root=root, expected_identity=expected_intent_identity
        )
        body = intent.to_dict()
        if body["reviewed_plan_identity"] != expected_layout_plan_identity:
            raise ValueError("Prepared continuation layout acknowledgement differs")
        frame = _record_frame(intent.path, "intent.json", _RECORD_BYTES)
        if frame["identity"] != intent.identity:
            raise ValueError("Prepared intent changed during observation")
        blocked = list(runtime["blocked_reasons"])
        if os.path.lexists(_action_path(intent)):
            blocked.append("metadata-action-already-present")
        if "runtime" not in body:
            blocked.append("runtime-bound-prepared-intent-required")
        if body["source"]["observation_identity"] != runtime[
            "original_observation_identity"
        ] or runtime["project_root"] != str(root):
            blocked.append("prepared-original-source-differs")
        if runtime["source"]["original_unchanged"] is not True:
            blocked.append("original-source-changed")
        _fresh(root, publication, runtime_plan)
        return {
            "schema": _SCHEMA,
            "project_root": str(root),
            "publication_path": str(publication.path),
            "publication_identity": publication.identity,
            "intent_path": str(intent.path),
            "intent_identity": intent.identity,
            "intent_record": frame,
            "reviewed_layout_plan_identity": expected_layout_plan_identity,
            "original_observation_identity": body["source"]["observation_identity"],
            "runtime_plan_identity": runtime_plan.identity,
            "direction": direction,
            "blocked_reasons": sorted(set(blocked)),
            "live_custody_checked": False,
            "mutation_authorized": False,
        }

    result = observe()
    if observe() != result:
        raise ValueError("Prepared continuation state changed during observation")
    return PreparedMetadataContinuationPlan(
        canonical_identity(result).uri, canonical_json_bytes(result)
    )


@dataclass(slots=True)
class _State:
    active: bool = True
    started: bool = False


class PreparedMetadataContinuation:
    __slots__ = (
        "root",
        "intent",
        "plan",
        "runtime",
        "metadata",
        "pin",
        "pid",
        "_state",
    )

    def __setattr__(self, name, value):
        raise AttributeError("Prepared continuation bindings are immutable")

    def __init__(self, key, root, intent, plan, runtime, metadata, pin):
        if key is not _KEY:
            raise TypeError("Prepared continuation must be acquired live")
        for name, value in dict(
            root=root,
            intent=intent,
            plan=plan,
            runtime=runtime,
            metadata=metadata,
            pin=pin,
            pid=os.getpid(),
            _state=_State(),
        ).items():
            object.__setattr__(self, name, value)

    def __reduce__(self):
        raise TypeError("Live prepared continuation cannot be serialized")

    def _current(self):
        if not self._state.active or self.pid != os.getpid():
            raise ValueError("Prepared continuation is no longer live")
        access, descriptor, name, physical, content = self.pin
        if _file_stamp(os.fstat(descriptor)) != physical or _read_file(
            access.directory(())[0], name, _RECORD_BYTES
        ) != (content, physical):
            raise ValueError("Prepared intent lease changed")
        if self.metadata is None:
            observed = self.runtime.inspect()
            if observed["blocked_reasons"]:
                raise ValueError("Prepared rollback source or runtime is unresolved")
            _absent(self.intent)
        else:
            self.metadata._source_current()

    def apply(self):
        self._current()
        if self._state.started:
            raise ValueError(
                "Prepared continuation already started; explicit recovery required"
            )
        self._state.started = True
        if self.metadata is not None:
            self.metadata.publish_all()
        self._current()
        return {
            "schema": "literate-ai/prepared-metadata-continuation-result@1",
            "intent_identity": self.intent.identity,
            "reviewed_continuation_identity": self.plan.identity,
            "direction": self.plan.to_dict()["direction"],
            "metadata_state": "absent" if self.metadata is None else "published",
            "mutation_authorized": False,
        }


@contextmanager
def acquire_prepared_metadata_continuation(
    project_root,
    publication_path,
    intent_path,
    *,
    runtime_plan,
    plan,
    expected_plan_identity,
    acknowledge,
):
    """Hold real runtime and intent leases; retain every stage on failure."""
    if acknowledge is not True or type(plan) is not PreparedMetadataContinuationPlan:
        raise ValueError("Prepared continuation requires an acknowledged typed plan")
    document = plan.to_dict()
    if (
        canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_plan_identity
    ):
        raise ValueError("Prepared continuation plan acknowledgement differs")
    root = _root(Path(project_root))
    current = plan_prepared_metadata_continuation(
        root,
        publication_path,
        intent_path,
        runtime_plan=runtime_plan,
        expected_intent_identity=document["intent_identity"],
        expected_layout_plan_identity=document["reviewed_layout_plan_identity"],
        direction=document["direction"],
    )
    if current != plan or document["blocked_reasons"]:
        raise ValueError("Prepared continuation plan is stale or blocked")
    intent = read_layout_recovery_intent(
        intent_path, project_root=root, expected_identity=document["intent_identity"]
    )
    _absent(intent)
    with ExitStack() as stack:
        runtime = stack.enter_context(
            acquire_initial_runtime_recovery(
                root,
                publication_path,
                plan=runtime_plan,
                expected_plan_identity=runtime_plan.identity,
                acknowledge=True,
            )
        )
        pin = _pin(
            stack,
            intent.path / "intent.json",
            expected_physical=document["intent_record"]["physical"],
            expected_identity=intent.identity,
        )
        if (
            read_layout_recovery_intent(
                intent_path, project_root=root, expected_identity=intent.identity
            )
            != intent
        ):
            raise ValueError("Prepared intent changed while acquiring custody")
        _absent(intent)
        metadata = None
        if document["direction"] == "finish":
            runtime.recover_all()
            custody = runtime.handoff()
            _absent(intent)
            metadata = stack.enter_context(
                acquire_initial_metadata_action(
                    root,
                    _original(intent.to_dict()["source"]),
                    custody,
                    intent,
                    expected_intent_identity=intent.identity,
                    expected_plan_identity=document["reviewed_layout_plan_identity"],
                    acknowledge=True,
                )
            )
        owner = PreparedMetadataContinuation(
            _KEY, root, intent, plan, runtime, metadata, pin
        )
        try:
            owner._current()
            yield owner
        finally:
            owner._state.active = False
