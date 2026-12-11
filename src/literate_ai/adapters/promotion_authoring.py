"""Observe, plan, acknowledge, and materialize independent promotion authoring.

Implements ADR 0069:
- ``inherited`` preserves existing explicit-parent catalog inheritance.
- ``framework-template`` resolves the complete forward-generation authoring closure
  (workflow, routing, base skills, selected Flavor skills, and their transitive
  dependencies) from one exact noneditable ``literate-ai`` wheel distribution.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path, PurePosixPath
from typing import Any

from literate_ai.adapters.project_initialization import (
    KNOWN_FLAVOR_SELECTORS,
    canonical_flavor_selector,
    flavor_selector_directory,
)
from literate_ai.adapters.repository_catalogs import (
    InheritedCatalogDecision,
    InheritedCatalogItem,
    InheritedCatalogPlan,
)
from literate_ai.adapters.standard_lifecycle_binding import (
    DistributionObserver,
    InstalledFrameworkDistribution,
    InstalledFrameworkDistributionMember,
    StandardLifecycleBindingError,
    observe_installed_framework_distribution,
)
from literate_ai.application.skill_closure import (
    RecipeSkill,
    SkillClosureError,
    close_specification_to_source_skills,
    skill_closure_identity,
)
from literate_ai.contracts import (
    ContentIdentity,
    ContentReference,
    HashAlgorithm,
    RepositoryLineage,
    RepositoryParentSelection,
    canonical_relative_posix_path,
)
from literate_ai.contracts.authoring_markdown import (
    AuthoringMarkdownError,
    parse_authoring_markdown,
)
from literate_ai.contracts.skills import ResolvedSpecificationToSourceSkill
from literate_ai.source_to_specification.promotion_authoring import (
    PromotionAuthoringError,
    PromotionAuthoringIntentBinding,
    PromotionAuthoringLineageBinding,
    PromotionAuthoringMode,
    PromotionAuthoringPlan,
    PromotionAuthoringProvenance,
    PromotionAuthoringRole,
    PromotionAuthoringSkillDependency,
    PromotionAuthoringSupplier,
    bytes_sha256_uri,
    compute_authoring_closure_identity,
)

DEFAULT_WORKFLOW_PATH = "workflows/production/staging/dev/workflow.md"
DEFAULT_ROUTING_PATH = "routing/production/staging/dev/routing.json"
BASE_FORWARD_SKILL_PATHS = (
    "skills/specification-to-source/portable-application/SKILL.md",
    "skills/specification-to-source/portable-application-implementation/SKILL.md",
    "skills/specification-to-source/portable-specification-planning/SKILL.md",
)
_TEMPLATE_MEMBER_PREFIX = "literate_ai/project_template/"
_SPEC_TO_SOURCE_PREFIX = "skills/specification-to-source/"
_SHA256_URI = re.compile(r"^sha256:[0-9a-f]{64}$")
_MAXIMUM_PLAN_BYTES = 16 * 1024 * 1024
_SUPPORTED_WORKFLOW_SCHEMA = "literate-ai/generation-workflow-markdown@1"
_SUPPORTED_ROUTING_SCHEMA = "literate-ai/generation-routing@1"
_CLI_RESULT_SCHEMA = "literate-ai/cli-result@1"

TemplateBytesReader = Callable[[str], bytes]


@dataclass(frozen=True, slots=True)
class PromotionAuthoringOverride:
    """Verified authoring closure handed into project initialization."""

    provenance: PromotionAuthoringProvenance
    role_bytes: Mapping[str, bytes]
    expected_lineage_identity: ContentIdentity

    def __post_init__(self) -> None:
        if not isinstance(self.provenance, PromotionAuthoringProvenance):
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                "authoring override requires typed PromotionAuthoringProvenance",
            )
        if not isinstance(self.expected_lineage_identity, ContentIdentity):
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                "authoring override requires a typed expected_lineage_identity",
            )
        if (
            self.provenance.repository_lineage.lineage_identity
            != self.expected_lineage_identity.uri
        ):
            raise PromotionAuthoringError(
                "promotion.authoring_lineage_changed",
                "authoring override lineage differs from expected repository lineage",
            )
        expected_paths = {role.path for role in self.provenance.roles}
        if set(self.role_bytes) != expected_paths:
            raise PromotionAuthoringError(
                "promotion.authoring_closure_incomplete",
                "authoring override bytes do not cover the exact planned closure",
            )
        for role in self.provenance.roles:
            content = self.role_bytes[role.path]
            if (
                not isinstance(content, bytes)
                or len(content) != role.byte_count
                or bytes_sha256_uri(content) != role.content_identity
            ):
                raise PromotionAuthoringError(
                    "promotion.authoring_role_mismatch",
                    f"authoring override bytes changed for {role.path}",
                )

    def should_withhold_inherited_item(self, item: InheritedCatalogItem) -> bool:
        """Keep inherited forward-generation fragments out of the shipped closure."""

        role_paths = {role.path for role in self.provenance.roles}
        for inherited_file in item.files:
            destination = inherited_file.destination
            canonical = destination.removeprefix("litai/")
            if (
                destination in role_paths
                or canonical in role_paths
                or destination.startswith(_SPEC_TO_SOURCE_PREFIX)
                or canonical.startswith(_SPEC_TO_SOURCE_PREFIX)
            ):
                return True
        return False


@dataclass(frozen=True, slots=True)
class PlannedPromotionAuthoring:
    """Read-only promotion authoring plan paired with verified role bytes."""

    plan: PromotionAuthoringPlan
    verified_bytes: Mapping[str, bytes]

    def to_override(
        self, expected_lineage_identity: ContentIdentity
    ) -> PromotionAuthoringOverride:
        if self.plan.mode is not PromotionAuthoringMode.FRAMEWORK_TEMPLATE:
            raise PromotionAuthoringError(
                "promotion.authoring_invalid",
                "only framework-template plans produce an authoring override",
            )
        return PromotionAuthoringOverride(
            provenance=self.plan.to_provenance(),
            role_bytes=dict(self.verified_bytes),
            expected_lineage_identity=expected_lineage_identity,
        )


def withhold_overridden_inherited_catalogs(
    plan: InheritedCatalogPlan, override: PromotionAuthoringOverride
) -> InheritedCatalogPlan:
    """Remove overridden forward-generation roles from inherited catalog items.

    Any excluded inherited candidate is retained as ``withheld`` in the catalog
    inheritance decisions so overridden bytes are never attributed to an
    inherited parent in ``.literate/imports.json``.
    """

    withheld_keys: set[tuple[str, str, str]] = set()
    kept_items: list[InheritedCatalogItem] = []
    for item in plan.items:
        if override.should_withhold_inherited_item(item):
            withheld_keys.add((item.kind, item.name, item.source.project_id))
        else:
            kept_items.append(item)
    updated_decisions: list[InheritedCatalogDecision] = []
    for decision in plan.decisions:
        key = (
            decision.item.kind,
            decision.item.name,
            decision.item.source.project_id,
        )
        if decision.disposition == "effective" and key in withheld_keys:
            updated_decisions.append(
                InheritedCatalogDecision(decision.item, "withheld", None)
            )
        else:
            updated_decisions.append(decision)
    return InheritedCatalogPlan(
        plan.lineage,
        tuple(kept_items),
        tuple(
            sorted(
                updated_decisions,
                key=lambda item: (
                    item.item.kind,
                    item.item.name,
                    item.item.source.project_id,
                    item.disposition,
                ),
            )
        ),
        plan.authority_graph,
    )


def _default_template_bytes_reader(relative_path: str) -> bytes:
    resource = files("literate_ai.project_template").joinpath(
        *PurePosixPath(relative_path).parts
    )
    try:
        return resource.read_bytes()
    except (FileNotFoundError, IsADirectoryError, OSError) as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_role_missing",
            f"shipped framework template omits required file: {relative_path}",
        ) from exc


def _observe_distribution(
    observer: DistributionObserver,
) -> tuple[
    InstalledFrameworkDistribution, dict[str, InstalledFrameworkDistributionMember]
]:
    try:
        distribution = observer()
    except StandardLifecycleBindingError as exc:
        if exc.code == "standard_binding.distribution_editable":
            raise PromotionAuthoringError(
                "promotion.authoring_supplier_editable", exc.message
            ) from exc
        raise PromotionAuthoringError(
            "promotion.authoring_supplier_unavailable", exc.message
        ) from exc
    if not isinstance(distribution, InstalledFrameworkDistribution):
        raise PromotionAuthoringError(
            "promotion.authoring_supplier_invalid",
            "distribution observer did not return an InstalledFrameworkDistribution",
        )
    members = {member.path: member for member in distribution.members}
    return distribution, members


def _read_verified_template_member(
    relative_path: str,
    *,
    members: Mapping[str, InstalledFrameworkDistributionMember],
    reader: TemplateBytesReader,
) -> tuple[bytes, str]:
    normalized = canonical_relative_posix_path(
        relative_path, label="template authoring path"
    ).as_posix()
    member_path = _TEMPLATE_MEMBER_PREFIX + normalized
    member = members.get(member_path)
    if member is None:
        raise PromotionAuthoringError(
            "promotion.authoring_role_missing",
            f"noneditable framework distribution omits template member: {member_path}",
        )
    content = reader(normalized)
    if len(content) != member.size or bytes_sha256_uri(content) != member.digest:
        raise PromotionAuthoringError(
            "promotion.authoring_supplier_mismatch",
            f"template member bytes differ from observed distribution: {member_path}",
        )
    return content, member_path


def _parse_workflow(path: str, content: bytes) -> tuple[str, tuple[str, ...]]:
    try:
        frontmatter, _body = parse_authoring_markdown(content, source=path)
    except AuthoringMarkdownError as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_workflow_invalid",
            f"workflow {path} is invalid: {exc.message}",
        ) from exc
    if frontmatter.get("schema") != _SUPPORTED_WORKFLOW_SCHEMA:
        raise PromotionAuthoringError(
            "promotion.authoring_version_unsupported",
            f"workflow {path} uses an unsupported schema",
        )
    workflow_id = frontmatter.get("workflow_id")
    version = frontmatter.get("version")
    stages = frontmatter.get("stages")
    if (
        not isinstance(workflow_id, str)
        or not workflow_id
        or not isinstance(version, str)
        or not version
        or not isinstance(stages, list)
        or not stages
    ):
        raise PromotionAuthoringError(
            "promotion.authoring_workflow_invalid",
            f"workflow {path} omits required workflow_id, version, or stages",
        )
    stage_ids: list[str] = []
    for stage in stages:
        if (
            not isinstance(stage, dict)
            or not isinstance(stage.get("stage_id"), str)
            or not stage["stage_id"]
        ):
            raise PromotionAuthoringError(
                "promotion.authoring_workflow_invalid",
                f"workflow {path} declares an invalid stage",
            )
        stage_ids.append(stage["stage_id"])
    return version, tuple(stage_ids)


def _parse_routing(path: str, content: bytes) -> str:
    try:
        document = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_routing_invalid",
            f"routing policy {path} must be valid UTF-8 JSON",
        ) from exc
    if not isinstance(document, dict):
        raise PromotionAuthoringError(
            "promotion.authoring_routing_invalid",
            f"routing policy {path} must be a JSON object",
        )
    if document.get("schema") != _SUPPORTED_ROUTING_SCHEMA:
        raise PromotionAuthoringError(
            "promotion.authoring_version_unsupported",
            f"routing policy {path} uses an unsupported schema",
        )
    routing_id = document.get("routing_id")
    version = document.get("version")
    group_id = document.get("group_id")
    fallback_allowed = document.get("fallback_allowed")
    if (
        not isinstance(routing_id, str)
        or not routing_id
        or not isinstance(version, str)
        or not version
        or not isinstance(group_id, str)
        or not group_id
        or not isinstance(fallback_allowed, bool)
    ):
        raise PromotionAuthoringError(
            "promotion.authoring_routing_invalid",
            f"routing policy {path} omits required fields",
        )
    return version


def _parse_skill(path: str, content: bytes) -> RecipeSkill:
    digest = bytes_sha256_uri(content)
    reference = ContentReference(
        "specification-to-source-skill",
        path,
        ContentIdentity(HashAlgorithm.SHA256, digest.removeprefix("sha256:")),
    )
    try:
        return ResolvedSpecificationToSourceSkill.from_reference(
            reference, content, source=path
        )
    except (ValueError, UnicodeError) as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_skill_invalid",
            f"forward skill {path} is invalid: {exc}",
        ) from exc


def _resolve_flavor_authoring_input_path(
    flavor_path: str, raw_uri: object
) -> str | None:
    """Resolve one Flavor authoring_inputs URI relative to its flavor file."""

    uri = raw_uri.get("uri") if isinstance(raw_uri, Mapping) else raw_uri
    if not isinstance(uri, str) or not uri or "\\" in uri or uri.startswith("/"):
        raise PromotionAuthoringError(
            "promotion.authoring_flavor_incompatible",
            f"Flavor {flavor_path} declares an invalid authoring input URI: {uri!r}",
        )
    base_parts = list(PurePosixPath(flavor_path).parent.parts)
    for part in PurePosixPath(uri).parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not base_parts:
                raise PromotionAuthoringError(
                    "promotion.authoring_flavor_incompatible",
                    f"Flavor {flavor_path} authoring input escapes project root: "
                    f"{uri!r}",
                )
            base_parts.pop()
            continue
        base_parts.append(part)
    if not base_parts:
        raise PromotionAuthoringError(
            "promotion.authoring_flavor_incompatible",
            f"Flavor {flavor_path} authoring input resolves to empty path: {uri!r}",
        )
    resolved = PurePosixPath(*base_parts).as_posix()
    if resolved.startswith("skills/agent/"):
        return None
    if not resolved.startswith(_SPEC_TO_SOURCE_PREFIX) or not resolved.endswith(
        "/SKILL.md"
    ):
        raise PromotionAuthoringError(
            "promotion.authoring_flavor_incompatible",
            f"Flavor {flavor_path} references an unsupported authoring input: "
            f"{resolved!r}",
        )
    return resolved


def _extract_flavor_skill_paths(
    flavor_path: str, flavor_bytes: bytes
) -> tuple[str, ...]:
    try:
        frontmatter, _body = parse_authoring_markdown(flavor_bytes, source=flavor_path)
    except AuthoringMarkdownError as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_flavor_incompatible",
            f"Flavor {flavor_path} is malformed: {exc.message}",
        ) from exc
    raw_inputs = frontmatter.get("authoring_inputs", [])
    if not isinstance(raw_inputs, list):
        raise PromotionAuthoringError(
            "promotion.authoring_flavor_incompatible",
            f"Flavor {flavor_path} authoring_inputs must be a list",
        )
    resolved: list[str] = []
    for entry in raw_inputs:
        skill_path = _resolve_flavor_authoring_input_path(flavor_path, entry)
        if skill_path is not None and skill_path not in resolved:
            resolved.append(skill_path)
    return tuple(resolved)


def _compute_selected_flavors(
    *,
    flavor_drafts: Sequence[Mapping[str, Any]],
    qualification_target: str,
    qualification_flavors: tuple[str, ...],
    inherited_build_selector: str | None,
) -> tuple[str, ...]:
    """Mirror `_create_promoted_project`'s deterministic default Flavor folding."""

    created_flavor_axes: dict[str, str] = {}
    for proposal in flavor_drafts:
        raw_flavor = proposal.get("flavor_id")
        if not isinstance(raw_flavor, str):
            continue
        flavor = re.sub(r"[^a-z0-9._-]+", "-", raw_flavor.lower()).strip("-._")
        if not flavor:
            continue
        try:
            directory = flavor_selector_directory(f"+{flavor}")
        except ValueError:
            directory = flavor
        if directory in created_flavor_axes:
            continue
        created_flavor_axes[directory] = str(
            proposal.get("axis", "implementation.language-ecosystem")
        )
    if not created_flavor_axes or "implementation.language-ecosystem" not in set(
        created_flavor_axes.values()
    ):
        raise PromotionAuthoringError(
            "promotion.language_flavor_missing",
            "a complete project requires at least one reviewed language Flavor draft",
        )
    try:
        selected_qualification_flavors = tuple(
            canonical_flavor_selector(selector) for selector in qualification_flavors
        )
    except ValueError as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_flavor_incompatible", str(exc)
        ) from exc
    if not selected_qualification_flavors:
        by_axis: dict[str, list[str]] = {}
        for flavor, axis in created_flavor_axes.items():
            by_axis.setdefault(axis, []).append(flavor)
        ambiguous_axes = tuple(
            axis for axis, values in sorted(by_axis.items()) if len(values) != 1
        )
        if ambiguous_axes:
            raise PromotionAuthoringError(
                "promotion.qualification_flavor_required",
                "promoted project has multiple reviewed Flavors on axis "
                f"{ambiguous_axes[0]!r}; select the qualification Flavor explicitly",
            )
        selected_qualification_flavors = tuple(
            canonical_flavor_selector(f"+{values[0]}")
            for _axis, values in sorted(by_axis.items())
        )
    selected_axes: set[str] = set()
    selected_aliases: set[str] = set()
    for selector in selected_qualification_flavors:
        if not selector.startswith("+"):
            continue
        canonical = canonical_flavor_selector(selector)[1:]
        selected_aliases.add(canonical)
        if canonical in KNOWN_FLAVOR_SELECTORS:
            selected_axes.add(KNOWN_FLAVOR_SELECTORS[canonical])
        else:
            directory = flavor_selector_directory(selector)
            if directory in created_flavor_axes:
                selected_axes.add(created_flavor_axes[directory])
    if (
        qualification_target == "host"
        and "platform.os" not in selected_axes
        and not selected_aliases.intersection(
            {
                "flavor://literate-ai/os-freebsd",
                "flavor://literate-ai/os-linux",
                "flavor://literate-ai/os-macos",
                "flavor://literate-ai/os-windows",
            }
        )
    ):
        platform_flavor = (
            "windows"
            if sys.platform == "win32"
            else "macos"
            if sys.platform == "darwin"
            else "freebsd"
            if sys.platform.startswith("freebsd")
            else "linux"
        )
        selected_qualification_flavors = (
            *selected_qualification_flavors,
            f"+flavor://literate-ai/os-{platform_flavor}",
        )
    if "build.system" in selected_axes:
        promoted_defaults: set[str] = set()
    elif inherited_build_selector is not None:
        promoted_defaults = {canonical_flavor_selector(inherited_build_selector)}
    else:
        promoted_defaults = {"+flavor://literate-ai/build-bazel"}
    for selector in selected_qualification_flavors:
        operation = selector[:1]
        value = selector[1:]
        alias = canonical_flavor_selector("+" + value)[1:]
        if operation == "+":
            promoted_defaults.add(selector)
        elif operation == "-":
            promoted_defaults = {
                item
                for item in promoted_defaults
                if canonical_flavor_selector("+" + item[1:])[1:] != alias
            }
    return tuple(sorted(promoted_defaults))


