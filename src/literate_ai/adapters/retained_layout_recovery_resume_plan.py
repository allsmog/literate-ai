"""Lease-free current observations bound to a durable recovery journal.

Only journaled moves establish a returned publication's current coordinates.
Custody and content hashes remain exact, without timestamp-derived exceptions.
This observer never restores a live mutation owner.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import (
    ContentIdentity,
    canonical_identity,
    canonical_json_bytes,
)

from .retained_layout_recovery import (
    _RECORD_BYTES,
    _file_stamp,
    _names,
    _read_file,
    read_layout_recovery_intent,
)
from .retained_layout_recovery_journal import read_initial_recovery_journal
from .retained_layout_recovery_plan import (
    InitialLayoutRecoveryPlan,
    _current_source,
    _original,
    _parents,
    _physical,
    _plan,
    _read_action,
    _runtime,
    _side,
    plan_initial_layout_recovery,
)
from .retained_project_inputs import _directory_access, _root


def _same(actual, expected, *, moved=False, directory=False):
    actual = _physical(actual, directory=directory)
    expected = decode_stat_stamp(expected)
    if actual != expected:
        raise ValueError("Journal publication frame differs from immutable action")
    return actual


def _parent(side, expected):
    if not isinstance(side, dict):
        raise ValueError("Journal publication side is invalid")
    physical = _physical(side.get("parent"), directory=True)
    if physical[:3] != decode_stat_stamp(expected):
        raise ValueError("Journal publication parent differs")


def _present(side, entry, group, metadata, *, moved):
    fields = {"state", "parent", "physical"} | (
        {"files", "directories"} if group else {"sha256"}
    )
    if set(side) != fields or side["state"] != "matching":
        raise ValueError("Journal matching publication frame is invalid")
    if group is None:
        _same(side["physical"], entry["physical"], moved=moved)
        if side["sha256"] != entry["sha256"]:
            raise ValueError("Journal file digest differs from immutable action")
        return
    directories = {
        group["path"] if row["path"] == "." else group["path"] + "/" + row["path"]: row
        for row in group["directories"]
    }
    entries = {row["path"]: row for row in metadata if row["group"] == group["payload"]}
    if (
        not isinstance(side["directories"], dict)
        or not isinstance(side["files"], dict)
        or set(side["directories"]) != set(directories)
        or set(side["files"]) != set(entries)
        or side["physical"] != side["directories"][group["path"]]
    ):
        raise ValueError("Journal directory group membership differs")
    for name, row in directories.items():
        _same(
            side["directories"][name],
            row["physical"],
            moved=moved and name == group["path"],
            directory=True,
        )
    for name, row in entries.items():
        _same(side["files"][name], row["physical"])


def _frames(initial, record):
    """Validate saved physical frames against paths and nodes of the action."""
    grouped = {}
    for row in record["metadata"]:
        if row["group"] is not None:
            grouped.setdefault(row["group"], []).append(row)
    items = {
        entry["path"]: (entry, None)
        for entry in record["metadata"]
        if entry["group"] is None
    }
    items.update({group["path"]: (group, group) for group in record["groups"]})
    steps = initial.get("steps")
    if not isinstance(steps, list) or len(steps) != len(items):
        raise ValueError("Journal step count differs from immutable action")
    result = []
    for name, saved in zip(sorted(items), steps, strict=True):
        entry, group = items[name]
        if (
            not isinstance(saved, dict)
            or set(saved)
            != {"path", "kind", "state", "proposed_operation", "stage", "target"}
            or saved["path"] != name
            or saved["kind"] != ("directory-group" if group else "file")
            or saved["state"] not in {"staged", "published"}
        ):
            raise ValueError("Journal step coordinates or initial state differ")
        staged = saved["state"] == "staged"
        operation = {
            ("rollback", True): "retain-stage",
            ("rollback", False): "return-to-stage",
            ("finish", True): "publish-exclusive",
            ("finish", False): "retain-published",
        }[(initial["direction"], staged)]
        if saved["proposed_operation"] != operation:
            raise ValueError("Journal operation differs from reviewed direction")
        _parent(saved["stage"], record["files_node"])
        _parent(saved["target"], entry["parent_node"])
        present = saved["stage" if staged else "target"]
        absent = saved["target" if staged else "stage"]
        if set(absent) != {"state", "parent"} or absent["state"] != "absent":
            raise ValueError("Journal absent publication side differs")
        selected = () if group is None else grouped.get(group["payload"], ())
        _present(present, entry, group, selected, moved=not staged)
        current_entry, current_group, metadata = copy.deepcopy((entry, group, selected))
        if group is None:
            current_entry["physical"] = present["physical"]
        else:
            for row in current_group["directories"]:
                path = name if row["path"] == "." else name + "/" + row["path"]
                row["physical"] = present["directories"][path]
            current_entry = current_group
            for row in metadata:
                if row["group"] == group["payload"]:
                    row["physical"] = present["files"][row["path"]]
        result.append((saved, current_entry, current_group, metadata))
    return result


def _steps(root, action_path, record, initial):
    result = []
    for saved, entry, group, metadata in _frames(initial, record):
        operation = saved["proposed_operation"]
        stage = _side(
            action_path / "files" / entry["payload"],
            record["files_node"],
            entry,
            group,
            metadata,
            moved=operation == "return-to-stage",
        )
        target = _side(
            root / entry["path"],
            entry["parent_node"],
            entry,
            group,
            metadata,
            moved=operation == "publish-exclusive",
        )
        state = (
            "staged"
            if stage["state"] == "matching" and target["state"] == "absent"
            else "published"
            if stage["state"] == "absent" and target["state"] == "matching"
            else "missing"
            if stage["state"] == target["state"] == "absent"
            else "conflict"
        )
        if operation.startswith("retain-") and state != saved["state"]:
            state = "conflict"
        remaining = (
            "return-to-stage"
            if initial["direction"] == "rollback" and state == "published"
            else "publish-exclusive"
            if initial["direction"] == "finish" and state == "staged"
            else "retain-stage"
            if state == "staged"
            else "retain-published"
            if state == "published"
            else "retain-unresolved"
        )
        result.append(
            {
                "path": saved["path"],
                "kind": saved["kind"],
                "state": state,
                "proposed_operation": remaining,
                "stage": stage,
                "target": target,
            }
        )
    return result


def plan_initial_journal_recovery(
    project_root: Path,
    intent_path: Path,
    journal_path: Path,
    *,
    expected_intent_identity: str,
    expected_journal_identity: str,
) -> InitialLayoutRecoveryPlan:
    """Observe the exact journaled transitions twice, without advisory leases."""
    if os.name == "nt":
        raise ValueError("Journal recovery planning requires POSIX")
    root = _root(Path(project_root))
    journal_path = Path(journal_path)

    def observe():
        journal = read_initial_recovery_journal(
            journal_path,
            project_root=root,
            intent_path=intent_path,
            expected_intent_identity=expected_intent_identity,
            expected_identity=expected_journal_identity,
        )
        initial = journal.to_dict()["reviewed_recovery_plan"]
        if (
            set(initial)
            != {
                "schema",
                "project_root",
                "intent_identity",
                "direction",
                "action",
                "source",
                "runtime",
                "steps",
                "uninspected_foreign_staging",
                "unpublished_sibling_stages_inspected",
                "blocked_reasons",
                "live_custody_checked",
                "mutation_authorized",
                "apply_implemented",
            }
            or not isinstance(initial["action"], dict)
            or not isinstance(initial["runtime"], list)
            or initial["uninspected_foreign_staging"] != {}
            or initial["unpublished_sibling_stages_inspected"] is not False
            or initial["source"].get("original_bounds_satisfied") is not True
        ):
            raise ValueError("Journal reviewed observation shape differs")
        intent = read_layout_recovery_intent(
            intent_path,
            project_root=root,
            expected_identity=expected_intent_identity,
        )
        with _directory_access(journal.path.parent) as access:
            raw, journal_physical = _read_file(
                access.directory(())[0], journal.path.name, _RECORD_BYTES
            )
            if raw != journal.canonical_bytes:
                raise ValueError("Recovery journal changed during observation")
        action_path = intent.path.parent / (
            "action-" + ContentIdentity.parse_uri(intent.identity).digest
        )
        if initial["action"].get("state") == "absent":
            current = plan_initial_layout_recovery(
                root,
                intent.path,
                expected_intent_identity=intent.identity,
                direction=initial["direction"],
            ).to_dict()
            if current["action"] != initial["action"] or initial["steps"]:
                raise ValueError("Prepared journal action state changed")
        else:
            before = _original(intent.to_dict()["source"])
            record, action = _read_action(action_path, root, intent, before)
            if canonical_json_bytes(action) != canonical_json_bytes(initial["action"]):
                raise ValueError("Recovery journal action observation differs")
            steps = _steps(root, action_path, record, initial)
            runtime = _runtime(root, record["runtime"])
            with _directory_access(action_path / "files") as access:
                descriptor = access.directory(())[0]
                expected = {
                    row["payload"] for row in record["metadata"] if row["group"] is None
                } | {row["payload"] for row in record["groups"]}
                foreign = {
                    name: _file_stamp(
                        os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                    )
                    for name in sorted(_names(descriptor, 16384) - expected)
                }
            source = _current_source(
                root,
                before,
                intent.to_dict(),
                steps,
                runtime,
                affected_parents=_parents(
                    step["path"]
                    for step in initial["steps"]
                    if step["proposed_operation"] == "return-to-stage"
                ),
            )
            current = _plan(
                root,
                intent,
                initial["direction"],
                action,
                source,
                runtime,
                steps,
                foreign,
            ).to_dict()
        current.update(
            schema="literate-ai/initial-layout-journal-recovery-plan@1",
            journal={
                "path": str(journal.path),
                "identity": journal.identity,
                "physical": encode_stat_stamp(journal_physical),
                "live_custody_checked": False,
            },
            reviewed_recovery_plan_identity=journal.to_dict()[
                "reviewed_recovery_plan_identity"
            ],
        )
        return current

    document = observe()
    if observe() != document:
        raise ValueError("Journal recovery state changed during observation")
    raw = canonical_json_bytes(document)
    if len(raw) > _RECORD_BYTES:
        raise ValueError("Journal recovery observation exceeds its record bound")
    return InitialLayoutRecoveryPlan(canonical_identity(document).uri, raw)
