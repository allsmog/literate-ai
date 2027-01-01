"""Adapter-layer orchestration for three-way project, lineage, and mixin updates."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from literate_ai.adapters.derived_layout_migration import (
    _renew_migrated_component_locks,
    apply_derived_layout_migration,
    commit_derived_layout_migration_journal,
    has_derived_migration_journal,
    has_stray_top_level_litai_files,
    is_legacy_derived_root_project,
    plan_derived_layout_migration,
    rollback_derived_layout_migration_journal,
)
from literate_ai.adapters.lifecycle_lock import project_lifecycle_lock
from literate_ai.adapters.project_initialization import INITIALIZATION_BASELINE_FILE
from literate_ai.adapters.project_layout_planning import ProjectLayoutPlanError
from literate_ai.adapters.project_reparenting import (
    FilesystemRepositoryReparentAdapter,
    RepositoryReparentError,
)
from literate_ai.adapters.project_update_apply import apply_project_update
from literate_ai.adapters.project_update_conflicts import (
    enrich_conflict_files,
    framework_conflict_diffs,
    lineage_conflict_diffs,
)
from literate_ai.adapters.project_update_reviews import (
    ConflictReviewError,
    review_update_conflicts,
)
from literate_ai.adapters.project_update_work_items import (
    DEFAULT_QUEUE_PATH,
    ProjectUpdateWorkItemError,
    record_work_items,
)
from literate_ai.adapters.project_updates import (
    FilesystemProjectUpdateAdapter,
    ProjectUpdateError,
    _read_contract,
)
from literate_ai.adapters.project_validation import (
    FilesystemProjectValidationAdapter,
    validate_project,
)
from literate_ai.adapters.repository_catalogs import (
    RepositoryCatalogError,
    plan_inherited_catalogs,
)
from literate_ai.adapters.repository_lineage import (
    FilesystemRepositoryLineageStore,
    GitRepositoryLineageError,
    GitRepositorySnapshotProvider,
    RepositoryLineageStoreError,
    default_repository_lineage_cache_root,
)
from literate_ai.adapters.repository_updates import (
    FilesystemRepositoryUpdateAdapter,
    RepositoryUpdateError,
    prospective_catalog_update_contents,
)
from literate_ai.adapters.retained_evidence_migration import (
    migrate_retained_evidence,
)
from literate_ai.adapters.skill_mixins import (
    SkillMixinError,
    apply_skill_mixins_update,
    mixin_protected_paths,
    plan_skill_mixins_update,
)
from literate_ai.adapters.update_merge import load_resolutions
from literate_ai.application.project_update_work_items import (
    project_update_work_items,
)
from literate_ai.application.project_updates import ProjectUpdateService
from literate_ai.application.repository_lineage import (
    RepositoryLineageResolutionError,
    resolve_repository_lineage,
)
from literate_ai.application.repository_parent_follow import (
    is_exact_git_object_id,
    next_release_line,
    parent_selector_kind,
)
from literate_ai.contracts import (
    ProjectInitializationBaseline,
    ProjectUpdateClassification,
    RepositoryParentReference,
    RepositoryParentSelection,
    canonical_identity,
)
from literate_ai.diagnostics import report_progress
from literate_ai.projects import (
    PROJECT_FILENAME,
    ProjectConfigurationStore,
    ProjectError,
    discover_project,
)


class ProjectUpdateOrchestrationError(Exception):
    """Typed orchestration failure with stable machine-readable error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ProjectUpdateRequest:
    """Typed request for three-way project, lineage, and skill-mixin updates."""

    path: Path
    apply: bool = False
    adopt_added: bool = False
    take_upstream: frozenset[str] = frozenset()
    keep_local: frozenset[str] = frozenset()
    resolutions: str | None = None
    review_conflicts: bool = False
    follow_ref: str | None = None
    unpin: bool = False
    allow_major: bool = False
    allow_minor: bool = False
    follow: Any = None
    record_work_items: bool = False
    queue_path: str = DEFAULT_QUEUE_PATH
    deadline_policy: Any = None


@dataclass(frozen=True)
class ProjectUpdateDependencies:
    """Injectable adapter seams for testing and CLI delegation."""

    repository_fetch_provider: Callable[[], GitRepositorySnapshotProvider] | None = None
    resolve_lineage: Callable[..., Any] = resolve_repository_lineage
    plan_catalogs: Callable[..., Any] = plan_inherited_catalogs
    project_update_adapter_cls: type[FilesystemProjectUpdateAdapter] = (
        FilesystemProjectUpdateAdapter
    )
    repository_update_adapter_cls: type[FilesystemRepositoryUpdateAdapter] = (
        FilesystemRepositoryUpdateAdapter
    )
    validate_project: Callable[..., Any] = validate_project

    def build_provider(self, deadline_policy: Any) -> GitRepositorySnapshotProvider:
        if self.repository_fetch_provider is not None:
            return self.repository_fetch_provider()
        return GitRepositorySnapshotProvider(
            default_repository_lineage_cache_root(),
            deadline_policy=deadline_policy,
        )


@dataclass(frozen=True)
class _FrameworkAndMixinPlan:
    mixin_owned: frozenset[str]
    mixin_plan: Any
    framework_plan: Any
    framework_diffs: list[dict[str, Any]]
    framework_payload: dict[str, Any]
    plan_identity: str