def _skill_dependencies_from_recipe(
    skill: RecipeSkill,
) -> tuple[PromotionAuthoringSkillDependency, ...]:
    return tuple(
        sorted(
            (
                PromotionAuthoringSkillDependency(
                    skill_id=dep.skill_id,
                    version=dep.version,
                    identity=dep.identity.uri,
                )
                for dep in skill.dependencies
            ),
            key=lambda item: (item.skill_id, item.version, item.identity),
        )
    )


def plan_promotion_authoring(
    *,
    mode: PromotionAuthoringMode,
    parent_selection: RepositoryParentSelection,
    repository_lineage: RepositoryLineage,
    inherited_catalogs: InheritedCatalogPlan | None,
    flavor_drafts: Sequence[Mapping[str, Any]],
    qualification_target: str,
    qualification_flavors: tuple[str, ...],
    inherited_build_selector: str | None,
    inherited_build_flavor_bytes: Mapping[str, bytes] | None,
    source_snapshot_identity: str,
    specification_set_identity: str,
    review_identity: str,
    component_graph_identity: str,
    qualification_profile_identity: str | None,
    accepted_target: str,
    project_target: str,
    project_id: str,
    integrated_project: str | None,
    distribution_observer: DistributionObserver | None = None,
    template_reader: TemplateBytesReader | None = None,
) -> PlannedPromotionAuthoring:
    """Build a complete read-only promotion authoring plan without mutating disk."""

    observer = (
        observe_installed_framework_distribution
        if distribution_observer is None
        else distribution_observer
    )
    reader = (
        _default_template_bytes_reader if template_reader is None else template_reader
    )

    if repository_lineage.selection != parent_selection:
        raise PromotionAuthoringError(
            "promotion.authoring_lineage_invalid",
            "resolved repository lineage does not match parent selection",
        )
    selected_flavors = _compute_selected_flavors(
        flavor_drafts=flavor_drafts,
        qualification_target=qualification_target,
        qualification_flavors=qualification_flavors,
        inherited_build_selector=inherited_build_selector,
    )
    lineage_binding = PromotionAuthoringLineageBinding(
        parent_selection_identity=parent_selection.identity.uri,
        lineage_identity=repository_lineage.identity.uri,
        selected_parents=tuple(
            item.uri for item in repository_lineage.selected_parents
        ),
    )
    intent_binding = PromotionAuthoringIntentBinding(
        source_snapshot_identity=source_snapshot_identity,
        specification_set_identity=specification_set_identity,
        review_identity=review_identity,
        component_graph_identity=component_graph_identity,
    )
    if mode is PromotionAuthoringMode.FRAMEWORK_TEMPLATE:
        return _plan_framework_template_authoring(
            selected_flavors=selected_flavors,
            inherited_build_flavor_bytes=inherited_build_flavor_bytes or {},
            lineage_binding=lineage_binding,
            intent_binding=intent_binding,
            qualification_target=qualification_target,
            qualification_profile_identity=qualification_profile_identity,
            accepted_target=accepted_target,
            project_target=project_target,
            project_id=project_id,
            integrated_project=integrated_project,
            distribution_observer=observer,
            template_reader=reader,
        )
    return _plan_inherited_authoring(
        selected_flavors=selected_flavors,
        inherited_catalogs=inherited_catalogs,
        inherited_build_flavor_bytes=inherited_build_flavor_bytes or {},
        lineage_binding=lineage_binding,
        intent_binding=intent_binding,
        qualification_target=qualification_target,
        qualification_profile_identity=qualification_profile_identity,
        accepted_target=accepted_target,
        project_target=project_target,
        project_id=project_id,
        integrated_project=integrated_project,
        template_reader=reader,
    )


