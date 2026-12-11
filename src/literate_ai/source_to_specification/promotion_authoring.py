"""Typed contracts and verification for independent promotion authoring selection.

Implements ADR 0069: selecting reviewed forward-generation authoring (workflow,
routing, skills, and their complete declared dependency closure) independently of
the adopted host's repository lineage before sealing a new promotion audit.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar

from literate_ai.contracts import (
    ContentIdentity,
    canonical_identity,
    canonical_relative_posix_path,
    canonical_relative_posix_paths,
)

from .errors import SourceToSpecificationError

PROMOTION_AUTHORING_PLAN_SCHEMA = "literate-ai/promotion-authoring-plan@1"
PROMOTION_AUTHORING_PROVENANCE_SCHEMA = "literate-ai/promotion-authoring-provenance@1"
AUTHORING_SOURCE_PROMOTION_PROVENANCE_SCHEMA = (
    "literate-ai/source-promotion-authoring-provenance@1"
)
PROMOTION_AUTHORING_CLOSURE_SCHEMA = "literate-ai/promotion-authoring-closure@1"
PROMOTION_AUTHORING_FILE = ".literate/promotion-authoring.json"
FRAMEWORK_DISTRIBUTION_ROOT_LABEL = "framework-distribution"

_SHA256_URI = re.compile(r"^sha256:[0-9a-f]{64}$")
_VALID_ROLES = frozenset({"workflow", "routing-policy", "forward-skill"})
_FORBIDDEN_ROLE_SEGMENTS = frozenset({".codegraph", ".git", ".literate", "provenance"})


class PromotionAuthoringError(SourceToSpecificationError):
    """Fail-closed error at the independent promotion authoring boundary."""


class PromotionAuthoringMode(StrEnum):
    """Supported authoring-source selection modes for a new promoted project."""

    INHERITED = "inherited"
    FRAMEWORK_TEMPLATE = "framework-template"


def _require_sha256(value: object, label: str) -> str:
    if not isinstance(value, str) or not _SHA256_URI.fullmatch(value):
        raise PromotionAuthoringError(
            "promotion.authoring_invalid",
            f"{label} must be a canonical sha256 identity URI",
        )
    return value


def _require_string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise PromotionAuthoringError(
            "promotion.authoring_invalid",
            f"{label} must be a non-empty string",
        )
    return value


def _require_portable_path(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise PromotionAuthoringError(
            "promotion.authoring_invalid",
            f"{label} must be a non-empty relative POSIX path",
        )
    try:
        normalized = canonical_relative_posix_path(value, label=label).as_posix()
    except ValueError as exc:
        raise PromotionAuthoringError("promotion.authoring_invalid", str(exc)) from exc
    if normalized != value:
        raise PromotionAuthoringError(
            "promotion.authoring_invalid",
            f"{label} must be canonical: {value!r}",
        )
    return normalized


def _require_exact_mapping(
    value: object, *, label: str, fields: set[str], schema: str | None = None
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise PromotionAuthoringError(
            "promotion.authoring_invalid", f"{label} must be a JSON object"
        )
    if set(value) != fields:
        raise PromotionAuthoringError(
            "promotion.authoring_invalid",
            f"{label} has missing or unknown fields",
        )
    if schema is not None and value.get("schema") != schema:
        raise PromotionAuthoringError(
            "promotion.authoring_schema_unsupported",
            f"{label} uses an unsupported schema",
        )
    return value


@dataclass(frozen=True, slots=True)
class PromotionAuthoringSkillDependency:
    """One pinned dependency declared by a forward-generation skill."""

    skill_id: str
    version: str
    identity: str

    def __post_init__(self) -> None:
        _require_string(self.skill_id, "skill dependency skill_id")
        _require_string(self.version, "skill dependency version")
        _require_sha256(self.identity, "skill dependency identity")

    def to_dict(self) -> dict[str, str]:
        return {
            "skill_id": self.skill_id,
            "version": self.version,
            "identity": self.identity,
        }

    @classmethod
    def from_dict(
        cls, value: object, *, path: str = "skill_dependency"
    ) -> PromotionAuthoringSkillDependency:
        data = _require_exact_mapping(
            value,
            label=path,
            fields={"skill_id", "version", "identity"},
        )
        return cls(
            skill_id=_require_string(data["skill_id"], f"{path}.skill_id"),
            version=_require_string(data["version"], f"{path}.version"),
            identity=_require_sha256(data["identity"], f"{path}.identity"),
        )


@dataclass(frozen=True, slots=True)
class PromotionAuthoringSupplier:
    """Actual authority supplier for a promotion's forward-generation authoring."""

    kind: str
    distribution_name: str | None = None
    distribution_version: str | None = None
    distribution_identity: str | None = None
    lineage_identity: str | None = None
    selected_parents: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind == "noneditable-framework-distribution":
            if self.distribution_name != "literate-ai":
                raise PromotionAuthoringError(
                    "promotion.authoring_supplier_invalid",
                    "framework-template supplier must be the literate-ai distribution",
                )
            _require_string(self.distribution_version, "supplier distribution_version")
            _require_sha256(
                self.distribution_identity, "supplier distribution_identity"
            )
            if self.lineage_identity is not None or self.selected_parents:
                raise PromotionAuthoringError(
                    "promotion.authoring_supplier_invalid",
                    "framework-template supplier cannot carry inherited lineage fields",
                )
        elif self.kind == "inherited-repository-lineage":
            _require_sha256(self.lineage_identity, "supplier lineage_identity")
            for item in self.selected_parents:
                _require_sha256(item, "supplier selected_parents entry")
            if (
                self.distribution_name is not None
                or self.distribution_version is not None
                or self.distribution_identity is not None
            ):
                raise PromotionAuthoringError(
                    "promotion.authoring_supplier_invalid",
                    "inherited supplier cannot carry framework distribution fields",
                )
        else:
            raise PromotionAuthoringError(
                "promotion.authoring_supplier_invalid",
                f"unsupported authoring supplier kind: {self.kind!r}",
            )

    @classmethod
    def framework_distribution(
        cls,
        *,
        distribution_name: str,
        distribution_version: str,
        distribution_identity: str,
    ) -> PromotionAuthoringSupplier:
        return cls(
            kind="noneditable-framework-distribution",
            distribution_name=distribution_name,
            distribution_version=distribution_version,
            distribution_identity=distribution_identity,
        )

    @classmethod
    def inherited_lineage(
        cls,
        *,
        lineage_identity: str,
        selected_parents: tuple[str, ...],
    ) -> PromotionAuthoringSupplier:
        return cls(
            kind="inherited-repository-lineage",
            lineage_identity=lineage_identity,
            selected_parents=tuple(selected_parents),
        )

    def to_dict(self) -> dict[str, object]:
        if self.kind == "noneditable-framework-distribution":
            return {
                "kind": self.kind,
                "distribution_name": self.distribution_name,
                "distribution_version": self.distribution_version,
                "distribution_identity": self.distribution_identity,
            }
        return {
            "kind": self.kind,
            "lineage_identity": self.lineage_identity,
            "selected_parents": list(self.selected_parents),
        }

    @classmethod
    def from_dict(
        cls, value: object, *, path: str = "supplier"
    ) -> PromotionAuthoringSupplier:
        if not isinstance(value, Mapping):
            raise PromotionAuthoringError(
                "promotion.authoring_supplier_invalid",
                f"{path} must be a JSON object",
            )
        kind = value.get("kind")
        if kind == "noneditable-framework-distribution":
            data = _require_exact_mapping(
                value,
                label=path,
                fields={
                    "kind",
                    "distribution_name",
                    "distribution_version",
                    "distribution_identity",
                },
            )
            return cls.framework_distribution(
                distribution_name=_require_string(
                    data["distribution_name"], f"{path}.distribution_name"
                ),
                distribution_version=_require_string(
                    data["distribution_version"], f"{path}.distribution_version"
                ),
                distribution_identity=_require_sha256(
                    data["distribution_identity"], f"{path}.distribution_identity"
                ),
            )
        if kind == "inherited-repository-lineage":
            data = _require_exact_mapping(
                value,
                label=path,
                fields={"kind", "lineage_identity", "selected_parents"},
            )
            raw_parents = data["selected_parents"]
            if not isinstance(raw_parents, list):
                raise PromotionAuthoringError(
                    "promotion.authoring_supplier_invalid",
                    f"{path}.selected_parents must be an array",
                )
            return cls.inherited_lineage(
                lineage_identity=_require_sha256(
                    data["lineage_identity"], f"{path}.lineage_identity"
                ),
                selected_parents=tuple(
                    _require_sha256(item, f"{path}.selected_parents[{index}]")
                    for index, item in enumerate(raw_parents)
                ),
            )
        raise PromotionAuthoringError(
            "promotion.authoring_supplier_invalid",
            f"{path}.kind is unsupported",
        )


