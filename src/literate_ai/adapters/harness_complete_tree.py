"""Portable complete harness input evidence, without execution authority."""

from __future__ import annotations

import stat
from dataclasses import dataclass
from pathlib import Path

from literate_ai.contracts.identity import canonical_identity
from literate_ai.contracts.paths import canonical_relative_posix_path
from literate_ai.contracts.retained_project import (
    RetainedProjectLimits,
    RetainedProjectManifest,
    RetainedProjectMember,
    RetainedProjectTreePolicy,
)

from .retained_layout_inventory import _observe_namespace

COMPLETE_TREE_SCHEMA = "literate-ai/complete-harness-tree@1"
COMPLETE_SCOPE_SCHEMA = "literate-ai/retained-source-scope@2"
_OBSERVATION_SCOPE = canonical_identity({"complete-harness-observation": 1}).uri


def parents(paths):
    result = set()
    for path in paths:
        parent = path.rpartition("/")[0]
        while parent:
            result.add(parent)
            parent = parent.rpartition("/")[0]
    return result


@dataclass(frozen=True, slots=True)
class CompleteHarnessTree:
    """Exact portable bytes/modes/topology; physical custody is observed separately."""

    limits: RetainedProjectLimits
    root_mode: int
    members: tuple[RetainedProjectMember, ...]
    directories: tuple[str, ...]
    modes: tuple[tuple[str, int], ...]

    def __post_init__(self):
        if not isinstance(self.limits, RetainedProjectLimits):
            raise TypeError("Complete harness tree requires typed bounds")
        if type(self.root_mode) is not int or not 0 <= self.root_mode <= 0o7777:
            raise ValueError("Complete harness root mode is invalid")
        if type(self.members) is not tuple or any(
            not isinstance(member, RetainedProjectMember) or member.role != "retained"
            for member in self.members
        ):
            raise TypeError("Complete harness tree requires retained-only members")
        if type(self.directories) is not tuple or self.directories != tuple(
            sorted(set(self.directories))
        ):
            raise ValueError("Complete harness directories are not canonical")
        for path in self.directories:
            canonical_relative_posix_path(path, label="complete harness directory")
        if not parents(self.directories).issubset(self.directories):
            raise ValueError("Complete harness directory ancestry is incomplete")
        if self.members:
            # Reuse the bounded closed symlink/hardlink graph and case-sensitive
            # namespace contract, including all empty directories.
            _ = self.manifest
        elif len(self.directories) > self.limits.max_entries:
            raise ValueError("Complete harness empty tree exceeds its bound")
        if type(self.modes) is not tuple or any(
            type(row) is not tuple
            or len(row) != 2
            or not isinstance(row[0], str)
            or type(row[1]) is not int
            or not 0 <= row[1] <= 0o7777
            for row in self.modes
        ):
            raise ValueError("Complete harness exact modes are invalid")
        names = {member.path for member in self.members} | set(self.directories)
        modes = dict(self.modes)
        if self.modes != tuple(sorted(modes.items())) or set(modes) != names:
            raise ValueError("Complete harness modes do not cover its exact namespace")
        for member in self.members:
            if member.symlink_target is None and member.mode != (
                0o755 if modes[member.path] & 0o111 else 0o644
            ):
                raise ValueError("Complete harness normalized and exact modes disagree")
            if member.hardlink_target is not None and (
                modes[member.path] != modes[member.hardlink_target]
            ):
                raise ValueError("Complete harness hardlink modes disagree")

    @property
    def roots(self):
        return tuple(
            sorted(
                {
                    path.split("/", 1)[0]
                    for path in (
                        *self.directories,
                        *(member.path for member in self.members),
                    )
                }
            )
        )

    @property
    def manifest(self):
        if not self.members:
            return None
        return RetainedProjectManifest(
            self.roots,
            self.members,
            self.limits,
            self.directories,
            tree_policy=RetainedProjectTreePolicy(case_sensitive=True),
        )

    def to_dict(self):
        return {
            "schema": COMPLETE_TREE_SCHEMA,
            "limits": self.limits.to_dict(),
            "root_mode": self.root_mode,
            "members": [member.to_dict() for member in self.members],
            "directories": list(self.directories),
            "modes": [list(row) for row in self.modes],
        }

    @property
    def identity(self):
        return canonical_identity(self.to_dict()).uri

    @classmethod
    def from_dict(cls, value):
        if (
            not isinstance(value, dict)
            or set(value)
            != {"schema", "limits", "root_mode", "members", "directories", "modes"}
            or value["schema"] != COMPLETE_TREE_SCHEMA
        ):
            raise ValueError("Complete harness tree fields differ")
        if any(
            type(value[key]) is not list for key in ("members", "directories", "modes")
        ):
            raise ValueError("Complete harness tree lists are invalid")
        return cls(
            RetainedProjectLimits.from_dict(value["limits"]),
            value["root_mode"],
            tuple(RetainedProjectMember.from_dict(row) for row in value["members"]),
            tuple(value["directories"]),
            tuple(tuple(row) for row in value["modes"]),
        )

    @classmethod
    def from_namespace(cls, namespace):
        return cls(
            namespace.limits,
            stat.S_IMODE(namespace.root_stamp[2]),
            namespace.members,
            namespace.directories,
            namespace.modes,
        )