def _plan_framework_template_authoring(
    *,
    selected_flavors: tuple[str, ...],
    inherited_build_flavor_bytes: Mapping[str, bytes],
    lineage_binding: PromotionAuthoringLineageBinding,
    intent_binding: PromotionAuthoringIntentBinding,
    qualification_target: str,
    qualification_profile_identity: str | None,
    accepted_target: str,
    project_target: str,
    project_id: str,
    integrated_project: str | None,
    distribution_observer: DistributionObserver,
    template_reader: TemplateBytesReader,
) -> PlannedPromotionAuthoring:
    distribution, members = _observe_distribution(distribution_observer)
    supplier = PromotionAuthoringSupplier.framework_distribution(
        distribution_name=distribution.distribution_name,
        distribution_version=distribution.distribution_version,
        distribution_identity=distribution.identity.uri,
    )

    workflow_bytes, workflow_member = _read_verified_template_member(
        DEFAULT_WORKFLOW_PATH, members=members, reader=template_reader
    )
    workflow_version, workflow_stages = _parse_workflow(
        DEFAULT_WORKFLOW_PATH, workflow_bytes
    )

    routing_bytes, routing_member = _read_verified_template_member(
        DEFAULT_ROUTING_PATH, members=members, reader=template_reader
    )
    routing_version = _parse_routing(DEFAULT_ROUTING_PATH, routing_bytes)

    # Read and verify the complete shipped specification-to-source skill catalog
    # from the observed noneditable distribution.
    shipped_skills_by_path: dict[str, tuple[RecipeSkill, bytes, str]] = {}
    for member_path in sorted(members):
        if not member_path.startswith(_TEMPLATE_MEMBER_PREFIX + _SPEC_TO_SOURCE_PREFIX):
            continue
        if not member_path.endswith("/SKILL.md"):
            continue
        relative = member_path.removeprefix(_TEMPLATE_MEMBER_PREFIX)
        content, verified_member = _read_verified_template_member(
            relative, members=members, reader=template_reader
        )
        skill = _parse_skill(relative, content)
        shipped_skills_by_path[relative] = (skill, content, verified_member)

    root_skill_paths: list[str] = []
    for base_path in BASE_FORWARD_SKILL_PATHS:
        if base_path not in shipped_skills_by_path:
            raise PromotionAuthoringError(
                "promotion.authoring_role_missing",
                f"noneditable framework distribution omits required base skill: "
                f"{base_path}",
            )
        root_skill_paths.append(base_path)

    for selector in selected_flavors:
        if not selector.startswith("+"):
            continue
        directory = flavor_selector_directory(selector)
        flavor_path = f"flavors/{directory}/flavor.md"
        flavor_member = _TEMPLATE_MEMBER_PREFIX + flavor_path
        flavor_bytes: bytes | None = None
        if flavor_path in inherited_build_flavor_bytes:
            flavor_bytes = inherited_build_flavor_bytes[flavor_path]
        elif flavor_member in members:
            flavor_bytes, _ = _read_verified_template_member(
                flavor_path, members=members, reader=template_reader
            )
        if flavor_bytes is None:
            continue
        for skill_path in _extract_flavor_skill_paths(flavor_path, flavor_bytes):
            if skill_path not in shipped_skills_by_path:
                raise PromotionAuthoringError(
                    "promotion.authoring_flavor_incompatible",
                    f"selected Flavor {selector} requires skill {skill_path!r} which "
                    "is unavailable in the selected noneditable framework distribution",
                )
            if skill_path not in root_skill_paths:
                root_skill_paths.append(skill_path)

    root_skills = tuple(shipped_skills_by_path[path][0] for path in root_skill_paths)
    catalog_skills = tuple(
        shipped_skills_by_path[path][0] for path in sorted(shipped_skills_by_path)
    )
    try:
        closed_skills = close_specification_to_source_skills(
            root_skills,
            catalog_skills,
            workflow_stages=workflow_stages,
        )
    except SkillClosureError as exc:
        code_map = {
            "skill_closure.dependency_missing": (
                "promotion.authoring_closure_incomplete"
            ),
            "skill_closure.identity_mismatch": (
                "promotion.authoring_dependency_mismatch"
            ),
            "skill_closure.cycle": "promotion.authoring_closure_cycle",
            "skill_closure.duplicate_conflict": (
                "promotion.authoring_duplicate_destination"
            ),
            "skill_closure.catalog_identity_conflict": (
                "promotion.authoring_duplicate_destination"
            ),
            "skill_closure.stage_incompatible": (
                "promotion.authoring_stage_incompatible"
            ),
        }
        raise PromotionAuthoringError(
            code_map.get(exc.code, "promotion.authoring_closure_incomplete"),
            exc.message,
        ) from exc

    verified_bytes: dict[str, bytes] = {
        DEFAULT_WORKFLOW_PATH: workflow_bytes,
        DEFAULT_ROUTING_PATH: routing_bytes,
    }
    roles: list[PromotionAuthoringRole] = [
        PromotionAuthoringRole(
            role="workflow",
            path=DEFAULT_WORKFLOW_PATH,
            content_identity=bytes_sha256_uri(workflow_bytes),
            byte_count=len(workflow_bytes),
            supplier_member_path=workflow_member,
            source_project_id=None,
            skill_id=None,
            version=workflow_version,
            dependencies=(),
        ),
        PromotionAuthoringRole(
            role="routing-policy",
            path=DEFAULT_ROUTING_PATH,
            content_identity=bytes_sha256_uri(routing_bytes),
            byte_count=len(routing_bytes),
            supplier_member_path=routing_member,
            source_project_id=None,
            skill_id=None,
            version=routing_version,
            dependencies=(),
        ),
    ]
    closure_entries: list[dict[str, object]] = []
    for skill in closed_skills:
        skill_path = skill.source
        if skill_path not in shipped_skills_by_path:
            raise PromotionAuthoringError(
                "promotion.authoring_closure_incomplete",
                f"closed skill {skill_path!r} is missing from verified distribution",
            )
        _parsed, skill_bytes, skill_member = shipped_skills_by_path[skill_path]
        verified_bytes[skill_path] = skill_bytes
        deps = _skill_dependencies_from_recipe(skill)
        roles.append(
            PromotionAuthoringRole(
                role="forward-skill",
                path=skill_path,
                content_identity=bytes_sha256_uri(skill_bytes),
                byte_count=len(skill_bytes),
                supplier_member_path=skill_member,
                source_project_id=None,
                skill_id=skill.skill_id,
                version=skill.version,
                dependencies=deps,
            )
        )
        closure_entries.append(
            {
                "skill_id": skill.skill_id,
                "version": skill.version,
                "path": skill_path,
                "content_identity": bytes_sha256_uri(skill_bytes),
                "dependencies": [dep.to_dict() for dep in deps],
            }
        )

    ordered_roles = tuple(sorted(roles, key=lambda item: (item.path, item.role)))
    plan = PromotionAuthoringPlan(
        mode=PromotionAuthoringMode.FRAMEWORK_TEMPLATE,
        supplier=supplier,
        closure_identity=compute_authoring_closure_identity(ordered_roles),
        roles=ordered_roles,
        skill_closure_identity=skill_closure_identity(closed_skills).uri,
        skill_dependency_closure=tuple(closure_entries),
        selected_flavors=selected_flavors,
        repository_lineage=lineage_binding,
        accepted_intent=intent_binding,
        qualification_target=qualification_target,
        qualification_profile_identity=qualification_profile_identity,
        accepted_target=accepted_target,
        project_target=project_target,
        project_id=project_id,
        integrated_project=integrated_project,
    )
    return PlannedPromotionAuthoring(plan=plan, verified_bytes=verified_bytes)