@dataclass(frozen=True, slots=True)
class PromotionAuthoringRole:
    """One exact forward-generation authoring file in the selected closure."""

    role: str
    path: str
    content_identity: str
    byte_count: int
    supplier_member_path: str | None = None
    source_project_id: str | None = None
    skill_id: str | None = None
    version: str | None = None
    dependencies: tuple[PromotionAuthoringSkillDependency, ...] = ()

    def __post_init__(self) -> None:
        if self.role not in _VALID_ROLES:
            raise PromotionAuthoringError(
                "promotion.authoring_role_invalid",
                f"unsupported authoring role: {self.role!r}",
            )
        normalized = _require_portable_path(self.path, "authoring role path")
        if any(
            part.casefold() in _FORBIDDEN_ROLE_SEGMENTS
            for part in PurePosixPath(normalized).parts
        ):
            raise PromotionAuthoringError(
                "promotion.authoring_role_invalid",
                f"authoring role path enters a forbidden directory: {self.path!r}",
            )
        _require_sha256(self.content_identity, "authoring role content_identity")
        if (
            isinstance(self.byte_count, bool)
            or not isinstance(self.byte_count, int)
            or self.byte_count < 0
        ):
            raise PromotionAuthoringError(
                "promotion.authoring_role_invalid",
                "authoring role byte_count must be a non-negative integer",
            )
        if self.supplier_member_path is not None:
            _require_portable_path(
                self.supplier_member_path, "authoring role supplier_member_path"
            )
        if self.source_project_id is not None:
            _require_string(self.source_project_id, "authoring role source_project_id")
        if self.role == "forward-skill":
            _require_string(self.skill_id, "forward-skill role skill_id")
            _require_string(self.version, "forward-skill role version")
        else:
            if self.skill_id is not None or self.dependencies:
                raise PromotionAuthoringError(
                    "promotion.authoring_role_invalid",
                    f"{self.role} role cannot declare skill_id or skill dependencies",
                )
            if self.version is not None:
                _require_string(self.version, f"{self.role} role version")
        if any(
            not isinstance(item, PromotionAuthoringSkillDependency)
            for item in self.dependencies
        ):
            raise PromotionAuthoringError(
                "promotion.authoring_role_invalid",
                "authoring role dependencies must be typed skill dependencies",
            )
        canonical_deps = tuple(
            sorted(
                self.dependencies,
                key=lambda item: (item.skill_id, item.version, item.identity),
            )
        )
        if canonical_deps != self.dependencies:
            raise PromotionAuthoringError(
                "promotion.authoring_role_invalid",
                "authoring role dependencies must use canonical order",
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "role": self.role,
            "path": self.path,
            "content_identity": self.content_identity,
            "byte_count": self.byte_count,
            "supplier_member_path": self.supplier_member_path,
            "source_project_id": self.source_project_id,
            "skill_id": self.skill_id,
            "version": self.version,
            "dependencies": [item.to_dict() for item in self.dependencies],
        }

    @classmethod
    def from_dict(cls, value: object, *, path: str = "role") -> PromotionAuthoringRole:
        data = _require_exact_mapping(
            value,
            label=path,
            fields={
                "role",
                "path",
                "content_identity",
                "byte_count",
                "supplier_member_path",
                "source_project_id",
                "skill_id",
                "version",
                "dependencies",
            },
        )
        raw_deps = data["dependencies"]
        if not isinstance(raw_deps, list):
            raise PromotionAuthoringError(
                "promotion.authoring_role_invalid",
                f"{path}.dependencies must be an array",
            )
        return cls(
            role=_require_string(data["role"], f"{path}.role"),
            path=_require_portable_path(data["path"], f"{path}.path"),
            content_identity=_require_sha256(
                data["content_identity"], f"{path}.content_identity"
            ),
            byte_count=data["byte_count"],
            supplier_member_path=(
                None
                if data["supplier_member_path"] is None
                else _require_portable_path(
                    data["supplier_member_path"], f"{path}.supplier_member_path"
                )
            ),
            source_project_id=(
                None
                if data["source_project_id"] is None
                else _require_string(
                    data["source_project_id"], f"{path}.source_project_id"
                )
            ),
            skill_id=(
                None
                if data["skill_id"] is None
                else _require_string(data["skill_id"], f"{path}.skill_id")
            ),
            version=(
                None
                if data["version"] is None
                else _require_string(data["version"], f"{path}.version")
            ),
            dependencies=tuple(
                PromotionAuthoringSkillDependency.from_dict(
                    item, path=f"{path}.dependencies[{index}]"
                )
                for index, item in enumerate(raw_deps)
            ),
        )


