"""litai parser, command dispatch, and stdout envelope."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from argparse import Namespace
from collections.abc import Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any, TextIO

from literate_ai._errors import CodedError
from literate_ai._lazy import load_symbol
from literate_ai.diagnostics import (
    debug_diagnostics,
    debug_stage,
    progress_reporting,
    verbose_diagnostics,
)
from literate_ai.perf import PerformanceRecorder

from .errors import (
    CLI_ERROR_MESSAGE_CHARS,
    CLI_ERROR_SCHEMA,
    CLI_RESULT_SCHEMA,
    HELP_SCHEMA,
    CliFailure,
    JsonArgumentParser,
    _json_text,
)

_KNOWN_CLI_ERRORS: tuple[tuple[str, str], ...] = (
    ("literate_ai.adapters.models.coding_cli", "CodingCliError"),
    (
        "literate_ai.adapters.lifecycle.standard_local_types",
        "LocalStandardLifecycleError",
    ),
    ("literate_ai.adapters.cache.filesystem", "SourceCacheError"),
    ("literate_ai.adapters.shared_cache_config", "SharedCacheConfigurationError"),
    ("literate_ai.source_to_specification.errors", "SourceToSpecificationError"),
    ("literate_ai.adapters.standard_project", "StandardCommandProjectionError"),
    ("literate_ai.adapters.user_config", "UserConfigError"),
)


def _is_loaded_exception(exc: BaseException, module_name: str, attr_name: str) -> bool:
    module = sys.modules.get(module_name)
    if module is None:
        return False
    cls = getattr(module, attr_name, None)
    return isinstance(cls, type) and isinstance(exc, cls)


def _is_known_cli_error(exc: BaseException) -> bool:
    if isinstance(exc, (CliFailure, CodedError)):
        return True
    return any(
        _is_loaded_exception(exc, module_name, attr_name)
        for module_name, attr_name in _KNOWN_CLI_ERRORS
    )


def maybe_host_self_update(*args: Any, **kwargs: Any) -> Any:
    from literate_ai.adapters.host_self_update import (
        maybe_host_self_update as _maybe_host_self_update,
    )

    return _maybe_host_self_update(*args, **kwargs)


def ensure_user_mcp_catalog(*args: Any, **kwargs: Any) -> Any:
    from literate_ai.adapters.user_config import (
        ensure_user_mcp_catalog as _ensure_user_mcp_catalog,
    )

    return _ensure_user_mcp_catalog(*args, **kwargs)


def journal_mutagenic_event(*args: Any, **kwargs: Any) -> Any:
    from literate_ai.adapters.user_config import (
        journal_mutagenic_event as _journal_mutagenic_event,
    )

    return _journal_mutagenic_event(*args, **kwargs)


_GLOBAL_BOOL_FLAGS = frozenset({"--json", "-v", "--verbose", "--discover-mcps"})


def _resolve_project_path_option(args: Namespace) -> str:
    positional = getattr(args, "path", None)
    flag = getattr(args, "project", None)
    if positional is not None and flag is not None:
        if Path(positional).resolve() != Path(flag).resolve():
            raise CliFailure(
                "cli.usage",
                "conflicting positional path and --project arguments",
            )
        resolved = flag
    elif positional is not None:
        resolved = positional
    elif flag is not None:
        resolved = flag
    else:
        resolved = "."
    args.project = resolved
    return resolved


class _BuildVersionAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        from literate_ai.build_version import cli_version_label

        print(f"{parser.prog} {cli_version_label()}")
        parser.exit()


_DEBUG_PATH_SUFFIXES = (".json", ".ndjson", ".log", ".txt", ".out")
_TOP_LEVEL_COMMANDS = frozenset(
    {
        "help",
        "version",
        "status",
        "doctor",
        "onboard",
        "init",
        "update",
        "reparent",
        "verify",
        "lock",
        "plan",
        "generate",
        "rebuild",
        "build",
        "test",
        "run",
        "package",
        "clean",
        "really-clean",
        "release",
        "catalog",
        "graph",
        "render",
        "component",
        "learn",
        "project",
        "cache",
        "skills",
        "config",
        "worker",
        "matrix",
        "perf",
        "profile",
        "spec",
        "prompt",
        "flavor",
        "design",
        "shadow",
        "task",
        "video",
        "docs",
    }
)
_CLI_CATALOG_EPILOG = """
SDLC catalog (verbs unchanged; grouped for flow):

  Adopt / template
    litai doctor
    litai onboard create | adopt | remove
    litai onboard orchestrate plan | check | initialize
    litai onboard orchestrate refresh plan | check | apply
    litai status
    litai init
    litai init --convert [--plan]
    litai init PATH --from URL[#REVISION]
    litai update
    litai reparent URL[#REVISION]|none
    litai catalog copy
    litai flavor add

  Dev workflow
    litai orchestrate plan | run
    litai task queue | backlog | in-progress | stale | show | validate
    litai task milestone show | set
    litai task intake | promote | claim | verify-claim | checkpoint
    litai task release | reclaim | complete
    litai verify
    litai lock
    litai plan
    litai generate
    litai rebuild
    litai build | test | run
    litai package plan | build | verify
    litai video init | plan | build | verify
    litai clean | really-clean

  Release
    litai release plan | prepare | check | publish | verify-published
    litai release backport | backport-status | advance-default-branch
    litai release evidence explain | index | show | prune

  Authority / catalog
    litai catalog graph | migrate-flavor-names
    litai graph [show | rebalance]
    litai project validate | documentation-update | documentation-review
    litai project agent-entrypoints [PATH]
    litai project layout plan [--project PATH]
    litai project tracker inspect | peer-work | parent checkout | ci-plan
    litai project retained-cargo check | materialize | admit
    litai project retained-python check | materialize | admit | retire
    litai project test-receipt run-retained | promote-retained | update | check
    litai project test-receipt require-current
    litai project test-receipt verify-evidence | publish-evidence
    litai project test-receipt require-current-evidence
    litai project source-intelligence sync | check
    litai project mac-contract
    litai docs impact | check
    litai component migrate
    litai learn
    litai design refine | explain | accept
    litai shadow plan | create | pr-plan | pr-capture | pr-status | status
    litai shadow pr-operations | pr-source-plan | pr-source-stage | pr-source-status
    litai shadow sync plan | apply
    litai shadow qualify plan | apply
    litai shadow repair plan | apply | export-plan | export
    litai shadow reconcile accept | reject

  Operator
    litai config paths | migrate [--apply]
    litai worker verify-model | probe | wheelhouse export
    litai worker bootstrap | execute | execute-retained | acknowledge
    litai matrix
    litai perf show | chart
    litai profile
    litai cache publish
    litai skills evaluate
    litai prompt translate
    litai version check

  Inverse / aspirational
    litai spec format | validate | explain | status | derive | audit | review
    litai spec accept | qualify | refresh | conformance | coverage | diff
    litai spec attest | skills | scxml-review | merge

Global diagnostics: --json (stdout envelope), -v/--verbose (subprocess output),
--debug/--debug=FILE (SDLC stages, child argv, and spec maps on stderr or FILE).
"""


def _handle(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    if args.command == "orchestrate":
        from .repository_lifecycle import repository_lifecycle_from_args

        return repository_lifecycle_from_args(args)
    if args.command in {"status", "doctor"}:
        operator_status_from_args = load_symbol(
            "literate_ai.cli.operator", "operator_status_from_args"
        )
        return operator_status_from_args(args), 0
    if args.command == "onboard":
        if args.onboard_command == "orchestrate":
            from .orchestration import orchestration_from_args

            return orchestration_from_args(args), 0
        onboard_from_args = load_symbol("literate_ai.cli.operator", "onboard_from_args")
        return onboard_from_args(args), 0
    if args.command in {"clean", "really-clean"}:
        from literate_ai.cache_directories import (
            CacheDirectoryError,
            clean_cache_directories,
            resolve_cache_directories,
        )

        project_root = Path(args.project).resolve(strict=True)
        try:
            directories = resolve_cache_directories(project_root)
            removed = clean_cache_directories(
                project_root,
                remove_generated_sources=args.command == "really-clean",
            )
        except CacheDirectoryError as exc:
            raise CliFailure("cache.clean_refused", str(exc)) from exc
        return {
            "schema": "literate-ai/cache-clean-result@1",
            "project": str(project_root),
            "build_dir": str(directories.build_dir),
            "obj_dir": str(directories.obj_dir),
            "removed": [str(path) for path in removed],
            "generated_sources_removed": args.command == "really-clean",
        }, 0
    if args.command == "version":
        from literate_ai.version_check import VersionCheckError, check_versions

        try:
            report = check_versions(
                project_path=None if args.no_project else Path(args.project),
                require_project=args.require_project,
                require_release_tag=args.require_release_tag,
            )
        except VersionCheckError as exc:
            raise CliFailure(exc.code, str(exc)) from exc
        return report, 0 if report["ok"] else 1
    if args.command == "learn":
        from .learning import learning_plan_from_args

        return learning_plan_from_args(args), 0
    if args.command == "design":
        from .design import design_from_args

        return design_from_args(args)
    if args.command == "shadow":
        from .shadow import shadow_from_args

        return shadow_from_args(args), 0
    if args.command == "release":
        from .release import release_from_args

        return release_from_args(args)
    if args.command == "package":
        from .package import package_from_args

        return package_from_args(args)
    if args.command == "flavor":
        from .flavor import flavor_add_from_args

        return flavor_add_from_args(args), 0
    if args.command == "matrix":
        from .target_matrix import target_matrix_from_args

        return target_matrix_from_args(args)
    if args.command == "perf":
        from .perf import perf_from_args

        return perf_from_args(args)
    if args.command == "worker":
        from .worker import worker_from_args

        return worker_from_args(args)
    if args.command == "config":
        from .config import config_from_args

        return config_from_args(args)
    if args.command == "work":
        from .work import work_from_args

        return work_from_args(args)
    if args.command == "task":
        from .tasks import task_from_args

        return task_from_args(args)
    if args.command == "video":
        from .video import video_from_args

        return video_from_args(args)
    if args.command == "document":
        from .document import document_from_args

        return document_from_args(args)
    if args.command == "init":
        from .project import init_project_from_args

        return init_project_from_args(args), 0
    if args.command == "cache":
        from .cache import cache_publish_from_args

        return cache_publish_from_args(args), 0
    if args.command == "skills":
        if args.skills_command == "evaluate":
            from .skills import skills_evaluate_from_args

            return skills_evaluate_from_args(args), 0
        if args.skills_command == "ablate":
            from .skills import skills_ablate_from_args

            return skills_ablate_from_args(args), 0
        if args.skills_command == "mine-mistakes":
            from .skills import skills_mine_mistakes_from_args

            return skills_mine_mistakes_from_args(args), 0
        if args.skills_command == "check-enforcers":
            from .skills import skills_check_enforcers_from_args

            return skills_check_enforcers_from_args(args)
        if args.skills_command == "mixin":
            from .skills import skills_mixin_from_args

            return skills_mixin_from_args(args), 0
    if args.command == "prompt":
        if args.prompt_command == "translate":
            from .prompt import prompt_translate_from_args

            return prompt_translate_from_args(args), 0
    if args.command == "catalog":
        if args.catalog_command == "copy":
            from .catalog import catalog_copy_from_args

            return catalog_copy_from_args(args), 0
        if args.catalog_command == "graph":
            from .catalog import catalog_graph_from_args

            return catalog_graph_from_args(args), 0
        if args.catalog_command == "migrate-flavor-names":
            from .catalog import catalog_migrate_flavor_names_from_args

            return catalog_migrate_flavor_names_from_args(args), 0
    if args.command == "graph":
        from .catalog import authority_graph_from_args

        return authority_graph_from_args(args), 0
    if args.command == "render":
        if args.render_command == "tree":
            from .render_tree import plan_tree_from_args

            return plan_tree_from_args(args)
        if args.render_command == "site":
            from .render import render_site_from_args

            return render_site_from_args(args)
        from .render import render_dashboard_from_args, render_html_from_args

        return (
            render_dashboard_from_args(args)
            if args.render_command == "dashboard"
            else render_html_from_args(args)
        )
    if args.command == "build":
        from .build_run import build_from_args

        return build_from_args(args), 0
    if args.command == "test":
        if getattr(args, "test_command", None) == "impact":
            test_impact_from_args = load_symbol(
                "literate_ai.cli.test_impact", "test_impact_from_args"
            )
            return test_impact_from_args(args)
        if getattr(args, "test_command", None) == "fast-check":
            test_fast_check_from_args = load_symbol(
                "literate_ai.cli.test_impact", "test_fast_check_from_args"
            )
            return test_fast_check_from_args(args)
        from .build_run import test_from_args

        return test_from_args(args), 0
    if args.command == "run":
        from .build_run import run_from_args

        return run_from_args(args)
    if args.command == "verify":
        from .verify import verify_project_from_args

        return verify_project_from_args(args)
    if args.command == "update":
        from .project import update_project_from_args

        return update_project_from_args(args), 0
    if args.command == "reparent":
        from .project import reparent_project_from_args

        return reparent_project_from_args(args), 0
    if args.command == "lock":
        from .component_locks import component_lock_from_args

        return component_lock_from_args(args)
    if args.command == "component":
        from .component_authoring import component_authoring_from_args

        if args.component_command == "migrate":
            return component_authoring_from_args(args)
        raise CliFailure("cli.usage", "a component command is required")
    if args.command == "project":
        if args.project_command == "retained-inputs":
            from .retained_project import author_retained_inputs_from_args

            return author_retained_inputs_from_args(args), 0
        if args.project_command == "qualify":
            from .authored_qualification import authored_qualification_from_args

            return authored_qualification_from_args(args), 0
        from .project import (
            agent_entrypoints_from_args,
            documentation_review_from_args,
            documentation_update_from_args,
            mac_project_contract_from_args,
            parent_checkout_from_args,
            parent_readme_from_args,
            project_ci_plan_from_args,
            project_ci_verify_from_args,
            project_guidance_from_args,
            project_layout_from_args,
            project_lifecycle_from_args,
            project_peer_work_from_args,
            project_source_intelligence_from_args,
            project_test_receipt_from_args,
            project_tracker_from_args,
            project_worktree_from_args,
            validate_project_from_args,
        )

        if args.project_command == "validate":
            return validate_project_from_args(args), 0
        if args.project_command == "agent-entrypoints":
            report = agent_entrypoints_from_args(args)
            return report, 0 if report["ready"] else 1
        if args.project_command == "layout":
            _resolve_project_path_option(args)
            report = project_layout_from_args(args)
            if args.layout_command != "plan" or args.migration:
                return report, 0
            return report, 0 if report["planning_complete"] else 1
        if args.project_command == "ci-plan":
            return project_ci_plan_from_args(args), 0
        if args.project_command == "ci":
            report = project_ci_verify_from_args(args)
            return report, 0 if report["observation_status"] == "verified" else 1
        if args.project_command == "guidance":
            return project_guidance_from_args(args), 0
        if args.project_command == "native-child":
            from .native_child import native_child_from_args

            return native_child_from_args(args), 0
        if args.project_command == "lifecycle":
            return project_lifecycle_from_args(args), 0
        if args.project_command == "source-intelligence":
            return project_source_intelligence_from_args(args), 0
        if args.project_command == "parent-readme":
            return parent_readme_from_args(args), 0
        if args.project_command == "documentation-review":
            return documentation_review_from_args(args), 0
        if args.project_command == "documentation-update":
            return documentation_update_from_args(args), 0
        if args.project_command == "mac-contract":
            return mac_project_contract_from_args(args), 0
        if args.project_command == "peer-work":
            return project_peer_work_from_args(args), 0
        if args.project_command == "worktree":
            return project_worktree_from_args(args), 0
        if args.project_command == "tracker":
            return project_tracker_from_args(args), 0
        if args.project_command == "parent":
            return parent_checkout_from_args(args), 0
        if args.project_command == "convert-stage":
            _resolve_project_path_option(args)
            conversion_authority_from_args = load_symbol(
                "literate_ai.cli.operator", "conversion_authority_from_args"
            )
            return conversion_authority_from_args(args), 0
        if args.project_command == "adopt-original":
            _resolve_project_path_option(args)
            from .original_adoption import original_adoption_from_args

            return original_adoption_from_args(args), 0
        if args.project_command == "retained-scope":
            _resolve_project_path_option(args)
            retained_scope_from_args = load_symbol(
                "literate_ai.cli.operator", "retained_scope_from_args"
            )
            return retained_scope_from_args(args), 0
        if args.project_command == "identity":
            _resolve_project_path_option(args)
            project_identity_from_args = load_symbol(
                "literate_ai.cli.operator", "project_identity_from_args"
            )
            return project_identity_from_args(args), 0
        if args.project_command == "retained-harness":
            _resolve_project_path_option(args)
            retained_harness_from_args = load_symbol(
                "literate_ai.cli.operator", "retained_harness_from_args"
            )
            return retained_harness_from_args(args), 0
        if args.project_command == "relocate-implementation":
            relocate_implementation_from_args = load_symbol(
                "literate_ai.cli.operator", "relocate_implementation_from_args"
            )
            return relocate_implementation_from_args(args), 0
        if args.project_command == "retained-cargo":
            retained_cargo_from_args = load_symbol(
                "literate_ai.cli.retained_cargo", "retained_cargo_from_args"
            )
            return retained_cargo_from_args(args), 0
        if args.project_command == "retained-python":
            from .retained_python import retained_python_from_args

            return retained_python_from_args(args), 0
        if args.project_command == "test-checkpoint":
            from .test_checkpoints import test_checkpoint_from_args

            return test_checkpoint_from_args(args)
        return project_test_receipt_from_args(args), 0
    if args.command == "plan":
        from .generation import plan_from_args

        return plan_from_args(args), 0
    if args.command == "generate":
        from .generation import generate_from_args

        return generate_from_args(args), 0
    if args.command == "rebuild":
        from .rebuild import rebuild_from_args

        return rebuild_from_args(args), 0
    if args.command == "profile":
        from .profile import profile_from_args

        return profile_from_args(args), 0
    if args.command == "docs":
        from .docs_impact import docs_from_args

        return docs_from_args(args)
    from .source_to_specification import spec_from_args

    return spec_from_args(args)


def _parser() -> JsonArgumentParser:
    from ._parsers import (
        add_package_parser,
        add_shadow_parser,
        add_spec_parser,
    )
    from ._parsers_lifecycle import (
        add_build_test_run_parsers,
        add_init_parser,
        add_onboard_parsers,
        add_plan_generate_rebuild_parsers,
    )
    from ._parsers_ops import (
        add_catalog_skills_render_parsers,
        add_config_work_parsers,
        add_core_status_parsers,
        add_media_and_worker_parsers,
        add_perf_matrix_parsers,
    )
    from ._parsers_project import add_project_parser
    from .design import add_design_parser
    from .docs_impact import add_docs_parser
    from .flavor import add_flavor_parser
    from .release import add_release_parser
    from .tasks import register_task_parser

    default_queue_path = "docs/roadmap/active-work.md"
    project_types = (
        "application",
        "component-only",
        "document-generator",
        "firmware",
        "full-stack",
        "library",
        "open-ended",
    )

    parser = JsonArgumentParser(
        prog="litai",
        description=(
            "Release-engineering and SDLC harness for specification-led software. "
            "Front door: litai doctor, litai onboard create, litai onboard adopt "
            "(native in-place by default; --profile convert for explicit conversion), "
            "and litai onboard remove; then the evidence-gated dev workflow (status, "
            "verify, lock, plan, rebuild) and versioned release. Build-system Flavors "
            "may delegate native work to Bazel, Buck, CMake, or another authorized "
            "driver without making that build tool the specification authority."
        ),
        epilog=_CLI_CATALOG_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version",
        action=_BuildVersionAction,
        nargs=0,
        help="show build version and exit",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit the complete stable JSON envelope even on an interactive terminal",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="show redacted subprocess commands and bounded output on stderr",
    )
    parser.add_argument(
        "--discover-mcps",
        action="store_true",
        help=(
            "probe operator-catalog MCP command hints for reachability "
            "(off by default; does not write tokens or mcps.json)"
        ),
    )
    parser.add_argument(
        "--debug",
        default=None,
        metavar="FILE",
        help=(
            "trace SDLC stages and redacted child argv to stderr (`-`) or FILE; "
            "also enable spec-to-source maps. Does not change stdout. Distinct from "
            "--verbose (child stdout/stderr)"
        ),
    )
    commands = parser.add_subparsers(
        dest="command", required=True, parser_class=JsonArgumentParser
    )
    add_core_status_parsers(commands)
    add_onboard_parsers(commands, project_types=project_types)
    add_design_parser(commands)
    add_shadow_parser(commands)
    add_release_parser(commands)
    add_package_parser(commands)
    add_flavor_parser(commands)
    add_perf_matrix_parsers(commands)
    add_config_work_parsers(commands)
    register_task_parser(commands, parser_class=JsonArgumentParser)
    add_media_and_worker_parsers(commands)
    add_init_parser(commands, project_types=project_types)
    add_catalog_skills_render_parsers(commands)
    add_build_test_run_parsers(commands, default_queue_path=default_queue_path)
    add_project_parser(commands)
    add_plan_generate_rebuild_parsers(commands)
    add_spec_parser(commands)
    add_docs_parser(commands)
    return parser

def _help_topic_parser(
    parser: argparse.ArgumentParser, topic: Sequence[str]
) -> argparse.ArgumentParser:
    """Resolve an exact command path without executing any command parser."""

    selected = parser
    resolved: list[str] = []
    for command in topic:
        subcommands: dict[str, argparse.ArgumentParser] | None = None
        for action in selected._actions:
            choices = getattr(action, "choices", None)
            if isinstance(choices, dict) and all(
                isinstance(value, argparse.ArgumentParser) for value in choices.values()
            ):
                subcommands = choices
                break
        if subcommands is None or command not in subcommands:
            prefix = " ".join(resolved) or "litai"
            available = ""
            if subcommands:
                available = "; available: " + ", ".join(sorted(subcommands))
            raise CliFailure(
                "cli.help_topic_unknown",
                f"unknown help topic after {prefix}: {command}{available}",
            )
        selected = subcommands[command]
        resolved.append(command)
    return selected


def _is_global_token(item: str) -> bool:
    return (
        item in _GLOBAL_BOOL_FLAGS or item == "--debug" or item.startswith("--debug=")
    )


def _looks_like_debug_path(token: str) -> bool:
    if token in _TOP_LEVEL_COMMANDS:
        return False
    if token == "-":
        return True
    if token.startswith("-"):
        return False
    lowered = token.casefold()
    return "/" in token or "\\" in token or lowered.endswith(_DEBUG_PATH_SUFFIXES)


def _normalize_help_arguments(arguments: Sequence[str]) -> tuple[str, ...]:
    """Make ``COMMAND [SUBCOMMAND ...] help`` the scoped-help verb form."""

    values = tuple(arguments)
    non_global = tuple(value for value in values if not _is_global_token(value))
    if len(non_global) >= 2 and non_global[-1] == "help" and non_global[0] != "help":
        global_options = tuple(value for value in values if _is_global_token(value))
        return (*global_options, "help", *non_global[:-1])
    return values


def _normalize_global_arguments(arguments: Sequence[str]) -> tuple[str, ...]:
    """Accept global diagnostics before or after a verb, stopping at ``--``.

    ``--debug`` is rewritten to ``--debug=-`` (stderr) or ``--debug=PATH`` so
    argparse never steals the following command verb as a file argument.
    """

    globals_: list[str] = []
    remainder: list[str] = []
    passthrough = False
    values = list(arguments)
    index = 0
    while index < len(values):
        value = values[index]
        if value == "--":
            passthrough = True
            remainder.append(value)
            index += 1
            continue
        if passthrough:
            remainder.append(value)
            index += 1
            continue
        if value in _GLOBAL_BOOL_FLAGS:
            globals_.append(value)
            index += 1
            continue
        if value == "--debug" or value.startswith("--debug="):
            if value == "--debug":
                nxt = values[index + 1] if index + 1 < len(values) else None
                if nxt is not None and _looks_like_debug_path(nxt):
                    globals_.append(f"--debug={nxt}")
                    index += 2
                    continue
                globals_.append("--debug=-")
                index += 1
                continue
            globals_.append(value if value != "--debug=" else "--debug=-")
            index += 1
            continue
        remainder.append(value)
        index += 1
    return (*globals_, *remainder)


def _update_moving_counts(counts: object) -> dict[str, int]:
    if not isinstance(counts, dict):
        return {}
    moving: dict[str, int] = {}
    for key in ("conflict", "mergeable", "upstream-added", "upstream-only"):
        value = counts.get(key)
        if isinstance(value, int) and value:
            moving[key] = value
    return moving


def _update_settled_count(counts: object) -> int:
    if not isinstance(counts, dict):
        return 0
    return sum(
        value
        for key, value in counts.items()
        if key in {"unchanged", "already-current", "local-only", "preserved-dynamic"}
        and isinstance(value, int)
    )


def _human_update_conflict_lines(files: object, diffs: object) -> list[str]:
    """Print ours/theirs conflict markers; fall back to paths when diffs are absent."""

    by_path: dict[str, dict[str, object]] = {}
    if isinstance(diffs, list):
        for item in diffs:
            if isinstance(item, dict) and isinstance(item.get("path"), str):
                by_path[item["path"]] = item
    conflicts: list[dict[str, object]] = []
    if isinstance(files, list):
        for item in files:
            if isinstance(item, dict) and item.get("classification") == "conflict":
                conflicts.append(item)
    lines: list[str] = []
    for item in conflicts:
        path = item.get("path")
        if not isinstance(path, str):
            continue
        diff = by_path.get(path, item)
        unified = diff.get("unified_diff")
        if isinstance(unified, str) and unified.strip():
            lines.append(unified.rstrip("\n"))
        else:
            lines.append(f"    conflict: {path}")
    return lines


def _human_update_movement_lines(
    counts: object, files: object, *, heading: str, diffs: object = None
) -> list[str]:
    moving = _update_moving_counts(counts)
    lines = [heading]
    if not moving:
        lines.append("  Nothing in this half has moved.")
    else:
        for key in ("conflict", "mergeable", "upstream-added", "upstream-only"):
            if moving.get(key):
                lines.append(f"  {moving[key]} {key}")
        lines.extend(_human_update_conflict_lines(files, diffs))
    settled = _update_settled_count(counts)
    lines.append(f"  {settled} file(s) need no decision.")
    return lines


def _human_update_text(result: dict[str, Any]) -> str:
    """Summarize an update plan; the per-file identity table is machine material."""

    if result.get("schema") == "literate-ai/composite-project-update@1":
        return _human_composite_update_text(result)

    counts = result.get("counts") or {}
    moving = _update_moving_counts(counts)
    lines = [f"Literate AI update: {result.get('mode', 'plan')}"]
    if not moving:
        lines.append("Nothing upstream has moved.")
    else:
        lines.append("Upstream movement:")
        for key in ("conflict", "mergeable", "upstream-added", "upstream-only"):
            if moving.get(key):
                lines.append(f"  {moving[key]} {key}")
        lines.extend(
            _human_update_conflict_lines(
                result.get("files"), result.get("conflict_diffs")
            )
        )
    lines.append(f"{_update_settled_count(counts)} file(s) need no decision.")
    return _human_update_footer(result, lines)


def _human_composite_update_text(result: dict[str, Any]) -> str:
    lines = [f"Literate AI update: {result.get('mode', 'plan')}"]
    pinned = [
        item
        for item in result.get("parent_selectors") or []
        if isinstance(item, dict) and item.get("pinned")
    ]
    if pinned:
        for item in pinned:
            lines.append(
                f"Parent is pinned to exact commit {item.get('requested_revision')}."
            )
        lines.append(
            "This cannot follow later commits. Use --unpin, --follow-ref REF, "
            "or --allow-major."
        )
    follow = result.get("follow")
    if isinstance(follow, dict):
        lines.append(
            f"Parent selector change: {follow.get('from')} -> {follow.get('to')}."
        )
        if follow.get("applied"):
            lines.append("Parent selector change applied.")
        elif result.get("mode") != "applied":
            lines.append("Use --apply to write the parent-selector change.")
    raw_framework = result.get("framework")
    framework = raw_framework if isinstance(raw_framework, dict) else {}
    raw_lineage = result.get("repository_lineage")
    lineage = raw_lineage if isinstance(raw_lineage, dict) else {}
    lines.extend(
        _human_update_movement_lines(
            framework.get("counts"),
            framework.get("files"),
            heading="Framework templates:",
            diffs=framework.get("conflict_diffs"),
        )
    )
    lines.extend(
        _human_update_movement_lines(
            lineage.get("counts"),
            lineage.get("files"),
            heading="Inherited catalogs:",
            diffs=lineage.get("conflict_diffs"),
        )
    )
    framework_moving = _update_moving_counts(framework.get("counts"))
    lineage_moving = _update_moving_counts(lineage.get("counts"))
    if (
        not pinned
        and not isinstance(follow, dict)
        and not framework_moving
        and not lineage_moving
        and not result.get("changed")
    ):
        lines.append("Nothing upstream has moved.")
    return _human_update_footer(result, lines)


def _human_update_footer(result: dict[str, Any], lines: list[str]) -> str:
    repository = result.get("repository_lineage")
    repository_applied = (
        repository.get("applied") if isinstance(repository, dict) else None
    )
    if isinstance(repository_applied, dict):
        lines.append(
            "Inherited catalogs: "
            f"applied {len(repository_applied.get('applied') or [])}, "
            f"adopted {len(repository_applied.get('adopted') or [])}, "
            "took upstream for "
            f"{len(repository_applied.get('taken_upstream') or [])}."
        )
        kept_local = repository_applied.get("kept_local") or []
        if kept_local:
            lines.append(f"Kept {len(kept_local)} retired path(s) as local authority.")
        for key, paths in sorted((repository_applied.get("refused") or {}).items()):
            lines.append(f"  refused {len(paths)} {key}")
    applied = result.get("applied")
    if not isinstance(applied, dict):
        framework = result.get("framework")
        if isinstance(framework, dict) and isinstance(framework.get("applied"), dict):
            applied = framework["applied"]
    if isinstance(applied, dict):
        lines.append(
            f"Applied {len(applied.get('applied') or [])}, "
            f"adopted {len(applied.get('adopted') or [])}."
        )
        for key, paths in sorted((applied.get("refused") or {}).items()):
            lines.append(f"  refused {len(paths)} {key}")
    recorded = result.get("work_items_recorded")
    if isinstance(recorded, dict):
        added = recorded.get("recorded") or []
        lines.append(
            f"Recorded {len(added)} work item(s) in {recorded.get('queue_path')}."
            if added
            else "No new work items; the queue already covers this."
        )
    if result.get("apply_supported") is False and not isinstance(applied, dict):
        lines.append("This is a plan. Use --apply to write the safe subset.")
    elif (
        result.get("schema") == "literate-ai/composite-project-update@1"
        and result.get("mode") != "applied"
        and result.get("apply_supported") is True
    ):
        lines.append("This is a plan. Use --apply to write the safe subset.")
    reviews = result.get("conflict_reviews")
    if isinstance(reviews, list) and reviews:
        lines.append("Conflict reviews (plan-only, not written):")
        for item in reviews:
            if not isinstance(item, dict):
                continue
            lines.append(f"  {item.get('path')}: {item.get('decision')}")
    lines.append("Unchanged and already-current files are omitted.")
    return "\n".join(lines) + "\n"


def _human_verify_text(result: dict[str, Any]) -> str:
    """Render each gate on its own line; one failure must not hide the others."""

    lines = [
        "Literate AI verify: " + ("passed" if result.get("ok") else "FAILED"),
        f"Project: {result.get('project')}",
    ]
    for item in result.get("gates") or []:
        if not isinstance(item, dict):
            continue
        mark = {"pass": "  ok  ", "fail": " FAIL ", "skipped": " skip "}.get(
            str(item.get("state")), " ???  "
        )
        lines.append(f"{mark} {item.get('gate'):<20} {item.get('detail', '')}")
    return "\n".join(lines) + "\n"


def _human_build_text(result: dict[str, Any]) -> str:
    """Say whether it passed and how to run it; that is the whole first-run need."""

    if result.get("authority_mode") == "retained-project":
        from .retained_project import human_retained_project_text

        return human_retained_project_text(result, command="build")
    summary = result.get("test_summary") or {}
    lines = [
        "Literate AI build: " + ("passed" if result.get("passed") else "FAILED"),
        f"Component: {result.get('component')}",
    ]
    if isinstance(summary, dict) and summary.get("total"):
        lines.append(
            f"Tests: {summary.get('passed', 0)}/{summary.get('total', 0)} passed"
        )
    lines.append(f"Artifact: {result.get('artifact')}")
    if result.get("run"):
        lines.append(f"Run it with: {result['run']}")
    return "\n".join(lines) + "\n"


def _human_run_text(result: dict[str, Any]) -> str:
    """The application's own output already went to stdout; add only provenance."""

    status = result.get("exit_status")
    lines = [f"Literate AI run: {result.get('component')} exited {status}"]
    source = result.get("arguments_source")
    if source and source != "supplied":
        lines.append(f"Arguments came from the declared {source}.")
    return "\n".join(lines) + "\n"


def _human_operator_status_text(result: dict[str, Any]) -> str:
    human_operator_status_text = load_symbol(
        "literate_ai.cli.operator", "human_operator_status_text"
    )
    return human_operator_status_text(result)


def _human_onboard_text(result: dict[str, Any]) -> str:
    if result.get("schema") in {
        "literate-ai/orchestration-plan@1",
        "literate-ai/orchestration-check@1",
        "literate-ai/orchestration-initialization-plan@1",
        "literate-ai/orchestration-initialization-check@1",
        "literate-ai/orchestration-initialization@1",
        "literate-ai/orchestration-refresh-plan@1",
        "literate-ai/orchestration-refresh-check@1",
        "literate-ai/orchestration-refresh-apply@1",
    }:
        from .orchestration import human_orchestration_text

        return human_orchestration_text(result)
    human_onboard_text = load_symbol("literate_ai.cli.operator", "human_onboard_text")
    return human_onboard_text(result)


def _human_conversion_authority_text(result: dict[str, Any]) -> str:
    human_conversion_authority_text = load_symbol(
        "literate_ai.cli.operator", "human_conversion_authority_text"
    )
    return human_conversion_authority_text(result)


def _human_test_text(result: dict[str, Any]) -> str:
    if result.get("authority_mode") == "retained-project":
        from .retained_project import human_retained_project_text

        return human_retained_project_text(result, command="test")
    summary = result.get("test_summary")
    lines = [
        f"Literate AI test: {result.get('component')} "
        f"{'passed' if result.get('passed') else 'failed'}"
    ]
    if isinstance(summary, dict):
        lines.append(
            f"Tests: {summary.get('passed', 0)} passed, "
            f"{summary.get('failed', 0)} failed, "
            f"{summary.get('skipped', 0)} skipped"
        )
    return "\n".join(lines) + "\n"


def _human_test_impact_text(result: dict[str, Any]) -> str:
    human_test_impact_text = load_symbol(
        "literate_ai.cli.test_impact", "human_test_impact_text"
    )
    return human_test_impact_text(result)


def _human_test_fast_check_text(result: dict[str, Any]) -> str:
    human_test_fast_check_text = load_symbol(
        "literate_ai.cli.test_impact", "human_test_fast_check_text"
    )
    return human_test_fast_check_text(result)


def _command_name(arguments: Sequence[str]) -> str:
    positional = tuple(item for item in arguments if not _is_global_token(item))
    if (
        len(positional) >= 2
        and positional[0] == "test"
        and positional[1] in {"impact", "fast-check"}
    ):
        return f"test.{positional[1]}"
    if len(positional) >= 2 and positional[0] in {
        "perf",
        "project",
        "package",
        "release",
        "spec",
        "version",
        "worker",
        "config",
        "catalog",
        "flavor",
        "render",
        "prompt",
        "skills",
        "design",
    }:
        return f"{positional[0]}.{positional[1]}"
    return positional[0] if positional else "unknown"


def _interactive(stream: TextIO) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError):
        return False


def _display_command(argv: Sequence[object]) -> str:
    values = tuple(str(item) for item in argv)
    return subprocess.list2cmdline(values) if os.name == "nt" else shlex.join(values)


def _human_rebuild_text(result: dict[str, Any]) -> str:
    """Render the successful Standard path without discarding JSON evidence."""

    if result.get("authority_mode") == "retained-project":
        from .retained_project import human_retained_project_text

        return human_retained_project_text(result, command="rebuild")
    if result.get("schema") != "literate-ai/project-rebuild@1":
        return "Literate AI rebuild completed. Use --json for complete evidence.\n"
    lines = [f"Literate AI rebuild: {'passed' if result.get('passed') else 'failed'}"]
    lines.append(f"Project: {result.get('project_id', 'unknown')}")
    dag = result.get("dag")
    if isinstance(dag, dict):
        lines.append("DAG:")
        layers = dag.get("layers", [])
        if isinstance(layers, list):
            for layer in layers:
                if not isinstance(layer, dict):
                    continue
                components = layer.get("components", [])
                rendered = []
                if isinstance(components, list):
                    for component in components:
                        if isinstance(component, dict):
                            rendered.append(
                                f"{component.get('coordinate', 'unknown')} "
                                f"[{component.get('source', 'unknown')}]"
                            )
                lines.append(f"  {layer.get('index', '?')}: " + ", ".join(rendered))
        edges = dag.get("edges", [])
        if isinstance(edges, list) and edges:
            lines.append("Edges:")
            for edge in edges:
                if isinstance(edge, dict):
                    lines.append(
                        f"  {edge.get('provider', 'unknown')} -> "
                        f"{edge.get('consumer', 'unknown')} "
                        f"({edge.get('kind', 'unknown')})"
                    )
    cache = result.get("build_cache")
    if isinstance(cache, dict):
        lines.append(
            "Build cache: "
            f"{cache.get('hits', 0)} hit(s), {cache.get('misses', 0)} miss(es)"
        )
    repair = result.get("repair")
    if isinstance(repair, dict):
        lines.append(
            f"Repair: {repair.get('status', 'unknown')} "
            f"({repair.get('attempts', 0)} attempt(s))"
        )
    summary = result.get("test_summary")
    if isinstance(summary, dict):
        lines.append(
            "Tests: "
            f"{summary.get('passed', 0)} passed, "
            f"{summary.get('failed', 0)} failed, "
            f"{summary.get('skipped', 0)} skipped"
        )
    lines.append(f"Artifact: {result.get('artifact', 'unavailable')}")
    execution = result.get("execution_command")
    if isinstance(execution, dict) and isinstance(execution.get("argv"), list):
        lines.append(f"Execute: {_display_command(execution['argv'])}")
        lines.append(f"Working directory: {execution.get('cwd', '.')}")
    lines.append(
        "Receipt: "
        + (
            "committed and current"
            if result.get("receipt_committed")
            else "generated but not committed"
        )
    )
    lines.append("Use --json for complete content-identified evidence.")
    return "\n".join(lines) + "\n"


_HUMAN_RENDERERS = {
    "status": _human_operator_status_text,
    "doctor": _human_operator_status_text,
    "onboard": _human_onboard_text,
    "project.convert-stage": _human_conversion_authority_text,
    "rebuild": _human_rebuild_text,
    "update": _human_update_text,
    "verify": _human_verify_text,
    "build": _human_build_text,
    "test": _human_test_text,
    "test.impact": _human_test_impact_text,
    "test.fast-check": _human_test_fast_check_text,
    "run": _human_run_text,
}


def _perf_build_root(args: argparse.Namespace) -> Path | None:
    """Anchor performance telemetry to the invoked project's own OBJ_DIR.

    A relative ``OBJ_DIR`` must resolve against the project this exact
    command targets, not this process's ambient working directory --
    otherwise a command invoked with ``--project`` pointing elsewhere (or a
    test harness with a different cwd) writes telemetry into the wrong tree.
    Once a usable project root is known, every fallback stays anchored to
    that root too: never hand off to the recorder's own environment-only
    default, which would re-read an unanchored relative ``OBJ_DIR`` and
    reintroduce exactly the leak this function exists to prevent. Falls
    back to no explicit root only when no project was declared at all;
    performance telemetry must never fail, slow, or redirect the command it
    is only observing.
    """

    project = getattr(args, "project", None)
    if project is None and getattr(args, "command", None) in {
        "init",
        "onboard",
        "update",
    }:
        project = getattr(args, "path", None)
    if project is None:
        return None
    try:
        project_root = Path(project).resolve(strict=True)
    except OSError:
        return None
    try:
        from literate_ai.cache_directories import (
            CacheDirectoryError,
            select_cache_directories,
        )
        from literate_ai.projects import ProjectError

        return select_cache_directories(
            project_root,
            build_dir=getattr(args, "build_dir", None),
            obj_dir=getattr(args, "obj_dir", None),
        ).obj_dir
    except (CacheDirectoryError, ProjectError):
        from literate_ai.projects import ProjectConfigurationStore

        try:
            return (
                ProjectConfigurationStore.context(project_root).framework_root
                / "_build"
            )
        except ProjectError:
            return project_root / "_build"


def _run_operator_mcp_discovery(args: Namespace, errors: TextIO) -> None:
    if not getattr(args, "discover_mcps", False):
        return
    from literate_ai.adapters.mcp_runtime import (
        active_mcp_transport,
        discover_catalog_mcps,
        report_discovery,
    )
    from literate_ai.adapters.user_config import (
        UserConfigError,
        load_user_mcp_catalog,
    )
    from literate_ai.contracts.user_mcp import EMPTY_USER_MCP_CATALOG

    try:
        catalog = load_user_mcp_catalog()
    except UserConfigError:
        catalog = EMPTY_USER_MCP_CATALOG
    ids = discover_catalog_mcps(
        catalog,
        enabled=True,
        transport=active_mcp_transport(),
    )
    report_discovery(ids, enabled=True, stderr=errors)


def _fan_out_operator_mcp_event(journal_path: Path | None, errors: TextIO) -> None:
    if journal_path is None:
        return
    from literate_ai.adapters.mcp_runtime import (
        active_mcp_transport,
        fan_out_author_event,
        load_project_channels,
    )
    from literate_ai.adapters.user_config import (
        UserConfigError,
        load_user_mcp_catalog,
    )
    from literate_ai.contracts.channel_events import ChannelEvent

    try:
        event = ChannelEvent.from_dict(
            json.loads(journal_path.read_text(encoding="utf-8"))
        )
        catalog = load_user_mcp_catalog()
    except (OSError, UnicodeError, json.JSONDecodeError, UserConfigError, TypeError):
        return
    fan_out_author_event(
        event,
        catalog,
        load_project_channels(),
        transport=active_mcp_transport(),
        stderr=errors,
    )


# Pre-parse guard for commands that either never run host self-update or defer it
# until after canonical argparse resolution (retained read-only plans, repository
# locks, or explicit `litai update --check-now`).
_SELF_UPDATE_OPT_OUT_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("verify",),
    ("lock",),
    ("plan",),
    ("update",),
    ("shadow",),
    ("orchestrate",),
    ("onboard", "orchestrate"),
    ("task",),
    ("build",),
    ("test",),
    ("rebuild",),
    ("package", "retained-project"),
    ("worker", "health"),
    ("render", "tree"),
    ("project", "retained-cargo"),
    ("project", "retained-python"),
    ("project", "agent-entrypoints"),
    ("project", "qualify"),
    ("project", "layout"),
    ("project", "ci"),
    ("project", "test-receipt", "promote-retained"),
    ("project", "test-receipt", "verify-evidence"),
    ("project", "test-receipt", "publish-evidence"),
    ("project", "test-receipt", "require-current-evidence"),
)