@dataclass(frozen=True)
class _ResolvedUpdateDecisions:
    all_resolutions: dict[str, Any]
    framework_resolutions: dict[str, Any]
    lineage_resolutions: dict[str, Any]
    mixin_resolutions: dict[str, Any]
    lineage_take_upstream: frozenset[str]
    mixin_take_upstream: frozenset[str]
    lineage_keep_local: frozenset[str]
    mixin_keep_local: frozenset[str]


class _StagedLayoutMigrationTransaction:
    """Context-managed transaction for staged layout migration and reparenting."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root
        self.layout_migration_applied: dict[str, Any] | None = None
        self._layout_staged = False
        self._reparent_adapter: FilesystemRepositoryReparentAdapter | None = None
        self._follow_plan: Any = None
        self._update_target_path: Path | None = None
        self._reparent_staged = False

    def __enter__(self) -> _StagedLayoutMigrationTransaction:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Literal[False]:
        if exc_type is not None:
            self.rollback()
        return False

    def stage_layout_migration(
        self,
        legacy_migration_plan: dict[str, Any],
        *,
        take_upstream: frozenset[str],
        keep_local: frozenset[str],
    ) -> tuple[Any, Any, Any, frozenset[str], frozenset[str]]:
        report_progress("Migrating legacy root layout into litai/")
        self.layout_migration_applied = apply_derived_layout_migration(
            self.project_root,
            legacy_migration_plan["plan_identity"],
            acknowledge=True,
            retain_journal=True,
        )
        self._layout_staged = True
        moved_map = {
            item["source"]: item["destination"]
            for item in self.layout_migration_applied.get("moves", ())
        }
        remapped_take_upstream = frozenset(
            moved_map.get(path, path) for path in take_upstream
        )
        remapped_keep_local = frozenset(
            moved_map.get(path, path) for path in keep_local
        )
        project = discover_project(self.project_root)
        assert project is not None
        selection, lineage = FilesystemRepositoryLineageStore(project.root).load()
        return (
            project,
            selection,
            lineage,
            remapped_take_upstream,
            remapped_keep_local,
        )

    def stage_reparent(
        self,
        adapter: FilesystemRepositoryReparentAdapter,
        target_path: Path,
        follow_plan: Any,
    ) -> dict[str, object]:
        report_progress("Staging parent-selector change")
        applied = adapter.apply(target_path, follow_plan, validate_authority=False)
        self._reparent_adapter = adapter
        self._update_target_path = target_path
        self._follow_plan = follow_plan
        self._reparent_staged = True
        return applied

    def commit(self) -> None:
        self._reparent_staged = False
        if not self._layout_staged:
            return
        assert self.layout_migration_applied is not None
        commit_derived_layout_migration_journal(
            self.project_root,
            self.layout_migration_applied["plan_identity"],
        )
        self._layout_staged = False

    def rollback(self) -> None:
        reparent_error: BaseException | None = None
        if self._reparent_staged:
            assert (
                self._reparent_adapter is not None
                and self._follow_plan is not None
                and self._update_target_path is not None
            )
            self._reparent_staged = False
            try:
                self._reparent_adapter.rollback_staged_update(
                    self._update_target_path, self._follow_plan
                )
            except RepositoryReparentError as rollback_error:
                reparent_error = ProjectUpdateOrchestrationError(
                    "repository_update.rollback_failed",
                    "composite project update failed and its staged parent selector "
                    "could not be rolled back",
                )
                reparent_error.__cause__ = rollback_error
        if self._layout_staged:
            assert self.layout_migration_applied is not None
            self._layout_staged = False
            try:
                rollback_derived_layout_migration_journal(
                    self.project_root,
                    self.layout_migration_applied["plan_identity"],
                )
            except (ProjectLayoutPlanError, OSError) as rollback_error:
                raise ProjectUpdateOrchestrationError(
                    "repository_update.rollback_failed",
                    "composite project update failed and its staged litai/ layout "
                    f"migration could not be rolled back: {rollback_error}",
                ) from rollback_error
        if reparent_error is not None:
            raise reparent_error


def _parent_selector_reports(lineage: Any) -> list[dict[str, object]]:
    selected = {item.repository_url for item in lineage.selection.parents}
    reports = []
    for node in lineage.nodes:
        if node.repository_url not in selected:
            continue
        kind = parent_selector_kind(node.requested_revision)
        reports.append(
            {
                "repository_url": node.repository_url,
                "requested_revision": node.requested_revision,
                "resolved_revision": node.resolved_revision,
                "kind": kind,
                "pinned": kind == "exact-commit",
            }
        )
    return reports


def _requested_follow_revision(
    request: ProjectUpdateRequest,
    parent: Any,
    provider: GitRepositorySnapshotProvider,
) -> str:
    selected = sum(
        bool(item) for item in (request.follow_ref, request.unpin, request.allow_major)
    )
    if selected == 0:
        return parent.requested_revision
    if selected > 1:
        raise ProjectUpdateOrchestrationError(
            "cli.usage",
            "use only one of --follow-ref, --unpin, or --allow-major",
        )
    if request.unpin:
        if not is_exact_git_object_id(parent.requested_revision):
            raise ProjectUpdateOrchestrationError(
                "repository_update.parent_not_pinned",
                "parent requested_revision is already a moving selector; "
                "use --follow-ref to change it",
            )
        return "HEAD"
    if request.follow_ref:
        try:
            return RepositoryParentReference(
                parent.repository_url, str(request.follow_ref)
            ).requested_revision
        except ValueError as exc:
            raise ProjectUpdateOrchestrationError(
                "repository_lineage.source_invalid",
                "follow-ref is not a safe Git revision selector",
            ) from exc
    heads = provider.list_remote_heads(parent.repository_url)
    chosen = next_release_line(parent.requested_revision, heads)
    if chosen is None:
        raise ProjectUpdateOrchestrationError(
            "repository_update.no_newer_release_line",
            "no newer release/X.Y.x line is available; already at the moving tip "
            "or no release branches were advertised",
        )
    return chosen


def _attach_update_conflict_evidence(
    review_conflicts: bool,
    root: Path,
    value: dict[str, Any],
    framework_plan: Any,
    lineage_update: Any,
) -> None:
    """Add display-only ours/theirs diffs, and optional plan-only reviews."""

    framework_diffs = framework_conflict_diffs(root, framework_plan)
    lineage_diffs = lineage_conflict_diffs(root, lineage_update)
    value["framework"]["conflict_diffs"] = framework_diffs
    value["repository_lineage"]["conflict_diffs"] = lineage_diffs
    value["framework"]["files"] = enrich_conflict_files(
        list(value["framework"].get("files") or []), framework_diffs
    )
    value["repository_lineage"]["files"] = enrich_conflict_files(
        list(value["repository_lineage"].get("files") or []), lineage_diffs
    )
    if not review_conflicts:
        return
    value["conflict_reviews"] = review_update_conflicts(
        [*framework_diffs, *lineage_diffs]
    )


def _plan_framework_and_mixins(
    project_root: Path,
    *,
    deadline_policy: Any,
    adopt_added: bool,
    project_update_adapter_cls: type[FilesystemProjectUpdateAdapter],
    pass_adopt_added: bool = False,
) -> tuple[_FrameworkAndMixinPlan, FilesystemProjectUpdateAdapter]:
    """Plan framework template and skill-mixin updates for a non-lineage project."""

    mixin_owned = mixin_protected_paths(project_root)
    mixin_plan = plan_skill_mixins_update(
        project_root, deadline_policy=deadline_policy
    )
    if pass_adopt_added:
        adapter = project_update_adapter_cls(
            protected_paths=mixin_owned, adopt_added=adopt_added
        )
    else:
        adapter = project_update_adapter_cls(protected_paths=mixin_owned)
    framework_plan = adapter.plan(project_root)
    identity = canonical_identity(framework_plan.to_dict()).uri
    framework_payload = framework_plan.to_dict()
    framework_diffs = framework_conflict_diffs(project_root, framework_plan)
    framework_payload["conflict_diffs"] = framework_diffs
    framework_payload["files"] = enrich_conflict_files(
        list(framework_payload.get("files") or []), framework_diffs
    )
    return (
        _FrameworkAndMixinPlan(
            mixin_owned=mixin_owned,
            mixin_plan=mixin_plan,
            framework_plan=framework_plan,
            framework_diffs=framework_diffs,
            framework_payload=framework_payload,
            plan_identity=identity,
        ),
        adapter,
    )


def _assert_no_unresolved_mixins(
    mixin_plan: Any,
    *,
    take_upstream: frozenset[str],
    keep_local: frozenset[str],
    mixin_resolutions: dict[str, Any],
) -> None:
    if mixin_plan is None:
        return
    unresolved_mixins = [
        item.path
        for item in mixin_plan.files
        if item.classification is ProjectUpdateClassification.CONFLICT
        and item.path not in take_upstream
        and item.path not in keep_local
        and item.path not in mixin_resolutions
    ]
    if unresolved_mixins:
        raise SkillMixinError(
            "skill_mixin.conflict",
            "unresolved skill-mixin merge conflicts: "
            + ", ".join(sorted(unresolved_mixins)),
        )


def _resolve_update_conflicts(
    *,
    resolutions_path: str | None,
    framework_files: Sequence[Any],
    lineage_files: Sequence[Any] = (),
    mixin_plan: Any = None,
    take_upstream: frozenset[str] = frozenset(),
    keep_local: frozenset[str] = frozenset(),
    partition_by_mixin_paths: bool = False,
    reject_duplicate_choices: bool = False,
    check_unresolved_mixins: bool = True,
) -> _ResolvedUpdateDecisions:
    """Load, validate, and partition explicit update conflict resolutions."""

    mixin_files = mixin_plan.files if mixin_plan is not None else ()
    mixin_file_paths = frozenset(item.path for item in mixin_files)
    candidates = (*framework_files, *lineage_files, *mixin_files)
    resolutions = load_resolutions(resolutions_path, candidates)
    if reject_duplicate_choices and (set(resolutions) & (take_upstream | keep_local)):
        raise ProjectUpdateError(
            "project.update_resolution_invalid",
            "a path has multiple resolution choices",
        )
    framework_paths = {item.path for item in framework_files}
    lineage_paths = {item.path for item in lineage_files}
    framework_resolutions = {
        path: review for path, review in resolutions.items() if path in framework_paths
    }
    lineage_resolutions = {
        path: review for path, review in resolutions.items() if path in lineage_paths
    }
    if partition_by_mixin_paths:
        mixin_resolutions = {
            path: review
            for path, review in resolutions.items()
            if path in mixin_file_paths
        }
        lineage_take_upstream = take_upstream - mixin_file_paths
        mixin_take_upstream = take_upstream & mixin_file_paths
        lineage_keep_local = keep_local - mixin_file_paths
        mixin_keep_local = keep_local & mixin_file_paths
    else:
        mixin_resolutions = {
            path: review
            for path, review in resolutions.items()
            if path not in framework_paths
        }
        lineage_take_upstream = frozenset()
        mixin_take_upstream = take_upstream
        lineage_keep_local = frozenset()
        mixin_keep_local = keep_local
    if check_unresolved_mixins:
        _assert_no_unresolved_mixins(
            mixin_plan,
            take_upstream=mixin_take_upstream,
            keep_local=mixin_keep_local,
            mixin_resolutions=mixin_resolutions,
        )
    return _ResolvedUpdateDecisions(
        all_resolutions=resolutions,
        framework_resolutions=framework_resolutions,
        lineage_resolutions=lineage_resolutions,
        mixin_resolutions=mixin_resolutions,
        lineage_take_upstream=lineage_take_upstream,
        mixin_take_upstream=mixin_take_upstream,
        lineage_keep_local=lineage_keep_local,
        mixin_keep_local=mixin_keep_local,
    )


def _update_native_project(
    request: ProjectUpdateRequest,
    project: Any,
    deps: ProjectUpdateDependencies,
) -> dict[str, Any]:
    """Use the ordinary three-way update owner for the minimal native profile."""

    mixin_owned = mixin_protected_paths(project.root)
    always_unsupported = (
        request.record_work_items,
        request.follow,
        request.allow_minor,
        request.allow_major,
    )
    no_mixin_unsupported = (
        request.take_upstream,
        request.keep_local,
        request.review_conflicts,
    )
    unsupported = (
        always_unsupported
        if mixin_owned
        else (*no_mixin_unsupported, *always_unsupported)
    )
    if any(unsupported):
        raise ProjectUpdateOrchestrationError(
            "project.native_update_options",
            "Native template updates do not change parent selectors "
            "or create generation work",
        )
    baseline = _read_contract(
        project.root, INITIALIZATION_BASELINE_FILE, ProjectInitializationBaseline
    )
    if baseline.profile != "native":
        raise ProjectUpdateError(
            "project.native_profile_required",
            "Contained root updates require the native bootstrap profile",
        )
    planned, adapter = _plan_framework_and_mixins(
        project.root,
        deadline_policy=request.deadline_policy,
        adopt_added=request.adopt_added,
        project_update_adapter_cls=deps.project_update_adapter_cls,
        pass_adopt_added=False,
    )
    value: dict[str, Any] = {
        "schema": "literate-ai/native-project-update@1",
        "mode": "read-only-plan",
        "framework": planned.framework_payload,
        "plan_identity": planned.plan_identity,
        "apply_supported": True,
        "source_moved": bool(planned.mixin_plan.source_moved)
        if planned.mixin_plan
        else False,
        "authority_review_required": False,
    }
    if planned.mixin_plan is not None:
        value["skill_mixins"] = planned.mixin_plan.to_dict()
    if not request.apply:
        return value
    decisions = _resolve_update_conflicts(
        resolutions_path=request.resolutions,
        framework_files=planned.framework_plan.files,
        mixin_plan=planned.mixin_plan,
        take_upstream=request.take_upstream,
        keep_local=request.keep_local,
        check_unresolved_mixins=True,
    )
    with (
        ProjectConfigurationStore.layout_lock(project.root),
        project_lifecycle_lock(project.root, operation="native-update"),
    ):
        current = adapter.plan(project.root)
        if canonical_identity(current.to_dict()).uri != planned.plan_identity:
            raise ProjectUpdateError(
                "project.update_plan_changed",
                "Native update inputs changed before apply",
            )
        applied = apply_project_update(
            planned.framework_plan,
            project.root,
            adopt_added=request.adopt_added,
            resolutions=decisions.framework_resolutions,
            validator=lambda root: FilesystemProjectValidationAdapter().validate(
                root,
                require_authority_review=False,
                include_test_receipt=False,
            ),
        )
        if planned.mixin_plan is not None:
            mixin_applied = apply_skill_mixins_update(
                project.root,
                planned.mixin_plan,
                adopt_added=request.adopt_added,
                take_upstream=decisions.mixin_take_upstream,
                keep_local=decisions.mixin_keep_local,
                resolutions=decisions.mixin_resolutions,
                validator=lambda r: FilesystemProjectValidationAdapter().validate(
                    r,
                    require_authority_review=False,
                    include_test_receipt=False,
                ),
            )
            value["skill_mixins"]["applied"] = mixin_applied
    value.update(
        mode="applied",
        application=applied.to_dict(),
        authority_review_required=False,
    )
    return value


def _update_contained_generated_root_project(
    request: ProjectUpdateRequest,
    project: Any,
    selection: Any,
    lineage: Any,
    deps: ProjectUpdateDependencies,
    *,
    layout_migration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Plan or apply framework template updates on a contained root derived project."""

    planned, _adapter = _plan_framework_and_mixins(
        project.root,
        deadline_policy=request.deadline_policy,
        adopt_added=request.adopt_added,
        project_update_adapter_cls=deps.project_update_adapter_cls,
        pass_adopt_added=True,
    )
    has_updates = any(
        item.classification
        not in {
            ProjectUpdateClassification.UNCHANGED,
            ProjectUpdateClassification.PRESERVED_DYNAMIC,
        }
        for item in planned.framework_plan.files
    )
    value: dict[str, Any] = {
        "schema": "literate-ai/contained-project-update@1",
        "mode": "read-only-plan",
        "framework": planned.framework_payload,
        "plan_identity": planned.plan_identity,
        "repository_parent_identity": selection.identity.uri,
        "repository_lineage_identity": lineage.identity.uri,
        "changed": has_updates
        or layout_migration is not None
        or (
            planned.mixin_plan is not None
            and (planned.mixin_plan.has_changes or planned.mixin_plan.source_moved)
        ),
        "source_moved": bool(planned.mixin_plan.source_moved)
        if planned.mixin_plan
        else False,
        "apply_supported": True,
        "authority_review_required": False,
    }
    if planned.mixin_plan is not None:
        value["skill_mixins"] = planned.mixin_plan.to_dict()
    if layout_migration is not None:
        value["layout_migration"] = layout_migration
    if request.review_conflicts:
        value["conflict_reviews"] = review_update_conflicts(planned.framework_diffs)
    if not request.apply:
        return value
    decisions = _resolve_update_conflicts(
        resolutions_path=request.resolutions,
        framework_files=planned.framework_plan.files,
        mixin_plan=planned.mixin_plan,
        take_upstream=request.take_upstream,
        keep_local=request.keep_local,
        check_unresolved_mixins=True,
    )
    applied = apply_project_update(
        planned.framework_plan,
        project.root,
        adopt_added=request.adopt_added,
        resolutions=decisions.framework_resolutions,
        validator=lambda candidate: deps.validate_project(
            candidate,
            require_authority_review=False,
            synchronize_source_intelligence=True,
        ),
    )
    value["framework"]["applied"] = applied.to_dict()
    if planned.mixin_plan is not None:
        mixin_applied = apply_skill_mixins_update(
            project.root,
            planned.mixin_plan,
            adopt_added=request.adopt_added,
            take_upstream=decisions.mixin_take_upstream,
            keep_local=decisions.mixin_keep_local,
            resolutions=decisions.mixin_resolutions,
            validator=lambda candidate: deps.validate_project(
                candidate,
                require_authority_review=False,
                synchronize_source_intelligence=True,
            ),
        )
        value["skill_mixins"]["applied"] = mixin_applied
    if layout_migration is not None or applied.applied or applied.adopted:
        _renew_migrated_component_locks(project.root)
    value["mode"] = "applied"
    return value