@dataclass(frozen=True, slots=True)
class PromotionAuthoringLineageBinding:
    """Exact host repository lineage preserved across authoring selection."""

    parent_selection_identity: str
    lineage_identity: str
    selected_parents: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_sha256(
            self.parent_selection_identity, "lineage parent_selection_identity"
        )
        _require_sha256(self.lineage_identity, "lineage lineage_identity")
        for item in self.selected_parents:
            _require_sha256(item, "lineage selected_parents entry")

    def to_dict(self) -> dict[str, object]:
        return {
            "parent_selection_identity": self.parent_selection_identity,
            "lineage_identity": self.lineage_identity,
            "selected_parents": list(self.selected_parents),
        }

    @classmethod
    def from_dict(
        cls, value: object, *, path: str = "repository_lineage"
    ) -> PromotionAuthoringLineageBinding:
        data = _require_exact_mapping(
            value,
            label=path,
            fields={
                "parent_selection_identity",
                "lineage_identity",
                "selected_parents",
            },
        )
        raw_parents = data["selected_parents"]
        if not isinstance(raw_parents, list):
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                f"{path}.selected_parents must be an array",
            )
        return cls(
            parent_selection_identity=_require_sha256(
                data["parent_selection_identity"],
                f"{path}.parent_selection_identity",
            ),
            lineage_identity=_require_sha256(
                data["lineage_identity"], f"{path}.lineage_identity"
            ),
            selected_parents=tuple(
                _require_sha256(item, f"{path}.selected_parents[{index}]")
                for index, item in enumerate(raw_parents)
            ),
        )