def _skips_pre_parse_self_update(arguments: Sequence[str]) -> bool:
    positional = tuple(
        item
        for item in arguments
        if not _is_global_token(item) and not item.startswith("-")
    )
    return any(
        positional[: len(prefix)] == prefix for prefix in _SELF_UPDATE_OPT_OUT_PREFIXES
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Execute one command with interactive prose or stable JSON envelopes."""

    from ._parsers import DEFAULT_EXECUTION_POLICY, CommandExecutionPolicy

    raw = sys.argv[1:] if argv is None else list(argv)
    arguments = _normalize_help_arguments(_normalize_global_arguments(raw))
    output = sys.stdout if stdout is None else stdout
    errors = sys.stderr if stderr is None else stderr
    command = _command_name(arguments)
    # Even acknowledged initialization owns only its reviewed root additions;
    # implicit host configuration, telemetry and event writes are out of scope.
    if not _skips_pre_parse_self_update(arguments):
        maybe_host_self_update(raw)
    try:
        parser = _parser()
        args = parser.parse_args(arguments)
        policy: CommandExecutionPolicy = getattr(
            args, "_execution_policy", DEFAULT_EXECUTION_POLICY
        )
        # Canonical parsing recognizes accepted option abbreviations. A retained
        # read-only plan must be identified before any implicit host writer.
        scoped_orchestration = policy.scoped_orchestration or (
            policy.deferred_retained_frontdoor
            and bool(getattr(args, "retained_project_plan", False))
        )
        if policy.deferred_retained_frontdoor and not scoped_orchestration:
            maybe_host_self_update(raw)
        if policy.check_host_self_update_now:
            maybe_host_self_update(raw, check_now=True)
        if policy.repository_lock_scoping:
            from .repository_locks import repository_root

            selected = (
                getattr(args, "component", None)
                or getattr(args, "specification", None)
                or getattr(args, "path", ".")
            )
            try:
                args._repository_root = repository_root(Path(selected))
            except CliFailure:
                if args.command != "verify":
                    raise
                # Verification owns its malformed-project gate report, not routing.
                args._repository_root = None
            scoped_orchestration = args._repository_root is not None
            if args.command in {"lock", "plan"} and not scoped_orchestration:
                maybe_host_self_update(raw)
        if scoped_orchestration and (
            getattr(args, "discover_mcps", False)
            or getattr(args, "debug", None) not in {None, "-"}
        ):
            raise CliFailure(
                policy.read_only_options_code,
                policy.read_only_options_message,
            )
        if policy.allow_user_mcp_catalog and not scoped_orchestration:
            try:
                ensure_user_mcp_catalog(
                    json_mode=bool(args.json),
                    stdin=sys.stdin,
                    stderr=errors,
                )
            except Exception as exc:
                if _is_loaded_exception(
                    exc, "literate_ai.adapters.user_config", "UserConfigError"
                ):
                    raise CliFailure(exc.code, exc.message) from exc
                raise
        if policy.allow_operator_mcp_discovery and not scoped_orchestration:
            _run_operator_mcp_discovery(args, errors)
        if args.command == "help":
            topic = tuple(args.topic)
            help_text = _help_topic_parser(parser, topic).format_help()
            if args.json:
                output.write(
                    _json_text(
                        {
                            "schema": CLI_RESULT_SCHEMA,
                            "ok": True,
                            "command": "help",
                            "result": {
                                "schema": HELP_SCHEMA,
                                "topic": list(topic),
                                "text": help_text,
                            },
                        }
                    )
                )
            else:
                output.write(help_text)
            return 0
        recorder = PerformanceRecorder(
            build_root=_perf_build_root(args),
            project_root=getattr(args, "project", None) or Path.cwd(),
        )
        perf_target = next(
            (
                getattr(args, name)
                for name in ("component", "specification", "project")
                if getattr(args, name, None) is not None
            ),
            command,
        )
        performance_span = (
            nullcontext({})
            if (
                not policy.allow_performance_span
                or scoped_orchestration
                # A read-only onboard plan must not create OBJ_DIR in the tree
                # it inventories, invalidating its own reviewed plan identity.
                or (command == "onboard" and not getattr(args, "apply", False))
                or (
                    command == "onboard"
                    and getattr(args, "root_plan", None) is not None
                )
            )
            else recorder.span(
                f"cli.{command}",
                target_kind="command",
                target_id=str(perf_target),
                model=getattr(args, "model", None),
            )
        )
        with (
            performance_span as perf_outcome,
            verbose_diagnostics(bool(args.verbose), errors),
            debug_diagnostics(
                getattr(args, "debug", None),
                json_mode=bool(args.json),
                stderr=errors,
            ),
            progress_reporting(
                errors if not args.json and _interactive(errors) else None
            ),
        ):
            with debug_stage(f"cli.{command}", command=command):
                try:
                    live_site_active = (
                        args.command != "render"
                        and os.environ.get("LITAI_LIVE_SITE") != "0"
                        and (recorder.build_root / "index.html").is_file()
                    )
                except OSError:
                    live_site_active = False
                live_site_started = False
                if live_site_active:
                    from literate_ai.adapters.html_site import notify_live_site_event

                    live_site_started = notify_live_site_event(
                        recorder.build_root,
                        kind="cli.start",
                        summary=f"Started litai {command}",
                        status="running",
                        channel="events",
                        active_delta=1,
                    )
                status = 1
                try:
                    result, status = _handle(args)
                finally:
                    if args.command in {"init", "onboard", "update"}:
                        refreshed_build_root = _perf_build_root(args)
                        if refreshed_build_root is not None:
                            recorder.set_build_root(refreshed_build_root)
                    if live_site_active:
                        from literate_ai.adapters.html_site import (
                            notify_live_site_event,
                        )

                        refresh_authority = args.command in {
                            "skills",
                            "update",
                            "catalog",
                            "onboard",
                            "lock",
                            "reparent",
                            "work",
                        }
                        refresh_runs = args.command in {
                            "build",
                            "test",
                            "rebuild",
                            "verify",
                            "release",
                        }
                        notify_live_site_event(
                            recorder.build_root,
                            kind="cli.finish",
                            summary=f"Finished litai {command} (exit {status})",
                            status="ok" if status == 0 else "failed",
                            channel="runs"
                            if refresh_runs
                            else ("authority" if refresh_authority else "events"),
                            active_delta=-int(live_site_started),
                            refresh_authority=refresh_authority,
                            refresh_runs=refresh_runs,
                            refresh_cache=args.command in {"test", "verify", "lock"},
                        )
            if isinstance(result, dict) and result.get("coding_cli") is not None:
                perf_outcome["coding_cli"] = result["coding_cli"]
        renderer = _HUMAN_RENDERERS.get(command)
        if command in {
            "worker.list",
            "worker.show",
            "worker.add",
            "worker.update",
            "worker.remove",
            "worker.test",
        }:
            from .worker_registry import human_registry_result

            renderer = human_registry_result
        if command == "worker.health":
            from .worker_health import human_worker_health

            renderer = human_worker_health
        if getattr(args, "_repository_root", None) is not None and command in {
            "lock",
            "plan",
        }:
            from .repository_locks import human_repository_text

            renderer = human_repository_text
        if renderer is None and command.startswith("perf."):
            from .perf import PERF_HUMAN_RENDERERS

            renderer = PERF_HUMAN_RENDERERS.get(command)
        if renderer is not None and not args.json and _interactive(output):
            output.write(renderer(result))
        else:
            output.write(
                _json_text(
                    {
                        "schema": CLI_RESULT_SCHEMA,
                        "ok": True,
                        "command": command,
                        "result": result,
                    }
                )
            )
        if status == 0 and policy.allow_mutagenic_journal and not scoped_orchestration:
            read_only_lock = command == "lock" and (
                bool(getattr(args, "check", False))
                or bool(getattr(args, "diff", False))
            )
            journal_path = journal_mutagenic_event(
                command,
                outcome="ok",
                lock_check=read_only_lock,
                stderr=errors,
            )
            _fan_out_operator_mcp_event(journal_path, errors)
        return status
    except Exception as exc:
        if _is_known_cli_error(exc):
            code = exc.code
            message = exc.message
            message_limit = getattr(exc, "message_limit", CLI_ERROR_MESSAGE_CHARS)
            details = getattr(exc, "details", None)
        elif isinstance(exc, (KeyError, TypeError, ValueError, OSError)):
            code = "cli.invalid_input"
            message = str(exc) or "invalid CLI input"
            message_limit = CLI_ERROR_MESSAGE_CHARS
            details = None
        else:
            raise
    if "--json" not in arguments and _interactive(errors):
        errors.write(
            f"Literate AI {command} failed: {code}\n{message[:message_limit]}\n"
        )
    else:
        error_payload: dict[str, Any] = {
            "code": code,
            "message": message[:message_limit],
        }
        if details is not None:
            error_payload["details"] = details
        errors.write(
            _json_text(
                {
                    "schema": CLI_ERROR_SCHEMA,
                    "ok": False,
                    "command": command,
                    "error": error_payload,
                }
            )
        )
    return 2


__all__ = ["main"]
