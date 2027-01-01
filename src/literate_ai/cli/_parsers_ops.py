"""Zero-adapter argparse builders for operational, catalog, and reporting CLI groups."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from ._parsers import (
    NO_MCP_CATALOG_POLICY,
    NO_PERF_SPAN_POLICY,
    TREE_RENDER_POLICY,
    WORKER_HEALTH_POLICY,
    add_repository_fetch_deadline_arguments,
)
from .errors import JsonArgumentParser


def add_core_status_parsers(commands: argparse._SubParsersAction[Any]) -> None:
    help_command = commands.add_parser(
        "help", help="show top-level or command-specific help"
    )
    help_command.set_defaults(_execution_policy=NO_MCP_CATALOG_POLICY)
    help_command.add_argument(
        "topic",
        nargs="*",
        metavar="COMMAND",
        help="command path, for example: project validate",
    )
    version = commands.add_parser(
        "version", help="inspect distribution and protocol version agreement"
    )
    version_commands = version.add_subparsers(
        dest="version_command", required=True, parser_class=JsonArgumentParser
    )
    version_check = version_commands.add_parser("check")
    project_selection = version_check.add_mutually_exclusive_group()
    project_selection.add_argument("--project", default=".")
    project_selection.add_argument("--no-project", action="store_true")
    version_check.add_argument("--require-project", action="store_true")
    version_check.add_argument("--require-release-tag", action="store_true")
    status = commands.add_parser(
        "status",
        help=(
            "show project, conversion, lock, receipt, host-tool, and coding-CLI state"
        ),
    )
    status.add_argument(
        "--project", default=".", help="canonical project (default: current)"
    )
    commands.add_parser(
        "doctor", help="show project-independent host preflight and coding-CLI state"
    )


def add_perf_matrix_parsers(commands: argparse._SubParsersAction[Any]) -> None:
    perf = commands.add_parser(
        "perf",
        help=(
            "report recorded per-step timing (coding CLI, model, target, duration) "
            "from the disposable build directory"
        ),
    )
    perf_commands = perf.add_subparsers(dest="perf_command", required=True)
    perf_show = perf_commands.add_parser(
        "show", help="print a table of recorded performance spans"
    )
    perf_show.add_argument("--project", default=".", help="canonical project root")
    perf_show.add_argument(
        "--dir",
        help=(
            "read spans from this exact directory of *.jsonl files instead of the "
            "project's disposable build root; use this to report on a run archived "
            "before its build directory was cleaned"
        ),
    )
    perf_show.add_argument(
        "--group-by",
        choices=("stage", "target_id", "target_kind", "coding_cli", "model", "run_id"),
        default="stage",
        help="aggregate spans by this field (default: stage)",
    )
    perf_show.add_argument(
        "--stage", help="only include spans whose stage equals this exact value"
    )
    perf_show.add_argument(
        "--run-id", help="only include spans from this exact recorded run"
    )
    perf_chart = perf_commands.add_parser(
        "chart", help="render a dependency-free SVG bar chart of recorded spans"
    )
    perf_chart.add_argument("--project", default=".", help="canonical project root")
    perf_chart.add_argument(
        "--dir",
        help=(
            "read spans from this exact directory of *.jsonl files instead of the "
            "project's disposable build root; use this to report on a run archived "
            "before its build directory was cleaned"
        ),
    )
    perf_chart.add_argument(
        "--group-by",
        choices=("stage", "target_id", "target_kind", "coding_cli", "model", "run_id"),
        default="stage",
        help="aggregate spans by this field (default: stage)",
    )
    perf_chart.add_argument(
        "--stage", help="only include spans whose stage equals this exact value"
    )
    perf_chart.add_argument(
        "--run-id", help="only include spans from this exact recorded run"
    )
    perf_chart.add_argument(
        "--output", required=True, help="destination .svg path for the rendered chart"
    )
    perf_diff = perf_commands.add_parser(
        "diff",
        help=(
            "compare two performance runs, commits, or release snapshots "
            "with scope normalization"
        ),
    )
    perf_diff.add_argument("--project", default=".", help="canonical project root")
    perf_diff.add_argument(
        "--baseline",
        required=True,
        help="baseline run ID, release version, commit, or JSON path",
    )
    perf_diff.add_argument(
        "--candidate",
        required=True,
        help="candidate run ID, release version, commit, or JSON path",
    )
    perf_diff.add_argument("--operation", help="filter or select operation_class")
    perf_diff.add_argument("--platform", help="filter or select platform_cell")
    perf_diff.add_argument(
        "--cache-regime",
        choices=("cold", "warm", "mixed", "unknown"),
        help="filter or select cache_regime",
    )
    perf_diff.add_argument(
        "--allow-mixed-cache",
        action="store_true",
        help="explicitly override cache-regime mismatch (recorded in limitations)",
    )
    perf_diff.add_argument(
        "--include-failed",
        action="store_true",
        help=(
            "allow diagnostic comparison of non-passing runs (recorded in limitations)"
        ),
    )
    perf_trend = perf_commands.add_parser(
        "trend",
        help="emit an ordered longitudinal wall-time and scope-normalized trend series",
    )
    perf_trend.add_argument("--project", default=".", help="canonical project root")
    perf_trend.add_argument("--operation", help="filter by operation_class")
    perf_trend.add_argument("--platform", help="filter by platform_cell")
    perf_trend.add_argument(
        "--window", type=int, help="limit output to the most recent N points"
    )
    perf_trend.add_argument(
        "--by-release",
        action="store_true",
        help="aggregate series from Tier 2 release snapshots instead of Tier 1 runs",
    )
    perf_explain = perf_commands.add_parser(
        "explain",
        help=(
            "rank top stage contributors driving a performance change "
            "and ruled-out scope factors"
        ),
    )
    perf_explain.add_argument("--project", default=".", help="canonical project root")
    perf_explain.add_argument(
        "--baseline",
        required=True,
        help="baseline run ID, release version, commit, or JSON path",
    )
    perf_explain.add_argument(
        "--candidate",
        required=True,
        help="candidate run ID, release version, commit, or JSON path",
    )
    perf_explain.add_argument("--operation", help="filter or select operation_class")
    perf_explain.add_argument("--platform", help="filter or select platform_cell")
    perf_explain.add_argument(
        "--cache-regime",
        choices=("cold", "warm", "mixed", "unknown"),
        help="filter or select cache_regime",
    )
    perf_explain.add_argument(
        "--allow-mixed-cache",
        action="store_true",
        help="explicitly override cache-regime mismatch (recorded in limitations)",
    )
    perf_explain.add_argument(
        "--include-failed",
        action="store_true",
        help=(
            "allow diagnostic comparison of non-passing runs (recorded in limitations)"
        ),
    )
    perf_snapshot = perf_commands.add_parser(
        "snapshot",
        help="emit a sanitized portable Tier 2 release performance snapshot",
    )
    perf_snapshot.add_argument("--project", default=".", help="canonical project root")
    perf_snapshot.add_argument(
        "--release", required=True, help="release version label for the snapshot"
    )
    perf_snapshot.add_argument(
        "--output",
        help="destination JSON path (defaults to operator state perf-snapshots)",
    )
    perf_snapshot.add_argument("--commit", help="optional git commit hash to record")
    perf_snapshot.add_argument("--operation", help="filter records by operation_class")
    perf_snapshot.add_argument("--platform", help="filter records by platform_cell")
    perf_snapshot.add_argument(
        "--cache-regime",
        choices=("cold", "warm", "mixed", "unknown"),
        help="filter records by cache_regime",
    )
    matrix = commands.add_parser(
        "matrix",
        help=(
            "run a canonical concurrent Component target matrix without project copies"
        ),
    )
    matrix.add_argument("declaration", help="target-matrix declaration JSON")
    matrix.add_argument("--project", default=".", help="canonical project root")
    matrix.add_argument(
        "--evidence-root",
        required=True,
        help="matrix-scoped runtime, locks, cell receipts, and aggregate receipt",
    )
    matrix.add_argument(
        "--jobs", type=int, default=1, help="maximum concurrent matrix cells"
    )
    matrix.add_argument(
        "--cell-timeout",
        type=float,
        default=3600.0,
        help="maximum seconds allowed for each lifecycle cell",
    )
    matrix.add_argument(
        "--reuse",
        action="store_true",
        help=(
            "reuse only accepted cell receipts whose complete identity remains bound "
            "to the current project authority and exact cell"
        ),
    )
    matrix.add_argument(
        "--allow-host-execution",
        action="store_true",
        help="acknowledge compilation and execution for every declared cell",
    )


def add_config_work_parsers(commands: argparse._SubParsersAction[Any]) -> None:
    config = commands.add_parser(
        "config", help="inspect and migrate durable private user configuration"
    )
    config.set_defaults(_execution_policy=NO_MCP_CATALOG_POLICY)
    config_commands = config.add_subparsers(
        dest="config_command", required=True, parser_class=JsonArgumentParser
    )
    config_paths = config_commands.add_parser(
        "paths", help="report platform-resolved user configuration and state paths"
    )
    config_paths.add_argument(
        "project", nargs="?", default=".", help="canonical project (default: current)"
    )
    config_migrate = config_commands.add_parser(
        "migrate",
        help="move recognized 0.8.x private assets into 0.9.0 user custody",
    )
    config_migrate.add_argument(
        "project",
        nargs="?",
        default=".",
        help=(
            "project root containing recognized 0.8.x assets "
            "(default: current directory)"
        ),
    )
    config_migrate.add_argument(
        "--apply",
        action="store_true",
        help=(
            "perform the migration (without this flag the command is a pure dry-run)"
        ),
    )
    config_mcp = config_commands.add_parser(
        "mcp", help="read or atomically write the typed operator MCP catalog"
    )
    config_mcp_commands = config_mcp.add_subparsers(
        dest="mcp_command", required=True, parser_class=JsonArgumentParser
    )
    config_mcp_commands.add_parser("show", help="read the current typed MCP catalog")
    config_mcp_write = config_mcp_commands.add_parser(
        "write", help="replace the catalog with explicitly selected server ids"
    )
    config_mcp_write.add_argument(
        "--server",
        action="append",
        default=[],
        metavar="ID[:USE]",
        help="server id and optional jira/slack/outlook/registry/other use",
    )
    config_channel = config_commands.add_parser(
        "channel-parse", help="validate an inbound channel trailer for one project"
    )
    config_channel.add_argument("message", type=Path, help="UTF-8 message file")
    config_channel.add_argument(
        "--project", default=".", help="expected canonical project"
    )
    work = commands.add_parser(
        "work", help="record and close typed active-roadmap work items"
    )
    work_commands = work.add_subparsers(
        dest="work_command", required=True, parser_class=JsonArgumentParser
    )
    work_record = work_commands.add_parser("record")
    work_record.add_argument("work_id")
    work_record.add_argument("--title", required=True)
    work_record.add_argument("--priority", required=True)
    work_record.add_argument("--owner", required=True)
    work_record.add_argument("--direction", required=True)
    work_record.add_argument("--conclusion", required=True)
    work_record.add_argument("--depends-on", action="append", default=[])
    work_record.add_argument(
        "--completion-prerequisite",
        action="append",
        default=[],
        help="existing work ID or release:VERSION:PHASE; repeat for each prerequisite",
    )
    work_record.add_argument("--implementation", action="append", required=True)
    work_record.add_argument("--evidence", action="append", required=True)
    work_record.add_argument("--project", default=".")
    work_close = work_commands.add_parser("close")
    work_close.add_argument("work_id")
    work_close.add_argument("--project", default=".")


def add_media_and_worker_parsers(commands: argparse._SubParsersAction[Any]) -> None:
    video = commands.add_parser(
        "video", help="author, rebuild, and verify narrated instructional courses"
    )
    video_commands = video.add_subparsers(
        dest="video_command", required=True, parser_class=JsonArgumentParser
    )
    for action in ("init", "plan", "build"):
        video_action = video_commands.add_parser(action)
        video_action.add_argument("manifest")
        if action == "build":
            video_action.add_argument("--output", required=True)
            video_action.add_argument(
                "--font",
                required=True,
                help="installed font file used for slide rendering",
            )
            video_action.add_argument(
                "--narration", choices=("say", "espeak", "recorded"), default="recorded"
            )
    video_verify = video_commands.add_parser("verify")
    video_verify.add_argument("receipt")
    video_verify.add_argument(
        "--manifest", help="also reject stale source and evidence"
    )
    document = commands.add_parser(
        "document", help="inspect and verify deterministic document artifacts"
    )
    document_commands = document.add_subparsers(
        dest="document_command", required=True, parser_class=JsonArgumentParser
    )
    document_verify = document_commands.add_parser("verify")
    document_verify.add_argument("--manifest", required=True)
    document_verify.add_argument("--component", required=True)
    worker = commands.add_parser(
        "worker", help="inspect and refresh private execution-worker inventory"
    )
    worker_commands = worker.add_subparsers(
        dest="worker_command", required=True, parser_class=JsonArgumentParser
    )
    from .worker_registry import add_registry_arguments

    add_registry_arguments(worker_commands)
    from .worker_provisioning import add_provisioning_arguments

    add_provisioning_arguments(worker_commands)
    worker_health = worker_commands.add_parser(
        "health", help="inspect bounded storage health without dispatch or cleanup"
    )
    worker_health.set_defaults(_execution_policy=WORKER_HEALTH_POLICY)
    worker_health.add_argument(
        "--worker-id", required=True, help="one exact configured worker alias"
    )
    worker_health.add_argument(
        "--worker-config", help="private worker catalog (or LITAI_WORKER_CONFIG)"
    )
    worker_health.add_argument(
        "--health-config",
        required=True,
        help="private versioned worker capacity and path configuration",
    )
    worker_health.add_argument(
        "--alert-state",
        help=(
            "explicit private local history file for deduplicated alert "
            "transitions; its parent must exist"
        ),
    )
    worker_health.add_argument(
        "--job-identity",
        help="optional exact job SHA-256 identity; does not authorize dispatch",
    )
    worker_cleanup = worker_commands.add_parser(
        "cleanup", help="plan or apply exact authorized worker cleanup"
    )
    worker_cleanup_commands = worker_cleanup.add_subparsers(
        dest="worker_cleanup_command", required=True, parser_class=JsonArgumentParser
    )
    for name in ("plan", "apply"):
        cleanup_command = worker_cleanup_commands.add_parser(name)
        cleanup_command.add_argument("--worker-id", required=True)
        cleanup_command.add_argument("--worker-config")
        cleanup_command.add_argument("--health-config", required=True)
        if name == "apply":
            cleanup_command.add_argument("--authorization", required=True)
    worker_probe = worker_commands.add_parser(
        "probe",
        help="probe bounded OS, CPU, memory, and GPU facts for configured workers",
    )
    worker_selection = worker_probe.add_mutually_exclusive_group(required=True)
    worker_selection.add_argument(
        "--worker-id",
        action="append",
        default=[],
        help="configured worker identifier; repeat to probe a subset",
    )
    worker_selection.add_argument(
        "--all", action="store_true", help="probe every configured worker in parallel"
    )
    worker_probe.add_argument(
        "--worker-config", help="private worker catalog (or LITAI_WORKER_CONFIG)"
    )
    worker_probe.add_argument(
        "--output", help="ignored observation catalog (or LITAI_WORKER_OBSERVATIONS)"
    )
    worker_probe.add_argument(
        "--timeout-seconds", type=int, default=20, choices=range(1, 301)
    )
    worker_probe.add_argument(
        "--dry-run", action="store_true", help="return observations without writing"
    )
    worker_nvidia = worker_commands.add_parser(
        "resolve-nvidia",
        help="select an exact retained NVIDIA stack for one observed worker",
    )
    worker_nvidia.add_argument("--compatibility", required=True)
    worker_nvidia.add_argument("--worker-id", required=True)
    worker_nvidia.add_argument("--python-abi", required=True)
    worker_nvidia.add_argument("--observations")
    worker_nvidia.add_argument("--toolkit")
    worker_nvidia.add_argument("--package", action="append", default=[])
    worker_verify_model = worker_commands.add_parser(
        "verify-model",
        help=(
            "prove the live-qualification coding CLI + model in user test config "
            "(or --coding-cli/--model) actually resolves before trusting it"
        ),
    )
    worker_verify_model.add_argument(
        "--coding-cli",
        help="override the coding CLI from project-scoped user config for this check",
    )
    worker_verify_model.add_argument(
        "--model",
        help="override the model from project-scoped user config for this check",
    )
    worker_align = worker_commands.add_parser(
        "align",
        help=(
            "inventory workers against the repository worker template and your "
            "private expectations; --apply installs and syncs what is missing"
        ),
    )
    worker_align_selection = worker_align.add_mutually_exclusive_group()
    worker_align_selection.add_argument("--worker-id", action="append", default=[])
    worker_align_selection.add_argument("--all", action="store_true")
    worker_align.add_argument("--worker-config", help="absolute worker catalog")
    worker_align.add_argument(
        "--template", help="repository worker template (default: project root)"
    )
    worker_align.add_argument(
        "--alignment", help="private worker-alignment.json (default: user config)"
    )
    worker_align.add_argument(
        "--apply",
        action="store_true",
        help="install missing declared commands and sync differing files",
    )
    worker_align.add_argument(
        "--skip-model",
        action="store_true",
        help="skip the live coding-CLI model call on each worker",
    )
    worker_wheelhouse = worker_commands.add_parser(
        "wheelhouse",
        help="export one manifest-pinned offline Standard worker dependency closure",
    )
    worker_wheelhouse_commands = worker_wheelhouse.add_subparsers(
        dest="wheelhouse_command"
    )
    worker_wheelhouse_export = worker_wheelhouse_commands.add_parser("export")
    worker_wheelhouse_export.add_argument("--framework-wheel", required=True)
    worker_wheelhouse_export.add_argument("--distribution-identity", required=True)
    worker_wheelhouse_export.add_argument("--output", required=True)
    worker_wheelhouse_export.add_argument("--platform")
    worker_wheelhouse_export.add_argument("--python-version")
    worker_wheelhouse_export.add_argument("--implementation")
    worker_wheelhouse_export.add_argument("--abi")
    worker_wheelhouse_export.add_argument(
        "--wheel-directory",
        help="resolve offline from a reviewed directory of native dependency wheels",
    )
    worker_bootstrap = worker_commands.add_parser(
        "bootstrap",
        help="install one exact verified Standard worker dependency closure",
    )
    bootstrap_source = worker_bootstrap.add_mutually_exclusive_group(required=True)
    bootstrap_source.add_argument("--wheel")
    bootstrap_source.add_argument("--wheelhouse")
    worker_bootstrap.add_argument("--wheel-sha256")
    worker_bootstrap.add_argument("--manifest")
    worker_bootstrap.add_argument("--closure-identity")
    worker_bootstrap.add_argument("--distribution-identity", required=True)
    worker_bootstrap.add_argument("--install-root", required=True)
    worker_bootstrap.add_argument(
        "--replace-existing",
        action="store_true",
        help="replace one mismatched environment after verified staging",
    )
    worker_execute = worker_commands.add_parser(
        "execute",
        help="execute one controller-authored request in an isolated worker workspace",
    )
    worker_execute.add_argument("--worker-file", required=True)
    worker_execute.add_argument("--request", required=True)
    worker_execute.add_argument("--materialization", required=True)
    worker_execute.add_argument("--archive", required=True)
    worker_execute.add_argument("--workspace", required=True)
    worker_execute.add_argument("--cas-root", required=True)
    worker_execute.add_argument("--accepted-source-cache")
    worker_execute.add_argument("--evidence-output")
    worker_execute.add_argument("--cleanup-ticket")
    worker_execute_retained = worker_commands.add_parser(
        "execute-retained",
        help=(
            "execute one identity-bound retained harness attempt on a POSIX SSH worker"
        ),
    )
    worker_execute_retained.add_argument("--worker-file", required=True)
    worker_execute_retained.add_argument("--request", required=True)
    worker_execute_retained.add_argument("--inventory", required=True)
    worker_execute_retained.add_argument("--archive", required=True)
    worker_execute_retained.add_argument("--runtime-archive", required=True)
    worker_execute_retained.add_argument("--workspace", required=True)
    worker_acknowledge = worker_commands.add_parser(
        "acknowledge",
        help="acknowledge imported remote evidence and clean its exact attempt custody",
    )
    worker_acknowledge.add_argument("--cleanup-ticket", required=True)
    worker_acknowledge.add_argument("--manifest-identity", required=True)
    worker_acknowledge.add_argument("--bundle-identity", required=True)
    worker_acknowledge.add_argument("--acknowledgement-root", required=True)
    worker_probe_debian = worker_commands.add_parser(
        "probe-debian-tool",
        help="observe Linux platform and bound dpkg-deb identity on a worker",
    )
    worker_probe_debian.add_argument("--worker-identity", required=True)
    worker_probe_debian.add_argument("--dpkg-deb", default="dpkg-deb")
    worker_package_debian = worker_commands.add_parser(
        "package-debian",
        help="construct and inspect one .deb package beneath worker OBJ_DIR",
    )
    worker_package_debian.add_argument("--request", required=True)
    worker_package_debian.add_argument("--input-archive", required=True)
    worker_package_debian.add_argument("--obj-dir", required=True)
    worker_package_debian.add_argument("--output-deb", required=True)
    worker_package_debian.add_argument("--output-response", required=True)
    worker_package_debian.add_argument("--output-bundle", default=None)
    worker_package_debian.add_argument("--dpkg-deb", default="dpkg-deb")


def add_catalog_skills_render_parsers(
    commands: argparse._SubParsersAction[Any],
) -> None:
    cache = commands.add_parser(
        "cache",
        help=(
            "publish runtime source-cache entries into the project's committable "
            "target so a clone can reuse generated source"
        ),
    )
    cache_commands = cache.add_subparsers(
        dest="cache_command", required=True, parser_class=JsonArgumentParser
    )
    cache_publish = cache_commands.add_parser(
        "publish", help="copy runtime cache entries into the committable target"
    )
    cache_publish.add_argument("--project", default=".")
    cache_publish.add_argument(
        "--target", help="committable target id when the project declares several"
    )

    skills = commands.add_parser(
        "skills",
        help="behavioral diagnostics over the declared specification-to-source catalog",
    )
    skills_commands = skills.add_subparsers(
        dest="skills_command", required=True, parser_class=JsonArgumentParser
    )
    skills_evaluate = skills_commands.add_parser(
        "evaluate",
        help=(
            "run a synthetic prompt corpus against the real skill catalog and "
            "classify each outcome as correct/misroute/over_greedy/fragile_pass"
        ),
        description=(
            "Check whether a skill's own declared description would actually "
            "distinguish it for a given prompt (SKILL-ROUTING-001) -- distinct from "
            "`project validate`'s structural schema/DAG checks, which never look at "
            "whether selection would behave correctly."
        ),
    )
    skills_evaluate.add_argument("--project", default=".")
    skills_evaluate.add_argument(
        "corpus", help="path to a JSON array of {case_id, prompt, expected_skill_id}"
    )
    skills_evaluate.add_argument(
        "--fire-threshold",
        type=float,
        default=None,
        help="minimum overlap score for a skill to be considered selected",
    )
    skills_evaluate.add_argument(
        "--fragile-threshold",
        type=float,
        default=None,
        help="minimum overlap score for a correct pick to count as confidently, not "
        "fragilely, grounded",
    )
    skills_ablate = skills_commands.add_parser(
        "ablate",
        help=(
            "run the blinded 3-arm skill prose ablation evaluation harness and emit "
            "a reproducible scorecard"
        ),
    )
    skills_ablate.add_argument("--project", default=".")
    skills_ablate.add_argument(
        "--replicates",
        type=int,
        default=3,
        help="number of blinded replicates per (task, arm) pair",
    )
    skills_ablate.add_argument(
        "--seed",
        default="self-eval-001",
        help="deterministic blinding seed for anonymized workspace identities",
    )
    skills_ablate.add_argument(
        "--output",
        default=None,
        help="optional path to write the JSON scorecard artifact",
    )
    skills_ablate.add_argument(
        "--baseline-ref",
        default=None,
        help="optional Git revision used to compute before/after skill byte deltas",
    )
    skills_mine = skills_commands.add_parser(
        "mine-mistakes",
        help=(
            "cluster recurring git-history fix/revert/review mistake classes "
            "(>=2 occurrences) and suggest highest-level structural enforcers"
        ),
    )
    skills_mine.add_argument("--project", default=".")
    skills_mine.add_argument("--revision", default="HEAD")
    skills_mine.add_argument("--max-commits", type=int, default=1200)
    skills_mine.add_argument("--min-occurrences", type=int, default=2)
    skills_enforcers = skills_commands.add_parser(
        "check-enforcers",
        help=(
            "run recurring-mistake structural checks on the current tree or prove "
            "each enforcer fails on its historical pre-fix commits"
        ),
    )
    skills_enforcers.add_argument("--project", default=".")
    skills_enforcers.add_argument(
        "--prove-history",
        action="store_true",
        help="verify every registered enforcer fails on its pre-fix commit(s) and "
        "passes on HEAD",
    )
    skills_enforcers.add_argument(
        "--enforcer",
        action="append",
        default=None,
        help="restrict execution to one or more named enforcer IDs",
    )
    skills_enforcers.add_argument(
        "--output",
        default=None,
        help="optional path to write the JSON enforcer or proof report",
    )

    skills_mixin = skills_commands.add_parser(
        "mixin",
        help=(
            "manage tracked external agent-skill mixins without changing "
            "repository lineage"
        ),
        description=(
            "Attach, inspect, or remove standalone external skill repositories "
            "(ADR 0090). Mixins materialize local copies, fail closed on name or "
            "path collisions unless explicitly overridden, and three-way merge "
            "during `litai update`."
        ),
    )
    skills_mixin_commands = skills_mixin.add_subparsers(
        dest="skills_mixin_command", required=True, parser_class=JsonArgumentParser
    )
    skills_mixin_add = skills_mixin_commands.add_parser(
        "add",
        help="attach and materialize a tracked external agent-skill repository",
    )
    skills_mixin_add.add_argument(
        "source",
        help="Git URL or local repository path with optional #revision selector",
    )
    skills_mixin_add.add_argument("--project", default=".", help="project root")
    skills_mixin_add.add_argument(
        "--id",
        dest="mixin_id",
        default=None,
        help="stable local mixin identifier (defaults to sanitized repository name)",
    )
    skills_mixin_add.add_argument(
        "--source-path",
        default=None,
        help="subdirectory inside the source repo containing SKILL.md skills "
        "(defaults to 'skills' if present, else '.')",
    )
    skills_mixin_add.add_argument(
        "--include",
        action="append",
        default=[],
        help="include only named skill(s) or relative path(s); repeatable",
    )
    skills_mixin_add.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="exclude named skill(s) or relative path(s); repeatable",
    )
    skills_mixin_add.add_argument(
        "--override",
        action="append",
        default=[],
        metavar="TARGET[=SOURCE]",
        help="explicitly authorize replacing an existing skill by name; repeatable",
    )
    add_repository_fetch_deadline_arguments(skills_mixin_add)

    skills_mixin_list = skills_mixin_commands.add_parser(
        "list",
        help="list tracked skill mixins and moving catalog references",
    )
    skills_mixin_list.add_argument("--project", default=".", help="project root")

    skills_mixin_remove = skills_mixin_commands.add_parser(
        "remove",
        help="remove a tracked skill mixin",
    )
    skills_mixin_remove.add_argument("mixin_id", help="mixin identifier to remove")
    skills_mixin_remove.add_argument("--project", default=".", help="project root")
    skills_mixin_remove.add_argument(
        "--keep-local",
        action="store_true",
        help=(
            "stop tracking upstream updates while preserving all materialized "
            "local files"
        ),
    )

    prompt = commands.add_parser(
        "prompt",
        help="translate a direct user request into one bounded provider task",
    )
    prompt_commands = prompt.add_subparsers(
        dest="prompt_command", required=True, parser_class=JsonArgumentParser
    )
    prompt_translate = prompt_commands.add_parser(
        "translate",
        help=(
            "apply prompt-master to a direct request; bypass externally translated "
            "task envelopes"
        ),
        description=(
            "Wrap skills/agent/prompt-master as a deterministic command. Task "
            "envelopes already translated by an external task system fail closed "
            "so Literate AI does not apply a second translation layer."
        ),
    )
    prompt_translate.add_argument("--project", default=".")
    prompt_translate.add_argument("--component", default=None)
    prompt_translate.add_argument(
        "--coding-cli",
        default=None,
        help="provider name recorded in the task envelope (not a model call)",
    )
    prompt_translate.add_argument(
        "--external-envelope",
        "--mac-envelope",
        dest="external_envelope",
        action="store_true",
        help=(
            "declare that an external task system already translated this task "
            "and refuse a second pass (--mac-envelope is a deprecated alias)"
        ),
    )
    prompt_translate.add_argument(
        "--file",
        help="read the rough request from this UTF-8 file instead of REQUEST",
    )
    prompt_translate.add_argument(
        "request",
        nargs="*",
        help="rough direct-user request to translate",
    )

    catalog = commands.add_parser(
        "catalog",
        help="compose and inspect the project's catalog provenance DAG",
    )
    catalog_commands = catalog.add_subparsers(
        dest="catalog_command", required=True, parser_class=JsonArgumentParser
    )

    catalog_copy_parser = catalog_commands.add_parser(
        "copy",
        help="copy Flavor/skill/Component/MCP items from another literate-ai project",
        description=(
            "Copy named catalog items from a source literate-ai project into this "
            "project, recording provenance in .literate/imports.json and enforcing "
            "the DAG constraint (no cycles back to literate-ai root)."
        ),
    )
    catalog_copy_parser.add_argument(
        "source",
        help=(
            "source project: local path, local:/abs/path, git:<url>[#revision], "
            "or a git URL with optional #revision"
        ),
    )
    catalog_copy_parser.add_argument(
        "item",
        nargs="+",
        help=(
            "catalog items to copy as kind:name, for example flavor:openscad, "
            "mcp:loan-risk-tools, workflow:production/staging/dev, "
            "routing:production/staging/dev, or "
            "skill:specification-to-source/openscad-parametric-enclosure"
        ),
    )
    catalog_copy_parser.add_argument(
        "--project", default=".", help="destination project root"
    )
    catalog_copy_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="replace destination item if it already exists",
    )
    catalog_copy_parser.add_argument(
        "--track",
        action="store_true",
        help="persist the moving #revision selector in .literate/skill-mixins.json "
        "and three-way merge updates during `litai update`",
    )
    catalog_copy_parser.add_argument(
        "--id",
        dest="mixin_id",
        default=None,
        help="stable mixin identifier when used with --track",
    )
    catalog_copy_parser.add_argument(
        "--override",
        action="append",
        default=[],
        metavar="TARGET[=SOURCE]",
        help="explicitly authorize replacing an existing item when used with --track",
    )
    add_repository_fetch_deadline_arguments(catalog_copy_parser)

    catalog_graph_parser = catalog_commands.add_parser(
        "graph",
        help="show the project's provenance DAG rooted at literate-ai",
    )
    catalog_graph_parser.add_argument(
        "--project", default=".", help="project root to inspect"
    )

    catalog_migrate_flavors = catalog_commands.add_parser(
        "migrate-flavor-names",
        help="plan or record the ADR 0010 canonical Flavor-name migration",
    )
    catalog_migrate_flavors.add_argument(
        "--project", default=".", help="project root to migrate"
    )
    catalog_migrate_flavors.add_argument(
        "--record",
        action="store_true",
        help="record the planned rewrites and directory moves (default is dry-run)",
    )

    graph = commands.add_parser(
        "graph",
        help="solve and export effective repository and catalog authority",
        description=(
            "Compose repository ancestry with local and inherited Components, Flavors, "
            "and skills; reject cycles and export the canonical provenance DAG."
        ),
    )
    graph.add_argument(
        "graph_action",
        nargs="?",
        choices=("show", "rebalance"),
        default="show",
        help="show the graph or report exact-identity upward-migration candidates",
    )
    graph.add_argument("--project", default=".", help="project root to inspect")
    graph.add_argument(
        "--format",
        choices=("json", "text", "mermaid", "dot", "svg"),
        default="text",
        help="deterministic graph representation",
    )
    graph.add_argument(
        "--output",
        help="write the selected representation to a new file",
    )
    graph.add_argument(
        "--kind",
        action="append",
        choices=("repository", "component", "flavor", "flavor-revision", "skill"),
        default=[],
        help="include only this node kind; repeat for a union",
    )
    graph.add_argument(
        "--provenance",
        action="append",
        default=[],
        help="include only entities originating in this project; repeat for a union",
    )
    graph.add_argument(
        "--ownership",
        choices=("local", "inherited"),
        help="include only locally owned or inherited nodes",
    )
    graph.add_argument(
        "--inheritance",
        choices=("inheritable", "private"),
        help="include only downstream-inheritable or private nodes",
    )
    graph.add_argument(
        "--edge-kind",
        action="append",
        default=[],
        help="include only this typed edge; repeat for a union",
    )

    render = commands.add_parser(
        "render", help="publish derived observability artifacts"
    )
    render.set_defaults(_execution_policy=NO_PERF_SPAN_POLICY)
    render_commands = render.add_subparsers(
        dest="render_command", required=True, parser_class=JsonArgumentParser
    )
    render_tree = render_commands.add_parser(
        "tree",
        help="plan a bounded directory metadata view, or apply its initial plan",
        description=(
            "Read-only by default. Initial publication requires --apply and the "
            "exact current --ack-plan identity. Use --check for published output, "
            "--recovery-plan/--recover for interrupted publication or rerender "
            "recovery, --rerender-plan/--rerender for acknowledged regeneration, "
            "and --collect-plan/--collect for bounded superseded-generation pruning."
        ),
    )
    render_tree.set_defaults(_execution_policy=TREE_RENDER_POLICY)
    render_tree.add_argument("--root", default=".", help="physical source project root")
    render_tree.add_argument(
        "--declaration", required=True, help="bounded tree-view declaration JSON"
    )
    render_tree_actions = render_tree.add_mutually_exclusive_group()
    render_tree_actions.add_argument(
        "--apply", action="store_true", help="publish an acknowledged initial view"
    )
    render_tree_actions.add_argument(
        "--check",
        action="store_true",
        help="check complete existing pages and current source without writing files",
    )
    render_tree_actions.add_argument(
        "--recovery-plan",
        action="store_true",
        help="plan recovery from complete original evidence without writing files",
    )
    render_tree_actions.add_argument(
        "--recover",
        action="store_true",
        help="finish initial or rerender publication with an acknowledged plan",
    )
    render_tree_actions.add_argument(
        "--recovery-status",
        metavar="ATTEMPT",
        help="verify a retained recovery attempt and its actual files without writing",
    )
    render_tree_actions.add_argument(
        "--publication-status",
        action="store_true",
        help="verify completed publication against original private evidence",
    )
    render_tree_actions.add_argument(
        "--rerender-plan",
        action="store_true",
        help="plan a new generation from changed source and verified publication",
    )
    render_tree_actions.add_argument(
        "--rerender",
        action="store_true",
        help="publish a new generation using an acknowledged fresh rerender plan",
    )
    render_tree_actions.add_argument(
        "--collect-plan",
        action="store_true",
        help="plan bounded pruning of superseded generations without writing files",
    )
    render_tree_actions.add_argument(
        "--collect",
        action="store_true",
        help="prune superseded generations using an acknowledged collection plan",
    )
    render_tree.add_argument(
        "--retain-generations",
        type=int,
        default=None,
        metavar="N",
        help="generations to keep during collection (1..16, default 1)",
    )
    render_tree.add_argument(
        "--attempt",
        metavar="ATTEMPT",
        help="select a retained recovery index for --recovery-plan or --recover",
    )
    render_tree.add_argument(
        "--ack-plan", help="exact sha256 identity of the current full read-only plan"
    )
    render_tree.add_argument(
        "--unit-join",
        help="bounded ADR 0052 per-unit package join selection JSON",
    )
    render_tree.add_argument(
        "--unit-custody-root",
        help="explicit read-only CAS root holding ADR 0052 per-unit package artifacts",
    )
    render_html = render_commands.add_parser(
        "html",
        help="render one provenance-bound single-file HTML view",
        description=(
            "Render using the actual non-editable framework wheel. Reuse verified "
            "cached bytes and their observation time; preserve foreign or edited "
            "output. No CDN fetch or browser is started by this command."
        ),
    )
    render_html.add_argument("--project", default=".", help="project to observe")
    render_html.add_argument(
        "--surface", default="authority-graph", help="registered JSON surface"
    )
    render_html.add_argument("--view", default="dag", help="registered view identifier")
    render_html.add_argument(
        "--view-version", default="1.0.0", help="exact view version"
    )
    render_html.add_argument(
        "--scope-kind", choices=("project", "component"), default="project"
    )
    render_html.add_argument(
        "--scope-identifier", help="scope identity (default: selected project ID)"
    )
    render_html.add_argument(
        "--output", default="graph.html", help="project-relative .html destination"
    )
    render_html.add_argument(
        "--cache-mode",
        choices=("off", "read-only", "write-only", "read-write"),
        default="read-write",
        help="cache access only; read-only may still publish the requested HTML file",
    )
    render_html.add_argument(
        "--external-asset-policy",
        choices=("inline-only", "pinned-cdn"),
        default="pinned-cdn",
        help="the DAG requires one SRI-pinned CDN library; inline-only refuses",
    )
    render_dashboard = render_commands.add_parser(
        "dashboard",
        help="compose exact rendered artifacts from one or more projects",
        description=(
            "Create an offline iframe shell over each selected project's declared "
            "and already-rendered HTML observability artifacts."
        ),
    )
    render_dashboard.add_argument(
        "--root", default=".", help="common directory containing every project"
    )
    render_dashboard.add_argument(
        "--project",
        action="append",
        required=True,
        help="project root to include; repeat to compose multiple projects",
    )
    render_dashboard.add_argument(
        "--output", default="dashboard.html", help="root-relative .html destination"
    )
    render_site = render_commands.add_parser(
        "site",
        help="render the standalone real-time _build/index.html web application",
        description=(
            "Build a standalone, zero-CDN, file://-compatible observability web "
            "application under <OBJ_DIR>/index.html covering all project objects "
            "(authority graph, tracked skill mixins, code modules, build/test "
            "caches, live runs, and performance/release bottlenecks) with live "
            "real-time shard mutation as operations run."
        ),
    )
    render_site.add_argument("--project", default=".", help="project to observe")
    render_site.add_argument(
        "--output",
        default=None,
        help="site output directory (default: project OBJ_DIR / _build)",
    )
    render_site.add_argument(
        "--no-modules",
        action="store_true",
        help="skip code-module and test-impact blast-radius indexing",
    )
    render_site.add_argument(
        "--no-verification",
        action="store_true",
        help="skip live verification gate observation",
    )
    render_site.add_argument(
        "--no-excerpts",
        action="store_true",
        help="omit bounded verified source previews from authority.js",
    )
    render_site.add_argument(
        "--open",
        action="store_true",
        help="open the generated file://.../_build/index.html in the default browser",
    )



__all__ = [
    "add_catalog_skills_render_parsers",
    "add_config_work_parsers",
    "add_core_status_parsers",
    "add_media_and_worker_parsers",
    "add_perf_matrix_parsers",
]
