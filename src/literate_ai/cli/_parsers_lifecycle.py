"""Zero-adapter argparse builders for lifecycle, onboarding, and build/test groups."""

from __future__ import annotations

import argparse
from argparse import Namespace
from collections.abc import Sequence
from typing import Any

from ._parsers import (
    DEFERRED_RETAINED_FRONTDOOR_POLICY,
    REPOSITORY_LOCK_POLICY,
    SCOPED_ORCHESTRATION_POLICY,
    UPDATE_POLICY,
    VERIFY_POLICY,
    add_execution_worker_arguments,
    add_repository_fetch_deadline_arguments,
    add_retained_project_arguments,
)
from .errors import JsonArgumentParser


class _TestCommandParser(JsonArgumentParser):
    """Support ``litai test [COMPONENT] ...`` and ``litai test impact|fast-check``."""

    _SUBCOMMANDS = frozenset({"impact", "fast-check"})

    def parse_known_args(
        self,
        args: Sequence[str] | None = None,
        namespace: Namespace | None = None,
    ) -> tuple[Namespace, list[str]]:
        if args is None:
            return super().parse_known_args(args, namespace)
        tokens = list(args)
        first_pos_index: int | None = None
        after_double_dash = False
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if after_double_dash:
                first_pos_index = index
                break
            if token == "--":
                after_double_dash = True
                index += 1
                continue
            if token.startswith("-") and token != "-":
                opt = token.split("=", 1)[0]
                action = self._option_string_actions.get(opt)
                if action is None and self.allow_abbrev and opt.startswith("--"):
                    matches = [
                        candidate
                        for name, candidate in self._option_string_actions.items()
                        if name.startswith(opt)
                    ]
                    if len(matches) == 1:
                        action = matches[0]
                if action is not None and "=" not in token:
                    nargs = action.nargs
                    if nargs is None:
                        index += 2
                        continue
                    if isinstance(nargs, int):
                        index += 1 + nargs
                        continue
                index += 1
                continue
            first_pos_index = index
            break

        if (
            first_pos_index is not None
            and not after_double_dash
            and tokens[first_pos_index] in self._SUBCOMMANDS
        ):
            return super().parse_known_args(tokens, namespace)

        if first_pos_index is None:
            parsed, extras = super().parse_known_args(tokens, namespace)
            if not hasattr(parsed, "component"):
                parsed.component = None
            return parsed, extras

        component_token = tokens[first_pos_index]
        filtered = tokens[:first_pos_index] + tokens[first_pos_index + 1 :]
        if (
            after_double_dash
            and first_pos_index > 0
            and tokens[first_pos_index - 1] == "--"
            and first_pos_index + 1 >= len(tokens)
        ):
            filtered = tokens[: first_pos_index - 1]
        parsed, extras = super().parse_known_args(filtered, namespace)
        parsed.component = component_token
        return parsed, extras