@dataclass(frozen=True, slots=True)
class PromotionAuthoringIntentBinding:
    """Exact signed source and accepted specification intent preserved."""

    source_snapshot_identity: str
    specification_set_identity: str
    review_identity: str
    component_graph_identity: str

    def __post_init__(self) -> None:
        _require_sha256(
            self.source_snapshot_identity, "accepted_intent source_snapshot_identity"
        )
        _require_sha256(
            self.specification_set_identity,
            "accepted_intent specification_set_identity",
        )
        _require_sha256(self.review_identity, "accepted_intent review_identity")
        _require_sha256(
            self.component_graph_identity, "accepted_intent component_graph_identity"
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "source_snapshot_identity": self.source_snapshot_identity,
            "specification_set_identity": self.specification_set_identity,
            "review_identity": self.review_identity,
            "component_graph_identity": self.component_graph_identity,
        }

    @classmethod
    def from_dict(
        cls, value: object, *, path: str = "accepted_intent"
    ) -> PromotionAuthoringIntentBinding:
        data = _require_exact_mapping(
            value,
            label=path,
            fields={
                "source_snapshot_identity",
                "specification_set_identity",
                "review_identity",
                "component_graph_identity",
            },
        )
        return cls(
            source_snapshot_identity=_require_sha256(
                data["source_snapshot_identity"], f"{path}.source_snapshot_identity"
            ),
            specification_set_identity=_require_sha256(
                data["specification_set_identity"], f"{path}.specification_set_identity"
            ),
            review_identity=_require_sha256(
                data["review_identity"], f"{path}.review_identity"
            ),
            component_graph_identity=_require_sha256(
                data["component_graph_identity"], f"{path}.component_graph_identity"
            ),
        )


def compute_authoring_closure_identity(
    roles: tuple[PromotionAuthoringRole, ...],
) -> str:
    """Compute the canonical content identity of a closed authoring role set."""

    return canonical_identity(
        {
            "schema": PROMOTION_AUTHORING_CLOSURE_SCHEMA,
            "roles": [role.to_dict() for role in roles],
        }
    ).uri


def _validate_roles(
    roles: tuple[PromotionAuthoringRole, ...], *, mode: PromotionAuthoringMode
) -> None:
    if not roles or any(not isinstance(item, PromotionAuthoringRole) for item in roles):
        raise PromotionAuthoringError(
            "promotion.authoring_closure_incomplete",
            "authoring closure must contain typed roles",
        )
    canonical = tuple(sorted(roles, key=lambda item: (item.path, item.role)))
    if canonical != roles:
        raise PromotionAuthoringError(
            "promotion.authoring_invalid",
            "authoring closure roles must use canonical path order",
        )
    try:
        canonical_relative_posix_paths(
            (item.path for item in roles), label="authoring role path"
        )
    except (TypeError, ValueError) as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_duplicate_destination", str(exc)
        ) from exc
    present_roles = {item.role for item in roles}
    missing = _VALID_ROLES - present_roles
    if missing:
        raise PromotionAuthoringError(
            "promotion.authoring_role_missing",
            "authoring closure is missing required roles: "
            + ", ".join(sorted(missing)),
        )
    if mode is PromotionAuthoringMode.FRAMEWORK_TEMPLATE:
        for item in roles:
            if item.supplier_member_path is None:
                raise PromotionAuthoringError(
                    "promotion.authoring_supplier_invalid",
                    "framework-template role must bind its exact distribution "
                    "member path",
                )
            if item.source_project_id is not None:
                raise PromotionAuthoringError(
                    "promotion.authoring_supplier_invalid",
                    "framework-template role must not be attributed to an "
                    "inherited parent",
                )
    skill_roles = {
        item.skill_id: item for item in roles if item.role == "forward-skill"
    }
    if len(skill_roles) != sum(1 for item in roles if item.role == "forward-skill"):
        raise PromotionAuthoringError(
            "promotion.authoring_duplicate_destination",
            "authoring closure contains duplicate skill identifiers",
        )
    for item in roles:
        for dep in item.dependencies:
            target = skill_roles.get(dep.skill_id)
            if target is None:
                raise PromotionAuthoringError(
                    "promotion.authoring_closure_incomplete",
                    f"skill {item.skill_id!r} dependency {dep.skill_id!r} is missing "
                    "from the authoring closure",
                )
            if target.version != dep.version or target.content_identity != dep.identity:
                raise PromotionAuthoringError(
                    "promotion.authoring_dependency_mismatch",
                    f"skill {item.skill_id!r} dependency {dep.skill_id!r} does not "
                    "match the selected closure member",
                )


