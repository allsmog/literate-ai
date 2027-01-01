"""Project-owned release policy schema, parsing, and version authority reading."""

from __future__ import annotations

import json
import os
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from packaging.version import InvalidVersion, Version

from literate_ai.adapters.release_readme import ReadmeLatestReleasePolicy
from literate_ai.contracts import SemanticVersion, canonical_identity
from literate_ai.projects import (
    PROJECT_FILENAME,
    ProjectConfigurationStore,
    ProjectError,
    discover_project,
)
from literate_ai.release_qualification import (
    ReleaseQualificationError,
    ReleaseQualificationPolicy,
)

RELEASE_POLICY_FILE = "literate.release.json"
RELEASE_POLICY_SCHEMA = "literate-ai/release-policy@2"
LEGACY_RELEASE_POLICY_SCHEMA = "literate-ai/release-policy@1"

_RELATIVE_PATH = re.compile(r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$))[A-Za-z0-9._/-]+$")
_PYTHON_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
_QUOTED_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CARGO_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]*$")
_REMOTE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_TAG_PREFIX = re.compile(r"[A-Za-z0-9._-]*")
_COLLATERAL_RESOURCE_ID = re.compile(r"[A-Za-z0-9_-]{10,256}")
_MAJOR_MINOR = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_RELEASE_LINE = re.compile(r"^release/(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.x$")
_RELEASE_ENGINEER = re.compile(r"^- `([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))`$")
_GOAL_ID = re.compile(r"^[A-Z][A-Z0-9-]*-[0-9]+$")
_BRANCH_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")


