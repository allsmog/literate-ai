"""Zero-adapter argparse builder for the ``litai project`` command tree."""

from __future__ import annotations

import argparse
from typing import Any

from ._parsers import (
    AGENT_ENTRYPOINTS_POLICY,
    AUTHORED_QUALIFICATION_POLICY,
    LAYOUT_POLICY,
    NATIVE_CI_POLICY,
    NO_PERF_SPAN_POLICY,
    SCOPED_ORCHESTRATION_POLICY,
    add_execution_worker_arguments,
    add_promotion_budget_arguments,
    add_repository_fetch_deadline_arguments,
)
from .errors import JsonArgumentParser


def add_project_parser(commands: argparse._SubParsersAction[Any]) -> None:
    from literate_ai.contracts.known_test_failures import KnownTestFailureCause

    project = commands.add_parser(
        "project", help="validate project authority, indexes, and test receipts"
    )
    project_commands = project.add_subparsers(
        dest="project_command", required=True, parser_class=JsonArgumentParser
    )
    project_qualify = project_commands.add_parser(
        "qualify", help="qualify genuinely authored Component graphs"
    )
    project_qualify.set_defaults(_execution_policy=AUTHORED_QUALIFICATION_POLICY)
    project_qualify_commands = project_qualify.add_subparsers(
        dest="project_qualify_command", required=True, parser_class=JsonArgumentParser
    )
    for name, description in (
        ("plan", "inspect the current authored graph without writing or executing"),
        ("apply", "execute an acknowledged authored plan and publish closed evidence"),
    ):
        qualify = project_qualify_commands.add_parser(name, help=description)
        qualify.add_argument(
            "component", help="root Component path relative to the project root"
        )
        qualify.add_argument("--project", default=".")
        qualify.add_argument("--target", default="host")
        qualify.add_argument("--flavor", action="append", default=[])
        qualify.add_argument("--profile", default="litai/qualification.json")
        qualify.add_argument("--output-root", default="litai/qualification")
        qualify.add_argument("--model")
        if name == "apply":
            qualify.add_argument("--acknowledge-plan", required=True)
            qualify.add_argument("--allow-host-execution", action="store_true")
            qualify.add_argument("--scratch-parent")
            qualify.add_argument("--recover-attempt")
            qualify.add_argument("--max-parallelism", type=int, default=1)
            qualify.add_argument("--max-bytes", type=int, default=256 * 1024 * 1024)
    project_validate = project_commands.add_parser("validate")
    project_validate.add_argument("path", nargs="?", default=".")
    project_layout = project_commands.add_parser(
        "layout", help="plan, apply, renew, finalize or recover framework placement"
    )
    project_layout.set_defaults(_execution_policy=LAYOUT_POLICY)
    layout_commands = project_layout.add_subparsers(
        dest="layout_command", required=True, parser_class=JsonArgumentParser
    )
    layout_plan = layout_commands.add_parser("plan")
    layout_plan.add_argument("path", nargs="?", default=None)
    layout_plan.add_argument("--project", default=None)
    layout_plan.add_argument("--migration", action="store_true")
    layout_plan.add_argument(
        "--place-framework-authority",
        action="store_true",
        help="plan original framework authority placement under litai/",
    )
    layout_plan.add_argument("--place-forward-skills", action="store_true")
    layout_plan.add_argument("--place-imported-catalogs", action="store_true")
    layout_plan.add_argument("--place-release-policy", action="store_true")
    layout_plan.add_argument("--rewrite-reference", action="append", default=[])
    for operation in ("apply", "recover", "renew", "finalize"):
        layout_action = layout_commands.add_parser(operation)
        layout_action.add_argument("path", nargs="?", default=None)
        layout_action.add_argument("--project", default=None)
        layout_action.add_argument("--plan-identity", required=True)
        layout_action.add_argument("--acknowledge", action="store_true")
        layout_action.add_argument(
            "--place-framework-authority",
            action="store_true",
            help="use the reviewed framework authority plan and journal",
        )
        if operation in {"renew", "finalize"}:
            layout_action.add_argument("--place-imported-catalogs", action="store_true")
        if operation in {"recover", "renew", "finalize"}:
            layout_action.add_argument("--successor-plan-identity")
        if operation == "renew":
            layout_action.add_argument("--component", required=True)
            layout_action.add_argument("--target", required=True)
            layout_action.add_argument("--flavor", action="append", default=[])
            layout_action.add_argument("--flavor-root", action="append", default=[])
        if operation == "apply":
            layout_action.add_argument("--place-forward-skills", action="store_true")
            layout_action.add_argument("--place-imported-catalogs", action="store_true")
            layout_action.add_argument("--place-release-policy", action="store_true")
            layout_action.add_argument(
                "--rewrite-reference", action="append", default=[]
            )
    project_guidance = project_commands.add_parser(
        "guidance", help="project configured policy for one repository operation"
    )
    project_guidance.add_argument(
        "--operation",
        required=True,
        choices=("develop", "land", "release", "backport", "gc", "issue-close"),
    )
    project_guidance.add_argument("path", nargs="?", default=".")
    native_child = project_commands.add_parser(
        "native-child", help="plan and publish qualified native child membership"
    )
    child_commands = native_child.add_subparsers(
        dest="native_child_command", required=True, parser_class=JsonArgumentParser
    )
    for operation in ("plan-add", "plan-revise"):
        child_plan = child_commands.add_parser(operation)
        if operation == "plan-revise":
            child_plan.add_argument("active_child")
        child_plan.add_argument("child")
        child_plan.add_argument("--project", default=".")
        child_plan.add_argument(
            "--selection",
            required=True,
            help="current per-child qualification profile/provider selections",
        )
        child_plan.add_argument(
            "--output", help="new plan file outside the bound project trees"
        )
    child_apply = child_commands.add_parser("apply")
    child_apply.add_argument("plan")
    child_apply.add_argument("--project", default=".")
    child_apply.add_argument("--acknowledge", required=True)
    for operation in ("status", "recover"):
        child_operation = child_commands.add_parser(operation)
        if operation == "status":
            child_operation.add_argument("publication", nargs="?")
            child_operation.add_argument(
                "--plan-identity",
                help="discover the retained operation for an exact plan",
            )
        else:
            child_operation.add_argument("publication")
        child_operation.add_argument("--project", default=".")
        child_operation.add_argument(
            "--attempt", help="retained attempt handle, including after completion"
        )
        if operation == "recover":
            child_operation.add_argument("--acknowledge", required=True)
            child_operation.add_argument(
                "--action", required=True, choices=("finish", "rollback")
            )
    project_lifecycle = project_commands.add_parser(
        "lifecycle",
        help="review and update project lifecycle authority",
    )
    project_lifecycle_commands = project_lifecycle.add_subparsers(
        dest="project_lifecycle_command",
        required=True,
        parser_class=JsonArgumentParser,
    )
    project_standard_rebind = project_lifecycle_commands.add_parser(
        "rebind-standard",
        help="plan or apply an exact installed-wheel Standard first binding or update",
    )
    project_standard_rebind.add_argument(
        "plan",
        nargs="?",
        help="reviewed JSON plan path (required with --apply)",
    )
    project_standard_rebind.add_argument("--project", default=".")
    project_standard_rebind.add_argument(
        "--registered-parent",
        help="bind the reviewed child update to its adopted parent's exact registry",
    )
    project_standard_rebind.add_argument(
        "--output",
        help="write the plan to a new JSON file for review before apply",
    )
    project_standard_rebind.add_argument(
        "--apply",
        action="store_true",
        help="atomically apply the reviewed plan",
    )
    project_standard_rebind.add_argument(
        "--authorize-rebind",
        action="store_true",
        help="authorize changing Standard lifecycle and receipt-policy authority",
    )
    project_registry_refresh = project_lifecycle_commands.add_parser(
        "refresh-native-registry",
        help=(
            "plan or apply a reviewed parent-registry identity refresh for a "
            "registered native child"
        ),
    )
    project_registry_refresh.add_argument(
        "plan",
        nargs="?",
        help="reviewed JSON plan path (required with --apply)",
    )
    project_registry_refresh.add_argument("--project", default=".")
    project_registry_refresh.add_argument(
        "--registered-parent",
        required=True,
        help="adopted parent project whose native registry tracks the child",
    )
    project_registry_refresh.add_argument(
        "--output",
        help="write the plan to a new JSON file for review before apply",
    )
    project_registry_refresh.add_argument(
        "--apply",
        action="store_true",
        help="atomically apply the reviewed registry refresh plan",
    )
    project_registry_refresh.add_argument(
        "--authorize-refresh",
        action="store_true",
        help="authorize updating the parent's recorded child definition identity",
    )
    project_ci = project_commands.add_parser(
        "ci", help="observe the native CI contract without running or promoting code"
    )
    project_ci.set_defaults(_execution_policy=NATIVE_CI_POLICY)
    project_ci_commands = project_ci.add_subparsers(dest="ci_command", required=True)
    project_ci_verify = project_ci_commands.add_parser("verify")
    project_ci_verify.add_argument("path", nargs="?", default=".")
    project_ci_verify.add_argument("--pr", type=int, required=True)
    project_ci_plan = project_commands.add_parser(
        "ci-plan",
        help="detect test frameworks and emit a fail-closed shard/impact plan",
    )
    project_ci_plan.add_argument("path", nargs="?", default=".")
    project_ci_plan.add_argument(
        "--mode",
        choices=("shard", "impact", "compose"),
        default="compose",
        help="shard remaining tests, select by impact, or compose impact then shard",
    )
    project_source_intelligence = project_commands.add_parser(
        "source-intelligence",
        help="synchronize or check explicitly configured project source intelligence",
    )
    project_source_intelligence_commands = project_source_intelligence.add_subparsers(
        dest="source_intelligence_command",
        required=True,
        parser_class=JsonArgumentParser,
    )
    for source_intelligence_command in ("sync", "check"):
        source_intelligence_parser = project_source_intelligence_commands.add_parser(
            source_intelligence_command
        )
        source_intelligence_parser.add_argument("path", nargs="?", default=".")
        source_intelligence_parser.add_argument(
            "--binary",
            help="explicit provider command override for this invocation",
        )
        source_intelligence_parser.add_argument(
            "--on-demand",
            action="store_true",
            help=(
                "explicitly run the supported derived source-intelligence adapter "
                "for this invocation without changing automatic project policy"
            ),
        )
    project_mac_contract = project_commands.add_parser(
        "mac-contract",
        help="project .mac/project.yaml from one resolved CycloneDX BOM",
    )
    project_mac_contract.add_argument(
        "resolved_bom", help="exact post-build CycloneDX 1.7 JSON BOM"
    )
    project_mac_contract.add_argument("--project", default=".")
    project_mac_contract.add_argument(
        "--platform",
        action="append",
        required=True,
        choices=("darwin", "linux", "windows", "wsl2"),
        help="MAC host family; repeat for every supported platform",
    )
    project_mac_contract.add_argument("--bootstrap-command", default="litai build")
    project_mac_contract.add_argument("--test-command", default="litai test")
    project_mac_contract.add_argument(
        "--bootstrap-creates", action="append", default=[]
    )
    project_documentation_update = project_commands.add_parser(
        "documentation-update",
        help="plan documentation drift against current project authority and evidence",
    )
    project_documentation_update.add_argument("path", nargs="?", default=".")
    project_documentation_update.add_argument("--apply", action="store_true")
    project_documentation_update.add_argument(
        "--allow-model-egress", action="store_true"
    )
    project_documentation_update.add_argument(
        "--model", help="explicit coding-CLI model for authorized reconciliation"
    )
    project_agent_entrypoints = project_commands.add_parser(
        "agent-entrypoints",
        help="audit owned coding-agent onboarding delegates without writes",
    )
    project_agent_entrypoints.set_defaults(_execution_policy=AGENT_ENTRYPOINTS_POLICY)
    project_agent_entrypoints.add_argument("path", nargs="?", default=".")
    project_parent_readme = project_commands.add_parser(
        "parent-readme",
        help="plan or apply root README links to declared direct parents",
    )
    project_parent_readme.add_argument("path", nargs="?", default=".")
    project_parent_readme.add_argument("--apply", action="store_true")
    project_parent_readme.add_argument(
        "--browser-url", action="append", default=[], metavar="REPOSITORY=URL"
    )
    project_documentation_review = project_commands.add_parser("documentation-review")
    project_documentation_review.add_argument("path", nargs="?", default=".")
    project_documentation_review.add_argument(
        "--require-current",
        action="store_true",
        help="fail if the reviewed documentation authority is not current",
    )
    project_documentation_review.add_argument(
        "--record",
        action="store_true",
        help="atomically record the exact validated authority-review marker",
    )
    project_peer_work = project_commands.add_parser(
        "peer-work",
        help=(
            "survey, mark, collect peer branches/worktrees, or manage GitHub "
            "issue work ownership"
        ),
    )
    project_peer_work.add_argument(
        "peer_work_action",
        nargs="?",
        help=(
            "status, survey, mark, gc, or issue-work; legacy invocations may "
            "put PATH here"
        ),
    )
    project_peer_work.add_argument("path", nargs="?", default=".")
    project_peer_work.add_argument(
        "--when",
        choices=("start", "end"),
        help=(
            "start lists green open PRs/MRs and issue ownership; "
            "end lists leftover worktrees"
        ),
    )
    project_peer_work.add_argument("--state", choices=("merged", "dead"))
    project_peer_work.add_argument("--branch")
    project_peer_work.add_argument("--actor")
    project_peer_work.add_argument("--reason")
    project_peer_work.add_argument("--push", action="store_true")
    project_peer_work.add_argument("--apply", action="store_true")
    project_peer_work.add_argument("--authorize-delete", action="store_true")
    project_peer_work.add_argument(
        "--issue",
        type=int,
        default=None,
        help="GitHub issue number for peer-work issue-work",
    )
    project_peer_work.add_argument(
        "--action",
        dest="issue_action",
        choices=(
            "check",
            "verify",
            "start",
            "invite",
            "accept",
            "handoff",
            "relinquish",
        ),
        default=None,
        help=(
            "issue-work operation (default: check): check, verify, start, "
            "invite, accept, handoff, or relinquish"
        ),
    )
    project_peer_work.add_argument(
        "--collaborator",
        default=None,
        help="named GitHub login to invite for collaboration (--action invite)",
    )
    project_peer_work.add_argument(
        "--to",
        dest="to_member",
        default=None,
        help="incoming GitHub login for ownership handoff (--action handoff)",
    )
    project_peer_work.add_argument(
        "--authorize-external-write",
        action="store_true",
        help="explicitly authorize GitHub assignee or comment mutations",
    )
    project_worktree = project_commands.add_parser(
        "worktree",
        help="manage canonical .worktrees/ placement and audited legacy retirement",
    )
    project_worktree_commands = project_worktree.add_subparsers(
        dest="worktree_action",
        required=True,
        parser_class=JsonArgumentParser,
    )
    project_worktree_location = project_worktree_commands.add_parser("location")
    project_worktree_location.add_argument("path", nargs="?", default=".")
    project_worktree_discover = project_worktree_commands.add_parser(
        "discover",
        help="classify registered worktrees and immediate peers; never remove them",
    )
    project_worktree_discover.add_argument("path", nargs="?", default=".")
    project_worktree_discover.add_argument(
        "--maximum-peer-entries",
        type=int,
        default=256,
        help="maximum immediate parent entries to inspect (1–4096; default 256)",
    )
    project_worktree_create = project_worktree_commands.add_parser(
        "create",
        help="create a linked Git worktree under the canonical .worktrees/ root",
    )
    project_worktree_create.add_argument("path", nargs="?", default=".")
    project_worktree_create.add_argument("--purpose", required=True)
    project_worktree_create.add_argument("--ref", required=True)
    project_worktree_create.add_argument("--branch")
    project_worktree_create.add_argument("--detach", action="store_true")
    project_worktree_enforce = project_worktree_commands.add_parser(
        "enforce-placement",
        help="fail closed if legacy or unregistered peer-directory worktrees exist",
    )
    project_worktree_enforce.add_argument("path", nargs="?", default=".")
    project_worktree_enforce.add_argument(
        "--maximum-peer-entries",
        type=int,
        default=256,
    )
    project_worktree_audit = project_worktree_commands.add_parser(
        "audit",
        help="run a bounded, filter-free semantic audit of one registered worktree",
    )
    project_worktree_audit.add_argument("path", nargs="?", default=".")
    project_worktree_audit.add_argument("--checkout", required=True)
    project_worktree_audit.add_argument("--target-branch")
    project_worktree_audit.add_argument("--journal-root")
    project_worktree_migrate = project_worktree_commands.add_parser(
        "migrate",
        help="discover and audit legacy worktrees into a resumable migration journal",
    )
    project_worktree_migrate.add_argument("path", nargs="?", default=".")
    project_worktree_migrate.add_argument("--journal-root", required=True)
    project_worktree_migrate.add_argument("--target-branch")
    project_worktree_migrate.add_argument(
        "--maximum-peer-entries",
        type=int,
        default=256,
    )
    project_worktree_migrate.add_argument(
        "--include-project-worktrees",
        action="store_true",
    )
    project_worktree_dispose = project_worktree_commands.add_parser(
        "dispose",
        help="record a reviewed, digest-bound disposition for one audited worktree",
    )
    project_worktree_dispose.add_argument("path", nargs="?", default=".")
    project_worktree_dispose.add_argument("--checkout", required=True)
    project_worktree_dispose.add_argument("--journal-root", required=True)
    project_worktree_dispose.add_argument(
        "--decision", required=True, choices=("retire", "defer", "keep")
    )
    project_worktree_dispose.add_argument("--reviewer", required=True)
    project_worktree_dispose.add_argument("--rationale", required=True)
    project_worktree_dispose.add_argument("--dispositions-file")
    project_worktree_dispose.add_argument("--retention-root")
    project_worktree_dispose.add_argument("--target-branch")
    project_worktree_authorize = project_worktree_commands.add_parser(
        "authorize",
        help="authorize removal bound to exact audit and disposition identities",
    )
    project_worktree_authorize.add_argument("path", nargs="?", default=".")
    project_worktree_authorize.add_argument("--checkout", required=True)
    project_worktree_authorize.add_argument("--journal-root", required=True)
    project_worktree_authorize.add_argument("--actor", required=True)
    project_worktree_authorize.add_argument("--reason", required=True)
    project_worktree_authorize.add_argument("--audit-identity", required=True)
    project_worktree_authorize.add_argument("--disposition-identity", required=True)
    project_worktree_retire = project_worktree_commands.add_parser(
        "retire",
        help="revalidate and remove one explicitly authorized worktree without --force",
    )
    project_worktree_retire.add_argument("path", nargs="?", default=".")
    project_worktree_retire.add_argument("--checkout", required=True)
    project_worktree_retire.add_argument("--journal-root", required=True)
    project_worktree_report = project_worktree_commands.add_parser(
        "report",
        help="export a redacted per-worktree migration report from the journal",
    )
    project_worktree_report.add_argument("path", nargs="?", default=".")
    project_worktree_report.add_argument("--journal-root", required=True)
    project_worktree_report.add_argument("--no-redact", action="store_true")
    project_worktree_report.add_argument("--output")
    project_tracker = project_commands.add_parser(
        "tracker",
        help="classify the issue tracker from Git remotes and name gh or glab",
    )
    project_tracker_commands = project_tracker.add_subparsers(
        dest="tracker_command",
        required=True,
        parser_class=JsonArgumentParser,
    )
    project_tracker_inspect = project_tracker_commands.add_parser(
        "inspect",
        help="read remotes from .git/config and name gh or glab",
    )
    project_tracker_inspect.add_argument("path", nargs="?", default=".")
    project_parent = project_commands.add_parser(
        "parent",
        help="check out parent repositories under parents/<id> in this project",
    )
    project_parent_commands = project_parent.add_subparsers(
        dest="parent_command",
        required=True,
        parser_class=JsonArgumentParser,
    )
    project_parent_checkout = project_parent_commands.add_parser(
        "checkout",
        help="clone or update a parent under parents/<id> with submodules and LFS",
    )
    project_parent_checkout.add_argument(
        "source",
        help="parent Git URL with optional #revision",
    )
    project_parent_checkout.add_argument("--project", default=".")
    add_repository_fetch_deadline_arguments(project_parent_checkout)
    project_original = project_commands.add_parser(
        "adopt-original", help="bind original-source authority without moving the tree"
    )
    project_original.add_argument("path", nargs="?", default=None)
    project_original.add_argument("--project", default=None)
    project_original.add_argument("--apply", action="store_true")
    project_original.add_argument("--acknowledge", action="store_true")
    project_original.add_argument("--expected-plan-identity")
    project_convert_stage = project_commands.add_parser(
        "convert-stage", help="show or explicitly advance adopted-project authority"
    )
    project_convert_stage_commands = project_convert_stage.add_subparsers(
        dest="convert_stage_command", required=True, parser_class=JsonArgumentParser
    )
    project_convert_stage_show = project_convert_stage_commands.add_parser("show")
    project_convert_stage_show.add_argument("path", nargs="?", default=None)
    project_convert_stage_show.add_argument("--project", default=None)
    project_convert_stage_advance = project_convert_stage_commands.add_parser("advance")
    project_convert_stage_advance.add_argument(
        "--to", required=True, choices=("retained", "drafted", "qualified")
    )
    project_convert_stage_advance.add_argument("path", nargs="?", default=None)
    project_convert_stage_advance.add_argument("--project", default=None)
    project_identity = project_commands.add_parser(
        "identity", help="review migration of an adopted project's authored identity"
    )
    project_identity.set_defaults(_execution_policy=NO_PERF_SPAN_POLICY)
    identity_commands = project_identity.add_subparsers(
        dest="project_identity_command", required=True, parser_class=JsonArgumentParser
    )
    identity_migrate = identity_commands.add_parser("migrate")
    identity_migrate.add_argument("path", nargs="?", default=None)
    identity_migrate.add_argument("--project", default=None)
    identity_migrate.add_argument("--from-project-id", required=True)
    identity_migrate.add_argument("--apply", action="store_true")
    identity_migrate.add_argument("--acknowledge", action="store_true")
    identity_migrate.add_argument("--expected-plan-identity")
    project_retained_scope = project_commands.add_parser(
        "retained-scope", help="review and refresh retained source membership"
    )
    project_retained_scope.set_defaults(_execution_policy=NO_PERF_SPAN_POLICY)
    retained_scope_commands = project_retained_scope.add_subparsers(
        dest="retained_scope_command", required=True, parser_class=JsonArgumentParser
    )
    scope_refresh = retained_scope_commands.add_parser("refresh")
    scope_refresh.add_argument("path", nargs="?", default=None)
    scope_refresh.add_argument("--project", default=None)
    scope_refresh.add_argument("--apply", action="store_true")
    scope_refresh.add_argument("--acknowledge", action="store_true")
    scope_refresh.add_argument("--expected-plan-identity")
    scope_refresh.add_argument(
        "--run-component-baselines",
        action="store_true",
        help="execute stale refined Component harnesses in disposable source copies",
    )
    retained_inputs = project_commands.add_parser(
        "retained-inputs", help="author a reviewed retained-project input manifest"
    )
    retained_inputs.add_argument("source", help="retained source root")
    retained_inputs.add_argument(
        "--root", nargs=2, action="append", required=True, metavar=("PATH", "ROLE")
    )
    for bound in ("max-entries", "max-file-bytes", "max-total-bytes"):
        retained_inputs.add_argument("--" + bound, type=int, required=True)
    retained_inputs.add_argument("--allow-internal-symlinks", action="store_true")
    retained_inputs.add_argument(
        "--tree-policy", choices=("faithful", "case-sensitive")
    )
    retained_inputs.add_argument(
        "--executable", action="append", default=[], metavar="PATH"
    )
    retained_inputs.add_argument("--prior", metavar="CHECKPOINT")
    retained_inputs.add_argument("--expected-prior-identity", metavar="SHA256")
    retained_inputs.add_argument("--output", required=True, metavar="NEW_CHECKPOINT")
    project_retained_harness = project_commands.add_parser(
        "retained-harness",
        help="review and replace an unqualified converted harness",
    )
    retained_harness_commands = project_retained_harness.add_subparsers(
        dest="retained_harness_command",
        required=True,
        parser_class=JsonArgumentParser,
    )
    harness_readmit = retained_harness_commands.add_parser("readmit")
    harness_readmit.add_argument("path", nargs="?", default=None)
    harness_readmit.add_argument("--project", default=None)
    harness_readmit.add_argument("--apply", action="store_true")
    harness_readmit.add_argument("--acknowledge", action="store_true")
    harness_readmit.add_argument(
        "--allow-host-execution",
        action="store_true",
        help="authorize host execution when applying reviewed command renewal",
    )
    harness_readmit.add_argument("--expected-plan-identity")
    harness_readmit.add_argument("--worker-id", default="local")
    harness_readmit.add_argument("--worker-config")
    harness_readmit.add_argument("--timeout-seconds", type=int, default=1800)
    harness_readmit.add_argument(
        "--retain-stage",
        action="append",
        default=[],
        metavar="STAGE_ID",
        help=(
            "retain one exact stage from the current admitted inventory when fresh "
            "inspection does not rediscover it; repeat for multiple stages"
        ),
    )
    harness_readmit.add_argument(
        "--command-selection",
        metavar="FILE",
        help=(
            "versioned JSON selection "
            "(literate-ai/retained-command-renewal-selection@1) "
            "renewing explicit retained commands after adoption (ADR 0070)"
        ),
    )
    harness_readmit.add_argument(
        "--renew-command",
        action="append",
        default=[],
        metavar="PHASE=COMMAND",
        help=(
            "renew one explicit retained command (build, test, run, package, or ci) "
            "through reviewed v2 readmission; repeat for multiple phases"
        ),
    )
    relocate_impl = project_commands.add_parser(
        "relocate-implementation",
        help="review, apply, or recover retained implementation relocation",
    )
    relocate_impl.set_defaults(_execution_policy=NO_PERF_SPAN_POLICY)
    relocate_impl.add_argument(
        "new_dir",
        nargs="?",
        default=None,
        metavar="NEW_DIR",
        help="target repository-relative implementation directory (or '.' for root)",
    )
    relocate_impl.add_argument(
        "--implementation-directory",
        default=None,
        metavar="DIR",
        help="target repository-relative implementation directory (or '.' for root)",
    )
    relocate_impl.add_argument(
        "--wrapper-component",
        default=None,
        metavar="COMPONENT_DIR",
        help="target repository-relative wrapper Component directory",
    )
    relocate_impl.add_argument("--project", default=".")
    relocate_impl.add_argument("--apply", action="store_true")
    relocate_impl.add_argument("--acknowledge", action="store_true")
    relocate_impl.add_argument("--allow-host-execution", action="store_true")
    relocate_impl.add_argument(
        "--expected-plan-identity",
        "--expect-plan",
        dest="expected_plan_identity",
        default=None,
    )
    relocate_impl.add_argument(
        "--recover",
        action="store_true",
        help="explicitly recover a crash-retained relocation reservation",
    )
    retained_cargo = project_commands.add_parser(
        "retained-cargo", help="check or provision a reviewed retained Cargo package"
    )
    retained_cargo.set_defaults(_execution_policy=SCOPED_ORCHESTRATION_POLICY)
    retained_cargo_commands = retained_cargo.add_subparsers(
        dest="retained_cargo_command", required=True, parser_class=JsonArgumentParser
    )
    for operation in ("check", "materialize", "admit"):
        retained = retained_cargo_commands.add_parser(operation)
        retained.add_argument("--project", default=".")
        for option in (
            "binding",
            "plan",
            "gates",
            "reviewed-binding",
            "reviewed-gates",
            "provider-project",
            "provider-component",
            "provider-profile",
            "provider-id",
            "store-id",
        ):
            retained.add_argument("--" + option, required=True)
        for option in ("binding-size", "gate-size"):
            retained.add_argument("--" + option, type=int, required=True)
        retained.add_argument("--target", default="host")
        retained.add_argument("--model")
        retained.add_argument(
            "--provider-flavor",
            action="append",
            default=[],
            help="explicit Flavor selector for authored provider selection",
        )
        archive_source = retained.add_mutually_exclusive_group(required=True)
        archive_source.add_argument("--archive")
        archive_source.add_argument(
            "--archive-https", help="explicit HTTPS evidence CAS base URL"
        )
        retained.add_argument(
            "--archive-token-env",
            help="environment variable containing the HTTPS bearer token",
        )
        retained.add_argument("--offline", action="store_true")
        if operation == "admit":
            for option in (
                "tests",
                "reviewed-tests",
                "retirement",
                "reviewed-retirement",
            ):
                retained.add_argument("--" + option, required=True)
            for option in ("tests-size", "retirement-size"):
                retained.add_argument("--" + option, type=int, required=True)
            retained.add_argument("--allow-host-execution", action="store_true")
            retained.add_argument(
                "--acknowledge-source-retirement", action="store_true"
            )
            retained.add_argument("--timeout-seconds", type=int, default=900)
            retained.add_argument(
                "--registry-source",
                action="append",
                default=[],
                metavar="NAME=URL",
                help="reviewed Cargo sparse/alternate registry source for v2",
            )
            retained.add_argument(
                "--exclusion-permissions",
                help="reviewed JSON exclusion authority for v2 excluded targets",
            )
            retained.add_argument("--reviewed-exclusion-permissions")
            retained.add_argument("--exclusion-permissions-size", type=int)
        else:
            retained.add_argument(
                "--tests",
                help="reviewed v2 test inventory path (required for v2 bindings)",
            )
            retained.add_argument("--reviewed-tests")
            retained.add_argument("--tests-size", type=int)
    retained_python = project_commands.add_parser(
        "retained-python",
        help="check, materialize, admit, or retire a retained Python library bridge",
    )
    retained_python.set_defaults(_execution_policy=SCOPED_ORCHESTRATION_POLICY)
    retained_python_commands = retained_python.add_subparsers(
        dest="retained_python_command", required=True, parser_class=JsonArgumentParser
    )
    for operation in ("check", "materialize", "admit", "retire"):
        py_cmd = retained_python_commands.add_parser(operation)
        py_cmd.add_argument("--project", default=".")
        py_cmd.add_argument("--binding")
        py_cmd.add_argument("--plan")
        py_archive_source = py_cmd.add_mutually_exclusive_group(required=False)
        py_archive_source.add_argument("--archive")
        py_archive_source.add_argument(
            "--archive-https", help="explicit HTTPS evidence CAS base URL"
        )
        py_cmd.add_argument(
            "--archive-token-env",
            help="environment variable containing the HTTPS bearer token",
        )
        py_cmd.add_argument("--offline", action="store_true")
        if operation == "materialize":
            py_cmd.add_argument("--destination", required=True)
        elif operation == "admit":
            py_cmd.add_argument("--prospective", action="store_true")
            py_cmd.add_argument("--allow-host-execution", action="store_true")
            py_cmd.add_argument("--acknowledge-source-retirement", action="store_true")
            py_cmd.add_argument("--delta-blobs-dir")
            py_cmd.add_argument("--source-retirement-identity")
            py_cmd.add_argument("--receipt-out")
            py_cmd.add_argument("--python")
            py_cmd.add_argument("--timeout-seconds", type=int, default=120)
        elif operation == "retire":
            py_cmd.add_argument("--retirement", required=True)
            py_cmd.add_argument("--prospective-receipt", required=True)
            py_cmd.add_argument("--acknowledge-source-retirement", action="store_true")
            py_cmd.add_argument("--delta-blobs-dir")
            py_cmd.add_argument("--persist-binding", action="store_true")
    project_receipt = project_commands.add_parser("test-receipt")
    project_receipt_commands = project_receipt.add_subparsers(
        dest="test_receipt_command",
        required=True,
        parser_class=JsonArgumentParser,
    )
    for evidence_command in (
        "verify-evidence",
        "publish-evidence",
        "require-current-evidence",
    ):
        receipt_evidence = project_receipt_commands.add_parser(evidence_command)
        receipt_evidence.set_defaults(_execution_policy=SCOPED_ORCHESTRATION_POLICY)
        receipt_evidence.add_argument("plan")
        receipt_evidence.add_argument("--project", default=".")
        receipt_evidence.add_argument("--policy", required=True)
        receipt_evidence.add_argument("--revocations", required=True)
        if evidence_command == "publish-evidence":
            receipt_evidence.add_argument("--retention", action="append", required=True)
            receipt_evidence.add_argument("--bundle-store", required=True)
        elif evidence_command == "require-current-evidence":
            receipt_evidence.add_argument("--bundle-store", required=True)
        else:
            evidence_roots = receipt_evidence.add_mutually_exclusive_group(
                required=True
            )
            evidence_roots.add_argument("--retention", action="append")
            evidence_roots.add_argument("--current-map")
            receipt_evidence.add_argument("--bundle-store")
        for store_option in ("--store", "--monorepo-store", "--https-store"):
            receipt_evidence.add_argument(
                store_option, action="append", default=[], metavar="ID=LOCATION"
            )
    for receipt_command in ("update", "check"):
        receipt_parser = project_receipt_commands.add_parser(receipt_command)
        receipt_parser.add_argument("candidate")
        receipt_parser.add_argument("--project", default=".")
    receipt_retained = project_receipt_commands.add_parser(
        "run-retained",
        help="run a qualified retained harness and emit a finalized candidate",
    )
    receipt_retained.add_argument("candidate")
    receipt_retained.add_argument("--project", default=".")
    receipt_retained.add_argument("--evidence")
    receipt_retained.add_argument("--worker-id", default="local")
    receipt_retained.add_argument(
        "--worker-config",
        help=(
            "private worker catalog for a non-local --worker-id "
            "(default: LITAI_WORKER_CONFIG or the user configuration root)"
        ),
    )
    receipt_retained.add_argument("--timeout-seconds", type=int, default=1800)
    receipt_retained.add_argument("--known-failure-report")
    receipt_retained.add_argument(
        "--harness-workspace-link",
        action="append",
        default=[],
        metavar="DESTINATION=SOURCE",
        help=(
            "project an external sibling directory beside the disposable retained "
            "implementation; repeat exactly the destinations qualified at conversion"
        ),
    )
    receipt_promote = project_receipt_commands.add_parser(
        "promote-retained",
        help=(
            "re-verify an admitted retained-project run against the project's "
            "receipt policy and emit a finalized candidate for 'update'"
        ),
    )
    receipt_promote.set_defaults(_execution_policy=SCOPED_ORCHESTRATION_POLICY)
    receipt_promote.add_argument(
        "candidate",
        help="new external file; POSIX parent must be operator-owned with no "
        "group/world write permission",
    )
    receipt_promote.add_argument("--project", default=".")
    receipt_promote.add_argument("--retained-project", required=True)
    receipt_promote.add_argument("--retained-project-profile", required=True)
    receipt_promote.add_argument("--custody-root", required=True)
    receipt_promote.add_argument("--retained-receipt", required=True)
    receipt_promote.add_argument(
        "--promotion-evidence",
        required=True,
        help="exact complete evidence root captured by the original authorized runtime",
    )
    add_promotion_budget_arguments(receipt_promote)
    receipt_promote.add_argument("--plan", help="expected current plan identity")
    receipt_promote.add_argument("--target", default="host")
    receipt_promote.add_argument("--dry-run", action="store_true")
    add_execution_worker_arguments(receipt_promote)
    receipt_current = project_receipt_commands.add_parser("require-current")
    receipt_current.add_argument("--project", default=".")
    project_test_checkpoint = project_commands.add_parser(
        "test-checkpoint",
        help="annotate, inspect, revalidate, clear, or import known test failures",
    )
    test_checkpoint_commands = project_test_checkpoint.add_subparsers(
        dest="test_checkpoint_command",
        required=True,
        parser_class=JsonArgumentParser,
    )
    for checkpoint_operation in (
        "inspect",
        "annotate",
        "revalidate",
        "clear",
        "import",
    ):
        checkpoint_parser = test_checkpoint_commands.add_parser(checkpoint_operation)
        checkpoint_parser.add_argument("--project", default=".")
        checkpoint_parser.add_argument("--state", required=True)
        checkpoint_parser.add_argument("--suite", default="python-unittest")
        if checkpoint_operation in {"annotate", "revalidate", "clear"}:
            checkpoint_parser.add_argument("--pin", required=True)
            checkpoint_parser.add_argument("--test-key", required=True)
        if checkpoint_operation == "annotate":
            checkpoint_parser.add_argument(
                "--cause",
                required=True,
                choices=tuple(item.value for item in KnownTestFailureCause),
            )
            context = checkpoint_parser.add_mutually_exclusive_group(required=True)
            context.add_argument("--context-identity")
            context.add_argument("--universal-authority")
            checkpoint_parser.add_argument("--failure-identity", required=True)
            checkpoint_parser.add_argument("--evidence-run-identity", required=True)
            checkpoint_parser.add_argument("--evidence-node-id", required=True)
            checkpoint_parser.add_argument("--reason", required=True)
            checkpoint_parser.add_argument("--expires-at")
            checkpoint_parser.add_argument("--tracker")
        if checkpoint_operation == "import":
            checkpoint_parser.add_argument("report")
            checkpoint_parser.add_argument("--release-evidence", action="store_true")



__all__ = ["add_project_parser"]
