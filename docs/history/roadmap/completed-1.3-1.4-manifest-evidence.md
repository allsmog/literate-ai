# Completed 1.3.1, 1.4.0, and 1.5.0 manifest roadmap evidence

- **Status:** historical
- **Owning queue item:** [SUBTRACT-HYGIENE-001](../../roadmap/active-work.md#x-subtract-hygiene-001-compact-roadmap-and-projectmd-bloat-decompose-core-monoliths-and-simplify-custody-re-traversals)
- **Completion / archival evidence:** [1.5.0 velocity and pruning plan](../../roadmap/1.5-velocity-and-pruning.md)

Full implementation and evidence records archived from `docs/roadmap/active-work.md` under SUBTRACT-HYGIENE-001. Compact entries with IDs, anchors, release targets, and dependency edges remain in `active-work.md`.

## Archived items

### [x] TEST-CACHE-001 — Complete dependency-bound qualification reuse

- **Priority:** P0
- **Release target:** 1.4.0
- **Previous release targets:** 1.1.0; 0.8.0. Historical execution instructions are
  [preserved with their evidence](pinned-test-dispatch-before-sdlc.md).
- **Owner:** `test_checkpointing`, `pinned_test_dispatch`, existing receipt and
  qualified-release-file owners; SDLC-001 coordinates the current release.
- **Direction:** Reuse only decisions whose complete inputs and current trust are
  established. Existing repositories retain their native build and test semantics.
- **Current implementation:** Both gate and Python runners already consult the pin
  dispatch service. Framework pins cover TCB or documentation authority; Python
  pins also include selected test-source bytes. The prior description of both
  runners as solely name/file based was obsolete. The unresolved-authority fallback
  did still permit diagnostic reuse without a dependency identity; a controlled
  native fixture reproduced that narrower bug and the current branch fixes it.
- **Conclusion:** Keep exact source, pipeline, environment, artifact and current
  policy/trust admission. Repair progress is not release attestation. Share the
  selected wheel bytes across installed checks while executing those checks in
  their own environments. Do not replace the existing receipt/dispatch owners or
  silently retry assertion failures.
- **Detailed plan:** [Pinned test dispatch](../../roadmap/pinned-test-dispatch.md)
- **Depends on:** GRAPH-001, CACHE-007, REBUILD-RECEIPT-001
- **Implementation:**
  - [x] Gate and Python checkpoint runners consult `PinDispatchService`; this is
        existing source behavior, not a new implementation claim.
  - [x] Unknown dependency authority disables checkpoint and tested-tag reuse;
        real native and Python input-change fixtures rerun the broken check.
  - [x] Make preview, query and touch modes preserve repair progress and create no
        positive gate evidence; real Make controls include ordinary execution.
  - [x] Candidate wheel selection is immutable; later installations stage and
        verify the same bytes, source revision, version and embedded origin.
  - [x] Qualify the combined clean candidate through full source, installed and
        platform gates; development fixtures are not release evidence.
  - [x] Complete the detailed plan's closure-completeness, composed pipeline,
        receipt/provenance, concurrency and bounded infrastructure-retry acceptance.
  - [x] Measure development resume and fresh release runs separately, including
        duplicate builds, environment setup, runner use and unknown wall time.
- **Evidence:** Local custody fixtures and checkpoint controls are recorded in
  `verification/sdlc-development.json`; current installed qualification is pending.

### [x] ADOPT-CLI-001 — Make native adoption the primary existing-repository entry point

- **Priority:** P0 (existing repository adoption)
- **Release target:** 1.5.0
- **Previous release target:** 1.1.0; superseded under the directing user's current-release implementation delegation, ADR 0074.
- **Owner:** CLI compatibility surface, ORIGINAL-ADOPT-001 and PROJECT-LAYOUT-001
- **Direction:** Provide one obvious public entry point for adopting an existing repository.
- **Conclusion:** The earlier proposal to make `litai adopt` a synonym for relocating `init --convert` is obsolete. Reuse `onboard adopt` and original-source admission for a contained, in-place native bootstrap. Preserve explicit conversion as an optional compatible operation; do not add a second converter or deprecate working tooling merely to change vocabulary.
- **Depends on:** ORIGINAL-ADOPT-001, PROJECT-LAYOUT-001
- **Next action:** Keep the parent item open until `PROJECT-LAYOUT-001` closes and installed/cross-platform CI completes on the integrated branch.
- **Implementation:**
  - [x] Route the primary public adoption plan/apply path through native bootstrap and show every external integration file before acknowledgement (`src/literate_ai/cli/operator.py`, `src/literate_ai/cli/dispatch.py`, `src/literate_ai/adapters/native_project_removal.py`, `src/literate_ai/adapters/operator_status.py`).
  - [x] Preserve explicit legacy conversion and document its source-layout effects (`onboard adopt --profile convert` and `init --convert` remain compatible and surface `components/legacy-project-wrapper/implementation/` relocation in human output, JSON plans, CLI help, and user docs).
  - [x] Update maintained documentation and skills to distinguish native adoption from optional conversion (`README.md`, `docs/user/README.md`, `docs/user/getting-started.md`, `docs/user/configuration-and-cli.md`, `docs/user/current-features.md`, `docs/user/flavors-and-targets.md`, `docs/user/skills.md`, aligned with `SKILL.md`, `src/literate_ai/project_template/SKILL.md`, and `skills/agent/convert-project/SKILL.md`).
- **Evidence:**
  - [x] Public CLI pilots preserve native source, build, tests and CI locations and prove repeat, failure, upgrade and removal behavior (Linux host verified via `tests/e2e/test_adopt_cli_pilots.py` Rust/Cargo pilot plus `test_native_project_bootstrap.py`, `test_native_project_removal.py`, `test_native_template_update.py`, `test_native_bootstrap_publication.py`; installed-wheel and non-Linux hosted CI qualification remain separate).
  - [x] Legacy explicit conversion remains compatible; guidance and skill checks agree with actual defaults (verified via `tests/e2e/test_adopt_cli_pilots.py`, `tests/smoke/test_operator_adoption.py`, `tests/e2e/test_onboard_plan_readonly.py`, `tests/smoke/test_agent_skill_catalog.py`, and `tests/smoke/test_skill_routing_evaluation.py`).

<a id="x-tested-pin-plan-001-bind-durable-tested-pin-receipts-to-the-current-test-plan"></a>

### [x] WORKTREE-002 — Own project-scoped worktree placement and audited retirement

- **Design review:** [ADR 0046](../../decisions/0046-project-scoped-worktree-lifecycle.md), Accepted 2026-09-25.
- **Priority:** P1 (partial placement slice in 1.2; remaining migration contract deferred to 1.3)
- **Release target:** 1.5.0
- **GitHub issue:** [#7](https://github.com/jordanhubbard/literate-ai/issues/7) (migrated from NVIDIA-dev/literate-ai#483)
- **Owner:** project worktree placement, peer survey, and evidence-preserving retirement
- **Direction:** Define one discoverable in-repository worktree location and migrate legacy peer-directory worktrees without losing useful commits, untracked data, locks, sessions, submodule state, or qualification evidence.
- **Conclusion:** The completed 1.1 sibling-cleanup slice does not establish the complete reusable lifecycle contract. Add provider-neutral placement, exhaustive audit, resumable migration, and Git-aware removal while retaining fail-closed ambiguity handling.
- **Depends on:** none
- **Implementation:**
  - [x] Obtain explicit maintainer acceptance of ADR 0046 before implementing its placement, migration-journal, or removal design.
  - [x] Add bounded read-only registered/peer discovery with exact common-directory
        ownership, independent-repository and missing/contradictory registration
        classification, and concurrent-observation refusal. Discovery grants no
        retirement authority; complete audit and journal ownership remain required.
  - [x] Capture complete bounded working-file bytes by streaming identity, including
        ignored/untracked content, links and directories; retain raw index, refs,
        reflog and all-object inventory observations without running content filters.
        Bind repeated observations before exposing audit inputs. Activity,
        normalization and nested-repository checks remain explicit pending gates,
        never an empty or successful substitute for a complete audit.
  - [x] Retain immutable, collision-safe observation journals outside captured source
        and Git metadata; resume identical observations without overwriting prior
        evidence, and retain interruption/corruption/changed-input refusals.
  - [x] Define and enforce canonical project-scoped placement across CLI and initialized/inherited guidance.
  - [x] Audit legacy worktrees by common-directory identity, preserve or land useful state, and record each terminal disposition.
  - [x] Make migration resumable and prevent new peer-directory worktrees.
- **Evidence:**
  - [x] Portable tests cover dirty, staged, untracked, ignored, detached, locked, active, submodule, independent-clone, concurrent-change, failed-landing, failed-removal, and resumed migration cases.
  - [x] A reviewed migration report proves every removed worktree was revalidated and all useful state retained or landed.
- **Progress (2026-09-25):** The first placement slice now derives the canonical
  `.worktrees/` root from the absolute Git common directory and NUL-delimited
  registration, exposes it through `litai project worktree location`, and provides
  collision-safe atomic reservation for framework commands. Canonical and linked
  checkout, bare-repository, collision, and symlink-refusal tests pass, and both the
  packaged and source guidance use the public command. Legacy discovery, complete
  audit, resumable journals, reviewed disposition, and removal remain open.
  Issue #483 records the explicit 1.3 disposition; the read-only release audit found
  no legacy candidate eligible for removal without the missing retained journal and
  revalidation contract.

- **Current execution:** Issue #7 is included in the directing user's complete 1.4
  resolution request. Its historical 1.3 deferral above remains history, not a new
  deferral. Implementing read-only discovery first under accepted ADR 0046; do not
  remove or relocate any existing checkout as part of that observation. Explicit
  user placement overrides remain authoritative for this session's task worktrees.
- **Operation-input custody development:** The capture now retains bounded exact
  Git operation metadata and directory membership alongside existing index,
  ref and source observations. A retained real conflicted rebase at baseline
  `05943703` accepts changed todo bytes under the old incomplete capture; the
  reviewed implementation refuses the same challenge in that retained fixture.
  The existing nonblocking descriptor-checked reader binds raw descendant bytes
  and repeated directory membership. Nine new real-Git/refusal controls and all
  fifty worktree audit, journal, discovery and placement cases pass with no skips.
  Independent source review approved the exact implementation before supported
  driver/documentation records were renewed. The [development record](../../../verification/worktree-operation-input-development.json)
  binds source and control evidence. Operation wire uses the existing metadata
  budget; source payload accounting remains separate. This adds opaque input
  custody only: semantic operation, activity, object-retention and migration/
  disposition gates remain pending. Installed/full-regression and exact review/
  main qualification remain open; no operator checkout was moved or removed.
- **Discovery development evidence:** Twenty-three real-Git placement, discovery and
  orchestration checks pass with 21 subtests. Coverage includes independent and
  bare repositories, external/locked/detached registrations, dirty/staged/ignored
  bytes, missing/prunable targets, unregistered shared Git directories, contradictory
  ownership, link-like peers, peer/HEAD/metadata drift and finite entry/path/time
  bounds. An actual macOS command reports 32 external worktrees, three project
  worktrees and 79 independent repositories, without moving or pruning anything.
  Lint, formatting, layout, public-export and documentation checks pass. The
  lifecycle-driver TCB gate initially refused stale source. Independent reviewer
  `review_worktree_discovery` found three P2 defects: missing bidirectional
  administration ownership, swallowed custody-budget refusal and a FIFO open race.
  All three are repaired. The reviewer approved exact source `d7f3894f3` and
  independently passed 17 tests / 17 subtests before the TCB pin was recorded.
  Pointer reads reuse the shared nonblocking, descriptor-checked owner, and registry
  HEAD/branch fields are explicitly labelled as registration observations. Full
  audit, journal, disposition, removal and installed/native release qualification
  remain open.

- **Audit-input foundation (2026-11-01):** Internal capture streams regular-file
  identities, retains ignored/untracked bytes, link targets, directory membership,
  index, refs, reflog roots and all-object metadata, and requires matching repeated
  observations. Object enumeration deliberately avoids `git fsck`, which refreshes
  other worktrees' split-index timestamps. It does not claim reachability analysis
  or retain Git object bytes. Twenty-two real-Git capture/journal checks pass with
  11 subtests, including a peer split-index timestamp regression and canonical/peer
  source isolation. The private observation store retains immutable content-addressed
  inputs and chained events, atomically advances its head, resumes interrupted
  publication, and refuses stale owners, collisions, unsafe paths and quotas without
  evicting earlier evidence. Its location must be outside every registered checkout
  and shared Git directory. These are internal foundations: normalized working-tree
  equivalence, nested repository state, complete operation checks, retained objects,
  link topology, processes and supervisor mounts remain explicit pending gates.
  Every report and stored event denies completed-audit and retirement authority.
  Independent reviewer `review_worktree_discovery` approved the six-file snapshot
  (SHA-256 `bbf7057982eb3fee52ade2143cdd26286c7e1d0a195680b84998dca0a1ca0e2a`)
  after independently passing the same 22 tests / 11 subtests. Confirmed isolation,
  peer split-index timestamp and unsafe-path error findings were repaired before
  approval. The related placement, discovery, orchestration and driver regression
  group passes 27 tests / 25 subtests. The driver pin is recorded only after this
  independent review; it does not confer release qualification.
  Lint, formatting, layout, public-export and current driver/documentation-review
  gates pass; all 181 Mermaid diagrams render. `litai verify` passes authority
  but reports the configured lifecycle receipt stale, so overall release readiness
  is not claimed.
  Full audit, disposition, migration, removal and installed/native qualification
  remain unchecked; no checkout was moved or removed.
- **Lifecycle completion (2026-12-09):** Completed ADR 0046 project-scoped
  placement enforcement, semantic legacy worktree auditing, resumable
  append-only migration journaling, explicit reviewed disposition and
  external custody retention, pre-removal revalidation with strictly
  non-force `git worktree remove`, and redacted migration reporting across
  `src/literate_ai/adapters/project_worktrees.py`,
  `src/literate_ai/adapters/project_worktree_audit.py`,
  `src/literate_ai/adapters/project_worktree_migration.py`,
  `src/literate_ai/adapters/peer_work.py`, `src/literate_ai/project_releases.py`,
  `src/literate_ai/application/project_guidance.py`, `src/literate_ai/cli/project.py`,
  packaged templates/skills, and user documentation. Portable tests in
  `tests/smoke/test_worktree_migration.py` and `tests/smoke/test_project_worktrees.py`
  (65/65 worktree smoke tests plus peer-work, guidance, template-parity,
  release, and refresh suites) verify dirty, staged, untracked, ignored,
  detached, locked, active, submodule, independent-clone, concurrent-change,
  failed-landing, failed-removal, and resumed migration cases without content
  filters or forced removal. The reviewed redacted migration report is
  recorded at [verification/worktree-migration-report.json](../../../verification/worktree-migration-report.json).

### [x] ORIGINAL-ADOPT-001 — Bind original project authority without relocating source

- **Release target:** 1.4.0
- **GitHub issue:** [#22](https://github.com/jordanhubbard/literate-ai/issues/22)

- **Priority:** P0
- **Owner:** Original-source adoption contracts, project command and conversion authority store
- **Direction:** Preserve conventional native source trees while adopting explicit retained project authority through the framework.
- **Conclusion:** Add an independent original initial authority stage and read-only Git/project-bound plan with acknowledged apply. Preserve original files and hierarchy, forbid transitions into legacy conversion stages, and leave retained execution, SDK, receipt and release gates unchanged.
- **Depends on:** RETAINED-PROJECT-001
- **Implementation:**
  - [x] Define original initial authority semantics without changing existing wrapped/retained/drafted/qualified wire identities.
  - [x] Expose a reviewed in-place original-source plan/apply command over an already-authored canonical project; bind project authority and clean Git commit/tree without executing its build.
  - [x] Isolate disposable CLI telemetry outside original-adoption test projects while retaining complete source snapshots and refusal diagnostics.
- **Evidence:**
  - [x] Prove preserved source files, exact metadata-only writes, stale-plan refusal, collision/dirty/unsafe-root refusal and permanent refusal of regenerative conversion transitions.
  - [x] Run existing adoption and retained planning regression gates.
  - [x] Run full regression and native/installed renewal gates.
  - [x] Initialize an actual native source project only after authoring and validation.
  - [x] Reproduce the telemetry collision, pass the complete original-adoption module, and complete a fresh full gate and exact-head CI for the fixture repair.

**Partial evidence:** The managed Python gate passes all 22 adoption checks,
including nine real Git/worktree and public-command original-adoption checks.
All six current-lock/planning checks pass, including original-stage retained
planning with a distinct authority-bound identity and no execution admission.
Repository lint, format, layout and public-export checks pass. Ordinary rebuild
refuses the original stage and directs the operator to retained planning.
**Next action in progress:** full regression qualification before native
deployment; complete source-project coverage and native admission remain unfinished.

An actual original native source tree now has three validated, current locked
unit contracts and the explicit original authority projection. Applying its
reviewed Git/project-bound plan created only authority/evidence metadata and
preserved tracked source bytes. This demonstrates initial authoring/adoption;
complete tree ownership, native execution and per-unit pkg qualification remain
unfinished and are not inferred from those three locks.

The initial full regression stopped after 1,287 tests because the repository's
documentation authority marker had not been refreshed after these documentation
changes. Its managed review marker is now refreshed and project authority
validation passes. This failed run is retained separately; full renewal remains
required before native deployment.

The combined renewal then reached 1,470 tests and found the new public verb
missing from the CLI reference inventory. Both its inventory entry and usage
table are now documented; both CLI-help checks pass. The failed full log is
retained separately, and exact combined full renewal remains required.

The next full run reached 1,634 tests before fixture cleanup found a recreated
Git `objects/info/packs` file after its assertions passed. The original-adoption
fixture now uses the existing shared Git helper with automatic maintenance and
GC disabled. A real Git trace check enables repository auto-maintenance policy
and proves the fixture still starts no maintenance/GC child. All ten original
adoption checks pass; ordinary cleanup and source-integrity assertions remain
strict. This test-only repair changes no production execution policy. Full
renewal is still required; none of the interrupted runs is counted as passing.

The separate Windows-identity source renewal failed after 2,315 tests
(2,239 passed, one failure, 75 skipped): a deliberately refused public adoption
plan appended disposable performance telemetry inside the complete source snapshot.
The same refusal reproduces on integrated main before repair. Independent review
identified test diagnostic-output isolation as the owner; production adoption and
telemetry contracts stay unchanged. Preserve both failed runs. The fixture repair
must retain the whole-project byte comparison and verify refusal telemetry outside
that tree, then pass fresh module, full-suite and integration gates.

All 12 original-adoption checks now pass with diagnostic output explicitly
outside each test project. Complete project snapshots remain unchanged, and the
refused custom-skill plan still records a failed `cli.project.adopt-original`
span. Independent reviewer `review_pr239` approved the test isolation and exact
stage assertion. A fresh full gate and exact-head CI remain required; the earlier
failed and incomplete runs are not passing evidence.

### [x] INPUT-WALK-001 — Bound retained input ancestor traversal cost

**GitHub issue:** [#86](https://github.com/jordanhubbard/literate-ai/issues/86).

- **Release target:** 1.3.1
- **Priority:** P1
- **Owner:** Retained input filesystem adapter
- **Direction:** Reduce elapsed build orchestration without omitting source, hashing or currentness checks.
- **Conclusion:** A real 5266-member plan issued 716820 open calls; input verification consumed 9.023 of 12.040 profiled seconds. Reuse bounded anchored directory handles only within each verification, while checking current lineage on every access and preserving all file, inventory, symlink and replacement guards. GitHub issue: https://github.com/jordanhubbard/literate-ai/issues/86
- **Depends on:** Retained input custody and SBOM-SCALE-001
- **Implementation:**
  - [x] Add transaction-local bounded POSIX directory traversal with current-name checks, deterministic cleanup and unchanged unsupported-platform fallback.
  - [x] Extend the same bounded transaction-local traversal to discovery, snapshot input copying and private CAS validation. Preserve complete inventories, byte hashing, alias checks, current lineage before publication, cleanup and the unsupported/low-descriptor fallback. The installed source run exposed these remaining repeated ancestor walks; its installed implementation remains unchanged while this repair is developed.
- **Evidence:**
  - [x] Focused checks cover actual directory/root replacement, link substitution, permission revocation, added entries and changed bytes, descriptor bounds and cleanup, real low-descriptor fallback, and unchanged manifests. Twenty-four checks pass with one optional source-corpus skip on both the controller and a native source-level probe.
  - [x] Discovery/capture focused checks pass on Python 3.14 and 3.11: 26 passed, one optional source-corpus skip in 2.468 and 2.339 seconds. Real last-file parent replacement refuses before publication and removes temporary output. On a 5,141-member / 306,736,551-byte SDK corpus, a first controller comparison preserves manifest `sha256:90768a489e8cad42df4be7fcd4c7ef61ac11befbe4bccf7bcc6d2494eedcb8e2`: discovery 7.131112 versus 2.312534 seconds; capture 12.908503 versus 6.979871 seconds. This is an initial operation measurement, not whole-build performance. Native comparison, full regression and installed renewal remain required.
  - [x] The native source-level candidate passes all 27 input checks with no skips in 126.751 seconds, including every tracked member of source revision `d98e6c2da7571295bb3c70236afe637a987370e0`: 114,710 files, 9,887 directories and 138 symlinks. Source manifest identity `sha256:6bcececf720ac6a21c12e5ebf3f04eedbc2c22438bf04c28be1ae38ce770a406`; raw corpus report SHA-256 `ad4bd6c37cbfaf03805c27fd2ec226a9095ee4dd9359c37a471fd94cd8dcf223`. A balanced four-sample FreeBSD SDK comparison preserves the 5,141-member manifest; median discovery is 4.776245 versus 4.471518 seconds and capture 12.602876 versus 10.549773 seconds. Another world build was running. These are source-level operation observations, not installed-wheel or whole-build qualification. The initial native harness omitted a shared test fixture; its failed import is retained separately.
  - [x] Fresh full Python 3.11 regression exits zero in 956.811 seconds with four workers. Its report records 1912 passed, 81 explicit skips and zero failures across 1993 selected cases. Report SHA-256 `9f987f35edcbb91d7abd079e67c5853c518cde22bbce8dccc8991bbe9ee1adc4`; log SHA-256 `ecee9b70e0af25d4455721b8698d445f560d5faab82647ef3aa4fcf8e4f48c2d`. Installed-wheel renewal and hosted/native product lifecycle qualification remain open.
  - [x] Review the discovery/capture TCB change explicitly before renewal. Author-review report SHA-256 `e6cd02de84849762bfd005884b8214932b8809ff7a56233fa7ba8d73727a15eb`; no blocking finding is recorded, and no independent review is claimed.
  - [x] The same 5,310-member manifest verifies in 1.938397 seconds versus 7.281015 seconds in one warm comparison; profiled open calls fall from 711,962 to 7,108. Manifest identity stays `sha256:a5e6bb4c5a876022b73759193af759d375f69b1c7d802280a78eb2cffc98606a`. These measure input verification, not complete build performance.
  - [x] Native profiling exposed Python 3.12 `Path.relative_to` and repeated lexical parsing as dominant remaining costs. A checked immutable path-prefix comparison retains per-access filesystem lineage checks; three warm source-level verifications of the same 5,270-member native manifest have a median of 7.926676 seconds versus 19.794351 seconds with the installed baseline. The adapter bytes have SHA-256 `6811499e92de9342cd8e316ae65dc2f4316acb5610b9072392ada6e7b5245e02`; the native focused log has SHA-256 `1e05b07e13f823a7a44b884e96cfa5dde0ef6560fef6a5b120b334f4eb518b47`. This probe does not qualify an installed wheel or a complete build.
  - [x] Fresh full regression of the frozen reviewed implementation: 1,865 passed, 42 skipped, no failures across 1,907 selected checks in 1,043.891 seconds. Report SHA-256 `aeba051ec5d0a178f3a5451c75b4220e360efa9c7a4ba1de4483e6945f9a0277`; log SHA-256 `81aae3d3b81d09691cf5cf879a76d207bda549b0d399a0344f62c976d4851c83`.
  - [x] Canonical wheel `d6070ba5` qualifies through the installed-wheel gate (wheel SHA-256 `c36be2bb76cfd41ca0e5e185eeb95e3f73e6c4f2fd327e28e9c53241e59d7d7a`). A verified native 37-distribution wheelhouse bootstraps the build worker and disposable guest. Native installed checks report 29 passes, one optional source-corpus skip and zero failures; real Ed25519 signing also passes. Three installed native input verifications have median 9.227105 seconds versus baseline 19.794351 seconds for the same manifest. This is focused runtime/input qualification, not full FreeBSD platform acceptance or whole-build performance.
  - **Preserved renderer failure:** The final gate’s managed Chromium timed out on the unchanged authority-learning-loop diagram. The supported `PUPPETEER_EXECUTABLE_PATH` system Chrome selection renders all 121 diagrams from 621 Markdown files and passes the current driver review. Sandbox defaults and validation coverage are unchanged.
  - **Preserved failed gate:** An earlier broad run selected 1,216 checks and stopped with a self-host snapshot-currentness error after the final lexical change modified its live inputs (36 skipped). That failed gate remains preserved; the fresh complete run above passed the unchanged-snapshot proof.

### [x] RETAINED-WIN-CONTEXT-001 — Bind native Windows retained system context

- **GitHub issue:** [#102](https://github.com/jordanhubbard/literate-ai/issues/102)
- **Release target:** 1.4.0
- **Owner:** Retained execution environment, dependency observation and native runtime custody
- **Direction:** Supply explicitly bound native Windows system context and complete
  captured tool runtime while preserving caller-injection refusal and POSIX identities.
- **Original failure:** The real native source check failed at the `SystemRoot`
  requirement after the executable naming repair. Preserve that failure separately
  from receiver observation deadline issue #90; completed renewal is recorded below.
- **Acceptance:** Native workspace/command checks pass with actual PE closure;
  source/context/runtime drift refuses; existing loader-policy assertions and
  finite observation deadlines remain intact. Renew full, installed and exact CI gates.

- **Completion record:** [PR #390](https://github.com/jordanhubbard/literate-ai/pull/390).

- **Completed current-main qualification:** Main `a42e27392` passes all 27 jobs in
  [run 42523805761](https://github.com/jordanhubbard/literate-ai/actions/runs/42523805761),
  with no skipped jobs. The [provider-bound native record](../../../verification/native-windows-current-main-a42.json)
  retains all 11 source environment cases (seven passes, four existing POSIX skips)
  and both noneditable Windows interpreter modes (four passes and two existing
  POSIX skips per mode). Each mode passes the real command, late source/context
  drift refusal and missing Python DLL refusal inside the unchanged 300-second
  case bound; all 368 loaded framework module origins are inside its prefix.
  Source-integrated full regression passes 2,655 cases with 120 explicit skips
  across 2,775 selected and 597 completed groups. Its Git tree equals main.
  This renews the context/runtime acceptance without changing production guards.

### [x] WINDOWS-PE-OBSERVE-001 — Bound native Windows PE dependency observation

- **GitHub issue:** [#90](https://github.com/jordanhubbard/literate-ai/issues/90)
- **Priority:** P0
- **Release target:** 1.3.1
- **Owner:** Framework PE dependency observation and receiver custody
- **Direction:** Complete native Windows dependency closure within existing finite receiver and retained-command limits; issue #90.
- **Conclusion:** Integrate the reviewed independent-image frontier implementation from peer commit 1fbc7e7f, retaining deterministic resolution, image and inspector hashes, complete graph semantics and owned failure cleanup; qualify it on actual Windows before acceptance.
- **Depends on:** none
- **Implementation:**
  - [x] Inspect independent images in bounded concurrent frontiers; merge through the existing loader resolver in canonical queue order.
  - [x] Preserve content-bound fact caching and cancel/join outstanding bounded inspections on refusal.
  - [x] Run the real admitted-receiver case outside xdist contention in its own profiled Windows CI step; retain the unchanged 300-second bound on every production observation and fail the job on any omitted or failed isolated case.
- **Evidence:**
  - [x] Serial/parallel graph equivalence, real overlap, image substitution and inspector mutation refusals pass.
  - [x] Actual native Windows retained workspace and admitted receiver complete inside unchanged deadlines; full regression, exact installed wheel and CI pass.

Native Windows source qualification of the context and concurrent PE observer
passes 53 cases: 39 pass, 14 existing skips, no failures in 167.082 test seconds
(176.172 supervised), inside the unchanged 300-second limit. The source archive
is `sha256:7ec3355dc0480542ec71040361cafc65f4d14e9727c93eada9275591b7f28874`.
The preceding serial run exceeded its 300-second bound and remains retained.
A separate actual captured-command/drift probe initially refuses its malformed
test profile because acceptance lacks the new stage dependency. Correct the
fixture DAG before retrying; this is not evidence of command execution or
installed/runtime admission. The admitted receiver and full renewal gates remain
open.

The corrected-DAG captured-command probe reaches actual Windows execution: both
commands return zero, but relocated `whoami /?` produces no help text and the
new test's duplicate raw `rmtree` cleanup fails on read-only snapshot blobs.
The probe fails in 288.374 test seconds (295.969 supervised); drift assertions
were not reached. Preserve that failure. The next source probe uses actual
`whoami` identity output and the fixture's existing `TemporaryDirectory` cleanup
instead of duplicate raw deletion. No production guard or deadline is changed.

Native FreeBSD context/package regression runs 55 cases with two existing
Windows-only skips, but receiver custody subtests fail because the fixture wraps
BSD `/usr/bin/make` while receiver discovery correctly requires GNU Make.
Track this fixture repair under existing [FreeBSD support issue #67](https://github.com/jordanhubbard/literate-ai/issues/67):
select available `gmake` before `make`, quote its executable path, retain actual
before/after receiver measurements and all tool-substitution assertions. Do not
relax the production GNU Make requirement or add a FreeBSD skip. Renew the native
group after the fixture repair; retain the failed 101.916-second supervisor result.

The renewed actual Windows captured-command probe passes both context/source
subtests with no skips: `whoami` executes successfully in each retained workspace,
then the next execution refuses a changed native system context or changed original
source without recording another command observation. Test time is 279.381 seconds
(286.500 supervised), inside the unchanged 300-second limit. Source archive:
`sha256:3f8702850abf911950dfeab1ebb3d80c8c16c401c9709f9a1e86cd44a6edffde`.
The admitted receiver is being qualified independently; current full regression,
exact installed wheel and hosted CI remain required before landing this batch.

The current implementation completes its frozen full controller regression:
1,997 passes, 90 skips and zero failures across 2,087 selected cases. The raw
runner reports 2,067 tests, 77 skips and 911.576 seconds. Report SHA-256:
`88bcdb5128cfe8822c760c57389671267cc64c3fbd367a1cb4109d0a537b1328`.
The frozen source inventory remains unchanged through terminal completion.
Lint, format, layout, public-export audit, skills, runner review, OpenSpec and
rendered documentation gates pass.

Native FreeBSD source renewal passes 55 cases (53 passes, two existing
Windows-only skips), including POSIX execution, repaired GNU Make receiver
custody, actual tree pkg construction and both relocated C APIs. Time:
100.241 test / 103.775 supervised seconds. Source archive:
`sha256:3c8ba342527e417e51d14eafe3d3f42253b0044fa1d87f940842769dc906e9c8`.

The actual native Windows admitted-receiver discovery/profile-guard test also
passes without skips: 463.266 test / 472.344 supervised seconds. Each receiver
observation retains the production 300-second cap, and the test retains its
existing 1,800-second dispatch budget. The first operator probe incorrectly
capped this entire multi-observation test at 300 seconds and is preserved as a
harness timeout; the corrected harness reads both existing policies from verified
source. No repository deadline changes. Native archive remains
`sha256:3f8702850abf911950dfeab1ebb3d80c8c16c401c9709f9a1e86cd44a6edffde`.

Exact-main run `40428755660` then passed 25 of 26 jobs but reproduced the same
receiver expiry in Windows shard 3 twice, including a failed-only rerun. The fresh
interpreter remained nested under an xdist worker while the rest of the shard
continued competing for the hosted runner. Preserve both failures. Keep the real
case and all production deadlines unchanged; deselect it only from the parallel
shard and run it once, explicitly and without inherited pytest parallelism, in a
separate bounded/profiled Windows step whose failure still fails the same job.

These are source-development gates. Next: commit the reviewed batch, build and
qualify its exact wheel, repeat the 55-case FreeBSD group from installed modules,
then push the draft and obtain fresh exact-revision hosted CI. Current installed
renewal, compiler SDK admission, package transport/default lifecycle integration
and source/ports full-catalog and release-matrix goals remain open.

Exact wheel qualification for code commit `42f1caa1` passes, and offline FreeBSD
installation succeeds. Its first installed 55-case run exposes a nondeterministic
mutation fixture: concurrent inspection can read the deliberately truncated
inspector header and correctly refuse `dependencies.pe-image-invalid`, whereas
the test only names later hash-change refusals. Preserve that failed installed
run (79.310 test seconds); current installed qualification remains open.
Under WINDOWS-PE-OBSERVE-001 / issue #90, make the fixture's inspector the first
sorted seed and require its inspection before the two-image mutation barrier.
Then assert the specific final inspector-change refusal and empty inspector cache.
Do not broaden accepted error codes or change production behavior. Renew focused
mutation checks, complete controller regression and exact installed-module tests.

The deterministic inspector fixture now orders the canonical first seed ahead of
the a/b barrier, asserts that inspection happened, and requires exactly
`dependencies.windows-inspector-changed` plus an empty inspector cache. Fifty
controller repetitions and fifty actual Windows repetitions pass without skips;
Windows time is 3.930 test / 9.703 supervised seconds. The accepted error set is
narrower; production code and all deadlines remain unchanged.

Code commit `42f1caa1` passes exact clean-wheel qualification:
wheel `sha256:e76ea9b48bb128ef75bbbf486fbb71939cd8ca054103baeafc35a25c56f347cb`,
distribution `sha256:9b5627b6ed08eb4f1663a6725923ef7d9cd353e9ff574b1726b691b7e70baefd`.
Its offline FreeBSD installation succeeds; the corrected verified test bundle
passes 55 cases (53 passes, the two named Windows-only skips) in 81.360 test /
83.600 supervised seconds. Every framework module remains under the installed
prefix. Native package construction/topology, receiver custody, POSIX execution
and relocated C APIs pass. This qualifies the focused installed provider, not
compiler SDK, canonical lifecycle or release admission.

The refreshed full controller run passes 1,997 cases with 90 skips and zero
failures across 2,087 selected cases. The raw runner separately reports 2,067
tests, 77 skips and 938.046 seconds. Report SHA-256:
`297c8e89a665c0566347719cabc9d27d20dee962d323c877a228c3e6dd17ea35`.
The entire frozen source inventory stays unchanged through terminal completion.
Next: commit the fixture/evidence update, push the draft PR and require fresh
exact-revision hosted CI. All larger SDK, runtime, source/ports catalogue and
release-matrix gates remain open.

PR #151 isolates the unchanged real admitted-receiver case from xdist contention
while preserving its production 300-second observation bound and its existing
1,800-second test budget. Exact merge `a4dd27c01b6cfc918a2a749a76b59871baa40e6b`
is contained by exact `main` commit
`3b606d42c93b04b3be354f78152a0b3ac11e3059`; CI run `40460869302` passes all
26 jobs, including every Windows partition and exact installed-wheel gate. This
completes issue #90 without weakening dependency closure, live receiver custody or
failure propagation.

### [x] RETAINED-WIN-FIXTURE-001 — Capture complete Windows retained fixture executable inputs

- **GitHub issue:** [#103](https://github.com/jordanhubbard/literate-ai/issues/103)

- **Release target:** 1.4.0
- **Priority:** P0
- **Owner:** Shared retained execution test fixture and platform coverage
- **Direction:** Repair actual hosted Windows failures without bypassing executable checks or PE runtime dependency observation.
- **Conclusion:** Issue103: shared fixture needs a Windows executable filename and actual adjacent Python native DLL inputs. Venv-only source probes missed the base-interpreter layout used by hostedCI. Centralize platform paths in the shared fixture, preserve all drift checks and validate base plusvenv native runs.
- **Depends on:** none
- **Implementation:**
  - [x] Bind the shared runner filename, hash and profile once and capture base interpreter Python/VC runtime DLL inputs on Windows.
  - [x] Use the same fixture in PATH/runtime-role tests and exercise both base Python and private venv layouts without new skips or production guard changes.
- **Evidence:**
  - [x] Hosted failing workspace/PATH/source-drift cases pass on actual base and venv Windows interpreters; missing sidecars still refuse.
  - [x] Renew focused, native, full regression and exact CI gates; preserve failed cbcd337d shard3 logs.

Native selected-plan source qualification passes 61 FreeBSD cases (59 passes,
two existing Windows-only skips) in 74.547 test / 77.883 supervised seconds.
Source and selected plans produce identical actual native archives; result IDs
bind the exact submitted plan, and altered limits, ownership, provider IDs and
stripped environment/device obligations refuse. Canonical worker LINK admission
remains open.

RETAINED-WIN-FIXTURE-001 centralizes `runner.exe` naming and captured adjacent
Python/VC native DLLs in the shared Windows fixture; removes the subclass-only
rename; retains the same positive and negative runtime guards. Three controller
groups pass 56 cases (54 passes, two existing Windows-only skips) in 133.220
seconds. All six actual Windows cases pass across base Python and a private venv in
992.391 supervised seconds, each under the unchanged 300-second case bound.
The exact source archive is `sha256:d233a824da3bded5ac4924184e40a603757d3ccd3ab4cc02969d04ff8f5a146f`;
all 2,030 production/test/schema file hashes still match. Current installed
qualification and fresh hosted CI remain required.

Combined native tree wire/selection and Windows shared-fixture regression passes
2,093 selected cases: 2,003 passes, 90 explicit skips and zero failures. The raw
runner reports 2,073 tests, 77 skips and 921.262 seconds; dispatcher accounting
is retained separately. Frozen source matches through terminal completion. Lint,
format, lifecycle/documentation review, layout, public export and strict OpenSpec
checks pass. Next in progress: clean exact-commit wheel and installed native
renewal, then fresh exact-head CI. The preceding hosted receiver timeout remains
open under issue90; the fixture103 repair does not claim to fix it.

The combined code batch is committed at `fb791575583b8549dc0e8d82e79f4b7adf7db2dd`.
Its exact clean wheel `sha256:55a6b70590497671c8d09fdd28af38254b28bbb1331d83d1cf34b7220517e0f9`
qualifies a 1,230-member Standard distribution, installs offline, and passes 61
FreeBSD checks: 59 passes, exactly two existing Windows-only skips, no failures
or errors. Test time is 85.267 seconds; supervised time is 87.913 seconds.
All framework imports resolve inside the installed prefix. The current code
now has full controller and scoped installed qualification; fresh exact-head
hosted CI and canonical tree worker/live SDK integration remain open.

- **Installed qualification renewal in progress:** Reuse the maintained retained command/environment cases through the canonical noneditable wheel harness on actual Windows, under both the real base interpreter and private installed interpreter. Verify every loaded framework module stays inside the installed distribution; load the base interpreter with ambient site processing disabled. Add a native missing-Python-DLL refusal that first establishes a valid actual PE closure, then removes only the private captured sidecar and recaptures current inputs. Preserve native command, late source/context drift, strict DLL resolution and all existing deadlines and platform skips. No production source or lifecycle-driver pin changes.

- **Current main failure renewal:** Exact main CI `39922312793`, Windows/Python 3.12 shard 2 (`120310290199`), rejects `test_actual_windows_command_and_late_source_or_context_drift` with `retained.execution.tool-mismatch`. Its rediscovery after copying whoami.exe omits explicit executable intent for both that tool and the existing shared runner. Restore the complete sorted executable declaration in this fixture; keep production executable, PE closure, native command and late context/source drift checks unchanged. Next action: validate the corrected case on actual Windows base and venv interpreters, then renew complete regression and exact review CI.

- **Consolidated source renewal:** Frozen implementation `d5b11cc8` passes a fresh uninterrupted complete local suite: 2139 passed, 71 explicit platform/tool skips, zero failures across 2210 selected. Static gates, zero-finding documentation audit, all 22 tooling tests, 121 diagrams, strict OpenSpec and current reviewed driver pass. The framework receipt remains current with 233 passes and verify has no failing gates. Packaged runtime source and wheel/install drivers are unchanged from the passing 131-span installed-wheel source `1063ecd8`. The corrected identity fixture has an observed native base-interpreter pass; private-venv and complete native qualification plus exact review CI remain open. See `verification/runtime-install-windows-integration.json`.

- **Native corrected-fixture renewal:** The unchanged Windows production execution/context/input owners and shared base/venv fixture run the exact corrected environment test file (`sha256:ea316103b0e0b05c43073dfc294a3fcbc24f2fbe032a24ddc98bc677930d98b5`) on actual base Python and a private venv. Each run passes six cases with four existing POSIX-only skips, including the real whoami command and both late source/context drift refusals. Both terminal exits are zero. Downloaded evidence is independently hash-verified (`sha256:96a9476c96ea1c4dd249a55cff9fe217dfeafe969f9441a5ed17e40156f15bf9`); see `verification/windows-identity-fixture-native.json`. Complete native packaging/regression and exact PR128 CI remain required before landing.

- **Completed current-main qualification:** The [native Windows record](../../../verification/native-windows-current-main-a42.json)
  binds main `a42e27392`, all three Windows shard archives, the installed wheel
  (`sha256:2bf5f4acea40b981a7f3c1a9cf211c1d68226eb16bdf375e7813cef20d5b404f`),
  and the exact fixture bytes. Base Python with only the installed site-packages
  and a private installed interpreter each select six cases: four pass and two
  retain their existing POSIX-only skips. Both modes execute the real Windows
  command, reject late source/context changes and reject a missing captured DLL.
  All 27 exact-main CI jobs succeed in run `42523805761`; the equal integration
  tree passes 2,655 local cases with 120 explicit skips and zero failures.
  Earlier failed runs remain retained; no new skip or production guard change.

### [x] RETAINED-SDK-PUBLIC-001 — Connect public retained execution to live native SDK producers

- **Public retained ZIP review follow-up:** Independent source review finds the
  package planner omitted from the actual CLI's deferred read-only dispatch and
  typed current-lock errors escaping JSON handling. The corrected frontdoor
  defers host side effects until canonical parsing identifies full or abbreviated
  planning flags, refuses discovery/debug-file options in that scope, and
  preserves typed lock-owner error codes. Eleven focused frontend checks, full
  formatting and lint pass. Renew exact-source review, complete CI and installed
  CLI qualification; prior package journey evidence does not cover these fixes.

- **Cargo layout follow-up:** [GitHub issue #515](https://github.com/jordanhubbard/literate-ai/issues/515).
  The unchanged native standard-harness fixture fails on Cargo 1.100.1 after
  successful no-run compilation because `debug/deps` no longer exists. A separate
  read-only observation confirms Cargo reports each actual intermediate artifact
  beneath package-specific build directories. The official Cargo contract marks
  that layout internal; infer no runtime directory from its historical spelling.
  - [x] Reproduce the original CI failure with unchanged source/assertions and
        retain successful compiler JSON plus the failed directory observation.
  - [x] Derive bounded loader directories from validated compiler artifact paths,
        retaining explicit build-script link paths and all ownership/currentness checks.
  - [x] Qualify old/current layouts, malformed/escaping/missing output and mutation
        refusals and the unchanged native standard harness: fresh canonical 12-case
        runs pass on Rust/Cargo 1.100.1 (74.842 seconds) and 1.99.0 (74.637 seconds).
        Preserve the initial jobserver-environment refusal and repaired checkpoint;
        neither supplies fresh-suite evidence. Only task-local inherited jobserver
        hints were reconciled; original assertions, compiler commands and budgets
        are unchanged. See the [scoped evidence](../../../verification/retained-cargo-layout-compatibility.json).
  - [x] Complete full canonical regression, installed and exact-commit CI qualification.
        The first full run completes 2,708 tests with 110 existing skips and one
        error in the native incremental-cache fixture's historical library lookup.
        Its corrected lookup requires exactly one actual fixture library beneath
        its dedicated target. All 28 Cargo cases pass on 1.100.1 (83.969 seconds)
        and 1.99.0 (142.544 seconds), retaining every existing no-op/relevant-edit
        byte and timestamp assertion. Renew the complete regression at the next
        exact source identity. Installed wheel qualification separately stops
        during repository refresh; its control environment's Git 2.34 explicitly
        rejects the required `worktree list --porcelain -z` operation. Preserve
        that failed qualification and use a capable declared environment.
        At `daa0de2f`, the full unit suite passes 2,867 tests with 113 reported
        skips in 1,398.314 seconds; CI then refuses its stale lifecycle-driver
        review pin. An independent reviewer accepts the exact adapter hash before
        the supported re-pin. The fresh non-editable exact-source wheel also
        passes the seven-kind retained ZIP journey; this is scoped package
        admission, with full wheel smoke, KSE eleven-kind and release gates pending.

- **GitHub issue:** [#22](https://github.com/jordanhubbard/literate-ai/issues/22)

- **Release target:** 1.4.0
- **Priority:** P1
- **Owner:** Retained public runtime and native SDK acquisition
- **Native FreeBSD renewal:** Add a manually dispatched, source-bound installed-wheel qualification on an ephemeral FreeBSD 14.4 VM because no configured FreeBSD runner is available. Use the real authenticated loopback Git source fixture, actual CMake SDK acquisition and public retained CLI, authorization refusals, independent acceptance and loader-less negative control, followed by 40 installed owner controls. Record bootstrap/compiler and product-release boundaries honestly; validate all production imports remain inside the non-editable prefix, retain timeout diagnostics, and never upload fresh SSH private keys. This is development acceptance before final prepared-candidate qualification, not a substitute for it.
- **Bootstrap renewal:** Run `40630671341` built the exact patch wheel but stopped at package catalogue refresh: the repository requires userland `1404000` while the selected 14.3 guest reports `1403000`. FreeBSD [ended 14.3 support on June 30, 2026](https://lists.freebsd.org/archives/freebsd-announce/2026-June/000277.html). Select the supported 14.4 guest already available in the pinned action. Retain both failed native attempts and their artifacts; never bypass package OS-version checks or describe them as SDK test results. The same canonical scenario and 40 owner controls must still pass before this item closes.
- **Owned framework staging:** Run `40631668336` passes package provisioning on 14.4, then Git refuses the foreign-owned checkout's `.git` during bare-clone staging. Its existing command-scoped trust covers the checkout path but not the upload-pack repository path. Add only that exact source `.git` path to this staging command, and use a real Git ownership-refusal regression to prove other repositories remain refused. Do not change global Git trust or the unprivileged consumer's configuration. Retain this bootstrap failure separately; no SDK scenario has run yet.
- **Failed-guest evidence:** Run `40632599324` passes package provisioning, bare staging and actual non-editable wheel/dependency installation, then the installed CLI refuses initialization. The VM action throws on the guest exit before copyback, so the artifact contains the wheel and binding metadata but lacks the guest's detailed refusal logs. Capture the original guest status in an exit trap, export only the reviewed report/log whitelist even after failure, and require a separate host verdict after copyback. Prove real nonzero subprocess status and partial diagnostics survive while the host still fails; reject symlinked evidence and keep SSH private keys outside the whitelist. Inspect the actual initialization refusal before selecting its repair; do not infer a cause from missing evidence or weaken initialization/native gates.
- **Observed stdlib prerequisite:** The repaired copyback in run `40634138619` retains the original guest exit 1, collection exit 0, four hash-bound diagnostic files and the exact 1.402-second initialization refusal: CPython cannot import `_sqlite3`. FreeBSD packages this standard binding [separately by Python flavor](https://cgit.freebsd.org/ports/tree/databases/py-sqlite3/Makefile). Install the SQLite package matching the selected pip/interpreter flavor, and exercise an actual in-memory SQLite query before building wheel dependencies. Add a real missing-extension negative control for that preflight; do not bypass the public CLI or its source-index requirements. Native SDK acceptance remains unearned until the renewed canonical scenario and all owner controls pass.
- **Native ELF spelling compatibility:** Run `40635872330` passes actual public initialization, authenticated source acquisition, SDK compilation and bound native dependency observation, then refuses SDK architecture admission. The consumer recognizes GNU's `ELF64/Advanced Micro Devices X86-64`, whereas [FreeBSD 14.4's readelf source](https://github.com/freebsd/freebsd-src/blob/bd31ee522f8eb5bc2a3208accc2f6976e5d45b5d/contrib/elftoolchain/readelf/readelf.c#L547) emits `Advanced Micro Devices x86-64` for the same `EM_X86_64`. Add this exact known ELF64 spelling, retain raw observation properties, and include expected/observed architecture detail in future refusals. Keep unknown machines, ELF32, foreign hosts, changed runtime bytes and unsupported targets refused. Require deterministic source controls and exact-source native renewal before claiming this explains and repairs the observed failure; no architecture check is waived.
- **ACL probe ownership correction:** Run `40640435133` refuses the newly added preflight with `retained.acl.exclusive-root-owned-resource-required` before initialization. The harness incorrectly invoked a root-owned-resource custody API as the unprivileged consumer. Run the actual installed reversible backend during root setup, project the actual consumer UID, retain streams and terminal status before ownership transfer, and require that success before the unprivileged SDK scenario. Keep production root/inode/ACL guards unchanged. The private-inspector owner controls use a mocked workspace and do not establish native allocation; separate disabled/enabled UFS negative/positive evidence remains mandatory. No native confirmation of the ELF spelling repair is claimed from this failed run.
- **Actual 14.4 SDK success and publication boundary:** Run `40641794273`, artifact `12796914474`, qualifies the canonical installed SDK microfixture in 1218.206 seconds: actual initialization, authenticated Git source, native SDK compilation/runtime observation, reviewed execution, independent acceptance and the loader-less negative control pass. The raw host header confirms the lowercase `x86-64` spelling. Root ACL setup passes. All 40 owner controls run without skips: 39 pass; payload materialization correctly refuses because the selected 14.4 image lacks `renameat2`. Keep the overall failed verdict. The existing Flavor contract requires native no-replace support and already refuses unsupported systems. Select the capable 15.1 release for the full positive cell, whose release source exports that API, and require five real installed publication controls before SDK work. Preserve 14.4's partial evidence and require the unchanged canonical scenario plus every owner control on the eligible target; no fallback, goal move, deferral or acceptance waiver.
- **15.1 filesystem provisioning:** Run `40648299407` boots the selected 15.1 image, then stops before package or SDK work because its root filesystem is ZFS and setup assumed UFS. Leave that root intact. Provision a root-owned sparse vnode-backed UFS workspace with `acls`, assert its actual filesystem/free space, and place the consumer's temporary directory there. Keep the real root ACL probe and all five publication controls before the unchanged SDK scenario and 40 owner controls. The backing image stays outside the consumer's home and artifact whitelist; ephemeral VM disposal owns teardown. Preserve the failed setup verdict; no native acceptance is inferred.
- **Direction:** Execute original-source projects with their complete selected source-built SDK closure through the public retained CLI.
- **Conclusion:** Issue22 already owns this gap. Reuse current locked-authority snapshots and production SDK acquisition, live revocation, authorization and command evidence; never accept transported producer claims or relabel SDK inputs. Planning stays read-only and exact reviewed authorization precedes SDK builds.
- **Captured loader composition (issue [#118](https://github.com/jordanhubbard/literate-ai/issues/118)):** An installed native probe reaches the first retained SDK command and refuses the reviewed captured loader variable. Reuse the existing complete retained dependency guard as a typed, plan-bound runtime context; compare the SDK native dependency subgraph under that environment before authorizing each command. Record the context with the command grant and keep ambient overrides, shadowing, drift and revocation fail-closed. Native installed positive/negative renewal remains required.
- **Identity evidence:** A real CMake SDK is built twice under fresh producer
  grants: locked selection and complete SDK snapshot identities are equal, while
  live consumer-input identities differ. The legacy input-bound policy therefore
  cannot be reinterpreted as a stable public review contract. Add a distinct
  explicitly selected policy binding exact lock, recipe selection, snapshot and
  placement; fresh production owners must still match that entire closure. Keep
  the existing policy schema and byte identities unchanged.
- **Focused results:** The initial two-build identity check and source-build
  regression passed eight cases. Twelve legacy/selected-policy custody checks
  pass without skips (190.396 seconds). A real public-runtime adapter run now
  acquires fresh SDK owners and retains six SDK command records through
  independent acceptance; its three-case group passes in 96.096 seconds. Project discovery
  and local Git routing are fixture-supplied in that group; this is not installed
  canonical-project or native compiler SDK qualification. The first wrapper
  omitted shared class fixture setup and failed before execution; it is retained.
  The final seven-case source group passes without skips in 166.185 seconds,
  including wrong selection/snapshot, post-build authority change and revocation
  after an actual command. Existing runtime compatibility passes all 21 cases
  in 91.158 seconds after restoring the original missing-producer refusal code;
  the first changed-code failure is preserved. Lint, formatting, layout, exports,
  documentation, OpenSpec and reviewed driver/documentation authority pass.
  Exact code candidate `f65e0c62` now passes full controller regression: 2,046
  passes, 70 skips and no failures across 2,116 selected tests (1,172.745 seconds).
  Clean wheel qualification passes with 1,231 members; its exact offline FreeBSD
  installation verifies 37 distributions. That 40-case installed native batch
  timed out after 1,800.047 seconds with nine observed passes; it did not complete.
  That batch does not establish canonical public CLI or compiler SDK
  qualification. See [the scoped record](../../../verification/retained-sdk-public-development.json).
- **Captured-context controller renewal:** Exact code `4eab5e25` passes all
  2,198 selected regression cases: 2,128 passes, 70 declared skips and no failures
  (2,440.464 seconds, two workers). All seven real native-loading cases and three
  graph-equivalence cases pass, including caller environment mutation. Static,
  OpenSpec, documentation and driver reviews pass. Its clean 1,235-member wheel
  qualifies, and the complete configured host lifecycle passes 223 tests and
  independent acceptance. Supported receipt promotion and current verification
  pass. This result keeps its own test count, distinct from the predecessor's
  227-test lifecycle. Exact-wheel offline FreeBSD installation verifies all 37
  distributions. All ten installed native context cases pass with 469 production
  modules verified from the installed prefix. The fresh canonical native CLI
  passes SDK production, original adoption, planning and separate missing host/plan
  refusals, then exceeds its unchanged 3,600-second execution bound. Partial
  products and original test output earn no receipt or independent admission.
  The default receipt policy and captured loader requirements remain intact.
  Compiler SDK admission and release authorization remain open. See
  [the scoped record](../../../verification/retained-sdk-runtime-context-development.json).
- **Depends on:** RETAINED-PROJECT-001,NATIVE-SDK-001
- **Implementation:**
  - [x] Bind complete current per-lock SDK owner closure in the local public runtime after plan and host authorization, preserving owners through admission and cleanup.
  - [x] Wire production command grants and retained SDK evidence through existing custody and revocation owners without relaxing non-SDK behavior.
- **Evidence:**
  - [x] A real locked source-built SDK fixture passes the canonical installed public CLI retained build/test/docs/independent acceptance; missing authorization, producer drift, policy mismatch and revocation refuse before accepted evidence.
  - [x] Full regression, static/driver/documentation checks, installed wheel and native renewal pass at the exact resulting candidate.

**Python import-alias correction:** Preserve the existing `literate-ai:python-top-level-import` observation during generated third-party SBOM reconciliation, so distributions such as `cupy-cuda13x` may accurately name the `cupy` import. Installed payload observation still independently verifies every claimed alias; invented framework properties still refuse. All 22 focused generation checks pass without skips, including preservation and forged-property negative controls. This is source qualification; installed public SDK, lifecycle and native release acceptance remain required.

### [x] NATIVE-SUPERVISOR-READY-001 — Bind process-group timeout evidence to child readiness

**GitHub issue:** [#95](https://github.com/jordanhubbard/literate-ai/issues/95)

- **Release target:** 1.3.1
- **Priority:** P1
- **Owner:** Native process-group termination fixture
- **Direction:** Finish native qualification without confusing interpreter startup with failed signal delivery.
- **Conclusion:** The earlier FreeBSD full run at 6f933e54 stopped after 1278 passes and 36 skips because the child shutdown marker was absent. Establish explicit handler readiness at the real spawn boundary with bounded setup and failure cleanup, then retain the existing one-second timeout, real process-group signals and shutdown assertion. Production supervision is unchanged.
- **Depends on:** none
- **Implementation:**
  - [x] Wait for actual child handler readiness before starting the existing supervision deadline.
- **Evidence:**
  - [x] Pass focused POSIX checks and a fresh full native regression with no new skips; retain current source identity and exact landing CI. The complete FreeBSD renewal recorded under NATIVE-PACKAGE-BUDGET-001 passes the process-group termination case, 1,801 total cases with no failures, and exact CI run `39519805647`; the final 1.3.1 candidate also passed exact qualification in run `40756301500`.

### [x] NATIVE-PACKAGE-BUDGET-001 — Keep complete packaging proof fixture within its test grant

**GitHub issue:** [#98](https://github.com/jordanhubbard/literate-ai/issues/98)

- **Release target:** 1.3.1
- **Priority:** P1
- **Owner:** Complete command LINK/PACKAGE integration fixture
- **Direction:** Make native qualification reach its intended archive-format and custody assertions under a fresh valid test grant.
- **Conclusion:** The FreeBSD run at 7625cc05 reaches malformed-archive validation after its shared 30-minute test grant expires, correctly refusing with action_wire.expired. Give only this complete multi-component, multi-format fixture two standard budgets while retaining one grant across all phases. Preserve production deadlines, individual subprocess limits, dedicated expiry coverage and all proof-format assertions.
- **Depends on:** none
- **Implementation:**
  - [x] Use two standard test budgets only for the complete multi-component packaging-chain fixture.
- **Evidence:**
  - [x] Run the affected host fixture and dedicated expiry checks, renew fresh complete native and exact CI qualification, preserve failed-source evidence, and keep the production source, trusted driver and current receipt unchanged. The completed native renewal below and exact CI runs `39519805647` and `40756301500` satisfy the scoped release acceptance without changing production deadlines.

**Observed failed native gate:** source `7625cc05` retains 1,149 passes, 34 existing skips and one expired-grant failure across 1,859 selected cases after 2,097.788 seconds. The negative archive-format oracle must run before its fixture grant expires; accepting the earlier expiry code would erase that format coverage. Only this full-chain fixture receives two standard test budgets.

**Second native refusal:** The `425ac341` rerun retains 1,149 passes, 34 skips and one `action_build.input_invalid` at package proof reopening after 2,105.044 seconds. Standard build grants have their own 30-minute lifetime; dispatch headroom alone does not extend them. Use a test-only authorization-input/port subclass to issue one-hour grants for this complete chain, preserving production defaults, grant validation, the single dispatch grant, all format/custody oracles and dedicated expiry controls. Run the focused actual native chain before the next fresh full run.

**Completed native renewal for PR #81:** The fresh complete FreeBSD run at
`7db3a7dcbf289142bce20191e05ea4e41f2e085c` passes 1,801 cases with 58
platform/tool-dependent skips and no failures across 1,859 selected cases.
The four actual native package cases, complete multi-format packaging chain and
process-group termination case all pass. Independent hash-verified archive:
`sha256:6ebba986ea614ea262d6a707a31cb2dad76fc13a4ed7825976fb12be61cad537`.
The identical host-built wheel `sha256:44327bdd7a76121c16449ed5a2c6014a8992faac03ac49193325f4b24b6cc259`
passes native installation with its harness pinned to its actual source
`58c9d8a058b9c9c2adc6d69ae86152140fb48bef`: 73 preflight cases pass without
skips and all 127 installed-wheel spans succeed. Independent wheel archive:
`sha256:bd5cd91d89c92b4813fb14dd6220e418157ddc9c7804d551601f72135db305b2`.
Later fixture/roadmap-only commits leave production source and the reviewed driver
unchanged. The supported finalized receipt remains current at
`sha256:e68395dc91d3bcb4016b82cf8865c84ec80cbe105734ba1c629011bcfd618ffb`.
Exact `7db3a7dc` CI run `39519805647` passes. Landing also requires exact CI on
the final review head. Failed and interrupted native attempts above retain their
original source identities and are not successful qualification. The broader
original-source SDK and accepted-retained export programs remain separate.

### [x] RETAINED-ACL-PREFLIGHT-001 — Preflight retained workspace ACL support

**GitHub issue:** [#92](https://github.com/jordanhubbard/literate-ai/issues/92).

- **Release target:** 1.3.1
- **Priority:** P1
- **Owner:** Retained workspace grant admission
- **Direction:** Reconcile open GitHub issue #92: detect unsupported execution filesystem ACLs before expensive capture.
- **Conclusion:** Probe the actual selected ACL backend and workspace with reversible named-user/default grants; keep worker mount policy and account custody unchanged.
- **Depends on:** none
- **Implementation:**
  - [x] Run bounded capability preflight before capture and emit an actionable unsupported-filesystem diagnostic.
  - [x] Add an explicit negative regression proving unsupported ACL brands refuse before text conversion and still release the native ACL handle; the production guard is unchanged.
- **Evidence:**
  - [x] Real disabled/enabled UFS probes establish early refusal and exact cleanup in native job `122392255232`, review run `40561422042`. The unchanged unsupported-brand guard has an explicit three-brand negative port regression; the combined ACL/execution suite passes 36 tests with 12 platform skips. Production source remains byte-identical to the qualified review. See [bounded evidence and limits](../../../verification/retained-patch-goal-evidence.json); this does not qualify a complete FreeBSD lifecycle or the final patch candidate.

**Current direction:** Before retained input capture, create one private probe directory
inside the already authorized allocation prefix, hold it by descriptor, apply and read
back a real named-user access plus default POSIX ACL, restore the original ACLs, and
remove the empty directory. Translate native unsupported-filesystem refusal into an
actionable POSIX.1e mount-option diagnostic while retaining all existing brand, account,
path, descriptor and cleanup guards. This preflight does not change worker mounts.

**Controller result:** The ACL and retained-execution groups pass 33 tests, ten
declared platform skips and 37 subtests. They prove the preflight precedes input
capture, projects both named-user access and default ACL entries, reads current state,
restores custody, removes its probe after success, translates native
`EOPNOTSUPP` into the actionable filesystem diagnostic, and removes the probe after an
open failure. Static lint and formatting pass. Actual disabled/enabled FreeBSD UFS
probes remain required; no configured aligned worker currently supplies that platform,
so a SHA-pinned FreeBSD 14.3 VM cell now provisions separate UFS mounts without and
with POSIX.1e ACLs and runs those two native acceptance cases. Review run
`40561422042` for `2380afa031cf59182ad2d31ca1ece7aa703e3d87` now succeeds,
including native job `122392255232`. Production source, project pins, execution
tests and the two native acceptance cases remain unchanged. The additional
negative test supplies native-port brands 0, 2 and 3 and proves refusal before
conversion or mutation plus exact handle release. This is a controlled negative
fixture, not native NFSv4 filesystem acceptance. All 48 selected ACL/execution
tests complete: 36 pass and 12 have explicit platform skips. The bounded goal is
complete; final 1.3.1 candidate and broader FreeBSD qualification remain separate.

### [x] CLI-IMPORT-001 — Defer optional MAC schema parser initialization

- **Owner:** framework CLI project command dispatch and MAC contract projection
- **GitHub issue:** [#121](https://github.com/jordanhubbard/literate-ai/issues/121)
- **Release target:** 1.4.0
- **Direction:** Ordinary project commands must not initialize optional MAC schema parsers.
- **Conclusion:** The native installed-wheel profile attributes 235.62 seconds to
  importing the MAC projector, including 228.89 seconds and 39 parser constructors
  in RFC3987 grammar initialization. Load that adapter only for `project mac-contract`.
  Keep strict BOM validation unchanged. Profiling overhead is included; these timings
  do not establish an unprofiled speedup or explain the entire full-gate timeout.
- **Implementation and evidence:**
  - [x] Move the optional import into the MAC command handler.
  - [x] Prove ordinary project CLI import avoids the adapter and grammar in a fresh process.
  - [x] Prove MAC command dispatch and strict malformed-BOM rejection remain intact.
  - [x] Measure native import startup: one baseline/deferred pair took 7.48/2.91 seconds;
        installed bytes stayed unchanged. See [the diagnostic record](../../../verification/optional-project-import-development.json).
  - [x] Run both maintained startup/MAC controls from the noneditable installed wheel with verified module origins and no checkout imports, then renew exact-candidate native wheel/full qualification.
- **Next action:** Resulting-main CI `42887279572` at exact merge `8f01fc77d` is verified terminal with all 27 jobs successful. Complete final configured lifecycle/receipt renewal and preserve the original gate evidence. The current root receipt remains stale; native installed startup/MAC controls and exact source/main matrices do not replace that final renewal.
- **Original focused development:** Two import controls and seven CycloneDX tests
  pass through `make python-check`; the fresh-process regression fails against the
  original eager import. Catalog costs and complete native renewal remain separate
  open requirements.

- **Renewal evidence retention:** Before another full Windows renewal, replace the gate's destructive startup cleanup of the legacy temporary tree with a fresh short per-invocation sibling directory. Retain failed fixtures, both per-run JUnit reports and prior timing evidence; preserve Git-discovery isolation, the complete test inventory and unchanged deadlines. Qualify repeated real child failures without deleting either earlier-run or legacy evidence. This harness repair does not complete native wheel/full qualification.

- **Integrated host qualification:** Exact implementation `dd8a9f35` passes a fresh uninterrupted complete source suite: 2138 passed, 71 explicit skips, no failures (2209 selected). The fresh force-generated project lifecycle passes all 228 cases with no skips; supported receipt update/check/require-current and verify pass. Receipt `sha256:0037edcc8b082a9b2554851e6cd9cc1598ccb8715750e45de6b8a9f59638b857`; finalized candidate `sha256:03fd1ef649f40933ffb35c52a380bc18ae5d9638407e0a9ca27cfb10258f8217`. See `verification/windows-integration-host-qualification.json`; preserve the earlier failed SSH response attempt. Exact-head hosted CI and finalized-receipt native/package renewal remain required.

- **Installed candidate renewal (2026-11-10):** Exact `2085db22b` passes both maintained source controls and the complete native Linux ARM64/Python 3.12 noneditable wheel gate. The canonical wheel runner now executes both maintained startup/MAC cases in an isolated installed interpreter, rejects skipped or changed case inventories, verifies all 500 imported framework-module origins, and joins dispatcher/MAC adapter hashes to candidate source bytes. A direct counterexample using the managed editable source environment is refused by the actual installed-origin guard. Both cases pass with zero skips in wheel `sha256:79a9859a95aa9fa3a038c346aae7b659bbe527fadd9fd93a8d08e7db6417c397`; the complete existing wheel gate also passes. [Retained installed proof](../../../verification/project-command-imports-installed-linux.json) binds the source, fixture, module, wheel and original result identities. macOS/Windows candidate qualification, exact-head/main integration and final lifecycle/receipt renewal remain open. No performance speedup, full native program completion or release readiness is inferred from this Linux gate.

- **Native platform renewal (2026-11-10):** PR [#395](https://github.com/jordanhubbard/literate-ai/pull/395) lands the maintained installed startup/MAC hook. Exact source `8a57eeb68` passes all 27 full-matrix jobs in run `42873720744`. Both maintained cases pass without skips on native macOS 3.11/3.14 and Windows 3.12 noneditable wheels; each probe verifies all 500 framework-module origins. Downloaded wheel archives, exact source manifests and both dispatcher/MAC adapter hashes independently match the candidate and actual probe output. [Native platform evidence](../../../verification/project-command-imports-installed-platforms.json) preserves this scope alongside the Linux proof. Resulting-main and final lifecycle/receipt renewal remain open; this does not close the complete release gate.

### [x] RETAINED-PACKAGE-CONCURRENCY-001 — Diagnose parallel retained-package ancestor replacement

- **GitHub issue:** [#140](https://github.com/jordanhubbard/literate-ai/issues/140)
- **Release target:** 1.3.1
- **Priority:** P1
- **Owner:** Retained package fixture lifecycle and parallel test isolation
- **Direction:** Determine whether parallel fixture setup or cleanup can retire or replace a test-owned retained temporary ancestor between workspace execution and admission. Preserve fail-closed retained-root verification.
- **Conclusion:** The first exact 1.3.0 tiered qualification produced one changed-ancestor refusal, while repeated isolated execution, the checkpoint repair pass, the required 2,267-case reset/full rerun and exact-main CI all passed. A one-off green rerun does not explain or close the concurrency risk.
- **Depends on:** Retained root ancestor verification and parallel package qualification
- **Implementation:**
  - [x] Add deterministic concurrent ancestor-replacement coverage and report the exact changed lineage depth, name, reason, and expected/current filesystem identities without weakening the refusal.
- **Evidence:**
  - [x] Exercise the exact parallel retained-package path repeatedly with the new coverage or diagnostics and retain the original refusal plus current passing controls.
  - [x] Pass focused mutation/refusal checks, full parallel regression, exact installed wheel and exact-head CI with unchanged production guards. Review run `40561422042` passes 12 jobs with one intentional skip; its four-worker source regression completes 2,312 tests (2,221 passed, 91 skipped), including all nine retained-package and fourteen input-walk cases. Its exact source-tree wheel passes the installed gate outside the checkout and contains the byte-identical repaired adapter. See [source-bound evidence and limits](../../../verification/retained-patch-goal-evidence.json); final 1.3.1 candidate qualification remains separate.

**Current direction:** Extend the existing descriptor-lineage guard rather than changing
retained-package cleanup or accepting a replacement. A synchronized test will replace
an intermediate test-owned ancestor with an identical tree between descriptor capture
and transaction completion. The transaction must still refuse, and its message must
identify whether the observed ancestor was missing, redirected or replaced plus the
lineage position and both identities when available. This is diagnostic hardening, not
a relaxation of root currentness.

**Focused result:** The descriptor-walk group passes 14 tests plus seven subtests,
including synchronized byte-identical replacement of an intermediate ancestor and
separate missing, redirected and identity-replaced diagnostics. The original
retained-package case passes three consecutive exact invocations under the repository's
parallel test configuration, and its complete file passes nine tests plus two subtests.
The post-format combined group passes 15 tests plus seven subtests. No retained-root
comparison, production deadline or package-cleanup behavior is relaxed. The later
completed review run supplies the full parallel and installed-wheel evidence above.
Its synthetic merge and review head have the same Git tree. All current production
source and the relevant package/input tests remain byte-identical; the wheel's
repaired module hashes to current `aa3e5a2a3d10bc1ce82c91775c91ff2690fb40e0069a9f74cd654d59cf26bd93`.
The bounded concurrency goal is complete; this development-wheel proof does not
publish or qualify the future 1.3.1 distribution. The original sporadic trigger is
not attributed to a particular fixture or process. The completed scope supplies
the deterministic replacement coverage and stronger diagnostics requested by #140;
it does not assert a causal fix for the historical event. The issue remains open
for maintainer disposition and still participates in the release contribution gate.

### [x] DOCS-CI-SCOPE-001 — Document the HTML explorer and scope documentation CI

- **Release target:** 1.3.1
- **Priority:** P0
- **Owner:** front-door documentation, HTML observability user guidance and CI feedback selection
- **Direction:** Make the built-in HTML authority-graph explorer discoverable for the 1.3.1 symposium and prevent documentation-only changes from launching unrelated native product qualification.
- **Conclusion:** Document the exact implemented explorer, provenance contract, command path, verification behavior and code-navigation boundary. Select documentation and presentation checks from exact pull-request paths and exact before/after default-branch push paths; select a focused policy regression for the classifier itself. Product changes, unknown comparisons, manual qualification, release branches and tags retain their full qualification. The earlier default-branch exception caused documentation handoff commits to rebuild the product matrix and did not satisfy the user's requested scope.
- **Depends on:** RELEASE-019
- **Implementation:**
  - [x] Add a task-oriented user guide and stable README/documentation-index links for the built-in HTML repository explorer.
  - [x] Distinguish graph-bound Markdown/JSON excerpts from the separate debug specification-to-source map and from unimplemented arbitrary code browsing.
  - [x] Add fail-closed documentation and CI-policy profiles selected from the exact pull-request base/head diff.
  - [x] Keep full qualification for product-code pushes to main and release refs, plus the ordinary cross-platform profile for unknown or product-code PR changes. Documentation-only default-branch pushes use their scoped checks.
  - [x] Land the original PR-only scoped workflow and documentation through reviewed CI; its historical exact-main full qualification is retained below. The later push-scoping correction follows the user's explicit instruction to publish conference updates without waiting for product CI.
  - [x] Extend documentation and policy selection to exact default-branch push changes, preserving complete release/tag/manual and product qualification. The separately declared five-cell macOS qualification job now depends on the same profile instead of bypassing it with an unconditional push predicate. Initial run `40569986418` exposed that independent job path; it is retained as corrective evidence, not a successful scoped run.
- **Evidence:**
  - [x] The preceding documentation-only PR run `40467590036` launched the complete 17-job ordinary PR matrix, including native C++, Elixir, samples, wheel and platform work; this is retained as the motivating over-selection evidence rather than relabelled efficient.
  - [x] PR #154 exact-head run `40469396361` selected only `Documentation and presentation integrity` plus `CI change-scope policy`; both passed, alongside the independent GitGuardian check.
  - [x] The latest exact-main commit `8f93802adf5ce77a9b3600e28a002b940239ce1e` ran the complete 26-job qualification matrix in run `40494175198`; all 26 jobs passed. The earlier exact-main run `40469746346` also selected the full matrix but was correctly cancelled when PR #155 advanced `main`, so it is not relabelled green.
  - [x] Verify default-branch push selection, unknown-change refusals, exact push endpoint comparison and release/tag/manual controls with the focused CI-policy suite. Eight focused CI-policy tests pass, including exact endpoint selection, missing/failed/timed-out/invalid-UTF-8 comparisons and full product/release/tag/manual controls. Running the actual selector over conference documentation commits `0ef44bcd7` → `2d37d577f` selects only documentation with `freebsd_acl=false` and `full_qualification=false`. Actual main-push run `40570436040` for `579b73932ae310627d6bf8577f38b5e23520b08e` completes its profile successfully and selects only documentation, CI-policy and the workflow-policy-owned FreeBSD check; the independent macOS qualification job is skipped. The superseded full run is cancelled. Remaining CI results are not relabelled green or awaited as a conference publication prerequisite.

### [x] RELEASE-DECK-001 — Publish the Literate AI 1.3.1 release briefing

- **Release target:** 1.3.1
- **Priority:** P0
- **Owner:** release collateral and presentation publication
- **Direction:** Publish an editable slide deck that explains the release scope, Literate AI core concepts, lessons from the first release through 1.3.1, current evidence, ETA, and the compliant path to publication.
- **Conclusion:** Treat the requested briefing as release scope rather than an ignored local build artifact. Keep its readiness claims synchronized with the explicit roadmap manifest, link it from stable repository documentation, and retain structural, layout, font, visual and re-import evidence for its exact bytes.
- **Depends on:** RELEASE-019
- **Implementation:**
  - [x] Create the 12-slide editable briefing with source-backed speaker notes and the approved Literate AI visual language.
  - [x] Update the readiness slides after reconciling the full 1.3.1 goal and milestone scope.
  - [x] Publish the exact validated deck, specification and receipt at stable repository links.
- **Evidence:**
  - [x] Structural package, layout geometry, Aptos font-policy and first-party re-import checks pass with zero findings; complete montage review finds no clipping, overlap or unreadable content.
  - [x] PR #154 exact-head documentation integrity passed in run `40469396361`; post-merge public-export and link checks passed in exact-main run `40494175198` for the originally published package at SHA-256 `1f6293c799ca7d85c62eb2e54127f91f6c71db7027755f2c851e399d566bea07`. The subsequent readiness refresh is locally finalized at SHA-256 `5d2ec41961624b26fa0ce66e6935117eda80f02dce949fe40bc6c3cc5d15e9ca`; its PPTX, README and receipt agree exactly.

The synchronized 27 October deck reports exact-main run `40494175198` as
26/26 green and records WINDOWS-PE-OBSERVE-001, DOCS-CI-SCOPE-001 and
RELEASE-DECK-001 complete, leaving 15 of 18 release goals open. The deck also
documents the built-in HTML repository explorer and
its code-navigation boundary. Its exact PowerPoint SHA-256 is
`5d2ec41961624b26fa0ce66e6935117eda80f02dce949fe40bc6c3cc5d15e9ca`
(161,540 bytes, 12 slides). Structural package, layout, Aptos font-policy and
first-party re-import checks pass with zero findings; every rendered slide and the
complete montage pass visual review. PR #154 and exact-main run `40494175198`
complete repository publication plus exact-head/main link and hash verification.

### [x] COURSE-004 — Animated onboarding conversations with auditioned neural voices

- **Priority:** P1
- **Release target:** 1.3.1
- **Completion prerequisites:** none
- **Owner:** docs/courses/animated-onboarding, docs/courses/full-onboarding, front-door onboarding documentation, and author-instructional-videos craft
- **Direction:** Use the approved Motion design for the next onboarding video, with animated Sam and LitAI characters, livelier conversation, and natural speech selected after inspecting NVIDIA inference and codex-ios.
- **Conclusion:** Implement a project-owned offline Motion/SVG authoring pilot and a short recorded-voice review cut before a full episode. Preserve the existing film and native qualification work. codex-ios supplies live Codex voice discovery, not standalone downloadable model weights. NVIDIA Magpie is an explicitly requested speech provider; retain generated audio, discover voice support, bind source and renderer inputs, and require separate human viewing/listening review before publication.
- **Depends on:** none
- **Implementation:**
  - [x] Record source-backed storyboard and characterize voice providers without changing codex-ios.
  - [x] Add isolated locked authoring toolchain, articulated characters, audio-driven cues, fixed-time export and explicit reduced-motion/static mode.
  - [x] Synthesize representative two-voice audition, retain WAV and provider provenance, render captioned review cut and offline companion.
  - [x] Record review boundaries and the next full-episode production step without replacing accepted media.
- **Evidence:**
  - [x] Validate actual demo evidence, voice selection and audio regeneration identities without credentials.
  - [x] Run deterministic seek, offline, reduced-motion, keyboard and negative-input checks; inspect representative frames and media streams.
  - [x] Retain captions, transcript, integrity result and complete listening/viewing review state; do not equate integrity with human approval.
  - [x] Record the user's voice approval and animation rejection separately from technical verification.
  - [x] Pair approved dialogue with purposeful character, listener, prop and attention beats; strengthen reusable motion-review guidance.
  - [x] Implement and render the directed animation with approved audio and no generic gesture substitution.
  - [x] Obtain the user's visual validation of the new moving cut.
  - [x] Research public Literate AI projects and author the full annotated pre-CI narrative with a skeptical Sam, sharper LitAI banter, languages, OS targets and substantial worker testing.
  - [x] Compile the full 12-chapter/86-turn narrative into bounded measured-audio inputs; add the offline Motion player, fixed-time renderer, retained-input provenance, reduced-motion behavior and deterministic synthetic structural QA.
  - [x] Refresh the explicitly selected NVIDIA credential, observe the live voice catalog, synthesize every turn with the approved Jason Neutral and Aria stock voices, and complete line-by-line listening and pronunciation review without fallback speech.
  - [x] Capture and retain fresh execution evidence for the film's current Literate AI claims, preserving native, retained-source and benchmark boundaries.
  - [x] Render and verify the complete film, captions and media receipts; inspect representative frames and watch the assembled film at normal speed with separate factual, accessibility, listening and visual approval recorded against exact identities.
  - [x] Publish the approved 1.3.1 media and provenance on GitHub, then update README, getting-started, installation, course-index and video-authoring links to the exact asset without removing the prior film. Publication commit `11841cefc49bc62c5b77b6cfcea8900da2c9186b` is on `main`; the remote MP4 hashes to approved `d01ce010654c55d6a1b3de16fa3cd8d640b758fe3559783236cfc9754e7d8e97`, and all five entry points link to it. Final patch qualification remains open.
  - [x] Complete approved film delivery and its exact media reviews and published links. The release-goal gate and final candidate qualification remain mandatory in the [same-release execution checklist](../../roadmap/1.3.1-release-execution.md), rather than depending on this goal's own completion checkbox.
- **Pilot result:** [Authoring package](../../courses/animated-onboarding/README.md)
  and [QA](../../courses/animated-onboarding/QA.md) retain nine unit checks, seven browser
  checks, five repeatable timeline frames, an actual read-only source-CLI adopt
  plan and the independently verified 38.437989-second/eight-caption local film.
  Stock voice requests use NVIDIA Magpie Jason Neutral and Aria; model checkpoint
  and separate effective-voice confirmation are unreported. The accepted film and
  Windows native qualification evidence remain intact. The user validated the
  voices and rejected the animation as unhelpful arm flapping. Generic gesture
  labels, a repeated renderer cycle and missing semantic motion review all
  contributed. The [performance score](../../courses/animated-onboarding/STORYBOARD.md)
  now pairs all eight unchanged lines with purposeful action, listener reactions,
  phrase cues and holds. Both craft skills and their initialized copies require
  explicit visual direction and complete moving-cut review. Technical skill checks
  and exact dialogue/audio/media identity checks pass; they do not approve acting.
  The new directed cut is implemented and independently media-verified: 46 finite
  beats, 23 locally estimated phrase cues, nine browser checks, ten score-admission
  and ten input-drift refusals pass. Approved WAVs remain unchanged. See
  [current QA](../../courses/animated-onboarding/QA.md) for its media identity and limits.
  The user has now passed visual inspection of that exact directed cut. This
  approves the short treatment, not new dialogue or a full episode. The
  [full narrative](../../courses/full-onboarding/NARRATIVE.md) and
  [research ledger](../../courses/full-onboarding/RESEARCH.md) now cover five verified
  project integrations from sixteen inspected public snapshots, with concrete
  implementation use and explicit native/adoption limits. Sam's escalating
  coffee/laundry/garage excuses carry the comic arc. The full narrative now has a
  compiled, offline 12-chapter authoring and capture path whose synthetic fixture
  passes deterministic seek, caption, arm-continuity, reduced-motion and no-network
  QA. That fixture is not candidate media. A second NVIDIA credential supplied by the
  user exposed the approved live catalog; all 86 lines were recorded with paced,
  no-retry requests, and the 12:04.896 local candidate passes deterministic capture
  QA plus independent continuous-media verification. Exact-revision fresh evidence
  records a ready host and read-only adoption plan over an unchanged eight-file native
  fixture, without claiming apply or build. The user approved the complete film at
  normal speed; exact approval evidence binds the reviewed candidate and byte-identical
  review-bound rebuild, including listening, factual, accessibility and visual scope.
  No eight-hour-to-minutes benchmark or replacement of
  mandatory CI, native qualification or release gates is claimed. An initial
  authority-renewal attempt rejected a generated publication-sample bundle whose
  smoke path retained an unresolved module import. The
  [failed-generation observation](../../../verification/onboarding-narrative-generation-failure.json)
  preserves its identity and diagnosis; no failed receipt or patched generated
  source is promoted. Narrative and documentation checks pass independently.

### [x] RELEASE-019 — Require explicit completion or approved deferral of every release goal

**Additional release-owner authorization:** “I approve 1.3.1 without the windows qualification”. See the [1.3.1-only exception](../../../verification/1.3.1-windows-qualification-exception.json). It changes only the required platform set on the 1.3.1 release line; feature scope, Linux/macOS qualification, lifecycle and artifact custody, publication and verification remain mandatory. Main retains Windows qualification for subsequent releases.

**Superseding scope approval:** The user confirmed ten included 1.3.1 goals and
eight approved deferrals to 1.4.0 after conflicting directions. The original
18-entry source ledger remains auditable: ten included goals plus eight explicit
user-approved deferral records and corresponding future entries. See
[the exact approval](../../../verification/1.3.1-approved-deferrals.json). Every
mandatory release gate and all deferred acceptance criteria remain in force.

- **Priority:** P0
- **Release target:** 1.3.1
- **Completion prerequisites:** COURSE-004
- **Owner:** release workflow, roadmap authority, and initialized-project template
- **Cycle prevention follow-up (user directed):** Investigate the two 1.3.1 goal/gate cycles in Git history; explicitly model completion prerequisites and release-phase dependencies. Reject self, transitive and cross-release cycles before supported roadmap writes/imports and during validation/CI. Preserve all 18 goals, rejected-write bytes and valid dependencies. Arbitrary prose is not a reliable dependency language; document its limits.
- **Adoption audit follow-up:** The native rewrite helper also appends ADOPT-002 after lift-and-shift. Its complete queue proposal now passes the shared guard before companion decision/program/index writes. Twenty dependency tests and eight real adoption/harness tests pass; rejected writes preserve the entire file snapshot. See `verification/roadmap-adoption-cycle-qualification.json`.
- **Direction:** For 1.3.1 and every subsequent release, document every release goal in the roadmap and block publication until every goal is complete. An agent may propose moving a goal to a future release, but only explicit user approval authorizes that scope change.
- **Conclusion:** Make roadmap release scope machine-checkable. A goal assigned to the release remains blocking until complete; deferral requires a recorded proposal, explicit user approval, and an atomic roadmap move to a named future release before the release can become ready. The user's instruction in this session explicitly moves COURSE-004 and its full replacement onboarding film to 1.3.1.
- **Depends on:** none
- **Implementation:**
  - [x] Add shared dependency validation to roadmap record/close, update-derived imports, template initialization, update application, documentation/project validation and release readiness; retain actionable cycle paths and deterministic incident/negative coverage. Model-assisted documentation batches and inherited imports also preflight their proposed bytes. All 79 focused source tests pass; see `verification/roadmap-cycle-qualification.json` and [the root-cause analysis](../../architecture/roadmap-dependencies.md). Final installed/native release qualification remains in the same-release execution checklist.
  - [x] Add roadmap goal and approval records to the canonical release contribution policy and CLI.
  - [x] Reject release readiness when a goal is missing from the roadmap, incomplete, or deferred without explicit user approval and a future release target.
  - [x] Update release-project and record-user-directed-work skills plus initialized-project copies with the same approval boundary.
  - [x] Always load an existing release policy during contribution sweeps, even when
    both the version and current milestone are supplied explicitly, so callers cannot
    bypass the policy-bound roadmap goal manifest. Preserve standalone explicit-version
    sweeps only when the policy file is genuinely absent; malformed policy remains an
    error.
  - [x] Record the reviewed lifecycle-driver identity after the release CLI policy
    correction; exact-head CI exposed the stale TCB pin after the complete 2,301-case
    source suite passed, so no failing run is relabeled green.
  - [x] Reconcile every open GitHub milestone 1.3.1 issue into the release-goal manifest and an explicit roadmap target; keep every incomplete item blocking.
  - [x] Complete WINDOWS-PE-OBSERVE-001 after repairing the exact-main Windows dependency-observation failure without weakening live receiver or dependency-closure checks.
  - [x] Move COURSE-004 and all replacement-onboarding production work to 1.3.1, then complete and publish the film before the patch release; exact approval and media evidence are retained under COURSE-004.
- **Evidence:**
  - [x] Deterministic release-contribution tests reject undocumented, incomplete, and unapproved-deferred goals and accept only completed or explicitly approved future moves; 35 focused release, initialization, and CLI tests plus 33 subtests pass.
  - [x] Root/template skill copies are byte-identical; repository layout, SkillEvaluator, 22 documentation tests, and all 121 Mermaid renders pass.
  - [x] Focused CLI regressions prove explicit version and milestone arguments retain
    the policy goal manifest, absent-policy standalone sweeps remain available, and a
    malformed existing policy cannot be bypassed. Ten focused contribution tests plus
    three subtests pass. After milestone reconciliation, the real explicit `1.3.1`
    sweep originally reported all 17 reconciled roadmap goals from
    `docs/roadmap/release-goals.json`, with one complete and 16 open. The later
    user-directed symposium documentation and CI-scope goal raises the current exact
    manifest to 18 goals. The later symposium publication and CI evidence complete
    DOCS-CI-SCOPE-001 and RELEASE-DECK-001, leaving three complete and 15 open;
    release readiness remains false.
  - [x] The supported lifecycle-driver review passes against the recorded exact
    `src/literate_ai/cli/release.py` bytes, followed by exact-head and exact-main CI.
  - [x] The 1.3.1 manifest resolves all 18 declared roadmap headings and explicitly covers milestone issues #86, #90, #92, #95, #98, #102, #103, #117, #118, #121, #123, #129, and #140 plus the requested release briefing and symposium documentation/CI-scope goal. Issue #117 spans `SDK-OBSERVATION-COST-001` and `RETAINED-OBSERVATION-PERF-001`; issue #118 is the captured-loader scope of `RETAINED-SDK-PUBLIC-001`. Scope reconciliation inferred no completion; exact-main evidence later completed #90.
  - [x] A focused deadline regression and the exact post-merge Windows partition pass with dependency observations still bounded by the caller deadline.
  - [x] The complete replacement onboarding film passes voice, motion, factual, accessibility, media-integrity, and full-playback review gates; see `verification/onboarding-1.3.1-approval.json` and COURSE-004.
  - [x] Implement and test the enforcement mechanism and initialized-project controls. The actual 1.3.1 plan, qualification, publication, verification and synchronization remain unchecked mandatory steps in the [same-release execution checklist](../../roadmap/1.3.1-release-execution.md).

**Approved cycle correction:** The user explicitly approved clearing the circular
checks during the realtime exchange, then reiterated that no goals may be dropped
or gates relaxed. All 18 goal IDs and all 1.3.1 release targets remain. Film delivery
and the tested enforcement implementation are complete; final release execution
remains mandatory and incomplete. See
`verification/release-goal-cycle-correction.json` for the approval and boundary.

**Lifecycle-driver pin repair:** The supported recorder reviewed the sole changed TCB
file, `src/literate_ai/cli/release.py`, and advanced the driver identity from
`sha256:67e843f8c183463ab0fb0ba49f4083f42877873801293196f575d8dea5ac996a` to
`sha256:81c7b3cd7f7a5bdbade5be8e591790fd8005ba14d7ba6a6bcc34ad73e3089189`.
The current documentation authority, including the synchronized release briefing,
is `sha256:0a3e2414af9a1459656fa09821f7d152e4b2409c46c4b8a2c8d53a574ce7e774`.
PR #153 exact-head run `40457678449` passes all 16 jobs. Its merge commit
`3b606d42c93b04b3be354f78152a0b3ac11e3059` passes all 26 exact-main jobs in
run `40460869302`, including the repaired isolated Windows receiver gate.

**Selective 1.3.1 patch-content decision:** Start from the existing
`release/1.3.x` line, not the 1.4 development tree. Stage the explicit-goal guard
(`79903e680`), packaged manifest (`2704931a3`) and explicit-sweep correction
(`fca515383`) first. The bounded follow-on source fixes are latest-README policy
(`04668ac3d`), changed-ancestor diagnostics (`c3b0c13d1`), ACL preflight
(`849c5cc7a`), the additional ACL refusal test (`b79cf33a0`, reviewed authored
slice), native Windows test isolation (`8f6015f28`), and the wheel's roadmap-JSON
package declaration (`77eaf1619`). Bring the approved film,
its authoring/provenance and corresponding documentation as their own authored
collateral; reconcile the complete existing 18-goal manifest on the patch line.
Do not cherry-pick broad integration merges. Exclude the 1.4 resource-dispatch,
coalescing and semantic-payload feature work, the 1.4 version advance, and catalog
version mirrors for that development release. Any copied lifecycle pin must be
reviewed and regenerated for the selected patch tree with the supported recorder;
the development-tree digest is not a patch attestation. Qualification and release
publication remain pending, and the proposed correction to the two self-referential
goal criteria remains unapplied while awaiting user approval.

**Selective backport checkpoint (27 October):** The patch line is pushed at
`14dea5b83`, with the full 18-goal ledger and existing acceptance criteria intact.
The approved film, authoring sources, captions and review provenance match main;
the decks and HTML-explorer guidance are included. The patch has its own reviewed
lifecycle pin and documentation authority. Managed focused checks pass: 10
contribution, 17 release-policy, 10 initialization, eight CI-policy, four Windows
controller and four film cases. The retained group completes 353 selected cases
with 322 passes, 31 platform skips and no failures; its directly affected owners
include all nine retained-package cases. Changed-skill admission, changed Python
lint/format, layout/export checks, 22 documentation tests and 121 Mermaid renders
pass. These are backport checks, not final native release qualification. A fresh
sweep reports 13 open goals, no invalid goal records, 13 open included issues and
34 unclassified contributions. The old receipt correctly refuses as stale; renew
it through the configured lifecycle rather than copying a 1.4 receipt. See the
patch line's `verification/patch-backport-scope.json` and
`verification/patch-backport-validation.json`.

**Cold-wheel packaging correction:** Exact patch CI run `40585686603` passes the
FreeBSD ACL preflight but its Windows installed-wheel job correctly refuses
onboarding because the wheel lacks `project_template/docs/roadmap/release-goals.json`.
The initial selective backport omitted the separate one-line `77eaf1619` package-data
declaration; the earlier `2704931a3` initialization change alone did not package it.
The correction and scope record are pushed on `fix/p131-package-goals` at
`37dd413b7`. Ten managed initialization cases pass, and a clean wheel contains the
exact source manifest. The canonical isolated installed-wheel gate now passes on
that exact source, including actual installed create/adopt paths and a 1,239-member
Standard binding. Its retained wheel is
`sha256:f92c3e659d3eecb339c7da821c46b63dcdca250e33ea9e0cc4763d9bbdb28816`;
`fix/p131-package-goals` also retains the scoped qualification record. This is an
unprepared 1.3.0-versioned development wheel, not a published 1.3.1 artifact. The native Windows
attempt for the known-bad `14dea5b83` package was explicitly stopped through its
verified owned process tree, with checkout, logs and terminal failure retained.
Fresh configured host lifecycle qualification continues on its frozen source.
No software release or native success is claimed.

### [x] LAB-AUTHORITY-001 — Make lab diagrams, specifications and source provenance accurate

**Unprompted AI delivery direction:** Update the labs on main to work as independent Literate AI 1.3.1 projects, with actual canonical authority and verifiable lifecycle boundaries. Give first-time session attendees a stand-alone README welcome and a from-zero checklist covering machines, tools, emailed OpenRouter keys and supported coding assistants. Keep the frozen framework distribution qualification separate from this conference curriculum; qualify the labs using the exact 1.3.1 wheel and do not label browser demos as canonical projects.

**CLI delivery clarification:** Attendees build and run through `litai build` and `litai run`. Python preview-assembly scripts belong in maintainer documentation. The 1.3.1 Windows matrix suspension belongs in the release notes, not the labs README. The first canonical conversion provides one actual application Component and three selected Flavors per lab, with independent browser admission; it does not close the progressively richer multi-Component requirement below.

**1.3.1-compatible delivery evidence:** All six independent application projects pass actual Standard retained-source rebuilds, accepted-only public builds and public `litai run` HTTP serving with byte-identical previews using the published 1.3.1 wheel. Each initial rebuild and accepted-only build passes three tests with no failures/skips, plus independent desktop/mobile browser acceptance. Actual browser checks verify 239 arithmetic dots, real oscillators and audio stop/restart, repeated nonempty four/five-second video downloads and unsupported-capture refusal. See `verification/unprompted-ai-labs-1.3.1.json`. Historical-cache discovery limitations are newly tracked in issues #196/#197 for 1.4; previous evidence is preserved, and this proof uses fresh isolated output roots rather than relaxing admission. The framework documentation root is now `docs`; the labs are independently validated projects, with all guide links still covered by the website verifier.

- **Priority:** P0
- **Owner:** labs documentation and offline artifact builder
- **Direction:** The user found that Grumpy Counter graph roles look like real Components while its short specification omits visible UI behavior. https://github.com/jordanhubbard/literate-ai/issues/159
- **Conclusion:** Labs are authored offline documentation examples, not locked canonical Component realizations. Correct the diagram and bundle claims, expose exact source inputs, fully specify and verify Grumpy Counter without inventing Components or receipts. Follow-up to DOCS-LABS-001 under PROJECT Goals 2 and 4.
- **Depends on:** DOCS-LABS-001
- **GitHub issue:** [#159](https://github.com/jordanhubbard/literate-ai/issues/159)
- **Release target:** 1.5.0
- **Curriculum scope:** The same development curriculum scope as DOCS-LABS-001.
- **Release-manifest reconciliation:** Preserve this existing included requirement in the 1.4 manifest. Issue #159 is open in milestone 1.4.0; the parent remains unchecked. The earlier inline target annotation did not establish a deferral or remove the canonical curriculum acceptance below.
- **Next action:** Completed for 1.5.0; retain standalone 1.3.1 + `main` validation and offline browser checks in CI.
- **User clarification:** Self-contained means no dependency on earlier labs or external repositories; all labs must use Literate AI. Start small, progressively add real Components/Flavors and other harness dimensions, and finish with a visually substantial composed capstone. A labels-only correction is not completion.
- **Implementation:**
  - [x] Distinguish lesson roles from resolved Components across the shared lab shell; expose exact bundled sources and provenance.
  - [x] Convert all six lessons to standalone canonical lab graphs with full UI specifications and progressively richer real Flavor/skill/workflow selections; derive displayed graphs from exact framework resolution, never hand-authored role counts.
  - [x] Complete Grumpy Counter layout, labeled modulus control, rendering, input behavior and acceptance contract; align implementation.
  - [x] Separate lab behavior from color-keyed surrounding inputs and harness context; distinguish manual selection from actual canonical bindings.
- **Evidence:**
  - [x] Rebuild and structurally verify all six offline artifacts; reject changed embedded source or false graph/custody claims.
  - [x] Actual desktop/mobile browser checks verify Grumpy Counter default, bounds, keyboard/pointer input, source parity, graph selection and offline behavior; authority and required repository checks pass.

LAB-AUTHORITY-001 completion evidence: all six self-contained lab projects resolve
progressively richer canonical graphs (`1 -> 2 -> 2 -> 3 -> 3 -> 5` locked Components,
`0 -> 2 -> 2 -> 4 -> 4 -> 8` `generation`/`build` dependency edges, `javascript`,
`python`, `macos`, `make`, and `zip` Flavors, 2 to 4 pinned skills, and `sample-host`,
`dev`, `staging`, and `production` workflows) and pass `litai project validate`,
`litai lock --check`, and `litai plan` under both published 1.3.1 and current `main`.
Stale receipts are omitted rather than fabricated. `labs/scripts/build_labs.py` and
`labs/scripts/verify_labs.py` derive tiered SVG authority graphs directly from
`component.lock.json`, verify on-disk locked SHA-256 digests across root/dependency
Components, public interfaces, skills, workflows, and routing policies, and pass all
10 tamper/refusal tests in `labs/scripts/test_lab_sources.py`. Actual offline Chromium
checks (`labs/scripts/test_labs_browser.cjs` and `labs/scripts/test_lab_media.cjs`)
pass at 1440px and 390px for Grumpy Counter interactions (default, bounds, pointer/keyboard,
239 arithmetic dots), source parity, interactive dependency/graph selection across all
six labs, real Web Audio/canvas/video capture media cases, and zero page errors or
network fetches.

### [x] IGNORE-LIFECYCLE-001 — Keep lifecycle lock state out of initialized and updated Git projects

- **Release target:** 1.4.0

- **GitHub issue:** [#215](https://github.com/jordanhubbard/literate-ai/issues/215)
- **Priority:** P1
- **Owner:** framework project initialization template and update path; issue 215
- **Direction:** Issue 215 reports that runtime .litai-locks state is offered for commit after a lifecycle operation.
- **Conclusion:** Add the owned lifecycle-lock ignore rule to the canonical framework template; exercise real Git ignore behavior on new and three-way-updated projects while preserving custom ignore rules and unrelated files.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Update the canonical project.gitignore and verify actual lifecycle lock/owner paths stay ignored after initialization and update.
- **Evidence:**
  - [x] Run Git-backed initialized and legacy-overlay update regressions; prove the prior template fails and unrelated files remain visible. The original template fails actual Git check-ignore for lifecycle.lock; both repaired regressions pass without skips, including owner metadata and legacy overlay preservation.
  - [x] Land the repair on green CI, comment with the landed evidence and close issue #215. PR 237 lands the fix after exact-head CI 41282538479; current-main Git/native projection controls pass six cases without skips. Issue 215 is closed with comment 6560170174.

### [x] RUST-IMPORT-DEDUP-001 — Verify overlapping Rust library capabilities without duplicate imports

- **Release target:** 1.4.0

- **GitHub issue:** [#219](https://github.com/jordanhubbard/literate-ai/issues/219)
- **Priority:** P1
- **Owner:** Standard library import verifier; issue 219
- **Direction:** A Rust library can expose the same symbol through several declared capabilities, but the verifier emits duplicate use declarations and rejects the valid library.
- **Conclusion:** De-duplicate exact module/symbol pairs in the verifier while preserving the complete declared capability observation and compilation failures for missing symbols or conflicting distinct imports.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Exercise an overlapping import surface with the real Cargo verifier, then emit each exact module/symbol pair once.
- **Evidence:**
  - [x] Reproduce E0252 before the fix; prove repeated valid imports pass and a genuinely missing declared symbol still fails.

- **Development evidence:** The native Cargo regression reproduces E0252 before the repair. After exact module/symbol deduplication, all four Standard command projection cases pass without skips, preserving both capability observations and missing-symbol refusal.
- **Completion evidence:** PR 237 lands the fix after exact-head CI 41282538479. Current-main Git/native command-projection controls pass all six cases without skips; issue 219 is closed with comment 6560170740. No full release qualification is claimed.

### [x] RELEASE-README-ORDER-001 — Clarify published README verification order and asset digest provenance

- **Release target:** 1.4.0

- **GitHub issue:** [#150](https://github.com/jordanhubbard/literate-ai/issues/150)
- **Priority:** P1
- **Owner:** release-project agent skill and canonical initialization template; issue 150
- **Direction:** Avoid the first verify-published/README ordering deadlock and identify the authoritative SHA-256 source.
- **Conclusion:** Separate initial provider/tag/artifact read-back from final README acceptance; allow only a named README-only finding to remain pending during the first read-back, then require final full verification. Digests come from provider asset metadata or downloaded published bytes.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Update canonical and template release guidance consistently without weakening tag, artifact or final README verification.
- **Evidence:**
  - [x] Verify canonical/template equality and pass changed-skill admission with explicit review of both verification phases.

- **Development evidence:** Canonical and initialized release skills remain byte-identical. The initial publication read-back and final README acceptance are distinct; all non-README failures remain blocking. Changed-skill admission passes for canonical and template guidance, including affected nested release deltas.
- **Closure evidence:** Independent reviewer `review_pr239` approved the narrow
  ordering and digest-source requirement at landed main `ad979c6e67f74acbc914a2c387a86b00f06ade65`,
  including the inherited verify-published guidance. Canonical/template bytes are
  identical (SHA-256 `8466b8caf4412bdbba8c1df6091230fc12d59128cdaca7dfb0deb31c9ec1df5a`)
  and exactly match successful integration CI `41282538479` source
  `228c121c044842df7341dd3b82683e79c8b7d563`. The initial read-back permits only a
  named README finding; all final checks and published-asset digest provenance
  remain mandatory. This completes the documentation requirement; unrelated
  platform and full release qualification remain open. Publish this closure record,
  then comment and close the forge issue.

### [x] ZERO-ARG-COVERAGE-001 — Implement accepted exhaustive coverage for zero-argument callables

- **Release target:** 1.4.0

- **Priority:** P1
- **Owner:** generated test contracts, public interface authority, recipe/lifecycle identity and installed native-child qualification; issues 132 and 48
- **Direction:** The directing user explicitly accepted ADR 0051 for 1.4 on 2026-10-31.
- **Conclusion:** Implement a versioned, authority-bound singleton coverage mode only for complete public arity-zero signatures. Preserve frozen v1 and ordinary diversity requirements, independent expected-result provenance, exact identity/currentness and all negative controls. Unknown and nonzero finite domains receive no automatic exemption.
- **Depends on:** none
- **Completion prerequisites:** none
- **Development evidence:** 16 focused coverage tests pass, including real Literate Markdown loading of the explicit JSON supporting artifact, default-v1 refusal rules, prompt privacy, stale interface bindings, and aggregate project-minimum incompatibility. Existing coding-CLI tests (22), source/cache/transfer regressions (28), qualification-capture tests (4), schema tests (2), and remote source materialization (1) pass. Standard smoke selects 75: 74 pass and the existing macOS persistent-service readiness test is explicitly skipped. These are development checks, not installed-child or release acceptance. Next: complete actual singleton execution/evidence and the fresh installed registered-child journey before closure.
- **Full CI regression and repair:** Linux job `124761763110` in run
  `41277192275` executed 1,667 cases with one error and 71 platform skips. The
  linked-SDK fixture's `SimpleNamespace` recipe omitted the new coverage-authority
  property. Its explicit ordinary-v1 `None` value repairs the fixture without a
  production fallback or relaxed validator. The same failure reproduced locally;
  the repaired linked-SDK case and all 16 coverage controls pass. Fresh exact-head
  CI is still required; the failed predecessor is not green evidence.
- **Installed development result:** The non-editable wheel from `c6ff2ce4d` executes actual generation, build, one distinct generated invocation and the unchanged independent oracle. Candidate promotion, check/currentness, child `verify`, parent validation and exact recovery audit pass. The fresh fixture declares its native Python profile through reviewed promotion; no runtime Flavor override is needed. Eleven e2e controls pass, including explicit qualified-state and failure-injection fixtures. [Retained development proof](../../../verification/zero-argument-installed-development.json) distinguishes those controls from actual lifecycle evidence. Full regression, complete installed-wheel qualification and exact review/main CI remain open.

- **Implementation:**
  - [x] Establish authoritative complete zero-argument public signatures and project a versioned mode through recipe, generated manifest validation, cache and lifecycle identities.
  - [x] Reconcile pinned generation guidance with independently selected overlapping inputs while keeping verifier-owned expected answers private.
  - [x] Complete the fresh installed registered-child journey and original refusal/recovery controls with its unchanged independent oracle.
- **Evidence:**
  - [x] Pass singleton positive, invented/duplicate/missing input, false exemption, stale authority and private-oracle controls plus unchanged v1/default-domain coverage.
  - [x] Pass full regression, installed-wheel qualification and exact review/main CI before claiming issue 132 or dependent issue 48 complete.

### [x] RUST-ADOPTION-DETECT-001 — Detect Cargo workspaces ahead of incidental helper languages

- **Release target:** 1.4.0
- **GitHub issue:** [#203](https://github.com/jordanhubbard/literate-ai/issues/203)
- **Priority:** P1
- **Owner:** read-only harness language inventory and project adoption Flavor inference; issue 203
- **Remaining issue scope:** The original report also names a pnpm workspace omitted from the language union and proposed Flavors. Preserve JavaScript alongside Rust and helper languages without executing source or replacing the primary Cargo build/package selection.
- **Direction:** A retained Cargo workspace with Python/C++ helpers is inferred as C++/Python and never proposes its Rust/Cargo packaging Flavors.
- **Conclusion:** Recognize Rust sources in the bounded conventional inventory, preserve the full detected language union, and use a root Cargo manifest as the primary Rust signal unless the existing root CMake driver takes precedence. Propose Cargo packaging only for the detected primary Cargo/Rust workspace; preserve other build selection behavior.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Exercise the public read-only conversion plan on a mixed Cargo tree and correct source-language/default Flavor inference without executing project source.
  - [x] Include root Node package manifests and conventional JavaScript sources in mixed-language discovery; preserve Cargo/CMake precedence and generated/hidden-tree exclusion.
- **Evidence:**
  - [x] Reproduce the missing Rust proposal, then verify Rust/Cargo packaging, mixed-language reporting, generated/hidden-tree exclusion, CMake precedence and absence of plan writes.

- **Development evidence:** Three new Rust inventory/plan controls pass, including read-only input preservation, helper-language reporting, hidden/generated exclusion and CMake precedence. The missing Rust marker reproduces before the fix.
- **Remaining Node scope evidence:** The extended mixed Rust/pnpm plan reproduces missing JavaScript before the correction. Four focused plan/native Cargo controls now pass without skips, including manifest-only and source-only JavaScript discovery, CMake precedence and unchanged input bytes. Independent source review approved the correction; full regression and exact qualification were still pending at that checkpoint.
- **Prior next action:** finish affected regression and admission, land on green, then comment and close the issue. The current-main qualification below resolves those implementation gates; issue closure follows landed evidence and required integration checks.

- **Current original-reproducer qualification:** [Exact-source public plan and controls](../../../verification/rust-cargo-node-adoption-qualification.json) reopens the original public Kuzushi revision `f583e60b2bb086450fc9abf9d646836f77c7b3f4` with the framework at exact green main `072d66e81eff85f58515a09d93d19528499a5ec1`. The actual public read-only `onboard adopt` reports C++, JavaScript, Python and Rust, proposes Rust/Cargo build and packaging first plus JavaScript, and has no catalog gaps or blockers. All 8,337 input nodes, including 6,908 regular files and 54,787,638 source bytes, retain exact modes, identities, mtimes, contents and link targets; no original-project source is executed or adopted. Three fresh managed inventory controls and the actual small Cargo baseline/parity/wrapper-lock control pass without skips. The latter uses the existing synthetic framework-origin fixture and does not claim installed framework or original-project apply qualification. Independent read-only review corroborates the original acceptance, exact checkout and both complete input snapshots, public plan, current source and managed control logs. The actual plan reports host-tool readiness false; this completes only the language inventory and Flavor planning goal. Host readiness, original-project application, installed adoption, broader Cargo compatibility, SDK/package and release qualification remain open.

### [x] RETAINED-BUILD-COREQ-001 — Keep retained wrapper locks on their delegation Flavor

- **Release target:** 1.4.0
- **GitHub issue:** [#210](https://github.com/jordanhubbard/literate-ai/issues/210)
- **Priority:** P1
- **Owner:** canonical retained-wrapper Component projection and conversion lock construction; issue 210
- **Direction:** Cargo adoption cannot create the retained wrapper lock because its sole build-system slot cannot accept the Cargo Flavor Rust language co-requisite.
- **Conclusion:** Bind the already-authored build-legacy-shim Flavor, as retained readmission already does. A retained wrapper delegates the qualified original pipeline; it is not a generated Cargo application. Keep project Rust/Cargo defaults and all original commands while preserving generation Flavor co-requisite enforcement.
- **Depends on:** RUST-ADOPTION-DETECT-001
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Reproduce native Cargo conversion refusal, then select the canonical delegation Flavor for wrapper and refined retained Components without changing original commands.
- **Evidence:**
  - [x] Run actual offline Cargo conversion and inspect retained wrapper lock/source/baseline evidence; preserve CMake and Elixir adoption behavior and fail-closed unmatched selectors.

- **Development evidence:** A native offline Cargo adoption reproduces the original lock refusal, then completes actual baseline and wrapper parity with the existing legacy-shim build Flavor. Root Rust/Cargo defaults and original source remain intact. Six existing retained receipt cases pass.
- **Resolution evidence:** The landed shim selection is byte-identical across the installed runtime, observed main `0d7f0c5` and exact green CI head with all 27 jobs passed. Four installed-runtime controls pass without skips, including actual offline Cargo baseline/parity and the shim lock. Independent review confirms both wrapper and refined-monorepo paths. [Functional closure evidence](../../../verification/cargo-adoption-lock-resolution.json); [issue resolution](https://github.com/jordanhubbard/literate-ai/issues/210#issuecomment-6580472246). This is not a separate public CLI journey or completion of latest-main/release qualification.

### [x] RETAINED-OUTPUT-DIAG-001 — Distinguish retained command failures from capped diagnostic excerpts

- **Release target:** 1.4.0
- **GitHub issue:** [#180](https://github.com/jordanhubbard/literate-ai/issues/180)
- **Priority:** P2
- **Owner:** retained harness diagnostic wording; corrected issue 180
- **Direction:** Issue 180 retracts the output-budget rejection claim and leaves diagnostic wording for maintainer triage.
- **Conclusion:** Keep success/failure based on actual process results and exact test evidence. Clarify that recorded excerpts were capped when a failing command emits large output; do not introduce a new acceptance budget or change any limit.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Run genuine Python unittest processes with oversized stdout, preserve successful retained admission, and make nonzero-exit diagnostic wording distinguish the failure from excerpt capping.
- **Evidence:**
  - [x] Verify three actual passing unittest cases remain admitted above the stdout recording cap, a real failing case remains refused, excerpts stay bounded and stream identities remain present.

- **Development evidence:** Two real-process controls pass: three genuine Python unittest cases are admitted above the recorded stdout cap with the exact independently computed full stdout SHA-256; a real failing case stays rejected and names capped excerpts separately from its exit status. Recording and acceptance limits remain unchanged.
- **Next action:** finish affected regression and admission, land on green, then comment and close the issue.

- **Reviewed integration closure:** All 27 jobs at qualified `bc6ce1bd` pass, and the landed wording/tests are unchanged at observed main `1abbf13`. Independent review confirms corrected issue scope and both real-process stdout/failure controls. [Functional evidence](../../../verification/retained-output-diagnostics-resolution.json); [issue outcome](https://github.com/jordanhubbard/literate-ai/issues/180#issuecomment-6581853621). Current integration and overall release qualification remain separate.

### [x] RELEASE-README-VERIFY-001 — Verify the published release against the remote default-branch README

- **Release target:** 1.4.0
- **GitHub issue:** [#148](https://github.com/jordanhubbard/literate-ai/issues/148)
- **Priority:** P1
- **Owner:** release policy and read-only GitHub publication verification; issue 148
- **Direction:** Issue 148 requires mechanical checks of the latest release title, tag and listed asset size/digests in the remote default-branch root README, preserving stable entries for prereleases.
- **Conclusion:** Introduce an explicitly declared README marker policy and a deterministic visible Markdown section. Verify current provider metadata and actual remote default-branch bytes after tag/provider checks; fail with expected and observed values on stale or contradictory latest/current release claims. Existing policy documents without the declaration retain compatibility. Enable the policy for this framework release; its final verification must pass after the README update lands.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Define the marker policy and visible release/asset section, preserve existing policy identities when absent, and implement bounded remote README/provider readback with digest download fallback.
  - [x] Add stale title/tag/digest/size, missing/duplicate markers, contradictory latest/current claims, unpublished-provider and prerelease controls plus actual Git-based remote-default-branch coverage.
- **Evidence:**
  - [x] Pass affected release policy/publication regressions, lint/schema/documentation checks, and exact review/main CI before closing this implementation goal. The consuming 1.4 publication and final remote README readback belong to RELEASE-INTEGRATION-005; they remain mandatory release verification, not a circular prepublication prerequisite for this feature.

- **Development evidence (2026-11-01):** The managed Make release regression slice
  passed 50 tests; focused README and schema checks passed 16. Lint, format, skill
  admission and repository layout checks pass. A real bare Git remote test reads
  the default branch at its resolved commit while a local release-branch README
  remains stale. GitHub transport in that fixture is simulated; it is not hosted
  release qualification. Live GitHub v1.3.1 provider metadata checks the authored
  README's nine assets; at that checkpoint remote main correctly refused the
  missing new markers before the change landed. Required review/main CI and final 1.4 remote
  readback were still pending at that checkpoint, so the goal remained open.
- **Prior live provider/default-branch evidence:** The production read-back
  owner passes against actual GitHub main
  `ad979c6e67f74acbc914a2c387a86b00f06ade65`, which now contains the managed
  README section. Its v1.3.1 title, tag and all nine published asset sizes and
  SHA-256 values match the provider. No GitHub transport or README bytes were
  replaced for this check. [Retained current-stable readback](../../../verification/release-readme-current-stable-development.json)
  supersedes the historical missing-marker observation above. This checked the
  existing stable release, not a prepared or published 1.4 release. Exact
  integration/main CI was then the next implementation gate; the current-main
  qualification below resolves that gate. Final 1.4 publication and remote
  read-back remain consuming-release requirements.

- **Current-main implementation qualification:** [Source-bound readback and gate evidence](../../../verification/release-readme-implementation-qualification.json) reopens the production verifier at main `072d66e81eff85f58515a09d93d19528499a5ec1`, whose exact CI run 41740063437 passes. The verifier and its README controls are byte-identical to landed implementation `e75f0c798`; fresh managed checks pass all seven README controls and all seventeen release integration regressions without skips. The actual production GitHub transport reads the current remote default-branch README at the same exact main revision and matches the published v1.3.1 title, tag and all nine asset sizes/digests. Independent read-only review confirms the original feature acceptance, including named stale refusals and prerelease preservation, the public verification hook after provider checks, exact main CI and the actual stable README/provider bytes. This completes only the implementation goal: no 1.4 release is prepared, tagged or published by this audit, and RELEASE-INTEGRATION-005 still requires the final 1.4 publication and its remote README readback.

### [x] NATIVE-PROMOTION-FLAVORS-001 — Preserve reviewed build-system defaults in native child promotion

- **Release target:** 1.4.0
- **GitHub issue:** [#218](https://github.com/jordanhubbard/literate-ai/issues/218)

- **Priority:** P1
- **Owner:** source-to-specification promotion and qualification documentation; GitHub issue 218
- **Direction:** Issue 218 reports Cargo promotion inheriting template Bazel and repeated qualification selectors failing as no-ops.
- **Conclusion:** Seed build-system defaults from the admitted parent selection or reviewed source build axis; explicit reviewed build selection replaces incidental template Bazel. Keep axis ambiguity and strict selector no-op refusals. Qualification consumes accepted defaults without replaying effective selectors.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Resolve admitted parent build-system selection and explicit reviewed build axes without inheriting unrelated template defaults.
  - [x] Clarify that qualification omits selectors folded into accepted project defaults; genuine selector changes remain ordered and lock-bound.
- **Evidence:**
  - [x] Exercise signed native-child promotion for Cargo and other build axes with real lock resolution, defaults-only qualification lock admission and conflicting-axis refusal.
  - [x] Pass affected source promotion and qualification regressions, required review/main CI, and retain honest installed/native qualification boundaries.

- **Development evidence:** Eight current controls pass: signed retained-to-native
  Make preference inheritance, explicit Rust/Cargo replacing an incidental Make
  parent and template Bazel, a real native Cargo crate retained receipt followed
  by Cargo-default inheritance without `-bazel`, conflicting explicit build-axis
  refusal, parent manifest/Flavor drift and scoped-preference refusal. Exact
  defaults-only lock admission uses the same reader as qualification; a genuinely
  redundant ordered selector still refuses. Single replays may change slot binding
  in the current resolver, so no blanket replay-refusal claim is made. These runs
  retain source-baseline/drafted authority, not completed regenerative qualification.

- **Regression evidence:** The 12-case arbitrary-source/materialization/locked
  promotion slice and 11 registered-child replacement controls pass. Lint, format,
  repository layout, public-export audit and 181 Mermaid renders pass. The native
  Cargo fixture removes Make and generates its canonical lockfile with Cargo, so
  a simulated Make test summary cannot stand in for native Cargo execution.
  Full root test receipt and exact review/main CI remain outstanding.

### [x] ADOPT-CATALOG-001 — Keep retained implementation trees outside Component discovery

- **Release target:** 1.4.0
- **GitHub issue:** [#212](https://github.com/jordanhubbard/literate-ai/issues/212)

- **Priority:** P1
- **Owner:** Component catalog discovery, project validation and authority graph; issue 212; PROJECT goals 1 and 4
- **Direction:** Issue 212 reports adoption fails when retained dependency files named component.json or component.md are discovered as framework authority.
- **Conclusion:** Reuse the bounded lock catalog walker and its existing Component-adjacent implementation exclusion in validation and graph/lock discovery. Preserve namespace nesting, standalone implementation-named catalog groups, ordinary legacy migration refusal and authored-file safety. Do not blacklist dependency names globally or reinterpret retained source as authority.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Expose shared bounded Component manifest discovery and use it for validation and Component authority graph/lock candidates.
- **Evidence:**
  - [x] Prove real CLI validation ignores retained component.json, component.md and component.lock.json, preserves graph identity, discovers ordinary nested Components and refuses actual legacy-only authoring; run lock/scale/graph regressions.
  - [x] Require exact integrated CI and installed adoption qualification before issue 212 closes.

- **Development evidence:** Thirty-seven project CLI, catalog/lock/graph and scale
  tests pass. A guarded directory-enumeration test proves validation and graph
  discovery never enter the retained implementation, with unchanged Components
  and graph output after adding third-party Markdown, legacy JSON and corrupt lock
  lookalikes. A separate real public `onboard adopt --apply --acknowledge
  --run-baseline` test passes build, a genuine Python unittest and package/parity
  gates, preserves the untracked dependency manifest through lift-shift and
  validates the wrapped project. This is source-CLI development evidence; exact
  installed and integration-CI qualification remain open.

- **Installed qualification:** The complete canonical wheel gate passes on Darwin
  at exact source `41b2dc9a732201bef7aa28a12306b653c66d45e1`. The actual noneditable
  wheel CLI completes public plan/apply, a genuine Python unittest and all three
  build/test/package baseline and parity records. Ignored, untracked third-party
  `component.json`, `component.md` and corrupt `component.lock.json` remain
  byte-identical under the retained implementation. Installed validation,
  canonical discovery of ten manifests and authority-graph construction pass;
  all 5,223 authored inputs retain their content and physical metadata.
  [Source-bound installed evidence](../../../verification/installed-retained-catalog-qualification.json)
  binds the wheel and complete packaged implementation files. Independent review
  approved this Darwin scope. Windows retains its explicit unsupported-fixture
  outcome, and exact integrated review/main CI remains open. The historical full
  regression belongs to source `8826a6c1bae060d26ecf0ff83009837489df0030`;
  it is not relabeled as a full run of this newer union.

- **Completion evidence (2026-11-08):** [Current-main retained catalog qualification](../../../verification/retained-catalog-current-main-bc7e.json) verifies all three complete production files remain identical to the reviewed macOS installed source through `cad30c4e7`, `bc7e56f06` and completion-record base `99f3fe196`. The exact `cad30c4e7` Linux wheel completes actual public adoption, Python unittest baseline/parity, dependency-byte preservation, validation, ten-manifest discovery and authority-graph construction. All four fresh Linux source controls pass. Windows passes the three discovery/validation controls and explicitly skips the POSIX-Make adoption fixture; its installed catalog fixture retains the same named unsupported outcome. The exact `bc7e56f06` main matrix passes all 27 jobs without skipped jobs. This completes existing retained-layout catalog exclusion and its installed/integration requirement; ADR 0057 selected/root layouts and the overall release remain separately tracked.

### [x] ADOPT-PLAN-READONLY-001 — Keep onboard planning telemetry outside reviewed target mutations

- **Release target:** 1.4.0
- **GitHub issue:** [#201](https://github.com/jordanhubbard/literate-ai/issues/201)

- **Priority:** P1
- **Owner:** CLI dispatch read-only performance-span policy; issue 201; PROJECT goal 1
- **Direction:** Issue 201 reports onboard planning creates _build telemetry in the target, changing quarantine entries and invalidating the reviewed plan identity.
- **Conclusion:** Use the existing no-write telemetry scope for read-only onboard create/adopt plans, while preserving acknowledged apply telemetry and exact plan-change refusal. Prove unchanged target bytes from the target working directory, stable repeated plan identity, and actual application of that exact reviewed identity; never exclude arbitrary pre-existing build content from conversion custody.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Disable performance-span publication for unapplied onboard plans through the existing null context policy.
- **Evidence:**
  - [x] Reproduce target mutation before the fix; prove target snapshots and repeated plan identities stable, exact expect-plan applies, genuine source drift still refuses, and ordinary apply telemetry remains available.
  - [x] Run affected CLI/adoption tests and declared review/static gates; require exact integration CI before issue 201 closes.

- **Development evidence:** The regression fails before repair because `_build`
  and its telemetry records appear after planning. Fifteen onboarding, retained
  catalog and orchestration controls pass after repair. From the target working
  directory, repeated adoption plans preserve exact file/mode snapshots and plan
  identity; the original `--expect-plan` applies successfully and retains apply
  timing diagnostics. Relative/absolute object-root settings create no output in
  plan mode; create planning leaves both target and ambient build root absent.
  Actual source drift still refuses, and pre-existing build content remains in
  the reviewed quarantine. Exact integration and installed qualification remain
  required before issue closure.

- **Closure evidence:** Thirteen installed, in-process public CLI controls pass
  with real Make/Node/subprocess execution and no failures/errors/skips (879.028
  seconds). Independent review verifies sixteen production files byte-identical
  across installed `9517459008`, main `1abbf13ad` and qualified `bc6ce1bd2`, plus
  five unchanged test/shared fixtures. All twenty-seven qualification jobs passed
  for that relevant source in run `41450986972`, attempt 2. The two rollback
  refusal/OSError variants are explicit fault injections; the original noisy
  failure is genuine. See `verification/adoption-installed-cli-resolution.json`
  for exact source/log bindings and issue resolution links. This is functional
  adoption evidence, not whole-candidate or native PACKAGE qualification.

### [x] ADOPT-GIT-CUSTODY-001 — Preserve tracked ignored files and relative aliases through conversion moves

- **Release target:** 1.4.0
- **GitHub issues:** [#208](https://github.com/jordanhubbard/literate-ai/issues/208),
  [#200](https://github.com/jordanhubbard/literate-ai/issues/200)

- **Priority:** P1
- **Owner:** conversion quarantine and rollback; issues 208 and 200; PROJECT goals 1 and 4
- **Direction:** Issue 208 loses tracked-but-ignored files when a partly tracked directory takes a filesystem move; issue 200 reports rollback cannot restore relative aliases after their targets move.
- **Conclusion:** Use Git moves whenever an entry contains indexed paths, preserving untracked siblings and staged intent. Preflight source aliases before mutation, refuse failed tracked moves and undo only completed quarantine moves. Use link-aware existence checks during rollback. Retain exact hierarchy, working bytes and index intent; do not broaden source inclusion or delete unmoved original entries.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Preserve indexed directory and alias moves, and make quarantine move failures restore completed moves without scaffold deletion.
  - [x] Accept retained dangling relative aliases during ordered rollback while preserving destination collision refusal.
  - [x] Correct Windows fixture byte expectations to compare with the actual original
        bytes, and prove mixed line endings survive source copying and rollback.
- **Evidence:**
  - [x] Reproduce ignored tracked file loss; prove a real conversion baseline sees that source, untracked siblings remain, staged intent survives roundtrip, and forced move failure restores prior entries.
  - [x] Run conversion, source-scope and adoption regressions and required review/static gates; require exact integration and installed qualification before issues close.

- **Development evidence:** Before repair, four regression cases produce three
  failures and one rollback error. After repair, 31 conversion/adoption controls
  and 13 harness-inventory/native Cargo controls pass without skips. Real public
  adoption executes a genuine test importing the ignored tracked module and
  retains that module in the final Git index; untracked siblings remain intact.
  A genuine failing baseline restores the common `CLAUDE.md -> AGENTS.md` layout
  and the exact staged index entries. Direct rollback also preserves a staged /
  working-tree content difference, relative alias payloads and literal Git
  filenames. Failed moves before and after physical rename recover prior entries;
  an intervening destination collision preserves both copies and reports failure.
  Failed Git rollback retains quarantine/index custody. This is local development
  evidence; exact integration and installed qualification remain required.

- **Integrated Windows finding:** Exact-main CI run `41322306715` reports four
  fixture failures in `test_conversion_tracked_ignored.py`: `write_text` creates
  native CRLF bytes, but assertions incorrectly require LF. Preserve the actual
  input bytes in expectations; do not normalize retained source or weaken byte
  custody. The remaining shard result is 742 passed / 139 skipped; it does not
  establish a passing Windows gate.
  The corrected 16-case conversion file passes locally, including explicit mixed
  LF/CRLF copying, rollback and unchanged staged index; focused lint and formatting
  pass. Native Windows rerun remains required.

- **Reviewed integration closure:** The four unconditional custody cases that failed in Windows run `41322306715`, plus the mixed-line-ending regression, pass in the complete Windows shards of qualified run `41450986972`; all 27 jobs pass. Qualified `bc6ce1bd` and observed main `1abbf13` have identical repair/tests. POSIX public-CLI controls and installed-wheel adoption also pass. This supersedes the earlier pending Windows rerun note; it does not claim Windows Phase 1.2 fault execution. [Bounded evidence](../../../verification/lift-shift-recovery-resolution.json).

### [x] ADOPT-LIFT-ROLLBACK-001 — Restore original custody after failed lift-shift parity

- **Release target:** 1.4.0
- **GitHub issue:** [#209](https://github.com/jordanhubbard/literate-ai/issues/209)

- **Priority:** P1
- **Owner:** lift-shift move owner and conversion failure boundary; issue 209; PROJECT goals 1 and 4
- **Direction:** Issue 209 reports lift-shift failures leave generated scaffold above quarantined source instead of rolling back.
- **Conclusion:** Recover the lift-shift move journal with link-aware, Git-aware moves, then require every original entry back in quarantine before deleting scaffold and restoring the source root. Refuse failed Git moves and retain unexpected recovery contents rather than recursively deleting them. Keep original failure diagnostics on successful recovery and report explicit recovery failure when custody is incomplete.
- **Depends on:** ADOPT-GIT-CUSTODY-001
- **Completion prerequisites:** ADOPT-GIT-CUSTODY-001
- **Implementation:**
  - [x] Harden lift-shift forward/reverse moves and recover its journal without deleting unexplained remaining entries.
  - [x] Roll back failed lift-shift only after checking complete source quarantine custody; preserve an explicit recovery error otherwise.
- **Evidence:**
  - [x] Inject a failure at actual Phase 1.2 parity after real baseline and Phase 1.1 work; prove source, relative aliases and staged Git intent restored. Prove incomplete recovery retains originals and reports failure.
  - [x] Run adoption, move/custody and harness regressions plus required review/static checks; require exact integration and installed qualification before issue 209 closes.

- **Development evidence:** Three Phase 1.2 fault controls fail before repair and
  pass after it. The public CLI runs the real baseline and both parity phases
  before injected rejection; successful recovery restores original bytes, relative
  alias payloads and staged index entries. Failed Git recovery retains source in
  implementation and reports `project.convert_rollback_failed`; unexplained
  recovery notes are preserved instead of recursively removed. A completed
  lift-shift restores through the actual initialization adapter's move journal;
  incomplete quarantine refuses before any scaffold deletion. These controls do
  not claim installed or final-release qualification. Final related regressions
  and exact integration evidence remain required.

- **Final local checks:** All 49 conversion, Git-boundary, initialization,
  onboarding, retained-catalog, harness and native Cargo controls pass in the
  corrected final run. Lint, formatting, repository layout, public export and
  181 Mermaid render checks pass. Project authority verification passes; the
  full lifecycle receipt remains stale. Exact integrated and installed
  qualification are still required before closing the issue or release goal.

- **Reviewed integration closure:** The required adoption/custody regression and integrated installed qualification pass at `bc6ce1bd`, with unchanged repair/tests at observed main `1abbf13`. Independent review verifies exact Phase 1.2 fault recovery and preservation controls; prerequisite ADOPT-GIT-CUSTODY-001 is satisfied by the recorded Windows custody rerun, not removed. [Functional evidence](../../../verification/lift-shift-recovery-resolution.json); [issue outcome](https://github.com/jordanhubbard/literate-ai/issues/209#issuecomment-6581866830). This does not claim a dedicated unmodified installed failure reproduction or Windows Phase 1.2 CLI execution.

### [x] ADOPT-JS-DEPS-001 — Document explicit JavaScript dependencies for retained adoption sandboxes

- **Priority:** P1
- **Release target:** 1.4.0
- **GitHub issue:** [#204](https://github.com/jordanhubbard/literate-ai/issues/204)
- **Owner:** adoption documentation and public workspace-link interface; issue 204; PROJECT goal 1
- **Direction:** Issue 204 says source-only baseline sandboxes omit installed node_modules and the existing explicit workspace-link workaround is hard to discover.
- **Conclusion:** Document the supported external node_modules sibling binding beside the adoption command, including Node parent resolution, private locator handling, repeat binding on retained runs and no implicit install or source-authority transfer. Prove the real public CLI baseline fails without dependencies and succeeds with the explicit binding; retain source-only sandbox policy.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Add the JavaScript/polyglot dependency example to the adoption guide and cross-link it from workspace-link guidance.
- **Evidence:**
  - [x] Execute real Node module import through an acknowledged public adoption: missing binding fails and rolls back; explicit external sibling binding passes baseline/parity and preserves source. Check portable evidence contains no host locators. Both native Node public-CLI cases pass; seven related operator/output/failure controls also pass.
  - [x] Run affected CLI/adoption controls and documentation/static gates; require exact integration and installed qualification before issue closure.

- **Local validation:** Nine focused CLI/adoption/output controls, strict lint, formatting, layout, public export and 181 Mermaid renders pass. Authority verification passes; the lifecycle receipt is stale. Exact integration and installed qualification remain open.

- **Closure evidence:** Thirteen installed, in-process public CLI controls pass
  with real Make/Node/subprocess execution and no failures/errors/skips (879.028
  seconds). Independent review verifies sixteen production files byte-identical
  across installed `9517459008`, main `1abbf13ad` and qualified `bc6ce1bd2`, plus
  five unchanged test/shared fixtures. All twenty-seven qualification jobs passed
  for that relevant source in run `41450986972`, attempt 2. The two rollback
  refusal/OSError variants are explicit fault injections; the original noisy
  failure is genuine. See `verification/adoption-installed-cli-resolution.json`
  for exact source/log bindings and issue resolution links. This is functional
  adoption evidence, not whole-candidate or native PACKAGE qualification.

### [x] ADOPT-FAILURE-DIAGNOSTICS-001 — Preserve bounded adoption failure diagnostics and recovery outcome

- **Priority:** P1
- **Release target:** 1.4.0
- **GitHub issue:** [#202](https://github.com/jordanhubbard/literate-ai/issues/202)
- **Owner:** conversion diagnostics, CLI error translation and private failure evidence; issue 202; PROJECT goal 1
- **Direction:** Issue 202 reports the 512-character outer CLI cap hides test failures and rollback outcomes, and rollback removes the fuller baseline record.
- **Conclusion:** Preserve existing finite diagnostic budgets through outer onboarding translation, put recovery outcome before excerpts, and retain bounded private failure evidence outside the converted project. Preserve redaction and output limits; do not retain unlimited streams, transfer acceptance or delete existing evidence.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Preserve explicit CliFailure limits and apply conversion diagnostic allowance to recovery errors; prioritize recovery outcome before stream excerpts.
  - [x] Retain a finite private failure summary and bounded per-phase excerpts/digests outside rollback scope, and identify the report in the diagnostic; refuse new retention when the owned store reaches its cap. The cooperative private store caps reports at 512 KiB, 128 reports and 16 MiB total, without evicting existing evidence.
- **Evidence:**
  - [x] Use real baseline failures with warning-heavy stderr, stdout test failures and rollback failures; prove selected markers, outcome, finite output, redaction and private report survival. Six controls pass, including concurrent quota enforcement, unsafe/overlapping store refusal and both typed and OS rollback failures.
  - [x] Run CLI/adoption regressions and review/static checks; require exact integrated qualification before issue closure.

- **Diagnostic implementation checkpoint:** The outer onboarding handler now preserves the finite `CliFailure` budget selected by initialization. The real missing-Node-dependency case retains `ERR_MODULE_NOT_FOUND` and passes. Recovery outcome and the private report locator now precede excerpts for baseline/parity and lift-shift failures. Retention is best-effort, bounded, redacted, and cannot override the original failure; 52 combined regression controls, strict lint, formatting, layout, public export and 181 Mermaid renders pass. Authority passes while the lifecycle receipt remains stale. Exact integration and installed/native qualification remain pending.

- **Closure evidence:** Thirteen installed, in-process public CLI controls pass
  with real Make/Node/subprocess execution and no failures/errors/skips (879.028
  seconds). Independent review verifies sixteen production files byte-identical
  across installed `9517459008`, main `1abbf13ad` and qualified `bc6ce1bd2`, plus
  five unchanged test/shared fixtures. All twenty-seven qualification jobs passed
  for that relevant source in run `41450986972`, attempt 2. The two rollback
  refusal/OSError variants are explicit fault injections; the original noisy
  failure is genuine. See `verification/adoption-installed-cli-resolution.json`
  for exact source/log bindings and issue resolution links. This is functional
  adoption evidence, not whole-candidate or native PACKAGE qualification.

### [x] SDK-ADMISSION-LIMITS-001 — Admit modern SDK source sizes with explicit headroom

- **Release target:** 1.4.0

- **Priority:** P0
- **Owner:** Native SDK source admission; PROJECT goals 1 and 4
- **Direction:** Increase SDK admission limits with generous margin for the SDKs being handled during release 1.4 qualification.
- **Conclusion:** Raise only the native SDK source closure to 1000000 files, 1 GiB per file and 16 GiB total. Preserve finite quotas, source identities, scanning, policy approval, custody and mutation refusal; do not widen general authoring-input bounds.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Increase the SDK source closure bounds and document their scope.
  - [x] Exercise a real source-built SDK above the former per-file and total bounds while preserving changed-source refusal.
- **Evidence:**
  - [x] Pass the actual native SDK build, relocation and execution regression with a 144 MiB source resource and existing mutation controls.
  - [x] Obtain independent source review and pass full source, driver and documentation gates before commit and push.
  - [x] Install the exact new wheel and renew native source admission and SSH PACKAGE/LINK qualification; no failed setup is passing evidence.

The source SDK regression passes both real-build and changed-source controls
with a 144 MiB resource (55.807 seconds, zero skips). The admitted cache retains
its full length and end marker; relocated native execution still returns 4.5.
Independent reviewer `native_transport_review` approved the SDK-only bounds and
unchanged security/custody checks. These byte quotas are not low-memory
qualification. Full regression and exact installed/native renewal remain open.
The reviewed original-adoption diagnostic-isolation repair is included in this
batch so its full snapshot checks run with the SDK changes.

Merged via [PR #248](https://github.com/jordanhubbard/literate-ai/pull/248) at
`9213b250eceaa1eaaba03ceb8da3978391078413`. The complete source gate passes
2546 tests with 79 declared skips; exact PR CI run `41402132846` passes.
The installed native retry has acquired the 144 MiB SDK and produced application,
link, test and documentation outputs; final SSH PACKAGE/LINK admission remains
unproven. Exact-main qualification run `41412564494` is still pending.

### [x] SOURCE-SCAN-DUPLICATES-001 — Scan identical source content without duplicate finding identities

- **Release target:** 1.4.0
- **GitHub issue:** [#249](https://github.com/jordanhubbard/literate-ai/issues/249)

- **Priority:** P1
- **Owner:** Framework source security scanner
- **Direction:** Accept issue 249 for release 1.4 and preserve source scanning across duplicate content paths.
- **Conclusion:** Finding identities are content-addressed. Emit each content, rule and occurrence once with its deterministic first applicable path; retain distinct findings and blocking severity without changing valid existing identities.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Deduplicate exact content-rule-occurrence findings before constructing the report.
- **Evidence:**
  - [x] Public scanner controls preserve deterministic identities, distinct findings and blocking policy; independent review and full framework gates pass.

The public scanner regression passes all three controls. Independent reviewer
`native_transport_review` approved the content/rule/occurrence deduplication and
unchanged identity and policy semantics (scanner SHA-256
`76da2fdb4b89383e39465f6c9fb02130115afe93ddff041dc643da56daff98b8`).
Canonical driver and documentation reviews are current. The complete integrated
gate passes 2,555 cases with 79 declared skips and zero failures. The exact
installed FreeBSD PR-head wheel passes all three public scanner controls without
skips. [PR #251](https://github.com/jordanhubbard/literate-ai/pull/251) merges the
reviewed source; exact main `75e50c041cb6c139e303cacd04f652bc5eb9a3b1`
[CI run 41436786502](https://github.com/jordanhubbard/literate-ai/actions/runs/41436786502)
passes all 27 jobs. Issue #249 is closed for this scanner defect only; native
PACKAGE/LINK and release qualification retain their separate acceptance gates.

### [x] DIAGNOSTIC-CACHE-CUSTODY-001 — Coordinate diagnostic output with canonical object-cache ownership

- **Release target:** 1.4.0
- **GitHub issue:** [#250](https://github.com/jordanhubbard/literate-ai/issues/250)

- **Priority:** P1
- **Owner:** Framework diagnostics and cache-directory custody; PROJECT goals 1 and 4
- **Direction:** Accept issue 250 for release 1.4 and ensure diagnostics cannot prevent first execution with a fresh custom object root.
- **Conclusion:** Write new spans only to canonical operator state, keyed by the exact selected object root; merge legacy object-root logs when reading. Preserve first-command/refusal diagnostics, explicit selection and read-only project snapshots without changing cache ownership or lock protocols.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Resolve telemetry roots with explicit request precedence and use an operator-state sink without mutating observed projects or caches.
- **Evidence:**
  - [x] A public plan followed by first execution reuses a fresh custom object root; unrelated unmarked roots, symlink redirection and read-only source drift controls still refuse; independent review and full gates pass.

Current diagnosis: diagnostic-only directory creation precedes the canonical
object-cache marker and makes custom roots nonempty. Calling the existing
initializer also creates project-local lock files, which would invalidate
read-only original-adoption snapshots when diagnostics were directed outside
the project. Resolve this ownership interaction before implementation.

Independent design review selected an operator-state-only sink for new spans.
This avoids cache lock migration and the nested-cache removal race of adjacent
locks. Readers retain legacy object-root logs; current operator-state namespace
selection remains diagnostic scope rather than authority. Literal-directory
reporting supports archived logs. No cache adoption rule changes.

The final reviewed source passes 32 focused cases in 33.100 seconds across
cache custody, read-only onboard planning, original adoption and non-host lock
health. These include retained first-command/refusal diagnostics, explicit root
precedence, legacy and literal-directory reports, cleanup survival, source
snapshot preservation and rejected redirected/unsafe log sinks. Reviewer
`native_transport_review` approved the final scanner-independent source, including
Python 3.12 resolution-loop refusal, portable run IDs and native file identity
checks. Full regression and platform qualification remain pending.

The first combined full gate stops at the onboarding timing assertion after
1720 passing cases (2633 selected; one failure and 75 declared skips recorded).
A focused parallel-runner reproduction fails the same control in 13.018 seconds.
The isolated runner supplies an operator-state directory under macOS `/var`,
whose system ancestor aliases `/private/var`; strict directory traversal refuses
the unresolved ancestor and drops the timing span. Resolve the configured state
root's parent once while retaining and rejecting redirected state-root leaves.
Keep canonical overlap checks and all safe-directory/append guards. Add a real
ancestor-alias positive control plus explicit leaf-alias refusal, then renew
independent review and the complete combined gate from test one.

### [x] CPP-DISCOVERY-BUDGET-001 — Allow five minutes for bounded C++ toolchain discovery

- **Release target:** 1.4.0
- **Failure evidence:** Current-main Windows CI [job 125602587916](https://github.com/jordanhubbard/literate-ai/actions/runs/41540137634/job/125602587916) stops during MSVC vendor environment discovery at 61.516 seconds against a 60-second budget, before Bazel builds. The directing user explicitly requested a five-minute discovery allowance. The reason vendor setup exceeded the previous limit remains unproven; retain the failure and require actual Windows completion within the new finite bound.

- **Native-x64 follow-up (in progress):** Exact main `f03f30a0654b3f6896177b5fa1ed229a61f3dbf4`
  [Windows shard 3](https://github.com/jordanhubbard/literate-ai/actions/runs/41778360184/job/126403948002)
  fails all three guarded C++ build cases because vendor setup omits required
  compiler variables. A bounded actual x64 CMD diagnostic shows the remaining
  native-x64 wrapper forwards `x64 -vcvars_ver 14.29`; reconstructing the named
  option from its closed numeric value preserves `x64 -vcvars_ver=14.29` and
  satisfies the controlled vendor fixture. Preserve the failed log and the
  separate source-335 native ARM64 evidence. The source repair and two portable
  boundary/refusal controls pass; the exact old-function counterfactual fails
  only its native-x64 option case. Six preserved ARM64/descendant controls and
  27 CI-policy controls pass. Independent source/CI review approved the numeric
  option reconstruction and the existing native C++ job's three added guarded
  compiler cases with strict zero-skip accounting. Next: renew actual
  unconfigured Windows guarded builds and exact CI. See the bounded
  [development evidence](../../../verification/msvc-x64-cmd-boundary-evidence.json).
  The diagnostic is not a compiler build or release
  qualification, and no timeout or required-variable guard is relaxed.

- **Native timing renewal in progress:** Retain the existing guarded native compiler cases and observe the actual production vendor-environment call and complete toolchain discovery separately. The timing wrapper forwards the original compiler, environment, target, output limits and timeout, and returns the original result. Capture the default allowance, required vendor-variable transition and exact compiler identity alongside the actual elapsed times; keep whole-case timings and original failed runs distinct. Production source and the lifecycle-driver pin remain unchanged.

- **Priority:** P1
- **Owner:** C++ toolchain discovery and MSVC environment initialization
- **Direction:** The directing user requested replacing the 60-second tool discovery deadline with five minutes.
- **Conclusion:** Raise the default discovery allowance to 300 seconds, including MSVC vendor environment setup, while preserving explicit caller budgets, bounded output, cancellation and owned process cleanup. This does not change build-command budgets or turn timeouts into skips.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Set the default C++ version and MSVC environment discovery budget to 300 seconds and document the scope.
  - [x] Preserve explicit short discovery budgets and existing timeout, output and process cleanup behavior.
- **Evidence:**
  - [x] Run existing C++ discovery and timeout/refusal controls plus affected native Bazel library coverage; retain actual Windows discovery duration.
  - [x] Complete independent review, driver/documentation gates, full local checks and exact CI before claiming release qualification.

- **Completed current-main qualification:** The [native timing record](../../../verification/native-windows-current-main-a42.json)
  binds four distinct actual Windows C++ cases, all passed with zero skips,
  including the complete filesystem/Bazel library runtime and all three guarded
  build/refusal cases. Main `a42e27392`, run `42523805761`, passes all 27 jobs.
  Real MSVC 19.51 vendor setup takes 1.828, 13.407 and 13.062 seconds; complete
  discovery takes 2.093, 13.532 and 13.344 seconds under the default 300-second
  bound. Exact log and XML metrics agree. Production C++ source equals the
  independently reviewed consolidated source; full local regression, clean wheel
  qualification and unchanged driver review passed before integration, whose
  entire source Git tree equals main. Explicit caller bounds remain unchanged.
  The original 61.516-second failure and its unexplained cause remain recorded;
  these samples establish neither a general performance bound nor qualification
  of every historical MSVC toolset.

### [x] HOST-STATUS-001 — Resolve adopted project host tools through canonical Flavor authority

- **Release target:** 1.4.0
- **GitHub issue:** [#268](https://github.com/jordanhubbard/literate-ai/issues/268)

- **Priority:** P1
- **Owner:** Operator status and canonical host-install Flavor composition; issue 268
- **Direction:** Accept newly filed issue 268 for 1.4 and report adopted-project host tools against the selected project-local Flavors.
- **Installed qualification:** The complete canonical wheel gate passes on macOS
  ARM64 at source `e6513d529fc289870c6cfc603fe38acf2063863a`. A genuine adopted
  project explicitly replaces its Make default with the already created local
  shim, whose canonical coordinate differs from its physical directory. Public
  status before and after this authored setup preserves the built-in Python
  requirement and native target realization. Each status call preserves all 569
  fixture nodes; all 5,224 authored source inputs retain their contents and
  recorded physical metadata throughout the gate. Actual selected host readiness is true,
  without forcing probes or qualifying unavailable Make provenance. Adoption
  retains its no-generation guard while status restores the operator's original
  provider settings. Independent source and artifact review approved the
  [source-bound installed evidence](../../../verification/installed-selected-shim-status-qualification.json).
  This does not claim onboarding automatically selects the shim, Windows
  qualification, a new full-source regression or completed exact review/main CI.
- **Conclusion:** Resolve selected Flavor identities through the declared project catalog, preserve native target realization and real toolchain requirements, and refuse missing, ambiguous or unsafe authority. Flavors without host toolchains add no requirements.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Resolve project-local selected Flavor coordinates independently of directory names and preserve built-in selection.
  - [x] Reuse trusted packaged host probes only for the same canonical Flavor coordinate and exact sidecar bytes; report custom local probes as unsupported without executing them or suppressing unavailable requirements.
- **Evidence:**
  - [x] Exercise an adopted project with a differently named local Flavor directory and missing, duplicate and toolchain failure controls.
  - [x] Obtain independent source review, renew canonical pins and pass complete regression and exact CI before closure.

- **Completion evidence (2026-11-08):** [Current-main host-status qualification](../../../verification/host-status-current-main-bc7e.json) verifies that all four production files are byte-identical across the reviewed macOS installed source, the later native matrix and main `bc7e56f06` through completion-record base `99f3fe196`. The original macOS noneditable journey retains its real readiness and unchanged-input observations. The exact `cad30c4e7` Linux and Windows installed golden paths resolve the local shim with a current retained receipt while honestly reporting separate missing-tool readiness. All seven fresh Linux controls pass; Windows passes six and explicitly skips its unavailable symbolic-link fixture. The exact `bc7e56f06` main matrix passes all 27 jobs without skipped jobs, and its website check passes. Prior artifact identities remain attributed to their original revisions. This completes canonical selected-Flavor host-status resolution; overall 1.4 qualification and publication remain open.

### [x] CARGO-COMPAT-001 — Qualify reviewed retained Cargo workspace compatibility

- **Release target:** 1.5.0
- **Accepted decision:** [ADR 0054](../../decisions/0054-reviewed-retained-cargo-compatibility.md); explicit directing-user acceptance on 2026-11-02.
- **Next action:** In progress: implement operation-local retained scratch ownership and materialization, then exact patch resolution, protocol execution and streaming custody through the public CLI. Independent review has covered the initial v2 custody/gate/workspace/patch declarations, complete test classification, version-matched binding and explicit target-outcome receipt, plus the read-only loader of exact reviewed documents. Scratch ownership must join current retained project/source authority, wrapper lock/catalog and physical ancestry; ignore status or decoded passed evidence cannot establish disposability. It must independently reject foreign files and namespace additions, retain reservations, and preserve concurrent changes on rollback. A native Rust development observation verified one passing case and two ignored cases (with and without a reason), and refused unexpected ignores and reason drift; this is observer evidence only, not public CLI admission or release qualification. The prioritized SDK PACKAGE/fresh original VERIFY path has passed development qualification and downstream release permission was communicated separately. Existing v1 readers, fixed defaults, identities and refusals remain unchanged. Data contracts alone grant no execution or admission; all implementation and native acceptance below remain unchecked.

- **Priority:** P1
- **Owner:** Framework retained Cargo contracts, materialization, graph and admission; PROJECT Goals 1, 4, 5 and 6
- **Direction:** Resolve issues #222 through #226 under the explicitly accepted ADR 0054 for 1.4.
- **Initial live scratch ownership development evidence:** Independently reviewed initial provisioning requires a current retained wrapper context, complete workspace source capture, absent ignored destinations and live descriptor-backed reservations. It publishes previously identified empty private staging inodes exclusively rather than adopting public directories after creation. Complete v2 input-scope capture accepts only the exact live scratch owner and matching workspace/policy, with complete Cargo-home custody preserved. A real converted Make/Git fixture refuses foreign ignored source, an actual post-publication directory replacement, added workspace/Cargo-home inputs and expired ownership; concurrent foreign bytes and completed outputs remain intact. The complete three-case Cargo materialization module passes on macOS in 12.299 seconds, including both existing v1 cases. Source review caught and repaired Windows Git path spelling and public-directory creation/cleanup races before approval. All public roots and private stages remain retained; initial provisioning cannot reopen existing output. Exact current package/provenance reopening, recovery, manifest transitions, materialization, public CLI execution/admission, full updated regression and installed/native release qualification remain required. No implementation or release-completion checkbox is advanced by this development result.
- **Scratch ancestry prerequisite development evidence:** The public retained-receipt command reproduced acceptance of an intermediate implementation-path alias. The reviewed implementation-root reader now checks all ancestors, exact resolution and canonical filesystem-error translation. All seven receipt-module cases pass on macOS, including redirected-ancestor refusal, positive finalization/promotion, current-source refusal, remote controls and legacy migration. Compose the actual operation-local workspace owner, reviewed manifest transitions, reservations and package publication next; this prerequisite alone supplies no scratch ownership.
- **Receiving verification foundation:** Reviewed v2 manifest-state snapshots retain closing currentness checks and keep package-destination absence transitions separate from authored-file absence. The read-only v2 archive path checks independent importer/store/project authority, current provider promotion, native tools/gates and exact package manifests, then reopens current inputs after archive verification. It shares semantic checks with v1 while preserving v1 wire reopening and identities. All 19 existing retained-Cargo CLI, custody, native execution and accounting cases pass on macOS after the shared-body extraction. Actual v2 materialization, independent exclusion permission, public CLI integration and native installed acceptance remain pending.
- **Patch-graph development evidence:** The reviewed v2 validator joins exact root manifest and lock bytes, registry bindings, package versions and resolved dependency edges. A real offline native Cargo fixture passes one Rust assertion with both an external registry consumer and a local consumer declaring a registry dependency patched to the same local provider. Unexplained edges of either kind, manifest/lock byte drift and an added local package refuse; the unchanged v1 policy still refuses the patch graph and both existing v1 graph cases pass. Custom sparse-registry native qualification, complete receiving composition and public CLI admission remain pending.
- **Scratch publication development evidence:** An independently reviewed separate publication operation pins both physical parents and uses native exclusive rename between them. It preserves the v1 same-parent restriction, refuses cross-device moves without a copy/delete fallback, and leaves exact-custody rollback to the owning transaction. A real two-file package moved between owned parents and back on both macOS and FreeBSD with unchanged bytes and inode; foreign destinations, portable aliases, replaced/redirected parents and overlapping coordinates refused on both hosts. Both existing Cargo materialization regression cases pass. Native cross-device and post-publication race evidence, operation-local retained scratch authority and public CLI integration remain pending; these probes qualify the publication primitive only.
- **Aggregate custody development evidence:** Reviewed owner composition now enforces the exact declared scope set, per-owner plus aggregate file/entry/byte limits, and an aggregate metadata allowance partitioned before traversal. Physical identity checks cover every included node across owners, including interior bind/nullfs aliases. A native filesystem observation captured 10,004 files / 10,008 entries / 271,162,666 bytes across two scopes at exact aggregate limits. Combined file/entry/byte overruns, missing or duplicated owners and undeclared nested overlap refused; a nested root separately captured and exactly excluded from its parent passed. A separately reviewed complete-root selector binds the explicit environment, workspace, entire CARGO_HOME and declared external roots. A native filesystem probe captured a custom home subtree outside registry/git and refused changed payloads, new home entries, changed environments, missing roots and overlapping roots. Environment checks bracket tree revalidation. Native bind/nullfs mounting evidence, ancestor configuration custody, integration with live output ownership and public admission remain pending; these results grant no scratch/exclusion or execution authority.
- **Custody foundation development evidence:** Reviewed no-follow streaming capture now reuses the canonical alias resolver, retains complete hard-link groups and bounded metadata rather than payload copies, and binds its metadata allowance into the tree identity. A fresh native filesystem observation captured 10,003 physical files / 10,007 entries / 271,162,688 bytes with three aliases; exact limits passed, while file/byte/metadata overruns, namespace additions, escaping/cyclic aliases, an incomplete hard-link group, referent changes and actual concurrent read mutation refused. Peak RSS during capture and revalidation was 78,020,608 bytes with a 128 MiB metadata allowance. These are lower-layer macOS development observations; live excluded-root ownership, complete input-scope integration, public CLI composition, installed/native platform acceptance and all issue completion remain pending.
- **Follow-up v2 receiver extensions (#429, #430, #432, #433):** Reconciled stacked extensions from PRs #431, #434 and #439 onto the PR #582 v2 receiver base: explicit `build-output` secondary scratch roots (#429), separated provider observations and paired consumer Cargo/Rust tool authority (#430), opt-in identity-bound `RetainedCargoNativeCustodyPolicy` + `StreamedFileCustody` streaming budgets for large generated executables, runtime loader files and recursive `OUT_DIR` outputs (#433), and isolated read-only project-configuration/component-catalog parse frames inside `RetainedCargoExecutionInputsV2.current_identity` (#432). Existing v1 behavior, default v2 identities, `_cargo_artifact_runtime_roots` checks and open exact-head installed qualification remain preserved.
- **Conclusion:** Implement opt-in versioned authority for reviewed workspace scratch roots, registry patches, honest test protocols and bounded alias/streaming custody; preserve v1 contracts and independent acceptance. FreeBSD SDK and Daemonarchy unblock comes first in execution order.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Add versioned workspace-plan, gate-policy, test-inventory and receiving codecs with exact provenance and unchanged v1 defaults.
  - [x] Implement owned internal scratch materialization with collision-safe rollback and exact reviewed patch graph edges.
  - [x] Observe libtest ignored cases, custom harnesses and permitted exclusions without inventing executed coverage.
  - [x] Implement closed alias topology and finite streaming input budgets, then public CLI composition and receipts.
- **Evidence:**
  - [x] Qualify real native adopted/offline Cargo workspaces, scratch ownership and rollback, reviewed patch edges, ignored/custom/excluded targets and all corresponding refusals.
  - [x] Prove native alias mutation/escape controls and a closure above 10000 entries and 256 MiB, with boundary, mutation and memory observations.
  - [x] Preserve v1 positives/refusals and require installed non-editable and integrated exact-head qualification before completion. PRs #582 (`354dc5ae6`), #584 (`175e414c4`), and #594 (`0b14013ea`) landed on `main` via Mega-Wave 2 PR #595 (`69ec4940c`) with full CI passing; verified locally on Linux against the non-editable wheel `literate_ai-1.4.0-py3-none-any.whl` (`sha256:d59d4d52d9abb84e43440fdcc8ff1c7b607ec298476514c7f1abf1c01ef3c322`, installed distribution identity `sha256:212711504e14022731e6d072dab164ed185e65d7dff91c7e29dcd162c0e6d8fa` unchanged before/after) across all 21 maintained v1 and v2 retained Cargo test modules (90 passed, 97 subtests passed, 0 failed, 0 skipped).

### [x] WORKER-GPU-MEMORY-002 — Qualify permission-text NVIDIA memory observations after command-worker integration

- **Release target:** 1.4.0
- **GitHub issue:** [#275](https://github.com/jordanhubbard/literate-ai/issues/275)

- **Priority:** P1
- **Owner:** Execution-worker capability serialization and qualification; PROJECT Goals 1 and 4
- **Direction:** Complete issue 275 on 1.4 without guessing unavailable GPU capacity or weakening hardware requirements.
- **Conclusion:** Audit the landed numeric-only serializer against retained failing and repaired native observations through the same content-identified command catalog. Preserve the original issue 44 closure and broader COMMAND-WORKER-001/native/release acceptance boundaries.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Verify original native failure and repaired probe share the exact command catalog identity; compare the landed serializer and required GPU-memory refusal behavior.
- **Evidence:**
  - [x] Run current serializer and hardware-compatibility regressions through the managed Make harness; independently reconstruct source-bound native observations and record exact-main CI, then reconcile the bounded issue only after all evidence passes.

- **Decisive qualification:** [Exact-route evidence audit](../../../verification/gpu-memory-command-route-qualification.json) reopens the retained original `worker.probe_malformed` failure and repaired native probe. Both bind command catalog `sha256:b69352f8581230c398c74abd236d1a6f8f127f0ed75892281aa5a5fc72469fff`; the repaired typed observation catalog independently reconstructs to `sha256:886303967384f0cdc227a2b0eae869aad3bfc2537fa6df94743236a0c6a0be8a`, retaining one NVIDIA device with memory null. Current contract checks accept the observed device without a VRAM minimum and refuse a positive minimum. The Linux serializer is byte-identical to landed implementation `5d785f64728f285b4bf07cbbdb4bd3e287bb576f`, an ancestor of main `072d66e81eff85f58515a09d93d19528499a5ec1`; exact-main CI 41740063437 passes. Fresh managed `make python-check` selection passes all seven worker-capability cases, including actual shell serializer inputs for permission text, unavailable, numeric and failed-query values. This audit reopens original native evidence rather than claiming a fresh native dispatch; it neither guesses physical GPU capacity nor closes COMMAND-WORKER-001, native Component/SDK/package or release qualification.

- **2026-11-04 combined current-main/guard integration preparation (pending review):** Preserve the separately qualified HCI `f146a2d69da2cc3d6e96194ee8a98c6b7f905f69` and GPI `d597f77ad0bba0ab5aa2e18680da1c726bdd0bf0` commits and evidence while composing current main `70cf6b20a152953fa01764086ef90b12e3147d94` through normal history. Keep the complete GPI production guard source, HCI installed freshness journey, upstream real-CAS SDK batch and owned HTML publication-race controls, workflow pin renewal and blocker-composition verification record. The new test/document/workflow union still requires independent review, canonical authority checks, one fresh required full gate and exact-head platform checks. The running root Python/Git-readiness branch and its 45-goal union will be added only after its own gate and commit; neither its source nor the immutable P0 GPI artifact is changed here. Prior qualification does not qualify this combined union, native PACKAGE, browser behavior or complete issue scope.

### [x] PYTHON-LIBRARY-IMPORT-001 — Preserve isolated standard-library imports in Python library qualification

- **Release target:** 1.4.0
- **GitHub issue:** [#306](https://github.com/jordanhubbard/literate-ai/issues/306)
- **Next action:** Close issue #306 after this roadmap change merges. Keep broader draft PR #313 separate.

- **Priority:** high
- **Owner:** framework core / Python library import driver
- **Direction:** Include newly filed GitHub issue #306 in 1.4 and make ordinary Python standard-library imports work during exact-artifact execution qualification.
- **Conclusion:** Main commit `328261aac` retains the isolated `-I -S -B` launch and prepends the sealed export source, preserving standard-library imports and the exact artifact module-origin check. The exact source tree in PR #318 equals post-merge main `be1bf57b8`; its noneditable installed wheel passed the real Python library command journey. Post-merge main CI run `42124478195` passed at `be1bf57b8`.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Record issue #306 and the 1.4.0 release goal before implementation.
  - [x] Retain interpreter standard-library paths when importing the exact sealed Python library.
  - [x] Exercise a real Python library importing dataclasses, typing and __future__, and retain ambient-package and module-origin refusal coverage.
- **Evidence:**
  - [x] Real isolated native Python build/test/import journey passes with standard-library dependencies.
  - [x] Foreign capability origins and ambient third-party-only imports remain refused.
  - [x] Independent source review, canonical pins, full python-check and exact installed qualification passed through PRs #308 and #318.
  - [x] Verify post-merge main CI at `be1bf57b8` (run `42124478195`) before closing issue #306.

- **Source development evidence:** The real generated Python library first reproduced the `dataclasses` import failure. Prepending source alone then exposed an ambient-dependency admission regression in the legacy command path. The corrected legacy EXECUTE projection uses isolated, no-site, no-bytecode startup and retains the interpreter standard-library paths; managed Python profiles keep their existing launcher. All four Standard command-projection cases pass, including real build/test/import, ambient-only dependency refusal, foreign module-origin refusal and missing-symbol refusal (report SHA-256 `a4d0fed1032fcd11c811c4d30813a3a2c957a41579ed0e8a16afe07e099aea4d`). Independent source review passed. The subsequent noneditable PR #318 wheel from the same source tree as current main passed this journey outside the checkout; PR #318's exact-head full CI passed at `9a73a680`. Post-merge main CI run `42124478195` passed at `be1bf57b8`.

### [x] GIT-TOOL-CAPABILITY-001 — Align Git tool readiness with required checkout capabilities

- **Release target:** 1.4.0
- **GitHub issue:** [#305](https://github.com/jordanhubbard/literate-ai/issues/305)
- **Next action:** Close #305 after this completed baseline/evidence record lands and its post-merge checks pass; full 1.4 release qualification remains open.

- **Priority:** high
- **Owner:** framework core / declared host tool prerequisites
- **Direction:** Include GitHub issue #305 in 1.4: baseline readiness must reject Git and Git LFS tools missing commands the framework actually uses.
- **Conclusion:** Actual qualification exposed Git LFS 3.0.2 lacking ls-files --json and older Git failing the narrow command-scoped foreign-ownership trust control. Private task tool upgrades restore those jobs but do not fix reusable readiness. Preserve exact LFS content checks and narrow ownership assertions.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Record issue #305 and the 1.4.0 release goal before reusable implementation.
  - [x] Declare and enforce compatible Git and Git LFS capability/version requirements consistently in readiness, worker templates and remediation.
  - [x] Keep exact LFS object/size verification and command-scoped safe-directory trust unchanged.
- **Evidence:**
  - [x] Unsupported installed tools refuse readiness with actionable remediation.
  - [x] Supported tools pass genuine checkout/LFS JSON and foreign-ownership controls.
  - [x] Independent source review, full python-check and installed worker readiness pass.

- **Baseline source progress:** Both canonical and packaged-template SBOMs now require Git >=2.43,<3 and Git LFS >=3.2,<4. Native Git 2.43 passes the foreign-owned framework staging control with a disposable config carrying exact source and `.git` trust into the child Git process. An unrelated source remains refused and operator config remains unchanged. Aligned FreeBSD Git 2.56 and Git LFS 3.8.1 pass genuine checkout and LFS JSON controls. Canonical bootstrap enforces these constraints; the authored worker repair checks the selected executables and reports incompatible versions with a declared-install remedy. Host-install and public CLI controls pass. The original pending source, integration and installed-readiness requirements are reconciled below; previous installed versions remain historical.
- **Direct-checkout progress:** The checkout skill now probes `git lfs ls-files --json` in an empty local repository before adding a remote or fetching. A real subprocess wrapper that returns the unsupported-flag error is refused with an alignment instruction before source acquisition; the existing exact object/size and unresolved-pointer checks remain in place. Four local Git/LFS controls pass. After `litai worker align --all`, the aligned `mudflap-freebsd` worker reported Git 2.56.0 and Git LFS 3.8.1 and passed the same four native checkout controls plus the exact command-scoped foreign-ownership case. The initial local Git 2.43.0 foreign-ownership failure remains retained; the later source/binary recheck below passes without global trust changes. Changed-skill admission, documentation and lint checks pass. The completed source review, source gates and installed-wheel worker proof are recorded below.

- **Integration acceptance (2026-11-08):** Commit `dcd33ba4a` records independent source/TCB/authority review by `review_pr239`; the later [reviewed integration](https://github.com/jordanhubbard/literate-ai/pull/353#issuecomment-6717549295) covers scoped Git staging. Canonical and packaged baselines agree on Git >=2.43,<3 and Git LFS >=3.2,<4. The complete canonical source gate at `c5dc8f25a` passes 2,639 cases with 119 declared skips and zero failures; runtime, scripts, Flavors, skills, schemas and workflows remain unchanged at main `2c6c2431d`. All 27 jobs pass at [post-merge main `1d4238d7a`](https://github.com/jordanhubbard/literate-ai/actions/runs/42449444068), including the public readiness/declared-repair protocol control. The [sanitized installed record](../../../verification/git-tool-installed-worker-readiness-main1d.json) binds the exact CI wheel and closed 38-wheel native Linux installation: supported real Git 2.56/LFS 3.4.1 align; version-response wrappers for unsupported Git/LFS produce two actionable incompatible findings. Five genuine native checkout/LFS/trust controls pass with zero skips, and their original native text log is retrieved and rehashed separately from its controller JSON summary. Exact LFS object/size, unresolved-pointer and pre-fetch unsupported-JSON refusal remain exercised; intended foreign-owned staging succeeds while unrelated ownership refuses and operator configuration stays unchanged. The current Git 2.43 binary also passes the corrected narrow trust control. This completes the reusable baseline goal; the protocol fixtures do not claim an OS package-manager upgrade, production containment or complete 1.4 qualification.

### [x] RUST-HARNESS-DEPS-001 — Execute reviewed offline Rust library verifier dependencies

- **Release target:** 1.5.0
- **GitHub issue:** [#217](https://github.com/jordanhubbard/literate-ai/issues/217)
- **Accepted design:** [ADR 0056](../../decisions/0056-reviewed-rust-library-harness-dependencies.md), explicitly accepted on 2026-11-03.
- **Next action:** Complete (reconciled onto `main` with owned-command guard budgets, native observer pairing, inventory/capability refusal isolation, verifier completion-file sessions, full critical/E2E/native controls, fresh noneditable installed-wheel qualification, and exact-head integrated PR CI).

- **Priority:** P1
- **Owner:** Framework library acceptance, native Cargo source custody and qualification capture; PROJECT goals 1, 4 and 5
- **Direction:** Implement accepted ADR 0056 and included issue #217 without weakening independent acceptance or changing v1 behavior.
- **Conclusion:** Add an explicit Rust-only oracle v2 binding exact reviewed registry declarations, sibling lock bytes, complete provisioned source/configuration custody, native tools and finite budgets; run offline locked resolution and actual cases, then reopen the same versioned evidence. FreeBSD SDK and Daemonarchy execution remain higher priority.
- **Depends on:** none
- **Completion prerequisites:** none
- **Native development evidence:** All six selected native Linux ARM64 cases passed with zero skips and zero failures in the canonical Make gate (246.817 seconds). The actual public lifecycle, offline locked Cargo inputs, own-Cargo path/fixed-Git controls and declared dependency/feature boundaries were exercised. Complete source and native Cargo/rustc identities remained unchanged. The first attempt refused an ambient ancestor Cargo configuration; the successful attempt used a new private temporary directory without changing that configuration or relaxing the production refusal. This is source development evidence, not a complete source, installed-package or release qualification. The durable private dispatch record has SHA-256 `c5a323688d7d4276bf30f2d423a6c5054b60c8cd8b774c6d00d480b80234fe2b`.
- **Fixture isolation correction ([#377](https://github.com/jordanhubbard/literate-ai/issues/377)):** Preserve the once-provisioned fixture Cargo home through subsequent native verifier and public rebuild operations while retaining the normal operator home and exact native tool bindings. Retain the reported failed full gate as a failure; this correction grants no installed, provider or release qualification.
- **Implementation:**
  - [x] Retain the fixture-owned Cargo home after native seed provisioning without changing operator configuration.
  - [x] Add typed reviewed dependency declarations and exact bounded v2 oracle loading while preserving the closed v1 field set and identities.
  - [x] Compose the temporary manifest from closed values and exact qualified library; reuse canonical streaming Cargo input owners and config/tool custody, observe exact resolution/features/source identities, and run offline locked native Cargo under current execution policy.
  - [x] Capture and reopen the versioned oracle, harness, lock, dependency/source/configuration closure, generated manifest, native tools and actual command/case results.
- **Evidence:**
  - [x] Prove with actual Cargo that a synthetic hostile operator configuration invokes its rejecting wrapper, then require the public rebuild to succeed with the fixture home and leave that hostile configuration unchanged. Run affected native controls and fresh whole-source verification; preserve predecessor failure separately.
  - [x] Exercise the public lifecycle with a real serde_json-using verifier and provisioned offline crates, including unchanged v1 positive/refusal behavior and actual incorrect-result refusal.
  - [x] Refuse changed source/lock/manifest/features/registry/configuration, missing or unexpected dependencies, alias collisions, extracted-source/checksum disagreement and exact/over-budget inputs; retain actual command and output failures.
  - [x] Obtain independent source review, canonical driver/documentation records, complete local and exact integrated CI gates, and fresh noneditable installed/native qualification before completion.

- **Installed-wheel and reconciliation completion evidence (2026-12-09):** Reconciled onto `main` without unrelated WinARM/SDLC commits: owned-command guard budgets (`LocalComponentToolBinding.require_command_unchanged()`, #491), native observer pairing across callbacks, `_result_values_differ()` inventory/capability refusal isolation from candidate repair, original verifier completion-file session capture, and private 0700 fixture root + safe `LITAI_TEST_RUST_ARCHIVES` selection. Local verification passed 38/38 critical Rust harness tests (`test_rust_*.py`), 5/5 Windows linker path checks, 6/6 local command adapter smoke tests, 8/8 native E2E Rust harness controls (`test_rust_library_test_driver.py` including real offline `serde_json`, v1/v2 positive and incorrect-result refusals, 128-dep/4096-feature boundaries, hostile wrapper, own-path/fixed-Git graphs, and isolated-home rustup-shim fail-closed refusal), 7/7 native candidate repair controls (`test_native_candidate_repair.py`), fresh canonical driver pin (`sha256:55ed5dea6444c9fcd7fdd8cf89d8296a604078d0bba337518c30b40b6cd9da3c`), documentation-review record (`sha256:5fe1b74fdb1d100c7968d0d0bbf1d0e9b8fb04c8da9e9c61a8c13d7db194eb94`), format/lint/layout/public-export gates, and fresh noneditable `make wheel-check` qualification (`literate_ai-1.4.0-py3-none-any.whl`, `framework_distribution` `sha256:1e3bac87fb7e3bf0192976b4593379473bd33fa0afd43f9050eb6ae86f11c368`, `rust_library_harness.qualified: true`, `receipt_committed: true`, `receipt_sha256: 197c6aeb2aaf3171ae62308bb449c06fc0abb0c8d0fb41f36171ec2f8705fbba`, `synthetic_framework_observers: false`, Cargo 1.83.0 `sha256:49f7f121ee063bf4fbd67235e2ebe05a582b0791691f646286fa4a9bd2d11eda`, rustc 1.83.0 `sha256:88fd16e9b13a24b4c206b6f6f2eb513b0422cc4724ae7c16f92f3052c87c08fb`). Exact-head integrated GitHub CI gates run and pass on the PR head before merge.

- **Fixture correction development evidence:** The same maintained public rebuild control first failed through the actual synthetic operator wrapper (exit 91 and marker; three passes, one failure, two remaining selected cases unexecuted). After preserving the provisioned Cargo home, all six native Rust controls pass with zero skips, including the public rebuild and existing source, checksum, feature, graph and boundary refusals. No operator files, production source or TCB pin changed. The first fresh canonical Python 3.12 source gate completes with root exit zero: 2,655 passed, 119 skipped, zero failures out of 2,774 selected cases, reconciled against every indexed event in all 597 completed groups. Lint, formatting, project/documentation authority, current unchanged driver pin and 181 rendered diagrams pass. See [the development record](../../../verification/rust-fixture-cargo-home-development.json). Final review then corrected JSON surrogate escaping in the new Cargo configuration and gave the actual wrapper a path containing a space, accented letter and non-BMP character; the final-byte fresh whole-source gate also passes with the same 2,655 passes, 119 skips and zero failures, including all six native controls using the real Unicode wrapper path. Every indexed outcome matches the report across all 597 completed groups and the root exits zero. Exact PR/integrated CI remains pending; the original reported failed whole gate remains failed.

### [x] ADOPT-BASELINE-COMMANDS-001 — Select reviewed baseline commands for a single adoption root

- **Priority:** P1
- **Release target:** 1.4.0
- **GitHub issue:** [#207](https://github.com/jordanhubbard/literate-ai/issues/207)
- **Owner:** Framework onboarding root-plan selection and baseline execution; PROJECT Goal 1
- **Direction:** Issue #207 requests explicit baseline command selection for a Cargo workspace without editing Cargo.toml or splitting one repository into artificial Components. The issue is included in 1.4.0.
- **Conclusion:** Extend the existing identity-bound root-plan command route to one selected root. Keep complete source ownership, real detected roots, explicit baseline acknowledgement, currentness and honest selected-command evidence; do not infer broader test coverage or invent skipped execution. Existing implicit and multi-root behavior remains supported.
- **Depends on:** none
- **Completion prerequisites:** none
- **Historical development checkpoint:** Integrate the independently reviewed single-root override and
  nonempty bundle-reader support into the current source union, preserving all
  unselected detected phases and their complete planned rows. The fresh focused
  development run passed all 17 existing onboarding/root-plan, adoption, component
  and input-read cases without skips; its public Cargo journey used the actual
  quarantined baseline and canonical baseline/lift-shift artifacts. The coherent
  empty-bundle refusal and concurrent-source preservation controls remain required.
  This exact-snapshot focused result does not qualify the combined source or close
  issue #207. Independent composition review, renewed canonical records, the fresh
  full source gate and installed/platform qualification remain pending. Earlier
  failed development attempts remain failure evidence.
- **Implementation:**
  - [x] Support a nonempty explicitly selected root set, including a single repository root, through the existing reviewed plan and transaction.
  - [x] Document scoped Cargo baseline commands and unchanged stale-plan, source-ownership and execution requirements.
- **Evidence:**
  - [x] Use a real public Cargo workspace adoption: the default broad test fails, the explicitly reviewed scoped test passes without manifest mutation or artificial splitting, and only selected commands are credited.
  - [x] Reject an empty selection, incomplete ownership, invalid or changed commands and stale acknowledgement before execution; renew focused/full/installed qualification and independent review before landing.

- **Completed integration acceptance (2026-11-08):** All six scoped implementation/test files remain byte-identical to independently reviewed `2b9c392d9` (reviewer `/root/review_worktree_discovery`, packet `e9f461ceee144d6d0b19524555e835eef9f7df9fc0d48d9b98618504c1aa860c`). Exact integrated main `cad30c4e7` passes all 27 jobs in [run 42488156657](https://github.com/jordanhubbard/literate-ai/actions/runs/42488156657) and its website gate. The maintained real Cargo adoption control passes on native Windows and both macOS Python cells. A fresh closed 38-distribution native Linux ARM64/Python 3.12 runtime installs the exact current-main CI wheel; actual public CLI planning is read-only, empty/changed selections refuse, the broad Cargo test really fails and the reviewed three-command scoped baseline plus lift-and-shift pass with original source bytes and installed framework identity unchanged. [Sanitized proof](../../../verification/adoption-baseline-current-main-cad30.json) retains source, wheel, distribution, closure, phase and raw-log identities. Only selected commands are credited; the package command lists files. Existing refused and historical checkpoints remain retained. Renewing commands on an already adopted subject, requested separately in #366, is not asserted by this initial-adoption goal.

### [x] WHEEL-RUNTIME-ENV-001 — Isolate wheel runtime creation and installation from Python startup policy

- **Priority:** P0
- **Release target:** 1.4.0
- **Owner:** scripts/wheel_smoke.py installed-wheel qualification
- **Direction:** Repair the exact 1.4 core CI installed-wheel failure while retaining strict RECORD containment and genuine noneditable provenance.
- **Conclusion:** Ambient Python bytecode and startup selectors must not cross the isolated runtime seeding, wheel build or pip installation boundaries. Use the canonical copied-runtime builder in a sanitized child, preserve package-index/proxy policy and verify real pip plus framework RECORD custody; do not weaken canonical bootstrap validation.
- **Depends on:** none
- **Completion prerequisites:** none
- **Current action:** Land the completed evidence reconciliation. The reviewed correction and actual same-wheel safe/unsafe-cache controls are qualified on native Linux, macOS and Windows; final release-candidate qualification remains separate.
- **Failure evidence:** Exact core commit `426b71ec` CI run
  [41943200622](https://github.com/jordanhubbard/literate-ai/actions/runs/41943200622)
  rejects recorded framework bytecode under the invoking checkout's `_build/pycache`
  instead of the temporary installed prefix. Ubuntu 3.11/3.14 and macOS 3.11 expose
  the same containment refusal. These failures remain unqualified.
- **Seeding boundary:** CPython 3.14.10's
  [venv child launcher](https://github.com/python/cpython/blob/v3.14.10/Lib/venv/__init__.py#L411-L428)
  forwards most caller environment; its
  [ensurepip subprocess](https://github.com/python/cpython/blob/v3.14.10/Lib/ensurepip/__init__.py#L59-L81)
  keeps isolation only when already selected. Invoke the unchanged canonical copied
  runtime builder in a sanitized child instead of mutating process-global state.
- **Implementation:**
  - [x] Sanitize isolated child Python startup selectors consistently without process-global environment mutation.
  - [x] Seed copied runtimes through the existing canonical builder under the same sanitized environment.
  - [x] Exercise actual candidate wheel install and canonical record reopening with positive and escaping-private-cache controls.
- **Evidence:**
  - [x] Preserve exact 426 CI failure, raw logs, artifact hashes and all remaining original matrix outcomes.
  - [x] Independent source review, meaningful actual install/reopen regression and fresh exact-head full qualification must pass before completion.

- **Completed native acceptance:** [Retained verification record](../../../verification/wheel-runtime-startup-main1d.json) binds all five installed-wheel cells from exact post-merge main `1d4238d7a`, full CI run `42449444068` (27 successful jobs). Linux 3.11/3.14, macOS 3.11/3.14 and Windows 3.12 each check actual seeded pip and framework RECORD containment in the safe runtime; the same-wheel counterexample reproduces escaping pip/framework bytecode and receives the unchanged canonical refusal. Every qualified wheel archive was downloaded, matched to its provider digest and reopened to match manifest revision, exact wheel bytes and native gate identity. The six environment-boundary functions and RECORD probe match independently reviewed `2b9c392d9`; current relevant source/tests also match the fresh 2,758-case whole-source gate (2,639 passed, 119 skips). All four original core-run failures, their raw-log hashes, every original matrix outcome and the provider artifact inventory remain retained. No failed predecessor or old wheel is relabeled as final 1.4 release qualification.

### [x] LIBRARY-EXPORT-ORDER-001 — Verify JavaScript export maps without JSON key-order dependence

- **Priority:** P1
- **Release target:** 1.4.0
- **GitHub issue:** [#314](https://github.com/jordanhubbard/literate-ai/issues/314)
- **Owner:** Standard JavaScript library import verifier; PROJECT Goals 1 and 4
- **Direction:** Accept an exact declared export map regardless of JSON insertion order while rejecting every missing, additional or incorrect mapping.
- **Conclusion:** PR #318 merged the exact own-key comparison at main commit `be1bf57b8`. Required target, symbol, import, dependency and path-custody checks remain in place. Exact-head review CI, installed-wheel controls and post-merge main CI run `42124478195` passed.
- **Depends on:** none
- **Completion prerequisites:** none
- **Next action:** Close issue #314 after this roadmap change merges. Keep draft PR #313 separate from this bounded fix.
- **Implementation:**
  - [x] Integrate and independently review the exact own-key comparison and retain all import, dependency and path-custody refusals in PR #318.
- **Evidence:**
  - [x] Run managed real-import controls, installed non-editable wheel qualification, full required regression and exact-head PR CI at `9a73a680` (run `42115849519`).
  - [x] Verify post-merge main CI at `be1bf57b8` (run `42124478195`) before closing issue #314.

### [x] LIBRARY-IMPORT-ISOLATION-001 — Isolate generic Python library imports from ambient dependencies

- **Priority:** P1
- **Release target:** 1.4.0
- **GitHub issue:** [#316](https://github.com/jordanhubbard/literate-ai/issues/316)
- **Owner:** Standard generic Python library verifier; PROJECT Goals 1 and 4
- **Direction:** Reject undeclared Python modules supplied only by ambient PYTHONPATH while preserving standard-library and declared artifact imports.
- **Conclusion:** PR #308 merged the generic Python library verifier's `-I -S -B` launch at main commit `328261aac`, with a public command-projection regression for an ambient-only dependency, standard-library import and artifact-origin check. The noneditable wheel installed from PR #318's exact source tree passed the same real command journey; PR #318's tree equals post-merge main `be1bf57b8`. Post-merge main CI run `42124478195` passed at `be1bf57b8`.
- **Depends on:** none
- **Completion prerequisites:** none
- **Next action:** Close issue #316 after this roadmap change merges. Reconcile broader draft PR #313 separately without regressing this boundary.
- **Implementation:**
  - [x] Isolate generic Python verifier startup and add ambient-dependency refusal in main at 328261aac.
  - [x] Preserve the isolated launch, standard-library positive, artifact-origin check and ambient-dependency refusal through PR #318's merge at `be1bf57b8`.
- **Evidence:**
  - [x] Run managed positive and negative controls, independent integration review, noneditable installed-wheel journey and exact-tree PR CI through PRs #308 and #318.
  - [x] Verify post-merge main CI at `be1bf57b8` (run `42124478195`) before closing issue #316.

### [x] LIBRARY-IMPORT-COMMAND-001 — Fit complete library import authority in bounded verifier commands

- **Priority:** P1
- **Release target:** 1.4.0
- **GitHub issue:** [#330](https://github.com/jordanhubbard/literate-ai/issues/330)
- **Owner:** Standard library command projection; PROJECT Goals 1 and 4
- **Direction:** Project every declared library import mapping and the complete typed surface identity within the finite verifier command, without dropping a capability or weakening import, export, dependency, path or artifact custody checks.
- **Conclusion:** The bounded complete-mapping projection landed through PR #331. Every verifier mapping and the complete typed surface identity are preserved within the finite command budget; oversized mappings still refuse.
- **Depends on:** none
- **Completion prerequisites:** none
- **Next action:** Land this evidence reconciliation; issue #330 is already closed. Final 1.4 release qualification remains separate.
- **Implementation:**
  - [x] Retain every capability, module and symbol mapping and bind the complete surface identity; preserve the finite oversized refusal.
  - [x] Preserve newer main's Python import isolation, Rust harness compiler authority and other lifecycle guards while extracting only the projection from PR #313.
- **Evidence:**
  - [x] Reproduce current-main failure and pass complete 51-capability, interface-change and oversized controls.
  - [x] Run real import positive and negative checks, managed regressions and a noneditable installed-wheel journey.
  - [x] Obtain independent source review, canonical pins and full exact-head supported-platform CI.

- **Source development evidence:** The 51-capability fixture on main `dbe7eeb4b` raises `standard_command.library_import_surface_oversized` before package verification. The focused projection passes four managed import-command controls, including a real 51-module JavaScript package with missing, wrong, extra, dependency and escaped-target refusals; five existing Standard command-projection smoke controls pass across Python, JavaScript and Rust. Ruff lint and format checks pass. The reviewed lifecycle-driver pin is `sha256:2e4a0c67e49629db37789e746f96d8443c062d0450fa6a502df2ad74a3e01e1c`. This is an import-command projection failure, not evidence that the library's own tests fail.

- **Completed acceptance:** [Retained verification record](../../../verification/library-import-command-main1d.json) binds the independently reviewed integrated source, fresh 2,758-case source gate (2,639 passed, 119 skipped), and exact post-merge main `1d4238d7a` full CI (27 successful jobs). A new native Linux x86_64/Python 3.12.3 run against its noneditable wheel passed all four maintained import controls with no skips, including real Node execution of all 51 mappings and export/symbol/dependency/path refusals. Installed canonical distribution identity was unchanged before and after; the production module and maintained tests remain byte-identical on this evidence-only branch. The original pre-fix oversized failure remains development evidence; none of these results is relabeled as final-release qualification.

### [x] GO-001 — Restore buildable Go runtime tests and source custody

- **2026-11-08 macOS CI availability gap (resolved below):** Exact-main full CI `42449444068` at `1d4238d7ae55a513c3b9e0bf71ffa8553b759e6d` is green overall, but its retained case logs show all seven `GoRuntimeSourceTests` skipped on macOS Python 3.11 because `go` was absent from PATH. The same seven cases pass on Linux and native Windows. The [case-level audit](../../../verification/go-main1d-ci-availability.json) retains the exact artifact hashes and outcomes. Provision pinned Go `1.27.3` through official setup-go `v7.0.0` commit `b7ad1dad31e06c5925ef5d2fc7ad053ef454303e` throughout the macOS qualification job and require canonical toolchain preflight before collection. Its Python 3.11 group 1 and Python 3.14 smoke cell select the seven Go controls. Keep the ordinary optional local guard and all source, compiler-input, mutation and offline-package refusals unchanged. Actual non-skipped exact-head macOS outcomes and post-merge reconciliation remain required; the green matrix alone does not close this goal.

- **Native macOS fixture correction (2026-11-07):** The exact `c072d74a3` full source run on macOS ARM64/Python 3.14.7 stopped after 744 started cases (35 reported skips) at the direct Go graph control. Its fixture supplied a raw temporary path while Go reported the canonical `/private/var` path, so the unchanged source-boundary guard correctly refused. Canonicalize the fixture root before creating its source and caches. Preserve the failed native run and exact unchanged 5,286-input source snapshot; the corrected seven-case native replay passed against the frozen production source with the original snapshot unchanged. Renewed full current-head qualification remains required before closure.

- **Priority:** P1
- **Release target:** 1.4.0
- **GitHub issue:** [#324](https://github.com/jordanhubbard/literate-ai/issues/324)
- **Review:** [#325](https://github.com/jordanhubbard/literate-ai/pull/325)
- **Owner:** Go Flavor, generation prompt, Standard commands, and guarded Go builder
- **Direction:** Generate a normal compiled Go runtime-test source file and keep its real assertions in the native artifact.
- **Conclusion:** The required _test.go file cannot be imported by go build; make the local test package buildable and verify its actual compiler consumption without external packages or dependency downloads.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Align the Go specification, skill, command profile, generation prompt, template, and copied lab projects on one buildable runtime-test file.
  - [x] Verify the guarded builder compiles and records the declared local test package under offline Go toolchain settings, refusing hidden or unsafe source.
  - [x] Exercise the locked Standard command path and the ordinary Make build-system path.
- **Evidence:**
  - [x] Retain the real _test.go compiler failure, positive native build, mutation failures, missing or hidden source refusal, and external-package refusal.
  - [x] Validate source indexing, compiler-consumed files, artifact provenance, project/template authority, and noneditable installed-wheel execution after source removal.
  - [x] Pass exact-head platform CI and independent source review before merging and closing issue #324.

  Historical pre-integration qualification: PR #325 at `aed471d4` carries the implementation. Seven repository-managed
  compiler controls and the locked Standard command journey pass; eight Go
  controls pass against a noneditable installed wheel outside the checkout.
  Root and six copied lab projects validate, and `make wheel-check` passed from
  clean `aed471d4` with Python 3.12 selected consistently. The exact-head
  hosted matrix and independent review remain open. A real Standard Go+Make
  command journey compiles and runs the artifact with the native assertions.
  Full-platform run `42245813631` at `86a8caf4` exposed two Windows conformance
  harness failures in tests shard 2/3: the isolated cold Go build exceeded the
  test's 60-second process deadline and left its temporary artifact locked during
  cleanup, and the Make fixture passed an unquoted Windows Go path through Bash.
  The focused repair bounds Go conformance builds at five minutes and quotes the
  fixture's language tool path; both affected real Go journeys pass locally on
  Linux ARM64. The Windows rerun and independent review remain required.

- **Completed integration acceptance (2026-11-08):** PR #367 lands the pinned Go 1.27.3 macOS provisioning and pre-collection preflight as `25c1485e4`. Exact integrated main `cad30c4e7` passes all 27 jobs in [run 42488156657](https://github.com/jordanhubbard/literate-ai/actions/runs/42488156657) and its website gate. Rehashed provider archives and exact per-case records prove all seven native Go controls pass without skips on macOS Python 3.11 and 3.14, Linux Python 3.14 and native Windows Python 3.12; both formerly failing Windows locked-Standard/Make conformance journeys also pass without skips. Scoped source/test bytes match the [independent 2f source review](https://github.com/jordanhubbard/literate-ai/pull/353#issuecomment-6717549295). A fresh closed native Linux ARM64/Python 3.12 runtime executes all seven controls from the exact current-main noneditable wheel with Go 1.27.3, no skips, and unchanged distribution identity. Separate retained direct-compiler records reproduce the old filename failure, successful compiled cases and application execution after source removal, and actual application/assertion mutation failures. [Sanitized source, artifact and native proof](../../../verification/go-runtime-current-main-cad30.json) preserves every original failure boundary; this bounded capability completion is not complete 1.4 or production-containment qualification.

### [x] RELEASE-COLLATERAL-001 — Refresh all user-facing documentation and collateral for each release

- **Priority:** P0
- **Owner:** release-project skill, 1.4 release collateral and user documentation
- **Direction:** Make a complete release-specific refresh of README, release notes, introductions, instructional video, slides and other user-facing collateral a standard release checklist obligation; replace 1.3.1 and AI Unprompted framing in current 1.4 surfaces.
- **Conclusion:** Require a source-revision-bound inventory and editorial review of every current user-facing surface before release preparation, with regenerated media and presentation artifacts, checked links and claims, and explicit archival treatment for historical 1.3.1 or conference material. Preserve truthful published 1.3.1 history until 1.4 is published; do not relabel old artifacts as new.
- **Depends on:** final 1.4 feature and release scope
- **Completion prerequisites:** none
- **Release target:** 1.4.0
- **Plan:** [1.4 release documentation and collateral refresh](../../roadmap/1.4-release-collateral.md)
- **Current-main link repair:** Extract the already-reviewed canonical GitHub link from PR #458 for the static existing-repository review. Its relative Markdown link is copied unchanged into the HTML site and breaks website CI. Verify the complete rendered site; keep all other final-candidate collateral work open.
- **Next action:** Complete post-publication root `README.md` latest-release update from verified GitHub release metadata during `1.4.0` release step 7 (`verify-published`).
- **Implementation:**
  - [x] Add the reusable release-project checklist gate and the 1.4 inventory covering release notes, root and user READMEs, getting-started and introduction pages, tutorials, video scripts and rendered media, captions, slides, speaker notes, download pages and linked collateral. Keep the generated-project release skill byte-identical to the framework catalog copy (#340).
  - [x] Refresh all current material from the final 1.4 candidate source and preserve prior release or event material only as labeled history. Regenerated `docs/presentations/literate-ai-manager-overview/` PPTX (`sha256:032cb6e72db54dfe1c74b7c9bd6c1fe98b16d0d6b1b8dba007d27037f977dcde`) and DOCX (`sha256:36ad70c28543c8b58de8ff7d40015fc115dfaa7998f32b44b058236abc80ca06`) with live verified counts, merged via PR #557 (`e0d72dd7d`), and published in-place to both stable Google Workspace resources (`receipt sha256:158c6e3dece25f62f7aa9f8061e1fa19df31d7bd482768e99f4b9758ebecc3c0`).
- **Evidence:**
  - [x] Review inventory and changes against final 1.4 source; verify rendered docs, slides, links, and published Google Workspace export-back (26 slides, 26 notes, 73 narrative headings, 11/11 `verify_document_pair.py` scenarios, `Documentation and presentation integrity` CI pass on PR #557); retain only clearly labeled historical 1.3.1 and AI Unprompted artifacts. Post-publication root README latest-release update executes in `1.4.0` release step 7.

### [x] SOURCE-MODULE-VARIANTS-001 — Preserve JavaScript and TypeScript module source in inert conversion

- **Priority:** P1
- **Release target:** 1.4.0
- **GitHub issue:** [#328](https://github.com/jordanhubbard/literate-ai/issues/328)
- **Owner:** source-to-specification inventory and static derivation; PROJECT Goals 1 and 4
- **Direction:** Recognize `.mjs`, `.cjs`, `.jsx`, `.mts`, `.cts` and `.tsx` as language source without executing or rewriting input; preserve safety and test classifications.
- **Conclusion:** The defect reproduced at `be1bf57b8` classified a real `.mjs` source as `other` with no language. The bounded correction extracted from mixed draft PR #313 landed through PR #329; unrelated draft changes remain separate.
- **Depends on:** none
- **Completion prerequisites:** none
- **Next action:** Close #328 after this completion record lands and its post-merge checks pass; complete 1.4 release qualification remains open.
- **Implementation:**
  - [x] Admit the six module and JSX suffixes under their JavaScript or TypeScript language while preserving input paths and bytes. PR #329 at `b49c8652` exercises all six through an installed noneditable wheel outside this checkout.
  - [x] Preserve sensitive, binary, generated, large, minified and test precedence. Repository-managed conversion custody and negative inventory controls pass at `b49c8652`.
- **Evidence:**
  - [x] Run managed source inventory and real inert derivation controls, including refusal to execute source. The exact wheel from `b49c8652` classified and derived all six variants with original bytes unchanged; local Linux ARM64 wheel check and full-platform run 42245817943 passed.
  - [x] Verify independent source review, noneditable installed qualification, exact-head CI and post-merge main CI.

- **Integration acceptance (2026-11-08):** [PR #329](https://github.com/jordanhubbard/literate-ai/pull/329) is merged at `af8485680` through the reviewed [PR #353](https://github.com/jordanhubbard/literate-ai/pull/353) integration. The [fresh automated source review](https://github.com/jordanhubbard/literate-ai/pull/353#issuecomment-6717549295) covers these inventory changes. All 27 jobs pass both at the original exact source `b49c8652` in [run 42245817943](https://github.com/jordanhubbard/literate-ai/actions/runs/42245817943) and at post-merge main `1d4238d7a` in [run 42449444068](https://github.com/jordanhubbard/literate-ai/actions/runs/42449444068). The inventory and four-control test module remain byte-identical at main `9dc36f945`. A fresh native Linux x86_64 / Python 3.12.3 installed run passes all four maintained controls with zero failures, errors or skips: all six new suffixes plus ordinary `.js`/`.ts`, inert static derivation, unchanged input bytes and sensitive/binary/generated/large/minified/test precedence. It uses that main build's provider artifact `13605673772`, wheel SHA-256 `42e4a616381c1e0088cdc88e35877ff9adcd1b7d054abd8361d4a2bb39d325a5`; canonical installed-RECORD identity `sha256:c10c24467a314433feb002e5c71f1b56cdf635502e196b23d628038dfb577e74` matches before and after, with the imported inventory inside the noneditable environment. The installed inventory bytes match current source, and only roadmap documentation changed since that wheel's source. These maintained read-only controls use their fixture origin label without promoting source authority or granting execution. This completes SOURCE-MODULE-VARIANTS-001; all other unchecked 1.4 obligations remain open.

### [x] WORKER-CPU-001 — Measure bounded native Windows CPU pressure

- **Release target:** 1.4.0

- **Current 1.4 consolidation:** Preserve PR #351's reviewed implementation and original native evidence through normal merge with PR #353's qualified fix batch. Add the included CPU goal to the 1.4 manifest, which previously omitted it. A new Windows-only acceptance control uses both the actual local collector and the actual standalone receiver, checks measured samples and required-CPU policy on a single processor-group host, and discloses that the receiver uses a local child in place of SSH transport. Its actual native Windows result is recorded below; Linux/macOS skips do not supply that evidence. Existing thresholds and the explicit multi-group limitation remain unchanged.
- **Native Windows consolidation evidence:** Exact `f159e2d41f7130612bdbb90d58731fa4eb000940`, CI run `42408103227`, completed Windows shard 3, artifact `13588893820`: the JUnit record names the actual native local/standalone-receiver required-CPU case, which passes in 0.503 seconds with no skip. All seven deterministic CPU controls also pass. The artifact's provider metadata independently binds the run and head; aggregate job success alone is not used as per-case evidence. The receiver's SSH transport is replaced by a real local Windows child. Those source results did not by themselves qualify the installed wheel or integrated main; the completed renewal is recorded below.
- **Native installed Windows acceptance passed:** Exact `97e71a233`, CI run `42411067487`, completed Windows wheel job `128519427209`, artifact `13590603036`: the canonical noneditable wheel smoke passes, including the actual native local-collector/standalone-receiver case with no skip and both module origins verified inside the installed environment. The receiver uses a real local child in place of SSH transport. [Sanitized provider/artifact record](../../../verification/worker-cpu-windows-installed-native.json) binds the independently rehashed 4,246,420-byte wheel (`sha256:08a147ff9b1b966c00052fabc21a2bc087b5a53b02e911122d4e2e3288341e03`) and installed framework identity. This closes the native installed-CPU acceptance blocker; separate-host SSH transport remains outside this acceptance. Independent review and the integrated qualification renewal are recorded below.

<a id="worker-cpu-001"></a>

**GitHub issue:** [#348](https://github.com/jordanhubbard/literate-ai/issues/348)

- **Completion prerequisites:** none
- **Historical contribution claim:** NVShawn implemented this item; upstream assignee permissions are unavailable, so the issue records an explicit active claim. No upstream main merge or release is authorized by this contribution.
- **Historical current-main reconciliation intent:** Merge upstream `32411a81` through ordinary history, preserving its documentation-only changes and the exact `0cf600f7` source qualification. Resolve the documentation-marker conflict through the supported review recorder, then run current authority, roadmap and relevant documentation checks. No runtime/test behavior changed on upstream main since the qualified base, so do not repeat the passing full Python suite solely for this documentation successor. Keep the contribution draft and preserve the original failures, installed/native lifecycle limits and unchanged downstream package pin.

- **Current-parent reconciliation intent:** Normally merge actual parent main `576296d4` before further contribution review. It adds accepted child designs and unrelated Git/LFS checkout and installed-status controls, preserving the CPU production source and all frozen `0cf600f7` results. Recompute composed authority through supported recorders; do not relabel the old full suite as current whole-parent qualification or repeat it solely to qualify unchanged CPU code. Maintainer integration PR #354 separately owns its expanded current/native acceptance. Keep this contribution draft and the downstream framework pin unchanged.
- **Current-parent reconciliation result:** Normal merge `efb0f968` preserves all accepted parent obligations and both histories. Both CPU runtime modules remain byte-identical to qualified `0cf600f7`; supported driver and documentation review are current. The parent main's unrelated checkout/status source changes do not acquire this contribution's old full-suite receipt. Maintainer PR #354 owns its own expanded native/current-source integration gates; no duplicate full run or default-branch/pin change is claimed.

- **Priority:** P1
- **Owner:** Framework worker-health native CPU provider
- **Direction:** Use native Windows CPU observations when required pressure evidence would otherwise be unsupported.
- **Conclusion:** Windows GetSystemTimes supplies bounded content-free utilization; retain configured admission thresholds and fail closed on API/counter/processor-group uncertainty. Keep local and standalone SSH receiver behavior consistent, without host-policy mutation or new dependencies.
- **Depends on:** none
- **Implementation:**
  - [x] Add a bounded System32-only native Windows counter adapter and share equivalent local/remote sampling semantics; preserve unsupported multi-group and unavailable-counter states.
- **Evidence:**
  - [x] Deterministic adapter/error/counter/group controls, native read-only Windows smoke and the declared Python check gate; preserve existing pressure-policy refusal semantics. The exact-source full macOS gate below passes; this is not a full Windows-suite claim.

- **Bounded qualification:** Source `3448c061` passes all seven deterministic controls, strict whole-tree lint and formatting. The exact standalone module SHA-256 `fef1cb6b1f690dfa71dc93f004d7289066c390215d1ea25311361fd5113cdcd8` also executes three read-only native windows on Windows/Python 3.12.10: measured 795, 614 and 976 basis points, with process retirement independently checked. The initial command-line transport refused before Python because it exceeded the Windows command budget; unchanged source passed through fixed executable stdin transport. This is counter-provider qualification, not a benchmark or whole-resource admission result. The original controller Python suite stops on the existing foreign-owned Git staging fixture: host Git 2.43.0 refuses the source `.git` path as dubious ownership. The identical failure reproduces through the declared Make target in an isolated unchanged `64415762` baseline; no global trust exception or test suppression is applied. This original failure remains historical, independently of the completed source gate below. Source authority is recorded through the supported documentation/driver review commands, with the test-runner pin unchanged. Documentation dependency/audit and all 22 tooling controls pass; rendering refuses the controller's unavailable browser sandbox, without weakening sandbox policy.
- **Full source qualification:** Frozen `0cf600f70fa4767ca80dd8ec8b5bf9b424f40695` completes canonical `make python-check` on native macOS with two workers, Python 3.14.10, Git 2.56.0, Rust 1.97.1 and sccache 0.19.0. The structured report selects 2,728 cases: 2,599 execute and pass, 129 are explicitly skipped, with zero failures or known failures and no unexecuted selected cases. Its SHA-256 is `57f727a4f2f0c520003a19220cd3c059f233bd7aec942e58367e47a9f1fe478d`; independently collected source/report/log archive SHA-256 is `b2bb2a6f4ed1def8c7581c5b78880e92e2d92a8735fb780db9167c9191b8b11a`. All 5,281 authored inputs match frozen Git bytes, including two declared command-file CRLF representations; source remains unchanged and Git-clean. Native tool hashes and the operator's Cargo configuration remain unchanged. All five bounded phases exit zero with owned groups absent; the controller and private temporary root are independently absent afterward. The first Mac run's SGID assertion failure is preserved: a new temporary root inherited an unrelated group, so the requested SGID mode never existed before invocation. Giving a separate new job root the actual worker UID/primary GID makes the unchanged exact receipt test and then the full gate pass; no product/test assertion, operator directory, deadline or skip policy changes. This qualifies the source gate, not installed-wheel, full Windows, generation/import, native project lifecycle or release acceptance. At that checkpoint, draft [PR #351](https://github.com/jordanhubbard/literate-ai/pull/351) remained unmerged pending its separate review and remaining project gates.
- **Completed integrated qualification:** The [current CPU record](../../../verification/worker-cpu-current-main-cad30.json) binds six whole production/test files and the isolated installed probe to the independently reviewed consolidated source, both original native wheel candidates and current main. Native Windows at `cad30c4e7` passes all eight CPU cases with zero skips; provider-bound XML confirms the actual local/standalone-receiver positive. The canonical noneditable Windows wheel smoke also passes that positive with both module origins inside the installed environment. Exact integrated main `99f3fe196` then passes all 27 CI jobs without skipped jobs, plus its website gate. The receiver uses a real local child, preserving the explicit separate-host SSH transport boundary. Earlier revisions and failures remain retained; this closes the CPU item without granting whole-release acceptance.

- **Current-main confirmation:** Main `a42e27392` passes all 27 jobs in run
  `42523805761`. The [renewed native record](../../../verification/native-windows-current-main-a42.json)
  joins all eight Windows CPU cases with zero skips to the exact fixture source
  and preserves byte equality of the six reviewed CPU production/test files.
  The same run's noneditable wheel passes the actual native local collector and
  standalone receiver required-CPU case with installed origins verified.
  The receiver uses a real local child; separate-host SSH transport and
  uncovered processor groups remain outside this completion claim.

### [x] WORKER-WHEELHOUSE-GLIBC-001 — Resolve compatible glibc floors in cross-platform worker wheelhouse export

- **Release target:** 1.4.0
- **GitHub issue:** [#356](https://github.com/jordanhubbard/literate-ai/issues/356)
- **Reproduction:** The canonical coordinator export for Python 3.12 / `manylinux_2_39_x86_64` refuses its binary download. Against public PyPI, the exact pinned Cryptography 50.0.1 download fails with the 2.39 tag and succeeds with the compatible `cp311-abi3-manylinux_2_34_x86_64` wheel. The newer explicit target is passed literally to pip, excluding lower floors. [PEP 600](https://peps.python.org/pep-0600/) defines compatibility with matching architecture and an equal or newer glibc. Preserve the failed export and both downloader observations; they do not establish installed native acceptance.
- **Development verification:** Fourteen canonical bootstrap controls pass, including actual offline pip selection among synthetic wheel metadata for older/newer libc floors, legacy aliases and a foreign architecture; those fixtures do not claim native ABI execution. The repaired public CLI exports the real pinned framework/dependency closure for CPython 3.12 / `manylinux_2_39_x86_64`: 38 wheels, 12,708,667 bytes, closure identity `sha256:814fd764dc6971b84f4953518cc715e4b6d145abfd3cd0395af6809773a0701e`, with the exact requested target retained. The fresh Linux development suite passes 2,742 selected cases: 2,624 passed, 118 skipped, zero failures. Independent counts cover all 594 completed worker groups, 2,713 case starts and eight fixture-skip events accounting for 29 selected cases. Lint, formatting, documentation rendering and driver checks pass. Initial native installation was interrupted by a provider transfer conflict and HTTP 503; original partial staging and request records are retained. The subsequent verified completion is recorded below. Subsequent current-head CI and integration acceptance are recorded below; complete release qualification remains open.
- **Native closed-bootstrap verification:** [Sanitized native record](../../../verification/worker-wheelhouse-glibc-native-qualification.json) retains the actual Linux x86_64 / CPython 3.12.3 / glibc 2.39 installation of that 38-wheel closure, with every installed distribution checked through canonical offline bootstrap and installed-RECORD identities. All four native extension modules import from the verified environment. The input transfer's conflicts/HTTP 503 remain recorded; explicit append-only recovery verifies the original inode and complete existing byte prefix before finishing the original hash-bound archive. The installed framework then passes its real cgroup-v2 preflight on the original operator-provisioned empty/unfrozen domain leaf, including whole-group OOM, finite CPU/memory/swap/process limits and actual placement/tree-kill descriptor access without writes. The framework artifact remains exact `97e71a233` (wheel SHA-256 `3aa12bb2cecca99b4eac65de84ec39b2c15ca7599c030f7ce101056602f5d479`); the repaired exporter source is `35948118b`. No mount identity is mocked, generated application launched, signed enforcement assertion produced or production grant consumed. This closes the native installation blocker; runtime enforcement, authenticated phase execution, VM/enterprise acceptance and complete production/release qualification remain open.

- **Integration acceptance (2026-11-08):** Fix `35948118b` landed through [PR #357](https://github.com/jordanhubbard/literate-ai/pull/357) and the reviewed [PR #353](https://github.com/jordanhubbard/literate-ai/pull/353) integration. The [fresh automated source review](https://github.com/jordanhubbard/literate-ai/pull/353#issuecomment-6717549295) covers the exact `2f4faf253` candidate, including these production Python changes. Its post-merge main `1d4238d7a` passes all 27 jobs in [full-matrix run 42449444068](https://github.com/jordanhubbard/literate-ai/actions/runs/42449444068). At current main `0e15e86de`, the repaired exporter and its fourteen-control test module remain byte-identical to `35948118b`. Read-back rehashes all 38 archived wheel files, reconciles all 38 native installed distribution identities and four native extension imports with the sanitized record, and verifies the original failed export, failed 2.39 PyPI download and successful compatible 2.34 download. This completes the bounded wheelhouse goal. The original artifact/revision bindings above remain unchanged; SEC-360 phase execution, authenticated evidence, native VMs, enterprise acceptance and the complete 1.4 release remain open.

- **Priority:** P1
- **Owner:** Framework worker bootstrap and dependency closure
- **Direction:** Unblock the existing 1.4 native runner qualification without worker-side indexes or weaker installed-wheel verification; GitHub issue #356.
- **Conclusion:** Expand explicit PEP 600 targets into a bounded ordered list of compatible same-architecture glibc platform tags while preserving the declared target and all closure checks.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Repair coordinator resolver arguments and preserve non-PEP-600 target behavior, target marker evaluation, canonical identities and fail-closed bounds.
- **Evidence:**
  - [x] Reproduce public PyPI failure and compatible older-floor download, then qualify complete native-target closure, rejection of newer floors/foreign architectures, focused regression and required integration gates.

- **Shared 1.4 staging qualification (in progress):** Normal history combines PR #353's Go/import/inventory/Git fixes, PR #354's CPU source and installed acceptance hook, current contributor PR #351 history, PR #355's initial publication journal and PR #357's compatible-floor bootstrap fix. Exact software source `c5dc8f25a` passes the complete Linux gate (2,758 selected; 2,639 passed; 119 skipped; zero failed) with all 596 groups independently reconciled, and its canonical installed-wheel checks pass. All 60 original goals remain retained. The scope audit then identifies the CPU item's missing exact release target; restore `1.4.0` and include newly reported #358 under its active contribution claim, bringing the current manifest to 61 goals. These metadata-only changes do not relabel the earlier source-bound software results. Require current scope/documentation validation and the full remote matrix at the corrected candidate before landing; independent review, post-merge main, full HTML recovery/rerender and all other unchecked goals remain open.

### [x] REVIEW-AUTHORITY-CLI-001 — Expose truthful policy review authority with explicit acceptance opt-in

- **Release target:** 1.4.0
- **GitHub issue:** [#358](https://github.com/jordanhubbard/literate-ai/issues/358)
- **Active contribution claim:** [NVShawn's explicit implementation claim](https://github.com/jordanhubbard/literate-ai/issues/358#issuecomment-6713835521). No human-labeled review has been signed or accepted for the automated fixture. Preserve this work separately from native-Cargo provider qualification and the qualified-child publication mechanism.

- **Priority:** P1
- **Owner:** Specification review and source-acceptance CLI; existing review authority and promotion policy contracts
- **Direction:** Include issue #358 in 1.4 qualification: preserve the human-only default while allowing an explicitly selected authorized-policy reviewer and a separate operator acceptance opt-in.
- **Conclusion:** The core contracts already distinguish human and authorized-policy review, but the public CLI hardcodes human authority. Correct the existing CLI boundary without inventing human review or allowing a review to authorize its own acceptance. NVShawn has an explicit active implementation claim; coordinate the isolated contribution rather than duplicate it.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Expose the existing review authority choice with an explicit actor and independently acknowledged policy acceptance; preserve all signed intent, graph, uncertainty, source and lifecycle bindings.
- **Evidence:**
  - [x] Qualify public CLI serialization and signing, unchanged human defaults, refusal without operator opt-in, explicit opt-in success and tampered-authority refusal; require independent review, installed/native and exact integration gates.

- **Contributor reconciliation:** Preserve PR360 `382cf69c` and its original REVIEW-AUTHORITY-001 intake as this canonical REVIEW-AUTHORITY-CLI-001 goal. The contributor records three public CLI controls and nine existing inverse controls with zero skips at their original subject; an earlier borrowed-editable origin refusal stays historical. This integration preserves the exact runtime contribution through an ordinary merge with the reviewed transport/error batch; no contributor checkout or branch is edited.
- **Current predecessor control:** In a fresh task-owned Make environment, the three maintained authority controls select one failing first method before fail-fast: the old CLI rejects `--authority authorized-policy` as `cli.usage`. No origin guard was relaxed; later selected methods were not executed and are not counted as failed.
- **Completion:** Independent composition review, complete source/wheel qualification, installed policy-only public-console journey and exact-head/resulting-main gates are complete. Actual qualification fixtures remain policy-labeled; human defaults remain contract-test data only.

- **Independent current composition review:** [Source composition record](../../../verification/policy-review-source-composition.json) confirms every added/removed runtime line exactly matches NVShawn's contributed patch, combined with unchanged reviewed root/transport/error behavior. All three maintained public CLI controls pass in the current task-owned Make environment, including signing/identity, default denial, separate opt-in and tampering refusal. Supported driver renewal follows this non-author review; full and installed qualification subsequently passed as recorded below.

- **Current installed/public qualification:** [Exact Linux integration evidence](../../../verification/policy-review-integration-linux.json) binds `309f850b1`, 2,783 selected source cases (2,683 passed, 100 declared skips, no failed/known-failed), every terminal event across 599 worker groups and the complete noneditable wheel gate. All three maintained installed authority controls pass without skips; all 488 framework-module origins are noneditable and the CLI bytes match source/archive. A separate actual installed-console journey signs a policy-labeled review, refuses acceptance without opt-in before target effects, accepts only after explicit opt-in, and rejects authority tampering without changing source, trust inputs or the successful target. Stored review data matches the exact signed decision; no actual human approval or host application execution is claimed. Independent review/driver renewal and fast/docs gates pass; exact-head/resulting-main integration subsequently passed as recorded below.

- **Verified landing:** [Resulting-main record](../../../verification/policy-review-resulting-main.json) binds PR #415 review head `6b9e69d33` and resulting main `69cb8eb03` to all 27 successful jobs in each full remote matrix. Source, scripts, tests and schemas are byte-identical to qualified runtime `309f850b1`. Issue #358 is closed with the exact evidence. This completes this CLI goal only; the full 1.4 release and all other unchecked goals remain open.

### [x] PROJECT-ID-001 — Migrate adopted project identity through a reviewed transaction

- **GitHub issue:** [#361](https://github.com/jordanhubbard/literate-ai/issues/361)

- **Priority:** P1
- **Release target:** 1.4.0
- **Owner:** Framework adopted-project lifecycle
- **Direction:** Support an explicit canonical project identity rename without rewriting historical producer evidence.
- **Conclusion:** Plan and acknowledge a lifecycle-locked identity migration that binds prior state and project bytes, refuses qualified conversion until independently renewed, and requires a new receipt for the renamed subject.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Add a typed read-only rename plan and acknowledged compare-and-swap apply with durable rename lineage.
  - [x] Expose the operation through the project CLI and document retained-source renewal and interruption behavior.
- **Evidence:**
  - [x] Resolve the original exact PR421-head GitGuardian finding (two reported secrets) and retain accepted security evidence; successful main CI alone does not resolve that check.
  - [x] Exercise normal migration, stale plan, changed conversion/source, metadata path and concurrent change refusals.
  - [x] Verify historical bytes remain unchanged, old receipts refuse, and fresh renamed retained qualification succeeds.
  - [x] Run current framework Python, formatting, lint and required review gates.

- **Local qualification:** The complete current framework gate selects 2,773 tests: 2,685 pass and 88 retain their declared skips (four-worker run, 1,883.191 seconds). All 15 focused identity-migration E2E controls pass, as do the 603-test smoke gate (600 pass, three skips), lint/format and repository/documentation/driver/runner/skill checks. Earlier documentation-inventory refusals and an eight-worker ancestor-device identity refusal remain retained; the unchanged 24-case retained-runtime module and the complete fresh four-worker gate both pass afterward. No admission guard was relaxed. Installed-wheel/exported-HEAD proof, protected exact-head CI and main landing remain pending.

- **Windows history observer correction:** Native Python 3.12 reads the same immutable file with equal device/file IDs, size, modification time and canonical content, but descriptor `ctime` differs from pathname `ctime`. The history reader now checks before/after stability separately for each observer and uses the existing conversion-store native identity binding, retaining timestamp-change refusal. A deterministic cross-observer regression and the two-rename native control exercise this path. All 16 focused tests pass on macOS; fresh native Windows, whole Python and installed-wheel gates remain required after the correction.

- **Release integration:** PR [#364](https://github.com/jordanhubbard/literate-ai/pull/364) landed as `b88563b9cdf2b23a8978c9cf70a3afd63116d76a`; the first stable 1.4 minor candidate must contain current main. The release-goal manifest therefore includes this existing item for 1.4.0. The parent checkbox remains open: the PR reports newer native results than the retained local checkpoints above, which need source/artifact binding and independent verification. Exact PR-head `98bb737a1` run `42466522596` passed attempt 5 with 11 successful jobs and two expected profile skips; its earlier failed attempts remain failed. This is PR coverage, not the full native platform matrix. Exact current-main CI run `42481507994` is in progress; its predecessor run `42480917934` was cancelled. Next: verify retained native Windows/macOS/Linux install and migration controls, independent source review and exact post-merge platform CI before closure. No successful release or completed native acceptance is inferred from landing alone.

- **Installed migration qualification in progress:** A separate noneditable wheel journey now authors a real five-file Python application with two unit tests and actual Make build/package artifacts. Through the public installed console and genuine Standard binding, the first native Linux alpha→beta→gamma run preserves all three adoption records, both rename records and source bytes, refuses missing acknowledgement and old receipts, and publishes fresh retained-parity receipts after each rename. The new maintained `tests/support/installed_identity_migration_journey.py` is wired into the complete wheel gate, including native Windows/macOS cells. Exact software `ebd97fc2f` now passes the complete native Linux ARM64/Python 3.12 source suite (2,783 selected, 2,683 passed, 100 declared skips; all 599 raw worker groups reconciled) and whole noneditable wheel gate. The maintained journey verifies unchanged authority on read-only planning, missing acknowledgement and changed-source refusal, then refuses the old receipt after scope renewal and earns two-test fresh receipts under both renamed subjects. Wheel `sha256:2ef9e48c887ae184d4f3090c33437efcd0bdb1791b64cd58295a4e6fa196f79c` and installed distribution `sha256:2107ccb4a42a34cf14343538981bcdc9255197194c5f045392e8cf607afda231` bind this result in `verification/project-identity-installed-linux.json`. Native cross-platform execution, independent evidence review and exact review/resulting-main verification remain pending. No regenerated Component acceptance or completed parent goal is claimed.

- **Independent integration audit (2026-11-12):** [Retained audit](../../../verification/project-identity-integration-audit.json) confirms all 27 jobs in exact resulting-main run `43038760305` succeeded at `638845ec00272776ae4644944d6e1dec4b1c4ff6`; `src/`, `scripts/`, `tests/` and `schemas/` are byte-identical to qualified candidate `ebd97fc2f`. Actual macOS wheel output qualifies both public renames with immutable history, preserved source and fresh two-test retained receipts. The native Windows wheel step succeeded and its retained artifact rehashes to `2fdf66422c7cc68f98fc60bf715c5f96c3b95d5b12c7473541726c7905d20556`; its migration module matches main, and the exact mandatory gate rejects absent or synthetic rename results. Windows terminal journey JSON is absent from the fetched log, so this is recorded as gate/artifact evidence, not an invented transcript. Independent source review found no blocker in the migration owner and installed journey. The original PR421 review head `de035d6ea` has a failed GitGuardian check titled `2 secrets uncovered!`, with no annotations exposed by the API. Its findings remain unresolved and this parent stays open. No consuming release acceptance is claimed.

### [x] CODEX-STATE-001 — Own per-invocation Codex SQLite and log state under finite limits

- **Release target:** 1.4.0
- **GitHub issue:** [#365](https://github.com/jordanhubbard/literate-ai/issues/365), [#412](https://github.com/jordanhubbard/literate-ai/issues/412)

- **Priority:** P0
- **Owner:** Framework coding CLI process lifetime and provider command projection
- **Direction:** Repair issues #365 and #412 without changing HOME, authentication, selected provider/model or finite resource limits.
- **Conclusion:** Own provider-local SQLite and log state and disable the optional remote plugin catalog for each bounded Codex invocation. Preserve authentication, exact provider/model selection, caller resource ceilings and generated-output custody.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Own private Codex runtime-state directories across command, generation and diagnostic child lifetime.
  - [x] Bind supported `sqlite_home`, `log_dir`, and `features.remote_plugin=false` settings; preserve provider isolation, finite limits and cleanup.
- **Evidence:**
  - [x] Retain the original finite-file-limit failure and native catalog evidence (`verification/codex-private-runtime-development.json`, `verification/codex-catalog-native-development.json`, `verification/codex-state-integration-linux.json`), proving supported CLI configuration, native private state routing, process lifetime and unchanged parent environment.
  - [x] Complete confirming CI and resulting-main merge on the rebased candidate before closing this release-goal owner.

### [x] REMOTE-FILE-CEILING-001 — Preserve inherited file-size ceilings in remote evidence transport

- **Release target:** 1.4.0
- **GitHub issue:** [#372](https://github.com/jordanhubbard/literate-ai/issues/372)

- **Priority:** P1
- **Owner:** Framework core remote transport and native resource boundary
- **Direction:** Fix issue #372, which blocks included Cargo qualification #347: an evidence allowance must never raise a caller file-size ceiling.
- **Conclusion:** Clamp requested RLIMIT_FSIZE bounds independently against inherited finite soft and hard limits while preserving infinity semantics and all existing connector custody. The pre-existing repair is integrated with current main; independent review, installed/native controls and exact-head/resulting-main qualification are recorded below.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Repair the trusted POSIX limiter without changing the fresh-process connector contract or byte, digest, inode, timeout and cleanup guards.
- **Evidence:**
  - [x] Preserve the actual predecessor failure and prove inherited soft/hard preservation, smaller requested limits, zero/infinite limits where supported and the existing complete command-route control under a finite parent ceiling. Both maintained controls also pass without skips from the qualified noneditable Linux wheel.
  - [x] Pass focused and full source gates, independent review before driver repin, clean installed/native and current-head integration gates.

- **Current-main source qualification (2026-11-10):** The unchanged contributor repair applied to main base `8b83f5b96` passes a fresh native Linux ARM64/Python 3.12 gate: 2,777 selected, 2,657 passed, 120 declared skips, zero failed or known failed. Every selected instance matches the raw terminal events across all 598 completed worker groups, including occurrence-qualified repeated discovery names. Both native ceiling controls and all six unchanged transport controls pass without skips. The initial invalid-system-Bazel failure remains preserved; the successful run uses the existing digest-verified toolchain. Normal integration retains main `8489a4c4b` and all 68 release goals. [Sanitized source evidence](../../../verification/file-ceiling-source-current-main.json) retains source and original report identities. This is source-development evidence; independent review before driver repin, noneditable installed/native controls and exact-head/resulting-main CI remain open.
- **Current status:** Functional integration gates are complete in the closure below. The consuming release lifecycle/receipt and full remaining 1.4 scope stay required.

- **Whole installed candidate gate (2026-11-10):** Exact `b23ae877a` passes the complete canonical native Linux ARM64/Python 3.12 noneditable wheel gate. Its retained archive independently rehashes, and the packaged remote-transport module matches the source-qualified repair exactly. This proves the whole installed candidate gate, not yet direct execution of the explicit inherited-ceiling fixture from that installation. Specific installed controls, independent review before driver repin and exact-head/resulting-main CI remain required; no old pin or source-only outcome is promoted into approval.

- **Explicit installed ceiling controls (2026-11-10):** Both unchanged native cases pass without skips in a fresh environment created and verified by the canonical wheel helpers, using the exact archive from the completed whole wheel gate. All 241 imported framework modules resolve inside the noneditable prefix; the loaded limiter bytes match the source-qualified module and retained wheel. The maintained tests perform real nested-process RLIMIT_FSIZE controls and the complete finite-parent command-route custody scenario. Runtime identity is checked before and after, and both fixture files and archive bytes remain unchanged. This is native Linux installed acceptance, not external-worker qualification or independent source review; final integration and configured lifecycle/receipt remain open.

- **Independent limiter review (2026-11-10):** The release controller, which did not author the limiter repair, reviewed the sole changed TCB file against main. Applying the same positive cap independently to inherited soft and hard limits preserves `soft <= hard`, never raises either finite limit, preserves zero, and replaces infinity with the requested cap. The fresh trusted process, isolated interpreter, deadline, process-tree cleanup and transport custody remain unchanged. After a normal merge of main `69bb7b92a`, both real native ceiling controls and all six unchanged transport controls pass again through the maintained Make harness without skips. The earlier bare-system-Python attempt could not import the declared CycloneDX dependency; the canonical managed environment resolves that setup failure. The supported review command renews the driver identity to `sha256:26a4bf2f555acf1740f1d7c525f48e895ca5b0b0043f39d0c01de76d6b6a50f0`, followed by documentation-authority renewal. The original failed CI run `42892873778` remains preserved; confirming CI and resulting-main acceptance are still required.

- **Resulting-main closure (2026-11-11):** PR411 lands the reviewed composition at `25bf154778bb163e7447a1191acffe92e08acbe4`. All 27 full CI jobs pass both at exact review head `d4a49c22955288037fb0c0ba5ae6d6c62c00cbe2` and resulting main. Source, scripts, tests and schemas are byte-identical from the fully source/wheel-qualified runtime `c7a8d308bb7b1eff9eb3900c202a265b50a563d9`; production modules match their reviewed/installed bytes, and the repository-side continuation fixture matches its qualified source. [Terminal integration evidence](../../../verification/transport-error-resulting-main.json) binds the native source and whole-wheel gates, 26 installed controls and actual terminal job records. Earlier pending statements above are historical checkpoints superseded by this closure. This completes only this functional goal; native-result repair, FreeBSD product evidence, the consuming release lifecycle and every other remaining 1.4 goal stay required.

### [x] QUALIFICATION-DIAGNOSTICS-001 — Retain original bounded observations when native qualification fails

- **Release target:** 1.4.0
- **GitHub issue:** [#389](https://github.com/jordanhubbard/literate-ai/issues/389)

- **Priority:** P1
- **Owner:** Framework native qualification recorder and diagnostic store
- **Direction:** Include issue #389 in 1.4: preserve original per-case failure evidence after parity failure without qualifying failed products.
- **Conclusion:** Add a separate bounded provenance-bound diagnostic result/store for failed qualification. Preserve nonzero refusal, empty qualified product captures, private custody, stream limits and timeout cleanup; a replay cannot replace the original observation.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Retain plan/run/case/process identities and available bounded stdout/stderr blobs on failed qualification through a diagnostic-only path.
  - [x] Keep failed diagnostic evidence separate from qualified library products and clear stale success across later failed clean runs.
- **Evidence:**
  - [x] Reproduce nonzero parity exit and invalid JSON, verify original marker/exit identities and private durable diagnostics, and reject diagnostic evidence as qualified products.
  - [x] Exercise a later failure after an earlier success; renew independent review, full source, installed/native and exact-head integration gates.

### [x] QUALIFICATION-CASE-INVENTORY-001 — Canonicalize shared case inventory across qualified graph nodes

- **Release target:** 1.4.0
- **GitHub issue:** [#392](https://github.com/jordanhubbard/literate-ai/issues/392)

- **Priority:** P1 (blocking 1.4.0 release goal)
- **Owner:** Framework qualification derivation and captured evidence; PROJECT Goals 1 and 4
- **Direction:** Include issue #392 in 1.4.0: identical valid raw generated cases across distinct Components must not reject a complete all-node run.
- **Conclusion:** Retain unique content-addressed raw case membership while preserving all node suites, execution observations and actual test counts. The reporter is preparing this bounded fix alongside #345; do not duplicate that contribution.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Reconcile the contributor fix in derivation and capture membership without weakening per-suite uniqueness, node completeness, failed-suite refusal or existing unique-run identities.
- **Evidence:**
  - [x] Reproduce the nine-execution/three-raw-case diamond and qualify capture/replay, missing or failed provider refusal, per-suite duplicate refusal, installed/native and integrated gates.

### [x] CUDA-SIGNAL-001 — Keep vendor-only source attribution out of CUDA requirements

- **Release target:** 1.4.0
- **GitHub issue:** [#396](https://github.com/jordanhubbard/literate-ai/issues/396)
- **Next action:** Land the rebased PR [#398](https://github.com/jordanhubbard/literate-ai/pull/398) candidate onto current `main` once confirming CI passes, then close issue `#396` and this goal.
- **Priority:** P1 (blocking 1.4.0 release goal)
- **Owner:** Framework inert source inventory and proposed Flavor evidence; PROJECT Goals 1, 2, 4 and 5
- **Direction:** Include newly filed issue396 in 1.4.0: NVIDIA copyright/license attribution alone must not propose a CUDA accelerator requirement for portable source.
- **Conclusion:** The current public inert inventory reproduces a CUDA signal from the unchanged SPDX header of an ordinary Rust identity function. Narrow detection to CUDA-specific source, toolchain and API evidence while preserving input bytes, existing exclusions and the evidence-proposal role. Do not remove headers, rewrite signed projections or change source-intelligence policy.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Remove vendor-only CUDA inference and exclude source attribution metadata from CUDA evidence; retain explicit CUDA source suffix, compiler/toolchain, runtime and driver evidence through bounded inert analysis.
  - [x] Add original portable-source and genuine-CUDA regressions with exact byte/digest preservation and unchanged sensitive, generated, binary and test classification precedence.
- **Evidence:**
  - [x] Reconcile the retained predecessor failure and source-preserving negative/positive inventory controls with the actual corrected PR398 candidate. A locally qualified development variant remains on `fix/cuda-source-signals`; its passing suite is not contributor-head acceptance.
  - [x] Run focused and complete qualification, independent review before driver repin, noneditable installed controls and exact-head/main integration; keep source promotion and source-intelligence authority unchanged.
- **Rebased integration (2026-12-08):** Rebased exact PR [#398](https://github.com/jordanhubbard/literate-ai/pull/398) source and test changes (`src/literate_ai/source_to_specification/inventory.py` and `tests/critical/test_source_inventory_targets.py`) onto `origin/main` (`af79cfe3f`), re-pinned the reviewed lifecycle-driver TCB digest in `literate.project.json`, and passed all 11 inventory tests, driver-review, layout, and `litai project validate .` locally; confirming PR CI and merge to `main` remain open before closing.

### [x] SOURCE-PROMOTION-ROOT-001 — Expose explicit root lineage for standalone source promotion

- **Release target:** 1.4.0

- **GitHub issue:** [#402](https://github.com/jordanhubbard/literate-ai/issues/402).

- **Priority:** P1
- **Owner:** CLI source promotion and repository lineage
- **Direction:** Issue #402 requests an explicit root-parent selection for newly created standalone source-promotion projects when implicit release-parent discovery cannot resolve usable authority.
- **Conclusion:** Expose existing typed root lineage before child initialization and audit. Preserve default inheritance, retained-host integration, signed source intent and independent qualification; never rewrite package origin, tags or old projections.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Add --root-project only with --project-target; reject absent external targets and retained integration combinations; document the public route.
- **Evidence:**
  - [x] Six public-CLI controls pass, including actual root external acceptance and its locks/audit/lineage, default-parent failure, invalid public combinations, and direct namespace defense before target effects; twelve related controls and strict lint/format/layout/public-export gates pass.
  - [x] The maintained checkpointed Python gate passes with 2,777 selected cases, 2,613 passed, 164 declared skips and no failures or known failures. Independent controller-agent source review precedes the lifecycle-driver repin; runner and documentation authority remain current. The ordinary worker documentation gate passes 22 tooling controls and renders 181 diagrams from 1,950 Markdown files with normal browser sandboxing; four strict OpenSpec items pass.
  - [x] Complete exact-candidate noneditable installed-wheel qualification and confirming CI before upstream landing. No generated-provider or downstream source-retirement authority is claimed.

- **Installed and landing evidence:** [Native Linux qualification](../../../verification/source-promotion-root-installed-linux.json) binds the exact noneditable wheel, all 513 imported framework-module origins, both maintained root-option methods with zero skips, and the complete passed wheel gate at `e7a96c269`. PR #403 is merged as `274b35f9d`; issue #402 is closed by that reviewed landing. Earlier Python 3.15 dependency-download and mixed-interpreter fixture failures remain preserved.
- **Resulting-main evidence:** [Exact main CI run 42954597539](https://github.com/jordanhubbard/literate-ai/actions/runs/42954597539) passes all 27 jobs at landed revision `274b35f9d6e05d51650ba0a9d567c43d02ae1fd0`, including Linux, macOS and Windows development coverage. The installed proof retains the exact revision and every job outcome. This completes this implementation deliverable; the consuming final 1.4 lifecycle and release qualification remain required.
- **Evidence:**
  - [x] Pass exact resulting-main integration and record its outcome.

### [x] WHEEL-PYTHON-BINDING-001 — Bind installed continuation bytecode expectations to the selected Python

- **Release target:** 1.4.0

- **Priority:** P1
- **Owner:** Installed-wheel continuation qualification fixture
- **Direction:** Repair the mixed-interpreter failure observed during 1.4 installed-wheel qualification without weakening byte-exact artifact comparison.
- **Conclusion:** The fixture computes expected bytecode with its installed Python, but sanitized subprocess policy removes PYTHON and native discovery may select another supported interpreter from PATH. Explicitly select the fixture interpreter for its own native builds; keep the exact output oracle, immutable history, public CLI and installed-origin controls unchanged.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Select the installed fixture interpreter through the public PYTHON operator binding before either continuation scenario.
- **Evidence:**
  - [x] Confirm exact-head and resulting-main integration before closing this goal.
  - [x] Reproduce differing expected/artifact bytecode on the original mixed 3.12/3.15 setup; pass both installed continuation scenarios with the same original PATH after the fix and verify wheel/module identities.

- **Installed evidence:** [Retained repair proof](../../../verification/wheel-continuation-python-binding.json) binds the original Python 3.12 oracle (`cb0d0d0a`) and discovered 3.15 artifact (`520e0d0a`) mismatch. With the unchanged original PATH, the repaired fixture passes both default and project-relative cache scenarios against the same noneditable framework: four distinct admissions, four exact builds, four public runs, immutable historical cache bytes, and unchanged distribution identity. Seven maintained wheel-smoke methods pass without skips. The original failure and one missing-output-parent setup error remain preserved.
- **Current status:** The whole-wheel gate and exact-head/resulting-main integration now pass as recorded below. The consuming release lifecycle remains a separate required release gate.

- **Resulting-main closure (2026-11-11):** PR411 lands the reviewed composition at `25bf154778bb163e7447a1191acffe92e08acbe4`. All 27 full CI jobs pass both at exact review head `d4a49c22955288037fb0c0ba5ae6d6c62c00cbe2` and resulting main. Source, scripts, tests and schemas are byte-identical from the fully source/wheel-qualified runtime `c7a8d308bb7b1eff9eb3900c202a265b50a563d9`; production modules match their reviewed/installed bytes, and the repository-side continuation fixture matches its qualified source. [Terminal integration evidence](../../../verification/transport-error-resulting-main.json) binds the native source and whole-wheel gates, 26 installed controls and actual terminal job records. Earlier pending statements above are historical checkpoints superseded by this closure. This completes only this functional goal; native-result repair, FreeBSD product evidence, the consuming release lifecycle and every other remaining 1.4 goal stay required.

### [x] QUALIFICATION-ERROR-001 — Preserve native acceptance failure codes in qualification CLI

- **Release target:** 1.4.0
- **GitHub issue:** [#404](https://github.com/jordanhubbard/literate-ai/issues/404)

- **Priority:** P1
- **Owner:** Framework qualification CLI; PROJECT Goals 1 and 4
- **Direction:** Include issue 404: typed independent native acceptance rejection must not become a retained archive publication error.
- **Conclusion:** PR406 preserves known ComponentAcceptanceError codes and messages while leaving actual archive I/O failure handling unchanged. Admission, source custody and repair eligibility remain unchanged; the complete source/installed and resulting-main qualification are recorded below.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Handle typed independent acceptance rejection separately from actual archive publication failures.
  - [x] Review and integrate PR406 without changing native acceptance or archive authority.
- **Evidence:**
  - [x] Pass maintained public qualification CLI controls with and without retention, actual archive write failure, whole candidate source/installed checks and exact-head/resulting-main integration.

- **QUALIFICATION-ERROR-001 review progress:** Independent release-controller source review approves PR406 `a5fc16c3f`: only the typed acceptance failure mapping changes. The maintained public CLI module passes all 16 methods from source and again from its exact noneditable Linux wheel, with zero skips, all 544 imported framework-module origins verified, and the CLI module matched to candidate bytes. [Installed diagnostic proof](../../../verification/qualification-error-installed-linux.json) retains the exact wheel and module identities. Full contributor/installed and exact-main qualification remain open; no native-result repair is inferred.

- **Resulting-main closure (2026-11-11):** PR411 lands the reviewed composition at `25bf154778bb163e7447a1191acffe92e08acbe4`. All 27 full CI jobs pass both at exact review head `d4a49c22955288037fb0c0ba5ae6d6c62c00cbe2` and resulting main. Source, scripts, tests and schemas are byte-identical from the fully source/wheel-qualified runtime `c7a8d308bb7b1eff9eb3900c202a265b50a563d9`; production modules match their reviewed/installed bytes, and the repository-side continuation fixture matches its qualified source. [Terminal integration evidence](../../../verification/transport-error-resulting-main.json) binds the native source and whole-wheel gates, 26 installed controls and actual terminal job records. Earlier pending statements above are historical checkpoints superseded by this closure. This completes only this functional goal; native-result repair, FreeBSD product evidence, the consuming release lifecycle and every other remaining 1.4 goal stay required.

<a id="candidate-native-repair-001"></a>
<a id="candidate-native-repair-001-bind-native-library-rejection-to-existing-bounded-candidate-repair"></a>

### [x] NATIVE-ACCEPTANCE-REPAIR-001 — Bind generated native-library acceptance rejection to bounded candidate repair

- **Release target:** 1.4.0
- **GitHub issue:** [#405](https://github.com/jordanhubbard/literate-ai/issues/405)

- **Priority:** P1
- **Owner:** Standard generated-candidate attempt chain and packaged independent acceptance; PROJECT Goals 1 and 4
- **Direction:** Include issue 405: a generated native-library root result mismatch occurs outside the existing bounded candidate-repair loop.
- **Contributor alias and history:** `CANDIDATE-NATIVE-REPAIR-001` was the contributor's original work ID in [PR #414](https://github.com/jordanhubbard/literate-ai/pull/414). It is an alias of this current release-goal owner, not a second issue or independently scheduled deliverable.
- **Conclusion:** The reviewed implementation joins exact rejected-package custody to the existing attempt chain only for a fresh single-node Rust-v2 generated root. Reuse the shared three-total-candidate budget and changed-request/fresh-workspace rules; keep private oracle material, arbitrary native stderr, authority/custody/deadline failures and retained/original source outside repair eligibility. Final packaged independent acceptance remains required.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Specify and independently review the exact fresh generated root package-to-attempt custody boundary in the existing repair authority.
  - [x] Implement only the reviewed generated native-library root route with sanitized feedback, preserved rejected evidence and the existing shared finite retry budget; join actual export bytes to the sealed build blob and close original native executable/tool pins on rejection.
- **Evidence:**
  - [x] Seven real native public-CLI source controls and twelve focused contract/lifecycle controls pass in PR [#414](https://github.com/jordanhubbard/literate-ai/pull/414); independent review covers both custody fixes and prompt privacy.
  - [x] Complete confirming CI and resulting-main merge on the rebased candidate before closing this release-goal owner.

### [x] PYTHON-BINARY-CLOSURE-001 — Qualify binary framework dependency closure for every supported Python runtime

- **Release target:** 1.4.0
- **GitHub issue:** [#418](https://github.com/jordanhubbard/literate-ai/issues/418)

- **Priority:** P1
- **Owner:** Framework Python support policy and remote worker bootstrap
- **Direction:** Reconcile the documented Python 3.11-or-newer runtime with the actual native Python 3.15 pinned binary closure failure before 1.4 publication.
- **Conclusion:** The explicit reviewed wheel-input boundary closes the native Python 3.15 dependency gap while preserving the documented Python floor, exact pins, binary-only custody and failed unconfigured result. Complete affected-runtime and minimum-runtime installed/worker evidence now binds qualified main; source controls alone were not used to establish installed-worker support.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Reconcile package, installer, bootstrap, release profile and documentation support authority; implement an explicit reviewed dependency-wheel input for the complete gate, preserving existing offline export authority and dependency pins.
- **Evidence:**
  - [x] Preserve the original native Python 3.15 failure and pass the complete canonical whole-wheel and offline installed-worker paths for the affected supported runtime/target, minimum-runtime compatibility, meaningful refusals and exact integration gates.

- **Retained failure:** The actual canonical whole-wheel run at software `77353a8d6` under native Linux ARM64/Python 3.15.2 fails with `worker.wheelhouse_download_failed`; the isolated binary download exits1 with `No matching distribution found for PyYAML==6.0.3`. All 80 focused source controls pass on that interpreter. The separately selected Python 3.12.3 whole-wheel gate succeeds with archive `eb39d3f57b828a729e758fd22eaf4453a0a9c4b1c262dfd5e16dea9b5a9c3551`. Neither the source controls nor the other interpreter qualify the failed Python 3.15 closure.
- **Selected repair:** Preserve the documented Python floor and exact dependency pins. Use the existing reviewed local-wheel export boundary for targets without published binaries; expose that same complete offline input in `make wheel-check` for all dependency installations and both ordinary/uv worker export/bootstrap paths. Snapshot and validate before installation and retain exact input identities. No worker source build, automatic interpreter fallback or source-build fallback is added.
- **Initial dependency development proof:** The unchanged official PyYAML 6.0.3 sdist rehashes to `d76623373421df22fb4cf8817020cbb7ef15c725b9d5e45f17e189bfc384190f`. Two fresh upstream pure Python builds with pinned setuptools 83.0.0 are byte-identical; all 1,283 upstream legacy pure Python tests pass from its noneditable wheel on Python 3.15.2. Its source modules, RECORD and license match the reviewed source. Existing canonical offline export and bootstrap succeed with all 37 distributions and unchanged framework identity. Those initial dependency construction/bootstrap observations did not qualify the then-pending complete wheel gate.
- **Resulting-main acceptance:** [Current-main native binary-closure record](../../../verification/python-worker-wheel-inputs-main.json) binds `638845ec00272776ae4644944d6e1dec4b1c4ff6`. Review run `43016945880` and resulting-main run `43038760305` each pass all 27 jobs. Native Linux ARM64/Python 3.15.2 passes the complete current source suite (2,683 passed, 100 declared skips, 599 reconciled raw groups), whole noneditable wheel gate and both ordinary/uv offline worker paths with 37 installed distributions. Minimum Python 3.11 compatibility passes the native CI whole-wheel/ordinary path and a separate actual ARM64/3.11.14 uv tool/export/bootstrap path using the same current-main framework identity. Actual canonical empty/redirected input refusals precede installer/runtime launch, and all three native CI wheel artifacts rehash. Python support, dependency pins, binary-only custody and source-build/interpreter refusal policy are unchanged; existing driver/runner review pins remain current without renewal. This closes the affected input-boundary defect, not the complete 1.4 release or unrelated worker goals. The original unconfigured Python 3.15 failure remains preserved.

- **Dependency development evidence:** [Source/build/installed and canonical offline bootstrap record](../../../verification/python315-worker-dependency-development.json) retains exact artifact identities. Its existing framework artifact is bound to `7078bc96b`; it does not qualify the later new wheel-gate projection or a final release candidate.

- **Earlier complete local qualification:** [Minimum/current Python source and whole-wheel record](../../../verification/python-worker-wheel-inputs-linux.json) binds software `c733d96f80cd80b802e7aa4387cab2d7740e219a`. Both native Python 3.11.14 and 3.15.2 select 2,783 source cases: 2,683 pass, 100 retain declared skips, and all 599 raw groups reconcile with no failed or known-failed cases. Both complete noneditable wheel gates pass with the same framework distribution identity and exact reviewed pure PyYAML bytes; ordinary and uv worker paths install respectively 38 and 37 distributions with matching framework identities. Real empty/redirected input refusals precede installation. The earlier source-prefix failure and unconfigured binary-export failure remain preserved separately. At that checkpoint parent completion and issue closure still awaited exact integrated acceptance; the resulting-main record above supplies that later evidence. No complete release acceptance is claimed.

### [x] RELEASE-MANIFEST-001 — Reconcile the landed optional contribution-manifest fix

- **Priority:** P1
- **Owner:** release policy parser and release contribution closure
- **GitHub issue:** [#441](https://github.com/jordanhubbard/literate-ai/issues/441)
- **Pull request:** [#442](https://github.com/jordanhubbard/literate-ai/pull/442)
- **Release target:** 1.4.0
- **Goal:** PROJECT.md Goal 1, reliable native repository delivery and release policy.
- **Direction:** Accept omission or null for the optional roadmap goal manifest while preserving required milestone, unknown-key and safe relative-path checks. Reconcile the original review after the fix lands through integration.
- **Conclusion:** Commit `d90d8704c` already incorporates the parser correction and the original four-case regression file on main. Preserve that implementation instead of merging the conflicting stale review or its old lifecycle pin. Prove the source/test match, run the maintained release-policy cohort and retain a portable reconciliation record before closing the issue/review. This does not upgrade downstream SDKs or complete release qualification.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Integrate the optional-field parser and original regression coverage through `d90d8704c`.
  - [x] Verify parser-symbol equivalence, unchanged original tests and current-main ancestry.
  - [x] Run the maintained release-policy tests and retain the scoped evidence.
  - **Evidence:** The parser class is source- and AST-identical to PR #442, and all four original regression methods are byte-identical. The maintained current-main release-policy cohort passes all 31 cases with no skips or failures. Commit `d90d8704c` is an ancestor of current `origin/main`. [Portable source and test reconciliation](../../../verification/release-manifest-main-reconciliation.json) retains the exact source identities and scope. The extracted static link repair also passes complete site verification: 1,742 pages and 14,114 local links, no findings.
- **Integration refresh:** Merge the reviewed PR #524 repair without rewriting either branch; preserve both parents' goal entries and all source-bound receipts. The merged tree passes all 31 release-policy cases and complete site verification; see `verification/release-fix-integration.json`. Fresh exact-head CI and resulting-main verification remain open.
- **Next action:** Land this evidence record, then close superseded PR #442 and fixed issue #441 with the current-main implementation proof. Full release acceptance and downstream SDK upgrades remain separate.

### [x] DOC-DEPENDENCIES-004 — Update documentation dependencies for December security advisories

- **Priority:** P1
- **Release target:** 1.4.0
- **Owner:** documentation tooling
- **Direction:** Keep the documentation dependency audit passing with patched packages for release 1.4.0.
- **Conclusion:** Exact-head PR 524 CI reports GHSA-ghv9-86vm-4v8m in cross-spawn and GHSA-37g9-w4hg-h9qr in ws; patched compatible releases are available.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Scope an OpenSpec cross-spawn override to 7.1.0 and refresh ws to 8.23.1 within its existing supported range; retain the dependency audit policy.
- **Evidence:**
  - [x] Fresh staged npm ci and audit report zero vulnerabilities; maintained documentation checks pass, rendering 181 diagrams across 1957 Markdown files, and all four strict OpenSpec items pass. Source identities and portable results: `verification/documentation-dependencies-december.json`.
  - [x] PR #525 landed the repair at `4afcdd1bb`; exact review CI `46956055993` and resulting-main CI `46994622289` pass. The dependency files match the original qualified hashes; [source and terminal job evidence](../../../verification/release14-current-main-reconciliation.json) records the bounded closure.

### [x] PAGES-DEPLOY-001 — Separate website build and deployment to preserve uploaded artifacts on retry

- **Release target:** 1.4.0

- **Priority:** P1
- **Owner:** Conference documentation workflow
- **Direction:** Restore the failing current-main documentation publication as part of 1.4 release readiness.
- **Conclusion:** The artifact upload succeeds but immediate deploy lookup returns no match; retrying the combined job uploads duplicate named artifacts. Separate build/upload from dependent deployment so deploy-only retries preserve the one original artifact. Preserve all build and link gates, pinned actions, deployment permissions and environment protections.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Separate build/upload and dependent deploy jobs; give Pages write and OIDC permissions only to deployment.
- **Evidence:**
  - [x] Workflow structure checks preserve every pinned action and gate, dependency order, concurrency and deployment environment. Local site verification passes 1,742 pages and 14,114 links with no findings; project validation and documentation review pass.
  - [x] Require fresh exact-head CI and a successful website deployment on the landed workflow before closure.

PAGES-DEPLOY-001 retains failed website run `46994622286`: attempt 1 finalized artifact `15666127130` before an empty lookup; attempt 2 uploaded another artifact and failed on two matches. [Upstream report #451](https://github.com/actions/deploy-pages/issues/451) corroborates the lookup race and duplicate retry failure. Separating jobs permits deployment-only retry without re-upload.

Resulting-main admission: [website run 48019545028](https://github.com/jordanhubbard/literate-ai/actions/runs/48019545028)
passed both `build` and `publish` at `92a07d87b98a4596c05e6dcbd8455c8b27b9f82e`.
GitHub Pages deployment `8372878418` reports success for that exact commit. The
published [gate inventory](https://jordanhubbard.github.io/literate-ai/docs/development/release-gates.html)
returned HTTP 200 and the current inventory content. This closes the website
deployment check; it does not publish a new framework version or release collateral.

### [x] CARGO-LEXICAL-PERF-001 — Bound repeated lexical path validation during retained input capture

- **GitHub issue:** [#432](https://github.com/jordanhubbard/literate-ai/issues/432); separate lexical follow-up to the pending [PR #435](https://github.com/jordanhubbard/literate-ai/pull/435).
- **Release target:** 1.5.0
- **Priority:** P1
- **Owner:** Retained input filesystem adapter; PROJECT Goals 1 and 4
- **Direction:** Resolve the remaining pure lexical traversal amplification reported under upstream issue #432 without reducing fresh byte, filesystem or currentness checks.
- **Conclusion:** Use one bounded per-access memo of successful immutable relative-path parsing only. Charge it within the existing metadata allowance, evict before retention exceeds that allowance, preserve every stat/read/lineage/guard operation and fall back to uncached parsing when no allowance remains. Prior descriptor and parsing-scope work in PR #435 stays separate; neither this patch nor its timing closes #432 or downstream receiving acceptance.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Implement an opt-in access-local lexical cache and tree metadata accounting; keep default/Windows/low-descriptor readers and public identities unchanged.
  - [x] Add causal filesystem content/mode/ancestor/namespace mutation controls, exact fresh-operation counters, finite cache/eviction/low-budget/cleanup coverage and a fresh same-input before/after comparison.
- **Evidence:**
  - [x] Pass applicable maintained Python tests and source gates, independent review of accounting and custody invariants, and an actual bounded native baseline/candidate comparison before publishing any speed claim. Full receiving, installed SDK and upstream integration remain separately pending.

- **Development evidence:** The maintained focused Python gate selects 57 POSIX input cases: 55 pass, with the existing Windows-executable and optional external source-corpus cases explicitly skipped. The 12 new cases preserve identical native stat/open/close and payload-stream counts against uncached parsing, and cover cache caps, metadata-budget fallback, exception cleanup, namespace/content/mode/write-and-restore and same-byte object replacement refusals. Full formatting (1,893 files) and lint pass. The first new alias fixture used an absolute target that failed the existing target-spelling contract; its failure is retained and the fixture now exercises a valid relative escaping target. The independent native comparison and complete source suite are now recorded below; upstream integration and complete receiving acceptance remain pending.

- **Qualification prerequisite (2026-11-13):** The complete default source run at `56fb5310fe2b67fb1a00d6533d951a5197001888` retains one known [#424](https://github.com/jordanhubbard/literate-ai/issues/424) mixed-interpreter oracle failure: 1,627 passed, one failed and 86 skipped out of 2,795 selected; all 12 lexical controls passed and independent process/source/tool closure passed. Its Python 3.14 test interpreter correctly differed from the admitted Python 3.12 compiler. Reuse only the exact existing test correction from `5895a62ad6b97a8d3288324cf68348f728e441b5` / PR #425 (also reused by PR #435), preserving the real mixed environment, accepted compiler identity, independent expected source and full byte equality. No interpreter switch, test exclusion, duplicate implementation or production change is introduced. The focused causal case and complete fresh source qualification pass on the composed source as recorded below.

- **Native qualification (2026-11-13):** [Portable source and comparison record](../../../verification/retained-cargo-lexical-linux.json) binds the unchanged `56fb5310` production modules and composed source `29437a85`. All 12 native mutation/accounting controls pass. The fixed baseline/candidate/candidate/baseline comparison on 47,616 CargoHome files (1,688,282,712 bytes) averages 30.753 versus 22.390 seconds, a 27.2% reduction for this capture only; Python filesystem API/payload-reader counts and semantic/physical snapshots remain equal. The complete fresh default `make python-check` selects 2,795 unique cases: 2,677 pass, 118 retain declared skips, zero fail or remain known-failed. Actual test Python 3.14.4 and admitted compiler 3.12.10 remain distinct; the formerly failing E2E passes both directly and in the full suite. All five bounded phases and the outer owner exit zero, source/tool bytes remain unchanged, and independent unit/group retirement passes. The previous failed aggregate remains failed. This is source qualification, not an installed wheel, complete receiving budget, upstream landing or release claim.