def complete_scope(tree):
    if type(tree) is not CompleteHarnessTree:
        raise TypeError("Typed complete harness tree required")
    return {
        "schema": COMPLETE_SCOPE_SCHEMA,
        "policy": "complete-retained-namespace@1",
        "tree": tree.to_dict(),
        "tree_identity": tree.identity,
    }


def tree_from_scope(scope):
    if (
        not isinstance(scope, dict)
        or set(scope) != {"schema", "policy", "tree", "tree_identity"}
        or scope["schema"] != COMPLETE_SCOPE_SCHEMA
        or scope["policy"] != "complete-retained-namespace@1"
    ):
        raise ValueError("Complete harness source scope fields differ")
    tree = CompleteHarnessTree.from_dict(scope["tree"])
    if tree.identity != scope["tree_identity"]:
        raise ValueError("Complete harness source scope hash differs")
    return tree


def observe_complete_namespace(root, limits):
    """Observe all disposable nodes, including ignored files and Git-shaped inputs."""
    return _observe_namespace(
        Path(root),
        frozenset(),
        _OBSERVATION_SCOPE,
        limits,
        preserve_project_git_administration=False,
    )


def observe_complete_harness_tree(root, scope):
    """Separate recorded inputs from bounded post-command artifacts.

    Source membership was checked on the project before copying. Here new output
    files are artifacts; recorded input bytes, types, modes and links still have
    to agree across direct and wrapper runs.
    """
    expected = tree_from_scope(scope)
    current = observe_complete_namespace(root, expected.limits)
    actual = CompleteHarnessTree.from_namespace(current)
    members = {member.path: member for member in current.members}
    modes = dict(current.modes)
    rows = []
    missing = total = 0
    for member in expected.members:
        found = members.get(member.path)
        if found is None:
            rows.append({"path": member.path, "kind": "missing"})
            missing += 1
        else:
            rows.append({"member": found.to_dict(), "mode": modes[found.path]})
            total += found.size
    current_directories = set(current.directories)
    directory_rows = [
        {"path": path, "mode": modes[path] if path in current_directories else None}
        for path in expected.directories
    ]
    source_identity = canonical_identity(
        {
            "schema": "literate-ai/complete-harness-source-observation@1",
            "root_mode": actual.root_mode,
            "members": rows,
            "directories": directory_rows,
        }
    ).uri
    return {
        "source_tree": {
            "identity": source_identity,
            "file_count": len(rows) - missing,
            "missing_count": missing,
            "total_bytes": total,
            "scope": "complete-recorded-source",
        },
        "tree": {
            "identity": actual.identity,
            "file_count": len(current.members),
            "missing_count": 0,
            "total_bytes": sum(member.size for member in current.members),
            "scope": "complete-post-command-artifacts",
            "excluded": [],
        },
        "excluded": [],
    }