def add_onboard_parsers(
    commands: argparse._SubParsersAction[Any],
    *,
    project_types: Sequence[str],
) -> None:
    lifecycle = commands.add_parser(
        "orchestrate", help="plan or execute independent child lifecycle commands"
    )
    lifecycle.set_defaults(_execution_policy=SCOPED_ORCHESTRATION_POLICY)
    lifecycle_commands = lifecycle.add_subparsers(
        dest="lifecycle_command", required=True, parser_class=JsonArgumentParser
    )
    for action in ("plan", "run"):
        lifecycle_action = lifecycle_commands.add_parser(action)
        lifecycle_action.add_argument(
            "operation", choices=("build", "package", "containerize")
        )
        lifecycle_action.add_argument("path", nargs="?", default=".")
        lifecycle_action.add_argument("--declaration", required=True)
        lifecycle_action.add_argument("--only", action="append", default=[])
        if action == "run":
            lifecycle_action.add_argument("--expected-plan-identity", required=True)
            lifecycle_action.add_argument("--acknowledge", action="store_true")
            lifecycle_action.add_argument("--resume")
    onboard = commands.add_parser(
        "onboard",
        help=("plan creation/adoption or inspect independent Gitlink orchestration"),
    )
    onboard_commands = onboard.add_subparsers(
        dest="onboard_command", required=True, parser_class=JsonArgumentParser
    )
    orchestration = onboard_commands.add_parser(
        "orchestrate",
        help="inspect or initialize root authority with independent Gitlinks",
    )
    orchestration.set_defaults(_execution_policy=SCOPED_ORCHESTRATION_POLICY)
    orchestration_commands = orchestration.add_subparsers(
        dest="orchestration_command", required=True, parser_class=JsonArgumentParser
    )
    for operation in ("plan", "check", "initialize"):
        command = orchestration_commands.add_parser(operation)
        command.add_argument("path", nargs="?", default=".")
        command.add_argument("--declaration", required=True)
        command.add_argument("--project-id", required=operation == "initialize")
        command.add_argument("--project-version", required=operation == "initialize")
        if operation in {"check", "initialize"}:
            command.add_argument("--expected-plan-identity", required=True)
        if operation == "initialize":
            command.add_argument("--acknowledge", action="store_true")
    refresh = orchestration_commands.add_parser(
        "refresh",
        help="review, recheck, or apply published exact child pin updates",
    )
    refresh_commands = refresh.add_subparsers(
        dest="refresh_command", required=True, parser_class=JsonArgumentParser
    )
    for operation in ("plan", "check", "apply"):
        command = refresh_commands.add_parser(operation)
        command.add_argument("path", nargs="?", default=".")
        command.add_argument(
            "--request",
            required=True,
            help="canonical orchestration refresh request JSON",
        )
        add_repository_fetch_deadline_arguments(command)
        if operation in {"check", "apply"}:
            command.add_argument("--expected-plan-identity", required=True)
        if operation == "apply":
            command.add_argument("--acknowledge", action="store_true")
    onboard_create = onboard_commands.add_parser(
        "create", help="plan or create a new canonical project"
    )
    onboard_adopt = onboard_commands.add_parser(
        "adopt",
        help=(
            "plan or adopt an existing source tree "
            "(native in-place by default; --profile convert for explicit conversion)"
        ),
    )
    onboard_remove = onboard_commands.add_parser(
        "remove", help="plan or stage removal of a committed minimal native profile"
    )
    onboard_remove.add_argument("path", nargs="?", default=".")
    onboard_remove.add_argument("--source", help="exact before commit for recovery")
    onboard_remove.add_argument("--only", action="append", default=[])
    onboard_remove.add_argument("--apply", action="store_true")
    onboard_remove.add_argument("--acknowledge", action="store_true")
    onboard_remove.add_argument("--expect-plan")
    for onboard_parser in (onboard_create, onboard_adopt):
        onboard_parser.add_argument("path", nargs="?", default=".")
        onboard_parser.add_argument("--project-id")
        onboard_parser.add_argument(
            "--flavor", action="append", dest="flavors", default=[]
        )
        onboard_parser.add_argument(
            "--source-intelligence-provider",
            choices=("none", "codegraph-cli"),
            default="none",
        )
        onboard_parser.add_argument(
            "--from",
            dest="repository_from",
            metavar="URL[#REVISION]",
            help="inherit from this exact Literate-AI repository lineage",
        )
        add_repository_fetch_deadline_arguments(onboard_parser)
        onboard_parser.add_argument(
            "--apply", action="store_true", help="apply the freshly revalidated plan"
        )
        onboard_parser.add_argument(
            "--acknowledge",
            action="store_true",
            help="acknowledge the reviewed plan before mutation",
        )
        onboard_parser.add_argument(
            "--expect-plan",
            metavar="SHA256",
            help="require the applied plan to match this reviewed plan identity",
        )
        onboard_parser.add_argument(
            "--agent-entrypoints",
            action="append",
            default=None,
            metavar="PATH|all|none",
            help=(
                "explicitly opt into top-level coding-agent delegate files "
                "(omitted by default so all Literate AI files stay under litai/)"
            ),
        )
    onboard_create.add_argument("--empty", action="store_true")
    onboard_create.add_argument(
        "--type", dest="project_type", choices=list(project_types)
    )
    onboard_create.add_argument(
        "--refine", metavar="REQUEST", help="refine this mission Markdown before apply"
    )
    onboard_adopt.add_argument("--default-branch")
    onboard_adopt.add_argument("--implementation-directory")
    onboard_adopt.add_argument("--wrapper-component")
    onboard_adopt.add_argument(
        "--profile",
        dest="adoption_profile",
        choices=("native", "convert"),
        default="native",
        help="native preserves source/build/CI in place; "
        "convert explicitly relocates source",
    )
    onboard_adopt.add_argument(
        "--provider-delegate",
        choices=("cursor",),
        help="install one explicit discovery delegate; omitted by default",
    )
    onboard_adopt.add_argument(
        "--root-plan",
        metavar="SELECTION.json",
        help="review and apply explicit monorepo Component ownership and commands",
    )
    onboard_adopt.add_argument("--run-baseline", action="store_true")
    onboard_adopt.add_argument("--allow-unready", action="store_true")
    onboard_adopt.add_argument("--baseline-timeout-seconds", type=int)
    onboard_adopt.add_argument("--baseline-diagnostic-chars", type=int)
    onboard_adopt.add_argument("--harness-workspace-link", action="append", default=[])
    onboard_adopt.add_argument("--retained-build-command", default=None)
    onboard_adopt.add_argument(
        "--skip-green-guard",
        action="store_true",
        help="skip pre-adoption green-tree build, test, and product verification",
    )
    onboard_adopt.add_argument(
        "--green-guard-timeout-seconds",
        type=int,
        default=None,
        help="per-check timeout in seconds for the pre-adoption green-tree guard",
    )


