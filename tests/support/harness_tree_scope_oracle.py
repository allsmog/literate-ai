"""Test-only oracle: the five-invocation Git scope capture before 1.4.

``harness_tree._git_visible_scope`` now reads the cached, untracked, deleted and
stage listings in one tagged ``git ls-files`` walk. This module keeps the prior
implementation verbatim (separate ``--cached --others``, ``--deleted``, ignored
and ``--stage`` walks) so equivalence tests can compare both on the same tree.
It shares only the unchanged low-level helpers with the production module.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path, PurePosixPath

from literate_ai.adapters.harness_tree import (
    _minimal_roots,
    _relative_git_paths,
    _run_git,
    _safe_relative_path,
)


def oracle_git_visible_scope(root: Path) -> tuple[set[str], set[str]] | None:
    git = shutil.which("git")
    if git is None:
        return None
    top_result = _run_git(root, git, "rev-parse", "--show-toplevel")
    if top_result is None:
        return None
    try:
        top = Path(os.fsdecode(top_result.strip())).resolve()
        prefix_path = root.relative_to(top)
    except (UnicodeError, ValueError):
        return None
    prefix = prefix_path.as_posix() if prefix_path.parts else "."
    visible = _run_git(
        top,
        git,
        "ls-files",
        "-z",
        "--cached",
        "--others",
        "--exclude-standard",
        "--",
        prefix,
    )
    deleted = _run_git(top, git, "ls-files", "-z", "--deleted", "--", prefix)
    ignored = _run_git(
        top,
        git,
        "ls-files",
        "-z",
        "--others",
        "--ignored",
        "--exclude-standard",
        "--directory",
        "--",
        prefix,
    )
    if visible is None or deleted is None or ignored is None:
        return None
    deleted_paths = set(_relative_git_paths(deleted, prefix))
    paths = {
        path
        for path in _relative_git_paths(visible, prefix)
        if path not in deleted_paths
        and ((root / path).is_file() or (root / path).is_symlink())
    }
    excluded = {
        path.rstrip("/")
        for path in _relative_git_paths(ignored, prefix)
        if path.rstrip("/")
    }
    for gitlink in _oracle_gitlink_paths(top, root, prefix, git):
        child = root.joinpath(*PurePosixPath(gitlink).parts)
        if child.is_symlink() or not child.is_dir():
            continue
        child_top = _run_git(child, git, "rev-parse", "--show-toplevel")
        if child_top is None:
            continue
        try:
            if Path(os.fsdecode(child_top.strip())).resolve() != child.resolve():
                continue
        except (UnicodeError, OSError):
            continue
        child_scope = oracle_git_visible_scope(child)
        if child_scope is None:
            continue
        child_paths, child_excluded = child_scope
        paths.update(f"{gitlink}/{path}" for path in child_paths)
        excluded.update(f"{gitlink}/{path}" for path in child_excluded)
    return paths, _minimal_roots(excluded)


def _oracle_gitlink_paths(
    top: Path, root: Path, prefix: str, git: str
) -> tuple[str, ...]:
    staged = _run_git(top, git, "ls-files", "-z", "--stage", "--", prefix)
    if staged is None:
        raise ValueError("Git could not enumerate retained gitlinks")
    marker = "" if prefix == "." else f"{prefix}/"
    result = []
    for record in staged.split(b"\0"):
        if not record:
            continue
        metadata, separator, raw_path = record.partition(b"\t")
        if not separator or metadata.split(b" ", 1)[0] != b"160000":
            continue
        try:
            path = raw_path.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(
                "Git reported a non-portable retained gitlink path"
            ) from exc
        if marker:
            if not path.startswith(marker):
                continue
            path = path[len(marker) :]
        relative = _safe_relative_path(path)
        candidate = root.joinpath(*relative.parts)
        if candidate == root or not candidate.is_relative_to(root):
            raise ValueError("Git reported an unsafe retained gitlink path")
        result.append(relative.as_posix())
    return tuple(sorted(set(result)))