class ProjectReleaseError(RuntimeError):
    """A release phase could not preserve its declared authority boundary."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class VersionBinding:
    path: str
    format: str
    selectors: tuple[str, ...]

    @classmethod
    def from_dict(cls, value: object, *, path: str) -> VersionBinding:
        data = _mapping(value, path)
        _keys(data, path, {"path", "format", "selectors"})
        relative = _relative_path(data["path"], f"{path}.path")
        format_name = _string(data["format"], f"{path}.format")
        if format_name not in {
            "json-pointer",
            "python-constant",
            "quoted-constant",
            "cargo-lock-package",
        }:
            _fail(
                f"{path}.format",
                "must be json-pointer, python-constant, quoted-constant, "
                "or cargo-lock-package",
            )
        selectors = _strings(data["selectors"], f"{path}.selectors", minimum=1)
        if len(set(selectors)) != len(selectors):
            _fail(f"{path}.selectors", "selectors must be unique")
        if format_name == "json-pointer":
            if any(not item.startswith("/") or item == "/" for item in selectors):
                _fail(f"{path}.selectors", "JSON selectors must be non-root pointers")
        elif format_name == "cargo-lock-package":
            if any(not _CARGO_NAME.fullmatch(item) for item in selectors):
                _fail(f"{path}.selectors", "Cargo selectors must be package names")
        else:
            names = _QUOTED_NAME if format_name == "quoted-constant" else _PYTHON_NAME
            if any(not names.fullmatch(item) for item in selectors):
                _fail(f"{path}.selectors", "constant selectors must be names")
        return cls(relative, format_name, selectors)

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "format": self.format,
            "selectors": list(self.selectors),
        }


@dataclass(frozen=True, slots=True)
class ReleaseContributionsPolicy:
    current_milestone: str
    roadmap_goal_manifest: str | None = None

    @classmethod
    def from_dict(cls, value: object, *, path: str) -> ReleaseContributionsPolicy:
        data = _mapping(value, path)
        manifest_raw = data.pop("roadmap_goal_manifest", None)
        _keys(data, path, {"current_milestone"})
        milestone = _string(data["current_milestone"], f"{path}.current_milestone")
        remainder = milestone.replace("{version}", "")
        if milestone.count("{version}") > 1 or "{" in remainder or "}" in remainder:
            _fail(
                f"{path}.current_milestone",
                "must be a literal milestone or contain one {version} placeholder",
            )
        manifest = (
            None
            if manifest_raw is None
            else _relative_path(manifest_raw, f"{path}.roadmap_goal_manifest")
        )
        return cls(milestone, manifest)

    def to_dict(self) -> dict[str, str]:
        return {
            "current_milestone": self.current_milestone,
            **(
                {"roadmap_goal_manifest": self.roadmap_goal_manifest}
                if self.roadmap_goal_manifest is not None
                else {}
            ),
        }


@dataclass(frozen=True, slots=True)
class ScopeOverrideRecord:
    """Explicit directing-user scope override for a frozen release train (ADR 0085)."""

    goal_id: str
    approved_by: str
    approval_reference: str
    reason: str

    @classmethod
    def from_dict(cls, value: object, *, path: str) -> ScopeOverrideRecord:
        data = _mapping(value, path)
        _keys(data, path, {"id", "approved_by", "approval_reference", "reason"})
        goal_id = _string(data["id"], f"{path}.id")
        if _GOAL_ID.fullmatch(goal_id) is None:
            _fail(f"{path}.id", "must be a canonical roadmap goal ID")
        approved_by = _string(data["approved_by"], f"{path}.approved_by")
        if approved_by != "user":
            _fail(
                f"{path}.approved_by",
                "scope overrides require directing-user approval ('user')",
            )
        approval_reference = _string(
            data["approval_reference"], f"{path}.approval_reference"
        )
        reason = _string(data["reason"], f"{path}.reason")
        return cls(goal_id, approved_by, approval_reference, reason)

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.goal_id,
            "approved_by": self.approved_by,
            "approval_reference": self.approval_reference,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class ReleaseScopeFreezePolicy:
    """Scope-freeze baseline and approved override records per release train."""

    frozen_releases: dict[str, tuple[str, ...]]
    approved_overrides: dict[str, tuple[ScopeOverrideRecord, ...]]
    enforce_on_existing_release_line: bool = True
    default_next_milestone: str | None = None

    @classmethod
    def from_dict(cls, value: object, *, path: str) -> ReleaseScopeFreezePolicy:
        data = _mapping(value, path)
        allowed_keys = {
            "frozen_releases",
            "approved_overrides",
            "enforce_on_existing_release_line",
            "default_next_milestone",
        }
        unknown = sorted(set(data) - allowed_keys)
        if unknown:
            _fail(path, f"unexpected fields: {', '.join(unknown)}")
        frozen_raw = data.get("frozen_releases", {})
        frozen_map = _mapping(frozen_raw, f"{path}.frozen_releases")
        frozen_releases: dict[str, tuple[str, ...]] = {}
        for release_key, goals_raw in sorted(frozen_map.items()):
            goals = _strings(
                goals_raw, f"{path}.frozen_releases.{release_key}", minimum=0
            )
            if len(set(goals)) != len(goals) or any(
                _GOAL_ID.fullmatch(g) is None for g in goals
            ):
                _fail(
                    f"{path}.frozen_releases.{release_key}",
                    "must contain unique canonical roadmap goal IDs",
                )
            frozen_releases[release_key] = goals
        overrides_raw = data.get("approved_overrides", {})
        overrides_map = _mapping(overrides_raw, f"{path}.approved_overrides")
        approved_overrides: dict[str, tuple[ScopeOverrideRecord, ...]] = {}
        for release_key, entries_raw in sorted(overrides_map.items()):
            if not isinstance(entries_raw, list):
                _fail(
                    f"{path}.approved_overrides.{release_key}",
                    "must be an array of scope override records",
                )
            parsed_overrides = tuple(
                ScopeOverrideRecord.from_dict(
                    item, path=f"{path}.approved_overrides.{release_key}[{idx}]"
                )
                for idx, item in enumerate(entries_raw)
            )
            override_ids = [item.goal_id for item in parsed_overrides]
            if len(set(override_ids)) != len(override_ids):
                _fail(
                    f"{path}.approved_overrides.{release_key}",
                    "override goal IDs must be unique",
                )
            approved_overrides[release_key] = parsed_overrides
        enforce = data.get("enforce_on_existing_release_line", True)
        if not isinstance(enforce, bool):
            _fail(f"{path}.enforce_on_existing_release_line", "must be boolean")
        default_next_raw = data.get("default_next_milestone")
        default_next = (
            None
            if default_next_raw is None
            else _string(default_next_raw, f"{path}.default_next_milestone")
        )
        return cls(
            frozen_releases=frozen_releases,
            approved_overrides=approved_overrides,
            enforce_on_existing_release_line=enforce,
            default_next_milestone=default_next,
        )

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "frozen_releases": {
                k: list(v) for k, v in sorted(self.frozen_releases.items())
            },
            "approved_overrides": {
                k: [item.to_dict() for item in v]
                for k, v in sorted(self.approved_overrides.items())
            },
            "enforce_on_existing_release_line": self.enforce_on_existing_release_line,
        }
        if self.default_next_milestone is not None:
            result["default_next_milestone"] = self.default_next_milestone
        return result


@dataclass(frozen=True, slots=True)
class ReleaseTrainPolicy:
    """Bounded release-train policy (ADR 0085): WIP caps, freeze, parallel lines."""

    max_blocking_goals: int | None = None
    applies_to_releases_at_or_after: str | None = None
    scope_freeze: ReleaseScopeFreezePolicy | None = None
    collateral_opt_in_releases: tuple[str, ...] = ()
    parallel_release_lines: bool = True
    roadmap_goal_manifest: str | None = None

    @classmethod
    def from_dict(cls, value: object, *, path: str) -> ReleaseTrainPolicy:
        data = _mapping(value, path)
        allowed_keys = {
            "max_blocking_goals",
            "applies_to_releases_at_or_after",
            "scope_freeze",
            "collateral_opt_in_releases",
            "parallel_release_lines",
            "roadmap_goal_manifest",
        }
        unknown = sorted(set(data) - allowed_keys)
        if unknown:
            _fail(path, f"unexpected fields: {', '.join(unknown)}")
        max_blocking = data.get("max_blocking_goals")
        if max_blocking is not None and (
            type(max_blocking) is not int or not 1 <= max_blocking <= 1000
        ):
            _fail(
                f"{path}.max_blocking_goals",
                "must be an integer between 1 and 1000",
            )
        applies_floor_raw = data.get("applies_to_releases_at_or_after")
        applies_floor = (
            None
            if applies_floor_raw is None
            else _string(applies_floor_raw, f"{path}.applies_to_releases_at_or_after")
        )
        scope_freeze_raw = data.get("scope_freeze")
        scope_freeze = (
            None
            if scope_freeze_raw is None
            else ReleaseScopeFreezePolicy.from_dict(
                scope_freeze_raw, path=f"{path}.scope_freeze"
            )
        )
        opt_in_raw = data.get("collateral_opt_in_releases", ())
        opt_in = (
            ()
            if opt_in_raw == ()
            else _strings(opt_in_raw, f"{path}.collateral_opt_in_releases", minimum=0)
        )
        if len(set(opt_in)) != len(opt_in):
            _fail(
                f"{path}.collateral_opt_in_releases",
                "opt-in release versions must be unique",
            )
        parallel = data.get("parallel_release_lines", True)
        if not isinstance(parallel, bool):
            _fail(f"{path}.parallel_release_lines", "must be boolean")
        manifest_raw = data.get("roadmap_goal_manifest")
        manifest = (
            None
            if manifest_raw is None
            else _relative_path(manifest_raw, f"{path}.roadmap_goal_manifest")
        )
        return cls(
            max_blocking_goals=max_blocking,
            applies_to_releases_at_or_after=applies_floor,
            scope_freeze=scope_freeze,
            collateral_opt_in_releases=opt_in,
            parallel_release_lines=parallel,
            roadmap_goal_manifest=manifest,
        )

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "parallel_release_lines": self.parallel_release_lines,
        }
        if self.max_blocking_goals is not None:
            result["max_blocking_goals"] = self.max_blocking_goals
        if self.applies_to_releases_at_or_after is not None:
            result["applies_to_releases_at_or_after"] = (
                self.applies_to_releases_at_or_after
            )
        if self.scope_freeze is not None:
            result["scope_freeze"] = self.scope_freeze.to_dict()
        if self.collateral_opt_in_releases:
            result["collateral_opt_in_releases"] = list(self.collateral_opt_in_releases)
        if self.roadmap_goal_manifest is not None:
            result["roadmap_goal_manifest"] = self.roadmap_goal_manifest
        return result


@dataclass(frozen=True, slots=True)
class ReleaseCollateralPolicy:
    name: str
    ecosystem: str
    required_for: tuple[str, ...]
    presentation_path: str
    narrative_path: str
    verification_report_path: str
    publication_receipt_path: str
    presentation_resource_id: str
    narrative_resource_id: str
    opt_in_releases: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, value: object, *, path: str) -> ReleaseCollateralPolicy:
        data = _mapping(value, path)
        opt_in_raw = data.pop("opt_in_releases", None)
        _keys(
            data,
            path,
            {
                "kind",
                "name",
                "ecosystem",
                "required_for",
                "artifacts",
                "verification_report",
                "publication_receipt",
                "resources",
            },
        )
        if data["kind"] != "document-pair":
            _fail(f"{path}.kind", "only document-pair is currently supported")
        required_for = _strings(data["required_for"], f"{path}.required_for")
        allowed_classes = {"initial", "minor", "major"}
        if (
            len(set(required_for)) != len(required_for)
            or not set(required_for) <= allowed_classes
        ):
            _fail(
                f"{path}.required_for",
                "must contain unique initial, minor, or major release classes",
            )
        opt_in_releases: tuple[str, ...] = ()
        if opt_in_raw is not None:
            opt_in_releases = _strings(opt_in_raw, f"{path}.opt_in_releases", minimum=0)
            if len(set(opt_in_releases)) != len(opt_in_releases):
                _fail(
                    f"{path}.opt_in_releases",
                    "opt-in release versions must be unique",
                )
        artifacts = _mapping(data["artifacts"], f"{path}.artifacts")
        _keys(artifacts, f"{path}.artifacts", {"presentation", "narrative"})
        resources = _mapping(data["resources"], f"{path}.resources")
        _keys(resources, f"{path}.resources", {"presentation", "narrative"})
        resource_ids = tuple(
            _string(resources[member], f"{path}.resources.{member}")
            for member in ("presentation", "narrative")
        )
        if any(
            _COLLATERAL_RESOURCE_ID.fullmatch(resource_id) is None
            for resource_id in resource_ids
        ):
            _fail(f"{path}.resources", "resource IDs must be opaque safe identifiers")
        return cls(
            _string(data["name"], f"{path}.name"),
            _string(data["ecosystem"], f"{path}.ecosystem"),
            required_for,
            _relative_path(artifacts["presentation"], f"{path}.artifacts.presentation"),
            _relative_path(artifacts["narrative"], f"{path}.artifacts.narrative"),
            _relative_path(data["verification_report"], f"{path}.verification_report"),
            _relative_path(data["publication_receipt"], f"{path}.publication_receipt"),
            resource_ids[0],
            resource_ids[1],
            opt_in_releases,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": "document-pair",
            "name": self.name,
            "ecosystem": self.ecosystem,
            "required_for": list(self.required_for),
            **(
                {"opt_in_releases": list(self.opt_in_releases)}
                if self.opt_in_releases
                else {}
            ),
            "artifacts": {
                "presentation": self.presentation_path,
                "narrative": self.narrative_path,
            },
            "verification_report": self.verification_report_path,
            "publication_receipt": self.publication_receipt_path,
            "resources": {
                "presentation": self.presentation_resource_id,
                "narrative": self.narrative_resource_id,
            },
        }


@dataclass(frozen=True, slots=True)
class ReleasePolicy:
    schema: str
    version_scheme: str
    version_authority: VersionBinding
    version_mirrors: tuple[VersionBinding, ...]
    allowed_transitions: tuple[str, ...]
    gate_argv: tuple[str, ...]
    gate_timeout_seconds: int
    changelog_path: str
    unreleased_heading: str
    tag_prefix: str
    signed_tag: bool
    remote: str
    provider_kind: str | None
    provider_repository: str | None
    documentation_authority_paths: tuple[str, ...]
    default_branch: str | None
    contributions: ReleaseContributionsPolicy | None
    collateral: tuple[ReleaseCollateralPolicy, ...]
    artifact_gate: dict[str, Any] | None = None
    authenticated_receipt: dict[str, Any] | None = None
    qualification: ReleaseQualificationPolicy | None = None
    readme_latest_release: ReadmeLatestReleasePolicy | None = None
    release_train: ReleaseTrainPolicy | None = None

    @classmethod
    def from_dict(
        cls,
        value: object,
        *,
        evidence_validator: Callable[[object], Any] | None = None,
    ) -> ReleasePolicy:
        data = _mapping(value, "release_policy")
        # Optional: absent in existing/downstream policies, which stay valid
        # unchanged. Present here so litai release prepare can atomically
        # refresh a stale documentation-authority marker in the same
        # declared-scope commit as the version bump (see #55).
        documentation_authority_raw = data.pop("documentation_authority", None)
        # Optional: absent in existing/downstream policies, which stay valid
        # unchanged (feature is opt-in). When present, publish_release()
        # automatically advances this branch's version past whichever
        # release it just published, whenever that release landed on a
        # different branch -- see advance_default_branch_version()'s
        # docstring for why this matters.
        default_branch_raw = data.pop("default_branch", None)
        contributions_raw = data.pop("contributions", None)
        collateral_raw = data.pop("collateral", None)
        artifact_gate = data.pop("artifact_gate", None)
        authenticated_receipt = data.pop("authenticated_receipt", None)
        # Optional: the platforms and actions a release must cover, and when CI
        # is required to cover them (see literate_ai.release_qualification).
        qualification_raw = data.pop("qualification", None)
        readme_raw = data.pop("readme_latest_release", None)
        release_train_raw = data.pop("release_train", None)
        if authenticated_receipt is not None:
            if evidence_validator is not None:
                try:
                    authenticated_receipt = evidence_validator(authenticated_receipt)
                except (ValueError, TypeError) as exc:
                    _fail("release_policy.authenticated_receipt", str(exc))
            else:
                authenticated_receipt = _mapping(
                    authenticated_receipt, "release_policy.authenticated_receipt"
                )
        if artifact_gate is not None:
            artifact_gate = _mapping(artifact_gate, "release_policy.artifact_gate")
            _keys(
                artifact_gate,
                "release_policy.artifact_gate",
                {
                    "argv",
                    "timeout_seconds",
                    "manifest",
                    "required_roles",
                },
            )
            _strings(artifact_gate["argv"], "artifact_gate.argv", minimum=1)
            roles = _strings(
                artifact_gate["required_roles"],
                "artifact_gate.required_roles",
                minimum=1,
            )
            if len(set(roles)) != len(roles):
                _fail("artifact_gate.required_roles", "roles must be unique")
            _relative_path(artifact_gate["manifest"], "artifact_gate.manifest")
            timeout = artifact_gate["timeout_seconds"]
            if type(timeout) is not int or not 1 <= timeout <= 604800:
                _fail(
                    "artifact_gate.timeout_seconds",
                    "must be an integer from 1 to 604800",
                )
        _keys(
            data,
            "release_policy",
            {
                "schema",
                "version_scheme",
                "version_authority",
                "version_mirrors",
                "allowed_transitions",
                "gate",
                "changelog",
                "tag",
                "remote",
                "provider",
            },
        )
        schema = data["schema"]
        if schema not in {RELEASE_POLICY_SCHEMA, LEGACY_RELEASE_POLICY_SCHEMA}:
            _fail(
                "release_policy.schema",
                f"must be {RELEASE_POLICY_SCHEMA} or {LEGACY_RELEASE_POLICY_SCHEMA}",
            )
        version_scheme = _string(
            data["version_scheme"], "release_policy.version_scheme"
        )
        if version_scheme not in {"semver", "pep440"}:
            _fail("release_policy.version_scheme", "must be semver or pep440")
        authority = VersionBinding.from_dict(
            data["version_authority"], path="release_policy.version_authority"
        )
        mirrors_raw = data["version_mirrors"]
        if not isinstance(mirrors_raw, list):
            _fail("release_policy.version_mirrors", "must be an array")
        mirrors = tuple(
            VersionBinding.from_dict(
                item, path=f"release_policy.version_mirrors[{index}]"
            )
            for index, item in enumerate(mirrors_raw)
        )
        bindings = (authority, *mirrors)
        paths = tuple(item.path for item in bindings)
        if len(set(paths)) != len(paths):
            _fail("release_policy.version_mirrors", "binding paths must be unique")
        transitions = _strings(
            data["allowed_transitions"],
            "release_policy.allowed_transitions",
            minimum=1,
        )
        allowed = {"patch", "minor", "major", "prerelease", "explicit"}
        if len(set(transitions)) != len(transitions) or not set(transitions) <= allowed:
            _fail(
                "release_policy.allowed_transitions",
                "must contain unique supported transitions",
            )
        gate = _mapping(data["gate"], "release_policy.gate")
        _keys(gate, "release_policy.gate", {"argv", "timeout_seconds"})
        gate_argv = _strings(gate["argv"], "release_policy.gate.argv", minimum=1)
        timeout = gate["timeout_seconds"]
        if (
            not isinstance(timeout, int)
            or isinstance(timeout, bool)
            or not 1 <= timeout <= 604800
        ):
            _fail(
                "release_policy.gate.timeout_seconds",
                "must be an integer from 1 to 604800",
            )
        changelog = _mapping(data["changelog"], "release_policy.changelog")
        _keys(changelog, "release_policy.changelog", {"path", "unreleased_heading"})
        changelog_path = _relative_path(
            changelog["path"], "release_policy.changelog.path"
        )
        if changelog_path in paths:
            _fail(
                "release_policy.changelog.path",
                "must be distinct from every version binding path",
            )
        heading = _string(
            changelog["unreleased_heading"],
            "release_policy.changelog.unreleased_heading",
        )
        if not heading.startswith("## "):
            _fail(
                "release_policy.changelog.unreleased_heading",
                "must be a level-two Markdown heading",
            )
        tag = _mapping(data["tag"], "release_policy.tag")
        _keys(tag, "release_policy.tag", {"prefix", "signed"})
        prefix = _string(tag["prefix"], "release_policy.tag.prefix", allow_empty=True)
        if not _TAG_PREFIX.fullmatch(prefix):
            _fail("release_policy.tag.prefix", "contains unsupported characters")
        signed = tag["signed"]
        if not isinstance(signed, bool):
            _fail("release_policy.tag.signed", "must be boolean")
        remote = _string(data["remote"], "release_policy.remote")
        if not _REMOTE.fullmatch(remote):
            _fail("release_policy.remote", "must be a portable Git remote name")
        provider = data["provider"]
        provider_kind: str | None = None
        provider_repository: str | None = None
        if provider is not None:
            provider_data = _mapping(provider, "release_policy.provider")
            _keys(provider_data, "release_policy.provider", {"kind", "repository"})
            provider_kind = _string(
                provider_data["kind"], "release_policy.provider.kind"
            )
            if provider_kind != "github":
                _fail(
                    "release_policy.provider.kind", "only github is currently supported"
                )
            provider_repository = _string(
                provider_data["repository"], "release_policy.provider.repository"
            )
            if not _REPOSITORY.fullmatch(provider_repository):
                _fail(
                    "release_policy.provider.repository",
                    "must be an owner/repository name",
                )
        documentation_authority_paths: tuple[str, ...] = ()
        if documentation_authority_raw is not None:
            documentation_authority_paths = tuple(
                _relative_path(item, f"release_policy.documentation_authority[{index}]")
                for index, item in enumerate(
                    _strings(
                        documentation_authority_raw,
                        "release_policy.documentation_authority",
                    )
                )
            )
            if len(set(documentation_authority_paths)) != len(
                documentation_authority_paths
            ):
                _fail(
                    "release_policy.documentation_authority",
                    "paths must be unique",
                )
        default_branch: str | None = None
        if default_branch_raw is not None:
            default_branch = _string(
                default_branch_raw, "release_policy.default_branch"
            )
            if not _BRANCH_NAME.fullmatch(default_branch):
                _fail(
                    "release_policy.default_branch",
                    "branch name is not a safe identifier",
                )
        contributions = (
            None
            if contributions_raw is None
            else ReleaseContributionsPolicy.from_dict(
                contributions_raw, path="release_policy.contributions"
            )
        )
        collateral: tuple[ReleaseCollateralPolicy, ...] = ()
        if collateral_raw is not None:
            if not isinstance(collateral_raw, list):
                _fail("release_policy.collateral", "must be an array")
            collateral = tuple(
                ReleaseCollateralPolicy.from_dict(
                    item, path=f"release_policy.collateral[{index}]"
                )
                for index, item in enumerate(collateral_raw)
            )
            names = tuple(item.name for item in collateral)
            if len(names) != len(set(names)):
                _fail("release_policy.collateral", "deliverable names must be unique")
        qualification = None
        if qualification_raw is not None:
            try:
                qualification = ReleaseQualificationPolicy.from_dict(
                    qualification_raw, gate_argv=gate_argv
                )
            except ReleaseQualificationError as exc:
                _fail("release_policy.qualification", str(exc))
        readme = None
        if readme_raw is not None:
            if schema != RELEASE_POLICY_SCHEMA or provider_kind != "github":
                _fail(
                    "release_policy.readme_latest_release",
                    "requires policy @2 and GitHub",
                )
            try:
                readme = ReadmeLatestReleasePolicy.from_dict(readme_raw)
            except (ValueError, TypeError) as exc:
                _fail("release_policy.readme_latest_release", str(exc))
        release_train = None
        if release_train_raw is not None:
            if schema != RELEASE_POLICY_SCHEMA:
                _fail(
                    "release_policy.release_train",
                    "requires policy @2",
                )
            release_train = ReleaseTrainPolicy.from_dict(
                release_train_raw, path="release_policy.release_train"
            )
        return cls(
            schema,
            version_scheme,
            authority,
            mirrors,
            transitions,
            gate_argv,
            timeout,
            changelog_path,
            heading,
            prefix,
            signed,
            remote,
            provider_kind,
            provider_repository,
            documentation_authority_paths,
            default_branch,
            contributions,
            collateral,
            artifact_gate,
            authenticated_receipt,
            qualification,
            readme,
            release_train,
        )

    @property
    def identity(self) -> str:
        return canonical_identity(self.to_dict()).uri

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "version_scheme": self.version_scheme,
            "version_authority": self.version_authority.to_dict(),
            "version_mirrors": [item.to_dict() for item in self.version_mirrors],
            "allowed_transitions": list(self.allowed_transitions),
            "gate": {
                "argv": list(self.gate_argv),
                "timeout_seconds": self.gate_timeout_seconds,
            },
            "changelog": {
                "path": self.changelog_path,
                "unreleased_heading": self.unreleased_heading,
            },
            "tag": {"prefix": self.tag_prefix, "signed": self.signed_tag},
            "remote": self.remote,
            "provider": (
                None
                if self.provider_kind is None
                else {
                    "kind": self.provider_kind,
                    "repository": self.provider_repository,
                }
            ),
            "documentation_authority": list(self.documentation_authority_paths),
            **(
                {"artifact_gate": self.artifact_gate}
                if self.artifact_gate is not None
                else {}
            ),
            **(
                {"readme_latest_release": self.readme_latest_release.to_dict()}
                if self.readme_latest_release is not None
                else {}
            ),
            **(
                {"qualification": self.qualification.to_dict()}
                if self.qualification is not None
                else {}
            ),
            **(
                {"authenticated_receipt": self.authenticated_receipt}
                if self.authenticated_receipt is not None
                else {}
            ),
            **(
                {"default_branch": self.default_branch}
                if self.default_branch is not None
                else {}
            ),
            **(
                {"contributions": self.contributions.to_dict()}
                if self.contributions is not None
                else {}
            ),
            **(
                {"collateral": [item.to_dict() for item in self.collateral]}
                if self.collateral
                else {}
            ),
            **(
                {"release_train": self.release_train.to_dict()}
                if self.release_train is not None
                else {}
            ),
        }


def _fail(path: str, message: str) -> None:
    raise ProjectReleaseError("release.policy_invalid", f"{path}: {message}")


def _mapping(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        _fail(path, "must be an object")
    return dict(value)


def _keys(data: dict[str, Any], path: str, expected: set[str]) -> None:
    missing = expected - data.keys()
    extra = data.keys() - expected
    if missing or extra:
        details = []
        if missing:
            details.append("missing " + ", ".join(sorted(missing)))
        if extra:
            details.append("unknown " + ", ".join(sorted(extra)))
        _fail(path, "; ".join(details))


def _string(value: object, path: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value):
        _fail(path, "must be a string" if allow_empty else "must be a non-empty string")
    if len(value.encode("utf-8")) > 4096 or "\x00" in value:
        _fail(path, "is too large or contains NUL")
    return value


def _strings(value: object, path: str, *, minimum: int = 0) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) < minimum or len(value) > 128:
        _fail(path, f"must be an array with {minimum}..128 entries")
    result = tuple(
        _string(item, f"{path}[{index}]") for index, item in enumerate(value)
    )
    return result


def _relative_path(value: object, path: str) -> str:
    raw = _string(value, path)
    if not _RELATIVE_PATH.fullmatch(raw) or "//" in raw:
        _fail(path, "must be a safe project-relative portable path")
    return raw


def _read_json(path: Path, *, code: str) -> object:
    try:
        if path.is_symlink() or not path.is_file():
            raise OSError
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ProjectReleaseError(code, f"cannot read canonical JSON: {path}") from exc


def _release_policy_path(root: Path) -> Path:
    """Select the release-policy input at the declared framework coordinate."""
    context = ProjectConfigurationStore.context(root)
    selected = context.framework_path(RELEASE_POLICY_FILE)
    legacy = root / RELEASE_POLICY_FILE
    if selected != legacy and os.path.lexists(legacy):
        raise ProjectReleaseError(
            "release.policy_ambiguous",
            "application-root release policy shadows the declared contained policy",
        )
    return selected


def _project_root(
    selected: Path,
    *,
    project_discoverer: Callable[[Path], Any] | None = None,
) -> Path:
    finder = discover_project if project_discoverer is None else project_discoverer
    try:
        project = finder(selected.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise ProjectReleaseError(
            "release.project_unavailable", "cannot resolve the selected project"
        ) from exc
    if project is None:
        raise ProjectReleaseError(
            "release.project_not_found", "no literate.project.json found"
        )
    if project.definition.framework_directory is not None:
        from literate_ai.adapters.conversion_authority import (
            ConversionAuthorityError,
            FilesystemConversionAuthorityStore,
        )
        from literate_ai.adapters.project_initialization import (
            INITIALIZATION_BASELINE_FILE,
        )
        from literate_ai.adapters.project_updates import (
            ProjectUpdateError,
            _read_contract,
        )
        from literate_ai.contracts import ProjectInitializationBaseline

        try:
            baseline = _read_contract(
                project.root,
                INITIALIZATION_BASELINE_FILE,
                ProjectInitializationBaseline,
            )
            conversion = FilesystemConversionAuthorityStore(
                project.root
            ).load_optional()
        except (ConversionAuthorityError, ProjectUpdateError, ProjectError) as exc:
            raise ProjectReleaseError(
                "release.contained_profile_unavailable",
                "contained release requires initialization and conversion authority",
            ) from exc
        if baseline.profile != "generated" or (
            conversion is not None
            and conversion.project_id != project.definition.project_id
        ):
            raise ProjectReleaseError(
                "release.native_profile_unsupported",
                "The contained native profile keeps release execution with "
                "native tooling",
            )
        selected_policy = _release_policy_path(project.root)
        if selected_policy.is_symlink() or not selected_policy.is_file():
            raise ProjectReleaseError(
                "release.policy_unavailable", "contained release policy is unavailable"
            )
    return project.root


def _repository_policy(
    root: Path,
    *,
    project_discoverer: Callable[[Path], Any] | None = None,
) -> object | None:
    finder = discover_project if project_discoverer is None else project_discoverer
    try:
        project = finder(root)
    except (OSError, ValueError):
        return None
    definition = getattr(project, "definition", None)
    return getattr(definition, "repository_policy", None)


def parse_configured_release_policy(
    document: object,
    repository_policy: object | None,
    *,
    evidence_validator: Callable[[object], Any] | None = None,
) -> ReleasePolicy:
    """Validate release-policy data and reconcile its repository default branch."""
    policy = ReleasePolicy.from_dict(document, evidence_validator=evidence_validator)
    repository_branch = getattr(repository_policy, "default_branch", None)
    if isinstance(repository_branch, str):
        if (
            policy.default_branch is not None
            and policy.default_branch != repository_branch
        ):
            raise ProjectReleaseError(
                "release.policy_conflict",
                "release policy default_branch differs from repository policy",
            )
        policy = replace(policy, default_branch=repository_branch)
    return policy


def load_release_policy(
    project: Path,
    *,
    evidence_validator: Callable[[object], Any] | None = None,
    project_discoverer: Callable[[Path], Any] | None = None,
) -> tuple[Path, ReleasePolicy]:
    root = _project_root(project, project_discoverer=project_discoverer)
    policy_path = _release_policy_path(root)
    policy = parse_configured_release_policy(
        _read_json(policy_path, code="release.policy_unavailable"),
        _repository_policy(root, project_discoverer=project_discoverer),
        evidence_validator=evidence_validator,
    )
    return root, policy


def _binding_path(root: Path, relative: str) -> Path:
    candidate = (
        ProjectConfigurationStore.context(root).manifest_path
        if relative == PROJECT_FILENAME
        else root.joinpath(*Path(relative).parts)
    )
    try:
        resolved_parent = candidate.parent.resolve(strict=True)
        resolved_root = root.resolve(strict=True)
    except OSError as exc:
        raise ProjectReleaseError(
            "release.binding_unavailable", f"binding parent is unavailable: {relative}"
        ) from exc
    if (
        resolved_parent != resolved_root
        and resolved_root not in resolved_parent.parents
    ):
        raise ProjectReleaseError(
            "release.binding_unsafe", f"binding escapes project: {relative}"
        )
    if candidate.is_symlink() or not candidate.is_file():
        raise ProjectReleaseError(
            "release.binding_unavailable", f"binding is not a regular file: {relative}"
        )
    return candidate


def _pointer_parts(pointer: str) -> tuple[str, ...]:
    parts = pointer[1:].split("/")
    result = []
    for part in parts:
        result.append(part.replace("~1", "/").replace("~0", "~"))
    return tuple(result)


def _json_pointer_value(value: object, pointer: str, *, source: str) -> object:
    selected = value
    for part in _pointer_parts(pointer):
        if not isinstance(selected, dict) or part not in selected:
            raise ProjectReleaseError(
                "release.binding_invalid", f"missing JSON pointer {pointer} in {source}"
            )
        selected = selected[part]
    return selected


def _canonical_version(value: str, scheme: str) -> str:
    try:
        parsed = SemanticVersion.parse(value) if scheme == "semver" else Version(value)
    except (InvalidVersion, ValueError) as exc:
        raise ProjectReleaseError(
            "release.binding_invalid",
            f"invalid {scheme} version {value!r}",
        ) from exc
    canonical = str(parsed)
    if canonical != value:
        raise ProjectReleaseError(
            "release.binding_invalid",
            f"noncanonical {scheme} version {value!r}; use {canonical!r}",
        )
    return canonical


def _cargo_lock_versions(
    root: Path, binding: VersionBinding
) -> tuple[str, tuple[tuple[int, int, str], ...]]:
    """Locate unique source-free package versions without rewriting other TOML."""
    path = _binding_path(root, binding.path)
    try:
        text = path.read_bytes().decode("utf-8")
        parsed = tomllib.loads(text)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ProjectReleaseError(
            "release.binding_invalid", f"cannot parse Cargo lockfile {binding.path}"
        ) from exc
    packages = parsed.get("package")
    headers = list(
        re.finditer(r"(?m)^[ \t]*\[\[package\]\][ \t]*(?:#[^\r\n]*)?\r?$", text)
    )
    if (
        not isinstance(packages, list)
        or len(packages) != len(headers)
        or any(not isinstance(package, dict) for package in packages)
    ):
        raise ProjectReleaseError(
            "release.binding_invalid", "invalid Cargo package inventory"
        )
    if any(
        not isinstance(package.get("dependencies", []), list)
        or any(not isinstance(item, str) for item in package.get("dependencies", []))
        for package in packages
    ):
        raise ProjectReleaseError(
            "release.binding_invalid", "Cargo dependencies must be lists of strings"
        )
    spans = []
    for name in binding.selectors:
        matches = [
            (i, package)
            for i, package in enumerate(packages)
            if package.get("name") == name
        ]
        if len(matches) != 1 or matches[0][1].get("source") is not None:
            raise ProjectReleaseError(
                "release.binding_invalid",
                f"{binding.path} must contain one source-free package {name}",
            )
        if any(
            isinstance(dependency, str)
            and dependency.split(maxsplit=1)[:1] == [name]
            and len(dependency.split()) > 1
            for package in packages
            for dependency in package.get("dependencies", [])
        ):
            raise ProjectReleaseError(
                "release.binding_invalid",
                f"{binding.path} must use unqualified dependency references for {name}",
            )
        index, package = matches[0]
        start = headers[index].end()
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        block = text[start:end]
        versions = list(
            re.finditer(
                r"(?m)^[ \t]*version[ \t]*=[ \t]*([\"'])([^\"'\r\n]+)\1"
                r"[ \t]*(?:#[^\r\n]*)?\r?$",
                block,
            )
        )
        if len(versions) != 1 or versions[0].group(2) != package.get("version"):
            raise ProjectReleaseError(
                "release.binding_invalid",
                f"{binding.path} has an ambiguous version for {name}",
            )
        match = versions[0]
        _canonical_version(match.group(2), "semver")
        spans.append((start + match.start(2), start + match.end(2), match.group(2)))
    return text, tuple(spans)


def _binding_values(
    root: Path, binding: VersionBinding, *, version_scheme: str
) -> tuple[str, ...]:
    path = _binding_path(root, binding.path)
    if binding.format == "cargo-lock-package":
        _text, spans = _cargo_lock_versions(root, binding)
        raw = tuple(value for _start, _end, value in spans)
    elif binding.format == "json-pointer":
        value = _read_json(path, code="release.binding_invalid")
        raw = tuple(
            _json_pointer_value(value, pointer, source=binding.path)
            for pointer in binding.selectors
        )
    else:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise ProjectReleaseError(
                "release.binding_invalid", f"cannot read {binding.path}"
            ) from exc
        raw_values = []
        for name in binding.selectors:
            indentation = r"[ \t]*" if binding.format == "quoted-constant" else ""
            pattern = re.compile(
                rf'(?m)^{indentation}{re.escape(name)} = ["\']([^"\']+)["\']$'
            )
            matches = pattern.findall(text)
            if len(matches) != 1:
                raise ProjectReleaseError(
                    "release.binding_invalid",
                    f"{binding.path} must define {name} exactly once",
                )
            raw_values.append(matches[0])
        raw = tuple(raw_values)
    result = []
    for index, item in enumerate(raw):
        if not isinstance(item, str):
            raise ProjectReleaseError(
                "release.binding_invalid",
                f"{binding.path} selector {binding.selectors[index]} is not a string",
            )
        try:
            result.append(_canonical_version(item, version_scheme))
        except ProjectReleaseError as exc:
            raise ProjectReleaseError(
                exc.code, f"{binding.path} contains {exc.message}"
            ) from exc
    return tuple(result)


def current_release_version(root: Path, policy: ReleasePolicy) -> str:
    values = tuple(
        value
        for binding in (policy.version_authority, *policy.version_mirrors)
        for value in _binding_values(
            root, binding, version_scheme=policy.version_scheme
        )
    )
    if not values or len(set(values)) != 1:
        raise ProjectReleaseError(
            "release.version_mismatch",
            "declared release version authorities do not agree",
        )
    return values[0]


__all__ = [
    "LEGACY_RELEASE_POLICY_SCHEMA",
    "ProjectReleaseError",
    "RELEASE_POLICY_FILE",
    "RELEASE_POLICY_SCHEMA",
    "ReleaseCollateralPolicy",
    "ReleaseContributionsPolicy",
    "ReleasePolicy",
    "ReleaseScopeFreezePolicy",
    "ReleaseTrainPolicy",
    "ScopeOverrideRecord",
    "VersionBinding",
    "current_release_version",
    "load_release_policy",
    "parse_configured_release_policy",
]