def add_init_parser(
    commands: argparse._SubParsersAction[Any],
    *,
    project_types: Sequence[str],
) -> None:
    initialize = commands.add_parser(
        "init",
        help="initialize a canonical project",
        description=(
            "Initialize a new canonical project. With no --flavor selector, the "
            "starter uses Python, GNU Make, the host operating system, and pip-wheel "
            "packaging. Explicit "
            "selectors override those axis defaults. The target may be absent, "
            "empty, or contain only a regular .git directory and regular README.md; "
            "repository metadata and an existing README are preserved. Use "
            "--convert to adopt an existing repository by quarantining it into "
            "_legacy/ and wrapping its recorded operations; pass --convert --plan "
            "to inspect convert readiness without writing. Use --from "
            "URL[#REVISION] to resolve and inherit "
            "that repository's complete ancestor DAG without executing repository "
            "code. With no --from, inherit the installed framework at its highest "
            "published vX.Y.Z tag at or below this CLI version, never HEAD. "
            "Initialization also creates worker-catalog and test-matrix examples "
            "and reports their platform-resolved user configuration destinations."
        ),
    )
    initialize.add_argument(
        "path",
        nargs="?",
        default=".",
        help=(
            "new or repository-bootstrap-only project path (default: current directory)"
        ),
    )
    initialize.add_argument("--project-id")
    initialize.add_argument(
        "--default-branch",
        help=(
            "record this repository-policy default branch; convert otherwise "
            "derives it from origin/HEAD, the current upstream, or an unambiguous "
            "local-only branch"
        ),
    )
    initialize.add_argument(
        "--from",
        dest="repository_from",
        metavar="URL[#REVISION]",
        help=(
            "inherit from this Literate-AI repository and every declared ancestor; "
            "the complete exact lineage is resolved before project files are written"
        ),
    )
    add_repository_fetch_deadline_arguments(initialize)
    initialize.add_argument("--profile", choices=("canonical",), default="canonical")
    initialize.add_argument(
        "--source-intelligence-provider",
        choices=("none", "codegraph-cli"),
        default="none",
        help=(
            "optional externally provisioned source-intelligence provider "
            "(default: none)"
        ),
    )
    initialize.add_argument(
        "--empty",
        action="store_true",
        help="create framework infrastructure without the portable starter Component",
    )
    initialize.add_argument(
        "--type",
        dest="project_type",
        choices=list(project_types),
        metavar="TYPE",
        help=(
            "project shape before scaffolding (default: application). "
            "application and full-stack install the portable hello starter; "
            "library, component-only, document-generator, firmware, and "
            "open-ended install taxonomy without that starter. Flavor axes still "
            "use smart defaults unless --flavor is given."
        ),
    )
    initialize.add_argument(
        "--no-tool-bootstrap",
        action="store_true",
        help="fail instead of provisioning an explicitly selected missing tool",
    )
    initialize.add_argument(
        "--flavor",
        action="append",
        dest="flavors",
        metavar="SELECTOR",
        help=(
            "Flavor selector to install and use as a project default "
            "(e.g. python, macos, javascript); repeat for multiple. "
            "Known selectors: bazel, cmake, make, repo.sh (build system); cpp, "
            "elixir, javascript, python, rust (language); "
            "freebsd, linux, macos, windows (OS); "
            "google-workspace, microsoft-365 (service)."
        ),
    )
    initialize.add_argument(
        "--convert",
        action="store_true",
        help=(
            "litai init --convert adopts an existing repository into literate-ai by "
            "quarantining pre-existing files into _legacy/ and wrapping recorded "
            "operations behind litai.harness.mk. Auto-detects language and "
            "build-system Flavors from the repo when no --flavor is given."
        ),
    )
    initialize.add_argument(
        "--plan",
        dest="convert_plan",
        action="store_true",
        help=(
            "with --convert, inspect the live tree and print convert readiness JSON "
            "without writing files, quarantining, or hashing the tree"
        ),
    )
    initialize.add_argument(
        "--run-baseline",
        action="store_true",
        help=(
            "with --convert, execute host-heavy recorded stages (such as repo.sh "
            "build) during init; default is to record those commands without running "
            "them"
        ),
    )
    initialize.add_argument(
        "--baseline-timeout-seconds",
        type=int,
        metavar="SECONDS",
        help=(
            "with --convert, bound each direct-baseline and wrapper-parity command "
            "(1..86400; default: 1800); the effective deadline is recorded in "
            "conversion evidence"
        ),
    )
    initialize.add_argument(
        "--baseline-diagnostic-chars",
        type=int,
        metavar="CHARS",
        help=(
            "with --convert, bound the combined stdout/stderr failure excerpt "
            "(512..65536; default: 8192); "
            "LITAI_CONVERT_DIAGNOSTIC_CHARS supplies the default for CI"
        ),
    )
    initialize.add_argument(
        "--harness-workspace-link",
        action="append",
        default=[],
        metavar="DESTINATION=SOURCE",
        help=(
            "with --convert, project an explicit external sibling directory beside "
            "each disposable retained-harness source root; repeat for multiple links"
        ),
    )
    initialize.add_argument(
        "--retained-build-command",
        default=None,
        metavar="COMMAND",
        help=(
            "with --convert, explicitly admit one reviewed non-provisioning build "
            "command (for example when a Makefile default target is help-only)"
        ),
    )
    initialize.add_argument(
        "--implementation-directory",
        default=None,
        metavar="DIR",
        help=(
            "with --convert, place retained source at a chosen repository-relative "
            "subdirectory or '.' for explicit repository-root placement"
        ),
    )
    initialize.add_argument(
        "--wrapper-component",
        default=None,
        metavar="COMPONENT_DIR",
        help=(
            "with --convert, name the repository-relative wrapper Component directory "
            "under a declared component_root"
        ),
    )
    initialize.add_argument(
        "--agent-entrypoints",
        action="append",
        default=None,
        metavar="PATH|all|none",
        help=(
            "explicitly opt into top-level coding-agent delegate files "
            "(omitted by default so all Literate AI files stay under litai/)"
        ),
    )
    initialize.add_argument(
        "--allow-unready",
        action="store_true",
        help=(
            "with --convert, proceed even when readiness is blocked-missing-catalog "
            "and record the catalog gaps in harness inventory"
        ),
    )


