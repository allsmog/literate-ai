"""Pure causal geometry shared by live and historical source recovery checks."""

from __future__ import annotations

from literate_ai._filesystem import decode_stat_stamp
from literate_ai.contracts.identity import canonical_identity

from .retained_layout_source_observation import (
    _MAXIMUM_NODES,
    _matches,
    _placement_graph,
    _source_projection,
)


def recovery_frontiers(plan):
    frontier = (plan["initial_moved_count"], plan["initial_forest_published"])
    frontiers = [frontier]
    for step in plan["steps"]:
        old_count, old_published = frontier
        operation = step["operation"]
        if operation == "publish-forest":
            frontier = (old_count, True)
        elif operation == "return-forest":
            frontier = (old_count, False)
        elif operation == "finish-source-move":
            frontier = (old_count + 1, old_published)
        elif operation == "return-source-move":
            frontier = (old_count - 1, old_published)
        else:
            raise ValueError("Source recovery journal has an unknown step")
        frontiers.append(frontier)
    return frontiers


def recovery_graph(reservation, intent_data, document, progress):
    source, record = reservation.plan.to_dict(), reservation.to_dict()
    moves, forest = source["geometry"]["moves"], record["forest"]
    plan = document["reviewed_plan"]
    frontiers = recovery_frontiers(plan)
    if type(progress) is not int or not 0 <= progress < len(frontiers):
        raise ValueError("Source recovery progress exceeds its causal sequence")
    count, published = frontiers[progress]
    expected, digests, _ = _placement_graph(reservation, intent_data, count, published)
    initial = document["initial_observation"]
    starting = {
        row["path"]: decode_stat_stamp(row["physical"]) for row in initial["nodes"]
    }
    _, current_place = _source_projection(moves, count)
    _, initial_place = _source_projection(moves, plan["initial_moved_count"])
    expected = {name: starting.get(name, node) for name, node in expected.items()}
    for row in source["physical"]["nodes"]:
        expected[current_place(row["path"])] = starting[initial_place(row["path"])]
    staged = {}
    staged_start = {
        row["path"]: decode_stat_stamp(row["physical"])
        for row in initial.get("staged_forest_nodes", [])
    }
    if forest is not None:
        for row in forest["directories"]:
            name = forest["target"] + ("" if row["path"] == "." else "/" + row["path"])
            physical = (
                starting[name]
                if plan["initial_forest_published"]
                else staged_start.get(row["path"], decode_stat_stamp(row["physical"]))
            )
            if published:
                expected[name] = physical
            else:
                staged[row["path"]] = physical
    rules, staged_rules = {}, {}

    def changed_parent(name):
        parent = name.rpartition("/")[0] or "."
        if parent in expected:
            rules[parent] = "parent"
        elif forest is not None and not published:
            if parent == forest["target"]:
                relative = "."
            elif parent.startswith(forest["target"] + "/"):
                relative = parent[len(forest["target"]) + 1 :]
            else:
                raise ValueError("Source recovery causal parent is missing")
            if relative not in staged:
                raise ValueError("Source recovery causal staged parent is missing")
            staged_rules[relative] = "parent"
        else:
            raise ValueError("Source recovery causal parent is missing")

    renamed_inodes = set()
    moved_roots = set()
    move_by_coordinates = {(m["source"], m["target"]): m for m in moves}
    for step in plan["steps"][:progress]:
        operation = step["operation"]
        if operation in ("publish-forest", "return-forest"):
            changed_parent(forest["target"])
            if published:
                rules.setdefault(forest["target"], "renamed")
            else:
                staged_rules.setdefault(".", "renamed")
            continue
        move = move_by_coordinates.get((step["source"], step["target"]))
        if move is None:
            move = move_by_coordinates.get((step["target"], step["source"]))
        if move is None:
            raise ValueError("Source recovery step differs from original geometry")
        moved_roots.add(move["source"])
        if move["kind"] != "directory":
            renamed_inodes.add(starting[initial_place(move["source"])][:2])
        changed_parent(step["source"])
        changed_parent(step["target"])
    for row in source["physical"]["nodes"]:
        current = current_place(row["path"])
        if (
            row["path"] in moved_roots
            or decode_stat_stamp(row["physical"][:2]) in renamed_inodes
        ):
            rules.setdefault(current, "renamed")
    return expected, digests, rules, staged, staged_rules, count, published


def validate_saved_recovery_observation(
    reservation, intent_data, journal, saved, identity
):
    """Validate passive frame claims against only the predecessor's causal steps."""
    if (
        not isinstance(saved, dict)
        or set(saved)
        != {
            "schema",
            "project_root",
            "journal_identity",
            "direction",
            "progress",
            "complete",
            "moved_count",
            "forest_published",
            "nodes",
            "staged_forest_nodes",
            "live_custody_checked",
            "qualified",
        }
        or saved["schema"] != "literate-ai/initial-source-recovery-observation@1"
        or canonical_identity(saved).uri != identity
        or saved["project_root"] != reservation.plan.to_dict()["project_root"]
        or saved["journal_identity"] != journal.identity
        or saved["direction"] != journal.to_dict()["reviewed_plan"]["direction"]
        or saved["live_custody_checked"] is not False
        or saved["qualified"] is not False
    ):
        raise ValueError("Saved causal source observation scope differs")
    expected, _, rules, staged, staged_rules, count, published = recovery_graph(
        reservation, intent_data, journal.to_dict(), saved["progress"]
    )
    if (
        type(saved["moved_count"]) is not int
        or saved["moved_count"] != count
        or saved["forest_published"] is not published
        or saved["complete"]
        is not (saved["progress"] == len(journal.to_dict()["reviewed_plan"]["steps"]))
    ):
        raise ValueError("Saved causal source observation progress differs")
    for rows, nodes, changes in (
        (saved["nodes"], expected, rules),
        (saved["staged_forest_nodes"], staged, staged_rules),
    ):
        if (
            not isinstance(rows, list)
            or len(rows) != len(nodes)
            or len(rows) > _MAXIMUM_NODES
        ):
            raise ValueError("Saved causal source observation membership differs")
        for name, row in zip(sorted(nodes), rows, strict=True):
            if (
                not isinstance(row, dict)
                or set(row) != {"path", "physical"}
                or row["path"] != name
                or not isinstance(row["physical"], list)
                or len(row["physical"]) != 9
                or any(
                    not -(2**63) <= v < 2**63
                    for v in decode_stat_stamp(row["physical"])[2:]
                )
                or not _matches(
                    decode_stat_stamp(row["physical"]),
                    tuple(nodes[name]),
                    changes.get(name, "exact"),
                )
            ):
                raise ValueError(
                    "Saved causal source observation physical frame differs"
                )
