"""Bind retained planning to the existing configured release-policy owner."""

from __future__ import annotations

from pathlib import Path

from literate_ai.adapters.retained_project_metadata import (
    read_retained_project_document,
)
from literate_ai.contracts import ContentIdentity
from literate_ai.contracts.retained_project import RetainedProjectManifest
from literate_ai.project_releases import (
    RELEASE_POLICY_FILE,
    ProjectReleaseError,
    ReleasePolicy,
    _release_policy_path,
    parse_configured_release_policy,
)
from literate_ai.projects import ProjectError, load_project


def read_retained_project_release_policy(
    root: Path, manifest: RetainedProjectManifest, expected_identity: ContentIdentity
) -> ReleasePolicy:
    members = [member for member in manifest.members if member.role == "release-policy"]
    try:
        project = load_project(root)
    except ProjectError as exc:
        raise ValueError("retained.release.invalid-policy: " + str(exc)) from exc
    if project.root != root.resolve(strict=True):
        raise ValueError("retained.release.configured-policy-mismatch")
    policy_path = project.context.framework_path(RELEASE_POLICY_FILE)
    expected_path = policy_path.relative_to(project.root).as_posix()
    if (
        len(members) != 1
        or members[0].path != expected_path
        or ContentIdentity.parse_uri("sha256:" + members[0].sha256) != expected_identity
    ):
        raise ValueError("retained.release.configured-policy-input-required")
    member = members[0]
    reviewed = read_retained_project_document(root, member, require_utf8=True)
    try:
        policy = parse_configured_release_policy(
            reviewed, project.definition.repository_policy
        )
        configured_path = _release_policy_path(project.root)
    except (ProjectReleaseError, ProjectError) as exc:
        raise ValueError("retained.release.invalid-policy: " + str(exc)) from exc
    if configured_path != policy_path:
        raise ValueError("retained.release.configured-policy-mismatch")
    if read_retained_project_document(root, member, require_utf8=True) != reviewed:
        raise ValueError("retained.release.policy-changed")
    return policy
