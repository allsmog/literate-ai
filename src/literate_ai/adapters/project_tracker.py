"""Read Git remotes from a working tree and classify the issue tracker."""

from __future__ import annotations

from pathlib import Path

from literate_ai.adapters._git import BuildError, run_git
from literate_ai.application.project_tracker import (
    GitRemote,
    exact_git_revision,
    inspect_remotes,
)
from literate_ai.projects import discover_project

_GIT_TIMEOUT_SECONDS = 30


class ProjectTrackerError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def inspect_project_tracker(path: Path) -> dict[str, object]:
    """Classify GitHub vs GitLab from Git remotes and name ``gh`` or ``glab``."""

    root = _git_work_tree(path)
    remotes = _list_remotes(root)
    inspect = inspect_remotes(remotes, revision=_head_revision(root))
    if inspect.forge == "ambiguous":
        raise ProjectTrackerError(
            "project.tracker_host_ambiguous",
            "Git remotes name both GitHub and GitLab; set origin to the tracker host",
        )
    payload = inspect.to_dict()
    project = discover_project(path)
    payload["project_root"] = str(project.root if project is not None else root)
    payload["git_root"] = str(root)
    payload["has_project"] = project is not None
    if project is not None:
        payload["project_file"] = project.context.manifest_path.relative_to(
            project.root
        ).as_posix()
    return payload


def _head_revision(root: Path) -> str | None:
    """Resolve an existing checkout HEAD to the immutable commit CI must inspect."""

    result = _run_git(
        root,
        "rev-parse",
        "--verify",
        "HEAD^{commit}",
        unavailable_message=(
            "git is required to resolve the checkout commit for CI inspection"
        ),
        timeout_message=(
            "the checkout commit could not be resolved before the tracker deadline"
        ),
    )
    if result.returncode != 0:
        return None
    try:
        revision = exact_git_revision(
            result.stdout.decode("ascii", errors="strict").strip()
        )
    except (UnicodeError, ValueError) as exc:
        raise ProjectTrackerError(
            "project.tracker_git_output_invalid",
            "git reported an invalid checkout commit",
        ) from exc
    return revision


def _git_work_tree(path: Path) -> Path:
    selected = path.expanduser().resolve()
    result = _run_git(
        selected,
        "rev-parse",
        "--show-toplevel",
        unavailable_message=(
            "git is required to read repository remotes from .git/config"
        ),
        timeout_message=(
            "git remotes could not be read before the tracker inspect deadline"
        ),
    )
    if result.returncode != 0:
        raise ProjectTrackerError(
            "project.tracker_not_a_git_repository",
            "tracker inspect requires a Git working tree so remotes can be read",
        )
    try:
        text = result.stdout.decode("utf-8", errors="strict").strip()
    except UnicodeError as exc:
        raise ProjectTrackerError(
            "project.tracker_git_output_invalid",
            "git reported a non-UTF-8 working tree path",
        ) from exc
    if not text:
        raise ProjectTrackerError(
            "project.tracker_not_a_git_repository",
            "tracker inspect requires a Git working tree so remotes can be read",
        )
    return Path(text)


def _list_remotes(root: Path) -> tuple[GitRemote, ...]:
    result = _run_git(
        root,
        "config",
        "--get-regexp",
        r"^remote\..+\.url$",
        unavailable_message=(
            "git is required to read repository remotes from .git/config"
        ),
        timeout_message=(
            "git remotes could not be read before the tracker inspect deadline"
        ),
    )
    if result.returncode not in {0, 1}:
        raise ProjectTrackerError(
            "project.tracker_git_failed",
            "git config could not list remote URLs",
        )
    remotes: list[GitRemote] = []
    try:
        text = result.stdout.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise ProjectTrackerError(
            "project.tracker_git_output_invalid",
            "git reported a non-UTF-8 remote URL",
        ) from exc
    for line in text.splitlines():
        key, separator, url = line.partition(" ")
        if not separator or not url.strip():
            continue
        prefix = "remote."
        suffix = ".url"
        if not key.startswith(prefix) or not key.endswith(suffix):
            continue
        name = key[len(prefix) : -len(suffix)]
        if name:
            remotes.append(GitRemote(name=name, url=url.strip()))
    remotes.sort(key=lambda remote: remote.name)
    return tuple(remotes)


def _run_git(
    root: Path,
    *arguments: str,
    unavailable_message: str,
    timeout_message: str,
):
    try:
        return run_git(
            root,
            *arguments,
            timeout_seconds=_GIT_TIMEOUT_SECONDS,
            allow_transport=False,
            allow_user_config=False,
            read_only=True,
            error_prefix="project_tracker_git",
        )
    except BuildError as exc:
        if exc.code.endswith("_timeout"):
            raise ProjectTrackerError(
                "project.tracker_git_timeout", timeout_message
            ) from exc
        if exc.code.endswith("_launch_failed"):
            raise ProjectTrackerError(
                "project.tracker_git_unavailable", unavailable_message
            ) from exc
        raise ProjectTrackerError(
            "project.tracker_git_failed", "git tracker inspection failed"
        ) from exc