def execute_project_update(
    request: ProjectUpdateRequest,
    *,
    deps: ProjectUpdateDependencies | None = None,
) -> dict[str, Any]:
    """Plan or apply three-way updates across framework, lineage, and skill mixins."""

    resolved_deps = ProjectUpdateDependencies() if deps is None else deps
    take_upstream = request.take_upstream
    keep_local = request.keep_local
    if (take_upstream or keep_local or request.resolutions) and not request.apply:
        raise ProjectUpdateOrchestrationError(
            "repository_update.resolution_requires_apply",
            "--take-upstream, --keep-local and --resolutions are explicit "
            "transaction decisions "
            "and require --apply",
        )

    target_path = request.path.resolve()
    if target_path.is_file():
        target_path = target_path.parent
    for candidate in (target_path, *target_path.parents):
        if has_derived_migration_journal(candidate):
            raise ProjectUpdateOrchestrationError(
                "project.layout.dirty_state",
                "interrupted layout migration journal is present; run "
                "`litai project layout recover` before running `litai update`",
            )
    project = discover_project(request.path)
    if project is None:
        raise ProjectUpdateOrchestrationError(
            "project.not_found", f"no {PROJECT_FILENAME} found from {request.path}"
        )
    if has_derived_migration_journal(project.root):
        raise ProjectUpdateOrchestrationError(
            "project.layout.dirty_state",
            "interrupted layout migration journal is present; run "
            "`litai project layout recover` before running `litai update`",
        )
    report_progress("Loading recorded parent lineage")
    selection, lineage = FilesystemRepositoryLineageStore(project.root).load()

    legacy_migration_plan: dict[str, Any] | None = None
    if is_legacy_derived_root_project(project.root) or has_stray_top_level_litai_files(
        project.root
    ):
        report_progress("Planning automatic litai/ layout migration")
        legacy_migration_plan = plan_derived_layout_migration(project.root)

    if not selection.parents:
        if legacy_migration_plan is not None and request.apply:
            with _StagedLayoutMigrationTransaction(project.root) as tx:
                (
                    project,
                    selection,
                    lineage,
                    take_upstream,
                    keep_local,
                ) = tx.stage_layout_migration(
                    legacy_migration_plan,
                    take_upstream=take_upstream,
                    keep_local=keep_local,
                )
                remapped_request = replace(
                    request,
                    take_upstream=take_upstream,
                    keep_local=keep_local,
                )
                result = _update_contained_generated_root_project(
                    remapped_request,
                    project,
                    selection,
                    lineage,
                    resolved_deps,
                    layout_migration=tx.layout_migration_applied,
                )
                tx.commit()
            return result
        if project.definition.framework_directory == "litai":
            baseline = _read_contract(
                project.root,
                INITIALIZATION_BASELINE_FILE,
                ProjectInitializationBaseline,
            )
            if baseline.profile == "native":
                return _update_native_project(request, project, resolved_deps)
            return _update_contained_generated_root_project(
                request,
                project,
                selection,
                lineage,
                resolved_deps,
                layout_migration=None,
            )
        provider = resolved_deps.build_provider(request.deadline_policy)
        if legacy_migration_plan is not None:
            return {
                "schema": "literate-ai/contained-project-update@1",
                "mode": "read-only-plan",
                "reason": "legacy-root-layout-requires-litai-migration",
                "layout_migration": legacy_migration_plan,
                "repository_parent_identity": selection.identity.uri,
                "repository_lineage_identity": lineage.identity.uri,
                "changed": True,
                "apply_supported": True,
                "authority_review_required": False,
                "repository_fetch_deadline": provider.deadline_evidence,
            }
        mixin_plan = plan_skill_mixins_update(
            project.root, deadline_policy=request.deadline_policy
        )
        if mixin_plan is not None:
            result = {
                "schema": "literate-ai/skill-mixin-project-update@1",
                "mode": "read-only-plan",
                "skill_mixins": mixin_plan.to_dict(),
                "repository_parent_identity": selection.identity.uri,
                "repository_lineage_identity": lineage.identity.uri,
                "changed": mixin_plan.has_changes or mixin_plan.source_moved,
                "source_moved": mixin_plan.source_moved,
                "apply_supported": True,
                "authority_review_required": False,
                "repository_fetch_deadline": provider.deadline_evidence,
            }
            if not request.apply:
                return result
            resolutions = load_resolutions(request.resolutions, mixin_plan.files)
            mixin_applied = apply_skill_mixins_update(
                project.root,
                mixin_plan,
                adopt_added=request.adopt_added,
                take_upstream=take_upstream,
                keep_local=keep_local,
                resolutions=resolutions,
                validator=lambda candidate: resolved_deps.validate_project(
                    candidate,
                    require_authority_review=False,
                    synchronize_source_intelligence=True,
                ),
            )
            result["skill_mixins"]["applied"] = mixin_applied
            result["mode"] = "applied"
            return result
        return {
            "schema": "literate-ai/project-update-noop@1",
            "mode": "no-op",
            "reason": "explicit-root-repository-has-no-parent-chain",
            "repository_parent_identity": selection.identity.uri,
            "repository_lineage_identity": lineage.identity.uri,
            "changed": False,
            "authority_review_required": False,
            "repository_fetch_deadline": provider.deadline_evidence,
        }

    provider = resolved_deps.build_provider(request.deadline_policy)
    follow_revision = _requested_follow_revision(
        request, selection.parents[0], provider
    )
    follow_selection = None
    if follow_revision != selection.parents[0].requested_revision:
        if len(selection.parents) != 1:
            raise ProjectUpdateOrchestrationError(
                "repository_update.follow_requires_single_parent",
                "parent follow flags require exactly one direct parent",
            )
        follow_selection = RepositoryParentSelection.inherit(
            (
                RepositoryParentReference(
                    selection.parents[0].repository_url, follow_revision
                ),
            )
        )

    # Pre-flight upstream fetch, lineage resolution, and inherited catalog
    # planning BEFORE mutating a single file via `layout_migration`, so fetch
    # or remote-ref errors leave the repository completely untouched.
    preflight_lineage_cache: dict[object, object] = {}
    preflight_catalog_cache: dict[object, object] = {}
    if legacy_migration_plan is not None and request.apply:
        target_selection = (
            follow_selection if follow_selection is not None else selection
        )
        report_progress("Pre-flighting upstream parent lineage before layout migration")
        preflight_lineage = resolved_deps.resolve_lineage(target_selection, provider)
        preflight_catalogs = resolved_deps.plan_catalogs(preflight_lineage, provider)
        preflight_lineage_cache[target_selection] = preflight_lineage
        preflight_catalog_cache[preflight_lineage] = preflight_catalogs

    def resolve_lineage_for_update(item: Any) -> Any:
        if item in preflight_lineage_cache:
            return preflight_lineage_cache[item]
        return resolved_deps.resolve_lineage(item, provider)

    def plan_catalogs_for_update(prospective: Any) -> Any:
        if prospective in preflight_catalog_cache:
            return preflight_catalog_cache[prospective]
        return resolved_deps.plan_catalogs(prospective, provider)

    with _StagedLayoutMigrationTransaction(project.root) as tx:
        if legacy_migration_plan is not None and request.apply:
            (
                project,
                selection,
                lineage,
                take_upstream,
                keep_local,
            ) = tx.stage_layout_migration(
                legacy_migration_plan,
                take_upstream=take_upstream,
                keep_local=keep_local,
            )

        update_target_path = request.path if request.path.exists() else project.root
        follow_applied: dict[str, object] | None = None
        follow_plan = None
        if follow_selection is not None:
            report_progress(f"Planning parent-selector change to {follow_revision}")
            reparent = FilesystemRepositoryReparentAdapter(
                resolver=resolve_lineage_for_update
            )
            follow_plan = reparent.plan(update_target_path, follow_selection)
            if request.apply:
                follow_applied = tx.stage_reparent(
                    reparent, update_target_path, follow_plan
                )

        report_progress("Planning inherited catalog and framework updates")
        repository_updates = resolved_deps.repository_update_adapter_cls(
            lineage_resolver=resolve_lineage_for_update,
            catalog_planner=plan_catalogs_for_update,
            base_reader=provider.update_blobs,
        )
        if follow_plan is not None and not request.apply:
            lineage_update = repository_updates.plan(
                update_target_path, reparent_plan=follow_plan
            )
        else:
            lineage_update = repository_updates.plan(update_target_path)

        mixin_owned = mixin_protected_paths(project.root)
        mixin_plan = plan_skill_mixins_update(
            project.root, deadline_policy=request.deadline_policy
        )
        mixin_file_paths = (
            frozenset(item.path for item in mixin_plan.files)
            if mixin_plan is not None
            else frozenset()
        )
        lineage_take_upstream = take_upstream - mixin_file_paths
        lineage_keep_local = keep_local - mixin_file_paths

        conflict_paths = frozenset(
            item.path
            for item in lineage_update.contract.files
            if item.classification is ProjectUpdateClassification.CONFLICT
        )
        invalid_take_upstream = tuple(sorted(lineage_take_upstream - conflict_paths))
        if invalid_take_upstream:
            raise RepositoryUpdateError(
                "repository_update.take_upstream_not_conflict",
                "take-upstream paths must be planned inherited-catalog conflicts: "
                + ", ".join(invalid_take_upstream),
            )
        removable_paths = frozenset(
            item.path
            for item in lineage_update.contract.files
            if item.classification is ProjectUpdateClassification.UPSTREAM_ONLY
            and item.upstream_identity is None
        )
        invalid_keep_local = tuple(sorted(lineage_keep_local - removable_paths))
        if invalid_keep_local:
            raise RepositoryUpdateError(
                "repository_update.keep_local_not_removal",
                "keep-local paths must be planned inherited-catalog removals: "
                + ", ".join(invalid_keep_local),
            )
        protected_paths = mixin_owned | frozenset(
            item.path
            for item in lineage_update.contract.files
            if (
                (
                    item.classification
                    in {
                        ProjectUpdateClassification.UNCHANGED,
                        ProjectUpdateClassification.ALREADY_CURRENT,
                        ProjectUpdateClassification.LOCAL_ONLY,
                        ProjectUpdateClassification.CONFLICT,
                        ProjectUpdateClassification.PRESERVED_DYNAMIC,
                    }
                    and item.path not in lineage_take_upstream
                )
                or (
                    item.classification is ProjectUpdateClassification.UPSTREAM_ADDED
                    and not request.adopt_added
                )
                or item.path in lineage_keep_local
            )
        )
        report_progress("Classifying framework templates")
        # Resolve reviewed text choices before projecting the one complete
        # prospective catalog. The final returned plan always checks its closure.
        framework_plan = resolved_deps.project_update_adapter_cls(
            protected_paths=protected_paths, base_reader=provider.update_blobs
        ).plan(update_target_path, check_compatibility=False)
        decisions = _resolve_update_conflicts(
            resolutions_path=request.resolutions,
            framework_files=framework_plan.files,
            lineage_files=lineage_update.contract.files,
            mixin_plan=mixin_plan,
            take_upstream=take_upstream,
            keep_local=keep_local,
            partition_by_mixin_paths=True,
            reject_duplicate_choices=True,
            check_unresolved_mixins=False,
        )

        def complete_framework_plan(root: Path) -> Any:
            catalog_overrides = prospective_catalog_update_contents(
                root,
                lineage_update,
                adopt_added=request.adopt_added,
                take_upstream=decisions.lineage_take_upstream,
                keep_local=decisions.lineage_keep_local,
                resolutions=decisions.lineage_resolutions,
            )
            return ProjectUpdateService(
                resolved_deps.project_update_adapter_cls(
                    protected_paths=protected_paths,
                    base_reader=provider.update_blobs,
                    catalog_overrides=catalog_overrides,
                    adopt_added=request.adopt_added,
                    resolutions=decisions.framework_resolutions,
                )
            ).plan(root)

        framework_plan = complete_framework_plan(project.root)

        reported_lineage = lineage
        if follow_plan is not None:
            reported_lineage = follow_plan.prospective_lineage
        value: dict[str, Any] = {
            "schema": "literate-ai/composite-project-update@1",
            "mode": "read-only-plan",
            "framework": framework_plan.to_dict(),
            "repository_lineage": lineage_update.contract.to_dict(),
            "parent_selectors": _parent_selector_reports(reported_lineage),
            "changed": framework_plan.previous_origin != framework_plan.upstream_origin
            or lineage_update.contract.changed
            or follow_plan is not None
            or legacy_migration_plan is not None
            or tx.layout_migration_applied is not None
            or (
                mixin_plan is not None
                and (mixin_plan.has_changes or mixin_plan.source_moved)
            ),
            "apply_supported": True,
            "repository_fetch_deadline": provider.deadline_evidence,
        }
        if mixin_plan is not None:
            value["skill_mixins"] = mixin_plan.to_dict()
        if tx.layout_migration_applied is not None:
            value["layout_migration"] = tx.layout_migration_applied
        elif legacy_migration_plan is not None:
            value["layout_migration"] = legacy_migration_plan
        if follow_plan is not None:
            value["follow"] = {
                "schema": "literate-ai/repository-parent-follow@1",
                "from": selection.parents[0].requested_revision,
                "to": follow_revision,
                "plan": follow_plan.to_dict(),
            }
            if request.apply:
                value["follow"]["applied"] = follow_applied

        _attach_update_conflict_evidence(
            request.review_conflicts,
            update_target_path.resolve(),
            value,
            framework_plan,
            lineage_update,
        )

        if request.apply:
            report_progress("Applying inherited catalog updates")

            def preflight_complete_project(root: Path) -> None:
                current = complete_framework_plan(root)
                if current.identity == framework_plan.identity:
                    return
                previous = {
                    item.path: item.compatibility for item in framework_plan.files
                }
                for item in current.files:
                    if (
                        item.compatibility is not None
                        and item.compatibility != previous.get(item.path)
                    ):
                        raise ProjectUpdateError(*item.compatibility)
                raise ProjectUpdateError(
                    "project.update_local_changed",
                    "framework or skill catalog inputs changed; re-plan",
                )

            applied = None
            evidence_migration = None
            mixin_applied = None

            def finalize_complete_project(root: Path) -> None:
                nonlocal framework_plan, applied, evidence_migration, mixin_applied
                # Parent authority has precedence over distribution templates. Re-plan
                # after inherited catalogs settle, while retaining refused parent paths
                # as local authority, then validate the one complete prospective tree.
                framework_plan = ProjectUpdateService(
                    resolved_deps.project_update_adapter_cls(
                        protected_paths=protected_paths,
                        base_reader=provider.update_blobs,
                        adopt_added=request.adopt_added,
                        resolutions=decisions.framework_resolutions,
                    )
                ).plan(root)
                applied = apply_project_update(
                    framework_plan,
                    root,
                    adopt_added=request.adopt_added,
                    resolutions={
                        item.path: decisions.all_resolutions[item.path]
                        for item in framework_plan.files
                        if item.path in decisions.all_resolutions
                    },
                    validator=lambda candidate: resolved_deps.validate_project(
                        candidate,
                        require_authority_review=False,
                        synchronize_source_intelligence=True,
                    ),
                )
                if mixin_plan is not None:
                    mixin_applied = apply_skill_mixins_update(
                        root,
                        mixin_plan,
                        adopt_added=request.adopt_added,
                        take_upstream=decisions.mixin_take_upstream,
                        keep_local=decisions.mixin_keep_local,
                        resolutions=decisions.mixin_resolutions,
                        validator=lambda candidate: resolved_deps.validate_project(
                            candidate,
                            require_authority_review=False,
                            synchronize_source_intelligence=True,
                        ),
                    )
                # Retained-harness evidence recorded under an older release's
                # schema is not a template file the classifier above knows
                # about; migrate it narrowly so the 0.11.0 receipt front door
                # can read qualified 0.9.0 parity and source-scope evidence.
                evidence_migration = migrate_retained_evidence(root)

            _assert_no_unresolved_mixins(
                mixin_plan,
                take_upstream=decisions.mixin_take_upstream,
                keep_local=decisions.mixin_keep_local,
                mixin_resolutions=decisions.mixin_resolutions,
            )
            repository_applied = repository_updates.apply(
                update_target_path,
                lineage_update,
                adopt_added=request.adopt_added,
                take_upstream=decisions.lineage_take_upstream,
                keep_local=decisions.lineage_keep_local,
                finalizer=finalize_complete_project,
                preflight=preflight_complete_project,
                resolutions=decisions.lineage_resolutions,
            )
            assert applied is not None
            if tx.layout_migration_applied is not None:
                _renew_migrated_component_locks(project.root)
            tx.commit()

            framework_diffs = value["framework"].get("conflict_diffs", [])
            value["framework"] = framework_plan.to_dict()
            value["framework"]["conflict_diffs"] = framework_diffs
            value["framework"]["files"] = enrich_conflict_files(
                value["framework"]["files"], framework_diffs
            )
            value["repository_lineage"]["applied"] = repository_applied.to_dict()
            value["repository_lineage"]["applied"]["merged"] = [
                item.path
                for item in lineage_update.contract.files
                if item.classification is ProjectUpdateClassification.MERGEABLE
                or decisions.all_resolutions.get(item.path, {}).get("decision")
                == "merge"
            ]
            value["repository_lineage"]["applied"]["resolutions"] = [
                {**decisions.all_resolutions[item.path], "applied": True}
                for item in lineage_update.contract.files
                if item.path in decisions.all_resolutions
            ]
            value["framework"]["applied"] = applied.to_dict()
            if mixin_applied is not None:
                value["skill_mixins"]["applied"] = mixin_applied
            if evidence_migration is not None and evidence_migration.migrated:
                value["retained_evidence_migration"] = evidence_migration.to_dict()
            value["mode"] = "applied"

    if not request.record_work_items:
        return value

    items = project_update_work_items(framework_plan)
    value["work_items"] = [item.to_dict() for item in items]
    recorded = record_work_items(
        request.path.resolve(),
        items,
        queue_path=request.queue_path,
    )
    value["work_items_recorded"] = recorded.to_dict()
    if recorded.recorded:
        # The queue is a declared document, so appending to it invalidates the review
        # marker by design. Say so here rather than let the next gate surprise anyone.
        value["work_items_recorded"]["authority_review_required"] = False
    return value


PROJECT_UPDATE_DOMAIN_ERRORS = (
    ConflictReviewError,
    GitRepositoryLineageError,
    ProjectError,
    ProjectLayoutPlanError,
    ProjectUpdateError,
    ProjectUpdateOrchestrationError,
    ProjectUpdateWorkItemError,
    RepositoryCatalogError,
    RepositoryLineageResolutionError,
    RepositoryLineageStoreError,
    RepositoryReparentError,
    RepositoryUpdateError,
    SkillMixinError,
)


__all__ = [
    "PROJECT_UPDATE_DOMAIN_ERRORS",
    "ProjectUpdateDependencies",
    "ProjectUpdateOrchestrationError",
    "ProjectUpdateRequest",
    "execute_project_update",
]
