# ADR 0085: Bounded Release Trains, Scope Freezes, Opt-In Collateral, and Cryptographic Patch-ID Reuse

- Status: Accepted — directing user Jordan Hubbard explicitly approved ADR 0085 for 1.5.0 on 2026-12-10
- Date: 2026-12-10
- Decision owners: directing user and literate-ai maintainers
- Release target: 1.5.0
- Roadmap: RELEASE-SCOPE-001 in `docs/roadmap/active-work.md`
- Governance: [ADR 0006](0006-significant-feature-request-governance.md)

## Context

Measured release history from `git tag`, `CHANGELOG.md`, and
`docs/roadmap/release-goals.json` ([pstack comparison assessment](../architecture/pstack-comparison-assessment.md))
demonstrates an unbounded monolithic release-scope ratchet:

1. Every fast post-1.0 release (`v1.2.0` at 7 days with 2 large deferrals; `v1.3.1` at
   4 days with 8 deferrals and a Windows waiver) achieved bounded cycle time only by
   explicitly capping scope.
2. `1.4.0` began with 8 deferred items, then swept 51 open issues, mid-flight arrivals,
   and 16 ADRs (`0052`–`0074`) into a single blocking manifest of 82 mandatory goals in
   `docs/roadmap/release-goals.json`, reaching 44+ days open while 98 additional issues
   queued on `1.5.0`.
3. `literate.release.json` (`literate-ai/release-policy@2`) currently marks heavy
   presentation/narrative collateral (`literate-ai-manager-overview` `.pptx`/`.docx`
   plus Google Workspace publication) as unconditionally required for every `minor` and
   `major` cut (`"required_for": ["minor", "major"]`), coupling code-focused minor
   releases to full slide/document regeneration and external publication.
4. Clean rebases of already-qualified candidate branches currently force complete
   re-execution of unchanged qualification lanes even when the logical patch, built
   artifacts, and base dependency/toolchain closures did not change, amplifying CI wait
   time and rebase churn (`src/literate_ai/project_releases.py` already uses
   `git cherry` patch-id equivalence for backport verification, but qualification lane
   planning does not yet have cryptographic patch-equivalence reuse).

## Decision

Extend the release policy and qualification planner for `1.5.0` with five bounded
release-train controls while preserving immutable release custody and fail-closed gates:

1. **Release-train scope freezes and blocking-goal WIP caps:**
   - Extend `literate.release.json` (versioned schema evolution or explicitly validated
     optional `release_train` section) with:
     - `max_blocking_goals`: an explicit upper bound on active non-deferred blocking
       goals in `docs/roadmap/release-goals.json[<version>]` per minor cut (recommended
       default `<= 15` blocking goals for minor releases, aligned with the `<= 14`
       calendar-day active engineering/qualification target).
     - `scope_freeze`: once a release line (`release/<major>.<minor>.x`) is opened or
       its manifest is frozen, `litai release contributions sweep --require-ready` and
       `litai release plan` refuse unapproved mid-cycle additions to the active release
       manifest unless accompanied by an explicit directing-user scope-override record
       (consistent with [ADR 0006](0006-significant-feature-request-governance.md)).
   - **Default next-release routing:** Non-P0 issues and feature PRs opened after a
     release train freezes route by default to the next minor milestone (`N+1`) rather
     than being swept into the active release. Only P0 regressions, security defects,
     or explicitly approved overrides enter the frozen release line.

2. **Opt-in collateral cadence for non-major releases:**
   - Decouple heavy presentation/narrative/media deliverables (`collateral[]` in
     `literate.release.json`) from unconditionally blocking every code-focused minor
     cut by supporting explicit cadence policy (`required_for` plus opt-in release
     override, defaulting heavy collateral to `["major"]` unless a minor release
     explicitly opts in because user-facing narrative changed).
   - Whenever collateral is required or explicitly opted in for a cut, all existing
     local verification report, source-revision ancestry, member hash, and export-back
     publication checks remain fail-closed without relaxation.

3. **Cryptographic `git patch-id` + artifact-digest + base-dependency lane reuse:**
   - Allow release qualification planning to carry an unchanged verified lane verdict
     across a clean rebase **only** when all four cryptographic invariants hold:
     1. Normalized `git patch-id --stable` of the candidate commit range matches the
        previously verified candidate;
     2. Built artifact digest (wheel, plugin bundle, or qualified component artifact
        SHA-256) matches byte-for-byte;
     3. Base-dependency closure — touched input paths, direct callers/dependents,
        dependency lockfiles, toolchain closure identity, and lifecycle driver/test
        runner TCB pins — is unchanged between the prior base commit and the rebased
        base commit;
     4. Qualification lane definition, security-gate policy, and required test-receipt
        tier are unchanged and the prior verdict is recorded and non-expired.
   - Any code diff, dependency bump, caller modification, toolchain drift, TCB pin
     change, or missing/ambiguous base-closure evidence **fails closed** and forces
     fresh qualification of every affected lane. Reuse never weakens Tier 3
     release-line requirements or skips security/SBOM attestation.

4. **Pre-existing base failure vs. candidate-introduced regression separation:**
   - Update `skills/agent/release-project/SKILL.md` and release contribution/CI sweeps
     to classify failing checks into `candidate_introduced` vs. `pre_existing_on_base`
     (bound to the exact base SHA and failing check identity) so candidate PRs are not
     misattributed for unrelated base failures.
   - Release publication (`litai release check` / `litai release publish`) continues to
     fail closed on any unresolved failure on the release line itself; classification
     aids triage and non-regression PR feedback without waiving release-line health.

5. **Parallel next-release branch protocol:**
   - Formalize parallel development of release `N+1` while release `N` converges on
     `release/<N>.x`:
     - `docs/roadmap/release-goals.json` validates `"1.4.0"` and `"1.5.0"`
       independently; open `N+1` items never block `N` readiness or publication.
     - Parallel `N+1` branches do not pre-bump `version_mirrors` while targeting `N`
       merges; `litai release advance` or the dedicated `N+1` integration line owns the
       version transition cleanly after `release/<N>.x` is cut.

6. **Governance and cutover boundary (ADR 0006):**
   - Explicitly **Accepted** on `2026-12-10` by directing user Jordan Hubbard for
     `1.5.0`, authorizing the release-policy schema extension (`release_train`,
     opt-in collateral cadence), cryptographic `git patch-id` qualification lane
     reuse, pre-existing vs. candidate check triage, and `release-project` skill
     cutover.

## Consequences

- **Positive:** Prevents minor releases from accumulating unbounded blocking scope,
  eliminates redundant full-lane re-runs across clean rebases, and lets code-focused
  minor releases ship on predictable cadence without unnecessary media regeneration.
- **Positive:** Parallel next-release work (`1.5.0`) can proceed cleanly alongside
  `1.4.0` convergence without cross-contaminating `release-goals.json` or version
  mirrors.
- **Trade-off / risk:** Patch-equivalence reuse could mask semantic merge conflicts if
  base-dependency closure were under-specified; failing closed whenever callers,
  lockfiles, toolchains, or built artifact digests differ bounds this risk strictly.
- **Verification obligation after acceptance:** Before closing `RELEASE-SCOPE-001`,
  prove via negative and positive controls that patch-id/artifact reuse rejects
  modified code, changed dependencies, changed callers, and changed toolchains while
  carrying unchanged verdicts across clean rebases, and verify dry-run/live release
  plans enforce scope-freeze and WIP-cap checks while preserving parallel `1.4.0` /
  `1.5.0` isolation.
