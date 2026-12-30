"""Fresh acknowledged plans for continuing an existing source recovery journal.

Only the recorded direction can resume here. Changing direction requires a
separate causal history transition; saved plans never reconstruct a live owner.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .retained_layout_recovery import _RECORD_BYTES
from .retained_layout_source_recovery_journal import (
    StoredSourceRecoveryJournal,
    read_source_recovery_journal,
)
from .retained_layout_source_recovery_observation import observe_source_recovery
from .retained_project_inputs import _root

_SCHEMA = "literate-ai/source-recovery-resume-plan@1"


@dataclass(frozen=True, slots=True)
class SourceRecoveryResumePlan:
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def plan_source_recovery_resume(
    project_root: Path, journal: StoredSourceRecoveryJournal
) -> SourceRecoveryResumePlan:
    """Bind an exact current prefix and the immutable remaining step sequence."""
    root = _root(Path(project_root))
    if type(journal) is not StoredSourceRecoveryJournal:
        raise TypeError("Typed source recovery journal required")
    observation = observe_source_recovery(root, journal)
    current = observation.to_dict()
    record = journal.to_dict()
    reviewed = record["reviewed_plan"]
    progress = current["progress"]
    document = {
        "schema": _SCHEMA,
        "project_root": str(root),
        "journal_path": str(journal.path),
        "journal_identity": journal.identity,
        "journal_physical": encode_stat_stamp(journal.physical),
        "reservation_path": record["reservation_path"],
        "reservation_identity": record["reservation_identity"],
        "reviewed_plan_identity": record["reviewed_plan_identity"],
        "observation_identity": observation.identity,
        "progress": progress,
        "direction": reviewed["direction"],
        "remaining_steps": reviewed["steps"][progress:],
        "complete": current["complete"],
        "acknowledgement_required": True,
        "live_custody_checked": False,
        "execution_authorized": False,
        "qualified": False,
    }
    raw = canonical_json_bytes(document)
    if len(raw) > _RECORD_BYTES:
        raise ValueError("Source recovery resume plan exceeds its record bound")
    if observe_source_recovery(root, journal) != observation:
        raise ValueError("Source recovery changed during resume planning")
    return SourceRecoveryResumePlan(canonical_identity(document).uri, raw)


def require_current_source_recovery_resume_plan(
    project_root: Path, plan: SourceRecoveryResumePlan, *, expected_identity: str
) -> None:
    """Reopen an exact current observation, without leases or execution authority."""
    if type(plan) is not SourceRecoveryResumePlan:
        raise TypeError("Typed source recovery resume plan required")
    if (
        not isinstance(plan.canonical_bytes, bytes)
        or len(plan.canonical_bytes) > _RECORD_BYTES
    ):
        raise ValueError("Source recovery resume plan bytes exceed their bound")
    ContentIdentity.parse_uri(expected_identity)
    document = plan.to_dict()
    if (
        not isinstance(document, dict)
        or set(document)
        != {
            "schema",
            "project_root",
            "journal_path",
            "journal_identity",
            "journal_physical",
            "reservation_path",
            "reservation_identity",
            "reviewed_plan_identity",
            "observation_identity",
            "progress",
            "direction",
            "remaining_steps",
            "complete",
            "acknowledgement_required",
            "live_custody_checked",
            "execution_authorized",
            "qualified",
        }
        or document["schema"] != _SCHEMA
        or canonical_json_bytes(document) != plan.canonical_bytes
        or canonical_identity(document).uri != plan.identity
        or plan.identity != expected_identity
    ):
        raise ValueError("Source recovery resume plan identity differs")
    root = _root(Path(project_root))
    if document["project_root"] != str(root):
        raise ValueError("Source recovery resume plan project differs")
    journal = read_source_recovery_journal(
        Path(document["journal_path"]),
        project_root=root,
        reservation_path=Path(document["reservation_path"]),
        expected_reservation_identity=document["reservation_identity"],
        expected_identity=document["journal_identity"],
    )
    if plan_source_recovery_resume(root, journal) != plan:
        raise ValueError("Source recovery resume plan is stale")