def add_build_test_run_parsers(
    commands: argparse._SubParsersAction[Any],
    *,
    default_queue_path: str,
) -> None:
    build = commands.add_parser(
        "build",
        help=(
            "build a Component from its current specifications and keep the runnable "
            "artifact, or execute an explicitly selected original-source project"
        ),
    )
    build.set_defaults(_execution_policy=DEFERRED_RETAINED_FRONTDOOR_POLICY)
    build.add_argument("component", nargs="?", default=None)
    build.add_argument("--project", default=".")
    build.add_argument(
        "--target",
        default="host",
        help="generation/Flavor target profile (distinct from --worker)",
    )
    add_execution_worker_arguments(build)
    build.add_argument("--flavor", action="append", default=[])
    build.add_argument(
        "--model",
        help="pipeline-default coding-CLI model; narrower scopes may override it",
    )
    build.add_argument("--jobs", type=int, default=None)
    build.add_argument(
        "--force-regeneration",
        action="store_true",
        help="regenerate source even when an accepted cache entry matches",
    )
    build.add_argument(
        "--source-cache-entry",
        action="append",
        default=[],
        help=(
            "select one exact sha256 cache entry when a derivation has multiple "
            "candidates"
        ),
    )
    build.add_argument(
        "--update-receipt",
        action="store_true",
        help="commit the resulting project test receipt",
    )
    build.add_argument(
        "--from-accepted-source",
        action="store_true",
        help=(
            "for a Standard lifecycle, require exact verifier-admitted source-cache "
            "membership for every Component and never invoke a coding CLI"
        ),
    )
    add_retained_project_arguments(build, execution_options=True)
    test_command = commands.add_parser(
        "test",
        help=(
            "build a Component from current specifications and require its current "
            "tests and acceptance gates to pass, including selected retained projects, "
            "or run dependency-closure impact/fast-check analysis"
        ),
    )
    test_command.__class__ = _TestCommandParser
    test_command.set_defaults(
        component=None,
        test_command=None,
        _execution_policy=DEFERRED_RETAINED_FRONTDOOR_POLICY,
    )
    test_command.add_argument("--project", default=".")
    test_command.add_argument("--flavor", action="append", default=[])
    test_command.add_argument(
        "--model",
        help="pipeline-default coding-CLI model; narrower scopes may override it",
    )
    test_command.add_argument("--jobs", type=int, default=None)
    test_command.add_argument(
        "--target",
        default="host",
        help="generation/Flavor target profile (distinct from --worker)",
    )
    add_execution_worker_arguments(test_command)
    test_command.add_argument(
        "--force-regeneration",
        action="store_true",
        help="regenerate source even when an accepted cache entry matches",
    )
    test_command.add_argument(
        "--source-cache-entry",
        action="append",
        default=[],
        help=(
            "select one exact sha256 cache entry when a derivation has multiple "
            "candidates"
        ),
    )
    test_command.add_argument(
        "--update-receipt",
        action="store_true",
        help="commit the resulting project test receipt",
    )
    test_command.add_argument(
        "--from-accepted-source",
        action="store_true",
        help=(
            "for a Standard lifecycle, require exact verifier-admitted source-cache "
            "membership for every Component and never invoke a coding CLI"
        ),
    )
    add_retained_project_arguments(test_command, execution_options=True)
    test_subcommands = test_command.add_subparsers(
        dest="test_command", required=False, parser_class=JsonArgumentParser
    )
    test_impact_cmd = test_subcommands.add_parser(
        "impact",
        help=(
            "compute upstream dependency-closure test impact and pin-cache reuse "
            "for changed repository paths"
        ),
    )
    test_impact_cmd.set_defaults(_execution_policy=SCOPED_ORCHESTRATION_POLICY)
    test_impact_cmd.add_argument(
        "--repository", default=".", help="repository root to inspect (default: .)"
    )
    test_impact_cmd.add_argument(
        "--base-ref",
        default="origin/main",
        help="Git base ref for branch diff discovery when --paths is omitted",
    )
    test_impact_cmd.add_argument(
        "--paths",
        nargs="*",
        default=None,
        help="explicit repository-relative POSIX paths to evaluate instead of git diff",
    )
    test_impact_cmd.add_argument(
        "--pin-cache-path",
        default=None,
        help="optional pin cache JSON path (default: _build/cache/test-pins.json)",
    )
    test_impact_cmd.add_argument(
        "--no-pin-cache",
        action="store_true",
        help="disable pin cache lookup and report all selected modules to run",
    )
    test_impact_cmd.add_argument(
        "--max-impact-ratio",
        type=float,
        default=0.45,
        help="fail-closed escalation ratio above which the full suite is selected",
    )
    test_impact_cmd.add_argument(
        "--include-pins",
        action="store_true",
        help="include per-module upstream dependency-closure pin digests in output",
    )
    test_fast_check_cmd = test_subcommands.add_parser(
        "fast-check",
        help=(
            "run the fast local pre-push gate (syntax, ruff, static policy, and "
            "pin-cached parallel impact tests)"
        ),
    )
    test_fast_check_cmd.set_defaults(_execution_policy=SCOPED_ORCHESTRATION_POLICY)
    test_fast_check_cmd.add_argument(
        "--repository", default=".", help="repository root to check (default: .)"
    )
    test_fast_check_cmd.add_argument(
        "--ruff", default=None, help="explicit ruff executable path"
    )
    test_fast_check_cmd.add_argument(
        "--base-ref",
        default="origin/main",
        help="Git base ref for branch diff discovery when --paths is omitted",
    )
    test_fast_check_cmd.add_argument(
        "--paths",
        nargs="*",
        default=None,
        help="explicit repository-relative POSIX paths to check instead of git diff",
    )
    test_fast_check_cmd.add_argument(
        "--max-impact-tests",
        type=int,
        default=None,
        help="optional cap on non-escalated impact test modules executed",
    )
    test_fast_check_cmd.add_argument(
        "--pin-cache-path",
        default=None,
        help="optional pin cache JSON path (default: _build/cache/test-pins.json)",
    )
    test_fast_check_cmd.add_argument(
        "--no-pin-cache",
        action="store_true",
        help="disable reading and writing the upstream dependency-closure pin cache",
    )
    test_fast_check_cmd.add_argument(
        "--workers",
        default="auto",
        help="parallel unittest worker count or 'auto'",
    )
    run_command = commands.add_parser(
        "run",
        help="run a Component built by `litai build`, passing through any arguments",
    )
    run_command.add_argument("component", nargs="?", default=None)
    run_command.add_argument("--project", default=".")
    run_command.add_argument(
        "--target",
        default="host",
        help="generation/Flavor target profile (distinct from --worker)",
    )
    add_execution_worker_arguments(run_command)
    run_command.add_argument(
        "--release-worker",
        action="store_true",
        default=False,
        help=(
            "after an admitted managed SSH run completes with verified custody, "
            "release the selected managed worker lease; refuses static, local, "
            "or non-managed workers before running"
        ),
    )
    run_command.add_argument(
        "--flavor",
        action="append",
        default=[],
        help="repeat the exact build Flavor selectors when they were explicit",
    )
    run_command.add_argument(
        "--entrypoint",
        help=(
            "named entrypoint to execute from a multi-entrypoint Component; "
            "omission uses the Component's first declared entrypoint"
        ),
    )
    run_command.add_argument(
        "arguments",
        nargs="*",
        help="arguments passed through to the built application",
    )
    verify = commands.add_parser(
        "verify",
        help=(
            "check declared project authority; writes nothing, builds nothing, and "
            "reaches no model"
        ),
    )
    verify.set_defaults(_execution_policy=VERIFY_POLICY)
    verify.add_argument("path", nargs="?", default=".")
    verify.add_argument(
        "--gate",
        dest="gates",
        action="append",
        default=[],
        help=(
            "run only this gate (repeatable). Default: all gates -- authority, locks, "
            "source-intelligence (always skipped when provider is none), "
            "html-observability (declared HTML currency), receipt. "
            "A declared literate.tree-html.json also selects tree-html-observability; "
            "that gate can be requested explicitly. "
            "Verify never builds; that is rebuild's job"
        ),
    )
    update = commands.add_parser(
        "update",
        help=(
            "plan, and optionally apply, three-way updates from the complete recorded "
            "repository lineage and installed framework while preserving local "
            "authority"
        ),
        description=(
            "Re-resolve every recorded repository ancestor, compose prospective "
            "Components, Flavors, skills, workflows, and routing policies, and compare "
            "them plus framework-owned scaffold files with their previous provenance "
            "and current local bytes. "
            "Planning is read-only. --apply writes upstream-only and clean merges. "
            "New files require --adopt-added. Overlapping conflicts require "
            "--resolutions or an explicit inherited --take-upstream choice; "
            "--keep-local retains a retired dependency."
        ),
    )
    update.set_defaults(_execution_policy=UPDATE_POLICY)
    update.add_argument("path", nargs="?", default=".")
    update.add_argument(
        "--resolutions",
        metavar="FILE",
        help=(
            "with --apply, apply explicitly reviewed identity-bound "
            "conflict_reviews from update JSON"
        ),
    )
    update.add_argument(
        "--apply",
        action="store_true",
        help=(
            "apply upstream-only changes and clean three-way text merges; "
            "overlapping conflicts require explicitly reviewed resolutions"
        ),
    )
    update.add_argument(
        "--adopt-added",
        action="store_true",
        help="with --apply, also add files upstream introduced that this project lacks",
    )
    update.add_argument(
        "--take-upstream",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "with --apply, replace this planned inherited-catalog conflict with its "
            "upstream bytes; repeat for each explicitly reviewed path"
        ),
    )
    update.add_argument(
        "--keep-local",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "with --apply, preserve this planned inherited-catalog removal as local "
            "authority; repeat for each explicitly reviewed path"
        ),
    )
    update.add_argument(
        "--record-work-items",
        action="store_true",
        help=(
            "append advisory work items for upstream deltas to the project queue; "
            "the plan itself stays read-only"
        ),
    )
    update.add_argument(
        "--queue",
        default=default_queue_path,
        help=f"project-relative queue to append to (default: {default_queue_path})",
    )
    update.add_argument(
        "--unpin",
        action="store_true",
        help=(
            "when the recorded parent selector is an exact commit, change it to "
            "HEAD; requires a later --apply to write the selector"
        ),
    )
    update.add_argument(
        "--follow-ref",
        metavar="REF",
        help=(
            "explicitly change the recorded parent selector to this Git revision "
            "(HEAD, release/0.5.x, or a SHA). Does not write without --apply"
        ),
    )
    update.add_argument(
        "--allow-major",
        action="store_true",
        help=(
            "retarget the parent to the next newer release/X.Y.x line advertised "
            "by the parent repository; never a silent default"
        ),
    )
    update.add_argument(
        "--review-conflicts",
        action="store_true",
        help=(
            "ask the selected coding CLI to propose keep-local, take-upstream, or "
            "merge for each remaining conflict; writes nothing until a later --apply "
            "of the mechanical subset"
        ),
    )
    add_repository_fetch_deadline_arguments(update)
    reparent = commands.add_parser(
        "reparent",
        help="plan or apply a cautious change to the complete repository parent chain",
        description=(
            "Resolve and validate the entire prospective parent DAG before changing "
            "authority. Pass a repository URL (optionally suffixed #REVISION), or "
            "pass the literal 'none' to become an explicit root project -- a divorce "
            "from the existing parent chain. Planning is read-only; --apply uses "
            "compare-and-swap and rolls back if project validation fails."
        ),
    )
    reparent.add_argument(
        "parent",
        metavar="URL[#REVISION]|none",
        help="new direct parent repository, or 'none' for an explicit root project",
    )
    reparent.add_argument(
        "--project",
        default=".",
        help="canonical project root (default: current directory)",
    )
    reparent.add_argument(
        "--apply",
        action="store_true",
        help=(
            "commit the already-resolved lineage authority after a final re-resolution"
        ),
    )
    add_repository_fetch_deadline_arguments(reparent)
    learn = commands.add_parser(
        "learn", help="plan one read-only authority lesson from exact run evidence"
    )
    learn.add_argument("run", help="versioned learning-plan input JSON")
    lock = commands.add_parser(
        "lock", help="resolve or verify exact Component or repository locks"
    )
    lock.set_defaults(_execution_policy=REPOSITORY_LOCK_POLICY)
    lock.add_argument("component", nargs="?", default=".")
    lock.add_argument("--target", default="host")
    lock.add_argument(
        "--flavor",
        action="append",
        default=[],
        help=(
            "ordered +flavor/-flavor, +slot:flavor/-slot:flavor, or "
            "component://namespace/name::+selector override"
        ),
    )
    lock.add_argument(
        "--flavor-root",
        action="append",
        default=[],
        help="Flavor directory or catalog root (repeatable)",
    )
    lock_mode = lock.add_mutually_exclusive_group()
    lock_mode.add_argument(
        "--check", action="store_true", help="verify without writing"
    )
    lock_mode.add_argument(
        "--diff",
        action="store_true",
        help="report structured differences without writing",
    )
    lock_mode.add_argument(
        "--large-review",
        choices=("start", "status", "acknowledge", "apply", "cleanup"),
        help=(
            "explicitly review a genuine large lock transition in bounded "
            "identity-chained pages"
        ),
    )
    lock.add_argument(
        "--transaction-id",
        help="exact sha256 identity returned by large-review start",
    )
    lock.add_argument(
        "--page-identity",
        help="exact next page identity to acknowledge",
    )
    component = commands.add_parser(
        "component", help="author, migrate, and inspect Components"
    )
    component_commands = component.add_subparsers(
        dest="component_command",
        required=True,
        parser_class=JsonArgumentParser,
    )
    component_migrate = component_commands.add_parser(
        "migrate",
        help=(
            "project one Component or every Component in a canonical project from "
            "legacy component.json into readable component.md"
        ),
    )
    component_migrate.add_argument(
        "component", nargs="?", default=".", help="Component or canonical project root"
    )
    component_migration_mode = component_migrate.add_mutually_exclusive_group()
    component_migration_mode.add_argument(
        "--check", action="store_true", help="verify migration without writing"
    )
    component_migration_mode.add_argument(
        "--diff",
        action="store_true",
        help="report migration state without writing",
    )
    for clean_command, help_text in (
        ("clean", "remove generated objects and executables from OBJ_DIR"),
        (
            "really-clean",
            "remove OBJ_DIR and generated sources from BUILD_DIR",
        ),
    ):
        clean = commands.add_parser(clean_command, help=help_text)
        clean.add_argument("--project", default=".", help="canonical project root")