def _plan_inherited_authoring(
    *,
    selected_flavors: tuple[str, ...],
    inherited_catalogs: InheritedCatalogPlan | None,
    inherited_build_flavor_bytes: Mapping[str, bytes],
    lineage_binding: PromotionAuthoringLineageBinding,
    intent_binding: PromotionAuthoringIntentBinding,
    qualification_target: str,
    qualification_profile_identity: str | None,
    accepted_target: str,
    project_target: str,
    project_id: str,
    integrated_project: str | None,
    template_reader: TemplateBytesReader,
) -> PlannedPromotionAuthoring:
    """Read-only plan for default ``inherited`` mode."""

    inherited_files: dict[str, tuple[bytes, str]] = {}
    if inherited_catalogs is not None:
        for item in inherited_catalogs.items:
            for inherited_file in item.files:
                inherited_files[inherited_file.destination] = (
                    inherited_file.content,
                    item.source.project_id,
                )

    def read_effective(path: str) -> tuple[bytes, str | None]:
        if path in inherited_files:
            return inherited_files[path]
        return template_reader(path), None

    workflow_bytes, workflow_source = read_effective(DEFAULT_WORKFLOW_PATH)
    workflow_version, workflow_stages = _parse_workflow(
        DEFAULT_WORKFLOW_PATH, workflow_bytes
    )
    routing_bytes, routing_source = read_effective(DEFAULT_ROUTING_PATH)
    routing_version = _parse_routing(DEFAULT_ROUTING_PATH, routing_bytes)

    effective_skills: dict[str, tuple[RecipeSkill, bytes, str | None]] = {}
    template_root = files("literate_ai.project_template").joinpath(
        "skills", "specification-to-source"
    )
    for skill_root in _iter_template_skill_paths(template_root, _SPEC_TO_SOURCE_PREFIX):
        content, source = read_effective(skill_root)
        effective_skills[skill_root] = (
            _parse_skill(skill_root, content),
            content,
            source,
        )
    for dest, (content, source) in sorted(inherited_files.items()):
        if dest.startswith(_SPEC_TO_SOURCE_PREFIX) and dest.endswith("/SKILL.md"):
            effective_skills[dest] = (_parse_skill(dest, content), content, source)

    root_skill_paths = list(BASE_FORWARD_SKILL_PATHS)
    for selector in selected_flavors:
        if not selector.startswith("+"):
            continue
        directory = flavor_selector_directory(selector)
        flavor_path = f"flavors/{directory}/flavor.md"
        flavor_bytes: bytes | None = None
        if flavor_path in inherited_build_flavor_bytes:
            flavor_bytes = inherited_build_flavor_bytes[flavor_path]
        elif flavor_path in inherited_files:
            flavor_bytes = inherited_files[flavor_path][0]
        else:
            try:
                flavor_bytes = template_reader(flavor_path)
            except PromotionAuthoringError:
                flavor_bytes = None
        if flavor_bytes is None:
            continue
        for skill_path in _extract_flavor_skill_paths(flavor_path, flavor_bytes):
            if skill_path not in effective_skills:
                raise PromotionAuthoringError(
                    "promotion.authoring_flavor_incompatible",
                    f"selected Flavor {selector} references missing skill "
                    f"{skill_path!r}",
                )
            if skill_path not in root_skill_paths:
                root_skill_paths.append(skill_path)

    root_skills = tuple(effective_skills[path][0] for path in root_skill_paths)
    catalog_skills = tuple(
        effective_skills[path][0] for path in sorted(effective_skills)
    )
    try:
        closed_skills = close_specification_to_source_skills(
            root_skills, catalog_skills, workflow_stages=workflow_stages
        )
    except SkillClosureError as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_closure_incomplete", exc.message
        ) from exc

    verified_bytes: dict[str, bytes] = {
        DEFAULT_WORKFLOW_PATH: workflow_bytes,
        DEFAULT_ROUTING_PATH: routing_bytes,
    }
    roles: list[PromotionAuthoringRole] = [
        PromotionAuthoringRole(
            role="workflow",
            path=DEFAULT_WORKFLOW_PATH,
            content_identity=bytes_sha256_uri(workflow_bytes),
            byte_count=len(workflow_bytes),
            supplier_member_path=None,
            source_project_id=workflow_source,
            skill_id=None,
            version=workflow_version,
            dependencies=(),
        ),
        PromotionAuthoringRole(
            role="routing-policy",
            path=DEFAULT_ROUTING_PATH,
            content_identity=bytes_sha256_uri(routing_bytes),
            byte_count=len(routing_bytes),
            supplier_member_path=None,
            source_project_id=routing_source,
            skill_id=None,
            version=routing_version,
            dependencies=(),
        ),
    ]
    closure_entries: list[dict[str, object]] = []
    for skill in closed_skills:
        skill_path = skill.source
        _parsed, skill_bytes, skill_source = effective_skills[skill_path]
        verified_bytes[skill_path] = skill_bytes
        deps = _skill_dependencies_from_recipe(skill)
        roles.append(
            PromotionAuthoringRole(
                role="forward-skill",
                path=skill_path,
                content_identity=bytes_sha256_uri(skill_bytes),
                byte_count=len(skill_bytes),
                supplier_member_path=None,
                source_project_id=skill_source,
                skill_id=skill.skill_id,
                version=skill.version,
                dependencies=deps,
            )
        )
        closure_entries.append(
            {
                "skill_id": skill.skill_id,
                "version": skill.version,
                "path": skill_path,
                "content_identity": bytes_sha256_uri(skill_bytes),
                "dependencies": [dep.to_dict() for dep in deps],
            }
        )
    ordered_roles = tuple(sorted(roles, key=lambda item: (item.path, item.role)))
    supplier = PromotionAuthoringSupplier.inherited_lineage(
        lineage_identity=lineage_binding.lineage_identity,
        selected_parents=lineage_binding.selected_parents,
    )
    plan = PromotionAuthoringPlan(
        mode=PromotionAuthoringMode.INHERITED,
        supplier=supplier,
        closure_identity=compute_authoring_closure_identity(ordered_roles),
        roles=ordered_roles,
        skill_closure_identity=skill_closure_identity(closed_skills).uri,
        skill_dependency_closure=tuple(closure_entries),
        selected_flavors=selected_flavors,
        repository_lineage=lineage_binding,
        accepted_intent=intent_binding,
        qualification_target=qualification_target,
        qualification_profile_identity=qualification_profile_identity,
        accepted_target=accepted_target,
        project_target=project_target,
        project_id=project_id,
        integrated_project=integrated_project,
    )
    return PlannedPromotionAuthoring(plan=plan, verified_bytes=verified_bytes)