@dataclass(frozen=True, slots=True)
class PromotionAuthoringProvenance:
    """Persisted provenance binding an independently selected authoring closure."""

    SCHEMA: ClassVar[str] = PROMOTION_AUTHORING_PROVENANCE_SCHEMA

    mode: PromotionAuthoringMode
    supplier: PromotionAuthoringSupplier
    plan_identity: str
    closure_identity: str
    skill_closure_identity: str
    roles: tuple[PromotionAuthoringRole, ...]
    repository_lineage: PromotionAuthoringLineageBinding
    accepted_intent: PromotionAuthoringIntentBinding
    qualification_profile_identity: str | None = None

    def __post_init__(self) -> None:
        if self.mode is not PromotionAuthoringMode.FRAMEWORK_TEMPLATE:
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                "persisted authoring provenance applies only to "
                "framework-template mode",
            )
        if (
            not isinstance(self.supplier, PromotionAuthoringSupplier)
            or self.supplier.kind != "noneditable-framework-distribution"
        ):
            raise PromotionAuthoringError(
                "promotion.authoring_supplier_invalid",
                "framework-template provenance requires a noneditable framework "
                "distribution supplier",
            )
        _require_sha256(self.plan_identity, "authoring provenance plan_identity")
        _require_sha256(
            self.skill_closure_identity, "authoring provenance skill_closure_identity"
        )
        _validate_roles(self.roles, mode=self.mode)
        expected_closure = compute_authoring_closure_identity(self.roles)
        if self.closure_identity != expected_closure:
            raise PromotionAuthoringError(
                "promotion.authoring_closure_mismatch",
                "authoring provenance closure_identity does not match its roles",
            )
        if not isinstance(self.repository_lineage, PromotionAuthoringLineageBinding):
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                "authoring provenance requires typed repository lineage binding",
            )
        if not isinstance(self.accepted_intent, PromotionAuthoringIntentBinding):
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                "authoring provenance requires typed accepted intent binding",
            )
        if self.qualification_profile_identity is not None:
            _require_sha256(
                self.qualification_profile_identity,
                "authoring provenance qualification_profile_identity",
            )

    @property
    def identity(self) -> str:
        return canonical_identity(self.to_dict()).uri

    def role_by_path(self) -> dict[str, PromotionAuthoringRole]:
        return {item.path: item for item in self.roles}

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "mode": self.mode.value,
            "supplier": self.supplier.to_dict(),
            "plan_identity": self.plan_identity,
            "closure_identity": self.closure_identity,
            "skill_closure_identity": self.skill_closure_identity,
            "roles": [item.to_dict() for item in self.roles],
            "repository_lineage": self.repository_lineage.to_dict(),
            "accepted_intent": self.accepted_intent.to_dict(),
            "qualification_profile_identity": self.qualification_profile_identity,
        }

    @classmethod
    def from_dict(
        cls, value: object, *, path: str = "PromotionAuthoringProvenance"
    ) -> PromotionAuthoringProvenance:
        data = _require_exact_mapping(
            value,
            label=path,
            fields={
                "schema",
                "mode",
                "supplier",
                "plan_identity",
                "closure_identity",
                "skill_closure_identity",
                "roles",
                "repository_lineage",
                "accepted_intent",
                "qualification_profile_identity",
            },
            schema=cls.SCHEMA,
        )
        try:
            mode = PromotionAuthoringMode(data["mode"])
        except (TypeError, ValueError) as exc:
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                f"{path}.mode is unsupported",
            ) from exc
        raw_roles = data["roles"]
        if not isinstance(raw_roles, list):
            raise PromotionAuthoringError(
                "promotion.authoring_invalid", f"{path}.roles must be an array"
            )
        return cls(
            mode=mode,
            supplier=PromotionAuthoringSupplier.from_dict(
                data["supplier"], path=f"{path}.supplier"
            ),
            plan_identity=_require_sha256(
                data["plan_identity"], f"{path}.plan_identity"
            ),
            closure_identity=_require_sha256(
                data["closure_identity"], f"{path}.closure_identity"
            ),
            skill_closure_identity=_require_sha256(
                data["skill_closure_identity"], f"{path}.skill_closure_identity"
            ),
            roles=tuple(
                PromotionAuthoringRole.from_dict(item, path=f"{path}.roles[{index}]")
                for index, item in enumerate(raw_roles)
            ),
            repository_lineage=PromotionAuthoringLineageBinding.from_dict(
                data["repository_lineage"], path=f"{path}.repository_lineage"
            ),
            accepted_intent=PromotionAuthoringIntentBinding.from_dict(
                data["accepted_intent"], path=f"{path}.accepted_intent"
            ),
            qualification_profile_identity=(
                None
                if data["qualification_profile_identity"] is None
                else _require_sha256(
                    data["qualification_profile_identity"],
                    f"{path}.qualification_profile_identity",
                )
            ),
        )