def add_plan_generate_rebuild_parsers(
    commands: argparse._SubParsersAction[Any],
) -> None:
    plan = commands.add_parser(
        "plan", help="resolve an exact generation or repository plan"
    )
    plan.set_defaults(_execution_policy=REPOSITORY_LOCK_POLICY)
    plan.add_argument("specification")
    plan.add_argument("--recipe-id")
    plan.add_argument("--target", default="host")
    plan.add_argument(
        "--model",
        help="pipeline-default coding-CLI model; narrower scopes may override it",
    )
    plan.add_argument(
        "--flavor",
        action="append",
        default=[],
        help=(
            "ordered +flavor/-flavor or +slot:flavor/-slot:flavor selector; "
            "prefix component://namespace/name:: to target one Component; use "
            "--flavor=-python"
        ),
    )
    plan.add_argument(
        "--flavor-root",
        action="append",
        default=[],
        help="Flavor directory or catalog root (repeatable)",
    )

    generate = commands.add_parser(
        "generate", help="generate and index disposable source from specifications"
    )
    generate.add_argument("specification")
    generate.add_argument("--output", required=True)
    generate.add_argument("--recipe-id")
    generate.add_argument("--target", default="host")
    generate.add_argument(
        "--force-regeneration",
        action="store_true",
        help="regenerate every Component instead of reusing local source candidates",
    )
    generate.add_argument(
        "--model",
        help="pipeline-default coding-CLI model; narrower scopes may override it",
    )
    generate.add_argument(
        "--flavor",
        action="append",
        default=[],
        help=(
            "ordered +flavor/-flavor or +slot:flavor/-slot:flavor selector; "
            "prefix component://namespace/name:: to target one Component; use "
            "--flavor=-python"
        ),
    )
    generate.add_argument(
        "--flavor-root",
        action="append",
        default=[],
        help="Flavor directory or catalog root (repeatable)",
    )
    generate.add_argument(
        "--admit",
        action="store_true",
        help=(
            "freshly generate source, independently execute its tests, and publish "
            "verifier-admitted source-only cache membership"
        ),
    )
    generate.add_argument(
        "--source-test-command",
        action="append",
        default=[],
        metavar="JSON_ARGV",
        help=(
            "verifier-owned source test command as a JSON argv array; repeatable "
            "and required with --admit"
        ),
    )
    generate.add_argument(
        "--source-portability",
        choices=("target-independent", "target-specific"),
        default="target-specific",
        help="declare whether generated source is portable across target profiles",
    )
    rebuild = commands.add_parser(
        "rebuild",
        help=(
            "reconcile after a litai update: re-run the coding agent over new plan "
            "entries, regenerate source where needed, then build. Use `litai build` "
            "for an ordinary build"
        ),
        description=(
            "Run the complete minimum lifecycle: compose/plan; resolve a source-cache "
            "hit or miss; generate source and current tests when needed; bind the "
            "source-tree identity; validate, classify, and authorize; invoke the "
            "selected native dependency resolver and build system; verify CycloneDX "
            "1.7 source and resolved dependency evidence; run generated tests and "
            "the application; "
            "perform independent acceptance; admit the workspace; and leave a compact "
            "candidate receipt. "
            "Packaging, publication, and deployment are optional project-declared "
            "extensions and are not claimed unless configured and receipted."
        ),
    )
    rebuild.set_defaults(_execution_policy=DEFERRED_RETAINED_FRONTDOOR_POLICY)
    rebuild.add_argument(
        "specification",
        help=(
            "project-relative Component/specification entry point, or . for the project"
        ),
    )
    rebuild.add_argument("--project", default=".", help="canonical project root")
    rebuild.add_argument(
        "--target",
        default="host",
        help="generation/Flavor target profile",
    )
    rebuild.add_argument(
        "--model",
        help="pipeline-default coding-CLI model; narrower scopes may override it",
    )
    rebuild.add_argument(
        "--runtime-root",
        help=(
            "new or empty external runtime directory; Standard allocates a secure "
            "temporary directory when omitted"
        ),
    )
    rebuild.add_argument(
        "--candidate-receipt",
        help=("optional new external path for the compact passing receipt"),
    )
    rebuild.add_argument(
        "--build-dir",
        help=(
            "generated-source cache root; overrides the BUILD_DIR environment "
            "variable and the portable <project>/generated default"
        ),
    )
    rebuild.add_argument(
        "--obj-dir",
        help=(
            "object/tool cache root; overrides the OBJ_DIR environment variable "
            "and the portable <project>/_build default"
        ),
    )
    rebuild.add_argument(
        "--update-receipt",
        action="store_true",
        help="atomically commit the passing receipt configured by the project",
    )
    rebuild.add_argument(
        "--from-accepted-source",
        action="store_true",
        help=(
            "for a Standard lifecycle, require exact verifier-admitted source-cache "
            "membership for every Component and never invoke a coding CLI"
        ),
    )
    rebuild.add_argument(
        "--keep-runtime",
        action="store_true",
        help="retain an automatically allocated successful Standard runtime",
    )
    add_retained_project_arguments(rebuild)
    rebuild.add_argument(
        "--retained-source",
        help="exact local UTF-8 source tree to qualify, never regenerate",
    )
    rebuild.add_argument(
        "--retained-source-plan",
        action="store_true",
        help="read-only retained input review; grants no admission",
    )
    rebuild.add_argument(
        "--authorize-retained-source",
        help="exact sha256 identity returned by retained-source planning",
    )
    rebuild.add_argument(
        "--jobs",
        type=int,
        default=None,
        help="cap parallel Component operations (default: admitted worker capacity)",
    )
    rebuild.add_argument(
        "--flavor",
        action="append",
        default=[],
        help=(
            "ordered explicit +flavor/-flavor or +slot:flavor/-slot:flavor selector; "
            "prefix component://namespace/name:: to target one Component; repeat to "
            "preserve precedence"
        ),
    )
    rebuild.add_argument(
        "--force-regeneration",
        action="store_true",
        help=(
            "bypass configured source-cache reads for every exact derivation; "
            "post-acceptance publication remains independently controlled"
        ),
    )
    rebuild.add_argument(
        "--source-cache-entry",
        action="append",
        default=[],
        help=(
            "select one exact sha256 cache entry when a derivation has multiple "
            "candidates; repeat for project-wide rebuilds. Supported for an "
            "external lifecycle driver only; a Standard driver rejects this and "
            "reuses already-accepted source deterministically via "
            "--from-accepted-source instead"
        ),
    )
    rebuild.add_argument(
        "--source-cache-root",
        action="append",
        default=[],
        metavar="BINDING=/ABSOLUTE/PATH",
        help=(
            "bind one configured operator-named cache root to a host path; repeat "
            "for every operator-bound root. Supported for an external lifecycle "
            "driver only; a Standard driver rejects this and keeps its "
            "BUILD_DIR-backed cache custody"
        ),
    )
    rebuild.add_argument(
        "--allow-host-execution",
        action="store_true",
        help="acknowledge compilation and execution of generated code on this host",
    )

    profile = commands.add_parser(
        "profile",
        help="run a workflow with structured timing instrumentation and report results",
        description=(
            "Run a literate-ai command under active structured logging and produce a "
            "machine-readable timing report. Records per-operation and per-subprocess "
            "durations, hotspots, and total pipeline time. Output is JSON. "
            "Set LITAI_LOG_DIR to override the log directory."
        ),
    )
    profile.add_argument(
        "specification",
        help=(
            "project-relative Component/specification entry point, or . for the project"
        ),
    )
    profile.add_argument("--project", default=".", help="canonical project root")
    profile.add_argument(
        "--subcommand",
        dest="profile_subcommand",
        default="rebuild",
        choices=["rebuild", "build", "test", "generate"],
        help="underlying command to profile (default: rebuild)",
    )
    profile.add_argument(
        "--log-dir",
        dest="profile_log_dir",
        default=None,
        help="directory for the raw NDJSON trace (default: logs/ under project root)",
    )
    profile.add_argument(
        "--target", default="host", help="generation/Flavor target profile"
    )
    profile.add_argument(
        "--model",
        help="pipeline-default coding-CLI model; narrower scopes may override it",
    )
    profile.add_argument(
        "--runtime-root", help="new or empty external runtime directory"
    )
    profile.add_argument(
        "--candidate-receipt", help="optional new external path for the passing receipt"
    )
    profile.add_argument("--update-receipt", action="store_true")
    profile.add_argument(
        "--from-accepted-source",
        action="store_true",
        help="require verifier-admitted source for a Standard lifecycle",
    )
    profile.add_argument("--keep-runtime", action="store_true")
    profile.add_argument(
        "--jobs",
        type=int,
        default=None,
        help="cap parallel Component operations (default: admitted worker capacity)",
    )
    profile.add_argument("--flavor", action="append", default=[])
    profile.add_argument("--force-regeneration", action="store_true")
    profile.add_argument(
        "--source-cache-entry",
        action="append",
        default=[],
        help=(
            "external lifecycle driver only; a Standard driver rejects this and "
            "reuses already-accepted source deterministically via "
            "--from-accepted-source instead"
        ),
    )
    profile.add_argument(
        "--source-cache-root",
        action="append",
        default=[],
        metavar="BINDING=/ABSOLUTE/PATH",
        help=(
            "external lifecycle driver only; a Standard driver rejects this and "
            "keeps its BUILD_DIR-backed cache custody"
        ),
    )
    profile.add_argument("--allow-host-execution", action="store_true")



__all__ = [
    "_TestCommandParser",
    "add_build_test_run_parsers",
    "add_init_parser",
    "add_onboard_parsers",
    "add_plan_generate_rebuild_parsers",
]
