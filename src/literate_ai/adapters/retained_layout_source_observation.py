"""Complete no-follow observations of the recorded initial source move prefix.

Observations are passive data, never a lease or permission to resume execution.
Raw links are hashed without resolving their temporarily dangling coordinates.
Only the immutable original graph, metadata and reserved forest define members.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from literate_ai._filesystem import decode_stat_stamp, encode_stat_stamp
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes

from .exclusive_file import file_observation_stamp as _stamp
from .retained_layout_recovery import _RECORD_BYTES, _names, read_layout_recovery_intent
from .retained_layout_recovery_plan import _original
from .retained_layout_source_reservation import (
    StoredSourcePlacementReservation,
    _git,
    read_source_placement_reservation,
)
from .retained_project_inputs import _directory_access, _root

_MAXIMUM_NODES = 128000
_MAXIMUM_BYTES = 2 * 1024**3 + 129 * 1024**2


@dataclass(frozen=True, slots=True)
class SourcePlacementObservation:
    identity: str
    canonical_bytes: bytes

    def to_dict(self):
        return json.loads(self.canonical_bytes)


def _directory_identity(node):
    return node[:3] + node[7:]


def _matches(actual, expected, rule):
    if actual[4:6] != (0, 0) or expected[4:6] != (0, 0):
        return False
    if rule == "parent":
        return stat.S_ISDIR(actual[2]) and _directory_identity(
            actual
        ) == _directory_identity(expected)
    return actual == expected


def _content(parent, leaf, node, wanted):
    digest = hashlib.sha256()
    if stat.S_ISLNK(node[2]):
        raw = os.readlink(os.fsencode(leaf), dir_fd=parent)
        if len(raw) > 4096 or len(raw) != node[3]:
            raise ValueError("Source observation link exceeds its bound")
        digest.update(raw)
    elif stat.S_ISREG(node[2]):
        descriptor = os.open(
            leaf,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=parent,
        )
        try:
            if _stamp(os.fstat(descriptor)) != node:
                raise ValueError("Source observation opened node differs")
            size = 0
            while True:
                raw = os.read(descriptor, min(65536, node[3] + 1 - size))
                if not raw:
                    break
                size += len(raw)
                if size > node[3]:
                    raise ValueError("Source observation file grew")
                digest.update(raw)
            if size != node[3] or _stamp(os.fstat(descriptor)) != node:
                raise ValueError("Source observation file changed")
        finally:
            os.close(descriptor)
    else:
        raise ValueError("Source observation has an unsupported file kind")
    if digest.hexdigest() != wanted:
        raise ValueError("Source observation bytes differ")


def _scan_exact(root, expected, digests, rules, *, git=None):
    """Internal finite graph check; no recursive symlink traversal or pruning."""
    if "." not in expected or len(expected) > _MAXIMUM_NODES:
        raise ValueError("Source observation namespace exceeds its bound")
    if (
        sum(node[3] for node in expected.values() if not stat.S_ISDIR(node[2]))
        > _MAXIMUM_BYTES
    ):
        raise ValueError("Source observation payload exceeds its bound")
    children = {name: set() for name, node in expected.items() if stat.S_ISDIR(node[2])}
    for name in expected:
        if name != ".":
            parent, _, leaf = name.rpartition("/")
            if (parent or ".") not in children:
                raise ValueError("Source observation graph has no directory parent")
            children[parent or "."].add(leaf)
    if git is not None:
        children["."].add(".git")
    observed = {}
    with _directory_access(root) as access:
        for name in sorted(children, key=lambda n: (n.count("/"), n)):
            fd = access.directory(() if name == "." else tuple(name.split("/")))[0]
            if _names(fd, _MAXIMUM_NODES) != children[name]:
                raise ValueError("Source observation directory membership differs")
        for name, expected_node in sorted(expected.items()):
            if name == ".":
                node = _stamp(os.fstat(access.directory(())[0]))
            else:
                parent = access.parent(root / name)
                leaf = name.rsplit("/", 1)[-1]
                node = _stamp(os.stat(leaf, dir_fd=parent, follow_symlinks=False))
            if not _matches(node, tuple(expected_node), rules.get(name, "exact")):
                raise ValueError("Source observation physical node differs: " + name)
            if name in digests:
                _content(parent, leaf, node, digests[name])
            elif not stat.S_ISDIR(node[2]):
                raise ValueError("Source observation has no recorded file digest")
            observed[name] = node
        # Recheck every named node and directory membership, including handles
        # evicted from the bounded descriptor cache during the first pass.
        for name, node in observed.items():
            closing = (
                _stamp(os.fstat(access.directory(())[0]))
                if name == "."
                else _stamp(access.metadata(root / name))
            )
            if closing != node:
                raise ValueError("Source observation changed during closing checks")
        for name, wanted in children.items():
            fd = access.directory(() if name == "." else tuple(name.split("/")))[0]
            if (
                _names(fd, _MAXIMUM_NODES) != wanted
                or _stamp(os.fstat(fd)) != observed[name]
            ):
                raise ValueError(
                    "Source observation directory changed during closing checks"
                )
        access.require_current()
    return observed


def _exists(access, root, name):
    try:
        access.metadata(root / name)
    except FileNotFoundError:
        return False
    return True


def _close_namespace_frames(root, observed, *, digests=None, git=None):
    """Recheck custody, bytes and membership after inspecting other namespaces."""
    digests = {} if digests is None else digests
    children = {name: set() for name, node in observed.items() if stat.S_ISDIR(node[2])}
    for name in observed:
        if name != ".":
            parent, _, leaf = name.rpartition("/")
            children[parent or "."].add(leaf)
    if git is not None:
        children["."].add(".git")
    with _directory_access(root) as access:
        for name, expected in observed.items():
            actual = (
                _stamp(os.fstat(access.directory(())[0]))
                if name == "."
                else _stamp(access.metadata(root / name))
            )
            if actual != tuple(expected):
                raise ValueError(
                    "Source namespace changed during cross-namespace closing"
                )
            if not stat.S_ISDIR(actual[2]):
                if name not in digests:
                    raise ValueError("Source closing check requires a content hash")
                parent = access.parent(root / name)
                _content(parent, name.rsplit("/", 1)[-1], actual, digests[name])
        for name, wanted in children.items():
            descriptor = access.directory(
                () if name == "." else tuple(name.split("/"))
            )[0]
            if _names(descriptor, _MAXIMUM_NODES) != wanted or _stamp(
                os.fstat(descriptor)
            ) != tuple(observed[name]):
                raise ValueError(
                    "Source membership changed during cross-namespace closing"
                )
        access.require_current()


def validate_saved_source_observation(stored, intent_data, observation):
    """Check passive saved frames against original geometry, never current source.

    A record read after source rollback cannot use the ordinary forward observer.
    Both readers share the exact logical graph and narrow causal frame rules.
    """
    if type(stored) is not StoredSourcePlacementReservation:
        raise TypeError("Typed source reservation required")
    if type(observation) is not SourcePlacementObservation:
        raise TypeError("Typed source observation required")
    if (
        not isinstance(observation.canonical_bytes, bytes)
        or len(observation.canonical_bytes) > _RECORD_BYTES
    ):
        raise ValueError("Saved source observation exceeds its bound")
    document = observation.to_dict()
    if (
        not isinstance(document, dict)
        or set(document)
        != {
            "schema",
            "project_root",
            "reservation_identity",
            "forest_published",
            "moved_count",
            "complete",
            "nodes",
            "live_custody_checked",
            "qualified",
        }
        or canonical_json_bytes(document) != observation.canonical_bytes
        or canonical_identity(document).uri != observation.identity
        or document["schema"] != "literate-ai/initial-source-placement-observation@1"
        or document["project_root"] != stored.plan.to_dict()["project_root"]
        or document["reservation_identity"] != stored.identity
        or document["live_custody_checked"] is not False
        or document["qualified"] is not False
    ):
        raise ValueError("Saved source observation identity or scope differs")
    count, published = document["moved_count"], document["forest_published"]
    expected, _, rules = _placement_graph(stored, intent_data, count, published)
    complete = count == len(stored.plan.to_dict()["geometry"]["moves"]) and (
        stored.to_dict()["forest"] is None or published
    )
    rows = document["nodes"]
    if (
        document["complete"] is not complete
        or not isinstance(rows, list)
        or len(rows) != len(expected)
        or len(rows) > _MAXIMUM_NODES
    ):
        raise ValueError("Saved source observation membership differs")
    for name, row in zip(sorted(expected), rows, strict=True):
        if (
            not isinstance(row, dict)
            or set(row) != {"path", "physical"}
            or row["path"] != name
            or not isinstance(row["physical"], list)
            or len(row["physical"]) != 9
            or not _matches(
                decode_stat_stamp(row["physical"]),
                expected[name],
                rules.get(name, "exact"),
            )
        ):
            raise ValueError("Saved source observation physical frame differs")


def _source_projection(moves, count):
    selected = {row["source"]: row["target"] for row in moves[:count]}

    def placed(name):
        ancestor = name
        while ancestor:
            if ancestor in selected:
                return selected[ancestor] + name[len(ancestor) :]
            ancestor = ancestor.rpartition("/")[0]
        return name

    return selected, placed


def _placement_graph(stored, intent_data, count, published):
    """Derive current and historical frame checks from one immutable graph."""
    record, plan = stored.to_dict(), stored.plan.to_dict()
    original = _original(intent_data["source"]).namespace
    moves, forest = plan["geometry"]["moves"], record["forest"]
    if (
        type(count) is not int
        or not 0 <= count <= len(moves)
        or type(published) is not bool
        or (forest is None and published)
        or (forest is not None and count and not published)
    ):
        raise ValueError("Source observation prefix geometry is invalid")
    selected, placed = _source_projection(moves, count)

    expected = {".": decode_stat_stamp(plan["physical"]["root"])}
    original_nodes = {
        row["path"]: decode_stat_stamp(row["physical"])
        for row in plan["physical"]["nodes"]
    }
    expected.update((placed(name), node) for name, node in original_nodes.items())
    expected.update(
        (row["path"], decode_stat_stamp(row["physical"]))
        for row in record["extra_project_nodes"]
    )
    digests = {placed(member.path): member.sha256 for member in original.members}
    digests.update((row["path"], row["sha256"]) for row in intent_data["metadata"])
    digests.update(
        (row["path"], row["sha256"])
        for row in plan["runtime"]
        if row["state"] == "matching"
    )
    rules = {}
    # Record moved entries and their aliases; every file still requires its hash.
    aliases = {
        tuple(original_nodes[row["source"]][:2])
        for row in moves[:count]
        if row["kind"] != "directory"
    }
    for name, node in original_nodes.items():
        if name in selected or tuple(node[:2]) in aliases:
            rules[placed(name)] = "renamed"

    def parent_changed(name):
        rules[name.rpartition("/")[0] or "."] = "parent"

    if published:
        parent_changed(forest["target"])
        for row in forest["directories"]:
            name = forest["target"] + ("" if row["path"] == "." else "/" + row["path"])
            if name in expected:
                raise ValueError("Source observation forest overlaps original nodes")
            expected[name] = decode_stat_stamp(row["physical"])
            if row["path"] == ".":
                rules[name] = "renamed"
    for row in moves[:count]:
        parent_changed(row["source"])
        parent_changed(row["target"])
    return expected, digests, rules


def observe_source_placement(
    project_root: Path, stored: StoredSourcePlacementReservation
) -> SourcePlacementObservation:
    """Read a complete current prefix; saved observations confer no authority.

    Returned/rollback states intentionally refuse here. They require separate
    causal direction records identifying the reviewed return coordinates.
    """
    if type(stored) is not StoredSourcePlacementReservation:
        raise TypeError("Typed source reservation required")
    root = _root(Path(project_root))
    current = read_source_placement_reservation(
        root, stored.path, expected_identity=stored.identity
    )
    if current != stored:
        raise ValueError("Source observation reservation changed")
    record, plan = stored.to_dict(), stored.plan.to_dict()
    git = record["git_administration"]
    if canonical_json_bytes(_git(root)) != canonical_json_bytes(git):
        raise ValueError("Source observation Git administration differs")
    intent = read_layout_recovery_intent(
        Path(plan["intent_path"]),
        project_root=root,
        expected_identity=plan["intent_identity"],
    )
    moves, forest = plan["geometry"]["moves"], record["forest"]
    with _directory_access(root) as access:
        states = []
        for row in moves:
            old, new = (
                _exists(access, root, row["source"]),
                _exists(access, root, row["target"]),
            )
            if old == new:
                raise ValueError("Source observation move has ambiguous coordinates")
            states.append(new)
        count = sum(states)
        if states != [True] * count + [False] * (len(states) - count):
            raise ValueError("Source observation is not a recorded move prefix")
        published = forest is not None and _exists(access, root, forest["target"])
        access.require_current()
    if forest is not None:
        with _directory_access(stored.path) as access:
            staged = _exists(access, stored.path, "forest")
            if staged == published or (count and not published):
                raise ValueError("Source observation forest has ambiguous coordinates")
            access.require_current()
    expected, digests, rules = _placement_graph(
        stored, intent.to_dict(), count, bool(published)
    )
    observed = _scan_exact(root, expected, digests, rules, git=git)
    staged_observed = None
    if forest is not None and not published:
        staged_observed = _scan_exact(
            stored.path / "forest",
            {
                row["path"]: decode_stat_stamp(row["physical"])
                for row in forest["directories"]
            },
            {},
            {},
        )
    if canonical_json_bytes(_git(root)) != canonical_json_bytes(git):
        raise ValueError("Source observation Git administration changed")
    if (
        read_source_placement_reservation(
            root, stored.path, expected_identity=stored.identity
        )
        != stored
    ):
        raise ValueError("Source observation reservation changed during observation")
    _close_namespace_frames(root, observed, digests=digests, git=git)
    if staged_observed is not None:
        _close_namespace_frames(stored.path / "forest", staged_observed)
    document = {
        "schema": "literate-ai/initial-source-placement-observation@1",
        "project_root": str(root),
        "reservation_identity": stored.identity,
        "forest_published": bool(published),
        "moved_count": count,
        "complete": count == len(moves) and (forest is None or published),
        "nodes": [
            {"path": name, "physical": encode_stat_stamp(node)}
            for name, node in sorted(observed.items())
        ],
        "live_custody_checked": False,
        "qualified": False,
    }
    return SourcePlacementObservation(
        canonical_identity(document).uri, canonical_json_bytes(document)
    )