@dataclass(frozen=True, slots=True)
class PromotionAuthoringPlan:
    """Read-only reviewed plan for selecting promotion authoring."""

    SCHEMA: ClassVar[str] = PROMOTION_AUTHORING_PLAN_SCHEMA

    mode: PromotionAuthoringMode
    supplier: PromotionAuthoringSupplier
    closure_identity: str
    roles: tuple[PromotionAuthoringRole, ...]
    skill_closure_identity: str
    skill_dependency_closure: tuple[dict[str, object], ...]
    selected_flavors: tuple[str, ...]
    repository_lineage: PromotionAuthoringLineageBinding
    accepted_intent: PromotionAuthoringIntentBinding
    qualification_target: str
    qualification_profile_identity: str | None
    accepted_target: str
    project_target: str
    project_id: str
    integrated_project: str | None
    plan_identity: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.mode, PromotionAuthoringMode):
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                "plan mode must be a PromotionAuthoringMode",
            )
        if not isinstance(self.supplier, PromotionAuthoringSupplier):
            raise PromotionAuthoringError(
                "promotion.authoring_supplier_invalid",
                "plan supplier must be typed",
            )
        if (
            self.mode is PromotionAuthoringMode.FRAMEWORK_TEMPLATE
            and self.supplier.kind != "noneditable-framework-distribution"
        ):
            raise PromotionAuthoringError(
                "promotion.authoring_supplier_invalid",
                "framework-template plan requires a noneditable framework distribution",
            )
        if (
            self.mode is PromotionAuthoringMode.INHERITED
            and self.supplier.kind != "inherited-repository-lineage"
        ):
            raise PromotionAuthoringError(
                "promotion.authoring_supplier_invalid",
                "inherited plan requires an inherited repository lineage supplier",
            )
        _validate_roles(self.roles, mode=self.mode)
        expected_closure = compute_authoring_closure_identity(self.roles)
        if self.closure_identity != expected_closure:
            raise PromotionAuthoringError(
                "promotion.authoring_closure_mismatch",
                "plan closure_identity does not match its roles",
            )
        _require_sha256(self.skill_closure_identity, "plan skill_closure_identity")
        if not self.skill_dependency_closure:
            raise PromotionAuthoringError(
                "promotion.authoring_closure_incomplete",
                "plan must include a non-empty skill dependency closure",
            )
        if (
            not self.selected_flavors
            or tuple(sorted(set(self.selected_flavors))) != self.selected_flavors
        ):
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                "plan selected_flavors must be non-empty, unique, and sorted",
            )
        _require_string(self.qualification_target, "plan qualification_target")
        if self.qualification_profile_identity is not None:
            _require_sha256(
                self.qualification_profile_identity,
                "plan qualification_profile_identity",
            )
        _require_string(self.accepted_target, "plan accepted_target")
        _require_string(self.project_target, "plan project_target")
        _require_string(self.project_id, "plan project_id")
        if self.integrated_project is not None:
            _require_string(self.integrated_project, "plan integrated_project")
        expected_plan_identity = canonical_identity(
            self._material_without_identity()
        ).uri
        if not self.plan_identity:
            object.__setattr__(self, "plan_identity", expected_plan_identity)
        elif self.plan_identity != expected_plan_identity:
            raise PromotionAuthoringError(
                "promotion.authoring_plan_invalid",
                "plan_identity does not match the plan contents",
            )

    def _material_without_identity(self) -> dict[str, object]:
        return {
            "schema": self.SCHEMA,
            "mode": self.mode.value,
            "supplier": self.supplier.to_dict(),
            "closure_identity": self.closure_identity,
            "roles": [item.to_dict() for item in self.roles],
            "skill_dependency_closure": {
                "skill_closure_identity": self.skill_closure_identity,
                "skills": [dict(item) for item in self.skill_dependency_closure],
            },
            "selected_flavors": list(self.selected_flavors),
            "repository_lineage": self.repository_lineage.to_dict(),
            "accepted_intent": self.accepted_intent.to_dict(),
            "qualification": {
                "target": self.qualification_target,
                "profile_identity": self.qualification_profile_identity,
            },
            "target": {
                "accepted_target": self.accepted_target,
                "project_target": self.project_target,
                "project_id": self.project_id,
                "integrated_project": self.integrated_project,
            },
        }

    def to_dict(self) -> dict[str, object]:
        document = self._material_without_identity()
        document["plan_identity"] = self.plan_identity
        return document

    def to_provenance(self) -> PromotionAuthoringProvenance:
        if self.mode is not PromotionAuthoringMode.FRAMEWORK_TEMPLATE:
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                "independent authoring provenance applies only to "
                "framework-template mode",
            )
        return PromotionAuthoringProvenance(
            mode=self.mode,
            supplier=self.supplier,
            plan_identity=self.plan_identity,
            closure_identity=self.closure_identity,
            skill_closure_identity=self.skill_closure_identity,
            roles=self.roles,
            repository_lineage=self.repository_lineage,
            accepted_intent=self.accepted_intent,
            qualification_profile_identity=self.qualification_profile_identity,
        )

    @classmethod
    def from_dict(
        cls, value: object, *, path: str = "PromotionAuthoringPlan"
    ) -> PromotionAuthoringPlan:
        data = _require_exact_mapping(
            value,
            label=path,
            fields={
                "schema",
                "mode",
                "supplier",
                "closure_identity",
                "roles",
                "skill_dependency_closure",
                "selected_flavors",
                "repository_lineage",
                "accepted_intent",
                "qualification",
                "target",
                "plan_identity",
            },
            schema=cls.SCHEMA,
        )
        try:
            mode = PromotionAuthoringMode(data["mode"])
        except (TypeError, ValueError) as exc:
            raise PromotionAuthoringError(
                "promotion.authoring_invalid", f"{path}.mode is unsupported"
            ) from exc
        raw_roles = data["roles"]
        if not isinstance(raw_roles, list):
            raise PromotionAuthoringError(
                "promotion.authoring_invalid", f"{path}.roles must be an array"
            )
        raw_closure = _require_exact_mapping(
            data["skill_dependency_closure"],
            label=f"{path}.skill_dependency_closure",
            fields={"skill_closure_identity", "skills"},
        )
        raw_skills = raw_closure["skills"]
        if not isinstance(raw_skills, list) or not raw_skills:
            raise PromotionAuthoringError(
                "promotion.authoring_closure_incomplete",
                f"{path}.skill_dependency_closure.skills must be a non-empty array",
            )
        parsed_skills: list[dict[str, object]] = []
        for index, item in enumerate(raw_skills):
            entry = _require_exact_mapping(
                item,
                label=f"{path}.skill_dependency_closure.skills[{index}]",
                fields={
                    "skill_id",
                    "version",
                    "path",
                    "content_identity",
                    "dependencies",
                },
            )
            deps = entry["dependencies"]
            if not isinstance(deps, list):
                raise PromotionAuthoringError(
                    "promotion.authoring_invalid",
                    f"{path}.skill_dependency_closure.skills[{index}].dependencies "
                    "must be an array",
                )
            parsed_deps = [
                PromotionAuthoringSkillDependency.from_dict(
                    dep,
                    path=f"{path}.skill_dependency_closure.skills[{index}].dependencies[{dep_idx}]",
                ).to_dict()
                for dep_idx, dep in enumerate(deps)
            ]
            parsed_skills.append(
                {
                    "skill_id": _require_string(entry["skill_id"], "skill_id"),
                    "version": _require_string(entry["version"], "version"),
                    "path": _require_portable_path(entry["path"], "path"),
                    "content_identity": _require_sha256(
                        entry["content_identity"], "content_identity"
                    ),
                    "dependencies": parsed_deps,
                }
            )
        raw_flavors = data["selected_flavors"]
        if not isinstance(raw_flavors, list) or not all(
            isinstance(item, str) and len(item) >= 2 for item in raw_flavors
        ):
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                f"{path}.selected_flavors must be a non-empty string array",
            )
        qualification = _require_exact_mapping(
            data["qualification"],
            label=f"{path}.qualification",
            fields={"target", "profile_identity"},
        )
        target = _require_exact_mapping(
            data["target"],
            label=f"{path}.target",
            fields={
                "accepted_target",
                "project_target",
                "project_id",
                "integrated_project",
            },
        )
        return cls(
            mode=mode,
            supplier=PromotionAuthoringSupplier.from_dict(
                data["supplier"], path=f"{path}.supplier"
            ),
            closure_identity=_require_sha256(
                data["closure_identity"], f"{path}.closure_identity"
            ),
            roles=tuple(
                PromotionAuthoringRole.from_dict(item, path=f"{path}.roles[{index}]")
                for index, item in enumerate(raw_roles)
            ),
            skill_closure_identity=_require_sha256(
                raw_closure["skill_closure_identity"],
                f"{path}.skill_dependency_closure.skill_closure_identity",
            ),
            skill_dependency_closure=tuple(parsed_skills),
            selected_flavors=tuple(raw_flavors),
            repository_lineage=PromotionAuthoringLineageBinding.from_dict(
                data["repository_lineage"], path=f"{path}.repository_lineage"
            ),
            accepted_intent=PromotionAuthoringIntentBinding.from_dict(
                data["accepted_intent"], path=f"{path}.accepted_intent"
            ),
            qualification_target=_require_string(
                qualification["target"], f"{path}.qualification.target"
            ),
            qualification_profile_identity=(
                None
                if qualification["profile_identity"] is None
                else _require_sha256(
                    qualification["profile_identity"],
                    f"{path}.qualification.profile_identity",
                )
            ),
            accepted_target=_require_string(
                target["accepted_target"], f"{path}.target.accepted_target"
            ),
            project_target=_require_string(
                target["project_target"], f"{path}.target.project_target"
            ),
            project_id=_require_string(
                target["project_id"], f"{path}.target.project_id"
            ),
            integrated_project=(
                None
                if target["integrated_project"] is None
                else _require_string(
                    target["integrated_project"], f"{path}.target.integrated_project"
                )
            ),
            plan_identity=_require_sha256(
                data["plan_identity"], f"{path}.plan_identity"
            ),
        )


