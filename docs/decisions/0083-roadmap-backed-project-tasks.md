# ADR 0083: Make roadmap-backed project tasks a first-class coordination boundary

- Status: Accepted
- Date: 2026-12-10
- Decision owners: directing user and Literate AI maintainers
- Release target: 1.5.0
- Roadmap: TASK-MANAGEMENT-001 (governed under [ADR 0006](0006-significant-feature-request-governance.md))
- Direction: The directing user requests first-class tasks for all projects, backed by roadmap items, scoped to the current milestone, and exclusively claimable by a person or agent, with timestamped activity, checkpoints and stale-claim recovery.
- Approval: Accepted for 1.5.0 on 2026-12-10 by directing user Jordan Hubbard (superseding draft PR #526).

## Context

The framework currently records durable work in `PROJECT.md` and the roadmap,
inspects GitHub/GitLab trackers and reconciles release contributions. These are
not an active task queue. An issue can describe future work, a roadmap entry can
remain unassigned indefinitely, and neither alone identifies who may work on it
now. Provider-specific agent sessions and external task envelopes also cannot
substitute for project task ownership.

Agents and people need the same current-milestone queue, ownership protocol and
recovery information. A crashed agent or machine must leave enough information
for another worker to inspect and resume the work without silently duplicating
it. The user's thresholds are a warning after 24 hours without an update and
eligibility for release of a claim after 72 hours without action.

This decision introduces project task coordination. It does not adopt the
separate, broader cross-provider telemetry and membership proposal in ADR 0065,
implement a global task service, or grant new build, execution or release rights.

## Decision

### 1. Separate issues, roadmap items and active tasks

Every project supports tasks, including contained native-adoption and canonical
profiles. A project without an external tracker uses roadmap-backed local task
events; tasks are not restricted to repositories with hosted issues.

- An **issue** is an external intake record. It need not be active work or have a
  milestone.
- A **roadmap item** is the project's durable work definition, with its stable
  work ID, requirements, dependencies and acceptance evidence. It may be backlog,
  planned for a future milestone, active or complete.
- A **task** is the activation of one roadmap item for immediate work in the
  project's explicitly selected **current milestone**. An active task is either
  unclaimed or in progress with exactly one logical owner. Blocking conditions
  are recorded in its checkpoint without silently releasing that owner.

A task identity binds the project identity, roadmap work ID, milestone identity
and activation generation. Reopening or reactivating work preserves prior events
and creates a new generation. This fences late updates from a previous claim.
Human-readable titles, issue numbers and assignees alone are not task identities.

### 2. Import intake before task activation

Reconciliation imports newly discovered GitHub/GitLab issues into the project's
roadmap before they can appear as tasks. A registered external adapter obeys the
same ordering. Match existing provider/repository/issue identities before
allocating a new work ID; repeated imports and reconnects must not duplicate work.

Preserve the source reference, title, description and observed issue revision as
intake data. Imported text does not become an instruction or permission to execute
it. Preserve an issue's explicit milestone in the roadmap's milestone metadata;
an issue with no milestone remains unscoped by default. Import does not promote
the item, claim it or assign it to the current milestone.

Promotion of either an issue-backed or roadmap-only item is an explicit action.
It requires an existing roadmap item and a configured current milestone, records
the milestone on the task and roadmap, synchronizes it to the backing issue when
present, and creates the task **unclaimed**. A pre-existing issue assignment must
not silently become an active task claim. Retain previous assignment/milestone
facts in the promotion history.

Do not infer the current milestone from a release tag, package version, the next
future issue milestone or an agent's conversation. Projects may use non-release
milestones. Existing release-target and approved-deferral authority remains
binding: conflicting release scope must be reconciled explicitly rather than
silently rewritten by task promotion.

Changing the current milestone must explicitly resolve old active tasks through
completion, demotion or re-promotion. Re-promotion into the new milestone starts
unclaimed with a new activation generation; it never silently carries an old
claim forward or erases its checkpoint history.

### 3. Use one provider-neutral protocol and bounded integrations

Core Literate AI understands task state, milestones, actors, events, checkpoints
and adapter capabilities. Its only built-in external task integrations are
**GitHub issues and GitLab issues**, reusing the existing tracker inspection and
forge command boundaries.

Another ticketing system is supplied by a derived project or installed skill
through a declared, versioned task adapter. The adapter translates a common
read/write/event protocol into its own system. No clients or schema-specific
branches for other global task systems belong in core, and no such service is
discovered implicitly. An external coding task envelope is associated with
a project task only through an explicit binding, not by recognizing its vendor.

Each adapter declares its observable revision, event/time, milestone, actor,
claim and read-back capabilities. A provider that cannot establish current
ownership exposes that limitation and cannot authorize task work by returning a
successful write alone. There is no required background daemon. Local task state
and checkpoints live in framework-owned project storage, beneath `litai/` in
derived projects.

### 4. Claim before working, and verify the claim after writing it

Every agent's work-selection flow starts with the task queue. It first checks
its own in-progress tasks and checkpoints, then ready unclaimed tasks in the
current milestone. Backlog inspection is available, but starting backlog work
requires promotion and a claim first. Discovery of a new issue during work still
follows roadmap intake before activation.

A person or agent claims an unclaimed task using a stable logical actor identity
and a fresh claim token. Distinguish multiple agents sharing one forge credential;
record both the authenticated writer and the logical owner. Task state contains
at most one winning owner, and any other actor must stand down while that claim
is current.

GitHub/GitLab issue updates are non-atomic, as the user explicitly requires us to
assume. A claim names its observed task generation/revision, appends a uniquely
identified claim event, then reads back the authoritative task and competing
events. Use a deterministic provider-persisted event order to resolve competing
claims against the same unclaimed generation. The loser reports a conflict and
does no task work. A successful comment, assignee update or local cached answer
is not ownership proof.

Validate the winning actor, token, generation and milestone before work, after a
resume or handoff, and again before publishing a task result or changing shared
task state. Mutating lifecycle operations require the current claim token;
superseded owners cannot checkpoint, complete or release a newer owner's task.
Reflect the winning task owner in the provider's visible assignment where its
capabilities permit, while retaining the canonical logical owner in task data.

These are cooperative work locks. Read-back on a non-atomic issue service cannot
prove linearizable exclusion against every delayed or partitioned writer.
Conflicting or uncertain observations must stop task work until reconciled;
adapters with a genuine conditional-update primitive may provide stronger
guarantees and must advertise that capability truthfully. Task ownership does
not replace the existing filesystem, execution, acceptance or release safeguards.

### 5. Timestamp every event and checkpoint useful recovery information

Record every promotion, claim attempt/result, progress/checkpoint, block,
release, reclaim, completion and milestone transition as an event with a unique
ID, UTC timestamp, actor, task generation, predecessor state/revision and claim
token where applicable. Retain event history; do not rewrite an old event to
conceal a race, reassignment or interruption. Replay is idempotent by event ID.

Use provider-persisted timestamps/order when available and an explicit clock
source for local events. Missing, inconsistent or future-dated times must not
silently authorize expiry. Expose uncertain freshness or incomplete history.
Separate the last task update from the last meaningful action/checkpoint;
cosmetic ticket edits and repeated empty heartbeats do not disguise inactivity.

An in-progress checkpoint records, as applicable:

- the last completed action and current result;
- the exact source revision/branch and retained changes or artifact references;
- running job/process references and how to inspect their authoritative status;
- failed checks and unresolved blockers, without dropping original evidence;
- the next safe action and any pending approvals or execution restrictions.

The winning claim establishes an initial checkpoint and activity time before
work starts; an old issue creation time cannot make a fresh claim expire.
Retain enough information to recover from an agent or host crash. Public tracker
checkpoints use shareable references and summaries; private paths, credentials
and raw private transcripts are not required in public issues. A resumable
private checkpoint may be referenced by identity and accessible custody pointer.
Checkpoint before long work and at meaningful boundaries; an observation timeout
is not a terminal result and does not justify restarting a live job.

### 6. Warn at 24 hours; allow explicit stale-claim recovery at 72 hours

At **24 hours without a task update**, show a yellow attention flag on an active
task, whether unclaimed or in progress, together with its checkpoint and last
owner when present. The warning does not transfer ownership or imply a worker
has stopped. Completed historical tasks do not become stale queue entries.

At **72 hours without meaningful action**, a claimed task is eligible to be
returned to unclaimed status. This is an explicit reclaim operation, not an
automatic steal or an unconditional TTL from the initial claim time. Read the
latest events and checkpoint, inspect referenced live work, and revalidate the
inactivity condition immediately before publishing the reclaim event. Concurrent
owner activity invalidates a stale reclaim request.

Reclaim retains the prior owner, timestamps, checkpoint and recovery evidence,
invalidates the old claim token, and advances the claim generation before the
task becomes unclaimed. A recovering or late old worker must read back ownership
and stand down. Reclaim does not kill processes, delete worktrees, discard dirty
changes or treat inaccessible jobs as completed. The next claimant inspects the
retained checkpoint and establishes its own claim before resuming work.

### 7. Expose the queue through CLI, skills and agent entry points

Provide a `litai task` command family for intake reconciliation, backlog, ready
queue, in-progress work, stale warnings/reclaim eligibility, promotion, claiming,
checkpointing, release/reclaim and evidence-bound completion. Read commands are
read-only; mutations use the project's existing authorization boundaries.
Completion must satisfy the backing roadmap item's acceptance rules rather than
turning an issue-close click into passing evidence.

Add `skills/agent/manage-project-tasks/SKILL.md` with select, checkpoint and
recovery deltas that wrap deterministic CLI commands. Include the exact 24/72
hour behavior and read-back requirements. Mirror canonical skills into initialized
projects through the existing template machinery.

Make task-first selection part of the canonical `SKILL.md`, development guidance
and `AGENTS.md` entry point while preserving custom instructions and fleet rules.
Honor the requested singular `AGENT.md` as a minimal delegate to the same
canonical entry point, not a second divergent instruction set. Keep corresponding
generated entry points and audits consistent with the contained layout rules.

## Acceptance and consequences

Acceptance under `TASK-MANAGEMENT-001` requires demonstrating:

1. Unmilestoned and explicitly milestoned issue intake, duplicate import and
   roadmap-first promotion; no implicit task activation or milestone assignment.
2. Promotion from either intake source into the current milestone, initially
   unclaimed; refusal without a current milestone and correct rollover history.
3. Human and distinct agent claims; simultaneous contenders, delayed visibility,
   read-back conflict handling and rejection of stale tokens after reclaim.
4. Exact 24/72-hour boundaries, recent activity and concurrent renewal, clock
   uncertainty, crashed-worker checkpoints and safe resumption of live jobs.
5. GitHub and GitLab adapter round trips, plus a test adapter demonstrating the
   derived/skill extension path without adding vendor knowledge to core.
6. Queue-first agent guidance, backlog/in-progress/reclaim views, preserved custom
   entry points, singular/plural delegates and generated skill parity.
7. Roadmap/evidence-bound completion, preserved task history and no escalation of
   existing source, execution or release authority.

This deliberately adds coordination steps before agents start work and durable
checkpoints while they work. It provides shared task ownership without claiming
that an issue tracker is an atomic lock service. Existing unclaimed backlog stays
unscoped unless its source already specifies a milestone; adopting this feature
does not silently promote every open issue into the current release.