def _iter_template_skill_paths(root: Any, prefix: str) -> list[str]:
    found: list[str] = []
    for entry in sorted(root.iterdir(), key=lambda item: item.name):
        if entry.is_dir():
            found.extend(_iter_template_skill_paths(entry, prefix + entry.name + "/"))
        elif entry.name == "SKILL.md":
            found.append(prefix + entry.name)
    return found


def verify_promotion_authoring_acknowledgement(
    acknowledgement: str, current_plan: PromotionAuthoringPlan
) -> None:
    """Require an exact, current reviewed plan acknowledgement before apply."""

    if not isinstance(acknowledgement, str) or not acknowledgement.strip():
        raise PromotionAuthoringError(
            "promotion.authoring_plan_acknowledgement_required",
            "applying independent promotion authoring requires an explicit "
            "acknowledgement of the reviewed plan",
        )
    if _SHA256_URI.fullmatch(acknowledgement):
        if acknowledgement != current_plan.plan_identity:
            raise PromotionAuthoringError(
                "promotion.authoring_plan_stale",
                "acknowledged promotion authoring plan identity does not match "
                "the current reviewed plan",
            )
        return
    plan_path = Path(acknowledgement)
    if (
        not os.path.lexists(plan_path)
        or plan_path.is_symlink()
        or not plan_path.is_file()
    ):
        raise PromotionAuthoringError(
            "promotion.authoring_plan_invalid",
            "acknowledged promotion authoring plan must be a regular JSON file "
            "or exact sha256 plan identity",
        )
    try:
        raw = plan_path.read_bytes()
    except OSError as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_plan_invalid",
            "acknowledged promotion authoring plan could not be read",
        ) from exc
    if len(raw) > _MAXIMUM_PLAN_BYTES:
        raise PromotionAuthoringError(
            "promotion.authoring_plan_invalid",
            "acknowledged promotion authoring plan exceeds maximum size",
        )
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PromotionAuthoringError(
            "promotion.authoring_plan_invalid",
            "acknowledged promotion authoring plan must be valid UTF-8 JSON",
        ) from exc
    if isinstance(document, dict) and document.get("schema") == _CLI_RESULT_SCHEMA:
        document = document.get("result")
    acknowledged = PromotionAuthoringPlan.from_dict(
        document, path="acknowledged_promotion_authoring_plan"
    )
    if (
        acknowledged != current_plan
        or acknowledged.plan_identity != current_plan.plan_identity
    ):
        raise PromotionAuthoringError(
            "promotion.authoring_plan_stale",
            "reviewed promotion authoring plan is no longer current",
        )


__all__ = [
    "BASE_FORWARD_SKILL_PATHS",
    "DEFAULT_ROUTING_PATH",
    "DEFAULT_WORKFLOW_PATH",
    "PlannedPromotionAuthoring",
    "PromotionAuthoringOverride",
    "TemplateBytesReader",
    "plan_promotion_authoring",
    "verify_promotion_authoring_acknowledgement",
    "withhold_overridden_inherited_catalogs",
]