def load_optional_project_promotion_authoring(
    project_root: Path,
) -> PromotionAuthoringProvenance | None:
    """Read `.literate/promotion-authoring.json` strictly when present."""

    root = Path(project_root)
    candidate = root.joinpath(*PurePosixPath(PROMOTION_AUTHORING_FILE).parts)
    if not candidate.exists() and not candidate.is_symlink():
        return None
    if candidate.is_symlink() or not candidate.is_file():
        raise PromotionAuthoringError(
            "promotion.authoring_provenance_invalid",
            f"{PROMOTION_AUTHORING_FILE} must be a regular file",
        )
    try:
        raw = candidate.read_bytes()
    except OSError as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_provenance_invalid",
            f"{PROMOTION_AUTHORING_FILE} could not be read",
        ) from exc
    if len(raw) > 4 * 1024 * 1024:
        raise PromotionAuthoringError(
            "promotion.authoring_provenance_invalid",
            f"{PROMOTION_AUTHORING_FILE} exceeds maximum size",
        )
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_provenance_invalid",
            f"{PROMOTION_AUTHORING_FILE} must be valid UTF-8 JSON",
        ) from exc
    return PromotionAuthoringProvenance.from_dict(
        document, path=PROMOTION_AUTHORING_FILE
    )


def bytes_sha256_uri(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def parse_authoring_mode(raw: str | None) -> PromotionAuthoringMode:
    if raw is None:
        return PromotionAuthoringMode.INHERITED
    try:
        return PromotionAuthoringMode(raw)
    except ValueError as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_source_unsupported",
            f"unsupported authoring source {raw!r}; expected 'inherited' or "
            "'framework-template'",
        ) from exc


def content_identity_uri(value: ContentIdentity) -> str:
    return value.uri


__all__ = [
    "AUTHORING_SOURCE_PROMOTION_PROVENANCE_SCHEMA",
    "FRAMEWORK_DISTRIBUTION_ROOT_LABEL",
    "PROMOTION_AUTHORING_CLOSURE_SCHEMA",
    "PROMOTION_AUTHORING_FILE",
    "PROMOTION_AUTHORING_PLAN_SCHEMA",
    "PROMOTION_AUTHORING_PROVENANCE_SCHEMA",
    "PromotionAuthoringError",
    "PromotionAuthoringIntentBinding",
    "PromotionAuthoringLineageBinding",
    "PromotionAuthoringMode",
    "PromotionAuthoringPlan",
    "PromotionAuthoringProvenance",
    "PromotionAuthoringRole",
    "PromotionAuthoringSkillDependency",
    "PromotionAuthoringSupplier",
    "bytes_sha256_uri",
    "compute_authoring_closure_identity",
    "load_optional_project_promotion_authoring",
    "parse_authoring_mode",
]
